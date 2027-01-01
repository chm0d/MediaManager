"""Core data models for MediaManager."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path


class MediaType(Enum):
    MOVIE = "movie"
    TV = "tv"
    UNKNOWN = "unknown"


@dataclass
class ParsedInfo:
    """Raw parse result from guessit."""

    title: str
    year: int | None = None
    media_type: MediaType = MediaType.UNKNOWN
    season: int | None = None
    episode: int | None = None
    episode_end: int | None = None  # Last episode when one file holds several
    episode_title: str | None = None
    date: str | None = None  # Air date of daily shows, YYYY-MM-DD
    country: str | None = None  # As in The Office US
    disc: int | None = None  # Movie split over several files (cd1, cd2)
    height: int = 0  # Picture height from the filename, 0 if not stated
    raw_guess: dict = field(default_factory=dict, repr=False)

    @property
    def episode_code(self) -> str:
        """S01E02, S01E01-E02 or an air date; empty when unknown."""
        if self.date:
            return self.date
        if self.season is None and self.episode is None:
            return ""
        season = 1 if self.season is None else self.season
        code = f"S{season:02d}E{self.episode or 0:02d}"
        return f"{code}-E{self.episode_end:02d}" if self.episode_end else code


@dataclass
class TmdbMetadata:
    """Fetched metadata from TMDb."""

    tmdb_id: int
    title: str
    year: int | None = None
    episode_title: str | None = None


@dataclass
class MediaFile:
    """A single media file with its source path, parsed info, and resolved metadata."""

    source: Path
    size_bytes: int
    parsed: ParsedInfo
    metadata: TmdbMetadata | None = None

    @property
    def title(self) -> str:
        if self.metadata:
            return self.metadata.title
        country = self.parsed.country
        return f"{self.parsed.title} {country}" if country else self.parsed.title

    @property
    def year(self) -> int | None:
        return (self.metadata.year if self.metadata else None) or self.parsed.year

    @property
    def episode_title(self) -> str | None:
        """TMDb's episode title, or the one in the filename. None for several episodes."""
        if self.parsed.episode_end:
            return None
        found = self.metadata.episode_title if self.metadata else None
        return found or self.parsed.episode_title

    @property
    def extension(self) -> str:
        return self.source.suffix.lower()


@dataclass
class RenameAction:
    """Planned rename: source -> destination."""

    source: Path
    destination: Path
    media_file: MediaFile


@dataclass
class DuplicateGroup:
    """A set of files identified as duplicates."""

    canonical: MediaFile
    duplicates: list[MediaFile]
    match_reason: str  # "content_hash" | "metadata_match"
