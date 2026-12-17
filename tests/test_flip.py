"""Converting one link: link parsing per service, YouTube noise, and the Convert page with fake services."""

from starlette.testclient import TestClient

from reprise.normalize import parse_title
from reprise.providers.qobuz import Qobuz
from reprise.providers.spotify import Spotify
from reprise.providers.tidal import Tidal
from reprise.providers.youtube import YouTubeMusic, _seconds, parse_track
from reprise.store import Store
from reprise.web import build
from test_transfer import Dst, Src, T


def test_links_of_every_service():
    sp = "4uLU6hMCjMI75M1A2tKUQC"
    assert Spotify.parse_link(f"Listen! https://open.spotify.com/intl-fr/track/{sp}?si=abc") == ("track", sp)
    assert Spotify.parse_link(f"spotify:album:{sp}") == ("album", sp)
    assert Spotify.parse_link(f"https://open.spotify.com/playlist/{sp}") == ("playlist", sp)
    assert Tidal.parse_link("https://tidal.com/browse/track/77646169?u") == ("track", "77646169")
    assert Tidal.parse_link("https://listen.tidal.com/album/77646168/track/77646169") == ("track", "77646169")
    assert Tidal.parse_link("https://tidal.com/album/77646168") == ("album", "77646168")
    assert Tidal.parse_link("https://tidal.com/playlist/0b5df380-47d3-48fe-ae66-8f0d2e1b2d4a") == (
        "playlist", "0b5df380-47d3-48fe-ae66-8f0d2e1b2d4a")
    assert Qobuz.parse_link("https://open.qobuz.com/track/12345") == ("track", "12345")
    assert Qobuz.parse_link("https://play.qobuz.com/album/x3zg4nuoeq1ra") == ("album", "x3zg4nuoeq1ra")
    assert Qobuz.parse_link("https://www.qobuz.com/fr-fr/album/discovery-daft-punk/0724384960650") == (
        "album", "0724384960650")
    assert Qobuz.parse_link("https://www.qobuz.com/us-en/interpreter/daft-punk/36819") == ("artist", "36819")
    yt = YouTubeMusic.parse_link
    assert yt("https://music.youtube.com/watch?v=dQw4w9WgXcQ&list=RDAMVM") == ("track", "dQw4w9WgXcQ")
    assert yt("https://youtu.be/dQw4w9WgXcQ?t=3") == ("track", "dQw4w9WgXcQ")
    assert yt("https://www.youtube.com/watch?feature=share&v=dQw4w9WgXcQ") == ("track", "dQw4w9WgXcQ")
    assert yt("https://music.youtube.com/browse/MPREb_abc") == ("album", "MPREb_abc")
    assert yt("https://music.youtube.com/playlist?list=OLAK5uy_abc") == ("album", "OLAK5uy_abc")
    assert yt("https://music.youtube.com/playlist?list=PLxyz") == ("playlist", "PLxyz")
    assert yt("https://music.youtube.com/channel/UCabc") == ("artist", "UCabc")
    assert Spotify.parse_link("https://tidal.com/browse/track/1") is None


def test_youtube_video_noise():
    assert parse_title("Song (Official Music Video)").core == "song"
    assert parse_title("Song [Lyrics] [4K]").core == "song"
    assert parse_title("Song (Visualizer)").core == "song"
    assert parse_title("Song (Live Video)").tags == {"live"}  # the live tag still counts
    t = parse_track({"videoId": "v", "title": "Daft Punk - Something", "artists": [{"name": "Daft Punk"}]})
    assert t.title == "Something"
    assert _seconds("3:45") == 225 and _seconds("1:02:03") == 3723 and _seconds(None) is None


class LinkSrc(Src):
    @staticmethod
    def parse_link(url):
        return ("track", url.rsplit("/", 1)[1]) if "src.example/track/" in url else (
            ("playlist", "Mix") if "src.example/playlist" in url else None)

    def lookup(self, kind, item_id):
        self.lookups = getattr(self, "lookups", 0) + 1
        return self.playlist(item_id) if kind == "playlist" else next(
            t for t in self.lists["Mix"] if t.id == item_id)

    @classmethod
    def link(cls, target):
        return f"https://src.example/playlist/{target}"


class Other(Dst):
    name, label = "other", "Other"
    catalog = [T("other", "z", "Oiseau", "Django", bit_depth=24, url="https://other.example/z")]


def app(tmp_path, *services):
    store = Store(tmp_path / "t.db")
    store.set_setting("prefs", {"musicbrainz": False})  # no network in tests
    providers = {"src": LinkSrc, "dst": Dst, "other": Other}
    c = TestClient(build(store, providers), base_url="http://127.0.0.1:8765", follow_redirects=False)
    for name in services:
        c.post(f"/connect/{name}", data={"token": "ok"})
    return c, store


def test_convert_a_track(tmp_path, monkeypatch):
    monkeypatch.setattr(Dst, "catalog", [
        T("dst", "a16", "Song", "A", "ISRC1", bit_depth=16, sample_rate=44.1, url="https://dst.example/a16"),
        T("dst", "a24", "Song", "A", "ISRC1", bit_depth=24, sample_rate=96, url="https://dst.example/a24"),
        T("dst", "x", "Oiseau de minuit", "Django Santana", url="https://dst.example/x")])
    c, store = app(tmp_path, "src", "dst", "other")
    page = c.get("/flip", params={"url": "look: https://src.example/track/1"}).text
    assert "✓ found" in page and "dst.example/a24" in page  # the 24-bit copy is preferred
    assert "dst.example/a16" not in page
    assert "Destination: " in page  # in the text to share
    assert "Song" in c.get("/flip").text  # history
    # Sure on one service only (Other has no such ISRC): go=1 opens it directly.
    r = c.get("/flip", params={"url": "https://src.example/track/1", "go": "1"})
    assert r.status_code == 303 and "a24" in r.headers["location"]
    # Oiseau, Django: never "Oiseau de minuit" on Destination; Other has the very song.
    page = c.get("/flip", params={"url": "https://src.example/track/2"}).text
    dst_part = page.split("<h2>Destination")[1].split("<h2>")[0]
    assert "– not found" in dst_part and "dst.example/x" not in dst_part
    assert "✓ found" in page.split("<h2>Other")[1]
    # Found on two services: go=1 shows the page instead of picking one.
    monkeypatch.setattr(Dst, "catalog", Dst.catalog + [T("dst", "o2", "Oiseau", "Django", url="https://dst.example/o2")])
    assert c.get("/flip", params={"url": "https://src.example/track/2", "go": "1"}).status_code == 200


def test_unsure_answer_is_remembered(tmp_path, monkeypatch):
    c, store = app(tmp_path, "src", "dst")
    monkeypatch.setattr(Dst, "catalog", [T("dst", "maybe", "Other", "B", duration=230)])
    page = c.get("/flip", params={"url": "https://src.example/track/3"}).text
    assert "This one" in page
    r = c.post("/flip/answer", data={"service": "src", "kind": "track", "id": "3", "dst": "dst", "choice": "maybe",
                                     "url": "https://src.example/track/3"}, headers={"origin": "http://127.0.0.1:8765"})
    assert r.status_code == 303
    assert "✓ found" in c.get("/flip", params={"url": "https://src.example/track/3"}).text


def test_playlist_link_offers_a_transfer_and_errors_are_plain(tmp_path):
    c, store = app(tmp_path, "src", "dst")
    page = c.get("/flip", params={"url": "https://src.example/playlist/Mix"}).text
    assert 'action="/jobs"' in page and 'name="playlist" value="Mix"' in page
    assert "not a link Reprise can read" in c.get("/flip", params={"url": "hello"}).text
    c2, _ = app(tmp_path / "b" if (tmp_path / "b").mkdir() is None else tmp_path, "dst")
    assert "Connect Source first" in c2.get("/flip", params={"url": "https://src.example/track/1"}).text
