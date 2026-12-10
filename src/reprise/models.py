from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import ClassVar, Literal

# Pseudo source ids: the user's library instead of a playlist.
LIKED = "__liked__"
ALBUMS = "__albums__"
ARTISTS = "__artists__"


@dataclass(frozen=True)
class Item:
    """Something that can be matched across services: a track, an album or an artist."""

    kind: ClassVar[str]
    service: str
    id: str
    title: str  # track title, album title, or artist name
    artists: tuple[str, ...] = ()
    artist_ids: tuple[str, ...] = ()
    url: str = ""
    available: bool = True

    def to_dict(self) -> dict:
        return {"kind": self.kind, **asdict(self)}

    @property
    def quality_label(self) -> str:
        bits, rate = getattr(self, "bit_depth", None), getattr(self, "sample_rate", None)
        if bits and rate:
            return f"{bits}/{rate:g}"
        if bits:
            return "Hi-Res" if bits > 16 else "Lossless"
        return ""


@dataclass(frozen=True)
class Track(Item):
    kind: ClassVar[str] = "track"
    album: str = ""
    duration: float | None = None  # seconds
    isrc: str | None = None
    explicit: bool | None = None
    version: str = ""  # separate "version" field some services expose (TIDAL, Qobuz)
    album_type: str = ""  # album / single / ep / compilation, lowercased
    bit_depth: int | None = None
    sample_rate: float | None = None  # kHz
    atmos: bool = False


@dataclass(frozen=True)
class Album(Item):
    kind: ClassVar[str] = "album"
    upc: str | None = None
    tracks: int | None = None
    year: int | None = None
    version: str = ""
    album_type: str = ""
    explicit: bool | None = None
    bit_depth: int | None = None
    sample_rate: float | None = None
    atmos: bool = False


@dataclass(frozen=True)
class Artist(Item):
    kind: ClassVar[str] = "artist"
    albums: tuple[str, ...] = ()  # a few album titles, shown to tell same-name artists apart


KINDS = {c.kind: c for c in (Track, Album, Artist)}


def item_from_dict(d: dict) -> Item:
    d = dict(d)
    cls = KINDS[d.pop("kind", "track")]
    for key in ("artists", "artist_ids", "albums"):
        if key in d or key != "albums":
            d[key] = tuple(d.get(key) or ())
    return cls(**d)


@dataclass(frozen=True)
class Playlist:
    id: str
    name: str
    count: int | None = None
    description: str = ""
    covers: tuple[tuple[str, int], ...] = ()  # custom cover image urls with their width (0 if unknown)


@dataclass
class Prefs:
    explicit: Literal["prefer", "avoid", "match"] = "prefer"
    remaster: Literal["any", "original", "remaster"] = "any"
    edition: Literal["match", "standard", "deluxe"] = "match"
    atmos: bool = False
    auto_accept: float = 0.95  # score at or above: matched without asking
    review_min: float = 0.6  # score at or above (and below auto_accept): ask the user
    dedupe: bool = True
    learn: bool = True  # adjust scores from your review answers
    musicbrainz: bool = False  # ask MusicBrainz for other ISRCs of the same recording (sends ISRCs to musicbrainz.org)


Status = Literal["matched", "review", "missing"]


@dataclass
class Candidate:
    item: Item
    score: float
    reasons: list[str] = field(default_factory=list)  # veto or penalty reasons, shown in review
    features: dict = field(default_factory=dict)  # evidence behind the score, used to learn from your answers


@dataclass
class Match:
    status: Status
    best: Item | None
    candidates: list[Candidate]
    source: Item | None = None  # the source item enriched during matching (artist albums), if any
