"""Names, matches and duplicates that used to come out wrong."""

import asyncio
from pathlib import Path

import httpx
import pytest

from mediamanager.config import Config, _read_env_file
from mediamanager.duplicates import find_all_duplicates
from mediamanager.models import MediaFile, MediaType
from mediamanager.parser import parse_filename
from mediamanager.renamer import build_destination, plan_renames
from mediamanager.scanner import discover_media_files
from mediamanager.tmdb import MetadataCache, TmdbClient, TmdbError

NAMES = [
    ("Dune.Part.Two.2024.2160p.mkv", "Dune.Part.Two.(2024)"),
    ("Kill.Bill.Vol.1.2003.mkv", "Kill.Bill.Vol.1.(2003)"),
    ("Mission.Impossible.-.Fallout.2018.1080p.mkv", "Mission.Impossible.-.Fallout.(2018)"),
    ("Spider-Man.No.Way.Home.2021.mkv", "Spider-Man.No.Way.Home.(2021)"),
    ("spider-man.2002.1080p.mkv", "spider-man.(2002)"),
    ("sparks-inception.2010.1080p.mkv", "inception.(2010)"),
    ("Spider-Man.2002.Extended.1080p.mkv", "Spider-Man.(2002)"),
    ("Movie.2001.Directors.Cut.mkv", "Movie.(2001)"),
    ("Blade.Runner.2049.2017.mkv", "Blade.Runner.2049.(2017)"),
    ("1917.2019.1080p.mkv", "1917.(2019)"),
    ("The.Matrix.1999.1080p.BluRay.x264.mkv", "The.Matrix.(1999)"),
    ("The.Movie.1994.CD2.avi", "The.Movie.(1994).cd2"),
    ("Show.S00E01.Special.Thing.mkv", "Show.S00E01.Special.Thing"),
    ("Friends.S01E01E02.720p.mkv", "Friends.S01E01-E02"),
    ("Brooklyn.Nine-Nine.S01E03.1080p.mkv", "Brooklyn.Nine-Nine.S01E03"),
    ("The.Office.US.S02E01.mkv", "The.Office.US.S02E01"),
    ("The.Daily.Show.2024.05.01.720p.mkv", "The.Daily.Show.2024-05-01"),
    ("Breaking Bad/Season 2/03 - Bit by a Dead Bee.mkv", "Breaking.Bad.S02E03.Bit.by.a.Dead.Bee"),
    ("Breaking Bad/S02E03.mkv", "Breaking.Bad.S02E03"),
    ("Downloads/S02E03.mkv", "S02E03"),
    ("Inception (2010)/movie.mkv", "Inception.(2010)"),
    ("Downloads/Inception.2010.mkv", "Inception.(2010)"),
    ("IMG_1234.MOV", "IMG_1234"),
]


def media(path, size=1, metadata=None):
    path = Path(path)
    return MediaFile(path, size, parse_filename(path), metadata)


@pytest.mark.parametrize(("name", "expected"), NAMES)
def test_name_and_that_it_is_stable(name, expected):
    first = build_destination(media(f"/x/{name}"), Config(), Path("/lib"))
    assert first.stem == expected
    # Scanning an organized library must not rename it again
    assert build_destination(media(first), Config(), Path("/lib")) == first


def test_specials_go_to_season_zero():
    dest = build_destination(media("/x/Show.S00E01.mkv"), Config(), Path("/lib"))
    assert dest.parent.name == "Season.00"


def test_clean_in_place_keeps_episodes_apart():
    files = [media(f"/x/Show.S01E0{i}.720p.mkv") for i in (1, 2)]
    actions = plan_renames(files, Config(), Path("/x"), in_place=True)
    assert [str(a.destination) for a in actions] == ["/x/Show.S01E01.mkv", "/x/Show.S01E02.mkv"]


def test_discover_skips_what_is_not_a_video_of_its_own(tmp_path):
    for name in ["B.2001.mkv", "A.2000.mkv", "._A.2000.mkv", "A.2000.sample.mkv",
                 "A-trailer.mkv", "Extras/making.of.mkv", ".hidden/c.mkv", "_UNPACK_D/d.mkv", "notes.txt"]:
        f = tmp_path / name
        f.parent.mkdir(exist_ok=True)
        f.write_bytes(b"x")
    assert [p.name for p, _ in discover_media_files(tmp_path, Config())] == [
        "A.2000.mkv", "B.2001.mkv",
    ]
    with pytest.raises(OSError):
        discover_media_files(tmp_path / "missing", Config())


def test_duplicates_join_identical_and_same_title(tmp_path):
    contents = {
        "Heat.1995.1080p.mkv": b"a" * 50, "copy.mkv": b"a" * 50, "Heat.1995.2160p.mkv": b"b" * 40,
        "Film.1999.CD1.avi": b"c" * 30, "Film.1999.CD2.avi": b"d" * 30,
        "Heat.1986.mkv": b"e" * 20,
    }
    files = []
    for name, data in contents.items():
        (tmp_path / name).write_bytes(data)
        files.append(media(tmp_path / name, len(data)))
    (group,) = find_all_duplicates(files)
    assert group.canonical.source.name == "Heat.1995.2160p.mkv"
    assert {d.source.name for d in group.duplicates} == {"Heat.1995.1080p.mkv", "copy.mkv"}
    assert group.match_reason == "metadata_match"


def test_files_of_different_size_are_not_read(monkeypatch):
    monkeypatch.setattr("mediamanager.duplicates.hash_file", lambda *a: pytest.fail("read"))
    assert find_all_duplicates([media("/x/a.mkv", 1), media("/x/b.mkv", 2)]) == []


# ── TMDb ────────────────────────────────────────────────────────────


def movie(id, title, date, original=None):
    return {"id": id, "title": title, "original_title": original or title, "release_date": date}


class FakeTmdb:
    """Answers from a dict of path to JSON, status code or list of either in turn."""

    def __init__(self, tmp_path, answers):
        self.tmp_path, self.answers, self.requests = tmp_path, answers, []

    def handle(self, request):
        path = request.url.path.removeprefix("/3")
        self.requests.append(path)
        answer = self.answers.get(path, 404)
        if isinstance(answer, list):
            answer = answer.pop(0)
        if isinstance(answer, int):
            return httpx.Response(answer, headers={"Retry-After": "0"})
        return httpx.Response(200, json=answer)

    def resolve(self, *names):
        async def run():
            client = TmdbClient(
                "k", disk_cache=MetadataCache(self.tmp_path),
                transport=httpx.MockTransport(self.handle),
            )
            try:
                lookups = (client.resolve(parse_filename(Path("/x", n))) for n in names)
                return await asyncio.gather(*lookups, return_exceptions=True)
            finally:
                await client.close()

        return asyncio.run(run())


@pytest.mark.parametrize(("name", "expected"), [
    ("Dune.2021.mkv", 2),  # Not the first result
    ("Dune.1984.mkv", 1),
    ("Dune.1999.mkv", None),  # No Dune of that year: better no match than a wrong one
    ("Amelie.2001.mkv", 3),
    ("Borat.2006.mkv", 4),
    ("home video.mkv", None),
])
def test_movie_match_fits_title_and_year(tmp_path, name, expected):
    results = [
        movie(1, "Dune", "1984-12-14"), movie(2, "Dune", "2021-09-15"),
        movie(3, "Amélie", "2001-04-25", "Le Fabuleux Destin d'Amélie Poulain"),
        movie(4, "Borat: Cultural Learnings of America", "2006-11-01"), movie(5, "No Date", None),
    ]
    (found,) = FakeTmdb(tmp_path, {"/search/movie": {"results": results}}).resolve(name)
    assert (found.tmdb_id if found else None) == expected


def test_season_needs_two_requests_and_then_none(tmp_path):
    tmdb = FakeTmdb(tmp_path, {
        "/search/tv": {"results": [
            {"id": 1, "name": "The Office", "first_air_date": "2001-07-09", "origin_country": ["GB"]},
            {"id": 2, "name": "The Office", "first_air_date": "2005-03-24", "origin_country": ["US"]},
        ]},
        "/tv/2/season/2": {"episodes": [
            {"episode_number": 1, "name": "The Dundies"}, {"episode_number": 2, "name": "Episode 2"},
        ]},
    })
    names = [f"The.Office.US.S02E0{i}.mkv" for i in range(1, 7)]
    found = tmdb.resolve(*names)
    assert {m.tmdb_id for m in found} == {2}
    assert [m.episode_title for m in found[:3]] == ["The Dundies", None, None]
    assert len(tmdb.requests) == 2
    assert tmdb.resolve(*names) == found
    assert len(tmdb.requests) == 2  # Everything came from the disk cache


def test_failures_are_retried_reported_and_not_remembered(tmp_path, monkeypatch):
    real_sleep = asyncio.sleep
    monkeypatch.setattr("mediamanager.tmdb.asyncio.sleep", lambda s: real_sleep(0))
    good = {"results": [movie(1, "Heat", "1995-12-15")]}
    assert FakeTmdb(tmp_path / "a", {"/search/movie": [429, 500, good]}).resolve(
        "Heat.1995.mkv")[0].tmdb_id == 1
    down = FakeTmdb(tmp_path / "b", {"/search/movie": 500})
    assert isinstance(down.resolve("Heat.1995.mkv")[0], TmdbError)
    down.answers["/search/movie"] = good
    assert down.resolve("Heat.1995.mkv")[0].tmdb_id == 1
    denied = FakeTmdb(tmp_path / "c", {"/search/movie": 401}).resolve("Heat.1995.mkv")[0]
    assert "API key" in str(denied)


def test_env_file(tmp_path):
    (tmp_path / ".env").write_text('# note\nTMDB_API_KEY="abc"\n')
    assert _read_env_file(tmp_path / ".env") == {"TMDB_API_KEY": "abc"}
    assert _read_env_file(tmp_path / "none") == {}


def test_camera_clip_is_unknown():
    assert parse_filename(Path("/x/IMG_1234.MOV")).media_type == MediaType.UNKNOWN
