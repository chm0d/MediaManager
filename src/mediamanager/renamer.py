"""Path construction and file rename/move logic."""

from __future__ import annotations

import os
import re
from pathlib import Path

from mediamanager.config import Config
from mediamanager.models import MediaFile, MediaType, RenameAction


def _sanitize(name: str) -> str:
    """Remove filesystem-unsafe characters and replace spaces with dots."""
    name = re.sub(r"[/\\]", " ", name)  # Face/Off becomes Face.Off
    name = re.sub(r'[<>:"|?*\x00-\x1f]', "", name)
    name = ".".join(name.split())
    return re.sub(r"\.{2,}", ".", name).strip(".")


def build_destination(media_file: MediaFile, config: Config, base_path: Path) -> Path:
    """Construct the target path based on media type and naming pattern."""
    parsed = media_file.parsed
    ext = media_file.extension
    title = _sanitize(media_file.title) or "Untitled"

    if parsed.media_type == MediaType.MOVIE:
        name = f"{title}.({media_file.year or 'Unknown'})"
        disc = f".cd{parsed.disc}" if parsed.disc else ""
        return base_path / config.movies_root / name / f"{name}{disc}{ext}"

    if parsed.media_type == MediaType.TV:
        season = 1 if parsed.season is None else parsed.season
        parts = [title, parsed.episode_code or "S01E00", _sanitize(media_file.episode_title or "")]
        file_name = ".".join(p for p in parts if p) + ext
        return base_path / config.tv_root / title / f"Season.{season:02d}" / file_name

    # Unknown type: put in an Unsorted folder
    return base_path / "Unsorted" / f"{title}{ext}"


def _is_occupied(destination: Path, source: Path) -> bool:
    """Whether a different file already exists at destination."""
    if not os.path.lexists(destination):
        return False
    try:
        # Same file means a no-op or a case-only rename on a case-insensitive filesystem
        return not destination.samefile(source)
    except OSError:
        return True


def plan_renames(
    media_files: list[MediaFile], config: Config, base_path: Path, in_place: bool = False
) -> list[RenameAction]:
    """Generate rename actions for all files. No filesystem changes.

    With in_place, files get their clean name but stay in their current folder.
    """
    actions = []
    seen_destinations: set[Path] = set()

    for mf in media_files:
        dest = build_destination(mf, config, base_path)
        if in_place:
            dest = mf.source.with_name(dest.name)

        # Handle collisions by appending the first free number
        original = dest
        count = 2
        while dest in seen_destinations or _is_occupied(dest, mf.source):
            dest = original.with_name(f"{original.stem} ({count}){original.suffix}")
            count += 1

        seen_destinations.add(dest)

        # Skip if source and destination are the same
        if mf.source.resolve() == dest.resolve():
            continue

        actions.append(RenameAction(source=mf.source, destination=dest, media_file=mf))

    return actions


def execute_renames(actions: list[RenameAction], dry_run: bool = True) -> list[RenameAction]:
    """Execute planned renames. Returns list of completed actions."""
    completed = []

    for action in actions:
        if dry_run:
            completed.append(action)
            continue

        if _is_occupied(action.destination, action.source):
            print(f"  Skipped {action.source}: {action.destination} already exists")
            continue

        try:
            action.destination.parent.mkdir(parents=True, exist_ok=True)
            action.source.rename(action.destination)
            completed.append(action)
        except OSError as e:
            # Log but continue with remaining files
            print(f"  Error moving {action.source}: {e}")

    return completed
