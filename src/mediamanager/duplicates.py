"""Duplicate detection by content hash and metadata matching."""

from __future__ import annotations

import hashlib
from collections import defaultdict
from collections.abc import Hashable
from pathlib import Path

from mediamanager.models import DuplicateGroup, MediaFile, MediaType


def hash_file(path: Path, chunk_size: int = 8 * 1024 * 1024) -> str:
    """Partial SHA-256: first chunk + last chunk + file size.

    Fast for large media files while still being collision-resistant.
    """
    size = path.stat().st_size
    h = hashlib.sha256()
    h.update(size.to_bytes(8, "big"))

    with open(path, "rb") as f:
        # First chunk
        h.update(f.read(chunk_size))
        # Last chunk (if file is larger than one chunk)
        if size > chunk_size:
            f.seek(-chunk_size, 2)
            h.update(f.read(chunk_size))

    return h.hexdigest()


def _make_group(members: list[MediaFile], reason: str) -> DuplicateGroup:
    """Keep the best copy: highest resolution, then largest file."""
    ranked = sorted(members, key=lambda m: (m.parsed.height, m.size_bytes), reverse=True)
    return DuplicateGroup(canonical=ranked[0], duplicates=ranked[1:], match_reason=reason)


def find_duplicates_by_hash(
    files: list[MediaFile], chunk_size: int = 8 * 1024 * 1024
) -> list[DuplicateGroup]:
    """Group files by content hash."""
    # Identical files have identical sizes, so most files never need to be read
    by_size: dict[int, list[MediaFile]] = defaultdict(list)
    for mf in files:
        by_size[mf.size_bytes].append(mf)

    hash_groups: dict[str, list[MediaFile]] = defaultdict(list)
    for same_size in by_size.values():
        if len(same_size) < 2:
            continue
        for mf in same_size:
            try:
                hash_groups[hash_file(mf.source, chunk_size)].append(mf)
            except OSError:
                continue
    return [_make_group(m, "content_hash") for m in hash_groups.values() if len(m) > 1]


def _identity(mf: MediaFile) -> Hashable | None:
    """What the file is, or None if that is too uncertain to compare."""
    parsed = mf.parsed
    kind = parsed.media_type
    work = mf.metadata.tmdb_id if mf.metadata else mf.title.casefold()
    if kind == MediaType.TV:
        if parsed.episode is None and not parsed.date:
            return None
        year = None if mf.metadata else parsed.year
        return kind, work, year, parsed.episode_code
    if mf.metadata:
        return kind, work, parsed.disc
    # Different movies share titles, so without TMDb the year must be known
    if kind == MediaType.MOVIE and parsed.year:
        return kind, work, parsed.year, parsed.disc
    return None


def find_duplicates_by_metadata(files: list[MediaFile]) -> list[DuplicateGroup]:
    """Group files that are the same movie or episode."""
    groups: dict[Hashable, list[MediaFile]] = defaultdict(list)
    for mf in files:
        identity = _identity(mf)
        if identity is not None:
            groups[identity].append(mf)
    return [_make_group(m, "metadata_match") for m in groups.values() if len(m) > 1]


def find_all_duplicates(
    files: list[MediaFile], chunk_size: int = 8 * 1024 * 1024
) -> list[DuplicateGroup]:
    """Find duplicates using both hash and metadata strategies.

    Groups that share a file are joined, so each file is listed once. A group
    is only called identical when all of its files are.
    """
    groups: list[tuple[dict[Path, MediaFile], str]] = []
    for g in find_duplicates_by_hash(files, chunk_size) + find_duplicates_by_metadata(files):
        members = {m.source: m for m in [g.canonical, *g.duplicates]}
        reason = g.match_reason
        separate = []
        for other, other_reason in groups:
            if members.keys().isdisjoint(other):
                separate.append((other, other_reason))
                continue
            if members.keys() <= other.keys():
                reason = other_reason
            elif not other.keys() <= members.keys() or reason != other_reason:
                reason = "metadata_match"
            members = {**other, **members}
        groups = [*separate, (members, reason)]
    return [_make_group(list(members.values()), reason) for members, reason in groups]
