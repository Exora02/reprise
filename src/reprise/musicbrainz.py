"""Other ISRCs of the same recording, from MusicBrainz.

Labels often give a remaster or a reissue a new ISRC. MusicBrainz groups those codes
under one recording, so a track can still be found exactly when the destination only
has the other code. Only asked when the exact ISRC finds nothing. On by default, off in Settings:
it sends ISRC codes (which identify recordings, not you) to musicbrainz.org.
Answers are cached, and requests stay under MusicBrainz's 1 per second rule.
"""

from __future__ import annotations

import httpx

from . import __version__
from .providers._http import PacedTransport, Pacer
from .store import Store

URL = "https://musicbrainz.org/ws/2/isrc/{}"
PACE = Pacer(0.9)  # one pace for the whole process: conversions ask several services at once


class MusicBrainz:
    def __init__(self, store: Store, transport: httpx.BaseTransport | None = None):
        self.store = store
        self.http = httpx.Client(
            headers={"User-Agent": f"Reprise/{__version__} ( https://github.com/Exora02/reprise )",
                     "Accept": "application/json"},
            transport=PacedTransport(transport or httpx.HTTPTransport(), Pacer(0.9) if transport else PACE),
            timeout=20,
        )

    def __call__(self, isrc: str) -> set[str]:
        isrc = isrc.upper()
        cached = self.store.mb_isrcs(isrc)
        if cached is not None:
            return cached
        try:
            resp = self.http.get(URL.format(isrc), params={"inc": "isrcs", "fmt": "json"})
            if resp.status_code == 404:
                codes: set[str] = set()
            else:
                resp.raise_for_status()
                codes = {c.upper() for rec in resp.json().get("recordings", []) for c in rec.get("isrcs", [])}
        except httpx.HTTPError:
            return set()  # MusicBrainz is a bonus: matching goes on without it, and asks again next time
        self.store.mb_remember(isrc, codes)
        return codes
