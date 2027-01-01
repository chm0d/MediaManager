"""Tests for finding missing episodes."""

import asyncio
from datetime import date
from pathlib import Path

import httpx

from mediamanager.config import Config
from mediamanager.missing import find_missing
from mediamanager.models import MediaFile, TmdbMetadata
from mediamanager.parser import parse_filename
from mediamanager.tmdb import TmdbClient


def season(*dates):
    return {"episodes": [
        {"episode_number": i, "name": f"Title {i}", "air_date": d} for i, d in enumerate(dates, 1)
    ]}


ANSWERS = {
    "/3/tv/7": {"seasons": [{"season_number": n} for n in (0, 1, 2, 3, 4)]},
    "/3/tv/7/season/1": season(*["2020-01-01"] * 5),
    "/3/tv/7/season/2": season("2026-01-01", "2026-01-08", "2026-02-01", None),
    "/3/tv/7/season/3": season("2026-01-09", "2026-01-10"),
    "/3/tv/7/season/4": season("2027-01-01"),
}


def check(names, answers=ANSWERS, matched=True):
    async def run():
        problems = []
        meta = TmdbMetadata(7, "Show", 2020) if matched else None
        files = [MediaFile(Path(n), 1, parse_filename(Path("/x", n)), meta) for n in names]
        client = TmdbClient("k", transport=httpx.MockTransport(
            lambda r: httpx.Response(200, json=answers[r.url.path])
            if r.url.path in answers else httpx.Response(403)
        ))
        found = await find_missing(files, Config(), problems, client, date(2026, 1, 15))
        return found, problems

    return asyncio.run(run())


def gaps(show):
    return [(g.season, [e.number for e in g.missing], g.whole) for g in show.gaps]


def test_reports_aired_gaps_and_whole_seasons():
    # S01E02-E03 is one file; S02E03 and E04 and season 4 have not aired; specials do not count
    names = ["Show.S01E01.mkv", "Show.S01E02E03.mkv", "Show.S01E05.mkv", "Show.S02E01.mkv"]
    (show,), problems = check(names)
    assert gaps(show) == [(1, [4], False), (2, [2], False), (3, [1, 2], True)]
    assert (show.have, show.aired, show.missing_count, problems) == (5, 9, 4, [])


def test_episodes_by_air_date_and_unlisted_ones():
    (show,), _ = check(["Show.2026.01.08.mkv", "Show.S01E09.mkv", "Show.S00E01.mkv"])
    assert (2, [1], False) in gaps(show)
    assert show.unlisted == ["S01E09"]


def test_show_not_on_tmdb_uses_numbering():
    (show,), _ = check(["Home.Show.S01E01.mkv", "Home.Show.S01E04.mkv"], matched=False)
    assert gaps(show) == [(1, [2, 3], False)] and not show.checked


def test_failed_lookup_is_reported_not_called_complete():
    shows, problems = check(["Show.S01E01.mkv"], answers={})
    assert shows == [] and "Show" in problems[0]
