"""Local web UI. Binds to 127.0.0.1 only: it holds your streaming sessions."""

from __future__ import annotations

import base64
import hmac
import json
import os
import queue
import threading
import time
import traceback
from datetime import datetime
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import PlainTextResponse, RedirectResponse, Response
from starlette.routing import Route
from starlette.templating import Jinja2Templates

from . import flip, learn, transfer
from .models import Match, Prefs, item_from_dict
from .providers import PROVIDERS
from .providers._http import TooLongToWait, wait_text
from .store import Store
from .vault import Vault

templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
templates.env.filters["when"] = lambda ts: datetime.fromtimestamp(ts).strftime("%a %d %b, %H:%M") if ts else ""
LOOPBACK = {"127.0.0.1", "localhost", "[::1]", "::1"}


@dataclass(frozen=True)
class Config:
    """How Reprise is reached. Defaults: this computer only. On a home server (see the Docker image):
    REPRISE_PUBLIC_URL     the address you open, for example https://reprise.example.com behind your reverse proxy;
                           login redirects use it (Spotify needs https there), and its host is allowed
    REPRISE_ALLOWED_HOSTS  more names or addresses allowed to open Reprise, comma separated ("*" allows any)
    REPRISE_PASSWORD       if set, every page asks for it (any user name)"""

    public_url: str = ""
    allowed_hosts: frozenset = frozenset()
    password: str = ""

    @classmethod
    def from_env(cls) -> Config:
        public = os.environ.get("REPRISE_PUBLIC_URL", "").strip().rstrip("/")
        hosts = {h.strip().lower() for h in os.environ.get("REPRISE_ALLOWED_HOSTS", "").split(",") if h.strip()}
        return cls(public, frozenset(hosts), os.environ.get("REPRISE_PASSWORD", ""))

    def base_url(self, port: int) -> str:
        # Spotify accepts plain http only on a loopback IP, so 127.0.0.1 (not localhost) by default.
        return self.public_url or f"http://127.0.0.1:{port}"

    def host_allowed(self, host: str) -> bool:
        name = host.lower()
        name = name[1:].split("]")[0] if name.startswith("[") else name.rsplit(":", 1)[0] if name.count(":") == 1 else name
        public = urlsplit(self.public_url).hostname if self.public_url else None
        return "*" in self.allowed_hosts or name in LOOPBACK or name == public or name in self.allowed_hosts


class LocalOnly:
    """Stops other websites from driving Reprise through your browser, and asks for the password if one is set.

    - The Host header must be a loopback name, the public address, or an allowed host: blocks DNS rebinding.
    - A write (POST) carrying an Origin must come from Reprise's own pages: blocks cross-site form posts.
    - /health answers without a password, for container health checks; it reveals nothing.
    """

    def __init__(self, app, config: Config | None = None):
        self.app, self.config = app, config or Config()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = dict(scope["headers"])
            host = headers.get(b"host", b"").decode("latin-1")
            ok = self.config.host_allowed(host)
            origin = headers.get(b"origin", b"").decode("latin-1")
            if ok and scope["method"] not in ("GET", "HEAD") and origin:
                ok = origin in (f"http://{host}", f"https://{host}")
            if not ok:
                return await PlainTextResponse("Blocked: Reprise only answers its own pages.", 403)(scope, receive, send)
            if self.config.password and scope["path"] != "/health" and not self._authorized(headers):
                return await PlainTextResponse("Reprise needs its password.", 401, headers={
                    "WWW-Authenticate": 'Basic realm="Reprise"'})(scope, receive, send)
        await self.app(scope, receive, send)

    def _authorized(self, headers: dict) -> bool:
        auth = headers.get(b"authorization", b"").decode("latin-1")
        if not auth.lower().startswith("basic "):
            return False
        try:
            _, _, given = base64.b64decode(auth[6:]).decode("utf-8").partition(":")
        except ValueError:
            return False
        return hmac.compare_digest(given.encode(), self.config.password.encode())


def explain_login_error(e: Exception, label: str) -> str:
    """Plain words for the usual login failures."""
    text = str(e)
    low = text.lower()
    if "access_denied" in low or "denied" in low:
        return f"You declined on {label}'s page. Press Connect to try again."
    if "invalid_grant" in low or "expired" in low:
        return "That login took too long or was already used. Press Connect again."
    if "invalid_client" in low or "client id" in low:
        return f"{label} does not know this Client ID. Copy it again from your app's settings, then Connect."
    if "redirect" in low:
        return f"{label} refused the redirect address. In your app's settings it must be exactly the one shown above."
    return f"{type(e).__name__}: {text}"


def remedy(error: str | None, job, providers: dict) -> dict | None:
    """What to do about a transfer error, with a button when one fix is obvious."""
    if not error:
        return None
    low = error.lower()
    names = [n for n in (job["src"], job["dst"]) if n in providers]
    name = next((n for n in names if n in low or providers[n].label.lower() in low), job["dst"])
    label = providers[name].label if name in providers else name
    if any(k in low for k in ("needs a new login", "is not connected", "could not be renewed", "401")):
        return {"text": f"Your {label} login has to be renewed.", "button": f"Reconnect {label}",
                "action": f"/reconnect/{name}"}
    if name == "spotify" and "403" in error and any(k in low for k in ("registered", "developer", "forbidden")):
        return {"text": "This Spotify account is not allowed in your Spotify app. Open your app at "
                        "developer.spotify.com/dashboard, then User Management, and add this account's email.",
                "link": "https://developer.spotify.com/dashboard"}
    return None


def saved_client(store: Store, vault: Vault, cls, name: str):
    """A service logged in from the stored settings and the vault."""
    saved = store.get_setting(f"conn.{name}")
    if saved is None:
        raise LookupError(f"{cls.label} is not connected")
    kept = vault.get(name)
    return cls(**saved, **kept.get("secrets", {}), tokens=kept.get("tokens"))


class App:
    def __init__(self, store: Store, providers: dict | None = None, vault: Vault | None = None):
        self.store = store
        self.vault = vault or Vault(store)
        self.providers = providers if providers is not None else PROVIDERS
        self.clients: dict = {}
        self.errors: dict[str, str] = {}
        self.pending: dict[str, tuple] = {}
        self.counted: dict[str, int] = {}  # requests already added to today's count, per service  # OAuth state -> (service, form fields, code verifier, redirect URI)
        self.jobs: queue.Queue = queue.Queue()
        store.interrupt_running()
        threading.Thread(target=self._worker, daemon=True).start()
        threading.Thread(target=self._scheduler, daemon=True).start()

    def _scheduler(self) -> None:
        while True:
            time.sleep(30)
            try:
                self.run_due_syncs()
            except Exception:  # never let one bad job stop the scheduling of the others
                traceback.print_exc()

    def run_due_syncs(self, now: float | None = None) -> None:
        """Start the syncs whose time has come. A paused service postpones them; the next run is set before
        starting, so a slow sync is never started twice."""
        now = now or time.time()
        for j in self.store.due_syncs(now):
            if j["src"] not in self.providers or j["dst"] not in self.providers:
                continue
            pauses = [u for u in (self.paused(j["src"]), self.paused(j["dst"])) if u]
            if pauses:
                self.store.update_job(j["id"], next_sync=max(pauses) + 60)
                continue
            self.store.update_job(j["id"], next_sync=now + transfer.EVERY.get(j["sync_every"] or "daily", 86400))
            self.submit(j["id"], lambda j=j: transfer.sync(self.store, j["id"], self.client(j["src"]),
                                                           self.client(j["dst"])), (j["src"], j["dst"]))

    def _worker(self) -> None:
        while True:
            job_id, fn = self.jobs.get()
            job = self.store.job(job_id)
            if job is None or job["state"] == "stopped":  # removed or stopped while waiting
                continue
            try:
                fn()
            except transfer.StoppedByYou:
                if self.store.job(job_id):
                    self.store.update_job(job_id, state="stopped", error=None)
            except Exception as e:  # shown on the job page; the worker keeps running
                traceback.print_exc()
                self.store.update_job(job_id, state="failed", error=f"{type(e).__name__}: {e}")
                self.remember_pause(e)
            finally:
                for name in list(self.clients):  # tokens may have been refreshed during the job
                    self.save_tokens(name)
                self.count_requests()

    def count_requests(self) -> None:
        for name, client in list(self.clients.items()):
            pacer = getattr(client, "pacer", None)
            if pacer is not None and pacer.count > self.counted.get(name, 0):
                self.store.count_requests(name, pacer.count - self.counted.get(name, 0))
                self.counted[name] = pacer.count

    def remember_pause(self, e: BaseException) -> None:
        """A service asked to wait (quota): note until when, so nothing is sent to it before then."""
        while e is not None and not isinstance(e, TooLongToWait):
            e = e.__cause__ or e.__context__
        if e is not None:
            for name in self.providers:
                if name in e.host:
                    self.store.set_setting(f"paused.{name}", e.until)

    def paused(self, name: str) -> float | None:
        until = self.store.get_setting(f"paused.{name}")
        return until if until and until > time.time() else None

    def submit(self, job_id: int, fn, services: tuple = ()) -> None:
        for name in services:
            until = self.paused(name)
            if until:  # refuse here: every request now would be refused too, and may extend the wait
                when = datetime.fromtimestamp(until).strftime("%a %H:%M")
                self.store.update_job(job_id, state="failed", error=(
                    f"{self.providers[name].label} asked Reprise to wait until {when} (in about "
                    f"{wait_text(until - time.time())}): its daily request quota is used up. Start again after that."))
                return
        self.store.update_job(job_id, state="queued")
        self.jobs.put((job_id, fn))

    def client(self, name: str):
        """Connected client, reconnecting from the stored settings and the vault when possible."""
        if name not in self.clients:
            self.clients[name] = saved_client(self.store, self.vault, self.providers[name], name)
            self.save_tokens(name)
        return self.clients[name]

    def save_tokens(self, name: str, secrets: dict | None = None) -> None:
        client = self.clients.get(name)
        if client is None:
            return
        try:
            kept = self.vault.get(name)
            self.vault.set(name, {"secrets": secrets if secrets is not None else kept.get("secrets", {}),
                                  "tokens": client.tokens()})
        except Exception:  # a keychain hiccup must not break a transfer; tokens are saved again later
            traceback.print_exc()

    def connected(self) -> dict[str, bool]:
        return {n: n in self.clients or self.store.get_setting(f"conn.{n}") is not None for n in self.providers}


def build(store: Store | None = None, providers: dict | None = None, vault: Vault | None = None,
          config: Config | None = None) -> Starlette:
    config = config or Config.from_env()
    app = App(store or Store(), providers, vault)
    st = app.store

    def page(request: Request, name: str, **ctx) -> Response:
        return templates.TemplateResponse(request, name, {"providers": app.providers, **ctx})

    def back(url: str) -> RedirectResponse:
        return RedirectResponse(url, status_code=303)

    async def index(request: Request):
        if "code_autorisation" in request.query_params:
            # Qobuz sends its login code back to the root URL (see providers/qobuz.py).
            return await callback(request, "qobuz")
        jobs = [(j, st.counts(j["id"])) for j in st.jobs()]
        paused = {n: datetime.fromtimestamp(u).strftime("%a %H:%M") for n in app.providers if (u := app.paused(n))}
        app.count_requests()
        today = {n: st.requests_today(n) for n in app.providers}
        addable = [j["id"] for j, c in jobs if j["state"] in ("ready", "review") and c.get("matched")]
        return page(request, "index.html", connected=app.connected(), errors=app.errors, jobs=jobs, paused=paused,
                    today=today, addable=addable, open_connect=request.query_params.get("connect"),
                    prefill={n: st.get_setting(f"prefill.{n}") or {} for n in app.providers},
                    vault=app.vault.where, redirect=config.base_url(request.url.port or 8765) + "/callback")

    async def finish_connect(name: str, kwargs: dict, tokens: dict | None = None) -> None:
        cls = app.providers[name]
        extra = {"tokens": tokens} if tokens is not None else {}
        app.clients[name] = await run_in_threadpool(lambda: cls(**kwargs, **extra))
        app.errors.pop(name, None)
        st.set_setting(f"conn.{name}", {k: v for k, v in kwargs.items() if k not in cls.secrets})
        app.save_tokens(name, {k: kwargs[k] for k in cls.secrets})

    async def connect(request: Request):
        name = request.path_params["name"]
        form = dict(await request.form())
        cls = app.providers[name]
        kwargs = {k: form.get(k, "").strip() for k, _, _ in cls.fields}
        try:
            if hasattr(cls, "start_login"):
                # Send the browser to the service's own login page; it comes back to a /callback URL.
                url, ctx = await run_in_threadpool(cls.start_login, kwargs, config.base_url(request.url.port or 8765))
                app.pending[ctx.get("state") or name] = (name, ctx)
                return RedirectResponse(url, status_code=303)
            await finish_connect(name, kwargs)
        except Exception as e:
            app.errors[name] = explain_login_error(e, cls.label)
        return back(f"/?connect={name}")

    async def callback(request: Request, name: str | None = None):
        q = dict(request.query_params)
        pending = app.pending.pop(name or q.get("state", ""), None)
        if pending is None:
            return page(request, "error.html", message="This login link is unknown or was already used. "
                                                       "Press Connect again.")
        name, ctx = pending
        try:
            kwargs, tokens = await run_in_threadpool(app.providers[name].finish_login, q, ctx)
            await finish_connect(name, kwargs, tokens)
        except Exception as e:
            app.errors[name] = explain_login_error(e, app.providers[name].label)
            return back(f"/?connect={name}")
        return back("/")

    def disconnect(request: Request):
        name = request.path_params["name"]
        app.clients.pop(name, None)
        st.delete_setting(f"conn.{name}")
        app.vault.delete(name)
        return back("/")

    def reconnect(request: Request):
        """Forget the login but keep what you typed (the Client ID), and open the connect form again."""
        name = request.path_params["name"]
        st.set_setting(f"prefill.{name}", st.get_setting(f"conn.{name}") or {})
        app.clients.pop(name, None)
        st.delete_setting(f"conn.{name}")
        app.vault.delete(name)
        return back(f"/?connect={name}#svc-{name}")

    def playlists(request: Request):
        src, dst = request.query_params["src"], request.query_params["dst"]
        if src == dst:
            return page(request, "error.html", message="Pick two different services.")
        try:
            pls = app.client(src).playlists()
            app.client(dst)
            app.save_tokens(src)
        except Exception as e:
            return page(request, "error.html", message=f"{type(e).__name__}: {e}")
        return page(request, "playlists.html", src=src, dst=dst, playlists=pls, library=transfer.LIBRARY)

    async def create_jobs(request: Request):
        form = await request.form()
        src, dst = form["src"], form["dst"]
        names = {pid: transfer.LIBRARY.get(pid) or form.get(f"name_{pid}", pid) for pid in form.getlist("playlist")}
        last = None
        for pid, name in names.items():
            last = st.create_job(src, pid, name, dst)
            app.submit(last, lambda j=last: transfer.plan(st, j, app.client(src), app.client(dst)), (src, dst))
        return back(f"/jobs/{last}" if len(names) == 1 else "/")

    def without_page(request: Request) -> str:
        """The current address without its page number, for the pager links."""
        params = urlencode([(k, v) for k, v in request.query_params.multi_items() if k != "page"])
        return request.url.path + ("?" + params if params else "")

    def paging(request: Request, per_page: int) -> tuple[int, int]:
        try:
            number = max(1, int(request.query_params.get("page", 1)))
        except ValueError:
            number = 1
        return number, (number - 1) * per_page

    def job(request: Request):
        job_id = request.path_params["id"]
        j = st.job(job_id)
        if not j:
            return page(request, "error.html", message="No such transfer.")
        status = request.query_params.get("status") or None
        query = request.query_params.get("q", "").strip()
        number, offset = paging(request, 100)
        items, total = st.item_page(job_id, status, query, 100, offset)
        provider = app.providers.get(j["dst"])
        result = json.loads(j["result"]) if j["result"] else None
        link = provider.link(j["dst_playlist"]) if result and j["dst_playlist"] and hasattr(provider, "link") else None
        return page(request, "job.html", job=j, counts=st.counts(job_id), items=items, status=status, q=query,
                    result=result, link=link, fix=remedy(j["error"], j, app.providers),
                    pager={"page": number, "per": 100, "total": total, "base": without_page(request)},
                    here=str(request.url.path) + ("?" + request.url.query if request.url.query else ""))

    def review(request: Request):
        job_id = request.path_params["id"]
        number, offset = paging(request, 50)
        items, total = st.item_page(job_id, "review", "", 50, offset)
        return page(request, "review.html", job=st.job(job_id), items=items,
                    pager={"page": number, "per": 50, "total": total, "base": without_page(request)},
                    here=str(request.url.path) + ("?" + request.url.query if request.url.query else ""))

    def safe_next(url: str | None, job_id: int) -> str:
        return url if url and url.startswith(f"/jobs/{job_id}") else f"/jobs/{job_id}"

    async def find(request: Request):
        """Search the destination yourself for one item, and pick any result."""
        job_id, pos = request.path_params["id"], request.path_params["pos"]
        j, it = st.job(job_id), st.item(job_id, request.path_params["pos"])
        if not j or not it:
            return page(request, "error.html", message="No such item.")
        nxt = safe_next(request.query_params.get("next"), job_id)
        if request.method == "POST":
            form = await request.form()
            if form.get("choice"):
                transfer.decide(st, job_id, pos, form["choice"])
                learn.retrain(st)
            return back(safe_next(form.get("next"), job_id))
        src = it["src"]
        query = request.query_params.get("q")
        error, results = None, None
        if query is not None:
            until = app.paused(j["dst"])
            if until:
                error = f"{app.providers[j['dst']].label} asked Reprise to wait until {datetime.fromtimestamp(until):%a %H:%M}."
            else:
                try:
                    results = await run_in_threadpool(transfer.search_yourself, st, job_id, pos, query,
                                                      app.client(j["dst"]))
                    app.count_requests()
                except Exception as e:
                    error = f"{type(e).__name__}: {e}"
        default = " ".join(x for x in [src.title, src.artists[0] if src.artists else ""] if x)
        return page(request, "find.html", job=j, item=it, q=query if query is not None else default,
                    results=results, error=error, next=nxt)

    async def save_review(request: Request):
        job_id = request.path_params["id"]
        form = await request.form()
        for key, choice in form.items():
            if key.startswith("pos_") and choice:
                transfer.decide(st, job_id, int(key[4:]), choice)
        learn.retrain(st)
        left = st.counts(job_id).get("review", 0)
        return back(f"/jobs/{job_id}/review" if left else f"/jobs/{job_id}")

    def apply_all(request: Request):
        """Add every transfer that is matched and not added yet (items still to check are left out)."""
        for j, c in [(j, st.counts(j["id"])) for j in st.jobs()]:
            if j["state"] in ("ready", "review") and c.get("matched"):
                app.submit(j["id"], lambda j=j: transfer.apply(st, j["id"], app.client(j["dst"])), (j["dst"],))
        return back("/")

    def action(request: Request):
        job_id, what = request.path_params["id"], request.path_params["action"]
        j = st.job(job_id)
        if j is None:
            return back("/")
        if what == "delete":  # a running job notices it is gone at its next step and stops
            st.delete_job(job_id)
            return back("/")
        if what == "stop":
            if j["state"] in transfer.RUNNING:
                st.update_job(job_id, state="stopped" if j["state"] == "queued" else "stopping")
            return back(f"/jobs/{job_id}")
        dst = lambda: app.client(j["dst"])  # noqa: E731
        fn = {
            "apply": lambda: transfer.apply(st, job_id, dst()),
            "recheck": lambda: transfer.recheck(st, job_id, app.client(j["src"]), dst()),
            "replan": lambda: transfer.plan(st, job_id, app.client(j["src"]), dst()),
            "sync": lambda: transfer.sync(st, job_id, app.client(j["src"]), dst()),
            "undo": lambda: transfer.undo(st, job_id, dst()),
        }.get(what)
        if fn is None:
            return back(f"/jobs/{job_id}")
        # Adding and undoing only talk to the destination: a paused source must not block them.
        app.submit(job_id, fn, (j["dst"],) if what in ("apply", "undo") else (j["src"], j["dst"]))
        return back(f"/jobs/{job_id}")

    def quit_(request: Request):
        """Lets a newly started Reprise replace this one (see cli.py). Only local, same-site requests get here."""
        threading.Timer(0.3, os._exit, (0,)).start()  # every database write is already committed
        return PlainTextResponse("bye")

    async def sync_settings(request: Request):
        job_id = request.path_params["id"]
        j = st.job(job_id)
        form = await request.form()
        mode = form.get("mode") if form.get("mode") in ("oneway", "twoway") else None
        every = form.get("every") if form.get("every") in transfer.EVERY else "daily"
        if not j:
            return back("/")
        if mode is None:
            st.update_job(job_id, sync_mode=None, next_sync=None)
        else:
            # Turning sync on (or changing direction) runs it soon; a new schedule counts from the last run.
            soon = j["sync_mode"] != mode or not j["next_sync"]
            nxt = time.time() + 5 if soon else (j["last_sync"] or time.time()) + transfer.EVERY[every]
            if mode == "twoway" and j["sync_mode"] != "twoway":
                st.clear_baseline(job_id)  # a fresh start: the first two-way run only adds, never removes
            st.update_job(job_id, sync_mode=mode, sync_every=every, next_sync=nxt)
        return back(f"/jobs/{job_id}")

    async def convert(request: Request):
        """Convert a link: pasted here, shared from a phone, or sent by the bookmarklet (go=1 opens the result
        directly when exactly one service has it for sure)."""
        q = request.query_params
        text = " ".join(q.get(k, "") for k in ("url", "text")).strip()
        base = config.base_url(request.url.port or 8765)
        ctx = {"text": text, "history": st.flips(), "connected": app.connected(),
               "bookmarklet": f"javascript:location.href='{base}/flip?go=1&url='+encodeURIComponent(location.href)"}
        if not text:
            return page(request, "flip.html", **ctx)
        connected = [n for n, on in app.connected().items() if on]
        try:
            result = await run_in_threadpool(flip.run, st, app.providers, app.client, connected, text, app.paused)
        except Exception as e:
            return page(request, "flip.html", **ctx, error=str(e) if isinstance(e, (ValueError, LookupError))
                        else f"{type(e).__name__}: {e}")
        finally:
            for name in list(app.clients):
                app.save_tokens(name)
            app.count_requests()
        if q.get("go") and len(result.sure) == 1:
            return RedirectResponse(result.results[result.sure[0]].best.url, status_code=303)
        ctx["history"] = st.flips()  # now with this link
        return page(request, "flip.html", **ctx, flip=result, share=flip.all_links(result, app.providers))

    async def flip_answer(request: Request):
        """Your pick for an uncertain conversion: remembered, so the next time it is sure."""
        form = await request.form()
        item = st.cached(f"link:{form['service']}:{form['kind']}:{form['id']}", float("inf"))
        mem = st.remembered(item_from_dict(item), form["dst"]) if item else None
        if mem:
            src, (m, _) = item_from_dict(item), mem
            chosen = next((c.item for c in m.candidates if c.item.id == form["choice"]), None)
            answer = Match("matched", chosen, m.candidates) if chosen else Match("missing", None, m.candidates)
            st.remember(src, form["dst"], answer, "user")
            transfer._learn(st, src, answer)
            learn.retrain(st)
        return back("/flip?" + urlencode({"url": form.get("url", "")}))

    def flip_mark(request: Request):
        key, what = request.path_params["key"], request.path_params["what"]
        if what == "favorite":
            st.favorite_flip(key)
        elif what == "forget":
            st.forget_flip(key)
        return back("/flip")

    def health(request: Request):
        return PlainTextResponse("ok")

    def report(request: Request):
        job_id = request.path_params["id"]
        return PlainTextResponse(transfer.report_csv(st, job_id), media_type="text/csv", headers={
            "Content-Disposition": f'attachment; filename="reprise-{job_id}.csv"'})

    async def settings(request: Request):
        if request.method == "POST":
            form = await request.form()
            prefs = asdict(st.prefs())
            for f in fields(Prefs):
                if f.type == "bool":
                    prefs[f.name] = f.name in form
                elif f.name in form:
                    value = form[f.name]
                    prefs[f.name] = min(1.0, max(0.0, float(value))) if f.type == "float" else value
            st.set_setting("prefs", prefs)
            return back("/settings?saved=1")
        return page(request, "settings.html", prefs=asdict(st.prefs()), saved="saved" in request.query_params,
                    model=st.get_setting("model"), answers=len(st.answered_tracks()), minimum=learn.MIN_ANSWERS)

    return LocalOnly(Starlette(routes=[
        Route("/", index),
        Route("/health", health),
        Route("/connect/{name}", connect, methods=["POST"]),
        Route("/disconnect/{name}", disconnect, methods=["POST"]),
        Route("/reconnect/{name}", reconnect, methods=["POST"]),
        Route("/callback", callback),
        Route("/playlists", playlists),
        Route("/jobs", create_jobs, methods=["POST"]),
        Route("/jobs/apply-all", apply_all, methods=["POST"]),
        Route("/jobs/{id:int}", job),
        Route("/jobs/{id:int}/review", review),
        Route("/jobs/{id:int}/find/{pos:int}", find, methods=["GET", "POST"]),
        Route("/jobs/{id:int}/review", save_review, methods=["POST"]),
        Route("/jobs/{id:int}/report.csv", report),
        Route("/jobs/{id:int}/sync-settings", sync_settings, methods=["POST"]),
        Route("/jobs/{id:int}/{action:str}", action, methods=["POST"]),
        Route("/flip", convert),
        Route("/flip/answer", flip_answer, methods=["POST"]),
        Route("/flip/{key}/{what:str}", flip_mark, methods=["POST"]),
        Route("/settings", settings, methods=["GET", "POST"]),
        Route("/quit", quit_, methods=["POST"]),
    ]), config)
