"""End-to-end through the web UI with fake services: plan, review, apply, sync again, undo."""

import time

from starlette.testclient import TestClient

from reprise.models import ALBUMS, ARTISTS, LIKED, Album, Artist, Playlist, Track
from reprise.store import Store
from reprise.web import build


def T(service, id, title, artist, isrc=None, **kw):
    kw.setdefault("duration", 200)
    kw.setdefault("artist_ids", (f"{service}-{artist}",))
    return Track(service=service, id=id, title=title, artists=(artist,), isrc=isrc, **kw)


class Fake:
    fields = [("token", "Token", "text"), ("secret", "Secret", "password")]
    secrets = ("secret",)
    help = ""
    created: dict

    def __init__(self, token, secret="", tokens=None):
        assert token == "ok"
        self.secret, self.restored = secret, tokens

    def tokens(self):
        return {"access_token": f"{self.name}-access"}

    albums: list = []
    artists: list = []
    discography: dict = {}

    def playlists(self):
        return [Playlist(k, k, len(v)) for k, v in self.lists.items() if k not in (LIKED, ALBUMS, ARTISTS)]

    def playlist_tracks(self, pid):
        return list(self.lists.setdefault(pid, []))

    def saved_albums(self):
        return [a for a in self.albums if a.id in self.lists.get(ALBUMS, [])]

    def followed_artists(self):
        return [a for a in self.artists if a.id in self.lists.get(ARTISTS, [])]

    def by_upc(self, upc):
        return [a for a in self.albums if a.upc == upc]

    def search_albums(self, q):
        return self.albums

    def search_artists(self, q):
        return self.artists

    def artist_albums(self, artist_id):
        return self.discography.get(artist_id, [])

    def save_albums(self, ids):
        self.lists.setdefault(ALBUMS, []).extend(ids)

    def follow_artists(self, ids):
        self.lists.setdefault(ARTISTS, []).extend(ids)

    def by_isrc(self, isrc):
        return [t for t in self.catalog if t.isrc == isrc]

    def search(self, q):
        return self.catalog

    def playlist(self, pid):
        return Playlist(pid, pid, len(self.lists[pid]), "Summer & roads", (("https://img/small.jpg", 300),
                                                                           ("https://img/big.jpg", 640)))

    covers: dict = {}
    descriptions: dict = {}
    cover_max_bytes = 100

    def set_cover(self, pid, jpeg):
        self.covers[pid] = jpeg

    def create_playlist(self, name, description):
        self.lists[name] = []
        self.descriptions[name] = description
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
    albums = [Album(service="src", id="al1", title="Discovery", artists=("Daft Punk",), upc="0724384960650", tracks=14)]
    artists = [Artist(service="src", id="src-A", title="A"), Artist(service="src", id="src-B", title="B")]


class Dst(Fake):
    name, label = "dst", "Destination"
    catalog = [
        T("dst", "a16", "Song", "A", "ISRC1", bit_depth=16, sample_rate=44.1),
        T("dst", "a24", "Song", "A", "ISRC1", bit_depth=24, sample_rate=96),
        T("dst", "x", "Oiseau de minuit", "Django Santana"),
        T("dst", "o", "Other", "B"),
    ]
    lists = {}
    albums = [
        Album(service="dst", id="d16", title="Discovery", artists=("Daft Punk",), upc="724384960650", tracks=14,
              bit_depth=16, sample_rate=44.1),
        Album(service="dst", id="d24", title="Discovery", artists=("Daft Punk",), upc="724384960650", tracks=14,
              bit_depth=24, sample_rate=96),
    ]
    artists = [Artist(service="dst", id="dst-A", title="A"), Artist(service="dst", id="dst-B2", title="B"),
               Artist(service="dst", id="dst-B", title="B")]


def wait(client, store, job_id, states=("ready", "review", "applied", "undone", "failed")):
    for _ in range(200):
        if store.job(job_id)["state"] in states:
            return store.job(job_id)
        time.sleep(0.02)
    raise AssertionError(store.job(job_id)["state"])


def test_full_flow(tmp_path, monkeypatch):
    images = {"https://img/big.jpg": b"\xff\xd8" + b"x" * 500, "https://img/small.jpg": b"\xff\xd8small"}
    monkeypatch.setattr("reprise.transfer.httpx.get", lambda url, **kw: type("R", (), {"content": images[url]}))
    store = Store(tmp_path / "t.db")
    c = TestClient(build(store, {"src": Src, "dst": Dst}), base_url="http://127.0.0.1:8765")
    assert c.post("/connect/src", data={"token": "ok"}).status_code == 200
    assert c.post("/connect/dst", data={"token": "ok"}).status_code == 200
    assert "Mix" in c.get("/playlists?src=src&dst=dst").text

    c.post("/jobs", data={"src": "src", "dst": "dst", "playlist": "Mix", "name_Mix": "Mix"})
    job = wait(c, store, 1)
    assert job["state"] == "review", job["error"]
    assert store.counts(1) == {"matched": 2, "missing": 1, "review": 1}
    assert store.items(1, "matched")[0]["best"].id == "a24"  # highest quality wins

    assert "length unknown" in c.get("/jobs/1").text  # why an item is to check, on the tracklist
    page = c.get("/jobs/1/review").text
    assert "Other" in page
    c.post("/jobs/1/review", data={"pos_2": "o"})
    assert store.job(1)["state"] == "ready"

    c.post("/jobs/1/apply")
    wait(c, store, 1, ("applied", "failed"))
    assert [t.id for t in Dst.lists["Mix"]] == ["a24", "o"]  # deduped, missing track not added
    assert store.job(1)["done"] == store.job(1)["total"] == 2  # progress of the Add step
    assert Dst.descriptions["Mix"] == "Summer & roads"
    assert Dst.covers["Mix"] == images["https://img/small.jpg"]  # the big one exceeds the size limit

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


def test_library_albums_and_artists(tmp_path):
    store = Store(tmp_path / "t.db")
    Src.lists = {LIKED: [T("src", "1", "Song", "A", "ISRC1")], ALBUMS: ["al1"], ARTISTS: ["src-A", "src-B"]}
    Dst.lists = {}
    c = TestClient(build(store, {"src": Src, "dst": Dst}), base_url="http://127.0.0.1:8765")
    c.post("/connect/src", data={"token": "ok"})
    c.post("/connect/dst", data={"token": "ok"})
    page = c.get("/playlists?src=src&dst=dst").text
    assert "Saved albums" in page and "Followed artists" in page

    # Songs first: the matched song teaches reprise that artist A is dst-A.
    c.post("/jobs", data={"src": "src", "dst": "dst", "playlist": [LIKED, ALBUMS, ARTISTS]})
    for job_id in (1, 2, 3):
        wait(c, store, job_id)
    assert store.items(2, "matched")[0]["best"].id == "d24"  # UPC match, best quality
    artists = {i["src"].id: i for i in store.items(3)}
    assert artists["src-A"]["status"] == "matched" and artists["src-A"]["best"].id == "dst-A"
    assert artists["src-B"]["status"] == "review"  # two artists named B, no evidence: ask

    c.post("/jobs/3/review", data={"pos_1": "dst-B"})
    for job_id in (1, 2, 3):
        c.post(f"/jobs/{job_id}/apply")
        wait(c, store, job_id, ("applied", "failed"))
    assert Dst.lists[ALBUMS] == ["d24"] and Dst.lists[ARTISTS] == ["dst-A", "dst-B"]
    assert [t.id for t in Dst.lists[LIKED]] == ["a24"]
    assert c.get("/jobs/3").status_code == 200 and c.get("/jobs/2/review").status_code == 200


def test_other_websites_are_blocked(tmp_path):
    c = TestClient(build(Store(tmp_path / "t.db"), {"src": Src, "dst": Dst}), base_url="http://127.0.0.1:8765")
    assert c.get("/").status_code == 200
    assert c.post("/settings", data={}, headers={"origin": "https://evil.example"}).status_code == 403
    assert c.post("/settings", data={}, headers={"origin": "http://127.0.0.1:8765"}).status_code == 200
    assert c.get("/", headers={"host": "evil.example:8765"}).status_code == 403  # DNS rebinding


def test_same_recording_from_two_sources_is_added_once(tmp_path, monkeypatch):
    from reprise import transfer
    from reprise.models import Match

    store = Store(tmp_path / "t.db")
    single = T("dst", "single", "Song", "A", "ISRC1")
    album = T("dst", "album", "Song", "A", "ISRC1")  # same recording, another copy on the destination
    monkeypatch.setattr(Dst, "catalog", [single, album])
    monkeypatch.setattr(Dst, "lists", {LIKED: []})
    dst = Dst("ok")
    for src, best in (("spotify", album), ("qobuz", single)):
        job = store.create_job(src, LIKED, "Liked", "dst")
        store.put_item(job, 0, T(src, "1", "Song", "A", "ISRC1"), Match("matched", best, []), "auto")
        transfer.apply(store, job, dst)
    assert [t.id for t in Dst.lists[LIKED]] == ["album"]

    # within one transfer too: two copies of one recording are added once
    job = store.create_job("spotify", "p", "Mix", "dst")
    for pos, best in enumerate((single, album)):
        store.put_item(job, pos, T("spotify", str(pos), "Song", "A", "ISRC1"), Match("matched", best, []), "auto")
    transfer.apply(store, job, dst)
    assert [t.id for t in Dst.lists["Mix"]] == ["single"]


def test_artist_answers_are_kept_and_requests_counted(tmp_path, monkeypatch):
    from reprise.transfer import Remembering

    calls = []

    class Svc:
        name = "svc"

        def artist_albums(self, artist_id):
            calls.append(artist_id)
            return ["A", "B"]

        def artist_tracks(self, artist_id, name):
            calls.append(name)
            return [T("svc", "1", "Song", name, "ISRC1")]

    store = Store(tmp_path / "t.db")
    for _ in range(3):
        cached = Remembering(Svc(), store)
        assert cached.artist_albums("x") == ["A", "B"]
        assert cached.artist_tracks("x", "Bastille")[0].isrc == "ISRC1"
    assert calls == ["x", "Bastille"]  # asked once, then read from the database
    assert cached.name == "svc"


def test_add_all_and_requests_today(tmp_path, monkeypatch):
    monkeypatch.setattr(Src, "lists", {"One": [T("src", "1", "Song", "A", "ISRC1")],
                                       "Two": [T("src", "2", "Song", "A", "ISRC1")]})
    monkeypatch.setattr(Dst, "lists", {})
    store = Store(tmp_path / "t.db")
    c = TestClient(build(store, {"src": Src, "dst": Dst}), base_url="http://127.0.0.1:8765")
    c.post("/connect/src", data={"token": "ok"})
    c.post("/connect/dst", data={"token": "ok"})
    c.post("/jobs", data={"src": "src", "dst": "dst", "playlist": ["One", "Two"], "name_One": "One", "name_Two": "Two"})
    for j in (1, 2):
        wait(c, store, j)
    assert "Add all ready (2)" in c.get("/").text
    c.post("/jobs/apply-all")
    for j in (1, 2):
        assert wait(c, store, j, ("applied", "failed"))["state"] == "applied"
    assert "Add all ready" not in c.get("/").text

    store.count_requests("dst", 41)
    assert "41 requests today" in c.get("/").text


def test_large_transfers_are_paged_and_filterable(tmp_path):
    from reprise.models import Match

    store = Store(tmp_path / "t.db")
    job = store.create_job("src", "big", "Big", "dst")
    for pos in range(250):
        title = "Rêve Lucide" if pos == 137 else f"Song {pos}"
        store.put_item(job, pos, T("src", str(pos), title, "Silence" if pos == 137 else "A"),
                       Match("missing" if pos % 2 else "matched", None, []), "auto")
    items, total = store.item_page(job, limit=100, offset=100)
    assert total == 250 and [i["pos"] for i in items][:2] == [100, 101] and len(items) == 100
    assert store.item_page(job, "missing", limit=100)[1] == 125
    found, total = store.item_page(job, query="reve SILENCE")  # accents and case ignored, words in any field
    assert total == 1 and found[0]["src"].title == "Rêve Lucide"

    c = TestClient(build(store, {"src": Src, "dst": Dst}), base_url="http://127.0.0.1:8765")
    page = c.get(f"/jobs/{job}?page=2").text
    assert "101–200 of 250" in page and "page=3" in page
    assert "Rêve Lucide" in c.get(f"/jobs/{job}?q=lucide").text


def test_find_it_yourself_and_pick_any_result(tmp_path, monkeypatch):
    from reprise.models import Match

    monkeypatch.setattr(Dst, "catalog", [T("dst", "right", "Oiseau (Live)", "Django", "X"),
                                         T("dst", "other", "Oiseau de minuit", "Django Santana")])
    store = Store(tmp_path / "t.db")
    c = TestClient(build(store, {"src": Src, "dst": Dst}), base_url="http://127.0.0.1:8765")
    c.post("/connect/dst", data={"token": "ok"})
    job = store.create_job("src", "p", "P", "dst")
    store.update_job(job, state="ready")
    store.put_item(job, 0, T("src", "1", "Oiseau", "Django"), Match("missing", None, []), "auto")

    page = c.get(f"/jobs/{job}/find/0?q=oiseau").text
    assert "Oiseau de minuit" in page and "version differs: live" in page  # explained like any candidate
    c.post(f"/jobs/{job}/find/0", data={"choice": "right", "next": f"/jobs/{job}?status=missing"})
    it = store.item(job, 0)
    assert it["status"] == "matched" and it["best"].id == "right" and it["decided_by"] == "user"
    # the redirect never leaves the transfer
    r = c.post(f"/jobs/{job}/find/0", data={"choice": "none", "next": "https://evil.example"}, follow_redirects=False)
    assert r.headers["location"] == f"/jobs/{job}" and store.item(job, 0)["status"] == "missing"
