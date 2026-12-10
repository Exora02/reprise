"""Parsers for each service's payloads (shapes from the Minim / service API docs)."""

from moover.providers.qobuz import parse_track as qobuz
from moover.providers.spotify import _item_track
from moover.providers.spotify import parse_track as spotify
from moover.providers.tidal import _duration, parse_tracks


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
