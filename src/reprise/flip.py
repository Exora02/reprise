"""Convert one link: a track, album or artist on one service, found on every other connected service.

The same matcher as transfers: settled answers are reused (a link converted twice costs nothing), and what it
learns here helps transfers. A playlist link is not converted here: it becomes a transfer."""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable

import httpx

from . import transfer
from .models import Item, Match, Playlist, item_from_dict
from .store import Store

_URL = re.compile(r"(?:https?://|spotify:)[^\s\"'<>]+")
# Short links that only redirect to a real address.
_SHORT = re.compile(r"https?://(?:spotify\.link|spoti\.fi|tidal\.link|link\.tidal\.com|link\.deezer\.com|deezer\.page\.link)"
                    r"/[^\s\"'<>]+")
NOT_A_LINK = "This is not a link Reprise can read. Paste a song, album, artist or playlist link from {}."
SOURCE_AGE = 30 * 24 * 3600  # a track's details hardly change: read them again after a month


@dataclass
class Flip:
    service: str
    kind: str  # track, album, artist, playlist
    source: Item | Playlist
    url: str
    results: dict[str, Match | str] = field(default_factory=dict)  # per destination: a match, or why not

    @property
    def sure(self) -> list[str]:
        """Destinations with a certain match."""
        return [n for n, m in self.results.items() if isinstance(m, Match) and m.status == "matched" and m.best.url]


def find_link(text: str, providers: dict) -> tuple[str, str, str, str] | None:
    """(service, kind, id, link) of the first link in a text (a share often adds words around the link)."""
    for url in _URL.findall(text):
        for name, cls in providers.items():
            found = cls.parse_link(url) if hasattr(cls, "parse_link") else None
            if found:
                return name, *found, url
    short = _SHORT.search(text)
    if short:  # follow the redirect, then read the real address (or the page, if it redirects in script)
        resp = httpx.get(short[0], follow_redirects=True, timeout=10, headers={"User-Agent": "Mozilla/5.0"})
        return find_link(str(resp.url), providers) or find_link(resp.text[:200_000], providers)
    return None


def _source(store: Store, src, kind: str, item_id: str) -> Item | Playlist:
    if kind == "playlist":
        return src.lookup(kind, item_id)
    key = f"link:{src.name}:{kind}:{item_id}"
    hit = store.cached(key, SOURCE_AGE)
    if hit is not None:
        return item_from_dict(hit)
    item = src.lookup(kind, item_id)
    store.cache(key, item.to_dict())
    return item


def _convert(store: Store, src, dst, item: Item) -> Match:
    mem = store.remembered(item, dst.name)
    if mem and (mem[1] == "user" or mem[0].status == "matched"):
        return mem[0]
    m = transfer._matcher(store, src, dst, retrain=False)(item)
    store.remember(m.source or item, dst.name, m, "auto")
    transfer._learn(store, m.source or item, m)
    return m


def run(store: Store, providers: dict, client: Callable, connected: list[str], text: str,
        paused: Callable[[str], object] = lambda name: None) -> Flip:
    """Convert the link in a text on every connected service. client(name) gives a logged-in service."""
    found = find_link(text, providers)
    if not found:
        labels = [cls.label for cls in providers.values()]
        raise ValueError(NOT_A_LINK.format(", ".join(labels[:-1]) + " or " + labels[-1] if len(labels) > 1
                                           else "".join(labels)))
    service, kind, item_id, link = found
    label = providers[service].label
    if service not in connected:
        raise LookupError(f"Connect {label} first: Reprise reads {label} links through your login.")
    src = client(service)
    source = _source(store, src, kind, item_id)
    url = getattr(source, "url", "") or link
    title = source.name if isinstance(source, Playlist) else source.title
    store.save_flip(f"{service}:{kind}:{item_id}", {
        "kind": kind, "service": service, "title": title, "artists": list(getattr(source, "artists", ()))}, url)
    flip = Flip(service, kind, source, url)
    if kind == "playlist":
        return flip

    def one(name: str) -> Match | str:
        if paused(name):
            return f"{providers[name].label} asked Reprise to wait (its request quota is used up)."
        try:
            return _convert(store, src, client(name), source)
        except Exception as e:  # one service failing must not hide the others
            return f"{type(e).__name__}: {e}"[:300]

    targets = [n for n in providers if n in connected and n != service]
    with ThreadPoolExecutor(max_workers=max(1, len(targets))) as pool:  # services answer in parallel
        flip.results = dict(zip(targets, pool.map(one, targets)))
    return flip


def all_links(flip: Flip, providers: dict) -> str:
    """Plain text to share: what it is, then one line per service that has it."""
    s = flip.source
    head = s.name if isinstance(s, Playlist) else " · ".join(x for x in [s.title, ", ".join(s.artists)] if x)
    lines = [head, f"{providers[flip.service].label}: {flip.url}"]
    for name, m in flip.results.items():
        if isinstance(m, Match) and m.status == "matched" and m.best and m.best.url:
            lines.append(f"{providers[name].label}: {m.best.url}")
    return "\n".join(lines)
