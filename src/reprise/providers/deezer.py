"""Deezer: the public API for the catalog (ISRC and UPC lookups, search), the web player's access for your library.

Deezer stopped accepting new developer apps, so your library (playlists, favorites) and every write go through
the API its own web player uses (gw-light), signed in with your "arl" cookie. That access is unofficial: it can
break when Deezer changes its player, and it may go against Deezer's terms of service. The cookie is your
Deezer session, kept in the system keychain like the other logins.

- No per-track quality to rank: Deezer streams every track in the same quality (FLAC with HiFi).
- Favorites are added one request per song, album or artist: the web player has no bulk call for them.
"""

from __future__ import annotations

import re
import time

import httpx

from ..models import ALBUMS, ARTISTS, LIKED, Album, Artist, Playlist, Track
from ._api import ApiError
from ._http import PacedTransport, Pacer

API = "https://api.deezer.com/"
GW = "https://www.deezer.com/ajax/gw-light.php"
_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"
_LINK = re.compile(r"deezer\.com/(?:[a-z]{2}(?:-[a-z]{2})?/)?(track|album|artist|playlist)/(\d+)")
_EXPLICIT = {1, 4}  # Deezer's explicit statuses: explicit, partially explicit
_WRITE = 100  # tracks per playlist write
_TYPES = {"compile": "compilation"}


def _artists(names_ids: list[tuple[str, str]]) -> dict:
    pairs = [(n, str(i)) for n, i in names_ids if n]
    return {"artists": tuple(n for n, _ in pairs), "artist_ids": tuple(i for _, i in pairs)}


def _year(date: str | None) -> int | None:
    return int(date[:4]) if (date or "")[:4].isdigit() else None


# Public API objects (lowercase keys)

def parse_track(t: dict) -> Track | None:
    if not t or not t.get("id") or t.get("type", "track") != "track":
        return None
    people = [c for c in t.get("contributors") or [] if c.get("role") in (None, "Main", "Featured")]
    who = [(c.get("name"), c.get("id")) for c in people] or [((t.get("artist") or {}).get("name"),
                                                             (t.get("artist") or {}).get("id"))]
    album = t.get("album") or {}
    return Track(
        service="deezer", id=str(t["id"]), title=t.get("title") or "", **_artists(who),
        album=album.get("title") or "",
        duration=float(t["duration"]) if t.get("duration") else None,
        isrc=t.get("isrc"),
        explicit=bool(t.get("explicit_lyrics")) if "explicit_lyrics" in t else None,
        album_type=_TYPES.get(album.get("record_type") or "", album.get("record_type") or ""),
        available=t.get("readable", True) is not False,
        url=f"https://www.deezer.com/track/{t['id']}",
    )


def parse_album(a: dict) -> Album | None:
    if not a or not a.get("id"):
        return None
    artist = a.get("artist") or {}
    kind = a.get("record_type") or ""
    return Album(
        service="deezer", id=str(a["id"]), title=a.get("title") or "",
        **_artists([(artist.get("name"), artist.get("id"))]),
        upc=a.get("upc"), tracks=a.get("nb_tracks"), year=_year(a.get("release_date")),
        album_type=_TYPES.get(kind, kind),
        explicit=bool(a.get("explicit_lyrics")) if "explicit_lyrics" in a else None,
        available=a.get("available", True) is not False,
        url=f"https://www.deezer.com/album/{a['id']}",
    )


def parse_artist(a: dict) -> Artist | None:
    if not a or not a.get("id"):
        return None
    return Artist(service="deezer", id=str(a["id"]), title=a.get("name") or "",
                  url=f"https://www.deezer.com/artist/{a['id']}")


# Web player objects (uppercase keys)

def _explicit(obj: dict, key: str) -> bool | None:
    status = (obj.get(key) or {}).get("EXPLICIT_LYRICS_STATUS")
    if status is None and "EXPLICIT_LYRICS" in obj:
        return str(obj["EXPLICIT_LYRICS"]) == "1"
    return None if status is None else int(status) in _EXPLICIT


def parse_gw_track(t: dict) -> Track | None:
    if not t or not t.get("SNG_ID") or int(t["SNG_ID"]) <= 0:  # negative ids are your uploaded files
        return None
    who = [(a.get("ART_NAME"), a.get("ART_ID")) for a in t.get("ARTISTS") or []] or [(t.get("ART_NAME"),
                                                                                     t.get("ART_ID"))]
    return Track(
        service="deezer", id=str(t["SNG_ID"]), title=t.get("SNG_TITLE") or "", **_artists(who),
        album=t.get("ALB_TITLE") or "",
        duration=float(t["DURATION"]) if str(t.get("DURATION") or "").isdigit() else None,
        isrc=t.get("ISRC") or None,
        explicit=_explicit(t, "EXPLICIT_TRACK_CONTENT"),
        version=t.get("VERSION") or "",
        url=f"https://www.deezer.com/track/{t['SNG_ID']}",
    )


def parse_gw_album(a: dict) -> Album | None:
    if not a or not a.get("ALB_ID"):
        return None
    return Album(
        service="deezer", id=str(a["ALB_ID"]), title=a.get("ALB_TITLE") or "",
        **_artists([(a.get("ART_NAME"), a.get("ART_ID"))]),
        upc=a.get("UPC") or None, year=_year(a.get("ORIGINAL_RELEASE_DATE") or a.get("PHYSICAL_RELEASE_DATE")),
        explicit=_explicit(a, "EXPLICIT_ALBUM_CONTENT"),
        url=f"https://www.deezer.com/album/{a['ALB_ID']}",
    )


def parse_gw_artist(a: dict) -> Artist | None:
    if not a or not a.get("ART_ID"):
        return None
    return Artist(service="deezer", id=str(a["ART_ID"]), title=a.get("ART_NAME") or "",
                  url=f"https://www.deezer.com/artist/{a['ART_ID']}")


def _some(items) -> list:
    return [x for x in items if x]


class Deezer:
    name, label = "deezer", "Deezer"
    fields = [("arl", "arl cookie from deezer.com", "password")]
    secrets = ("arl",)  # your Deezer session: kept in the keychain, never in the database
    steps = [
        ("Open Deezer in a computer's browser, signed in.", "https://www.deezer.com"),
        ("Open the developer tools (F12). Firefox: Storage tab; Chrome or Edge: Application tab. "
         "Then Cookies, https://www.deezer.com.", None),
        ("Copy the value of the cookie named arl (a long string of letters and digits).", None),
        ("Paste it below and press Connect.", None),
    ]
    help = ("The arl cookie is your Deezer session: Reprise keeps it with your other logins, and signing out of "
            "Deezer in that browser revokes it. Deezer no longer accepts new developer apps, so Reprise uses its web "
            "player's access for your library: it may break when Deezer changes, and may go against its terms.")
    rate = 6.0  # the public API allows 50 requests per 5 seconds

    def __init__(self, arl: str = "", tokens: dict | None = None):
        arl = (arl or "").strip()
        if not arl:
            raise LookupError("Deezer needs its arl cookie again")
        self.pacer = Pacer(self.rate)
        self.http = httpx.Client(timeout=30, headers={"User-Agent": _UA},
                                 transport=PacedTransport(httpx.HTTPTransport(), self.pacer))
        # The jar also keeps the session cookie Deezer sets, which its session token (checkForm) belongs to.
        self.http.cookies.set("arl", arl, domain=".deezer.com")
        self.token = None
        me = self._gw("deezer.getUserData")
        self.user_id = str((me.get("USER") or {}).get("USER_ID") or 0)
        if self.user_id == "0":
            raise ValueError("Deezer did not accept this arl cookie: it may be cut, or from a signed-out browser. "
                             "Copy it again from deezer.com while signed in.")

    def tokens(self) -> dict:
        return {}  # the arl cookie is the login; it is kept as a secret

    # Transport

    def _api(self, path: str, **params) -> dict:
        """The public API. It answers errors with HTTP 200 and an "error" object."""
        for attempt in range(4):
            resp = self.http.get(API + path, params=params)
            if resp.status_code >= 400:
                raise ApiError(f"{resp.status_code} {resp.reason_phrase} {resp.text[:200]}".strip())
            body = resp.json()
            error = body.get("error") if isinstance(body, dict) else None
            if not error:
                return body
            if error.get("code") == 800:  # no data: not found
                return {}
            if error.get("code") == 4 and attempt < 3:  # quota: 50 requests per 5 seconds
                time.sleep(5)
                continue
            status = "429" if error.get("code") == 4 else "400"
            raise ApiError(f"{status} Deezer: {error.get('message') or error}")
        return {}

    def _gw(self, method: str, args: dict | None = None, retry: bool = True):
        """The web player's API, signed in with the arl cookie; a session token (checkForm) is fetched first."""
        if self.token is None and method != "deezer.getUserData":
            self.token = self._gw("deezer.getUserData").get("checkForm")
        resp = self.http.post(GW, json=args or {}, params={
            "method": method, "input": "3", "api_version": "1.0",
            "api_token": "null" if method == "deezer.getUserData" else self.token})
        if resp.status_code >= 400:
            raise ApiError(f"{resp.status_code} {resp.reason_phrase} Deezer {method}")
        body = resp.json()
        error = body.get("error")
        if error:
            if retry and ("VALID_TOKEN_REQUIRED" in error or "GATEWAY_ERROR" in error):  # the session token expired
                self.token = None
                return self._gw(method, args, retry=False)
            auth = any(k in error for k in ("NEED_USER_AUTH_REQUIRED", "USER_AUTH_REQUIRED", "VALID_TOKEN_REQUIRED"))
            raise ApiError(f"{'401' if auth else '400'} Deezer {method}: {error}")
        if method == "deezer.getUserData":
            self.token = (body.get("results") or {}).get("checkForm")
        return body.get("results") or {}

    # Links

    @staticmethod
    def parse_link(url: str) -> tuple[str, str] | None:
        m = _LINK.search(url)
        return (m[1], m[2]) if m else None

    def lookup(self, kind: str, item_id: str):
        if kind == "playlist":
            return self.playlist(item_id)
        parse = {"track": parse_track, "album": parse_album, "artist": parse_artist}[kind]
        found = parse(self._api(f"{kind}/{item_id}"))
        if found is None:
            raise LookupError(f"Deezer has no {kind} {item_id}")
        return found

    @classmethod
    def link(cls, target: str) -> str:
        """Where to see what Reprise added: the playlist, or your favorites."""
        return "https://www.deezer.com/" if target in (LIKED, ALBUMS, ARTISTS) else f"https://www.deezer.com/playlist/{target}"

    # Library

    def _profile(self, tab: str) -> list[dict]:
        page = self._gw("deezer.pageProfile", {"USER_ID": self.user_id, "tab": tab, "nb": 10000})
        return ((page.get("TAB") or {}).get(tab) or {}).get("data") or []

    def playlists(self) -> list[Playlist]:
        return [Playlist(str(p["PLAYLIST_ID"]), p.get("TITLE") or str(p["PLAYLIST_ID"]),
                         int(p["NB_SONG"]) if str(p.get("NB_SONG") or "").isdigit() else None,
                         p.get("DESCRIPTION") or "")
                for p in self._profile("playlists") if p.get("PLAYLIST_ID")]

    def playlist(self, playlist_id: str) -> Playlist:
        data = self._gw("deezer.pagePlaylist", {"PLAYLIST_ID": playlist_id, "lang": "en", "header": True,
                                                 "tab": 0}).get("DATA") or {}
        count = str(data.get("NB_SONG") or "")
        return Playlist(playlist_id, data.get("TITLE") or playlist_id, int(count) if count.isdigit() else None,
                        data.get("DESCRIPTION") or "")

    def playlist_tracks(self, playlist_id: str) -> list[Track]:
        if playlist_id == LIKED:
            ids = [x["SNG_ID"] for x in self._gw("song.getFavoriteIds", {"nb": 10000, "start": 0,
                                                                          "checksum": None}).get("data") or []]
            items = []
            for k in range(0, len(ids), 500):
                items += self._gw("song.getListData", {"SNG_IDS": ids[k:k + 500]}).get("data") or []
        else:
            items = self._gw("playlist.getSongs", {"PLAYLIST_ID": playlist_id, "nb": -1}).get("data") or []
        return _some(map(parse_gw_track, items))

    def saved_albums(self) -> list[Album]:
        albums = _some(map(parse_gw_album, self._profile("albums")))
        # The barcode (UPC) finds the exact edition elsewhere: read it from the public API when missing.
        return [a if a.upc else (parse_album(self._api(f"album/{a.id}")) or a) for a in albums]

    def followed_artists(self) -> list[Artist]:
        return _some(map(parse_gw_artist, self._profile("artists")))

    # Catalog

    def by_isrc(self, isrc: str) -> list[Track]:
        """Every copy with this ISRC. Deezer's ISRC lookup returns one copy, not always the album's (a single, a
        compilation): the other copies come from a search for its title and artist."""
        isrc = isrc.strip().upper()
        first = parse_track(self._api(f"track/isrc:{isrc}"))
        if first is None:
            return []
        query = f'track:"{first.title}" artist:"{first.artists[0]}"' if first.artists else first.title
        same = [t for t in map(parse_track, self._api("search", q=query, limit=25).get("data") or [])
                if t and (t.isrc or "").upper() == isrc and t.id != first.id]
        return [first, *same]

    def search(self, query: str) -> list[Track]:
        return _some(map(parse_track, self._api("search", q=query, limit=10).get("data") or []))

    def by_upc(self, upc: str) -> list[Album]:
        for code in dict.fromkeys([upc, upc.lstrip("0"), upc.lstrip("0").zfill(13)]):
            found = parse_album(self._api(f"album/upc:{code}"))
            if found:
                return [found]
        return []

    def search_albums(self, query: str) -> list[Album]:
        return _some(map(parse_album, self._api("search/album", q=query, limit=10).get("data") or []))

    def search_artists(self, query: str) -> list[Artist]:
        return _some(map(parse_artist, self._api("search/artist", q=query, limit=10).get("data") or []))

    def artist_albums(self, artist_id: str) -> list[str]:
        return [a.get("title") or "" for a in self._api(f"artist/{artist_id}/albums", limit=100).get("data") or []]

    def artist_tracks(self, artist_id: str, name: str) -> list[Track]:
        # Search results carry ISRC codes (the artist's top tracks do not). The "artist:" filter is loose: a plain
        # search for the name, kept to this artist's id, is closer.
        found = _some(map(parse_track, self._api("search", q=name, limit=50).get("data") or []))
        return [t for t in found if artist_id in t.artist_ids]

    # Writes

    def create_playlist(self, name: str, description: str) -> str:
        made = self._gw("playlist.create", {"title": name, "status": 1, "description": description or "",
                                            "songs": []})  # status 1: private
        return str(made)

    def add_tracks(self, playlist_id: str, track_ids: list[str]) -> None:
        if playlist_id == LIKED:
            for sng_id in track_ids:  # one request per song: no bulk favorite
                self._gw("favorite_song.add", {"SNG_ID": sng_id})
            return
        for k in range(0, len(track_ids), _WRITE):
            self._gw("playlist.addSongs", {"PLAYLIST_ID": playlist_id, "offset": -1,
                                           "songs": [[int(i), 0] for i in track_ids[k:k + _WRITE]]})

    def remove_tracks(self, playlist_id: str, track_ids: list[str]) -> None:
        for k in range(0, len(track_ids), _WRITE):
            self._gw("playlist.deleteSongs", {"PLAYLIST_ID": playlist_id,
                                              "songs": [[int(i), 0] for i in track_ids[k:k + _WRITE]]})

    def save_albums(self, ids: list[str]) -> None:
        for alb_id in ids:
            self._gw("album.addFavorite", {"ALB_ID": alb_id})

    def follow_artists(self, ids: list[str]) -> None:
        for art_id in ids:
            self._gw("artist.addFavorite", {"ART_ID": art_id})

    def delete_playlist(self, playlist_id: str) -> None:
        self._gw("playlist.delete", {"PLAYLIST_ID": playlist_id})
