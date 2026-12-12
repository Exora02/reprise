"""Parsers for each service's payloads (shapes from the Minim / service API docs)."""

from reprise.providers.qobuz import parse_track as qobuz
from reprise.providers.spotify import _item_track
from reprise.providers.spotify import parse_track as spotify
from reprise.providers.tidal import _duration, parse_tracks


def test_spotify():
    item = {"item": {"type": "track", "id": "1", "name": "Song", "artists": [{"name": "A"}],
                     "album": {"name": "Alb", "album_type": "compilation"}, "duration_ms": 201000,
                     "explicit": True, "external_ids": {"isrc": "X"}}}
    t = spotify(_item_track(item))
    assert (t.title, t.artists, t.duration, t.isrc, t.album_type, t.explicit) == ("Song", ("A",), 201, "X",
                                                                                  "compilation", True)
    assert spotify({"type": "episode", "id": "e"}) is None
    assert spotify({"type": "track", "id": None, "is_local": True}) is None


def test_tidal():
    doc = {
        "data": [{"id": "9", "type": "tracks",
                  "attributes": {"title": "Song", "version": "Live", "duration": "PT3M25S", "isrc": "X",
                                 "explicit": False, "mediaTags": ["HIRES_LOSSLESS", "LOSSLESS"],
                                 "availability": ["STREAM", "DJ"]},
                  "relationships": {"artists": {"data": [{"id": "a1", "type": "artists"}]},
                                    "albums": {"data": [{"id": "b1", "type": "albums"}]}}}],
        "included": [{"id": "a1", "type": "artists", "attributes": {"name": "A"}},
                     {"id": "b1", "type": "albums", "attributes": {"title": "Alb", "type": "ALBUM"}}],
    }
    (t,) = parse_tracks(doc)
    assert (t.artists, t.album, t.duration, t.bit_depth, t.version, t.album_type) == (("A",), "Alb", 205, 24,
                                                                                       "Live", "album")
    assert _duration("PT1H2M3.5S") == 3723.5 and _duration("") is None


def test_qobuz():
    t = qobuz({"id": 5, "title": "Song", "version": "Remastered", "isrc": "X", "duration": 200,
               "parental_warning": True, "maximum_bit_depth": 24, "maximum_sampling_rate": 192.0,
               "performer": {"name": "A"}, "album": {"title": "Alb", "release_type": "album"}})
    assert (t.id, t.artists, t.quality_label, t.explicit, t.album_type) == ("5", ("A",), "24/192", True, "album")


def test_albums_and_artists():
    from reprise.providers import qobuz as q
    from reprise.providers import spotify as s
    from reprise.providers import tidal as t

    a = s.parse_album({"id": "1", "name": "Alb", "artists": [{"id": "x", "name": "A"}], "total_tracks": 10,
                       "release_date": "2001-03-12", "external_ids": {"upc": "123"}, "album_type": "album"})
    assert (a.upc, a.tracks, a.year, a.artist_ids) == ("123", 10, 2001, ("x",))
    doc = {"data": [{"id": "7", "type": "albums",
                     "attributes": {"title": "Alb", "barcodeId": "0123", "numberOfItems": 10,
                                    "releaseDate": "2001-03-12", "mediaTags": ["LOSSLESS"]},
                     "relationships": {"artists": {"data": [{"id": "9", "type": "artists"}]}}}],
           "included": [{"id": "9", "type": "artists", "attributes": {"name": "A"}}]}
    (b,) = t.parse_albums(doc)
    assert (b.upc, b.tracks, b.year, b.artists, b.artist_ids, b.quality_label) == ("0123", 10, 2001, ("A",), ("9",),
                                                                                   "16/44.1")
    rel = {"data": [{"id": "9", "type": "artists"}], "included": [{"id": "9", "type": "artists",
                                                                   "attributes": {"name": "A"}}]}
    assert [x.title for x in t.parse_artists(rel)] == ["A"]
    c = q.parse_album({"id": "z", "title": "Alb", "upc": "0123", "tracks_count": 10, "artist": {"id": 3, "name": "A"},
                       "release_date_original": "2001-03-12", "maximum_bit_depth": 24, "maximum_sampling_rate": 96})
    assert (c.year, c.artist_ids, c.quality_label) == (2001, ("3",), "24/96")
    assert q.parse_artist({"id": 3, "name": {"display": "A"}}).title == "A"


def test_playlist_details():
    from reprise.providers import spotify as s
    from reprise.providers import tidal as t

    p = s.parse_playlist({"id": "1", "name": "Mix", "description": "Rock &amp; roll",
                          "images": [{"url": "https://mosaic.scdn.co/640/x", "width": 640}]})
    assert p.description == "Rock & roll" and p.covers == ()  # auto mosaic is not copied
    p = s.parse_playlist({"id": "1", "name": "Mix", "images": [{"url": "https://i.scdn.co/image/ab67", "width": None}]})
    assert p.covers == (("https://i.scdn.co/image/ab67", 0),)
    doc = {"data": {"id": "u", "type": "playlists", "attributes": {"name": "Mix", "description": "d"},
                    "relationships": {"coverArt": {"data": [{"id": "a", "type": "artworks"}]}}},
           "included": [{"id": "a", "type": "artworks", "attributes": {
               "files": [{"href": "https://r/1080.jpg", "meta": {"width": 1080, "height": 1080}}]}}]}
    assert t.parse_playlist(doc).covers == (("https://r/1080.jpg", 1080),)


def test_youtube_music():
    from reprise.providers import youtube as y

    t = y.parse_track({"videoId": "ZrOKjDZOtkA", "title": "Wonderwall (Remastered)",
                       "artists": [{"name": "Oasis", "id": "UCmMUZ"}],
                       "album": {"name": "(What's The Story) Morning Glory? (Remastered)", "id": "MPREb"},
                       "duration_seconds": 259, "isExplicit": False, "isAvailable": True})
    assert (t.id, t.artists, t.artist_ids, t.duration, t.isrc) == ("ZrOKjDZOtkA", ("Oasis",), ("UCmMUZ",), 259, None)
    assert t.url == "https://music.youtube.com/watch?v=ZrOKjDZOtkA"
    assert y.parse_track({"title": "no video id"}) is None
    a = y.parse_album({"browseId": "MPREb_G8", "title": "Beautiful", "type": "Album", "year": "2015",
                       "artists": [{"name": "Project 46", "id": "UCX"}]})
    assert (a.title, a.artists, a.year, a.album_type) == ("Beautiful", ("Project 46",), 2015, "album")
    a = y.parse_album({"browseId": "MPREb_I", "title": "Morning Glory", "artist": "Oasis", "year": "1995"})
    assert a.artists == ("Oasis",)
    assert y.parse_artist({"browseId": "UCxEq", "artist": "WildVibes"}).title == "WildVibes"


def test_youtube_music_rejects_headers_without_a_login():
    import pytest

    from reprise.providers.youtube import YouTubeMusic

    with pytest.raises(ValueError, match="not from a signed-in"):
        YouTubeMusic("accept: */*\ncookie: CONSENT=1")


def test_youtube_headers_pasted_from_windows_are_cleaned():
    from reprise.providers.youtube import clean_headers

    raw = ("POST /youtubei/v1/browse?prettyPrint=false HTTP/2\r\nHost: music.youtube.com\r\n"
           "Connection: keep-alive\r\nauthorization: SAPISIDHASH 1_abc \r\ncookie: SAPISID=x; HSID=y\r\n"
           "X-Goog-AuthUser: 0\r\n\r\n")
    assert clean_headers(raw) == ("Host: music.youtube.com\nauthorization: SAPISIDHASH 1_abc\n"
                                  "cookie: SAPISID=x; HSID=y\nX-Goog-AuthUser: 0")
