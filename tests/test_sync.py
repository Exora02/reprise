"""Sync: one way mirrors a playlist, two ways carries changes both ways, libraries only ever gain items."""

import time

from reprise import transfer
from reprise.models import LIKED, Playlist, Track
from reprise.store import Store


def T(service, id, title, isrc):
    return Track(service=service, id=id, title=title, artists=("A",), duration=200, isrc=isrc)


class Service:
    """A fake service holding playlists of track ids, with a catalog to search and add from."""

    def __init__(self, name, catalog, lists):
        self.name, self.label = name, name.capitalize()
        self.catalog = {t.id: t for t in catalog}
        self.lists = {k: list(v) for k, v in lists.items()}

    def playlist(self, pid):
        return Playlist(pid, pid)

    def playlist_tracks(self, pid):
        return [self.catalog[i] for i in self.lists.setdefault(pid, [])]

    def by_isrc(self, isrc):
        return [t for t in self.catalog.values() if t.isrc == isrc]

    def search(self, q):
        return []

    def create_playlist(self, name, description):
        self.lists[name] = []
        return name

    def add_tracks(self, pid, ids):
        self.lists.setdefault(pid, []).extend(ids)

    def remove_tracks(self, pid, ids):
        self.lists[pid] = [i for i in self.lists[pid] if i not in set(ids)]


def songs(service, *names):
    return [T(service, f"{service}-{n}", f"Song {n}", f"ISRC{n}") for n in names]


def make(tmp_path, src_lists, dst_lists, mode, src_playlist="Mix", dst_playlist=None):
    src = Service("spotify", songs("spotify", *"12345"), src_lists)
    dst = Service("tidal", songs("tidal", *"12345"), dst_lists)
    store = Store(tmp_path / "t.db")
    job = store.create_job("spotify", src_playlist, "Mix", "tidal")
    store.update_job(job, sync_mode=mode, sync_every="daily", dst_playlist=dst_playlist)
    return store, job, src, dst


def test_one_way_makes_the_destination_a_copy(tmp_path):
    store, job, src, dst = make(tmp_path, {"Mix": ["spotify-1", "spotify-2", "spotify-3"]}, {}, "oneway")
    transfer.sync(store, job, src, dst)
    assert dst.lists["Mix"] == ["tidal-1", "tidal-2", "tidal-3"]

    dst.lists["Mix"].append("tidal-5")  # added by hand on the destination: removed, as the warning says
    src.lists["Mix"].remove("spotify-2")
    src.lists["Mix"].append("spotify-4")
    done = transfer.sync(store, job, src, dst)
    assert sorted(dst.lists["Mix"]) == ["tidal-1", "tidal-3", "tidal-4"]
    assert (done["to_dst"], done["removed_dst"]) == (1, 2)
    assert store.job(job)["state"] == "applied" and store.job(job)["last_sync"]


def test_library_sync_never_removes(tmp_path):
    store, job, src, dst = make(tmp_path, {LIKED: ["spotify-1"]}, {LIKED: ["tidal-5"]}, "oneway", src_playlist=LIKED)
    transfer.sync(store, job, src, dst)
    src.lists[LIKED] = ["spotify-2"]
    transfer.sync(store, job, src, dst)
    assert sorted(dst.lists[LIKED]) == ["tidal-1", "tidal-2", "tidal-5"]


def test_two_ways_carries_additions_and_removals_both_ways(tmp_path):
    store, job, src, dst = make(tmp_path, {"Mix": ["spotify-1", "spotify-2"]}, {"Shared": ["tidal-3"]}, "twoway",
                                dst_playlist="Shared")
    first = transfer.sync(store, job, src, dst)  # first run: union of both, nothing removed
    assert sorted(dst.lists["Shared"]) == ["tidal-1", "tidal-2", "tidal-3"]
    assert sorted(src.lists["Mix"]) == ["spotify-1", "spotify-2", "spotify-3"]
    assert (first["to_dst"], first["to_src"]) == (2, 1)

    src.lists["Mix"].remove("spotify-1")      # removed on Spotify
    dst.lists["Shared"].remove("tidal-2")     # removed on TIDAL
    dst.lists["Shared"].append("tidal-4")     # added on TIDAL (a collaborator, say)
    done = transfer.sync(store, job, src, dst)
    assert sorted(dst.lists["Shared"]) == ["tidal-3", "tidal-4"]
    assert sorted(src.lists["Mix"]) == ["spotify-3", "spotify-4"]
    assert (done["removed_dst"], done["removed_src"], done["to_src"]) == (1, 1, 1)

    again = transfer.sync(store, job, src, dst)  # nothing changed: nothing moves
    assert (again["to_dst"], again["to_src"], again["removed_dst"], again["removed_src"]) == (0, 0, 0, 0)


def test_scheduler_runs_due_syncs_and_waits_for_paused_services(tmp_path, monkeypatch):
    from reprise.web import App
    from test_transfer import Dst, Src

    store = Store(tmp_path / "t.db")
    app = App(store, {"src": Src, "dst": Dst})
    started = []
    monkeypatch.setattr(app, "submit", lambda job_id, fn, services=(): started.append(job_id))
    due = store.create_job("src", "p", "P", "dst")
    later = store.create_job("src", "q", "Q", "dst")
    store.update_job(due, sync_mode="oneway", sync_every="hourly", next_sync=time.time() - 1, state="applied")
    store.update_job(later, sync_mode="oneway", sync_every="daily", next_sync=time.time() + 3600, state="applied")
    app.run_due_syncs()
    assert started == [due] and store.job(due)["next_sync"] > time.time() + 3000  # next run set before starting

    store.update_job(due, next_sync=time.time() - 1)
    store.set_setting("paused.src", time.time() + 600)
    app.run_due_syncs()
    assert started == [due] and store.job(due)["next_sync"] > time.time() + 500  # postponed past the pause


def test_sync_settings_page_and_history(tmp_path):
    from starlette.testclient import TestClient

    from reprise.web import build
    from test_transfer import Dst, Src

    store = Store(tmp_path / "t.db")
    c = TestClient(build(store, {"src": Src, "dst": Dst}), base_url="http://127.0.0.1:8765")
    job = store.create_job("src", "Mix", "Mix", "dst")
    store.update_job(job, state="applied")
    page = c.get(f"/jobs/{job}").text
    assert "Keep in sync" in page and "including tracks you or others added there by hand" in page

    c.post(f"/jobs/{job}/sync-settings", data={"mode": "oneway", "every": "weekly"})
    j = store.job(job)
    assert (j["sync_mode"], j["sync_every"]) == ("oneway", "weekly") and j["next_sync"] < time.time() + 10
    assert "synced every week" in c.get("/").text and "Sync now" in c.get(f"/jobs/{job}").text

    store.save_baseline(job, {"a"}, {"b"}, {("a", "b")})
    c.post(f"/jobs/{job}/sync-settings", data={"mode": "twoway", "every": "daily"})
    assert store.baseline(job) is None  # switching to two ways starts fresh: the first run only adds

    c.post(f"/jobs/{job}/sync-settings", data={"mode": "off"})
    assert store.job(job)["sync_mode"] is None
