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
from typing import Callable, Protocol

from .models import Album, Artist, Candidate, Item, Match, Prefs, Track
from .normalize import SOFT_TAGS, STRICT_TAGS, fold, is_latin, latin, parse_title, split_artists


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


def artists_match(a: Item, b: Item, norm: Callable[[str], str] | None = None) -> bool:
    if not a.artists or not b.artists:
        return False
    na, nb = _names(a), _names(b)
    pa, pb = fold(a.artists[0]), fold(b.artists[0])
    if norm:
        na, nb, pa, pb = {norm(x) for x in na}, {norm(x) for x in nb}, norm(pa), norm(pb)
    return pa in nb or pb in na or _covers(pb, na) or _covers(pa, nb)


def _mixed_script(a: Item, b: Item) -> bool:
    return is_latin(" ".join(a.artists)) != is_latin(" ".join(b.artists))


def _title_check(a: str, b: str, vetoes: list[str]) -> str | None:
    """"exact", "close" (typo, same word count), "translit" (same words in another script), or a veto."""
    if a == b:
        return "exact"
    if len(a.split()) == len(b.split()) and SequenceMatcher(None, a, b).ratio() >= 0.92:
        return "close"
    if is_latin(a) != is_latin(b) and latin(a) == latin(b):
        return "translit"
    vetoes.append(f"title differs: '{a}' vs '{b}'")
    return None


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


def compare(src: Track, cand: Track, isrcs: set[str] | None = None) -> Candidate:
    """isrcs: codes known to be this recording (the source ISRC, plus MusicBrainz links if used)."""
    ps, pc = parse_title(src.title, src.version), parse_title(cand.title, cand.version)
    isrcs = isrcs if isrcs is not None else ({src.isrc.upper()} if src.isrc else set())
    same_isrc = bool(cand.isrc and cand.isrc.upper() in isrcs)
    vetoes: list[str] = []
    notes: list[str] = []
    title = _title_check(ps.core, pc.core, vetoes)
    artist_ok, artist_translit = artists_match(src, cand), False
    if not artist_ok and _mixed_script(src, cand):
        artist_ok = artist_translit = artists_match(src, cand, latin)
    if not artist_ok:
        vetoes.append("artist differs")
    if title == "translit" or artist_translit:
        notes.append("matched by transliteration")
    soft = _tag_check(ps, pc, vetoes)
    delta = abs(src.duration - cand.duration) if src.duration and cand.duration else None
    if soft and delta is not None and delta <= 2:
        soft = set()  # "LP edit" on one side only, same length to the second: the same cut
    if soft:
        notes.append("cut differs: " + ", ".join(sorted(soft)))
    # A version tag present on one side only, with nothing on the other: often a service dropping it.
    tag_gap = (ps.tags ^ pc.tags) & STRICT_TAGS
    src_only_tag = bool(tag_gap) and not (pc.tags & STRICT_TAGS)
    one_sided_tag = bool(tag_gap) and (src_only_tag or not (ps.tags & STRICT_TAGS))
    if same_isrc and src.isrc and cand.isrc.upper() != src.isrc.upper():
        notes.append("same recording on MusicBrainz")

    if delta is not None and delta > 10 and not soft:
        vetoes.append(f"duration differs by {delta:.0f}s")

    norm = latin if artist_translit else fold
    src_names, cand_names = {norm(n) for n in _names(src)}, {norm(n) for n in _names(cand)}
    # Every artist on one side appears on the other: services often leave out featured artists.
    all_artists = bool(src_names) and (src_names <= cand_names or cand_names <= src_names)
    features = {
        "title_exact": title == "exact", "title_close": title == "close", "title_translit": title == "translit",
        "artists_all": all_artists, "artist_translit": artist_translit,
        "dur_known": delta is not None, "dur_2": delta is not None and delta <= 2,
        "dur_5": delta is not None and 2 < delta <= 5, "dur_10": delta is not None and 5 < delta <= 10,
        "album_same": bool(src.album) and fold(src.album) == fold(cand.album),
        "soft": len(soft), "same_isrc": same_isrc,
    }

    if vetoes:
        same_length = delta is not None and delta <= 2
        only_artist = vetoes == ["artist differs"]
        only_tag = bool(tag_gap) and len(vetoes) == 1 and vetoes[0].startswith("version differs")
        if same_isrc and same_length and title is not None and (only_artist or (only_tag and one_sided_tag)):
            # Same recording code, same title, same length: the difference is in the labels, not the music
            # (an artist renamed, a remix tag one service left out).
            return Candidate(cand, 0.96, ["same ISRC and length; " + vetoes[0]] + notes, features)
        if same_isrc and (delta is None or delta <= 3):
            score = 0.7  # same ISRC with contradicting details (other script, label error): ask, never drop
        elif title == "exact" and same_length and (only_artist or (only_tag and src_only_tag)):
            score = 0.65  # same title and length: maybe an artist name variant, or a tag in the name. Ask.
        else:
            score = 0.0
        return Candidate(cand, score, vetoes + notes, features)

    if same_isrc:
        score = 0.99
    else:
        score = 0.5 + (0.25 if title == "exact" else 0.1)
        score += 0.1 if all_artists and not artist_translit else 0.05
        if delta is not None:
            score += 0.15 if delta <= 2 else 0.05 if delta <= 5 else -0.1
        score += 0.05 if features["album_same"] else 0
    score -= 0.2 * len(soft)
    if not same_isrc and score < 0.95:
        notes += _unsure(features, delta)
    return Candidate(cand, round(max(0.0, min(score, 1.0)), 3), notes, features)


def _unsure(f: dict, delta: float | None) -> list[str]:
    """Why a candidate without any veto still is not certain, in plain words."""
    why = ["different ISRC"]
    if not f["dur_known"]:
        why.append("length unknown")
    elif not f["dur_2"]:
        why.append(f"length differs by {delta:.0f}s")
    if f["title_close"]:
        why.append("title spelled slightly differently")
    if not f["artists_all"]:
        why.append("artists listed differently")
    return ["; ".join(why)]


def _learned(c: Candidate, model: Callable[[dict], float] | None, sure: float = 0.95) -> Candidate:
    """Move an uncertain score toward what your past answers say, by at most 0.15. Never touches vetoes,
    ISRC matches, or a match already certain by the rules."""
    if model and 0 < c.score < sure and not c.features.get("same_isrc"):
        new = round(min(c.score + 0.15, max(c.score - 0.15, model(c.features))), 3)
        if abs(new - c.score) >= 0.01:
            c.reasons.append(f"adjusted from your answers: {c.score:.2f} to {new:.2f}")
            c.score = new
    return c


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
        # Equal copies (the album, a single, a soundtrack): the one on the same album as the source.
        bool(getattr(src, "album", "")) and fold(getattr(t, "album", "")) == fold(src.album),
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


def compare_artist(src: Artist, cand: Artist, overlap: float | None, known: bool, same_tracks: int = 0,
                   elsewhere: bool = False, checks: tuple[str, ...] = ()) -> Candidate:
    """overlap: share of album titles in common (None if unknown). same_tracks: the artist's recordings
    (by ISRC) found under this candidate on the destination. elsewhere: several of them were found on the
    destination, under other artists only."""
    if _artist_name(src.title) != _artist_name(cand.title):
        if same_tracks >= 2:  # same recordings, another name: an alias or a renamed artist. Ask.
            return _done(cand, 0.7, [f"holds {same_tracks} of the artist's recordings, under another name"])
        return _done(cand, 0.0, [f"name differs: '{src.title}' vs '{cand.title}'"])
    if known:
        return _done(cand, 0.99, ["seen on tracks you transferred"])
    if same_tracks:
        return _done(cand, 0.99, [f"{same_tracks} of the artist's recordings (same ISRC) are under this artist"])
    if elsewhere:
        return _done(cand, 0.3, ["same name, but the artist's recordings are under another artist here"])
    if overlap is None:  # say what was tried and why it settled nothing
        return _done(cand, 0.8, ["same name; " + "; ".join(checks or ("no evidence either way",))])
    if overlap >= 0.3:
        return _done(cand, 0.97, [f"{overlap:.0%} of albums in common"])
    if overlap > 0:
        return _done(cand, 0.85, [f"only {overlap:.0%} of albums in common"])
    return _done(cand, 0.6, ["same name, no albums in common"])


def _artist_tracks(catalog: Catalog, artist: Artist) -> list[Track]:
    finder = getattr(catalog, "artist_tracks", None)  # a service-specific artist search, when it has one
    tracks = finder(artist.id, artist.title) if finder else catalog.search(artist.title)
    return [t for t in tracks if artist.id in t.artist_ids]


def _short(e: Exception) -> str:
    """Error text for a reason line. A refusal (401, 403, 429) is not evidence: it stops the job instead."""
    if str(e)[:3] in ("401", "403", "429"):
        raise e
    return f"{type(e).__name__}: {e}"[:140]


def _recordings_evidence(src: Artist, src_catalog: Catalog, dst: Catalog, tries: int = 3):
    """Which destination artists hold this artist's recordings: look a few of the source artist's tracks up
    by ISRC on the destination. Exact, and independent of names.
    Returns ({destination artist id: recordings held}, {id: Artist}, recordings found here, what happened)."""
    hits: dict[str, int] = {}
    holders: dict[str, Artist] = {}
    on_dst = 0
    try:
        theirs = _artist_tracks(src_catalog, src)
        mine = [t for t in theirs if t.isrc][:tries]
        if not mine:
            return hits, holders, 0, ("the source gives no ISRC codes" if theirs
                                      else "no tracks by this artist found at the source")
        for t in mine:
            results = dst.by_isrc(t.isrc)
            on_dst += bool(results)
            here = {aid: Artist(service=r.service, id=aid, title=name)
                    for r in results for name, aid in zip(r.artists, r.artist_ids) if aid}
            for aid, artist in here.items():
                hits[aid] = hits.get(aid, 0) + 1
                holders[aid] = artist
    except Exception as e:  # evidence only: without it the artist is compared by albums, or asked about
        return hits, holders, on_dst, f"recordings not checked ({_short(e)})"
    if not on_dst:
        return hits, holders, 0, f"none of {len(mine)} recordings found here"
    return hits, holders, on_dst, f"{on_dst} of {len(mine)} recordings found here"


def _discography(catalog: Catalog, artist_id: str, problems: list[str] | None = None) -> list[str]:
    """Album titles, used only as evidence: if a service refuses, the artist is asked about instead."""
    try:
        return catalog.artist_albums(artist_id)
    except Exception as e:
        if problems is not None:
            problems.append(f"albums not read ({_short(e)})")
        return []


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
    queries = [f"{core} {primary}".strip(), f"{src.title} {primary}".strip()]
    if not is_latin(f"{core} {primary}"):
        queries.append(f"{latin(core)} {latin(primary)}".strip())  # the destination may use a Latin spelling
    return [q for q in dict.fromkeys(queries) if q] if core else []  # an untitled item is not searched


def find(src: Item, dst: Catalog, prefs: Prefs, src_catalog: Catalog | None = None,
         known_artist: str | None = None, bridge: Callable[[str], set[str]] | None = None,
         model: Callable[[dict], float] | None = None) -> Match:
    """Match one item. Exact ids (ISRC, UPC, learned artist) first; text search only when they fail.

    bridge: other ISRCs of the same recording (MusicBrainz). model: probability learned from your answers.
    """
    seen: dict[str, Candidate] = {}

    if isinstance(src, Track):
        isrcs = {src.isrc.upper()} if src.isrc else set()
        sure = lambda: any(c.score >= prefs.auto_accept for c in seen.values())  # noqa: E731
        if src.isrc:
            for t in dst.by_isrc(src.isrc):
                seen[t.id] = _learned(compare(src, t, isrcs), model, prefs.auto_accept)
        if src.isrc and bridge and not sure():
            linked = bridge(src.isrc) - isrcs
            isrcs |= linked
            for code in sorted(linked)[:5]:
                for t in dst.by_isrc(code):
                    seen.setdefault(t.id, _learned(compare(src, t, isrcs), model, prefs.auto_accept))
        if not sure():
            for q in _queries(src):
                for t in dst.search(q):
                    seen.setdefault(t.id, _learned(compare(src, t, isrcs), model, prefs.auto_accept))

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
        unknown = named - {known_artist}
        hits, holders, on_dst, checks = {}, {}, 0, []
        if src_catalog and known_artist not in named:
            # Strongest evidence after your own transfers: where the artist's recordings (ISRC) live here.
            hits, holders, on_dst, note = _recordings_evidence(src, src_catalog, dst)
            checks.append(note)
            listed = {a.id for a in found}
            for aid, artist in holders.items():  # the holder may not be in the name search results
                if aid not in listed and (hits[aid] >= 2 or _artist_name(artist.title) == _artist_name(src.title)):
                    found.append(artist)
                    if _artist_name(artist.title) == _artist_name(src.title):
                        unknown.add(aid)
        elsewhere = on_dst >= 2
        # Weaker evidence, only when recordings settle nothing: album titles in common.
        compare_albums = bool(src_catalog and unknown and not hits)
        src_albums = _discography(src_catalog, src.id, checks) if compare_albums else []
        src_titles = _album_titles(src_albums)
        if compare_albums and not src_albums and not any(c.startswith("albums not read") for c in checks):
            checks.append("no albums listed at the source")
        if src_albums:
            src = replace(src, albums=tuple(src_albums[:4]))
        for a in found:
            overlap = None
            if compare_albums and a.id in unknown:
                albums = _discography(dst, a.id, checks)
                a = replace(a, albums=tuple(albums[:4]))
                dst_titles = _album_titles(albums)
                if src_titles and dst_titles:
                    common = len(src_titles & dst_titles)
                    # Lists are cut and ordered differently per service: compare to the shorter one.
                    overlap = 1.0 if common >= 3 else common / min(len(src_titles), len(dst_titles))
            seen.setdefault(a.id, compare_artist(src, a, overlap, a.id == known_artist, hits.get(a.id, 0),
                                                 elsewhere and not hits.get(a.id), tuple(dict.fromkeys(checks))))

    m = rank(src, list(seen.values()), prefs)
    m.source = src
    return m
