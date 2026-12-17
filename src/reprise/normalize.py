"""Title and artist normalization.

The goal is to separate what identifies a recording (core title, version tags
such as live/remix/acoustic) from noise that services spell differently
("- 2011 Remaster" vs a separate version field, "feat." in the title vs in the
artist list, accents, punctuation).

Anything in brackets or after " - " that is not recognized stays in the core
title on purpose: "(Pt. 2)" or "(Interlude)" must still tell songs apart.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from anyascii import anyascii

# Tags that make a different recording: a mismatch on any of them vetoes a match.
STRICT_TAGS = frozenset(
    {"live", "remix", "acoustic", "instrumental", "karaoke", "cover", "sped_up",
     "slowed", "demo", "acapella", "rerecorded", "lang"}
)
# Tags that change the cut but not the song: a mismatch lowers the score.
SOFT_TAGS = frozenset({"edit", "extended", "mono"})

_TAG_RULES: list[tuple[str, re.Pattern]] = [
    (tag, re.compile(rx))
    for tag, rx in [
        ("remaster", r"\bremaster(ed)?\b|\b\d{4} master\b|\bremasterizado\b"),
        ("live", r"\blive\b|\ben (vivo|directo|concierto)\b|\bunplugged\b"),
        ("remix", r"\bremix\b|\brework\b|\bbootleg\b|\bdub\b|\bvip mix\b|\bclub mix\b"),
        ("acoustic", r"\bacoustic\b|\bacustic[oa]\b|\bunplugged\b|\bstripped\b"),
        ("instrumental", r"\binstrumental\b"),
        ("karaoke", r"\bkaraoke\b|\boriginally performed by\b|\bin the style of\b"),
        ("cover", r"\bcover\b|\btribute\b|\bmade famous by\b"),
        ("sped_up", r"\bsped up\b|\bspeed up\b|\bnightcore\b"),
        ("slowed", r"\bslowed\b|\breverb\b|\bchopped\b"),
        ("demo", r"\bdemo\b"),
        ("acapella", r"\ba ?cappella\b|\bacapella\b"),
        ("rerecorded", r"\bre ?recorded\b|\btaylors version\b"),
        ("lang", r"\b(english|french|spanish|italian|german|portuguese|japanese|korean)\b.*\bversion\b"
                 r"|\bversion (francaise|espanol|en espanol)\b|\ben espanol\b"),
        ("edit", r"\b(radio|single|clean|short)\b.*\b(edit|version|mix)\b|\bedit\b"),
        ("extended", r"\bextended\b|\b12 (inch|mix|version)\b"),
        ("mono", r"\bmono\b"),
        ("deluxe", r"\b(deluxe|expanded|anniversary|special|collectors?|bonus tracks?|complete) (edition|version)\b"
                   r"|\bdeluxe\b|\bexpanded\b|\b\d+(th|st|nd|rd) anniversary\b"),
        ("ignore", r"\boriginal (mix|version)\b|^original$|\balbum version\b|\bexplicit\b|\bclean\b"
                   r"|\bbonus( track)?\b|\bfrom\b|\bsoundtrack\b|\bstereo\b|\bversion\b"
                   # YouTube video noise: "(Official Video)", "[Lyrics]", "(Visualizer)", "[4K]"
                   r"|\bofficial\b|\b(music |lyric )?video\b|\blyrics?\b|\bvisuali[sz]er\b|\baudio\b"
                   r"|^(4k|hd|hq|uhd|mv|m v)$"),
    ]
]
_FEAT = re.compile(r"^(feat|ft|featuring|with)\b\s*(.*)$")
_FEAT_INLINE = re.compile(r"\s+(?:feat\.?|ft\.|featuring)\s+(.+)$", re.I)
_BRACKETS = re.compile(r"[\(\[]([^\)\]]*)[\)\]]")
_DASH = re.compile(r"\s+-\s+(.+)$")
_ARTIST_SPLIT = re.compile(r"\s*(?:,|;|/|\+|\band\b|\bx\b|\bfeat\b|\bft\b|\bfeaturing\b|\bwith\b|\bvs\b)\s*")


def fold(s: str) -> str:
    """Lowercase, strip accents and punctuation, collapse spaces."""
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.casefold().replace("&", " and ").replace("'", "").replace("’", "")
    s = re.sub(r"[^\w\s]|_", " ", s)
    s = re.sub(r"\bpt\b", "part", s)
    return " ".join(s.split())


def is_latin(s: str) -> bool:
    """True when every letter is Latin (accents included)."""
    return all(ord(c) < 0x250 or not c.isalpha() for c in s)


def latin(s: str) -> str:
    """Folded transliteration to Latin letters: Кино -> kino, ファースト -> fuasuto.
    Only used when the two sides are written in different scripts: within one script,
    transliteration would merge words that sound alike but differ (common in Chinese)."""
    return fold(anyascii(s))


def split_artists(name: str) -> list[str]:
    return [p for p in _ARTIST_SPLIT.split(fold(name)) if p]


@dataclass(frozen=True)
class ParsedTitle:
    core: str  # folded
    tags: frozenset[str]
    remixer: str  # folded name before "remix", "" if unknown
    feats: tuple[str, ...]  # folded featured artists found in the title


def _classify(segment: str) -> tuple[set[str], str] | None:
    """Tags for a bracket/dash segment, or None if the segment is not a known tag."""
    f = fold(segment)
    tags = {tag for tag, rx in _TAG_RULES if rx.search(f)}
    if not tags:
        return None
    remixer = ""
    if "remix" in tags:
        remixer = f.split(" remix")[0].strip() if " remix" in f else ""
    return tags - {"ignore"}, remixer


def parse_title(title: str, version: str = "") -> ParsedTitle:
    tags: set[str] = set()
    feats: list[str] = []
    remixer = ""
    core = title

    def take(segment: str) -> bool:
        nonlocal remixer
        m = _FEAT.match(fold(segment))
        if m:
            feats.extend(split_artists(m.group(2)))
            return True
        c = _classify(segment)
        if c is None:
            return False
        tags.update(c[0])
        remixer = remixer or c[1]
        return True

    for seg in _BRACKETS.findall(core):
        if take(seg):
            core = core.replace(f"({seg})", " ").replace(f"[{seg}]", " ")
    m = _DASH.search(core)
    if m and take(m.group(1)):
        core = core[: m.start()]
    m = _FEAT_INLINE.search(core)
    if m:
        feats.extend(split_artists(m.group(1)))
        core = core[: m.start()]
    if version:
        # A separate version field ("Episode 01", "Original Tat&Zat Mix") is what other services put after
        # " - " in the title. Unknown text must count the same way on both sides: it joins the core title.
        rest = _BRACKETS.sub(" ", version).strip()
        for seg in _BRACKETS.findall(version) + ([rest] if rest else []):
            if not take(seg):
                core = f"{core} {seg}"
    return ParsedTitle(fold(core), frozenset(tags), remixer, tuple(feats))
