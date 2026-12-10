"""Qobuz has no official public API. This uses the Web Player API through Minim,
which can break when Qobuz changes its web player, and may not be allowed by
Qobuz's terms of service. Use at your own risk."""

from __future__ import annotations

from datetime import datetime, timezone

from ..models import LIKED, Album, Artist, Playlist, Track
from ._http import pace


def _name(n) -> str:
    return (n.get("display") if isinstance(n, dict) else n) or ""


def _release(album: dict) -> str:
    kinds = " ".join(str(album.get(k) or "") for k in ("release_type", "product_type")).lower()
    return "compilation" if "compilation" in kinds else kinds.split(" ")[0]


def parse_track(t: dict) -> Track | None:
    if not t or not t.get("id"):
        return None
    album = t.get("album") or {}
    who = t.get("performer") or album.get("artist") or {}
    return Track(
        service="qobuz", id=str(t["id"]), title=t.get("title", ""),
        artists=(_name(who.get("name")),) if who.get("name") else (),
        artist_ids=(str(who["id"]),) if who.get("id") else (),
        album=album.get("title", ""),
        duration=float(t["duration"]) if t.get("duration") else None,
        isrc=t.get("isrc"),
        explicit=t.get("parental_warning"),
        version=t.get("version") or "",
        album_type=_release(album),
        bit_depth=t.get("maximum_bit_depth"),
        sample_rate=t.get("maximum_sampling_rate"),
        available=t.get("streamable", True) is not False,
        url=f"https://open.qobuz.com/track/{t['id']}",
    )


def _year(a: dict) -> int | None:
    if (a.get("release_date_original") or "")[:4].isdigit():
        return int(a["release_date_original"][:4])
    if a.get("released_at"):
        return datetime.fromtimestamp(a["released_at"], timezone.utc).year
    return None


def parse_album(a: dict) -> Album | None:
    if not a or not a.get("id"):
        return None
    who = a.get("artist") or {}
    return Album(
        service="qobuz", id=str(a["id"]), title=a.get("title", ""),
        artists=(_name(who.get("name")),) if who.get("name") else (),
        artist_ids=(str(who["id"]),) if who.get("id") else (),
        upc=a.get("upc"),
        tracks=a.get("tracks_count"),
        year=_year(a),
        version=a.get("version") or "",
        album_type=_release(a),
        explicit=a.get("parental_warning"),
        bit_depth=a.get("maximum_bit_depth"),
        sample_rate=a.get("maximum_sampling_rate"),
        available=a.get("streamable", True) is not False,
        url=f"https://open.qobuz.com/album/{a['id']}",
    )


def parse_artist(a: dict) -> Artist | None:
    if not a or not a.get("id"):
        return None
    return Artist(service="qobuz", id=str(a["id"]), title=_name(a.get("name")),
                  url=f"https://open.qobuz.com/artist/{a['id']}")


def _some(items) -> list:
    return [x for x in items if x]


class Qobuz:
    name, label = "qobuz", "Qobuz"
    fields = [("username", "Email or username", "text"), ("password", "Password", "password")]
    help = ("Qobuz has no public API: reprise logs in like the Qobuz Web Player. Your password is sent to Qobuz "
            "only and never stored; the session token is kept locally by Minim. This may break or go against "
            "Qobuz's terms of service.")
    rate = 3.0

    secrets: tuple[str, ...] = ()  # the password is never kept: only the session token is

    def __init__(self, username: str = "", password: str = "", tokens: dict | None = None):
        from minim.api import qobuz

        token = (tokens or {}).get("user_auth_token")
        login = {"user_auth_token": token} if token else {"username": username, "password": password}
        self.c = qobuz.PrivateQobuzAPIClient(auth_flow="password", credential_handler="kwargs",
                                             store_tokens=False, **login)
        pace(self.c, self.rate)

    def tokens(self) -> dict:
        return {"user_auth_token": self.c._client.headers.get("x-user-auth-token")}

    def _pages(self, fn, key: str | None, *args, **kw) -> list[dict]:
        out, offset = [], 0
        while True:
            resp = fn(*args, limit=50, offset=offset, **kw)
            page = resp.get(key, {}) if key else resp
            items = page.get("items", [])
            out += items
            offset += 50
            more = page.get("has_more") if "has_more" in page else offset < page.get("total", 0)
            if not items or not more:
                return out

    # Library

    def playlists(self) -> list[Playlist]:
        return [Playlist(str(p["id"]), p["name"], p.get("tracks_count"), p.get("description") or "")
                for p in self._pages(self.c.playlists.get_my_playlists, "playlists")]

    def playlist(self, playlist_id: str) -> Playlist:
        # Qobuz builds playlist covers from album art and has no custom covers to copy.
        p = self.c.playlists.get_playlist(playlist_id, limit=1)
        return Playlist(str(p["id"]), p["name"], p.get("tracks_count"), p.get("description") or "")

    def playlist_tracks(self, playlist_id: str) -> list[Track]:
        if playlist_id == LIKED:
            return _some(map(parse_track, self._pages(self.c.tracks.get_my_saved_tracks, "tracks")))
        items = self._pages(self.c.playlists.get_playlist, "tracks", playlist_id, expand="tracks")
        return _some(map(parse_track, items))

    def saved_albums(self) -> list[Album]:
        return _some(map(parse_album, self._pages(self.c.albums.get_my_saved_albums, "albums")))

    def followed_artists(self) -> list[Artist]:
        return _some(map(parse_artist, self._pages(self.c.artists.get_my_followed_artists, "artists")))

    # Catalog

    def by_isrc(self, isrc: str) -> list[Track]:
        return [t for t in self.search(isrc) if t.isrc and t.isrc.upper() == isrc.upper()]

    def search(self, query: str) -> list[Track]:
        return _some(map(parse_track, self.c.search.search_tracks(query, limit=10).get("tracks", {}).get("items", [])))

    def by_upc(self, upc: str) -> list[Album]:
        return [a for a in self.search_albums(upc) if (a.upc or "").lstrip("0") == upc.lstrip("0")]

    def search_albums(self, query: str) -> list[Album]:
        return _some(map(parse_album, self.c.search.search_albums(query, limit=10).get("albums", {}).get("items", [])))

    def search_artists(self, query: str) -> list[Artist]:
        return _some(map(parse_artist,
                         self.c.search.search_artists(query, limit=10).get("artists", {}).get("items", [])))

    def artist_albums(self, artist_id: str) -> list[str]:
        return [a.get("title", "") for a in self.c.artists.get_artist_releases(artist_id, limit=50).get("items", [])]

    # Writes

    def create_playlist(self, name: str, description: str) -> str:
        return str(self.c.playlists.create_playlist(name, description=description, public=False)["id"])

    def _chunks(self, fn, ids: list[str]) -> None:
        for k in range(0, len(ids), 50):
            fn(ids[k:k + 50])

    def add_tracks(self, playlist_id: str, track_ids: list[str]) -> None:
        if playlist_id == LIKED:
            return self._chunks(self.c.tracks.save_tracks, track_ids)
        self._chunks(lambda c: self.c.playlists.add_playlist_tracks(playlist_id, c), track_ids)

    def save_albums(self, ids: list[str]) -> None:
        self._chunks(self.c.albums.save_albums, ids)

    def follow_artists(self, ids: list[str]) -> None:
        self._chunks(self.c.artists.follow_artists, ids)

    def delete_playlist(self, playlist_id: str) -> None:
        self.c.playlists.delete_playlist(playlist_id)
