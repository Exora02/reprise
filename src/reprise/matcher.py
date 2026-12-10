"""Decide whether a candidate is the same thing, then pick the best version.

Two separate questions:
1. Identity: is the candidate the same recording / release / artist? Hard vetoes
   first, then a score. Precision first: when in doubt the item goes to review
   or is reported missing, never to the closest name.
2. Preference: among candidates that passed, rank by availability, explicit
   preference, audio quality, edition and release type.
"""

from __future__ import annotations

from dataclasses import replace
from difflib import SequenceMatcher
from typing import Protocol

from .models import Album, Artist, Candidate, Item, Match, Prefs, Track
from .normalize import SOFT_TAGS, STRICT_TAGS, fold, parse_title, split_artists


class Catalog(Protocol):
    def by_isrc(self, isrc: str) -> list[Track]: ...
    def search(self, query: str) -> list[Track]: ...
    def by_upc(self, upc: str) -> list[Album]: ...
    def search_albums(self, query: str) -> list[Album]: ...
    def search_artists(self, query: str) -> list[Artist]: ...
    def artist_albums(self, artist_id: str) -> list[str]: ...


# Shared checks


def _names(t: Item) -> set[str]:
    return {fold(a) for a in t.artists} | set(parse_title(t.title, getattr(t, "version", "")).feats)


def _covers(joined: str, names: set[str]) -> bool:
    """True when a joined artist string ("A & B") is fully made of the other side's artists."""
    parts = split_artists(joined)
    return len(parts) > 1 and set(parts) <= names


def artists_match(a: Item, b: Item) -> bool:
    if not a.artists or not b.artists:
        return False
    na, nb = _names(a), _names(b)
    pa, pb = fold(a.artists[0]), fold(b.artists[0])
    return pa in nb or pb in na or _covers(pb, na) or _covers(pa, nb)


def _title_check(a: str, b: str, vetoes: list[str]) -> bool:
    """Exact core title, or a typo-level difference with the same word count. Anything else is a veto."""
    if a == b:
        return True
    if not (len(a.split()) == len(b.split()) and SequenceMatcher(None, a, b).ratio() >= 0.92):
        vetoes.append(f"title differs: '{a}' vs '{b}'")
    return False


def _tag_check(ps, pc, vetoes: list[str]) -> set[str]:
    strict = (ps.tags ^ pc.tags) & STRICT_TAGS
    if strict:
        vetoes.append("version differs: " + ", ".join(sorted(strict)))
    elif ps.remixer and pc.remixer and ps.remixer != pc.remixer:
        vetoes.append(f"remixer differs: {ps.remixer} vs {pc.remixer}")
    return (ps.tags ^ pc.tags) & SOFT_TAGS


def _done(cand: Item, score: float, reasons: list[str]) -> Candidate:
    return Candidate(cand, round(max(0.0, min(score, 1.0)), 3), reasons)


# Tracks


def compare(src: Track, cand: Track) -> Candidate:
    ps, pc = parse_title(src.title, src.version), parse_title(cand.title, cand.version)
    same_isrc = bool(src.isrc and cand.isrc and src.isrc.upper() == cand.isrc.upper())
    vetoes: list[str] = []
    title_exact = _title_check(ps.core, pc.core, vetoes)
    if not artists_match(src, cand):
        vetoes.append("artist differs")
    soft = _tag_check(ps, pc, vetoes)
    penalties = ["cut differs: " + ", ".join(sorted(soft))] if soft else []

    delta = abs(src.duration - cand.duration) if src.duration and cand.duration else None
    if delta is not None and delta > 10 and not soft:
        vetoes.append(f"duration differs by {delta:.0f}s")

    if vetoes:
        # Same ISRC with contradicting metadata (other script, label error): ask, never drop.
        score = 0.7 if same_isrc and (delta is None or delta <= 3) else 0.0
        return _done(cand, score, vetoes + penalties)

    if same_isrc:
        score = 0.99
    else:
        score = 0.5 + (0.25 if title_exact else 0.1)
        score += 0.1 if {fold(a) for a in src.artists} <= _names(cand) else 0.05
        if delta is not None:
            score += 0.15 if delta <= 2 else 0.05 if delta <= 5 else -0.1
        if src.album and fold(src.album) == fold(cand.album):
            score += 0.05
    return _done(cand, score - 0.2 * len(soft), penalties)


def _explicit_ok(t: Item, src: Item, prefs: Prefs) -> bool:
    e = getattr(t, "explicit", None)
    if prefs.explicit == "match":
        return e == getattr(src, "explicit", None)
    return bool(e) == (prefs.explicit == "prefer")


def _remaster_ok(t: Item, prefs: Prefs) -> bool:
    remaster = "remaster" in parse_title(t.title, getattr(t, "version", "")).tags
    return prefs.remaster == "any" or remaster == (prefs.remaster == "remaster")


def quality_key(c: Candidate, src: Item, prefs: Prefs) -> tuple:
    t = c.item
    edition = True
    if isinstance(t, Album):
        deluxe = "deluxe" in parse_title(t.title, t.version).tags
        src_deluxe = "deluxe" in parse_title(src.title, getattr(src, "version", "")).tags
        edition = deluxe == src_deluxe if prefs.edition == "match" else deluxe == (prefs.edition == "deluxe")
    return (
        t.available,
        edition,
        _explicit_ok(t, src, prefs),
        bool(getattr(t, "atmos", False) and prefs.atmos),
        getattr(t, "bit_depth", None) or 0,
        getattr(t, "sample_rate", None) or 0,
        getattr(t, "album_type", "") != "compilation",
        _remaster_ok(t, prefs),
        c.score,
    )


# Albums


def _upc(u: str | None) -> str:
    return (u or "").lstrip("0")


def compare_album(src: Album, cand: Album, prefs: Prefs) -> Candidate:
    ps, pc = parse_title(src.title, src.version), parse_title(cand.title, cand.version)
    vetoes: list[str] = []
    title_exact = _title_check(ps.core, pc.core, vetoes)
    if not artists_match(src, cand):
        vetoes.append("artist differs")
    _tag_check(ps, pc, vetoes)
    other_edition = "deluxe" in (ps.tags ^ pc.tags)
    if src.tracks and cand.tracks and not other_edition:
        diff = abs(src.tracks - cand.tracks)
        if diff > max(2, src.tracks // 5):
            vetoes.append(f"track count differs: {src.tracks} vs {cand.tracks}")
    if vetoes:
        return _done(cand, 0.0, vetoes)

    if _upc(src.upc) and _upc(src.upc) == _upc(cand.upc):
        return _done(cand, 0.99, [])
    score = 0.5 + (0.25 if title_exact else 0.1)
    score += 0.1 if {fold(a) for a in src.artists} <= _names(cand) else 0.05
    reasons = []
    if other_edition:
        reasons.append("other edition")
        # Moving to another edition is fine when the user asked for that edition.
        wanted = prefs.edition != "match" and ("deluxe" in pc.tags) == (prefs.edition == "deluxe")
        score += 0.15 if wanted else 0.0
    elif src.tracks and cand.tracks:
        score += 0.15 if src.tracks == cand.tracks else 0.05
    if src.year and cand.year and src.year == cand.year:
        score += 0.05
    return _done(cand, score, reasons)


# Artists


def _artist_name(name: str) -> str:
    n = fold(name)
    return n[4:] if n.startswith("the ") else n


def compare_artist(src: Artist, cand: Artist, overlap: float | None, known: bool) -> Candidate:
    """overlap: share of the source artist's album titles found on the candidate (None if unknown)."""
    if _artist_name(src.title) != _artist_name(cand.title):
        return _done(cand, 0.0, [f"name differs: '{src.title}' vs '{cand.title}'"])
    if known:
        return _done(cand, 0.99, ["seen on tracks you transferred"])
    if overlap is None:
        return _done(cand, 0.8, ["same name, catalog not compared"])
    if overlap >= 0.3:
        return _done(cand, 0.97, [f"{overlap:.0%} of albums in common"])
    if overlap > 0:
        return _done(cand, 0.85, [f"only {overlap:.0%} of albums in common"])
    return _done(cand, 0.6, ["same name, no albums in common"])


def _album_titles(titles: list[str]) -> set[str]:
    return {parse_title(t).core for t in titles}


# Decision


def rank(src: Item, candidates: list[Candidate], prefs: Prefs) -> Match:
    candidates.sort(key=lambda c: c.score, reverse=True)
    accepted = [c for c in candidates if c.score >= prefs.auto_accept]
    if accepted:
        best = max(accepted, key=lambda c: quality_key(c, src, prefs))
        return Match("matched", best.item, candidates[:8])
    if candidates and candidates[0].score >= prefs.review_min:
        top = [c for c in candidates if c.score >= prefs.review_min]
        best = max(top, key=lambda c: quality_key(c, src, prefs))
        return Match("review", best.item, candidates[:8])
    return Match("missing", None, candidates[:8])


def _queries(src: Item) -> list[str]:
    primary = src.artists[0] if src.artists else ""
    core = parse_title(src.title, getattr(src, "version", "")).core
    return list(dict.fromkeys([f"{core} {primary}".strip(), f"{src.title} {primary}".strip()]))


def find(src: Item, dst: Catalog, prefs: Prefs, src_catalog: Catalog | None = None,
         known_artist: str | None = None) -> Match:
    """Match one item. Exact ids (ISRC, UPC, learned artist) first; text search only when they fail."""
    seen: dict[str, Candidate] = {}

    if isinstance(src, Track):
        if src.isrc:
            for t in dst.by_isrc(src.isrc):
                seen[t.id] = compare(src, t)
        if not any(c.score >= prefs.auto_accept for c in seen.values()):
            for q in _queries(src):
                for t in dst.search(q):
                    seen.setdefault(t.id, compare(src, t))

    elif isinstance(src, Album):
        if src.upc:
            for a in dst.by_upc(src.upc):
                seen[a.id] = compare_album(src, a, prefs)
        if not any(c.score >= prefs.auto_accept for c in seen.values()):
            for q in _queries(src):
                for a in dst.search_albums(q):
                    seen.setdefault(a.id, compare_album(src, a, prefs))

    elif isinstance(src, Artist):
        found = dst.search_artists(src.title)
        named = {a.id for a in found if _artist_name(a.title) == _artist_name(src.title)}
        # Discographies cost requests: fetched only for same-name candidates not already known.
        src_albums = src_catalog.artist_albums(src.id) if src_catalog and named - {known_artist} else []
        src_titles = _album_titles(src_albums)
        if src_albums:
            src = replace(src, albums=tuple(src_albums[:4]))
        for a in found:
            overlap = None
            if a.id in named and a.id != known_artist:
                albums = dst.artist_albums(a.id)
                a = replace(a, albums=tuple(albums[:4]))
                if src_titles:
                    overlap = len(src_titles & _album_titles(albums)) / len(src_titles)
            seen.setdefault(a.id, compare_artist(src, a, overlap, a.id == known_artist))

    m = rank(src, list(seen.values()), prefs)
    m.source = src
    return m
