"""Find TV episodes that have aired but are not among the scanned files."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date

from mediamanager.config import Config
from mediamanager.models import MediaFile, MediaType
from mediamanager.tmdb import Episode, MetadataCache, TmdbClient, TmdbError


@dataclass
class SeasonGap:
    season: int
    missing: list[Episode]
    whole: bool  # None of this season's episodes are there


@dataclass
class ShowReport:
    title: str
    year: int | None
    have: int = 0  # Aired episodes that are there
    aired: int = 0
    gaps: list[SeasonGap] = field(default_factory=list)
    unlisted: list[str] = field(default_factory=list)  # Files TMDb has no episode for
    checked: bool = True  # False: not on TMDb, so only gaps in the numbering are known

    @property
    def missing_count(self) -> int:
        return sum(len(g.missing) for g in self.gaps)


def _owned_numbers(files: list[MediaFile]) -> set[tuple[int, int]]:
    owned = set()
    for mf in files:
        p = mf.parsed
        if p.episode is not None:
            season = 1 if p.season is None else p.season
            owned |= {(season, n) for n in range(p.episode, (p.episode_end or p.episode) + 1)}
    return owned


def _check_numbering(files: list[MediaFile]) -> ShowReport:
    """Without an episode list, only holes before the last episode can be found."""
    seasons = defaultdict(set)
    for season, number in _owned_numbers(files):
        if season and number:
            seasons[season].add(number)
    report = ShowReport(files[0].title, files[0].year, checked=False)
    for season, numbers in sorted(seasons.items()):
        report.have += len(numbers)
        report.aired += max(numbers)
        holes = [Episode(n, "", None) for n in range(1, max(numbers)) if n not in numbers]
        if holes:
            report.gaps.append(SeasonGap(season, holes, whole=False))
    return report


async def _check_show(client: TmdbClient, files: list[MediaFile], today: str) -> ShowReport:
    tv_id = files[0].metadata.tmdb_id
    numbers = await client.get_season_numbers(tv_id)
    lists = await asyncio.gather(*(client.get_episodes(tv_id, n) for n in numbers))

    owned = _owned_numbers(files)
    dates = {mf.parsed.date for mf in files if mf.parsed.date}
    report = ShowReport(files[0].title, files[0].year)
    listed = set()
    for season, episodes in zip(numbers, lists):
        listed |= {(season, e.number) for e in episodes}
        here = [e for e in episodes if (season, e.number) in owned or e.air_date in dates]
        # An episode that is there counts as aired, whatever TMDb says
        aired = [e for e in episodes if e in here or (e.air_date and e.air_date <= today)]
        missing = [e for e in aired if e not in here]
        report.have += len(here)
        report.aired += len(aired)
        if missing:
            report.gaps.append(SeasonGap(season, missing, whole=not here))
    report.unlisted = [f"S{s:02d}E{n:02d}" for s, n in sorted(owned - listed) if s]
    return report


async def find_missing(
    media_files: list[MediaFile],
    config: Config,
    problems: list[str] | None = None,
    client: TmdbClient | None = None,
    today: date | None = None,
) -> list[ShowReport]:
    """One report per TV show, shows with missing episodes first."""
    shows: dict[object, list[MediaFile]] = defaultdict(list)
    for mf in media_files:
        if mf.parsed.media_type == MediaType.TV:
            shows[mf.metadata.tmdb_id if mf.metadata else mf.title.casefold()].append(mf)

    client = client or TmdbClient(config.tmdb_api_key, disk_cache=MetadataCache())
    day = (today or date.today()).isoformat()

    async def check(files: list[MediaFile]) -> ShowReport | None:
        if not files[0].metadata:
            return _check_numbering(files)
        try:
            return await _check_show(client, files, day)
        except TmdbError as e:
            if problems is not None:
                problems.append(f"Missing episodes of {files[0].title} could not be checked: {e}")
            return None

    try:
        reports = await asyncio.gather(*(check(files) for files in shows.values()))
    finally:
        await client.close()
    return sorted(
        (r for r in reports if r), key=lambda r: (not r.missing_count, r.title.casefold())
    )
