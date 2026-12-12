from __future__ import annotations

import base64
import hashlib
import re
from datetime import datetime

import httpx

from ..models import LIKED, Album, Artist, Playlist, Track
from ..oauth import BrowserLogin
from ._http import oauth_tokens, pace

_UNUSED_REDIRECT = "https://127.0.0.1/unused"  # Reprise runs the login itself (oauth.py); never visited
_BATCH = 20


def _duration(s: str | None) -> float | None:
    m = re.fullmatch(r"P(?:\d+D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:([\d.]+)S)?", s or "")
    if not m or not any(m.groups()):
        return None
    h, mi, sec = m.groups()
    return int(h or 0) * 3600 + int(mi or 0) * 60 + float(sec or 0)


def _quality(tags: set[str]) -> dict:
    hires, lossless = "HIRES_LOSSLESS" in tags, "LOSSLESS" in tags
    return {
        "bit_depth": 24 if hires else 16 if lossless else None,
        "sample_rate": None if hires else 44.1 if lossless else None,  # TIDAL does not expose the hi-res rate
        "atmos": "DOLBY_ATMOS" in tags,
    }


class _Doc:
    """A JSON:API document: primary data plus included resources."""

    def __init__(self, resp: dict):
        data = resp.get("data") or []
        self.data = data if isinstance(data, list) else [data]
        self.inc = {(i["type"], i["id"]): i.get("attributes", {}) for i in resp.get("included", [])}

    def related(self, d: dict, rel: str) -> list[tuple[str, dict]]:
        return [(r["id"], self.inc.get((r.get("type", rel), r["id"]), {}))
                for r in d.get("relationships", {}).get(rel, {}).get("data", [])]

    def artists(self, d: dict) -> dict:
        arts = [(i, a["name"]) for i, a in self.related(d, "artists") if a.get("name")]
        return {"artists": tuple(n for _, n in arts), "artist_ids": tuple(i for i, _ in arts)}

    def of_type(self, kind: str) -> list[dict]:
        return [d for d in self.data if d.get("type") == kind]


def parse_tracks(resp: dict) -> list[Track]:
    doc, out = _Doc(resp), []
    for d in doc.of_type("tracks"):
        a = d.get("attributes", {})
        albums = doc.related(d, "albums")
        album = albums[0][1] if albums else {}
        out.append(Track(
            service="tidal", id=str(d["id"]), title=a.get("title", ""), **doc.artists(d),
            album=album.get("title", ""),
            duration=_duration(a.get("duration")),
            isrc=a.get("isrc"),
            explicit=a.get("explicit"),
            version=a.get("version") or "",
            album_type=(album.get("type") or "").lower(),
            available="STREAM" in a.get("availability", ["STREAM"]),
            url=f"https://tidal.com/browse/track/{d['id']}",
            **_quality(set(a.get("mediaTags", []))),
        ))
    return out


def parse_albums(resp: dict) -> list[Album]:
    doc, out = _Doc(resp), []
    for d in doc.of_type("albums"):
        a = d.get("attributes", {})
        year = (a.get("releaseDate") or "")[:4]
        out.append(Album(
            service="tidal", id=str(d["id"]), title=a.get("title", ""), **doc.artists(d),
            upc=a.get("barcodeId"),
            tracks=a.get("numberOfItems"),
            year=int(year) if year.isdigit() else None,
            version=a.get("version") or "",
            album_type=(a.get("type") or "").lower(),
            explicit=a.get("explicit"),
            available="STREAM" in a.get("availability", ["STREAM"]),
            url=f"https://tidal.com/browse/album/{d['id']}",
            **_quality(set(a.get("mediaTags", []))),
        ))
    return out


def parse_artists(resp: dict) -> list[Artist]:
    """Artists from primary data or, for relationship listings, from included resources."""
    doc = _Doc(resp)
    out = []
    for d in doc.of_type("artists"):
        name = d.get("attributes", {}).get("name") or doc.inc.get(("artists", d["id"]), {}).get("name")
        if name:
            out.append(Artist(service="tidal", id=str(d["id"]), title=name,
                              url=f"https://tidal.com/browse/artist/{d['id']}"))
    return out


def parse_playlist(resp: dict) -> Playlist:
    doc = _Doc(resp)
    (d,) = doc.of_type("playlists")
    a = d.get("attributes", {})
    covers = tuple((f["href"], (f.get("meta") or {}).get("width", 0))
                   for _, art in doc.related(d, "coverArt") for f in art.get("files", []) if f.get("href"))
    return Playlist(str(d["id"]), a.get("name", ""), a.get("numberOfItems"), a.get("description") or "", covers)


def _next(resp: dict) -> str | None:
    return (resp.get("links") or {}).get("meta", {}).get("nextCursor")


_CLIENT = None


def _client_class():
    """Minim's TIDAL client, with one fix: Minim 2.0-dev renews the token before every request
    (`if True or ...` in TIDALAPIClient._request), doubling traffic to TIDAL's login server.
    This version renews only when the token has expired, or once after a 401."""
    global _CLIENT
    if _CLIENT is None:
        from minim.api.tidal import TIDALAPIClient

        class Client(TIDALAPIClient):
            def _request(self, method, endpoint, /, *, retry=True, **kwargs):
                if self._expires_at and datetime.now() > self._expires_at:
                    self._refresh_access_token()
                resp = self._client.request(method, endpoint, **kwargs)
                if 200 <= resp.status_code < 300:
                    return resp
                if resp.status_code == 401 and retry:
                    self._refresh_access_token()
                    return self._request(method, endpoint, retry=False, **kwargs)
                try:
                    err = resp.json()["errors"][0]
                    detail = f"({err.get('code')}) {err.get('detail')}"
                except Exception:
                    detail = resp.text[:200]
                raise RuntimeError(f"{resp.status_code} {resp.reason_phrase} {detail}")

        _CLIENT = Client
    return _CLIENT


class Tidal(BrowserLogin):
    name, label = "tidal", "TIDAL"
    fields = [("client_id", "Client ID", "text")]
    help = ("Create an app at developer.tidal.com/dashboard, add the redirect URI {redirect}, "
            "enable the playlists, collection, search and user scopes, and paste its Client ID.")
    oauth = {"authorize": "https://login.tidal.com/authorize", "token": "https://auth.tidal.com/v1/oauth2/token",
             "scopes": ["collection.read", "collection.write", "playlists.read", "playlists.write",
                        "search.read", "user.read"]}
    rate = 3.0

    secrets: tuple[str, ...] = ()

    def __init__(self, client_id: str, tokens: dict | None = None):
        if not (tokens or {}).get("access_token"):
            raise LookupError("TIDAL needs a new login")
        self.c = _client_class()(
            auth_flow="pkce", client_id=client_id, redirect_uri=_UNUSED_REDIRECT, store_tokens=False,
            scopes=self.oauth["scopes"],
            **{k: v for k, v in tokens.items() if v},
        )
        self.pacer = pace(self.c, self.rate)

    def tokens(self) -> dict:
        return oauth_tokens(self.c)

    def _all(self, fn, *args, **kw) -> dict:
        """Follow cursors; returns one merged JSON:API document."""
        data, included, cursor = [], [], None
        while True:
            resp = fn(*args, cursor=cursor, **kw)
            data += resp.get("data", [])
            included += resp.get("included", [])
            cursor = _next(resp)
            if not cursor:
                return {"data": data, "included": included}

    @staticmethod
    def _ids(doc: dict, kind: str) -> list[str]:
        return [str(d["id"]) for d in doc.get("data", []) if d.get("type") == kind]

    def _hydrate(self, ids: list[str], fn, parse, expand: list[str]) -> list:
        """Full objects for ids, in the same order, fetched in batches."""
        found: dict = {}
        for k in range(0, len(ids), _BATCH):
            found.update((x.id, x) for x in parse(fn(ids[k:k + _BATCH], expand=expand)))
        return [found[i] for i in ids if i in found]

    def _tracks(self, ids: list[str]) -> list[Track]:
        return self._hydrate(ids, self.c.tracks.get_tracks, parse_tracks, ["albums", "artists"])

    def _albums(self, ids: list[str]) -> list[Album]:
        return self._hydrate(ids, self.c.albums.get_albums, parse_albums, ["artists"])

    # Library

    def playlists(self) -> list[Playlist]:
        doc = self._all(self.c.users.get_user_followed_playlists, include_metadata=True)
        attrs = {i["id"]: i.get("attributes", {}) for i in doc["included"] if i.get("type") == "playlists"}
        return [Playlist(d["id"], a.get("name", d["id"]), a.get("numberOfItems"))
                for d in doc["data"] if d.get("type") == "playlists"
                for a in [attrs.get(d["id"], d.get("attributes", {}))]]

    def playlist(self, playlist_id: str) -> Playlist:
        return parse_playlist(self.c.playlists.get_playlists(playlist_id, expand=["coverArt"]))

    def playlist_tracks(self, playlist_id: str) -> list[Track]:
        if playlist_id == LIKED:
            doc = self._all(self.c.users.get_user_saved_tracks)
        else:
            doc = self._all(self.c.playlists.get_playlist_items, playlist_id)
        return self._tracks(self._ids(doc, "tracks"))

    def saved_albums(self) -> list[Album]:
        return self._albums(self._ids(self._all(self.c.users.get_user_saved_albums), "albums"))

    def followed_artists(self) -> list[Artist]:
        return parse_artists(self._all(self.c.users.get_user_followed_artists, include_metadata=True))

    # Catalog

    def by_isrc(self, isrc: str) -> list[Track]:
        # Minim's get_tracks builds filter[isrc] but never sends it (TIDAL answers "At least one filter is
        # required"), so call the lower-level function with the filter, as its get_albums does.
        return parse_tracks(self.c.tracks._get_resources(
            "tracks", None, expand=["albums", "artists"], params={"filter[isrc]": isrc.strip().upper()}))

    def _search(self, query: str, kind: str) -> tuple[list[str], dict]:
        """TIDAL search: GET /searchResults?filter[query]=... returns result resources whose relationships
        list the matching ids. (Minim still uses the query as a path id, which TIDAL rejects with
        INVALID_RESOURCE_ID.) Returns (ids in relevance order, the raw document for included resources)."""
        if not query.strip():
            return [], {}  # TIDAL answers "At least one filter is required" to an empty search
        params = {"filter[query]": query.strip(), "include": kind}
        self.c._resolve_country_code(None, params)
        doc = self.c._request("GET", "searchResults", params=params).json()
        data = doc.get("data") or []
        ids = [r["id"] for d in (data if isinstance(data, list) else [data])
               for r in d.get("relationships", {}).get(kind, {}).get("data", []) if r.get("type") == kind]
        return list(dict.fromkeys(str(i) for i in ids))[:10], doc

    def search(self, query: str) -> list[Track]:
        return self._tracks(self._search(query, "tracks")[0])

    def by_upc(self, upc: str) -> list[Album]:
        codes = list(dict.fromkeys([upc, upc.lstrip("0"), upc.zfill(13)]))
        return parse_albums(self.c.albums.get_albums(barcodes=codes, expand=["artists"]))

    def search_albums(self, query: str) -> list[Album]:
        return self._albums(self._search(query, "albums")[0])

    def search_artists(self, query: str) -> list[Artist]:
        ids, doc = self._search(query, "artists")
        found = {a.id: a for a in parse_artists({"data": [{"id": i, "type": "artists"} for i in ids],
                                                 "included": doc.get("included", [])})}
        return [found[i] for i in ids if i in found]

    def artist_albums(self, artist_id: str) -> list[str]:
        doc = _Doc(self.c.artists.get_artist_albums(artist_id, include_metadata=True))
        return [a.get("title", "") for (kind, _), a in doc.inc.items() if kind == "albums"]

    # Writes

    def create_playlist(self, name: str, description: str) -> str:
        return self.c.playlists.create_playlist(name, description=description, public=False)["data"]["id"]

    def _chunks(self, fn, ids: list) -> None:
        for k in range(0, len(ids), _BATCH):
            fn(ids[k:k + _BATCH])

    def add_tracks(self, playlist_id: str, track_ids: list[str]) -> None:
        if playlist_id == LIKED:
            return self._chunks(self.c.users.save_tracks, track_ids)
        self._chunks(lambda c: self.c.playlists.add_playlist_items(playlist_id, [(i, "tracks") for i in c]),
                     track_ids)

    def save_albums(self, ids: list[str]) -> None:
        self._chunks(self.c.users.save_albums, ids)

    def follow_artists(self, ids: list[str]) -> None:
        self._chunks(self.c.users.follow_artists, ids)

    cover_max_bytes = 20_000_000

    def set_cover(self, playlist_id: str, jpeg: bytes) -> None:
        """Create an artwork, upload the file to the link TIDAL returns, then attach it to the playlist."""
        jsonapi = {"content-type": "application/vnd.api+json"}
        md5 = base64.b64encode(hashlib.md5(jpeg).digest()).decode()  # format not documented; base64 as for S3
        resp = self.c._request("POST", "artworks", headers=jsonapi, json={"data": {"type": "artworks", "attributes": {
            "mediaType": "IMAGE", "sourceFile": {"md5Hash": md5, "size": len(jpeg)}}}}).json()["data"]
        link = resp["attributes"]["sourceFile"]["uploadLink"]
        httpx.request(link["meta"].get("method", "PUT"), link["href"], content=jpeg,
                      headers=link["meta"].get("headers") or {}, timeout=60).raise_for_status()
        self.c._request("PATCH", f"playlists/{playlist_id}/relationships/coverArt", headers=jsonapi,
                        json={"data": [{"id": resp["id"], "type": "artworks"}]})

    def delete_playlist(self, playlist_id: str) -> None:
        self.c.playlists.delete_playlist(playlist_id)
