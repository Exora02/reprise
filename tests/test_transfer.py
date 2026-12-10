"""End-to-end through the web UI with fake services: plan, review, apply, sync again, undo."""

import time

from starlette.testclient import TestClient

from moover.models import LIKED, Playlist, Track
from moover.store import Store
from moover.web import build


def T(service, id, title, artist, isrc=None, **kw):
    kw.setdefault("duration", 200)
    return Track(service=service, id=id, title=title, artists=(artist,), isrc=isrc, **kw)


class Fake:
    fields = [("token", "Token", "text")]
    help = ""
    created: dict

    def __init__(self, token):
        assert token == "ok"

    def playlists(self):
        return [Playlist(LIKED, "Liked"), *(Playlist(k, k, len(v)) for k, v in self.lists.items())]

    def playlist_tracks(self, pid):
        return list(self.lists[pid])

    def by_isrc(self, isrc):
        return [t for t in self.catalog if t.isrc == isrc]

    def search(self, q):
        return self.catalog

    def create_playlist(self, name, description):
        self.lists[name] = []
        return name

    def add_tracks(self, pid, ids):
        self.lists[pid] += [t for i in ids for t in self.catalog if t.id == i]

    def delete_playlist(self, pid):
        del self.lists[pid]


class Src(Fake):
    name, label = "src", "Source"
    catalog = []
    lists = {"Mix": [
        T("src", "1", "Song", "A", "ISRC1"),
        T("src", "2", "Oiseau", "Django"),
        T("src", "3", "Other", "B", duration=None),
        T("src", "4", "Song", "A", "ISRC1"),  # duplicate
    ]}


class Dst(Fake):
    name, label = "dst", "Destination"
    catalog = [
        T("dst", "a16", "Song", "A", "ISRC1", bit_depth=16, sample_rate=44.1),
        T("dst", "a24", "Song", "A", "ISRC1", bit_depth=24, sample_rate=96),
        T("dst", "x", "Oiseau de minuit", "Django Santana"),
        T("dst", "o", "Other", "B"),
    ]
    lists = {}


def wait(client, store, job_id, states=("ready", "review", "applied", "undone", "failed")):
    for _ in range(200):
        if store.job(job_id)["state"] in states:
            return store.job(job_id)
        time.sleep(0.02)
    raise AssertionError(store.job(job_id)["state"])


def test_full_flow(tmp_path):
    store = Store(tmp_path / "t.db")
    c = TestClient(build(store, {"src": Src, "dst": Dst}))
    assert c.post("/connect/src", data={"token": "ok"}).status_code == 200
    assert c.post("/connect/dst", data={"token": "ok"}).status_code == 200
    assert "Mix" in c.get("/playlists?src=src&dst=dst").text

    c.post("/jobs", data={"src": "src", "dst": "dst", "playlist": "Mix", "name_Mix": "Mix"})
    job = wait(c, store, 1)
    assert job["state"] == "review", job["error"]
    assert store.counts(1) == {"matched": 2, "missing": 1, "review": 1}
    assert store.items(1, "matched")[0]["best"].id == "a24"  # highest quality wins

    page = c.get("/jobs/1/review").text
    assert "Other" in page
    c.post("/jobs/1/review", data={"pos_2": "o"})
    assert store.job(1)["state"] == "ready"

    c.post("/jobs/1/apply")
    wait(c, store, 1, ("applied", "failed"))
    assert [t.id for t in Dst.lists["Mix"]] == ["a24", "o"]  # deduped, missing track not added

    # Sync again: a new source track is appended, nothing is duplicated, the review is remembered.
    Src.lists["Mix"].append(T("src", "5", "Song", "A", "ISRC1"))
    c.post("/jobs/1/replan")
    wait(c, store, 1, ("ready",))
    c.post("/jobs/1/apply")
    wait(c, store, 1, ("applied", "failed"))
    assert [t.id for t in Dst.lists["Mix"]] == ["a24", "o"]

    csv = c.get("/jobs/1/report.csv").text
    assert "Oiseau" in csv and "missing" in csv

    c.post("/jobs/1/undo")
    wait(c, store, 1, ("undone", "failed"))
    assert "Mix" not in Dst.lists

    assert c.post("/settings", data={"explicit": "avoid", "remaster": "any", "auto_accept": "0.9",
                                     "review_min": "0.5"}).status_code == 200
    assert store.prefs().explicit == "avoid" and store.prefs().dedupe is False
