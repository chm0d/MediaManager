"""Tests for the Settings page and copying to the library."""

import shutil
import time
from collections import namedtuple

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from mediamanager import copier
from mediamanager.config import Config
from mediamanager.copier import CopyJob, run_copy
from mediamanager.dashboard.app import create_app
from mediamanager.dashboard.serializers import copy_job_to_dict, format_time_left


@pytest.fixture
def library(tmp_path):
    for name in ("films", "series", "in"):
        (tmp_path / name).mkdir()
    return tmp_path


@pytest.fixture
def client(library):
    # As a context, so background copies keep running between requests
    with TestClient(create_app(Config(), library / "s" / "settings.json")) as c:
        yield c


def save(client, library, **changes):
    body = {"movies_dir": str(library / "films"), "tv_dir": str(library / "series"),
            "copy_after": True, **changes}
    return client.post("/api/settings", json=body)


def wait(client):
    for _ in range(200):
        status = client.get("/api/copy").json()
        if not status["running"]:
            return status
        time.sleep(0.01)
    raise AssertionError("copy did not finish")


def tree(folder):
    return {str(p.relative_to(folder)): p.read_text() for p in folder.rglob("*") if p.is_file()}


def test_organize_then_copy_whole_folders(client, library):
    (library / "in/Heat.1995.mkv").write_text("heat")
    (library / "in/Show.S01E02.mkv").write_text("two")
    season = library / "in/TV.Shows/Show/Season.01"
    season.mkdir(parents=True)
    (season / "Show.S01E01.mkv").write_text("one")  # Already organized, same show
    (season / "Show.S01E01.srt").write_text("subtitle")
    (season / ".DS_Store").write_text("junk")
    assert save(client, library).status_code == 200
    client.post("/api/scan", json={"path": str(library / "in")})
    result = client.post("/api/organize", json={"dry_run": False, "copy": True}).json()
    assert result["copying"] == 2
    assert wait(client)["problems"] == []
    assert tree(library / "films") == {"Heat.(1995)/Heat.(1995).mkv": "heat"}
    assert tree(library / "series") == {
        "Show/Season.01/Show.S01E01.mkv": "one", "Show/Season.01/Show.S01E01.srt": "subtitle",
        "Show/Season.01/Show.S01E02.mkv": "two",
    }
    assert (library / "in/Movies/Heat.(1995)/Heat.(1995).mkv").exists()  # A copy, not a move

    # Copying again: nothing to do, and a different file is left alone
    (library / "films/Heat.(1995)/Heat.(1995).mkv").write_text("another version")
    assert client.post("/api/copy", json={}).json() == {"copying": 2}
    status = wait(client)
    assert "3 already there" in status["summary"] and len(status["problems"]) == 1
    assert tree(library / "films") == {"Heat.(1995)/Heat.(1995).mkv": "another version"}


def test_no_copy_unless_asked_and_only_for_chosen_kinds(client, library):
    (library / "in/Heat.1995.mkv").write_text("heat")
    save(client, library, tv_dir="")
    client.post("/api/scan", json={"path": str(library / "in")})
    client.post("/api/organize", json={"dry_run": True, "copy": True})
    client.post("/api/organize", json={"dry_run": False})
    assert client.get("/api/copy").json()["summary"] == ""
    assert tree(library / "films") == {}


def test_missing_drive_stops_before_anything_moves(client, library):
    (library / "in/Heat.1995.mkv").write_text("heat")
    save(client, library)
    client.post("/api/scan", json={"path": str(library / "in")})
    shutil.rmtree(library / "films")
    assert client.post("/api/organize", json={"dry_run": False, "copy": True}).status_code == 400
    assert (library / "in/Heat.1995.mkv").exists() and not (library / "films").exists()


def test_settings_are_checked_and_kept(client, library):
    assert save(client, library, movies_dir="/no/such/folder").status_code == 400
    assert save(client, library, movies_dir="", tv_dir="").status_code == 400  # Copy to where?
    assert save(client, library).status_code == 200
    again = create_app(Config(), library / "s" / "settings.json")
    assert again.state.settings.movies_dir == str(library / "films")
    assert again.state.settings.copy_after is True


def test_other_websites_cannot_post(client):
    response = client.post("/api/settings", content="{}", headers={"Content-Type": "text/plain"})
    assert response.status_code == 415


def test_cancel_and_full_disk_leave_no_partial_files(library, monkeypatch):
    movie = library / "in/Heat.(1995)"
    movie.mkdir()
    (movie / "Heat.mkv").write_text("heat")
    job = CopyJob([(movie, library / "films")])
    real_open = open

    def cancel_on_read(path, mode):
        job.cancel()
        return real_open(path, mode)

    monkeypatch.setattr(copier, "open", cancel_on_read, raising=False)
    run_copy(job)
    assert (job.running, job.copied, tree(library / "films")) == (False, 0, {})

    monkeypatch.undo()
    usage = namedtuple("usage", "free")
    monkeypatch.setattr(copier.shutil, "disk_usage", lambda p: usage(1))
    job = CopyJob([(movie, library / "films")])
    run_copy(job)
    assert "Not enough space" in job.problems[0] and tree(library / "films") == {}


def test_library_that_is_the_organized_folder_is_left_alone(library):
    movie = library / "films/Heat.(1995)"
    movie.mkdir()
    (movie / "Heat.mkv").write_text("heat")
    job = CopyJob([(movie, library / "films")])
    run_copy(job)
    assert job.problems == [] and tree(library / "films") == {"Heat.(1995)/Heat.mkv": "heat"}


@pytest.fixture
def other_drive(monkeypatch):
    """tmp_path is on one drive; pretend the library is on another."""
    real = copier._list_files
    monkeypatch.setattr(copier, "_list_files", lambda job: [
        t._replace(how="copy") for t in real(job)
    ])


def organize_and_move(client, library):
    (library / "in/Heat.1995.mkv").write_text("heat")
    save(client, library, copy_after=False)
    client.post("/api/scan", json={"path": str(library / "in")})
    client.post("/api/organize", json={"dry_run": False, "move": True})
    return wait(client)


def test_move_to_another_drive_keeps_the_originals(client, library, other_drive):
    assert organize_and_move(client, library)["summary"] == "1 file copied"
    assert tree(library / "films") == {"Heat.(1995)/Heat.(1995).mkv": "heat"}
    assert tree(library / "in") == {"Movies/Heat.(1995)/Heat.(1995).mkv": "heat"}


def test_move_on_the_same_drive(client, library):
    assert organize_and_move(client, library)["summary"] == "1 file moved"
    assert tree(library / "films") == {"Heat.(1995)/Heat.(1995).mkv": "heat"}
    assert str(library / "films") in client.get("/").text  # The library page follows


@pytest.mark.parametrize("move", [True, False])
def test_no_file_is_lost_when_the_library_has_some_already(library, move):
    folder = library / "in/Movies/Heat.(1995)"
    there = library / "films/Heat.(1995)"
    folder.mkdir(parents=True)
    there.mkdir()
    for name, old, new in [("same.mkv", "abc", "abc"), ("longer.mkv", "abc", "abcd")]:
        (folder / name).write_text(old)
        (there / name).write_text(new)
    (folder / ".DS_Store").write_text("x")
    before = tree(folder), tree(there)
    job = CopyJob([(folder, library / "films")], move=move)
    run_copy(job)
    assert (tree(folder), tree(there)) == before
    assert len(job.problems) == 1 and job.already_there == 1


def test_speed_and_time_left(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(copier.time, "monotonic", lambda: now[0])
    job = CopyJob([], total_bytes=1000 * 2**20)
    job.advance(0)
    assert copy_job_to_dict(job)["speed"] == ""  # Too early to tell
    for _ in range(4):
        now[0] += 1
        job.advance(50 * 2**20)
    status = copy_job_to_dict(job)
    assert (status["percent"], status["speed"]) == (20, "50.0 MB/s")
    assert status["time_left"] == "less than a minute left" and job.seconds_left == 16
    assert format_time_left(150) == "2 min left" and format_time_left(5400) == "1 h 30 min left"


@pytest.mark.parametrize("move", [True, False])
def test_same_video_under_another_name_is_not_added_again(library, monkeypatch, move):
    monkeypatch.setattr(copier, "_VIDEO_MIN_BYTES", 3)
    folder = library / "in/Movies/Dune.Part.Three.(2026)"
    folder.mkdir(parents=True)
    (folder / "Dune.Part.Three.(2026).mkv").write_text("dune")
    (library / "films/Dune.(2026)").mkdir()
    (library / "films/Dune.(2026)/Dune.(2026).mkv").write_text("dune")
    (library / "films/Dune.(2026)/other.mkv").write_text("dust")  # Same size, another video
    before = tree(library / "films")
    job = CopyJob([(folder, library / "films")], move=move)
    run_copy(job)
    assert tree(library / "films") == before and job.problems == []
    assert tree(folder) == {"Dune.Part.Three.(2026).mkv": "dune"}


@pytest.fixture
def copied(library):
    """A show with a copied, a damaged and an uncopied episode, and a copied movie."""
    show, movie = library / "in/TV.Shows/Show", library / "in/Movies/Heat.(1995)"
    for folder in (show, movie, library / "series/Show", library / "films/Heat.(1995)",
                   library / "purge"):
        folder.mkdir(parents=True)
    for name, data in {"E1.mkv": "one", "E2.mkv": "two", "E3.mkv": "three"}.items():
        (show / name).write_text(data)
    (library / "series/Show/E1.mkv").write_text("one")
    (library / "series/Show/E2.mkv").write_text("tw0")
    (movie / "Heat.mkv").write_text("heat")
    (library / "films/Heat.(1995)/Heat.mkv").write_text("heat")
    return [(movie, library / "films"), (show, library / "series")]


def test_move_puts_checked_originals_in_purge(library, copied, other_drive):
    run_copy(job := CopyJob(copied, move=True, purge=library / "purge"))
    assert tree(library / "purge") == {
        "Heat.(1995)/Heat.mkv": "heat", "Show/E1.mkv": "one",
        "Show/E3.mkv": "three",
    }
    assert tree(library / "in") == {"TV.Shows/Show/E2.mkv": "two"}  # Its copy is damaged
    assert not (library / "in/Movies/Heat.(1995)").exists()
    assert len(job.problems) == 1 and "3 originals put in purge" in job.summary()


def test_purge_replaces_nothing_and_copy_does_not_use_it(library, copied, other_drive):
    before = tree(library / "in")
    run_copy(CopyJob(copied, purge=library / "purge"))
    assert tree(library / "in") == before and tree(library / "purge") == {}
    taken = library / "purge/Heat.(1995)/Heat.mkv"
    taken.parent.mkdir(parents=True)
    taken.write_text("older")
    run_copy(CopyJob(copied, move=True, purge=library / "purge"))
    assert taken.read_text() == "older"
    assert (library / "in/Movies/Heat.(1995)/Heat.mkv").read_text() == "heat"


def test_organize_puts_leftover_folders_in_purge_delete(client, library):
    files = {
        "Heat.1995/Heat.1995.mkv": "heat", "Heat.1995/info.nfo": "n",
        "Heat.1995/Sample/clip.mkv": "s", "Heat.1995/.DS_Store": "d",
        "Alien.1979/Alien.1979.mkv": "alien", "Alien.1979/Alien.srt": "subtitle",
        "Show.S01/E1/Show.S01E01.mkv": "1", "Show.S01/E1/a.sfv": "x",
        "Show.S01/E2/Show.S01E02.part2.rar": "still downloading",
        "Unrelated/notes.txt": "mine", "loose.2001.mkv": "loose",
    }
    for name, data in files.items():
        path = library / "in" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data)
    (library / "purge/delete/Heat.1995").mkdir(parents=True)  # From an earlier time
    save(client, library, copy_after=False, purge_dir=str(library / "purge"))
    client.post("/api/scan", json={"path": str(library / "in")})
    client.post("/api/organize", json={"dry_run": True})
    assert tree(library / "purge") == {}

    result = client.post("/api/organize", json={"dry_run": False}).json()
    assert (result["completed"], result["tidied"], result["problems"]) == (4, 2, [])
    assert tree(library / "purge/delete") == {
        "Heat.1995 (2)/info.nfo": "n", "Heat.1995 (2)/Sample/clip.mkv": "s",
        "Heat.1995 (2)/.DS_Store": "d", "E1/a.sfv": "x",
    }
    left = tree(library / "in")
    assert {"Alien.1979/Alien.srt", "Show.S01/E2/Show.S01E02.part2.rar",
            "Unrelated/notes.txt"} <= set(left)
    assert sorted({**left, **tree(library / "purge")}.values()) == sorted(files.values())


def test_nothing_is_tidied_without_a_purge_folder(client, library):
    (library / "in/Heat.1995").mkdir()
    (library / "in/Heat.1995/Heat.1995.mkv").write_text("heat")
    save(client, library, copy_after=False)
    client.post("/api/scan", json={"path": str(library / "in")})
    assert client.post("/api/organize", json={"dry_run": False}).json()["tidied"] == 0
    assert (library / "in/Heat.1995").is_dir()
