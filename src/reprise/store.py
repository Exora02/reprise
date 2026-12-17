"""SQLite state: transfer jobs, their items, and remembered match decisions."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from .models import Candidate, Item, Match, Prefs, item_from_dict
from .normalize import fold

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY,
  src TEXT NOT NULL, src_playlist TEXT NOT NULL, name TEXT NOT NULL,
  dst TEXT NOT NULL, dst_playlist TEXT, created_playlist INTEGER NOT NULL DEFAULT 0,
  state TEXT NOT NULL DEFAULT 'planning', done INTEGER NOT NULL DEFAULT 0, total INTEGER NOT NULL DEFAULT 0,
  error TEXT, notes TEXT, meta TEXT, result TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS items (
  job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE, pos INTEGER NOT NULL,
  src TEXT NOT NULL, status TEXT NOT NULL, best TEXT, candidates TEXT NOT NULL,
  decided_by TEXT NOT NULL DEFAULT 'auto', note TEXT,
  PRIMARY KEY (job_id, pos)
);
-- One row per (source track, destination service): never ask the same question twice.
CREATE TABLE IF NOT EXISTS matches (
  src_service TEXT NOT NULL, src_id TEXT NOT NULL, dst_service TEXT NOT NULL,
  status TEXT NOT NULL, best TEXT, candidates TEXT NOT NULL, decided_by TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (src_service, src_id, dst_service)
);
-- Artist ids learned from matched tracks and albums: the strongest evidence for artist matching.
CREATE TABLE IF NOT EXISTS artist_map (
  src_service TEXT NOT NULL, src_id TEXT NOT NULL, dst_service TEXT NOT NULL, dst_id TEXT NOT NULL,
  seen INTEGER NOT NULL DEFAULT 1,
  PRIMARY KEY (src_service, src_id, dst_service, dst_id)
);
CREATE TABLE IF NOT EXISTS musicbrainz (isrc TEXT PRIMARY KEY, isrcs TEXT NOT NULL, fetched_at TEXT NOT NULL);
-- Slow, stable answers kept for a while to spare request quotas (an artist's tracks and albums).
CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, value TEXT NOT NULL, fetched_at REAL NOT NULL);
-- Two-way sync baseline: what each side held after the last sync, and which source item is which destination item.
CREATE TABLE IF NOT EXISTS sync_seen (
  job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE, side TEXT NOT NULL, item_id TEXT NOT NULL,
  PRIMARY KEY (job_id, side, item_id)
);
CREATE TABLE IF NOT EXISTS sync_pairs (
  job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE, src_id TEXT NOT NULL, dst_id TEXT NOT NULL,
  PRIMARY KEY (job_id, src_id, dst_id)
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
-- Links you converted: the source item, for the history list. The results themselves are in matches.
CREATE TABLE IF NOT EXISTS flips (
  key TEXT PRIMARY KEY, item TEXT NOT NULL, url TEXT NOT NULL, favorite INTEGER NOT NULL DEFAULT 0, at REAL NOT NULL
);
"""


def data_dir() -> Path:
    """Where Reprise keeps its database: REPRISE_HOME if set, else the usual place for app data on each system
    (an existing ~/.local/share/reprise is kept, so updating never loses anything)."""
    if os.environ.get("REPRISE_HOME"):
        path = Path(os.environ["REPRISE_HOME"])
    else:
        xdg = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "reprise"
        if sys.platform == "win32" and not xdg.exists():
            path = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "Reprise"
        elif sys.platform == "darwin" and not xdg.exists():
            path = Path.home() / "Library/Application Support/Reprise"
        else:
            path = xdg
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _dump_candidates(cands: list[Candidate]) -> str:
    return json.dumps([{"item": c.item.to_dict(), "score": c.score, "reasons": c.reasons, "features": c.features}
                       for c in cands])


def load_candidates(raw: str) -> list[Candidate]:
    return [Candidate(item_from_dict(c["item"]), c["score"], c["reasons"], c.get("features") or {})
            for c in json.loads(raw)]


def _dump(item: Item | None) -> str | None:
    return json.dumps(item.to_dict()) if item else None


def _load(raw: str | None) -> Item | None:
    return item_from_dict(json.loads(raw)) if raw else None


def _matches(raw_src: str, query: str) -> bool:
    item = json.loads(raw_src)
    text = fold(" ".join([item.get("title", ""), *item.get("artists", [])]))
    return all(word in text for word in fold(query).split())


def _key(src: Item) -> str:
    return f"{src.kind}:{src.id}"


class Store:
    def __init__(self, path: Path | str | None = None):
        self.path = None if path == ":memory:" else str(path or data_dir() / "reprise.db")
        self.db = sqlite3.connect(self.path or ":memory:", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.executescript(_SCHEMA)
        # Columns added after the first release: add them to existing databases.
        for table, column, kind in (("jobs", "notes", "TEXT"), ("jobs", "meta", "TEXT"), ("items", "note", "TEXT"),
                                    ("jobs", "result", "TEXT"), ("jobs", "sync_mode", "TEXT"),
                                    ("jobs", "sync_every", "TEXT"), ("jobs", "next_sync", "REAL"),
                                    ("jobs", "last_sync", "REAL")):
            if column not in {r[1] for r in self.db.execute(f"PRAGMA table_info({table})")}:
                self.db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
        self.lock = threading.Lock()

    def _exec(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        # Rows are fetched inside the lock: the connection is shared with the background worker.
        with self.lock, self.db:
            return self.db.execute(sql, args).fetchall()

    def _one(self, sql: str, args: tuple = ()) -> sqlite3.Row | None:
        rows = self._exec(sql, args)
        return rows[0] if rows else None

    # settings

    def get_setting(self, key: str, default=None):
        row = self._one("SELECT value FROM settings WHERE key = ?", (key,))
        return json.loads(row["value"]) if row else default

    def set_setting(self, key: str, value) -> None:
        self._exec("INSERT OR REPLACE INTO settings VALUES (?, ?)", (key, json.dumps(value)))

    def delete_setting(self, key: str) -> None:
        self._exec("DELETE FROM settings WHERE key = ?", (key,))

    def prefs(self) -> Prefs:
        return Prefs(**self.get_setting("prefs", {}))

    # jobs

    def create_job(self, src: str, src_playlist: str, name: str, dst: str) -> int:
        # Re-running a playlist that was already transferred updates the same target playlist.
        prev = self._one(
            "SELECT dst_playlist FROM jobs WHERE src = ? AND src_playlist = ? AND dst = ? AND dst_playlist IS NOT NULL "
            "AND state = 'applied' ORDER BY id DESC LIMIT 1", (src, src_playlist, dst))
        return self._one(
            "INSERT INTO jobs (src, src_playlist, name, dst, dst_playlist, created_at) VALUES (?, ?, ?, ?, ?, ?) "
            "RETURNING id", (src, src_playlist, name, dst, prev["dst_playlist"] if prev else None, _now()))["id"]

    def job(self, job_id: int) -> sqlite3.Row | None:
        return self._one("SELECT * FROM jobs WHERE id = ?", (job_id,))

    def jobs(self) -> list[sqlite3.Row]:
        return self._exec("SELECT * FROM jobs ORDER BY id DESC")

    def interrupt_running(self) -> None:
        """At startup: jobs that were running when Reprise stopped will never finish on their own."""
        self._exec("UPDATE jobs SET state = 'interrupted' WHERE state IN ('queued', 'planning', 'adding', 'stopping')")

    def update_job(self, job_id: int, **fields) -> None:
        cols = ", ".join(f"{k} = ?" for k in fields)
        self._exec(f"UPDATE jobs SET {cols} WHERE id = ?", (*fields.values(), job_id))

    def delete_job(self, job_id: int) -> None:
        self._exec("DELETE FROM jobs WHERE id = ?", (job_id,))

    # items

    def put_item(self, job_id: int, pos: int, src: Item, m: Match, decided_by: str, note: str | None = None) -> None:
        self._exec(
            "INSERT OR REPLACE INTO items (job_id, pos, src, status, best, candidates, decided_by, note) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (job_id, pos, _dump(src), m.status, _dump(m.best), _dump_candidates(m.candidates), decided_by, note))

    def items(self, job_id: int, status: str | None = None) -> list[dict]:
        sql, args = "SELECT * FROM items WHERE job_id = ?", [job_id]
        if status:
            sql, args = sql + " AND status = ?", args + [status]
        rows = self._exec(sql + " ORDER BY pos", tuple(args))
        return [
            {"pos": r["pos"], "src": _load(r["src"]), "status": r["status"], "best": _load(r["best"]),
             "candidates": load_candidates(r["candidates"]), "decided_by": r["decided_by"], "note": r["note"]}
            for r in rows
        ]

    # sync

    def baseline(self, job_id: int) -> tuple[set[str], set[str], set[tuple[str, str]]] | None:
        """(source ids, destination ids, pairs) after the last two-way sync, or None before the first one."""
        seen = self._exec("SELECT side, item_id FROM sync_seen WHERE job_id = ?", (job_id,))
        if not seen and not self.get_setting(f"synced.{job_id}"):
            return None
        pairs = {(r["src_id"], r["dst_id"]) for r in self._exec("SELECT * FROM sync_pairs WHERE job_id = ?", (job_id,))}
        return ({r["item_id"] for r in seen if r["side"] == "src"}, {r["item_id"] for r in seen if r["side"] == "dst"},
                pairs)

    def save_baseline(self, job_id: int, src_ids: set[str], dst_ids: set[str], pairs: set[tuple[str, str]]) -> None:
        with self.lock, self.db:
            self.db.execute("DELETE FROM sync_seen WHERE job_id = ?", (job_id,))
            self.db.execute("DELETE FROM sync_pairs WHERE job_id = ?", (job_id,))
            self.db.executemany("INSERT INTO sync_seen VALUES (?, ?, ?)",
                                [(job_id, "src", i) for i in src_ids] + [(job_id, "dst", i) for i in dst_ids])
            self.db.executemany("INSERT INTO sync_pairs VALUES (?, ?, ?)", [(job_id, a, b) for a, b in pairs])
        self.set_setting(f"synced.{job_id}", True)

    def clear_baseline(self, job_id: int) -> None:
        with self.lock, self.db:
            self.db.execute("DELETE FROM sync_seen WHERE job_id = ?", (job_id,))
            self.db.execute("DELETE FROM sync_pairs WHERE job_id = ?", (job_id,))
        self.delete_setting(f"synced.{job_id}")

    def due_syncs(self, now: float) -> list:
        return self._exec("SELECT * FROM jobs WHERE sync_mode IN ('oneway', 'twoway') AND next_sync <= ? "
                          "AND state NOT IN ('queued', 'planning', 'adding', 'stopping')", (now,))

    def trim_items(self, job_id: int, count: int) -> None:
        """Drop rows past the end of the source list (tracks removed from the source since last time)."""
        self._exec("DELETE FROM items WHERE job_id = ? AND pos >= ?", (job_id, count))

    def item(self, job_id: int, pos: int) -> dict | None:
        rows = self._items_where("job_id = ? AND pos = ?", (job_id, pos))
        return rows[0] if rows else None

    def _items_where(self, where: str, args: tuple) -> list[dict]:
        rows = self._exec(f"SELECT * FROM items WHERE {where} ORDER BY pos", args)
        return [
            {"pos": r["pos"], "src": _load(r["src"]), "status": r["status"], "best": _load(r["best"]),
             "candidates": load_candidates(r["candidates"]), "decided_by": r["decided_by"], "note": r["note"]}
            for r in rows
        ]

    def item_page(self, job_id: int, status: str | None = None, query: str = "", limit: int = 100,
                  offset: int = 0) -> tuple[list[dict], int]:
        """One page of items and how many match in total. Only the page is fully loaded, so a transfer of
        10 000 songs stays fast. query: words found in the title or artists, accents and case ignored."""
        where, args = "job_id = ?", [job_id]
        if status:
            where, args = where + " AND status = ?", args + [status]
        positions = [r["pos"] for r in self._exec(f"SELECT pos, src FROM items WHERE {where} ORDER BY pos", tuple(args))
                     if not query or _matches(r["src"], query)]
        page = positions[offset:offset + limit]
        if not page:
            return [], len(positions)
        marks = ",".join("?" * len(page))
        return self._items_where(f"job_id = ? AND pos IN ({marks})", (job_id, *page)), len(positions)

    def counts(self, job_id: int) -> dict[str, int]:
        rows = self._exec("SELECT status, COUNT(*) n FROM items WHERE job_id = ? GROUP BY status", (job_id,))
        return {r["status"]: r["n"] for r in rows}

    # remembered matches

    def remembered(self, src: Item, dst: str) -> tuple[Match, str] | None:
        r = self._one("SELECT * FROM matches WHERE src_service = ? AND src_id = ? AND dst_service = ?",
                      (src.service, _key(src), dst))
        if not r:
            return None
        return Match(r["status"], _load(r["best"]), load_candidates(r["candidates"])), r["decided_by"]

    def remember(self, src: Item, dst: str, m: Match, decided_by: str) -> None:
        self._exec(
            "INSERT OR REPLACE INTO matches VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (src.service, _key(src), dst, m.status, _dump(m.best), _dump_candidates(m.candidates), decided_by,
             _now()))

    # learned artist ids

    def learn_artist(self, src_service: str, src_id: str, dst_service: str, dst_id: str) -> None:
        self._exec(
            "INSERT INTO artist_map VALUES (?, ?, ?, ?, 1) ON CONFLICT DO UPDATE SET seen = seen + 1",
            (src_service, src_id, dst_service, dst_id))

    def known_artist(self, src_service: str, src_id: str, dst_service: str) -> str | None:
        r = self._one("SELECT dst_id FROM artist_map WHERE src_service = ? AND src_id = ? AND dst_service = ? "
                       "ORDER BY seen DESC LIMIT 1", (src_service, src_id, dst_service))
        return r["dst_id"] if r else None

    # training data and MusicBrainz cache

    def answered_tracks(self) -> list[tuple[dict, int]]:
        """What your answers teach: the version you picked is right (1); after "No match", every candidate you
        were shown is wrong (0). Versions you did not pick are not counted as wrong: they were often identical
        copies of the one you chose (same recording on another album)."""
        rows = []
        for r in self._exec("SELECT best, candidates FROM matches WHERE decided_by = 'user' AND src_id LIKE 'track:%'"):
            best = _load(r["best"])
            for c in load_candidates(r["candidates"]):
                if not c.features or c.score <= 0:
                    continue
                if best is None:
                    rows.append((c.features, 0))
                elif c.item.id == best.id:
                    rows.append((c.features, 1))
        return rows

    def mb_isrcs(self, isrc: str) -> set[str] | None:
        r = self._one("SELECT isrcs FROM musicbrainz WHERE isrc = ?", (isrc,))
        return set(json.loads(r["isrcs"])) if r else None

    def mb_remember(self, isrc: str, isrcs: set[str]) -> None:
        self._exec("INSERT OR REPLACE INTO musicbrainz VALUES (?, ?, ?)", (isrc, json.dumps(sorted(isrcs)), _now()))

    # answer cache and request counts

    def cached(self, key: str, max_age: float):
        r = self._one("SELECT value, fetched_at FROM cache WHERE key = ?", (key,))
        return json.loads(r["value"]) if r and time.time() - r["fetched_at"] < max_age else None

    def cache(self, key: str, value) -> None:
        self._exec("INSERT OR REPLACE INTO cache VALUES (?, ?, ?)", (key, json.dumps(value), time.time()))

    # converted links

    def save_flip(self, key: str, item: dict, url: str) -> None:
        self._exec("INSERT INTO flips (key, item, url, at) VALUES (?, ?, ?, ?) "
                   "ON CONFLICT DO UPDATE SET item = excluded.item, url = excluded.url, at = excluded.at",
                   (key, json.dumps(item), url, time.time()))

    def flips(self, limit: int = 50) -> list[dict]:
        rows = self._exec("SELECT * FROM flips ORDER BY favorite DESC, at DESC LIMIT ?", (limit,))
        return [{"key": r["key"], "item": json.loads(r["item"]), "url": r["url"], "favorite": bool(r["favorite"])}
                for r in rows]

    def favorite_flip(self, key: str) -> None:
        self._exec("UPDATE flips SET favorite = 1 - favorite WHERE key = ?", (key,))

    def forget_flip(self, key: str) -> None:
        self._exec("DELETE FROM flips WHERE key = ?", (key,))

    def count_requests(self, service: str, n: int) -> None:
        key = f"requests.{service}.{datetime.now().date().isoformat()}"
        self.set_setting(key, self.get_setting(key, 0) + n)

    def requests_today(self, service: str) -> int:
        return self.get_setting(f"requests.{service}.{datetime.now().date().isoformat()}", 0)
