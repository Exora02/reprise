"""SQLite state: transfer jobs, their items, and remembered match decisions."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

from .models import Candidate, Match, Prefs, Track

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY,
  src TEXT NOT NULL, src_playlist TEXT NOT NULL, name TEXT NOT NULL,
  dst TEXT NOT NULL, dst_playlist TEXT, created_playlist INTEGER NOT NULL DEFAULT 0,
  state TEXT NOT NULL DEFAULT 'planning', done INTEGER NOT NULL DEFAULT 0, total INTEGER NOT NULL DEFAULT 0,
  error TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS items (
  job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE, pos INTEGER NOT NULL,
  src TEXT NOT NULL, status TEXT NOT NULL, best TEXT, candidates TEXT NOT NULL,
  decided_by TEXT NOT NULL DEFAULT 'auto',
  PRIMARY KEY (job_id, pos)
);
-- One row per (source track, destination service): never ask the same question twice.
CREATE TABLE IF NOT EXISTS matches (
  src_service TEXT NOT NULL, src_id TEXT NOT NULL, dst_service TEXT NOT NULL,
  status TEXT NOT NULL, best TEXT, candidates TEXT NOT NULL, decided_by TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (src_service, src_id, dst_service)
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def data_dir() -> Path:
    base = os.environ.get("MOOVER_HOME") or Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "moover"
    path = Path(base)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _dump_candidates(cands: list[Candidate]) -> str:
    return json.dumps([{"track": c.track.to_dict(), "score": c.score, "reasons": c.reasons} for c in cands])


def load_candidates(raw: str) -> list[Candidate]:
    return [Candidate(Track.from_dict(c["track"]), c["score"], c["reasons"]) for c in json.loads(raw)]


class Store:
    def __init__(self, path: Path | str | None = None):
        self.db = sqlite3.connect(path or data_dir() / "moover.db", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.executescript(_SCHEMA)
        self.lock = threading.Lock()

    def _exec(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self.lock, self.db:
            return self.db.execute(sql, args)

    # settings

    def get_setting(self, key: str, default=None):
        row = self._exec("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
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
        prev = self._exec(
            "SELECT dst_playlist FROM jobs WHERE src = ? AND src_playlist = ? AND dst = ? AND dst_playlist IS NOT NULL "
            "AND state = 'applied' ORDER BY id DESC LIMIT 1", (src, src_playlist, dst)).fetchone()
        cur = self._exec(
            "INSERT INTO jobs (src, src_playlist, name, dst, dst_playlist, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (src, src_playlist, name, dst, prev["dst_playlist"] if prev else None, _now()))
        return cur.lastrowid

    def job(self, job_id: int) -> sqlite3.Row | None:
        return self._exec("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()

    def jobs(self) -> list[sqlite3.Row]:
        return self._exec("SELECT * FROM jobs ORDER BY id DESC").fetchall()

    def update_job(self, job_id: int, **fields) -> None:
        cols = ", ".join(f"{k} = ?" for k in fields)
        self._exec(f"UPDATE jobs SET {cols} WHERE id = ?", (*fields.values(), job_id))

    def delete_job(self, job_id: int) -> None:
        self._exec("DELETE FROM jobs WHERE id = ?", (job_id,))

    # items

    def put_item(self, job_id: int, pos: int, src: Track, m: Match, decided_by: str) -> None:
        self._exec(
            "INSERT OR REPLACE INTO items VALUES (?, ?, ?, ?, ?, ?, ?)",
            (job_id, pos, json.dumps(src.to_dict()), m.status,
             json.dumps(m.best.to_dict()) if m.best else None, _dump_candidates(m.candidates), decided_by))

    def items(self, job_id: int, status: str | None = None) -> list[dict]:
        sql, args = "SELECT * FROM items WHERE job_id = ?", [job_id]
        if status:
            sql, args = sql + " AND status = ?", args + [status]
        rows = self._exec(sql + " ORDER BY pos", tuple(args)).fetchall()
        return [
            {"pos": r["pos"], "src": Track.from_dict(json.loads(r["src"])), "status": r["status"],
             "best": Track.from_dict(json.loads(r["best"])) if r["best"] else None,
             "candidates": load_candidates(r["candidates"]), "decided_by": r["decided_by"]}
            for r in rows
        ]

    def counts(self, job_id: int) -> dict[str, int]:
        rows = self._exec("SELECT status, COUNT(*) n FROM items WHERE job_id = ? GROUP BY status", (job_id,))
        return {r["status"]: r["n"] for r in rows}

    # remembered matches

    def remembered(self, src: Track, dst: str) -> tuple[Match, str] | None:
        r = self._exec("SELECT * FROM matches WHERE src_service = ? AND src_id = ? AND dst_service = ?",
                       (src.service, src.id, dst)).fetchone()
        if not r:
            return None
        best = Track.from_dict(json.loads(r["best"])) if r["best"] else None
        return Match(r["status"], best, load_candidates(r["candidates"])), r["decided_by"]

    def remember(self, src: Track, dst: str, m: Match, decided_by: str) -> None:
        self._exec(
            "INSERT OR REPLACE INTO matches VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (src.service, src.id, dst, m.status, json.dumps(m.best.to_dict()) if m.best else None,
             _dump_candidates(m.candidates), decided_by, _now()))
