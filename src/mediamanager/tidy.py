"""Put away the folders that are left behind when their videos have moved."""

from __future__ import annotations

import os
from collections.abc import Iterable
from pathlib import Path

from mediamanager.config import MEDIA_EXTENSIONS
from mediamanager.scanner import is_sample

# What release folders hold besides the video. Anything else, such as subtitles,
# archives or unfinished downloads, keeps a folder where it is.
_LEFTOVERS = {".nfo", ".sfv", ".txt", ".jpg", ".jpeg", ".png", ".url"}


def _is_leftover(folder: Path) -> bool:
    for parent, _, names in os.walk(folder):
        for name in names:
            path = Path(parent, name)
            suffix = path.suffix.lower()
            if name == ".DS_Store" or name.startswith("._") or suffix in _LEFTOVERS:
                continue
            if suffix in MEDIA_EXTENSIONS and is_sample(path, path.lstat().st_size):
                continue
            return False
    return True


def put_away_leftovers(
    moved_from: Iterable[Path], base: Path, keep: set[Path], purge: Path
) -> tuple[int, list[str]]:
    """Move leftover folders to purge/delete. Returns how many, and any problems.

    Only folders below base that files in moved_from came from are looked at,
    never those in keep. Nothing is deleted or replaced.
    """
    count, problems = 0, []
    folders = {
        folder
        for source in moved_from if source.is_relative_to(base)
        for folder in source.parents
        if folder != base and folder.is_relative_to(base) and folder not in keep
    }
    # Outermost first, so a folder goes as a whole when all of it is left over
    for folder in sorted(folders, key=lambda f: (len(f.parts), f)):
        try:
            if not folder.is_dir() or folder.is_symlink():
                continue
            if purge.resolve().is_relative_to(folder.resolve()) or not _is_leftover(folder):
                continue
            if purge.stat().st_dev != folder.stat().st_dev:
                problems.append(f"{purge} is on another drive, so leftover folders stay")
                break
            place = purge / "delete" / folder.name
            place.parent.mkdir(exist_ok=True)
            number = 2
            while os.path.lexists(place):
                place = place.with_name(f"{folder.name} ({number})")
                number += 1
            folder.rename(place)
            count += 1
        except OSError as e:
            problems.append(f"{folder} could not be put away: {e.strerror}")
    return count, problems
