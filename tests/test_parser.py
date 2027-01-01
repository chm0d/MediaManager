"""Tests for filename parsing."""

from pathlib import Path

from mediamanager.models import MediaType
from mediamanager.parser import parse_filename


def test_parse_movie_with_year():
    parsed = parse_filename(Path("The.Matrix.1999.1080p.BluRay.x264.mkv"))
    assert parsed.title == "The Matrix"
    assert parsed.year == 1999
    assert parsed.media_type == MediaType.MOVIE


def test_parse_tv_episode():
    parsed = parse_filename(Path("breaking.bad.s01e01.720p.hdtv.mp4"))
    assert parsed.title.lower() == "breaking bad"
    assert parsed.season == 1
    assert parsed.episode == 1
    assert parsed.media_type == MediaType.TV


def test_parse_movie_with_brackets():
    parsed = parse_filename(Path("Inception (2010) [1080p].mp4"))
    assert parsed.title == "Inception"
    assert parsed.year == 2010
    assert parsed.media_type == MediaType.MOVIE


def test_parse_tv_with_episode_title():
    parsed = parse_filename(Path("game.of.thrones.s08e06.the.iron.throne.mkv"))
    assert parsed.season == 8
    assert parsed.episode == 6
    assert parsed.media_type == MediaType.TV
