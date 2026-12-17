"""YouTube Music, through ytmusicapi (unofficial: the official YouTube Data API allows about 100 searches a
day, too few for a library).

- No ISRC codes on YouTube Music: matching uses title, artists, length and album. Expect more items to check.
- Search keeps official songs ("songs" results), not music videos or uploads.
- No audio quality to rank: every version streams at the same quality.
- Login: the request headers of a signed-in music.youtube.com tab. They hold your Google session cookie,
  so Reprise keeps them in the system keychain. Logging out of YouTube Music in the browser revokes them.
"""

from __future__ import annotations

import re
import time

from ..models import ALBUMS, ARTISTS, LIKED, Album, Artist, Playlist, Track
from ._http import MAX_WAIT, Pacer, TooLongToWait, wait_text

BIG = 100_000  # "everything" for ytmusicapi's library listings
# Set by the HTTP library itself; a copied value (with Windows line ends, "keep-alive\r") is refused.
_HOP_BY_HOP = {"connection", "keep-alive", "te", "trailers", "transfer-encoding", "upgrade", "proxy-connection"}


def clean_headers(raw: str) -> str:
    """Copied request headers, made safe for ytmusicapi: Windows line ends and stray spaces removed, the
    request line ("POST /youtubei/v1/browse HTTP/2") and connection-management headers dropped."""
    lines = []
    for line in raw.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = line.strip()
        if not line or re.match(r"^(GET|POST|PUT|OPTIONS|HEAD)\s", line):
            continue
        if line.split(":", 1)[0].strip().lower() in _HOP_BY_HOP:
            continue
        lines.append(line)
    return "\n".join(lines)


# A video id (watch, youtu.be, shorts), a browse page (album MPRE..., playlist VL...), a channel, or a list.
_VIDEO = re.compile(r"(?:youtube\.com/(?:watch\?(?:[^\s#]*&)?v=|shorts/|embed/)|youtu\.be/)([\w-]{11})")
_PAGE = re.compile(r"music\.youtube\.com/(browse|channel)/([\w-]+)")
_LIST = re.compile(r"youtube\.com/(?:playlist|watch)\?(?:[^\s#]*&)?list=([\w-]+)")


def parse_link(url: str) -> tuple[str, str] | None:
    if m := _VIDEO.search(url):
        return "track", m[1]
    if m := _PAGE.search(url):
        page = m[2]
        if page.startswith("MPRE"):
            return "album", page
        if page.startswith("VL"):
            return "playlist", page[2:]
        return ("artist", page) if page.startswith("UC") else None
    if m := _LIST.search(url):
        return ("album" if m[1].startswith("OLAK5uy") else "playlist"), m[1]
    return None


def _seconds(length: str | None) -> float | None:
    """"3:45" or "1:02:03" to seconds."""
    parts = (length or "").split(":")
    return float(sum(int(p) * 60 ** k for k, p in enumerate(reversed(parts)))) if all(
        p.isdigit() for p in parts) else None


def _video_title(title: str, artists: tuple[str, ...]) -> str:
    """Music videos are often titled "Artist - Song": keep the song."""
    for name in artists:
        for sep in (" - ", " – "):
            if title.lower().startswith(name.lower() + sep):
                return title[len(name) + len(sep):]
    return title


def _artists(obj: dict) -> dict:
    arts = [a for a in obj.get("artists") or [] if a.get("name")]
    return {"artists": tuple(a["name"] for a in arts), "artist_ids": tuple(a.get("id") or "" for a in arts)}


def parse_track(t: dict) -> Track | None:
    if not t or not t.get("videoId"):
        return None
    album = t.get("album") or {}
    who = _artists(t)
    return Track(
        service="youtube", id=t["videoId"], title=_video_title(t.get("title") or "", who["artists"]), **who,
        album=album.get("name") or "",
        duration=float(t["duration_seconds"]) if t.get("duration_seconds") else None,
        explicit=t.get("isExplicit"),
        available=t.get("isAvailable", True) is not False,
        url=f"https://music.youtube.com/watch?v={t['videoId']}",
    )


def parse_album(a: dict) -> Album | None:
    if not a or not a.get("browseId"):
        return None
    artists = _artists(a) if a.get("artists") else {"artists": (a["artist"],) if a.get("artist") else ()}
    year = str(a.get("year") or "")
    return Album(
        service="youtube", id=a["browseId"], title=a.get("title") or "", **artists,
        year=int(year) if year.isdigit() else None,
        tracks=a.get("trackCount"),
        album_type=(a.get("type") or "").lower(),
        explicit=a.get("isExplicit"),
        url=f"https://music.youtube.com/browse/{a['browseId']}",
    )


def parse_artist(a: dict) -> Artist | None:
    if not a or not a.get("browseId"):
        return None
    return Artist(service="youtube", id=a["browseId"], title=a.get("artist") or a.get("name") or "",
                  url=f"https://music.youtube.com/channel/{a['browseId']}")


def _some(items) -> list:
    return [x for x in items if x]


def _paced_session(pacer: Pacer):
    """A requests session that waits for its slot and honors Retry-After, like the httpx transport."""
    import requests
    from requests.adapters import HTTPAdapter

    class Adapter(HTTPAdapter):
        def send(self, request, **kwargs):
            for attempt in range(6):
                pacer.wait()
                resp = super().send(request, **kwargs)
                if resp.status_code not in (429, 502, 503, 504):
                    pacer.ok()
                    return resp
                try:
                    pause = float(resp.headers["retry-after"])
                except (KeyError, ValueError):
                    pause = min(60.0, 2.0 ** attempt)
                if pause > MAX_WAIT:
                    raise TooLongToWait(f"{resp.status_code} music.youtube.com asks to wait about "
                                        f"{wait_text(pause)} before the next request.",
                                        "music.youtube.com", time.time() + pause)
                pacer.slow_down(pause)
            return resp

    session = requests.Session()
    session.mount("https://", Adapter())
    return session


class YouTubeMusic:
    name, label = "youtube", "YouTube Music"
    fields = [("headers", "Request headers from music.youtube.com", "textarea")]
    secrets = ("headers",)  # your Google session: kept in the keychain, never in the database
    steps = [
        ("Open YouTube Music, signed in.", "https://music.youtube.com"),
        ("Open the developer tools (F12), Network tab, then click Library in the page.", None),
        ("Pick a request named browse and copy its request headers. Firefox: right click, Copy Request Headers. "
         "Chrome or Edge: Headers, Request Headers, view source, then select and copy.", None),
        ("Paste them below and press Connect.", None),
    ]
    help = ("These headers are your Google session: Reprise keeps them with your other logins, and signing out of "
            "YouTube Music revokes them. YouTube Music access is unofficial and may go against its terms of service.")
    rate = 2.0

    def __init__(self, headers: str = "", tokens: dict | None = None):
        import ytmusicapi

        headers = clean_headers(headers)
        if not headers:
            raise LookupError("YouTube Music needs its request headers again")
        if "sapisidhash" not in headers.lower() or "cookie" not in headers.lower():
            raise ValueError("These headers are not from a signed-in YouTube Music request. In the Network tab, "
                             "pick a request named browse while signed in: its headers include "
                             "\"authorization: SAPISIDHASH ...\" and a cookie.")
        self.pacer = Pacer(self.rate)
        auth = ytmusicapi.setup(headers_raw=headers)  # validates the headers and builds the login
        self.c = ytmusicapi.YTMusic(auth, requests_session=_paced_session(self.pacer))

    def tokens(self) -> dict:
        return {}  # the headers are the login; they are kept as a secret

    @classmethod
    def link(cls, target: str) -> str:
        """Where to see what Reprise added: the playlist, or the library section."""
        library = {LIKED: "https://music.youtube.com/playlist?list=LM", ALBUMS: "https://music.youtube.com/library/albums",
                   ARTISTS: "https://music.youtube.com/library/subscriptions"}
        return library.get(target) or "https://music.youtube.com/playlist?list={}".format(target)

    parse_link = staticmethod(parse_link)

    def lookup(self, kind: str, item_id: str):
        """One song, album, artist or playlist by its id."""
        if kind == "playlist":
            return self.playlist(item_id)
        if kind == "track":
            tracks = self.c.get_watch_playlist(videoId=item_id, limit=1).get("tracks") or []
            t = next((t for t in tracks if t.get("videoId") == item_id), None)
            if t is None:
                raise LookupError(f"YouTube Music has no song {item_id}")
            return parse_track({**t, "duration_seconds": t.get("duration_seconds") or _seconds(t.get("length"))})
        if kind == "album":
            browse = item_id if item_id.startswith("MPRE") else self.c.get_album_browse_id(item_id)
            return parse_album({**self.c.get_album(browse), "browseId": browse})
        return parse_artist({"browseId": item_id, "artist": self.c.get_artist(item_id).get("name")})

    # Library

    def playlists(self) -> list[Playlist]:
        out = []
        for p in self.c.get_library_playlists(limit=None):
            if p.get("playlistId") in ("LM", "SE"):  # Liked music and Episodes are listed separately
                continue
            count = str(p.get("count") or "").replace(",", "")
            out.append(Playlist(p["playlistId"], p.get("title") or p["playlistId"],
                                int(count) if count.isdigit() else None))
        return out

    def playlist(self, playlist_id: str) -> Playlist:
        p = self.c.get_playlist(playlist_id, limit=1)
        return Playlist(playlist_id, p.get("title") or "", p.get("trackCount"), p.get("description") or "")

    def playlist_tracks(self, playlist_id: str) -> list[Track]:
        if playlist_id == LIKED:
            items = self.c.get_liked_songs(limit=BIG).get("tracks", [])
        else:
            items = self.c.get_playlist(playlist_id, limit=None).get("tracks", [])
        return _some(map(parse_track, items))

    def saved_albums(self) -> list[Album]:
        return _some(map(parse_album, self.c.get_library_albums(limit=BIG)))

    def followed_artists(self) -> list[Artist]:
        return _some(map(parse_artist, self.c.get_library_subscriptions(limit=BIG)))

    # Catalog

    def by_isrc(self, isrc: str) -> list[Track]:
        return []  # YouTube Music has no ISRC codes: matching goes through search

    def search(self, query: str) -> list[Track]:
        return _some(map(parse_track, self.c.search(query, filter="songs", limit=10)))

    def by_upc(self, upc: str) -> list[Album]:
        return []

    def search_albums(self, query: str) -> list[Album]:
        return _some(map(parse_album, self.c.search(query, filter="albums", limit=10)))

    def search_artists(self, query: str) -> list[Artist]:
        return _some(map(parse_artist, self.c.search(query, filter="artists", limit=10)))

    def artist_albums(self, artist_id: str) -> list[str]:
        a = self.c.get_artist(artist_id)
        return [r.get("title") or "" for key in ("albums", "singles") for r in (a.get(key) or {}).get("results", [])]

    def artist_tracks(self, artist_id: str, name: str) -> list[Track]:
        return _some(map(parse_track, (self.c.get_artist(artist_id).get("songs") or {}).get("results", [])))

    # Writes

    def create_playlist(self, name: str, description: str) -> str:
        result = self.c.create_playlist(name, description or "", privacy_status="PRIVATE")
        if not isinstance(result, str):
            raise RuntimeError(f"YouTube Music did not create the playlist: {result}")
        return result

    def add_tracks(self, playlist_id: str, track_ids: list[str]) -> None:
        if playlist_id == LIKED:
            from ytmusicapi.models.content.enums import LikeStatus

            for video_id in track_ids:  # one request per song: YouTube Music has no bulk like
                self.c.rate_song(video_id, LikeStatus.LIKE)
            return
        for k in range(0, len(track_ids), 50):
            self.c.add_playlist_items(playlist_id, track_ids[k:k + 50], duplicates=False)

    def remove_tracks(self, playlist_id: str, track_ids: list[str]) -> None:
        """Remove every occurrence: YouTube Music needs each entry's setVideoId."""
        wanted = set(track_ids)
        entries = [{"videoId": t["videoId"], "setVideoId": t["setVideoId"]}
                   for t in self.c.get_playlist(playlist_id, limit=None).get("tracks", [])
                   if t.get("videoId") in wanted and t.get("setVideoId")]
        for k in range(0, len(entries), 50):
            self.c.remove_playlist_items(playlist_id, entries[k:k + 50])

    def save_albums(self, ids: list[str]) -> None:
        from ytmusicapi.models.content.enums import LikeStatus

        for browse_id in ids:  # an album is saved by liking its audio playlist
            playlist = self.c.get_album(browse_id).get("audioPlaylistId")
            if playlist:
                self.c.rate_playlist(playlist, LikeStatus.LIKE)

    def follow_artists(self, ids: list[str]) -> None:
        for k in range(0, len(ids), 50):
            self.c.subscribe_artists(ids[k:k + 50])

    def delete_playlist(self, playlist_id: str) -> None:
        self.c.delete_playlist(playlist_id)
