"""Transliteration, MusicBrainz links, learning from answers, keychain storage."""

import os
import stat

import httpx
from starlette.testclient import TestClient

from reprise import learn
from reprise.matcher import compare, find
from reprise.models import Prefs, Track
from reprise.musicbrainz import MusicBrainz
from reprise.store import Store
from reprise.vault import Vault
from reprise.web import build


def T(title, *artists, id="x", **kw):
    kw.setdefault("duration", 200)
    return Track(service="s", id=id, title=title, artists=artists, **kw)


class Catalog:
    def __init__(self, tracks):
        self.tracks = tracks

    def by_isrc(self, isrc):
        return [t for t in self.tracks if t.isrc == isrc]

    def search(self, q):
        return self.tracks


# Transliteration


def test_other_script_is_asked_not_added_or_dropped():
    c = compare(T("Группа крови", "Кино"), T("Gruppa krovi", "Kino"))
    assert 0.6 <= c.score < 0.95 and "matched by transliteration" in c.reasons


def test_same_script_is_never_transliterated():
    # Different characters, same pinyin: transliteration would wrongly merge them.
    assert compare(T("爱", "王菲"), T("艾", "王菲")).score == 0


def test_non_latin_source_also_searches_a_latin_spelling():
    seen = []

    class Spy(Catalog):
        def search(self, q):
            seen.append(q)
            return []

    find(T("Группа крови", "Кино"), Spy([]), Prefs())
    assert "gruppa krovi kino" in seen


# MusicBrainz


def test_musicbrainz_link_finds_the_remaster_isrc():
    src = T("Song", "A", isrc="OLD")
    remaster = T("Song", "A", id="r", isrc="NEW", version="Remastered", bit_depth=24, sample_rate=96)
    assert find(src, Catalog([]), Prefs()).status == "missing"
    m = find(src, Catalog([remaster]), Prefs(), bridge=lambda isrc: {"OLD", "NEW"})
    assert m.status == "matched" and m.best.id == "r"
    assert "same recording on MusicBrainz" in m.candidates[0].reasons


def test_musicbrainz_client_caches_and_survives_errors(tmp_path):
    store, calls = Store(tmp_path / "t.db"), []

    def handler(request):
        calls.append(request)
        assert "Reprise/" in request.headers["user-agent"]
        code = request.url.path.rsplit("/", 1)[1]
        if code == "DOWN":
            raise httpx.ConnectError("offline")
        if code == "NONE":
            return httpx.Response(404)
        return httpx.Response(200, json={"recordings": [{"isrcs": ["aaa", "BBB"]}, {"isrcs": ["CCC"]}]})

    mb = MusicBrainz(store, httpx.MockTransport(handler))
    assert mb("aaa") == {"AAA", "BBB", "CCC"}
    assert mb("AAA") == {"AAA", "BBB", "CCC"} and len(calls) == 1  # cached
    assert mb("NONE") == set() and mb("NONE") == set() and len(calls) == 2
    assert mb("DOWN") == set() and store.mb_isrcs("DOWN") is None  # not cached: asked again next time


# Learning


def test_learning_needs_enough_answers_and_moves_scores_gently():
    accept = {"title_exact": 1, "artists_all": 1}  # same title and artists, length unknown
    refuse = {"title_close": 1, "artists_all": 1, "dur_known": 1, "dur_10": 1}
    assert learn.fit([(accept, 1)] * 10) is None
    model = learn.fit([(accept, 1)] * 15 + [(refuse, 0)] * 15)
    p = learn.predictor(model)
    assert p(accept) > 0.9 and p(refuse) < 0.1

    src = T("Song", "A", duration=None)
    before = find(src, Catalog([T("Song", "A")]), Prefs())
    after = find(src, Catalog([T("Song", "A")]), Prefs(), model=p)
    assert before.status == "review" and after.status == "matched"
    assert after.candidates[0].score <= before.candidates[0].score + 0.15


# Keychain


class DictKeyring:
    def __init__(self):
        self.data = {}

    def get_password(self, service, name):
        return self.data.get((service, name))

    def set_password(self, service, name, value):
        self.data[(service, name)] = value

    def delete_password(self, service, name):
        del self.data[(service, name)]


def test_logins_live_in_the_keychain_and_reconnect(tmp_path):
    from test_transfer import Dst, Src

    store, ring = Store(tmp_path / "t.db"), DictKeyring()
    c = TestClient(build(store, {"src": Src, "dst": Dst}, Vault(store, ring)), base_url="http://127.0.0.1:8765")
    c.post("/connect/src", data={"token": "ok", "secret": "s3cret"})
    kept = Vault(store, ring).get("src")
    assert kept == {"secrets": {"secret": "s3cret"}, "tokens": {"access_token": "src-access"}}
    assert "s3cret" not in str(store.get_setting("conn.src"))  # only the non-secret field is in the database

    # A restart reconnects with the kept secret and tokens, without asking again.
    from reprise.web import App
    app = App(store, {"src": Src, "dst": Dst}, Vault(store, ring))
    client = app.client("src")
    assert client.secret == "s3cret" and client.restored == {"access_token": "src-access"}

    c.post("/disconnect/src")
    assert Vault(store, ring).get("src") == {}


def test_without_keychain_the_database_is_private(tmp_path):
    store = Store(tmp_path / "t.db")
    vault = Vault(store, None)
    vault.set("x", {"tokens": {"a": 1}})
    assert vault.get("x") == {"tokens": {"a": 1}} and "reprise.db" in vault.where
    assert stat.S_IMODE(os.stat(tmp_path / "t.db").st_mode) == 0o600


def test_unpicked_identical_copies_do_not_teach_that_exact_matches_are_wrong(tmp_path):
    from reprise.models import Candidate, Match

    store = Store(tmp_path / "t.db")
    exact = {"title_exact": True, "artists_all": True, "dur_known": True, "dur_2": True}
    copies = [Candidate(T("So What?", "Vince Staples", id=f"c{i}"), 0.7, [], exact) for i in range(4)]
    store.remember(T("So What?", "Vince Staples", id="src"), "dst", Match("matched", copies[0].item, copies), "user")
    store.remember(T("Noel", "NOEL", id="src2"), "dst",
                   Match("missing", None, [Candidate(T("Noel", "Noel", id="n"), 0.65, [], {"title_exact": True})]), "user")
    assert sorted(y for _, y in store.answered_tracks()) == [0, 1]  # the 3 unpicked copies are not "wrong"


def test_learning_never_lowers_a_certain_match():
    always_no = lambda features: 0.0  # noqa: E731
    src = T("Good Luck, Babe!", "Chappell Roan", album="Good Luck, Babe!")
    m = find(src, Catalog([T("Good Luck, Babe!", "Chappell Roan", album="Good Luck, Babe!")]), Prefs(), model=always_no)
    assert m.status == "matched" and not any("adjusted" in r for r in m.candidates[0].reasons)


def test_edit_mention_with_the_same_length_is_the_same_cut():
    assert compare(T("My Only Chance (LP edit)", "The Toxic Avenger"), T("My Only Chance", "The Toxic Avenger")).score >= 0.95
