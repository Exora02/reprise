"""Deezer: public API shapes (recorded), the web player's API (session token, writes), links."""

import json

import httpx
import pytest

from reprise.models import LIKED
from reprise.providers import deezer as dz

PUBLIC_TRACK = {"id": 3135561, "readable": True, "title": "Something About Us", "title_version": "",
                "isrc": "GBDUW0000064", "duration": 232, "explicit_lyrics": False,
                "artist": {"id": 27, "name": "Daft Punk", "type": "artist"},
                "album": {"id": 302127, "title": "Discovery", "type": "album"}, "type": "track"}
GW_TRACK = {"SNG_ID": "3135561", "SNG_TITLE": "Something About Us", "VERSION": "(Love Theme)", "ART_ID": "27",
            "ART_NAME": "Daft Punk", "ARTISTS": [{"ART_ID": "27", "ART_NAME": "Daft Punk"}], "ALB_TITLE": "Discovery",
            "DURATION": "232", "ISRC": "GBDUW0000064", "EXPLICIT_TRACK_CONTENT": {"EXPLICIT_LYRICS_STATUS": 1}}


def fake(monkeypatch, handler):
    monkeypatch.setattr(dz.httpx, "HTTPTransport", lambda: httpx.MockTransport(handler))


def gw_server(calls, results):
    """A web player API: getUserData gives the user and a session token; other methods need that token."""
    def handler(request):
        if request.url.host == "api.deezer.com":
            calls.append(("api", request.url.path))
            return httpx.Response(200, json=results.get(request.url.path, {"error": {"code": 800}}))
        method = request.url.params["method"]
        args = json.loads(request.content or b"{}")
        calls.append((method, args, request.url.params["api_token"], request.headers.get("cookie", "")))
        if method == "deezer.getUserData":
            return httpx.Response(200, json={"error": [], "results": {"checkForm": "tok", "USER": {"USER_ID": 42}}})
        if request.url.params["api_token"] != "tok":
            return httpx.Response(200, json={"error": {"VALID_TOKEN_REQUIRED": "Invalid CSRF token"}, "results": {}})
        return httpx.Response(200, json={"error": [], "results": results.get(method, {})})
    return handler


def test_parsing_and_links():
    t = dz.parse_track(PUBLIC_TRACK)
    assert (t.id, t.artists, t.isrc, t.duration, t.explicit) == ("3135561", ("Daft Punk",), "GBDUW0000064", 232, False)
    g = dz.parse_gw_track(GW_TRACK)
    assert (g.title, g.version, g.explicit, g.artist_ids) == ("Something About Us", "(Love Theme)", True, ("27",))
    assert dz.parse_gw_track({"SNG_ID": "-5", "SNG_TITLE": "my upload"}) is None
    a = dz.parse_album({"id": 302127, "title": "Discovery", "upc": "724384960650", "nb_tracks": 14,
                        "release_date": "2001-03-07", "record_type": "compile", "artist": {"id": 27, "name": "Daft Punk"}})
    assert (a.upc, a.tracks, a.year, a.album_type) == ("724384960650", 14, 2001, "compilation")
    assert dz.Deezer.parse_link("https://www.deezer.com/fr/track/3135561?utm=x") == ("track", "3135561")
    assert dz.Deezer.parse_link("https://deezer.com/playlist/908622995") == ("playlist", "908622995")
    assert dz.Deezer.parse_link("https://open.spotify.com/track/x") is None


def test_web_player_session_and_writes(monkeypatch):
    calls = []
    fake(monkeypatch, gw_server(calls, {
        "playlist.getSongs": {"data": [GW_TRACK]},
        "song.getFavoriteIds": {"data": [{"SNG_ID": "3135561"}]},
        "song.getListData": {"data": [GW_TRACK]},
        "deezer.pageProfile": {"TAB": {"playlists": {"data": [{"PLAYLIST_ID": "7", "TITLE": "Mix", "NB_SONG": "3"}]}}},
        "playlist.create": 99,
    }))
    d = dz.Deezer(arl="secret-arl")
    assert d.user_id == "42" and "arl=secret-arl" in calls[0][3]
    d.token = "expired"  # renewed once, then the call goes through
    assert [t.id for t in d.playlist_tracks("7")] == ["3135561"]
    assert [t.title for t in d.playlist_tracks(LIKED)] == ["Something About Us"]
    assert [(p.id, p.name, p.count) for p in d.playlists()] == [("7", "Mix", 3)]
    assert d.create_playlist("New", "desc") == "99"
    d.add_tracks("99", ["1", "2"])
    d.add_tracks(LIKED, ["3", "4"])
    d.remove_tracks("99", ["1"])
    sent = [(c[0], c[1]) for c in calls if c[0] in ("playlist.addSongs", "favorite_song.add", "playlist.deleteSongs")]
    assert sent == [("playlist.addSongs", {"PLAYLIST_ID": "99", "offset": -1, "songs": [[1, 0], [2, 0]]}),
                    ("favorite_song.add", {"SNG_ID": "3"}), ("favorite_song.add", {"SNG_ID": "4"}),
                    ("playlist.deleteSongs", {"PLAYLIST_ID": "99", "songs": [[1, 0]]})]
    assert all(c[2] == "tok" for c in calls if c[0] in ("playlist.addSongs", "playlist.deleteSongs"))


def test_bad_cookie_and_catalog_errors(monkeypatch):
    def signed_out(request):
        return httpx.Response(200, json={"error": [], "results": {"checkForm": "t", "USER": {"USER_ID": 0}}})
    fake(monkeypatch, signed_out)
    with pytest.raises(ValueError, match="did not accept this arl"):
        dz.Deezer(arl="old")
    with pytest.raises(LookupError):
        dz.Deezer(arl="")

    calls, quota = [], iter([True, False])
    def catalog(request):
        if request.url.host != "api.deezer.com":
            return gw_server(calls, {})(request)
        if request.url.path == "/track/isrc:GBDUW0000064":
            if next(quota):  # Deezer's quota answer: HTTP 200, error code 4
                return httpx.Response(200, json={"error": {"type": "Exception", "message": "Quota limit exceeded", "code": 4}})
            return httpx.Response(200, json=PUBLIC_TRACK)
        return httpx.Response(200, json={"error": {"type": "DataException", "message": "no data", "code": 800}})
    fake(monkeypatch, catalog)
    monkeypatch.setattr(dz.time, "sleep", lambda s: None)
    d = dz.Deezer(arl="ok")
    assert [t.id for t in d.by_isrc("gbduw0000064")] == ["3135561"]
    assert d.by_isrc("XX0000000000") == [] and d.by_upc("0724384960650") == []
