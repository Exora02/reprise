from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Literal

LIKED = "__liked__"  # pseudo playlist id for the user's liked/favorite tracks


@dataclass(frozen=True)
class Track:
    service: str
    id: str
    title: str
    artists: tuple[str, ...]
    album: str = ""
    duration: float | None = None  # seconds
    isrc: str | None = None
    explicit: bool | None = None
    version: str = ""  # separate "version" field some services expose (TIDAL, Qobuz)
    album_type: str = ""  # album / single / ep / compilation, lowercased
    bit_depth: int | None = None
    sample_rate: float | None = None  # kHz
    atmos: bool = False
    available: bool = True
    url: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> Track:
        return cls(**{**d, "artists": tuple(d["artists"])})

    @property
    def quality_label(self) -> str:
        if self.bit_depth and self.sample_rate:
            return f"{self.bit_depth}/{self.sample_rate:g}"
        if self.bit_depth:
            return "Hi-Res" if self.bit_depth > 16 else "Lossless"
        return ""


@dataclass(frozen=True)
class Playlist:
    id: str
    name: str
    count: int | None = None


@dataclass
class Prefs:
    explicit: Literal["prefer", "avoid", "match"] = "prefer"
    remaster: Literal["any", "original", "remaster"] = "any"
    atmos: bool = False
    auto_accept: float = 0.95  # score at or above: matched without asking
    review_min: float = 0.6  # score at or above (and below auto_accept): ask the user
    dedupe: bool = True


Status = Literal["matched", "review", "missing"]


@dataclass
class Candidate:
    track: Track
    score: float
    reasons: list[str] = field(default_factory=list)  # veto or penalty reasons, shown in review


@dataclass
class Match:
    status: Status
    best: Track | None
    candidates: list[Candidate]
