"""Live-test bugs: TIDAL request shapes, one failing item, services refusing, old databases."""

import sqlite3
from datetime import datetime, timedelta

import httpx

from reprise import transfer
from reprise.models import Playlist
from reprise.store import Store
from test_transfer import T


def tidal_with(handler):
    from reprise.providers.tidal import Tidal

    t = Tidal("id", tokens={"access_token": "AT", "refresh_token": "RT",
                            "expires_at": (datetime.now() + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")})
    def with_profile(request):  # Minim looks up the user's country once
        if "/users" in request.url.path:
            return httpx.Response(200, json={"data": {"id": "1", "type": "users", "attributes": {"country": "BE"}}})
        return handler(request)

    t.api.http._transport = httpx.MockTransport(with_profile)
    return t


def test_tidal_isrc_lookup_and_search_use_the_current_api():
    seen = []

    def handler(request):
        seen.append(request.url)
        if request.url.path == "/v2/searchResults":
            kind = request.url.params["include"]
            return httpx.Response(200, json={
                "data": [{"id": "opaque", "type": "searchResults", "relationships": {
                    kind: {"data": [{"id": "7", "type": kind}, {"id": "9", "type": kind}]}}}],
                "included": [{"id": "9", "type": "artists", "attributes": {"name": "Silence"}},
                             {"id": "7", "type": "artists", "attributes": {"name": "Silence"}}]})
        return httpx.Response(200, json={"data": [], "included": []})

    t = tidal_with(handler)
    t.by_isrc(" usrc17607839 ")
    assert seen[-1].path == "/v2/tracks" and seen[-1].params["filter[isrc]"] == "USRC17607839"

    artists = t.search_artists("Rêve Lucide / Silence")
    search = next(u for u in seen if u.path == "/v2/searchResults")
    assert search.params["filter[query]"] == "Rêve Lucide / Silence" and search.params["countryCode"] == "BE"
    assert [a.id for a in artists] == ["7", "9"]  # TIDAL's relevance order

    t.search("Sweaters Ivan B")
    assert seen[-1].path == "/v2/tracks" and seen[-1].params.get_list("filter[id]") == ["7", "9"]  # hydrated by id


class Flaky:
    name, label = "dst", "Destination"

    def __init__(self, fail_titles=(), error="400 Bad Request (X) broken"):
        self.fail_titles, self.error = set(fail_titles), error

    def by_isrc(self, isrc):
        return []

    def search(self, q):
        if any(t in q for t in self.fail_titles) or "*" in self.fail_titles:
            raise RuntimeError(self.error)
        return []


class Source:
    name, label = "src", "Source"

    def __init__(self, n):
        self.tracks = [T("src", str(i), f"Song {i}", "A") for i in range(n)]

    def playlist(self, pid):
        return Playlist(pid, pid)

    def playlist_tracks(self, pid):
        return self.tracks


def run(tmp_path, dst, n=4):
    store = Store(tmp_path / "t.db")
    job = store.create_job("src", "p", "P", "dst")
    try:
        transfer.plan(store, job, Source(n), dst)
    except transfer.Stopped as e:
        return store, job, str(e)
    return store, job, None


def test_one_failing_item_does_not_end_the_transfer(tmp_path):
    store, job, stopped = run(tmp_path, Flaky(["Song 1"]))
    assert stopped is None and store.job(job)["state"] == "ready"
    failed = [i for i in store.items(job) if i["decided_by"] == "error"]
    assert [i["src"].title for i in failed] == ["Song 1"] and "broken" in failed[0]["note"]
    assert "1 item could not be checked" in store.job(job)["notes"]
    assert store.remembered(failed[0]["src"], "dst") is None  # not remembered: retried next time


def test_repeated_errors_and_refusals_stop_the_job(tmp_path):
    _, _, stopped = run(tmp_path, Flaky(["*"]), n=10)
    assert stopped and "5 errors in a row" in stopped
    (tmp_path / "x").mkdir()
    store, job, stopped = run(tmp_path / "x", Flaky(["*"], "403 Forbidden blocked"), n=10)
    assert "refused the request (403)" in stopped
    assert len(store.items(job)) == 0  # stopped at the first refusal, nothing more was tried


def test_old_database_gets_the_new_columns(tmp_path):
    path = tmp_path / "old.db"
    db = sqlite3.connect(path)
    db.executescript("""
      CREATE TABLE jobs (id INTEGER PRIMARY KEY, src TEXT NOT NULL, src_playlist TEXT NOT NULL, name TEXT NOT NULL,
        dst TEXT NOT NULL, dst_playlist TEXT, created_playlist INTEGER NOT NULL DEFAULT 0,
        state TEXT NOT NULL DEFAULT 'planning', done INTEGER NOT NULL DEFAULT 0, total INTEGER NOT NULL DEFAULT 0,
        error TEXT, created_at TEXT NOT NULL);
      CREATE TABLE items (job_id INTEGER NOT NULL, pos INTEGER NOT NULL, src TEXT NOT NULL, status TEXT NOT NULL,
        best TEXT, candidates TEXT NOT NULL, decided_by TEXT NOT NULL DEFAULT 'auto', PRIMARY KEY (job_id, pos));
    """)
    db.close()
    store = Store(path)
    cols = {r[1] for r in store.db.execute("PRAGMA table_info(items)")}
    assert "note" in cols and {"notes", "meta"} <= {r[1] for r in store.db.execute("PRAGMA table_info(jobs)")}


def test_busy_port_is_detected_before_opening_the_browser():
    import socket

    from reprise.cli import port_free

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        port = s.getsockname()[1]
        assert port_free(port) is False
    assert port_free(port) is True


def test_stop_interrupted_jobs_and_history(tmp_path):
    from starlette.testclient import TestClient

    from reprise.web import build
    from test_transfer import Dst, Src

    store = Store(tmp_path / "t.db")
    stale = store.create_job("src", "p", "Left running", "dst")
    store.update_job(stale, state="planning")
    c = TestClient(build(store, {"src": Src, "dst": Dst}), base_url="http://127.0.0.1:8765")  # a restart
    assert store.job(stale)["state"] == "interrupted"
    assert "Start again" in c.get(f"/jobs/{stale}").text

    # Stop: a waiting job stops at once, a running one at its next step.
    waiting = store.create_job("src", "q", "Waiting", "dst")
    store.update_job(waiting, state="queued")
    c.post(f"/jobs/{waiting}/stop")
    assert store.job(waiting)["state"] == "stopped"
    running = store.create_job("src", "r", "Running", "dst")
    store.update_job(running, state="planning")
    c.post(f"/jobs/{running}/stop")
    assert store.job(running)["state"] == "stopping"
    try:
        transfer.plan(store, running, Source(3), Flaky())
        raise AssertionError("should have stopped")
    except transfer.StoppedByYou:
        pass

    # Remove from history, from the list.
    assert "Remove from history" in c.get(f"/jobs/{stale}").text
    c.post(f"/jobs/{stale}/delete")
    assert store.job(stale) is None and "Left running" not in c.get("/").text


def test_quit_only_from_reprise_itself(tmp_path, monkeypatch):
    from starlette.testclient import TestClient

    from reprise import web

    exits = []
    monkeypatch.setattr(web.threading, "Timer", lambda delay, fn, args: type("T", (), {"start": lambda s: exits.append(args)})())
    c = TestClient(web.build(Store(tmp_path / "t.db"), {}), base_url="http://127.0.0.1:8765")
    assert c.post("/quit", headers={"origin": "https://evil.example"}).status_code == 403 and exits == []
    assert c.post("/quit").status_code == 200 and exits == [(0,)]


def test_quota_names_the_right_service_and_pauses_it(tmp_path):
    import time

    from starlette.testclient import TestClient

    from reprise.providers._http import TooLongToWait
    from reprise.web import App, build
    from test_transfer import Dst, Src

    class Spotify(Source):
        name, label = "spotify", "Spotify"

    class Tidal(Flaky):
        name, label = "tidal", "TIDAL"

    quota = TooLongToWait("429 api.spotify.com asks to wait about 23 h 16 min", "api.spotify.com",
                          time.time() + 1396 * 60)

    class SpotifyRefuses(Tidal):
        def search(self, q):
            raise quota

    store = Store(tmp_path / "t.db")
    job = store.create_job("spotify", "p", "P", "tidal")
    try:
        transfer.plan(store, job, Spotify(2), SpotifyRefuses())
        raise AssertionError("should stop")
    except transfer.Stopped as e:
        assert str(e).startswith("Spotify refused the request (429)")  # not TIDAL
        stopped = e

    providers = {"spotify": Src, "tidal": Dst}
    app = App(store, providers)
    app.remember_pause(stopped)
    assert app.paused("spotify") and not app.paused("tidal")

    c = TestClient(build(store, providers), base_url="http://127.0.0.1:8765")
    store.set_setting("conn.spotify", {"token": "ok"})
    store.set_setting("conn.tidal", {"token": "ok"})
    c.post("/jobs", data={"src": "spotify", "dst": "tidal", "playlist": "Mix", "name_Mix": "Mix"})
    new = store.jobs()[0]
    assert new["state"] == "failed" and "asked Reprise to wait until" in new["error"] and "23 h" in new["error"]
    assert "paused until" in c.get("/").text


def test_adding_works_while_the_source_is_paused(tmp_path, monkeypatch):
    import time

    from starlette.testclient import TestClient

    from reprise.web import build
    from test_transfer import Dst, Src, wait

    store = Store(tmp_path / "t.db")
    c = TestClient(build(store, {"src": Src, "dst": Dst}), base_url="http://127.0.0.1:8765")
    c.post("/connect/src", data={"token": "ok"})
    c.post("/connect/dst", data={"token": "ok"})
    monkeypatch.setattr(Src, "lists", {"Mix": [T("src", "1", "Song", "A", "ISRC1")]})
    monkeypatch.setattr(Dst, "lists", {})
    c.post("/jobs", data={"src": "src", "dst": "dst", "playlist": "Mix", "name_Mix": "Mix"})
    wait(c, store, 1)
    store.set_setting("paused.src", time.time() + 3600)  # the source used up its quota after matching
    c.post("/jobs/1/apply")
    assert wait(c, store, 1, ("applied", "failed"))["state"] == "applied"
    c.post("/jobs/1/replan")
    assert "asked Reprise to wait" in store.job(1)["error"]  # re-reading the source is refused


def test_clear_ending_and_errors_with_a_fix(tmp_path, monkeypatch):
    from starlette.testclient import TestClient

    from reprise.web import build, explain_login_error, remedy
    from test_transfer import Dst, Src, wait

    monkeypatch.setattr(Src, "lists", {"Mix": [T("src", "1", "Song", "A", "ISRC1"), T("src", "2", "Oiseau", "Django")]})
    monkeypatch.setattr(Dst, "lists", {})
    monkeypatch.setattr(Dst, "link", classmethod(lambda cls, target: f"https://dst.example/{target}"), raising=False)
    store = Store(tmp_path / "t.db")
    c = TestClient(build(store, {"src": Src, "dst": Dst}), base_url="http://127.0.0.1:8765")
    c.post("/connect/src", data={"token": "ok"})
    c.post("/connect/dst", data={"token": "ok"})
    c.post("/jobs", data={"src": "src", "dst": "dst", "playlist": "Mix", "name_Mix": "Mix"})
    wait(c, store, 1)
    c.post("/jobs/1/apply")
    wait(c, store, 1, ("applied", "failed"))
    page = c.get("/jobs/1").text
    assert "Added 1 to Destination." in page and "1 missing" in page
    assert 'href="https://dst.example/Mix"' in page and "<title>✓ Mix · reprise</title>" in page

    job = {"src": "spotify", "dst": "tidal", "error": ""}
    providers = {"spotify": type("S", (), {"label": "Spotify"}), "tidal": type("T", (), {"label": "TIDAL"})}
    fix = remedy("ApiError: 401 the login expired and could not be renewed", job, providers)
    assert fix["action"] == "/reconnect/tidal" and fix["button"] == "Reconnect TIDAL"
    fix = remedy("Stopped: Spotify refused the request (403). Details: 403 Forbidden Check settings on "
                 "developer.spotify.com/dashboard, the user may not be registered.", job, providers)
    assert "User Management" in fix["text"]
    assert remedy("ValueError: something else", job, providers) is None
    assert "declined" in explain_login_error(RuntimeError("access_denied"), "Spotify")

    # Reconnect keeps what was typed and opens the form again
    store.set_setting("conn.dst", {"token": "ok"})
    c.post("/reconnect/dst")
    home = c.get("/?connect=dst").text
    assert 'id="svc-dst" open' in home and 'value="ok"' in home
