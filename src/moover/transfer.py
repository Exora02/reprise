"""Transfer workflow: plan (dry run), review, apply, recheck, undo."""

from __future__ import annotations

import csv
import io
from typing import Protocol

from .matcher import Catalog, find
from .models import LIKED, Match, Playlist, Track
from .store import Store


class Provider(Catalog, Protocol):
    name: str
    label: str

    def playlists(self) -> list[Playlist]: ...
    def playlist_tracks(self, playlist_id: str) -> list[Track]: ...
    def create_playlist(self, name: str, description: str) -> str: ...
    def add_tracks(self, playlist_id: str, track_ids: list[str]) -> None: ...
    def delete_playlist(self, playlist_id: str) -> None: ...


def _finish_state(store: Store, job_id: int) -> str:
    return "review" if store.counts(job_id).get("review") else "ready"


def plan(store: Store, job_id: int, src: Provider, dst: Provider) -> None:
    """Match every source track. Writes nothing to the destination service."""
    job, prefs = store.job(job_id), store.prefs()
    tracks = src.playlist_tracks(job["src_playlist"])
    store.update_job(job_id, state="planning", total=len(tracks), done=0, error=None)
    for pos, t in enumerate(tracks):
        mem = store.remembered(t, dst.name)
        if mem:
            m, by = mem
        else:
            m, by = find(t, dst, prefs), "auto"
            store.remember(t, dst.name, m, by)
        store.put_item(job_id, pos, t, m, by)
        store.update_job(job_id, done=pos + 1)
    store.update_job(job_id, state=_finish_state(store, job_id))


def recheck(store: Store, job_id: int, dst: Provider) -> None:
    """Search again for tracks that were missing or uncertain (catalogs change)."""
    prefs = store.prefs()
    todo = [i for i in store.items(job_id) if i["status"] != "matched" and i["decided_by"] == "auto"]
    store.update_job(job_id, state="planning", total=len(todo), done=0, error=None)
    for n, item in enumerate(todo, 1):
        m = find(item["src"], dst, prefs)
        store.remember(item["src"], dst.name, m, "auto")
        store.put_item(job_id, item["pos"], item["src"], m, "auto")
        store.update_job(job_id, done=n)
    store.update_job(job_id, state=_finish_state(store, job_id))


def decide(store: Store, job_id: int, pos: int, choice: str) -> None:
    """User decision for one item: a candidate track id, or "none" for no match."""
    job = store.job(job_id)
    item = next(i for i in store.items(job_id) if i["pos"] == pos)
    if choice == "none":
        m = Match("missing", None, item["candidates"])
    else:
        best = next(c.track for c in item["candidates"] if c.track.id == choice)
        m = Match("matched", best, item["candidates"])
    store.put_item(job_id, pos, item["src"], m, "user")
    store.remember(item["src"], job["dst"], m, "user")
    if job["state"] == "review":
        store.update_job(job_id, state=_finish_state(store, job_id))


def apply(store: Store, job_id: int, dst: Provider) -> int:
    """Write matched tracks to the destination. Returns how many tracks were added."""
    job, prefs = store.job(job_id), store.prefs()
    ids = [i["best"].id for i in store.items(job_id, "matched")]
    if prefs.dedupe:
        ids = list(dict.fromkeys(ids))
    target, created = job["dst_playlist"], bool(job["created_playlist"])
    if job["src_playlist"] == LIKED:
        target = LIKED
    if target:
        existing = {t.id for t in dst.playlist_tracks(target)}
        ids = [i for i in ids if i not in existing]
    else:
        target = dst.create_playlist(job["name"], "Transferred with moover")
        created = True
    store.update_job(job_id, dst_playlist=target, created_playlist=int(created))
    dst.add_tracks(target, ids)
    store.update_job(job_id, state="applied")
    return len(ids)


def undo(store: Store, job_id: int, dst: Provider) -> None:
    """Delete the playlist this job created. Never touches playlists it did not create."""
    job = store.job(job_id)
    if job["created_playlist"] and job["dst_playlist"] and job["dst_playlist"] != LIKED:
        dst.delete_playlist(job["dst_playlist"])
    store.update_job(job_id, state="undone", dst_playlist=None, created_playlist=0)


def report_csv(store: Store, job_id: int) -> str:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["position", "status", "decided_by", "title", "artists", "isrc", "match_title",
                "match_artists", "match_quality", "match_url", "score", "reasons"])
    for i in store.items(job_id):
        s, b = i["src"], i["best"]
        top = i["candidates"][0] if i["candidates"] else None
        w.writerow([i["pos"] + 1, i["status"], i["decided_by"], s.title, ", ".join(s.artists), s.isrc or "",
                    b.title if b else "", ", ".join(b.artists) if b else "", b.quality_label if b else "",
                    b.url if b else "", top.score if top else "", "; ".join(top.reasons) if top else ""])
    return out.getvalue()
