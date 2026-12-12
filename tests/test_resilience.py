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

    t.c._client._transport = httpx.MockTransport(with_profile)
    return t


def test_tidal_isrc_lookup_sends_the_filter_and_search_encodes_the_query():
    seen = []

    def handler(request):
        seen.append(request.url)
        return httpx.Response(200, json={"data": [], "included": []})

    t = tidal_with(handler)
    t.by_isrc(" usrc17607839 ")
    assert seen[-1].path == "/v2/tracks" and seen[-1].params["filter[isrc]"] == "USRC17607839"
    t.search_artists("AC/DC")
    assert seen[-1].raw_path.decode().startswith("/v2/searchResults/AC%2FDC/relationships/artists")
    t.search_albums("What?")
    assert "/searchResults/What%3F/" in seen[-1].raw_path.decode()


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
