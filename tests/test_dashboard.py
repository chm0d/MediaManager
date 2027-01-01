"""Tests for the web dashboard."""

from pathlib import Path

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from mediamanager.config import Config
from mediamanager.dashboard import thumbs
from mediamanager.dashboard.app import create_app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(thumbs, "CACHE_DIR", tmp_path / "thumbs")
    return TestClient(create_app(Config(), tmp_path / "settings.json"))


@pytest.fixture
def scanned(client, tmp_media):
    assert client.post("/api/scan", json={"path": str(tmp_media)}).status_code == 200
    return client


@pytest.mark.parametrize("url", ["/", "/?type=tv", "/scanner", "/organize", "/duplicates", "/missing", "/activity", "/settings", "/storage"])
def test_pages_render_before_and_after_scan(client, tmp_media, url):
    assert client.get(url).status_code == 200
    client.post("/api/scan", json={"path": str(tmp_media)})
    assert client.get(url).status_code == 200


def test_library_filters_by_type_and_search(scanned):
    movies = scanned.get("/?type=movie").text
    assert "Inception (2010)" in movies and "s01e01" not in movies
    found = scanned.get("/?q=iron throne").text
    assert "iron.throne" in found and "Inception (2010)" not in found


def test_thumbnail_only_for_scanned_files(scanned, tmp_path):
    other = thumbs.thumb_id(Path("/etc/hosts"))
    assert scanned.get(f"/api/thumb/{other}").status_code == 404


def test_library_follows_organized_files(scanned, tmp_media):
    result = scanned.post("/api/organize", json={"dry_run": False}).json()
    assert (result["completed"], result["skipped"]) == (4, 0)
    assert str(tmp_media / "Movies" / "Inception.(2010)") in scanned.get("/").text


def test_second_scan_or_move_is_refused_while_busy(scanned, tmp_media):
    scanned.app.state.app_state.scan_in_progress = True
    assert scanned.post("/api/scan", json={"path": str(tmp_media)}).status_code == 409
    assert scanned.post("/api/organize", json={"dry_run": False}).status_code == 409
    assert scanned.get("/api/stats").json()["total_files"] == 4


def test_thumbnail_lookup_follows_organized_files(scanned):
    scanned.post("/api/organize", json={"dry_run": False})
    state = scanned.app.state.app_state
    assert set(state.thumb_sources.values()) == {mf.source for mf in state.media_files}


def test_dolby_vision_grey_stays_grey():
    from array import array

    from mediamanager.dashboard.dolby import ipt_to_rgb

    # Black, mid and bright, all without colour
    r1, g1, b1, r2, g2, b2, r3, g3, b3 = ipt_to_rgb(
        array("H", [0, 30000, 45000] + [32768] * 6).tobytes()
    )
    assert (r1, g1, b1) == (0, 0, 0)
    assert max(r2, g2, b2) - min(r2, g2, b2) <= 6 and max(r3, g3, b3) - min(r3, g3, b3) <= 6
    assert r1 < r2 < r3


def test_missing_page_lists_numbering_gaps(client, tmp_path):
    for n in (1, 3):
        (tmp_path / f"Some.Show.S01E0{n}.mkv").write_bytes(b"x" * n)
    client.post("/api/scan", json={"path": str(tmp_path)})
    page = client.get("/missing").text
    assert "Some Show" in page and "E02" in page and "E03" not in page
