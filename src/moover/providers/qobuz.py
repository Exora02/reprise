"""Qobuz has no official public API. This uses the Web Player API through Minim,
which can break when Qobuz changes its web player, and may not be allowed by
Qobuz's terms of service. Use at your own risk."""

from __future__ import annotations

from ..models import LIKED, Playlist, Track


def parse_track(t: dict) -> Track | None:
    if not t or not t.get("id"):
        return None
    album = t.get("album") or {}
    performer = (t.get("performer") or {}).get("name") or (album.get("artist") or {}).get("name")
    release = " ".join(str(album.get(k) or "") for k in ("release_type", "product_type")).lower()
    return Track(
        service="qobuz",
        id=str(t["id"]),
        title=t.get("title", ""),
        artists=(performer,) if performer else (),
        album=album.get("title", ""),
        duration=float(t["duration"]) if t.get("duration") else None,
        isrc=t.get("isrc"),
        explicit=t.get("parental_warning"),
        version=t.get("version") or "",
        album_type="compilation" if "compilation" in release else release.split(" ")[0],
        bit_depth=t.get("maximum_bit_depth"),
        sample_rate=t.get("maximum_sampling_rate"),
        available=t.get("streamable", True) is not False,
        url=f"https://open.qobuz.com/track/{t['id']}",
    )


def _tracks(items) -> list[Track]:
    return [t for t in map(parse_track, items) if t]


class Qobuz:
    name, label = "qobuz", "Qobuz"
    fields = [("username", "Email or username", "text"), ("password", "Password", "password")]
    help = ("Qobuz has no public API: moover logs in like the Qobuz Web Player. Your password is sent to Qobuz "
            "only and never stored; the session token is kept locally by Minim. This may break or go against "
            "Qobuz's terms of service.")

    def __init__(self, username: str = "", password: str = ""):
        from minim.api import qobuz

        # Without credentials, Minim reuses the session token stored at the last login.
        creds = {"username": username, "password": password} if password else {}
        self.c = qobuz.PrivateQobuzAPIClient(auth_flow="password", credential_handler="kwargs", **creds)

    def _pages(self, fn, key: str, *args, **kw) -> list[dict]:
        out, offset = [], 0
        while True:
            page = fn(*args, limit=50, offset=offset, **kw).get(key, {})
            items = page.get("items", [])
            out += items
            offset += 50
            if not items or offset >= page.get("total", 0):
                return out

    def playlists(self) -> list[Playlist]:
        pls = [Playlist(LIKED, "Favorite tracks")]
        for p in self._pages(self.c.playlists.get_my_playlists, "playlists"):
            pls.append(Playlist(str(p["id"]), p["name"], p.get("tracks_count")))
        return pls

    def playlist_tracks(self, playlist_id: str) -> list[Track]:
        if playlist_id == LIKED:
            return _tracks(self._pages(self.c.tracks.get_my_saved_tracks, "tracks"))
        return _tracks(self._pages(self.c.playlists.get_playlist, "tracks", playlist_id, expand="tracks"))

    def by_isrc(self, isrc: str) -> list[Track]:
        return [t for t in self.search(isrc) if t.isrc and t.isrc.upper() == isrc.upper()]

    def search(self, query: str) -> list[Track]:
        return _tracks(self.c.search.search_tracks(query, limit=10).get("tracks", {}).get("items", []))

    def create_playlist(self, name: str, description: str) -> str:
        return str(self.c.playlists.create_playlist(name, description=description, public=False)["id"])

    def add_tracks(self, playlist_id: str, track_ids: list[str]) -> None:
        for k in range(0, len(track_ids), 50):
            chunk = track_ids[k:k + 50]
            if playlist_id == LIKED:
                self.c.tracks.save_tracks(chunk)
            else:
                self.c.playlists.add_playlist_tracks(playlist_id, chunk)

    def delete_playlist(self, playlist_id: str) -> None:
        self.c.playlists.delete_playlist(playlist_id)
