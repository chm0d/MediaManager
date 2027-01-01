"""Filesystem scanning and pipeline orchestration."""

from __future__ import annotations

import asyncio
import os
import re
from pathlib import Path

from mediamanager.config import Config
from mediamanager.models import MediaFile
from mediamanager.parser import parse_filename
from mediamanager.tmdb import MetadataCache, TmdbClient, TmdbError

# Clips that belong to a movie or show but are not one
_EXTRA_FOLDERS = {
    "sample", "samples", "trailer", "trailers", "extras", "featurettes", "behind the scenes",
    "deleted scenes",
}
# Folders SABnzbd is still extracting to, or could not finish
_UNFINISHED = ("_unpack_", "_failed_")
_SAMPLE = re.compile(r"(^|[\W_])sample([\W_]|$)", re.IGNORECASE)
_TRAILER = re.compile(r"[-._ ]trailer$", re.IGNORECASE)
_SAMPLE_MAX_BYTES = 300 * 1024 * 1024


def is_sample(path: Path, size: int) -> bool:
    """Whether a video is a short sample of another one."""
    return size < _SAMPLE_MAX_BYTES and bool(
        _SAMPLE.search(path.stem) or path.parent.name.lower() in ("sample", "samples")
    )


def discover_media_files(path: Path, config: Config) -> list[tuple[Path, int]]:
    """Walk directory and return media files with their sizes, in name order.

    Hidden files, samples, trailers, extras and unfinished downloads are left out. Raises OSError if
    the directory itself cannot be read.
    """
    os.scandir(path).close()
    files = []
    for folder, subfolders, names in os.walk(path):
        subfolders[:] = sorted(
            d for d in subfolders
            if not d.startswith(".") and not d.lower().startswith(_UNFINISHED)
            and d.lower().replace(".", " ") not in _EXTRA_FOLDERS
        )
        for name in sorted(names):
            stem, suffix = os.path.splitext(name)
            if name.startswith(".") or suffix.lower() not in config.media_extensions:
                continue
            file_path = Path(folder, name)
            try:
                if not file_path.is_file():
                    continue
                size = file_path.stat().st_size
            except OSError:
                continue
            if _TRAILER.search(stem) or is_sample(file_path, size):
                continue
            files.append((file_path, size))
    return files


def _read_files(path: Path, config: Config) -> list[MediaFile]:
    return [
        MediaFile(source=file_path, size_bytes=size, parsed=parse_filename(file_path))
        for file_path, size in discover_media_files(path, config)
    ]


async def scan_directory(
    path: Path, config: Config, problems: list[str] | None = None
) -> list[MediaFile]:
    """Walk directory, parse filenames, fetch metadata.

    Messages about failed lookups are added to problems, if given.
    """
    # In a thread, so the dashboard keeps responding
    media_files = await asyncio.to_thread(_read_files, path, config)
    if not config.tmdb_api_key:
        return media_files

    client = TmdbClient(config.tmdb_api_key, disk_cache=MetadataCache())
    try:
        results = await asyncio.gather(
            *(client.resolve(mf.parsed) for mf in media_files), return_exceptions=True
        )
    finally:
        await client.close()

    errors = []
    for mf, result in zip(media_files, results):
        if isinstance(result, TmdbError):
            errors.append(result)
        elif isinstance(result, BaseException):
            raise result
        else:
            mf.metadata = result
    if errors and problems is not None:
        problems.append(f"{len(errors)} videos could not be looked up on TMDb: {errors[0]}")
    return media_files
