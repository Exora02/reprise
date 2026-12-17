"""Qobuz has no official public API. This uses the Web Player API,
which can break when Qobuz changes its web player, and may not be allowed by
Qobuz's terms of service. Use at your own risk.

Login: Qobuz retired email and password logins around April 2026. You now sign in
on qobuz.com (with its captcha), which sends you back to Reprise with a code that is
traded for a session token, the same way the Qobuz web player does it."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from urllib.parse import urlencode

import httpx

from ..models import ALBUMS, ARTISTS, LIKED, Album, Artist, Playlist, Track
from ._api import Client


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


# open.qobuz.com/track/1, play.qobuz.com/album/abc, www.qobuz.com/fr-fr/album/name/abc, .../interpreter/name/1
_LINK = re.compile(r"(?:open|play)\.qobuz\.com/(track|album|artist|playlist)/(\w+)"
                   r"|qobuz\.com/[a-z]{2}-[a-z]{2}/(album|interpreter|playlists)/[^/\s?#]+/(\w+)")
_KINDS = {"interpreter": "artist", "playlists": "playlist"}


def _some(items) -> list:
    return [x for x in items if x]


def web_player_credentials() -> tuple[str, str]:
    """The Qobuz web player's app id and OAuth private key, read from its public JavaScript bundle."""
    with httpx.Client(base_url="https://play.qobuz.com", follow_redirects=True, timeout=30) as web:
        bundle_path = re.search(r"/resources/[^\"'<>\s]+/bundle\.js", web.get("login").text)
        if not bundle_path:
            raise RuntimeError("The Qobuz web player changed: its bundle.js was not found.")
        bundle = web.get(bundle_path.group(0)).text
    keys = re.search(r'production:\{api:\{appId:"([^"]+)",appSecret.*?privateKey:\s*"([^"]+)"', bundle, re.S)
    if not keys:
        raise RuntimeError("The Qobuz web player changed: its app id was not found.")
    return keys.group(1), keys.group(2)


class Qobuz:
    name, label = "qobuz", "Qobuz"
    fields: list = []  # nothing to type: the login happens on qobuz.com
    steps = [
        ("Press Connect: qobuz.com opens. Sign in there, and Qobuz sends you back here.", None),
    ]
    help = ("Qobuz has no public API, so Reprise uses the web player's access. Reprise never sees your password. "
            "It can break when Qobuz changes its player, and may go against Qobuz's terms of service.")
    # Qobuz returns to the root URL with ?code_autorisation=..., like the qobuz-dl login that is known to work.
    callback = "/"
    AUTH_URL = "https://www.qobuz.com/signin/oauth"
    API_URL = "https://www.qobuz.com/api.json/0.2/"
    rate = 3.0
    secrets: tuple[str, ...] = ()

    @classmethod
    def start_login(cls, form: dict, base_url: str) -> tuple[str, dict]:
        app_id, private_key = web_player_credentials()
        redirect = f"{base_url}{cls.callback}"
        url = f"{cls.AUTH_URL}?{urlencode({'ext_app_id': app_id, 'redirect_url': redirect})}"
        return url, {"app_id": app_id, "private_key": private_key}

    @classmethod
    def finish_login(cls, query: dict, ctx: dict) -> tuple[dict, dict]:
        code = query.get("code_autorisation") or query.get("code")
        if not code:
            raise RuntimeError("Qobuz did not send a login code back.")
        resp = httpx.get(f"{cls.API_URL}oauth/callback", timeout=30, headers={"X-App-Id": ctx["app_id"]},
                         params={"code": code, "private_key": ctx["private_key"], "app_id": ctx["app_id"]})
        if resp.status_code >= 400:
            raise RuntimeError(f"{resp.status_code} from Qobuz: {resp.text[:300]}")
        body = resp.json()
        token = body.get("token") or body.get("user_auth_token")
        if not token:
            raise RuntimeError("Qobuz accepted the login but sent no session token.")
        return {"app_id": ctx["app_id"]}, {"user_auth_token": token}

    def __init__(self, app_id: str = "", tokens: dict | None = None):
        token = (tokens or {}).get("user_auth_token")
        if not token:
            raise LookupError("Qobuz needs a new login")
        self.token = token
        self.api = Client(self.API_URL, self.rate, headers={
            "X-App-Id": app_id or web_player_credentials()[0], "X-User-Auth-Token": token})
        self.pacer = self.api.pacer

    def tokens(self) -> dict:
        return {"user_auth_token": self.token}

    def _pages(self, path: str, key: str | None, **params) -> list[dict]:
        out, offset = [], 0
        while True:
            resp = self.api.get(path, limit=50, offset=offset, **params)
            page = resp.get(key, {}) if key else resp
            items = page.get("items", [])
            out += items
            offset += 50
            more = page.get("has_more") if "has_more" in page else offset < page.get("total", 0)
            if not items or not more:
                return out

    @classmethod
    def link(cls, target: str) -> str:
        """Where to see what Reprise added: the playlist, or the library section."""
        library = {LIKED: "https://play.qobuz.com/user/library/favorites/tracks", ALBUMS: "https://play.qobuz.com/user/library/favorites/albums",
                   ARTISTS: "https://play.qobuz.com/user/library/favorites/artists"}
        return library.get(target) or "https://play.qobuz.com/playlist/{}".format(target)

    @staticmethod
    def parse_link(url: str) -> tuple[str, str] | None:
        m = _LINK.search(url)
        if not m:
            return None
        return (m[1], m[2]) if m[1] else (_KINDS.get(m[3], m[3]), m[4])

    def lookup(self, kind: str, item_id: str):
        """One track, album, artist or playlist by its id."""
        if kind == "playlist":
            return self.playlist(item_id)
        parse = {"track": parse_track, "album": parse_album, "artist": parse_artist}[kind]
        return parse(self.api.get(f"{kind}/get", **{f"{kind}_id": item_id}))

    # Library

    def playlists(self) -> list[Playlist]:
        return [Playlist(str(p["id"]), p["name"], p.get("tracks_count"), p.get("description") or "")
                for p in self._pages("playlist/getUserPlaylists", "playlists")]

    def playlist(self, playlist_id: str) -> Playlist:
        # Qobuz builds playlist covers from album art and has no custom covers to copy.
        p = self.api.get("playlist/get", playlist_id=playlist_id, limit=1)
        return Playlist(str(p["id"]), p["name"], p.get("tracks_count"), p.get("description") or "")

    def playlist_tracks(self, playlist_id: str) -> list[Track]:
        if playlist_id == LIKED:
            items = self._pages("favorite/getUserFavorites", "tracks", type="tracks")
        else:
            items = self._pages("playlist/get", "tracks", playlist_id=playlist_id, extra="tracks")
        return _some(map(parse_track, items))

    def saved_albums(self) -> list[Album]:
        return _some(map(parse_album, self._pages("favorite/getUserFavorites", "albums", type="albums")))

    def followed_artists(self) -> list[Artist]:
        return _some(map(parse_artist, self._pages("favorite/getUserFavorites", "artists", type="artists")))

    # Catalog

    def by_isrc(self, isrc: str) -> list[Track]:
        return [t for t in self.search(isrc) if t.isrc and t.isrc.upper() == isrc.upper()]

    def search(self, query: str) -> list[Track]:
        return _some(map(parse_track, self.api.get("track/search", query=query, limit=10).get("tracks", {}).get("items", [])))

    def by_upc(self, upc: str) -> list[Album]:
        return [a for a in self.search_albums(upc) if (a.upc or "").lstrip("0") == upc.lstrip("0")]

    def search_albums(self, query: str) -> list[Album]:
        return _some(map(parse_album, self.api.get("album/search", query=query, limit=10).get("albums", {}).get("items", [])))

    def search_artists(self, query: str) -> list[Artist]:
        found = self.api.get("artist/search", query=query, limit=10).get("artists", {}).get("items", [])
        return _some(map(parse_artist, found))

    def artist_albums(self, artist_id: str) -> list[str]:
        return [a.get("title", "") for a in self.api.get("artist/getReleasesGrid", artist_id=artist_id, limit=50).get("items", [])]

    # Writes

    def create_playlist(self, name: str, description: str) -> str:
        made = self.api.request("POST", "playlist/create", data={
            "name": name, "description": description, "is_public": "false", "is_collaborative": "false"})
        return str(made["id"])

    def add_tracks(self, playlist_id: str, track_ids: list[str]) -> None:
        for k in range(0, len(track_ids), 50):
            ids = ",".join(track_ids[k:k + 50])
            if playlist_id == LIKED:
                self.api.request("POST", "favorite/create", data={"track_ids": ids})
            else:
                self.api.request("POST", "playlist/addTracks", params={"playlist_id": playlist_id, "track_ids": ids})

    def remove_tracks(self, playlist_id: str, track_ids: list[str]) -> None:
        """Remove every occurrence: Qobuz removes playlist entries by their playlist_track_id."""
        wanted = set(track_ids)
        entries = [str(t["playlist_track_id"]) for t in self._pages("playlist/get", "tracks", playlist_id=playlist_id,
                                                                    extra="tracks")
                   if str(t.get("id")) in wanted and t.get("playlist_track_id")]
        for k in range(0, len(entries), 50):
            self.api.request("POST", "playlist/deleteTracks",
                             data={"playlist_id": playlist_id, "playlist_track_ids": ",".join(entries[k:k + 50])})

    def save_albums(self, ids: list[str]) -> None:
        for k in range(0, len(ids), 50):
            self.api.request("POST", "favorite/create", data={"album_ids": ",".join(ids[k:k + 50])})

    def follow_artists(self, ids: list[str]) -> None:
        for k in range(0, len(ids), 50):
            self.api.request("POST", "favorite/create", data={"artist_ids": ",".join(ids[k:k + 50])})

    def delete_playlist(self, playlist_id: str) -> None:
        self.api.request("POST", "playlist/delete", data={"playlist_id": playlist_id})
