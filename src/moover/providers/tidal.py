from __future__ import annotations

import re

from ..models import LIKED, Playlist, Track

REDIRECT_URI = "http://127.0.0.1:8766/callback"
_BATCH = 20


def _duration(s: str | None) -> float | None:
    m = re.fullmatch(r"P(?:\d+D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:([\d.]+)S)?", s or "")
    if not m or not any(m.groups()):
        return None
    h, mi, sec = m.groups()
    return int(h or 0) * 3600 + int(mi or 0) * 60 + float(sec or 0)


def parse_tracks(resp: dict) -> list[Track]:
    """Parse a JSON:API tracks document (data + included artists/albums)."""
    data = resp.get("data") or []
    data = data if isinstance(data, list) else [data]
    inc = {(i["type"], i["id"]): i.get("attributes", {}) for i in resp.get("included", [])}
    out = []
    for d in data:
        if d.get("type") != "tracks":
            continue
        a, rel = d.get("attributes", {}), d.get("relationships", {})
        artists = [inc.get(("artists", r["id"]), {}).get("name") for r in rel.get("artists", {}).get("data", [])]
        albums = [inc.get(("albums", r["id"]), {}) for r in rel.get("albums", {}).get("data", [])]
        album = albums[0] if albums else {}
        tags = set(a.get("mediaTags", []))
        hires, lossless = "HIRES_LOSSLESS" in tags, "LOSSLESS" in tags
        out.append(Track(
            service="tidal",
            id=str(d["id"]),
            title=a.get("title", ""),
            artists=tuple(n for n in artists if n),
            album=album.get("title", ""),
            duration=_duration(a.get("duration")),
            isrc=a.get("isrc"),
            explicit=a.get("explicit"),
            version=a.get("version") or "",
            album_type=(album.get("type") or "").lower(),
            bit_depth=24 if hires else 16 if lossless else None,
            sample_rate=None if hires else 44.1 if lossless else None,  # TIDAL does not expose the hi-res rate
            atmos="DOLBY_ATMOS" in tags,
            available="STREAM" in a.get("availability", ["STREAM"]),
            url=f"https://tidal.com/browse/track/{d['id']}",
        ))
    return out


def _next(resp: dict) -> str | None:
    return (resp.get("links") or {}).get("meta", {}).get("nextCursor")


class Tidal:
    name, label = "tidal", "TIDAL"
    fields = [("client_id", "Client ID", "text"), ("client_secret", "Client secret", "password")]
    help = (f"Create an app at developer.tidal.com/dashboard, add the redirect URI {REDIRECT_URI}, "
            "enable the playlists, collection, search and user scopes, and paste its credentials.")

    def __init__(self, client_id: str, client_secret: str = ""):
        from minim.api import tidal

        cls = tidal.TIDALAPIClient
        self.c = cls(
            auth_flow="pkce", client_id=client_id, client_secret=client_secret or None,
            redirect_uri=REDIRECT_URI,
            scopes=cls.resolve_scopes(["playlists", "collection", "search", "user"]),
            redirect_handler="http.server", open_browser=True,
        )

    def _all(self, fn, *args, **kw) -> tuple[list[dict], list[dict]]:
        data, included, cursor = [], [], None
        while True:
            resp = fn(*args, cursor=cursor, **kw)
            data += resp.get("data", [])
            included += resp.get("included", [])
            cursor = _next(resp)
            if not cursor:
                return data, included

    def _hydrate(self, ids: list[str]) -> list[Track]:
        found: dict[str, Track] = {}
        for k in range(0, len(ids), _BATCH):
            resp = self.c.tracks.get_tracks(ids[k:k + _BATCH], expand=["albums", "artists"])
            found.update((t.id, t) for t in parse_tracks(resp))
        return [found[i] for i in ids if i in found]

    def playlists(self) -> list[Playlist]:
        data, included = self._all(self.c.users.get_user_followed_playlists, include_metadata=True)
        attrs = {i["id"]: i.get("attributes", {}) for i in included if i.get("type") == "playlists"}
        pls = [Playlist(LIKED, "My Tracks")]
        for d in data:
            if d.get("type") == "playlists":
                a = attrs.get(d["id"], d.get("attributes", {}))
                pls.append(Playlist(d["id"], a.get("name", d["id"]), a.get("numberOfItems")))
        return pls

    def playlist_tracks(self, playlist_id: str) -> list[Track]:
        if playlist_id == LIKED:
            data, _ = self._all(self.c.users.get_user_saved_tracks)
        else:
            data, _ = self._all(self.c.playlists.get_playlist_items, playlist_id)
        return self._hydrate([str(d["id"]) for d in data if d.get("type") == "tracks"])

    def by_isrc(self, isrc: str) -> list[Track]:
        return parse_tracks(self.c.tracks.get_tracks(isrcs=isrc, expand=["albums", "artists"]))

    def search(self, query: str) -> list[Track]:
        resp = self.c.search.search_tracks(query)
        return self._hydrate([str(d["id"]) for d in resp.get("data", []) if d.get("type") == "tracks"][:10])

    def create_playlist(self, name: str, description: str) -> str:
        return self.c.playlists.create_playlist(name, description=description, public=False)["data"]["id"]

    def add_tracks(self, playlist_id: str, track_ids: list[str]) -> None:
        for k in range(0, len(track_ids), _BATCH):
            chunk = track_ids[k:k + _BATCH]
            if playlist_id == LIKED:
                self.c.users.save_tracks(chunk)
            else:
                self.c.playlists.add_playlist_items(playlist_id, [(i, "tracks") for i in chunk])

    def delete_playlist(self, playlist_id: str) -> None:
        self.c.playlists.delete_playlist(playlist_id)
