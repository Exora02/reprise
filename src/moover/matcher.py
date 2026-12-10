"""Decide whether a candidate is the same recording, then pick the best version.

Two separate questions:
1. Identity: is the candidate the same recording? Hard vetoes first (title words,
   primary artist, version tags, duration), then a score. Precision first: when
   in doubt the track goes to review or is reported missing, never to the
   closest name.
2. Preference: among candidates that passed, rank by availability, explicit
   preference, audio quality, release type and remaster preference.
"""

from __future__ import annotations

from difflib import SequenceMatcher
from typing import Protocol

from .models import Candidate, Match, Prefs, Track
from .normalize import SOFT_TAGS, STRICT_TAGS, fold, parse_title, split_artists


class Catalog(Protocol):
    def by_isrc(self, isrc: str) -> list[Track]: ...
    def search(self, query: str) -> list[Track]: ...


def _names(t: Track) -> set[str]:
    return {fold(a) for a in t.artists} | set(parse_title(t.title, t.version).feats)


def _covers(joined: str, names: set[str]) -> bool:
    """True when a joined artist string ("A & B") is fully made of the other side's artists."""
    parts = split_artists(joined)
    return len(parts) > 1 and set(parts) <= names


def artists_match(a: Track, b: Track) -> bool:
    if not a.artists or not b.artists:
        return False
    na, nb = _names(a), _names(b)
    pa, pb = fold(a.artists[0]), fold(b.artists[0])
    return pa in nb or pb in na or _covers(pb, na) or _covers(pa, nb)


def compare(src: Track, cand: Track) -> Candidate:
    ps, pc = parse_title(src.title, src.version), parse_title(cand.title, cand.version)
    same_isrc = bool(src.isrc and cand.isrc and src.isrc.upper() == cand.isrc.upper())
    vetoes: list[str] = []
    penalties: list[str] = []

    title_exact = ps.core == pc.core
    if not title_exact:
        close = (len(ps.core.split()) == len(pc.core.split())
                 and SequenceMatcher(None, ps.core, pc.core).ratio() >= 0.92)
        if not close:
            vetoes.append(f"title differs: '{ps.core}' vs '{pc.core}'")
    if not artists_match(src, cand):
        vetoes.append("artist differs")
    strict = (ps.tags ^ pc.tags) & STRICT_TAGS
    if strict:
        vetoes.append("version differs: " + ", ".join(sorted(strict)))
    elif ps.remixer and pc.remixer and ps.remixer != pc.remixer:
        vetoes.append(f"remixer differs: {ps.remixer} vs {pc.remixer}")
    soft = (ps.tags ^ pc.tags) & SOFT_TAGS
    if soft:
        penalties.append("cut differs: " + ", ".join(sorted(soft)))

    delta = abs(src.duration - cand.duration) if src.duration and cand.duration else None
    if delta is not None and delta > 10 and not soft:
        vetoes.append(f"duration differs by {delta:.0f}s")

    if vetoes:
        # Same ISRC with contradicting metadata (other script, label error): ask, never drop.
        score = 0.7 if same_isrc and (delta is None or delta <= 3) else 0.0
        return Candidate(cand, score, vetoes + penalties)

    if same_isrc:
        score = 0.99
    else:
        score = 0.5 + (0.25 if title_exact else 0.1)
        score += 0.1 if {fold(a) for a in src.artists} <= _names(cand) else 0.05
        if delta is not None:
            score += 0.15 if delta <= 2 else 0.05 if delta <= 5 else -0.1
        if src.album and fold(src.album) == fold(cand.album):
            score += 0.05
    score -= 0.2 * len(soft)
    return Candidate(cand, round(max(0.0, min(score, 1.0)), 3), penalties)


def quality_key(c: Candidate, src: Track, prefs: Prefs) -> tuple:
    t = c.track
    if prefs.explicit == "match":
        explicit = t.explicit == src.explicit
    else:
        explicit = bool(t.explicit) == (prefs.explicit == "prefer")
    remaster = "remaster" in parse_title(t.title, t.version).tags
    remaster_ok = prefs.remaster == "any" or remaster == (prefs.remaster == "remaster")
    return (
        t.available,
        explicit,
        t.atmos and prefs.atmos,
        t.bit_depth or 0,
        t.sample_rate or 0,
        t.album_type != "compilation",
        remaster_ok,
        c.score,
    )


def _queries(src: Track) -> list[str]:
    primary = src.artists[0] if src.artists else ""
    core = parse_title(src.title, src.version).core
    return list(dict.fromkeys([f"{core} {primary}".strip(), f"{src.title} {primary}".strip()]))


def rank(src: Track, candidates: list[Candidate], prefs: Prefs) -> Match:
    candidates.sort(key=lambda c: c.score, reverse=True)
    accepted = [c for c in candidates if c.score >= prefs.auto_accept]
    if accepted:
        best = max(accepted, key=lambda c: quality_key(c, src, prefs))
        return Match("matched", best.track, candidates[:8])
    if candidates and candidates[0].score >= prefs.review_min:
        top = [c for c in candidates if c.score >= prefs.review_min]
        best = max(top, key=lambda c: quality_key(c, src, prefs))
        return Match("review", best.track, candidates[:8])
    return Match("missing", None, candidates[:8])


def find(src: Track, catalog: Catalog, prefs: Prefs) -> Match:
    """ISRC lookup first; text search only when ISRC gives nothing acceptable."""
    seen: dict[str, Candidate] = {}
    if src.isrc:
        for t in catalog.by_isrc(src.isrc):
            seen[t.id] = compare(src, t)
    if not any(c.score >= prefs.auto_accept for c in seen.values()):
        for q in _queries(src):
            for t in catalog.search(q):
                seen.setdefault(t.id, compare(src, t))
    return rank(src, list(seen.values()), prefs)
