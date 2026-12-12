"""Qobuz has no official public API. This uses the Web Player API through Minim,
which can break when Qobuz changes its web player, and may not be allowed by
Qobuz's terms of service. Use at your own risk.

Login: Qobuz retired email and password logins around April 2026. You now sign in
on qobuz.com (with its captcha), which sends you back to Reprise with a code that is
traded for a session token, the same way the Qobuz web player does it."""

from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import urlencode

import httpx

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
    fields: list = []  # nothing to type: the login happens on qobuz.com
    help = ("Connect opens qobuz.com: sign in there and you come back here. Qobuz has no public API, so "
            "Reprise uses the web player's access. It can break when Qobuz changes its player, and may go "
            "against Qobuz's terms of service.")
    # Qobuz returns to the root URL with ?code_autorisation=..., like the qobuz-dl login that is known to work.
    callback = "/"
    AUTH_URL = "https://www.qobuz.com/signin/oauth"
    API_URL = "https://www.qobuz.com/api.json/0.2"
    rate = 3.0

    secrets: tuple[str, ...] = ()

    @classmethod
    def start_login(cls, form: dict, port: int) -> tuple[str, dict]:
        from minim.api.qobuz import PrivateQobuzAPIClient

        # The web player's app id and OAuth private key, read from its public JavaScript bundle.
        app_id, private_key, _ = PrivateQobuzAPIClient._resolve_app_credentials()
        redirect = f"http://127.0.0.1:{port}{cls.callback}"
        url = f"{cls.AUTH_URL}?{urlencode({'ext_app_id': app_id, 'redirect_url': redirect})}"
        return url, {"app_id": app_id, "private_key": private_key}

    @classmethod
    def finish_login(cls, query: dict, ctx: dict) -> tuple[dict, dict]:
        code = query.get("code_autorisation") or query.get("code")
        if not code:
            raise RuntimeError("Qobuz did not send a login code back.")
        resp = httpx.get(f"{cls.API_URL}/oauth/callback", timeout=30, headers={"X-App-Id": ctx["app_id"]},
                         params={"code": code, "private_key": ctx["private_key"], "app_id": ctx["app_id"]})
        if resp.status_code >= 400:
            raise RuntimeError(f"{resp.status_code} from Qobuz: {resp.text[:300]}")
        body = resp.json()
        token = body.get("token") or body.get("user_auth_token")
        if not token:
            raise RuntimeError("Qobuz accepted the login but sent no session token.")
        return {"app_id": ctx["app_id"]}, {"user_auth_token": token}

    def __init__(self, app_id: str = "", tokens: dict | None = None):
        from minim.api import qobuz

        token = (tokens or {}).get("user_auth_token")
        if not token:
            raise LookupError("Qobuz needs a new login")
        # With the app id known, Minim does not fetch the web player bundle again.
        self.c = qobuz.PrivateQobuzAPIClient(auth_flow="password", credential_handler="kwargs", app_id=app_id or None,
                                             store_tokens=False, user_auth_token=token)
        self.pacer = pace(self.c, self.rate)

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
