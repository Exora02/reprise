from __future__ import annotations

import base64
import hashlib
import re

import httpx

from ..models import ALBUMS, ARTISTS, LIKED, Album, Artist, Playlist, Track
from ..oauth import BrowserLogin
from ._api import OAuthClient

_BATCH = 20  # ids per hydration request
_WRITE_BATCH = 50  # the API's maximum per relationship write
_JSONAPI = {"Content-Type": "application/vnd.api+json"}
# tidal.com/browse/track/1, listen.tidal.com/album/2/track/1, tidal.com/playlist/<uuid>
_LINK = re.compile(r"tidal\.com/(?:browse/)?(?:album/\d+/)?(track|album|artist|playlist)/([\w-]+)")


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


class Tidal(BrowserLogin):
    name, label = "tidal", "TIDAL"
    fields = [("client_id", "Client ID", "text")]
    steps = [
        ("Open the TIDAL developer dashboard and log in with your TIDAL account.", "https://developer.tidal.com/dashboard"),
        ("Create an app. Any name works.", None),
        ("In the app's settings, add the redirect URI {redirect}.", None),
        ("Enable the playlists, collection, search and user scopes (read and write where offered).", None),
        ("Copy the Client ID (the secret is not needed), paste it below and press Connect.", None),
    ]
    help = "If TIDAL refuses the login, check that the redirect URI in your app is exactly the one above."
    oauth = {"authorize": "https://login.tidal.com/authorize", "token": "https://auth.tidal.com/v1/oauth2/token",
             "scopes": ["collection.read", "collection.write", "playlists.read", "playlists.write",
                        "search.read", "user.read"]}
    rate = 3.0
    secrets: tuple[str, ...] = ()

    def __init__(self, client_id: str, tokens: dict | None = None):
        if not (tokens or {}).get("access_token"):
            raise LookupError("TIDAL needs a new login")
        self.api = OAuthClient("https://openapi.tidal.com/v2/", self.rate, self.oauth["token"], client_id, tokens)
        self.pacer = self.api.pacer
        self._country: str | None = None

    def tokens(self) -> dict:
        return self.api.tokens()

    @property
    def country(self) -> str:
        """Catalog answers depend on the account's country; read once."""
        if self._country is None:
            me = self.api.get("users/me").get("data") or {}
            self._country = (me.get("attributes") or {}).get("country") or "US"
        return self._country

    def _get(self, path: str, **params) -> dict:
        if path.startswith("userCollection"):  # these endpoints take no country (TIDAL API spec)
            return self.api.get(path, **params)
        return self.api.get(path, countryCode=self.country, **params)

    def _all(self, path: str, **params) -> dict:
        """Follow cursors; returns one merged JSON:API document."""
        data, included, cursor = [], [], None
        while True:
            resp = self._get(path, **params, **({"page[cursor]": cursor} if cursor else {}))
            data += resp.get("data", [])
            included += resp.get("included", [])
            cursor = _next(resp)
            if not cursor:
                return {"data": data, "included": included}

    @staticmethod
    def _ids(doc: dict, kind: str) -> list[str]:
        return [str(d["id"]) for d in doc.get("data", []) if d.get("type") == kind]

    def _hydrate(self, ids: list[str], kind: str, parse, include: list[str]) -> list:
        """Full objects for ids, in the same order, fetched in batches."""
        found: dict = {}
        for k in range(0, len(ids), _BATCH):
            found.update((x.id, x) for x in parse(self._get(kind, **{"filter[id]": ids[k:k + _BATCH]},
                                                            include=include)))
        return [found[i] for i in ids if i in found]

    def _tracks(self, ids: list[str]) -> list[Track]:
        return self._hydrate(ids, "tracks", parse_tracks, ["albums", "artists"])

    def _albums(self, ids: list[str]) -> list[Album]:
        return self._hydrate(ids, "albums", parse_albums, ["artists"])

    @classmethod
    def link(cls, target: str) -> str:
        """Where to see what Reprise added: the playlist, or the library section."""
        library = {LIKED: "https://tidal.com/my-collection/tracks", ALBUMS: "https://tidal.com/my-collection/albums",
                   ARTISTS: "https://tidal.com/my-collection/artists"}
        return library.get(target) or "https://tidal.com/browse/playlist/{}".format(target)

    @staticmethod
    def parse_link(url: str) -> tuple[str, str] | None:
        m = _LINK.search(url)
        return (m[1], m[2]) if m else None

    def lookup(self, kind: str, item_id: str):
        """One track, album, artist or playlist by its id."""
        if kind == "playlist":
            return self.playlist(item_id)
        if kind == "track":
            found = self._tracks([item_id])
        elif kind == "album":
            found = self._albums([item_id])
        else:
            found = parse_artists(self._get(f"artists/{item_id}"))
        if not found:
            raise LookupError(f"TIDAL has no {kind} {item_id} (or not in your country)")
        return found[0]

    # Library

    def playlists(self) -> list[Playlist]:
        doc = self._all("userCollectionPlaylists/me/relationships/items", include="items")
        attrs = {i["id"]: i.get("attributes", {}) for i in doc["included"] if i.get("type") == "playlists"}
        return [Playlist(d["id"], a.get("name", d["id"]), a.get("numberOfItems"))
                for d in doc["data"] if d.get("type") == "playlists"
                for a in [attrs.get(d["id"], d.get("attributes", {}))]]

    def playlist(self, playlist_id: str) -> Playlist:
        return parse_playlist(self._get(f"playlists/{playlist_id}", include=["coverArt"]))

    def playlist_tracks(self, playlist_id: str) -> list[Track]:
        path = ("userCollectionTracks/me/relationships/items" if playlist_id == LIKED
                else f"playlists/{playlist_id}/relationships/items")
        return self._tracks(self._ids(self._all(path), "tracks"))

    def saved_albums(self) -> list[Album]:
        return self._albums(self._ids(self._all("userCollectionAlbums/me/relationships/items"), "albums"))

    def followed_artists(self) -> list[Artist]:
        return parse_artists(self._all("userCollectionArtists/me/relationships/items", include="items"))

    # Catalog

    def by_isrc(self, isrc: str) -> list[Track]:
        return parse_tracks(self._get("tracks", **{"filter[isrc]": isrc.strip().upper()}, include=["albums", "artists"]))

    def _search(self, query: str, kind: str) -> tuple[list[str], dict]:
        """TIDAL search: GET /searchResults?filter[query]=... returns result resources whose relationships list
        the matching ids. Returns (ids in relevance order, the raw document for included resources)."""
        if not query.strip():
            return [], {}  # TIDAL answers "At least one filter is required" to an empty search
        doc = self._get("searchResults", **{"filter[query]": query.strip()}, include=kind)
        data = doc.get("data") or []
        ids = [r["id"] for d in (data if isinstance(data, list) else [data])
               for r in d.get("relationships", {}).get(kind, {}).get("data", []) if r.get("type") == kind]
        return list(dict.fromkeys(str(i) for i in ids))[:10], doc

    def search(self, query: str) -> list[Track]:
        return self._tracks(self._search(query, "tracks")[0])

    def by_upc(self, upc: str) -> list[Album]:
        codes = list(dict.fromkeys([upc, upc.lstrip("0"), upc.zfill(13)]))
        return parse_albums(self._get("albums", **{"filter[barcodeId]": codes}, include=["artists"]))

    def search_albums(self, query: str) -> list[Album]:
        return self._albums(self._search(query, "albums")[0])

    def search_artists(self, query: str) -> list[Artist]:
        ids, doc = self._search(query, "artists")
        found = {a.id: a for a in parse_artists({"data": [{"id": i, "type": "artists"} for i in ids],
                                                 "included": doc.get("included", [])})}
        return [found[i] for i in ids if i in found]

    def artist_albums(self, artist_id: str) -> list[str]:
        doc = _Doc(self._get(f"artists/{artist_id}/relationships/albums", include="albums"))
        return [a.get("title", "") for (kind, _), a in doc.inc.items() if kind == "albums"]

    # Writes

    def create_playlist(self, name: str, description: str) -> str:
        body = {"data": {"type": "playlists",
                         "attributes": {"name": name[:250], "description": description[:500], "accessType": "UNLISTED"}}}
        return self.api.request("POST", "playlists", json=body, headers=_JSONAPI)["data"]["id"]

    def _relate(self, path: str, kind: str, ids: list[str], meta: dict | None = None) -> None:
        for k in range(0, len(ids), _WRITE_BATCH):
            body = {"data": [{"id": i, "type": kind} for i in ids[k:k + _WRITE_BATCH]], **({"meta": meta} if meta else {})}
            self.api.request("POST", path, json=body, headers=_JSONAPI)

    def add_tracks(self, playlist_id: str, track_ids: list[str]) -> None:
        if playlist_id == LIKED:
            return self._relate("userCollectionTracks/me/relationships/items", "tracks", track_ids)
        self._relate(f"playlists/{playlist_id}/relationships/items", "tracks", track_ids, {"onDuplicates": "SKIP"})

    def remove_tracks(self, playlist_id: str, track_ids: list[str]) -> None:
        """Remove every occurrence: TIDAL removes playlist entries by their own item id."""
        wanted = set(track_ids)
        entries = [{"id": d["id"], "type": "tracks", "meta": {"itemId": (d.get("meta") or {}).get("itemId")}}
                   for d in self._all(f"playlists/{playlist_id}/relationships/items")["data"]
                   if d.get("type") == "tracks" and str(d["id"]) in wanted and (d.get("meta") or {}).get("itemId")]
        for k in range(0, len(entries), _WRITE_BATCH):
            self.api.request("DELETE", f"playlists/{playlist_id}/relationships/items", headers=_JSONAPI,
                             json={"data": entries[k:k + _WRITE_BATCH]})

    def save_albums(self, ids: list[str]) -> None:
        self._relate("userCollectionAlbums/me/relationships/items", "albums", ids)

    def follow_artists(self, ids: list[str]) -> None:
        self._relate("userCollectionArtists/me/relationships/items", "artists", ids)

    cover_max_bytes = 20_000_000

    def set_cover(self, playlist_id: str, jpeg: bytes) -> None:
        """Create an artwork, upload the file to the link TIDAL returns, then attach it to the playlist."""
        md5 = base64.b64encode(hashlib.md5(jpeg).digest()).decode()  # format not documented; base64 as for S3
        art = self.api.request("POST", "artworks", headers=_JSONAPI, json={"data": {"type": "artworks", "attributes": {
            "mediaType": "IMAGE", "sourceFile": {"md5Hash": md5, "size": len(jpeg)}}}})["data"]
        link = art["attributes"]["sourceFile"]["uploadLink"]
        httpx.request(link["meta"].get("method", "PUT"), link["href"], content=jpeg,
                      headers=link["meta"].get("headers") or {}, timeout=60).raise_for_status()
        self.api.request("PATCH", f"playlists/{playlist_id}/relationships/coverArt", headers=_JSONAPI,
                         json={"data": [{"id": art["id"], "type": "artworks"}]})

    def delete_playlist(self, playlist_id: str) -> None:
        self.api.request("DELETE", f"playlists/{playlist_id}")
