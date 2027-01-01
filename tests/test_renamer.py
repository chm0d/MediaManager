"""Tests for rename path building."""

from pathlib import Path

from mediamanager.config import Config
from mediamanager.models import MediaFile, MediaType, ParsedInfo, RenameAction, TmdbMetadata
from mediamanager.renamer import build_destination, execute_renames, plan_renames


def test_movie_destination():
    config = Config()
    mf = MediaFile(
        source=Path("/media/The.Matrix.1999.mkv"),
        size_bytes=1000,
        parsed=ParsedInfo(title="The Matrix", year=1999, media_type=MediaType.MOVIE),
        metadata=TmdbMetadata(tmdb_id=603, title="The Matrix", year=1999),
    )
    dest = build_destination(mf, config, Path("/library"))
    assert dest == Path("/library/Movies/The.Matrix.(1999)/The.Matrix.(1999).mkv")


def test_tv_destination_with_episode_title():
    config = Config()
    mf = MediaFile(
        source=Path("/media/breaking.bad.s01e01.mp4"),
        size_bytes=1000,
        parsed=ParsedInfo(
            title="Breaking Bad", media_type=MediaType.TV, season=1, episode=1
        ),
        metadata=TmdbMetadata(
            tmdb_id=1396, title="Breaking Bad", episode_title="Pilot"
        ),
    )
    dest = build_destination(mf, config, Path("/library"))
    assert dest == Path(
        "/library/TV.Shows/Breaking.Bad/Season.01/Breaking.Bad.S01E01.Pilot.mp4"
    )


def test_tv_destination_without_episode_title():
    config = Config()
    mf = MediaFile(
        source=Path("/media/show.s02e03.mkv"),
        size_bytes=1000,
        parsed=ParsedInfo(title="Show", media_type=MediaType.TV, season=2, episode=3),
        metadata=None,
    )
    dest = build_destination(mf, config, Path("/library"))
    assert dest == Path("/library/TV.Shows/Show/Season.02/Show.S02E03.mkv")


def _matrix(source: Path, content: str) -> MediaFile:
    source.write_text(content)
    return MediaFile(
        source=source,
        size_bytes=len(content),
        parsed=ParsedInfo(title="The Matrix", year=1999, media_type=MediaType.MOVIE),
    )


def _contents(base: Path) -> list[str]:
    return sorted(f.read_text() for f in base.rglob("*.mkv"))


def test_repeated_runs_keep_every_copy(tmp_path):
    for i in range(1, 5):
        mf = _matrix(tmp_path / f"incoming{i}.mkv", f"copy {i}")
        execute_renames(plan_renames([mf], Config(), tmp_path), dry_run=False)
    assert _contents(tmp_path) == ["copy 1", "copy 2", "copy 3", "copy 4"]


def test_single_run_keeps_every_copy(tmp_path):
    files = [_matrix(tmp_path / f"incoming{i}.mkv", f"copy {i}") for i in range(1, 5)]
    execute_renames(plan_renames(files, Config(), tmp_path), dry_run=False)
    assert _contents(tmp_path) == ["copy 1", "copy 2", "copy 3", "copy 4"]


def test_replanning_organized_files_is_a_no_op(tmp_path):
    files = [_matrix(tmp_path / f"incoming{i}.mkv", f"copy {i}") for i in range(1, 4)]
    for action in execute_renames(plan_renames(files, Config(), tmp_path), dry_run=False):
        action.media_file.source = action.destination
    assert plan_renames(files, Config(), tmp_path) == []


def test_execute_refuses_to_overwrite(tmp_path):
    mf = _matrix(tmp_path / "new.mkv", "new")
    dest = tmp_path / "existing.mkv"
    dest.write_text("existing")
    action = RenameAction(source=mf.source, destination=dest, media_file=mf)
    assert execute_renames([action], dry_run=False) == []
    assert _contents(tmp_path) == ["existing", "new"]


def test_case_only_rename_is_allowed(tmp_path):
    mf = _matrix(tmp_path / "the.matrix.mkv", "movie")
    dest = tmp_path / "The.Matrix.mkv"
    action = RenameAction(source=mf.source, destination=dest, media_file=mf)
    assert execute_renames([action], dry_run=False) == [action]
    assert [f.name for f in tmp_path.iterdir()] == ["The.Matrix.mkv"]
