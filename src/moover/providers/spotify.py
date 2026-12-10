from __future__ import annotations

from ..models import LIKED, Playlist, Track

REDIRECT_URI = "http://127.0.0.1:8766/callback"


def parse_track(t: dict) -> Track | None:
    if not t or t.get("type", "track") != "track" or t.get("is_local") or not t.get("id"):
        return None
    album = t.get("album") or {}
    return Track(
        service="spotify",
        id=t["id"],
        title=t["name"],
        artists=tuple(a["name"] for a in t.get("artists", [])),
        album=album.get("name", ""),
        duration=t["duration_ms"] / 1000 if t.get("duration_ms") else None,
        isrc=(t.get("external_ids") or {}).get("isrc"),
        explicit=t.get("explicit"),
        album_type=(album.get("album_type") or "").lower(),
        available=t.get("is_playable", True) is not False,
        url=(t.get("external_urls") or {}).get("spotify", f"https://open.spotify.com/track/{t['id']}"),
    )


def _item_track(item: dict) -> dict | None:
    # Playlist items moved from "track" to "item" in the February 2026 API changes; accept both.
    return item.get("item") or item.get("track")


class Spotify:
    name, label = "spotify", "Spotify"
    fields = [("client_id", "Client ID", "text")]
    help = (f"Create an app at developer.spotify.com/dashboard (Web API), add the redirect URI "
            f"{REDIRECT_URI}, and paste its Client ID. Development Mode needs a Premium owner and allows 5 users.")

    def __init__(self, client_id: str):
        from minim.api import spotify

        self.c = spotify.SpotifyWebAPIClient(
            auth_flow="pkce", client_id=client_id, redirect_uri=REDIRECT_URI,
            scopes=spotify.SpotifyWebAPIClient.resolve_scopes(["playlists", "library", "follow"]),
            redirect_handler="http.server", open_browser=True,
        )

    def _pages(self, fn, *args, **kw) -> list[dict]:
        out, offset = [], 0
        while True:
            page = fn(*args, limit=50, offset=offset, **kw)
            out += page.get("items", [])
            offset += 50
            if not page.get("next"):
                return out

    def playlists(self) -> list[Playlist]:
        pls = [Playlist(LIKED, "Liked Songs")]
        for p in self._pages(self.c.users.get_my_playlists):
            n = (p.get("items") or p.get("tracks") or {}).get("total")
            pls.append(Playlist(p["id"], p["name"], n))
        return pls

    def playlist_tracks(self, playlist_id: str) -> list[Track]:
        if playlist_id == LIKED:
            items = self._pages(self.c.users.get_my_saved_tracks)
        else:
            items = self._pages(self.c.playlists.get_playlist_items, playlist_id)
        return [t for t in (parse_track(_item_track(i)) for i in items) if t]

    def _search(self, q: str) -> list[Track]:
        res = self.c.search.search(q, "track", limit=10)
        return [t for t in map(parse_track, res.get("tracks", {}).get("items", [])) if t]

    def by_isrc(self, isrc: str) -> list[Track]:
        return [t for t in self._search(f"isrc:{isrc}") if t.isrc and t.isrc.upper() == isrc.upper()]

    def search(self, query: str) -> list[Track]:
        return self._search(query)

    def create_playlist(self, name: str, description: str) -> str:
        return self.c.playlists.create_playlist(name, description=description, public=False)["id"]

    def add_tracks(self, playlist_id: str, track_ids: list[str]) -> None:
        uris = [f"spotify:track:{i}" for i in track_ids]
        size = 40 if playlist_id == LIKED else 100
        for k in range(0, len(uris), size):
            chunk = uris[k:k + size]
            if playlist_id == LIKED:
                self.c.users.save_items(chunk)
            else:
                self.c.playlists.add_playlist_items(playlist_id, chunk)

    def delete_playlist(self, playlist_id: str) -> None:
        self.c.playlists.unfollow_playlist(playlist_id)
