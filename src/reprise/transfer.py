"""Transfer workflow: plan (dry run), review, apply, recheck, undo."""

from __future__ import annotations

import csv
import io
import json
from typing import Protocol

import httpx

from . import learn
from .matcher import Catalog, compare, compare_album, compare_artist, find
from .musicbrainz import MusicBrainz
from .models import ALBUMS, ARTISTS, LIKED, Album, Artist, Candidate, Item, Match, Playlist, Track, item_from_dict
from .normalize import fold
from .store import Store

LIBRARY = {LIKED: "Liked songs", ALBUMS: "Saved albums", ARTISTS: "Followed artists"}


class Provider(Catalog, Protocol):
    name: str
    label: str

    def playlists(self) -> list[Playlist]: ...
    def playlist_tracks(self, playlist_id: str) -> list[Track]: ...
    def saved_albums(self) -> list[Album]: ...
    def followed_artists(self) -> list[Artist]: ...
    def create_playlist(self, name: str, description: str) -> str: ...
    def add_tracks(self, playlist_id: str, track_ids: list[str]) -> None: ...
    def save_albums(self, ids: list[str]) -> None: ...
    def follow_artists(self, ids: list[str]) -> None: ...
    def delete_playlist(self, playlist_id: str) -> None: ...


def _list(p: Provider, source: str) -> list[Item]:
    if source == ALBUMS:
        return p.saved_albums()
    if source == ARTISTS:
        return p.followed_artists()
    return p.playlist_tracks(source)


def _add(p: Provider, target: str, ids: list[str]) -> None:
    if target == ALBUMS:
        p.save_albums(ids)
    elif target == ARTISTS:
        p.follow_artists(ids)
    else:
        p.add_tracks(target, ids)


def _learn(store: Store, src: Item, m: Match) -> None:
    """Remember which destination artist id is the same person as each source artist id."""
    if m.status != "matched" or not m.best or isinstance(src, Artist):
        return
    best_ids = dict(zip(map(fold, m.best.artists), m.best.artist_ids))
    for name, aid in zip(src.artists, src.artist_ids):
        if aid and best_ids.get(fold(name)):
            store.learn_artist(src.service, aid, m.best.service, best_ids[fold(name)])


class Remembering:
    """A provider whose slow, stable answers (an artist's tracks and albums) are kept a week in the
    database: re-running a transfer does not spend request quota asking them again."""

    CACHED = ("artist_tracks", "artist_albums")
    MAX_AGE = 7 * 24 * 3600

    def __init__(self, provider, store: Store):
        self._p, self._store = provider, store

    def __getattr__(self, name):
        attr = getattr(self._p, name)
        if name not in self.CACHED:
            return attr

        def cached(*args):
            key = f"{self._p.name}:{name}:" + "\x1f".join(map(str, args))
            hit = self._store.cached(key, self.MAX_AGE)
            if hit is None:
                value = attr(*args)
                self._store.cache(key, [v.to_dict() if hasattr(v, "to_dict") else v for v in value])
                return value
            return [item_from_dict(v) if isinstance(v, dict) else v for v in hit]

        return cached


def _matcher(store: Store, src: Provider, dst: Provider):
    """One matching function per job: settings, MusicBrainz and the learned model are loaded once."""
    prefs = store.prefs()
    src, dst = Remembering(src, store), Remembering(dst, store)
    bridge = MusicBrainz(store) if prefs.musicbrainz else None
    if prefs.learn:
        learn.retrain(store)  # from all answers so far, with the current labeling rules
    model = learn.load(store)

    def match(item: Item) -> Match:
        known = store.known_artist(item.service, item.id, dst.name) if isinstance(item, Artist) else None
        return find(item, dst, prefs, src_catalog=src, known_artist=known, bridge=bridge, model=model)

    return match


STOP_AFTER = 5  # errors in a row before a job gives up
REFUSED = ("401", "403", "429")  # the service refuses us: stop at once instead of insisting


class Stopped(RuntimeError):
    """The job stopped on purpose; the message says why and what to do."""


class StoppedByYou(Stopped):
    pass


RUNNING = ("queued", "planning", "adding", "stopping")


def _check(store: Store, job_id: int) -> None:
    """Called between steps: stop when you pressed Stop or removed the transfer."""
    job = store.job(job_id)
    if job is None or job["state"] == "stopping":
        raise StoppedByYou("Stopped by you.")


def _attempt(match, item: Item, services: tuple, errors: list[str]) -> tuple[Match, str | None]:
    """Match one item. A failure is recorded on the item instead of ending the transfer."""
    try:
        m = match(item)
    except Exception as e:
        msg = f"{type(e).__name__}: {e}"
        if str(e)[:3] in REFUSED:
            who = next((p.label for p in services if p.name in str(e).lower()), services[-1].label)
            raise Stopped(f"{who} refused the request ({str(e)[:3]}), so Reprise stopped to avoid making it "
                          f"worse. Details: {e}") from e
        errors.append(msg)
        if len(errors) >= STOP_AFTER:
            raise Stopped(f"Stopped after {STOP_AFTER} errors in a row. Last one: {msg}") from e
        return Match("missing", None, []), msg
    errors.clear()
    return m, None


def _finish_state(store: Store, job_id: int) -> str:
    failed = sum(i["decided_by"] == "error" for i in store.items(job_id))
    store.update_job(job_id, notes=f"{failed} item{'s' * (failed > 1)} could not be checked. "
                                   "Use Search missing again." if failed else None)
    return "review" if store.counts(job_id).get("review") else "ready"


def _cover(covers: list, max_bytes: int) -> bytes | None:
    """The largest JPEG cover that fits the destination's size limit."""
    for url, _ in sorted(covers, key=lambda c: c[1] or 0, reverse=True):
        data = httpx.get(url, timeout=20, follow_redirects=True).content
        if data.startswith(b"\xff\xd8") and len(data) <= max_bytes:
            return data
    return None


def copy_details(store: Store, job_id: int, dst: Provider) -> None:
    """Copy the description (at creation) and the custom cover of the source playlist. Failures become notes."""
    job = store.job(job_id)
    covers = json.loads(job["meta"] or "{}").get("covers") or []
    if not covers:
        return
    if not hasattr(dst, "set_cover"):
        store.update_job(job_id, notes=f"{dst.label} does not support custom playlist covers.")
        return
    try:
        jpeg = _cover(covers, dst.cover_max_bytes)
        if jpeg is None:
            store.update_job(job_id, notes="The cover was not copied: no JPEG small enough for the destination.")
        else:
            dst.set_cover(job["dst_playlist"], jpeg)
    except Exception as e:  # the tracks are already there; a missing cover is not worth failing the transfer
        store.update_job(job_id, notes=f"The cover was not copied: {type(e).__name__}: {e}")


def plan(store: Store, job_id: int, src: Provider, dst: Provider) -> None:
    """Match every source item. Writes nothing to the destination service."""
    job = store.job(job_id)
    if job["src_playlist"] not in LIBRARY and hasattr(src, "playlist"):
        info = src.playlist(job["src_playlist"])
        store.update_job(job_id, meta=json.dumps({"description": info.description, "covers": info.covers}))
    items = _list(src, job["src_playlist"])
    _check(store, job_id)  # a Stop pressed while the source list was loading
    store.update_job(job_id, state="planning", total=len(items), done=0, error=None)
    match, errors = _matcher(store, src, dst), []
    for pos, item in enumerate(items):
        _check(store, job_id)
        mem = store.remembered(item, dst.name)
        # Reuse what is settled (a match, or your answer). Uncertain and missing items are matched again:
        # the catalog or Reprise's matching may have improved since.
        if mem and (mem[1] == "user" or mem[0].status == "matched"):
            m, by = mem
        else:
            m, error = _attempt(match, item, (src, dst), errors)
            if error:
                store.put_item(job_id, pos, item, m, "error", error)
                store.update_job(job_id, done=pos + 1)
                continue
            by = "auto"
            item = m.source or item
            store.remember(item, dst.name, m, by)
            _learn(store, item, m)
        store.put_item(job_id, pos, item, m, by)
        store.update_job(job_id, done=pos + 1)
    store.update_job(job_id, state=_finish_state(store, job_id))


def recheck(store: Store, job_id: int, src: Provider, dst: Provider) -> None:
    """Search again for items that were missing or uncertain (catalogs change)."""
    todo = [i for i in store.items(job_id) if i["status"] != "matched" and i["decided_by"] in ("auto", "error")]
    _check(store, job_id)
    store.update_job(job_id, state="planning", total=len(todo), done=0, error=None)
    match, errors = _matcher(store, src, dst), []
    for n, it in enumerate(todo, 1):
        _check(store, job_id)
        m, error = _attempt(match, it["src"], (src, dst), errors)
        if error:
            store.put_item(job_id, it["pos"], it["src"], m, "error", error)
            store.update_job(job_id, done=n)
            continue
        store.remember(it["src"], dst.name, m, "auto")
        _learn(store, it["src"], m)
        store.put_item(job_id, it["pos"], it["src"], m, "auto")
        store.update_job(job_id, done=n)
    store.update_job(job_id, state=_finish_state(store, job_id))


def search_yourself(store: Store, job_id: int, pos: int, query: str, dst: Provider) -> list[Candidate]:
    """Your own search on the destination. Results are scored and explained like automatic candidates, but
    any of them can be picked: you have the last word. They join the item's candidates so decide() works."""
    it = store.item(job_id, pos)
    src, prefs = it["src"], store.prefs()
    if not query.strip():
        return []
    if isinstance(src, Album):
        found = [compare_album(src, a, prefs) for a in dst.search_albums(query)]
    elif isinstance(src, Artist):
        found = [compare_artist(src, a, None, False) for a in dst.search_artists(query)]
    else:
        found = [compare(src, t) for t in dst.search(query)]
    known = {c.item.id for c in it["candidates"]}
    candidates = it["candidates"] + [c for c in found if c.item.id not in known]
    store.put_item(job_id, pos, src, Match(it["status"], it["best"], candidates), it["decided_by"], it["note"])
    return sorted(found, key=lambda c: c.score, reverse=True)


def decide(store: Store, job_id: int, pos: int, choice: str) -> None:
    """User decision for one item: a candidate id, or "none" for no match."""
    job = store.job(job_id)
    it = store.item(job_id, pos)
    if choice == "none":
        m = Match("missing", None, it["candidates"])
    else:
        m = Match("matched", next(c.item for c in it["candidates"] if c.item.id == choice), it["candidates"])
    store.put_item(job_id, pos, it["src"], m, "user")
    store.remember(it["src"], job["dst"], m, "user")
    _learn(store, it["src"], m)
    if job["state"] == "review":
        store.update_job(job_id, state=_finish_state(store, job_id))


def apply(store: Store, job_id: int, dst: Provider) -> int:
    """Write matched items to the destination, skipping what is already there. Returns how many were added."""
    job, prefs = store.job(job_id), store.prefs()
    picks = [i["best"] for i in store.items(job_id, "matched")]
    matched = len(picks)
    if prefs.dedupe or job["src_playlist"] in LIBRARY:
        picks = _unique(picks)
    target, created, fresh = job["dst_playlist"], bool(job["created_playlist"]), False
    if job["src_playlist"] in LIBRARY:
        target = job["src_playlist"]
    _check(store, job_id)
    store.update_job(job_id, state="adding", total=len(picks), done=0, error=None)
    if target:
        # Skip what is already there: the same id, or the same recording under another id (one song liked from
        # two sources can match two copies of it on the destination, a single and the album version).
        present = _list(dst, target)
        ids_there, isrcs_there = {x.id for x in present}, {_isrc(x) for x in present} - {""}
        picks = [p for p in picks if p.id not in ids_there and _isrc(p) not in isrcs_there]
    else:
        description = json.loads(job["meta"] or "{}").get("description") or ""
        target = dst.create_playlist(job["name"], description)
        created = fresh = True
    ids = [p.id for p in picks]
    store.update_job(job_id, dst_playlist=target, created_playlist=int(created), total=len(ids))
    for k in range(0, len(ids), 100):  # in steps, so the page can show progress and Stop works
        _check(store, job_id)
        _add(dst, target, ids[k:k + 100])
        store.update_job(job_id, done=min(k + 100, len(ids)))
    if fresh:
        copy_details(store, job_id, dst)
    counts = store.counts(job_id)
    store.update_job(job_id, state="applied", result=json.dumps({
        "added": len(ids), "already": matched - len(ids), "missing": counts.get("missing", 0),
        "review": counts.get("review", 0)}))
    return len(ids)


def _isrc(item: Item) -> str:
    return (getattr(item, "isrc", None) or "").upper()


def _unique(picks: list[Item]) -> list[Item]:
    """First occurrence of each destination item and of each recording (ISRC)."""
    seen: set[str] = set()
    out = []
    for p in picks:
        keys = {p.id, _isrc(p)} - {""}
        if not keys & seen:
            out.append(p)
        seen |= keys
    return out


def undo(store: Store, job_id: int, dst: Provider) -> None:
    """Delete the playlist this job created. Never touches playlists it did not create."""
    job = store.job(job_id)
    if job["created_playlist"] and job["dst_playlist"] not in (None, *LIBRARY):
        dst.delete_playlist(job["dst_playlist"])
    store.update_job(job_id, state="undone", dst_playlist=None, created_playlist=0)


def report_csv(store: Store, job_id: int) -> str:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["position", "kind", "status", "decided_by", "title", "artists", "code", "match_title",
                "match_artists", "match_quality", "match_url", "score", "reasons"])
    for i in store.items(job_id):
        s, b = i["src"], i["best"]
        top = i["candidates"][0] if i["candidates"] else None
        code = getattr(s, "isrc", None) or getattr(s, "upc", None) or ""
        w.writerow([i["pos"] + 1, s.kind, i["status"], i["decided_by"], s.title, ", ".join(s.artists), code,
                    b.title if b else "", ", ".join(b.artists) if b else "", b.quality_label if b else "",
                    b.url if b else "", top.score if top else "", "; ".join(top.reasons) if top else ""])
    return out.getvalue()
