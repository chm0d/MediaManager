"""Shared test fixtures."""

from pathlib import Path

import pytest

from mediamanager.config import Config


@pytest.fixture
def config():
    return Config(tmdb_api_key="test_key")


@pytest.fixture
def tmp_media(tmp_path):
    """Create a temporary directory with sample media files."""
    files = {
        "The.Matrix.1999.1080p.BluRay.x264.mkv": 1024 * 1024 * 700,
        "breaking.bad.s01e01.720p.hdtv.mp4": 1024 * 1024 * 350,
        "Inception (2010) [1080p].mp4": 1024 * 1024 * 800,
        "game.of.thrones.s08e06.the.iron.throne.mkv": 1024 * 1024 * 500,
    }
    for name, size in files.items():
        f = tmp_path / name
        f.write_bytes(b"\x00" * min(size, 1024))  # Small files for testing
    return tmp_path
