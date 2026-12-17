from __future__ import annotations

import base64
import html
import re

from ..models import ALBUMS, ARTISTS, LIKED, Album, Artist, Playlist, Track
from ..oauth import BrowserLogin
from ._api import ApiError, OAuthClient



def _artists(obj: dict) -> dict:
    arts = obj.get("artists") or []
    return {"artists": tuple(a["name"] for a in arts), "artist_ids": tuple(a.get("id") or "" for a in arts)}


def _url(obj: dict, kind: str) -> str:
    return (obj.get("external_urls") or {}).get("spotify") or f"https://open.spotify.com/{kind}/{obj['id']}"


def parse_track(t: dict) -> Track | None:
    if not t or t.get("type", "track") != "track" or t.get("is_local") or not t.get("id"):
        return None
    album = t.get("album") or {}
    return Track(
        service="spotify", id=t["id"], title=t["name"], **_artists(t),
        album=album.get("name", ""),
        duration=t["duration_ms"] / 1000 if t.get("duration_ms") else None,
        isrc=(t.get("external_ids") or {}).get("isrc"),
        explicit=t.get("explicit"),
        album_type=(album.get("album_type") or "").lower(),
        available=t.get("is_playable", True) is not False,
        url=_url(t, "track"),
    )


def parse_album(a: dict) -> Album | None:
    if not a or not a.get("id"):
        return None
    return Album(
        service="spotify", id=a["id"], title=a["name"], **_artists(a),
        upc=(a.get("external_ids") or {}).get("upc"),
        tracks=a.get("total_tracks"),
        year=int(a["release_date"][:4]) if (a.get("release_date") or "")[:4].isdigit() else None,
        album_type=(a.get("album_type") or "").lower(),
        url=_url(a, "album"),
    )


def parse_artist(a: dict) -> Artist | None:
    if not a or not a.get("id"):
        return None
    return Artist(service="spotify", id=a["id"], title=a["name"], url=_url(a, "artist"))


def parse_playlist(p: dict) -> Playlist:
    # Covers Spotify builds from album art live on mosaic.scdn.co: only custom covers are worth copying.
    covers = tuple((i["url"], i.get("width") or 0) for i in p.get("images") or []
                   if i.get("url") and "mosaic.scdn.co" not in i["url"])
    return Playlist(p["id"], p["name"], (p.get("items") or p.get("tracks") or {}).get("total"),
                    html.unescape(p.get("description") or ""), covers)


_LINK = re.compile(r"(?:open|play)\.spotify\.com/(?:intl-[\w-]+/)?(?:embed/)?(track|album|artist|playlist)/(\w{22})"
                   r"|spotify:(track|album|artist|playlist):(\w{22})")


def _item_track(item: dict) -> dict | None:
    # Playlist items moved from "track" to "item" in the February 2026 API changes; accept both.
    return item.get("item") or item.get("track")


def _some(items) -> list:
    return [x for x in items if x]


class Spotify(BrowserLogin):
    name, label = "spotify", "Spotify"
    fields = [("client_id", "Client ID", "text")]
    steps = [
        ("Open the Spotify developer dashboard and log in. The account that creates the app needs Premium.",
         "https://developer.spotify.com/dashboard"),
        ("Click Create app. Any name and description work.", None),
        ("In Redirect URIs, paste exactly {redirect} and click Add.", None),
        ("Tick Web API, accept the terms, and Save.", None),
        ("Open the app's Settings and copy its Client ID.", None),
        ("Moving music for another Spotify account than yours? Add its email in the app's User Management.", None),
        ("Paste the Client ID below and press Connect. Spotify asks you to approve.", None),
    ]
    help = ("If Spotify shows \"Invalid redirect URI\", the address in your app differs from the one above: it must "
            "match exactly, with 127.0.0.1 (not localhost). Personal apps allow up to 5 users.")
    oauth = {"authorize": "https://accounts.spotify.com/authorize", "token": "https://accounts.spotify.com/api/token",
             "scopes": ["playlist-read-private", "playlist-read-collaborative", "playlist-modify-private",
                        "playlist-modify-public", "user-library-read", "user-library-modify", "user-follow-read",
                        "user-follow-modify", "ugc-image-upload"]}
    rate = 3.0  # requests per second; Spotify uses a rolling 30-second window
    secrets: tuple[str, ...] = ()  # fields kept in the vault to reconnect

    def __init__(self, client_id: str, tokens: dict | None = None):
        if not (tokens or {}).get("access_token"):
            raise LookupError("Spotify needs a new login")
        self.api = OAuthClient("https://api.spotify.com/v1/", self.rate, self.oauth["token"], client_id, tokens)
        self.pacer = self.api.pacer

    def tokens(self) -> dict:
        return self.api.tokens()

    def _pages(self, path: str, **params) -> list[dict]:
        out, offset = [], 0
        while True:
            page = self.api.get(path, limit=50, offset=offset, **params)
            out += page.get("items", [])
            offset += 50
            if not page.get("next"):
                return out

    @classmethod
    def link(cls, target: str) -> str:
        """Where to see what Reprise added: the playlist, or the library section."""
        library = {LIKED: "https://open.spotify.com/collection/tracks", ALBUMS: "https://open.spotify.com/collection/albums",
                   ARTISTS: "https://open.spotify.com/collection/artists"}
        return library.get(target) or "https://open.spotify.com/playlist/{}".format(target)

    @staticmethod
    def parse_link(url: str) -> tuple[str, str] | None:
        """(kind, id) for an open.spotify.com address or a spotify: URI."""
        m = _LINK.search(url)
        return (m[1] or m[3], m[2] or m[4]) if m else None

    def lookup(self, kind: str, item_id: str):
        """One track, album, artist or playlist by its id."""
        if kind == "playlist":
            return self.playlist(item_id)
        parse = {"track": parse_track, "album": parse_album, "artist": parse_artist}[kind]
        return parse(self.api.get(f"{kind}s/{item_id}"))

    # Library

    def playlists(self) -> list[Playlist]:
        return [parse_playlist(p) for p in self._pages("me/playlists")]

    def playlist(self, playlist_id: str) -> Playlist:
        return parse_playlist(self.api.get(f"playlists/{playlist_id}", fields="id,name,description,images"))

    def playlist_tracks(self, playlist_id: str) -> list[Track]:
        items = self._pages("me/tracks" if playlist_id == LIKED else f"playlists/{playlist_id}/items")
        return _some(parse_track(_item_track(i)) for i in items)

    def saved_albums(self) -> list[Album]:
        return _some(parse_album(i.get("album")) for i in self._pages("me/albums"))

    def followed_artists(self) -> list[Artist]:
        out, cursor = [], None
        while True:
            page = self.api.get("me/following", type="artist", limit=50, after=cursor).get("artists", {})
            out += _some(map(parse_artist, page.get("items", [])))
            cursor = (page.get("cursors") or {}).get("after")
            if not page.get("next") or not cursor:
                return out

    # Catalog

    def _search(self, q: str, kind: str) -> list[dict]:
        return self.api.get("search", q=q, type=kind, limit=10).get(f"{kind}s", {}).get("items", [])

    def by_isrc(self, isrc: str) -> list[Track]:
        found = _some(map(parse_track, self._search(f"isrc:{isrc}", "track")))
        return [t for t in found if t.isrc and t.isrc.upper() == isrc.upper()]

    def search(self, query: str) -> list[Track]:
        return _some(map(parse_track, self._search(query, "track")))

    def by_upc(self, upc: str) -> list[Album]:
        ids = [a["id"] for a in self._search(f"upc:{upc}", "album")][:20]
        if not ids:
            return []
        full = _some(map(parse_album, self.api.get("albums", ids=",".join(ids)).get("albums", [])))
        return [a for a in full if (a.upc or "").lstrip("0") == upc.lstrip("0")]

    def search_albums(self, query: str) -> list[Album]:
        return _some(map(parse_album, self._search(query, "album")))

    def search_artists(self, query: str) -> list[Artist]:
        return _some(map(parse_artist, self._search(query, "artist")))

    def artist_tracks(self, artist_id: str, name: str) -> list[Track]:
        """Tracks by this artist: the artist: filter keeps a common name ("Stephen") from drowning in
        tracks titled Stephen or by other Stephens."""
        name = name.replace('"', " ")
        return [t for t in map(parse_track, self._search(f'artist:"{name}"', "track")) if t]

    def artist_albums(self, artist_id: str) -> list[str]:
        # Personal apps got "400 Invalid limit" with 50 in live use: two pages of 10.
        names = []
        for offset in (0, 10):
            page = self.api.get(f"artists/{artist_id}/albums", limit=10, offset=offset)
            names += [a["name"] for a in page.get("items", [])]
            if not page.get("next"):
                break
        return names

    # Writes

    def create_playlist(self, name: str, description: str) -> str:
        return self.api.request("POST", "me/playlists", json={
            "name": name, "description": description, "public": False})["id"]

    def _save(self, kind: str, ids: list[str]) -> None:
        uris = [f"spotify:{kind}:{i}" for i in ids]
        for k in range(0, len(uris), 40):  # PUT /me/library replaced the per-type endpoints in February 2026
            self.api.request("PUT", "me/library", params={"uris": ",".join(uris[k:k + 40])})

    def add_tracks(self, playlist_id: str, track_ids: list[str]) -> None:
        if playlist_id == LIKED:
            return self._save("track", track_ids)
        uris = [f"spotify:track:{i}" for i in track_ids]
        for k in range(0, len(uris), 100):
            self.api.request("POST", f"playlists/{playlist_id}/items", json={"uris": uris[k:k + 100]})

    def remove_tracks(self, playlist_id: str, track_ids: list[str]) -> None:
        """Remove every occurrence of these tracks from a playlist (yours, or collaborative)."""
        uris = [{"uri": f"spotify:track:{i}"} for i in dict.fromkeys(track_ids)]
        for k in range(0, len(uris), 100):
            self.api.request("DELETE", f"playlists/{playlist_id}/items", json={"items": uris[k:k + 100]})

    def save_albums(self, ids: list[str]) -> None:
        self._save("album", ids)

    def follow_artists(self, ids: list[str]) -> None:
        self._save("artist", ids)

    cover_max_bytes = 190_000  # Spotify accepts up to 256 KB of base64 JPEG

    def set_cover(self, playlist_id: str, jpeg: bytes) -> None:
        self.api.request("PUT", f"playlists/{playlist_id}/images", content=base64.b64encode(jpeg),
                         headers={"Content-Type": "image/jpeg"})

    def delete_playlist(self, playlist_id: str) -> None:
        """Spotify has no deletion: a playlist you own is unfollowed, which removes it from your library."""
        try:
            self.api.request("DELETE", f"playlists/{playlist_id}/followers")
        except ApiError as e:
            if str(e)[:3] not in ("404", "410"):
                raise
            self.api.request("DELETE", "me/library", params={"uris": f"spotify:playlist:{playlist_id}"})
