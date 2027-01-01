"""Choices made on the Settings page, kept between restarts."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from mediamanager.models import MediaType

SETTINGS_FILE = Path.home() / ".mediamanager" / "settings.json"


@dataclass
class Settings:
    movies_dir: str = ""
    tv_dir: str = ""
    copy_after: bool = False  # Copy to these folders after organizing
    purge_dir: str = ""  # Where Move puts originals once they are in the library

    def folder_for(self, media_type: MediaType) -> str:
        return {MediaType.MOVIE: self.movies_dir, MediaType.TV: self.tv_dir}.get(media_type, "")

    def problem(self) -> str | None:
        """Why copying is not possible now, or None."""
        folders = [f for f in (self.movies_dir, self.tv_dir) if f]
        if not folders:
            return "Choose where to copy movies or TV shows in Settings first."
        for folder in [*folders, *([self.purge_dir] if self.purge_dir else [])]:
            # Never created here: a missing folder usually means its drive is not connected
            if not Path(folder).is_absolute() or not Path(folder).is_dir():
                return f"{folder} is not there. Is its drive connected?"
        return None


def load_settings(path: Path = SETTINGS_FILE) -> Settings:
    try:
        data = json.loads(path.read_text())
        return Settings(
            str(data.get("movies_dir", "")), str(data.get("tv_dir", "")),
            data.get("copy_after") is True, str(data.get("purge_dir", "")),
        )
    except (OSError, ValueError, AttributeError):
        return Settings()


def save_settings(settings: Settings, path: Path = SETTINGS_FILE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(asdict(settings), indent=2))
    tmp.replace(path)
