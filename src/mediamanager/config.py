"""Configuration management loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

MEDIA_EXTENSIONS = (
    ".mkv", ".mp4", ".avi", ".mov", ".wmv", ".flv", ".m4v", ".ts", ".webm",
    ".mpg", ".mpeg", ".m2ts", ".mts", ".vob", ".ogv", ".3gp", ".3g2",
    ".divx", ".xvid", ".asf", ".rm", ".rmvb", ".f4v", ".wtv", ".dvr-ms",
    ".mxf", ".dv", ".ogm", ".tp", ".trp",
)


@dataclass
class Config:
    tmdb_api_key: str = ""
    media_extensions: tuple[str, ...] = MEDIA_EXTENSIONS
    movie_pattern: str = "{title}.({year})"
    tv_pattern: str = "{show}.S{season:02d}E{episode:02d}.{episode_title}"
    movies_root: str = "Movies"
    tv_root: str = "TV.Shows"
    dry_run: bool = True
    hash_chunk_size: int = 8 * 1024 * 1024  # 8MB


_ENV_FILE = Path(__file__).parents[2] / ".env"


def _read_env_file(path: Path) -> dict[str, str]:
    """KEY=value lines of a .env file; empty if there is none."""
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return {}
    pairs = (line.split("=", 1) for line in lines if "=" in line and not line.startswith("#"))
    return {key.strip(): value.strip().strip("\"'") for key, value in pairs}


def load_config() -> Config:
    """Load configuration from the environment, then from the project's .env file."""
    key = os.environ.get("TMDB_API_KEY") or _read_env_file(_ENV_FILE).get("TMDB_API_KEY", "")
    return Config(
        tmdb_api_key="" if key == "your_tmdb_api_key_here" else key,
    )
