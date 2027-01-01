"""Copy or move organized movie and show folders to their library folders.

No video is ever deleted. After moving to another drive, the originals go to the
purge folder if there is one, and stay in place otherwise.
"""

from __future__ import annotations

import errno
import os
import shutil
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

from mediamanager.config import Config
from mediamanager.duplicates import hash_file
from mediamanager.models import MediaFile, MediaType
from mediamanager.settings import Settings
from mediamanager.tidy import put_away_leftovers

_CHUNK = 8 * 1024 * 1024
_VIDEO_MIN_BYTES = 50 * 1024 * 1024  # Smaller files are not looked for under other names
# Data is written out this often, so the speed shown is that of the drive, not of memory
_FLUSH_EVERY = 256 * 1024 * 1024


class _Transfer(NamedTuple):
    source: Path
    target: Path
    size: int
    how: str  # "copy" or "rename" (move on the same drive)


@dataclass
class CopyJob:
    """Folders to copy, and how far along that is."""

    folders: list[tuple[Path, Path]]  # (folder, library folder it goes into)
    move: bool = False  # On the same drive, move instead of copying
    purge: Path | None = None  # With move: where originals go once they are in the library
    running: bool = True
    cancelled: bool = False
    total_bytes: int = 0
    done_bytes: int = 0
    current: str = ""
    copied: int = 0
    already_there: int = 0
    tidied: int = 0  # Leftover folders put in purge/delete
    problems: list[str] = field(default_factory=list)
    moved: list[tuple[Path, Path]] = field(default_factory=list)
    in_library: list[tuple[Path, Path]] = field(default_factory=list)  # (original, its copy)
    purged: list[tuple[Path, Path]] = field(default_factory=list)
    _samples: deque = field(default_factory=lambda: deque(maxlen=20), repr=False)

    def advance(self, size: int) -> None:
        """Count bytes as done, and note the time for the speed."""
        self.done_bytes += size
        now = time.monotonic()
        if not self._samples or now - self._samples[-1][0] >= 0.5:
            self._samples.append((now, self.done_bytes))

    @property
    def speed(self) -> float:
        """Bytes per second over the last ten seconds or so; 0 if not known yet."""
        if not self.running or not self._samples:
            return 0.0
        since, done = self._samples[0]
        elapsed = time.monotonic() - since
        return max(self.done_bytes - done, 0) / elapsed if elapsed >= 1 else 0.0

    @property
    def seconds_left(self) -> float | None:
        speed = self.speed
        return (self.total_bytes - self.done_bytes) / speed if speed else None

    def cancel(self) -> None:
        self.cancelled = True

    @property
    def percent(self) -> int:
        return int(100 * self.done_bytes / self.total_bytes) if self.total_bytes else 0

    def summary(self) -> str:
        if self.running:
            return f"Copying {self.current}" if self.current else "Preparing"
        copied = self.copied - len(self.moved)
        counts = ((len(self.moved), "moved"), (copied, "copied"))
        parts = [f"{n} file{'' if n == 1 else 's'} {done}" for n, done in counts if n]
        parts = parts or ["Nothing new to copy"]
        if self.purged:
            count = len(self.purged)
            parts.append(f"{count} original{'' if count == 1 else 's'} put in {self.purge.name}")
        if self.already_there:
            parts.append(f"{self.already_there} already there")
        if self.problems:
            parts.append(f"{len(self.problems)} problem{'' if len(self.problems) == 1 else 's'}")
        return ("Cancelled: " if self.cancelled else "") + ", ".join(parts)


def organized_folders(
    files: list[MediaFile], base: Path, config: Config, settings: Settings
) -> list[tuple[Path, Path]]:
    """The whole movie or show folder of each organized file, with where it goes."""
    roots = {MediaType.MOVIE: config.movies_root, MediaType.TV: config.tv_root}
    found: dict[Path, Path] = {}
    for mf in files:
        kind = mf.parsed.media_type
        target = settings.folder_for(kind)
        if not target or not mf.source.is_relative_to(base):
            continue
        parts = mf.source.relative_to(base).parts
        if len(parts) >= 3 and parts[0] == roots[kind]:
            found[base / parts[0] / parts[1]] = Path(target)
    return sorted(found.items())


def _sizes_in(library: Path) -> dict[int, list[Path]]:
    """Large files in the library by size, to recognise videos under another name."""
    found: dict[int, list[Path]] = defaultdict(list)
    for parent, subfolders, names in os.walk(library):
        subfolders[:] = [d for d in subfolders if not d.startswith(".")]
        for name in names:
            path = Path(parent, name)
            try:
                size = path.stat().st_size
            except OSError:
                continue
            if size >= _VIDEO_MIN_BYTES and not name.startswith("."):
                found[size].append(path)
    return found


def _other_name(source: Path, size: int, by_size: dict[int, list[Path]]) -> Path | None:
    """The same video elsewhere in the library, if there is one."""
    for path in by_size.get(size, []):
        if path.suffix.lower() == source.suffix.lower() and not path.samefile(source):
            if hash_file(path) == hash_file(source):
                return path
    return None


def _list_files(job: CopyJob) -> list[_Transfer]:
    """What has to be done for each file. Existing files are never replaced."""
    todo = []
    sizes = {library: _sizes_in(library) for library in {lib for _, lib in job.folders}}
    for folder, library in job.folders:
        target = library / folder.name
        source_path, target_path = folder.resolve(), target.resolve()
        if target_path == source_path:
            continue  # The library is where the files were organized
        if target_path.is_relative_to(source_path):
            job.problems.append(f"{library} is inside {folder}, so that was left alone")
            continue
        same_drive = folder.stat().st_dev == library.stat().st_dev
        for parent, subfolders, names in os.walk(folder):
            subfolders[:] = sorted(d for d in subfolders if not d.startswith("."))
            for name in sorted(names):
                source = Path(parent, name)
                if name.startswith(".") or source.is_symlink():
                    continue
                size = source.stat().st_size
                copy = target / source.relative_to(folder)
                if not os.path.lexists(copy):
                    copy = _other_name(source, size, sizes[library]) or copy
                if not os.path.lexists(copy):
                    how = "rename" if job.move and same_drive else "copy"
                    todo.append(_Transfer(source, copy, size, how))
                elif copy.is_file() and copy.stat().st_size == size:
                    job.already_there += 1
                    job.in_library.append((source, copy))
                else:
                    job.problems.append(_different(copy))
    return todo


def _different(copy: Path) -> str:
    return f"A different {copy} exists, so it was not replaced"


def _library_of(job: CopyJob, target: Path) -> Path:
    return next(library for _, library in job.folders if target.is_relative_to(library))


def _check_space(job: CopyJob, todo: list[_Transfer]) -> bool:
    needed: dict[int, int] = defaultdict(int)
    library_on: dict[int, Path] = {}
    for item in todo:
        if item.how == "copy":
            library = _library_of(job, item.target)
            device = library.stat().st_dev
            needed[device] += item.size
            library_on[device] = library
    enough = True
    for device, size in needed.items():
        free = shutil.disk_usage(library_on[device]).free
        if size > free:
            job.problems.append(
                f"Not enough space in {library_on[device]}: {size / 1e9:.1f} GB needed, "
                f"{free / 1e9:.1f} GB free. Nothing was {'moved' if job.move else 'copied'}"
            )
            enough = False
    return enough


def _copy_file(job: CopyJob, source: Path, copy: Path) -> bool:
    """Copy under a hidden name first, so a partial file never looks finished."""
    copy.parent.mkdir(parents=True, exist_ok=True)
    partial = copy.with_name(f".{copy.name}.part")
    try:
        with open(source, "rb") as reader, open(partial, "wb") as writer:
            expected = os.fstat(reader.fileno()).st_size
            unwritten = 0
            while chunk := reader.read(_CHUNK):
                if job.cancelled:
                    return False
                writer.write(chunk)
                unwritten += len(chunk)
                if unwritten >= _FLUSH_EVERY:
                    writer.flush()
                    os.fsync(writer.fileno())
                    unwritten = 0
                job.advance(len(chunk))
            writer.flush()
            os.fsync(writer.fileno())
        if partial.stat().st_size != expected:
            raise OSError(errno.EIO, "the file changed while it was copied")
        try:
            shutil.copystat(source, partial)
        except OSError:
            pass  # Some network drives do not keep dates
        if os.path.lexists(copy):
            raise OSError(errno.EEXIST, "the file appeared during the copy")
        partial.rename(copy)
        return True
    finally:
        partial.unlink(missing_ok=True)


def _transfer(job: CopyJob, item: _Transfer) -> bool:
    """Handle one file. Returns whether it is in the library now."""
    source, target = item.source, item.target
    if item.how == "rename":
        target.parent.mkdir(parents=True, exist_ok=True)
        if os.path.lexists(target):
            raise OSError(errno.EEXIST, "the file appeared during the move")
        source.rename(target)
        job.moved.append((source, target))
    elif _copy_file(job, source, target):
        job.in_library.append((source, target))
    else:
        return False
    return True


def _same_content(a: Path, b: Path) -> bool:
    """Compare the start, the end and 32 places in between."""
    size = a.stat().st_size
    if b.stat().st_size != size or hash_file(a) != hash_file(b):
        return False
    with open(a, "rb") as x, open(b, "rb") as y:
        for i in range(1, 33):
            x.seek(size * i // 33)
            y.seek(size * i // 33)
            if x.read(1024 * 1024) != y.read(1024 * 1024):
                return False
    return True


def _put_away(job: CopyJob) -> None:
    """Move originals that are in the library to the purge folder, on the same drive."""
    purge = job.purge
    for folder, _ in job.folders:
        pairs = [(s, c) for s, c in job.in_library if s.is_relative_to(folder)]
        if not pairs or purge.resolve().is_relative_to(folder.resolve()):
            continue
        if purge.stat().st_dev != folder.stat().st_dev:
            job.problems.append(f"{purge} is on another drive, so the originals stay in {folder}")
            continue
        safe = []
        for source, copy in pairs:
            if job.cancelled:
                return
            job.current = f"and checking {source.name}"
            if _same_content(source, copy):
                safe.append(source)
            else:
                job.problems.append(f"{copy} differs from the original, which stays in place")

        target = purge / folder.name
        files = [
            p for p in folder.rglob("*") if not p.is_dir() and not p.name.startswith(".")
        ]

        if set(files) == set(safe) and not os.path.lexists(target):
            folder.rename(target)  # Everything is copied: the whole folder goes
            job.purged += [(s, target / s.relative_to(folder)) for s in safe]
            continue
        for source in safe:
            place = target / source.relative_to(folder)
            if os.path.lexists(place):
                job.problems.append(f"{place} exists already, so {source} stays in place")
                continue
            place.parent.mkdir(parents=True, exist_ok=True)
            source.rename(place)
            job.purged.append((source, place))


def run_copy(job: CopyJob) -> None:
    """Do the copying or moving. Takes long: run it in a thread. Problems are noted in the job."""
    try:
        todo = _list_files(job)
        if not _check_space(job, todo):
            return
        job.total_bytes = sum(item.size for item in todo if item.how != "rename")
        for item in todo:
            if job.cancelled:
                return
            job.current = item.source.name
            library = _library_of(job, item.target)
            if not library.is_dir():
                job.problems.append(f"{library} is gone. Was its drive disconnected?")
                return
            before = job.done_bytes
            done = False
            try:
                done = _transfer(job, item)
                job.copied += done
            except OSError as e:
                job.problems.append(f"{item.source.name}: {e.strerror}")
                if e.errno == errno.ENOSPC:
                    return
            if not done and not job.cancelled and item.how != "rename":
                # Leave it out of the count, so the time left stays right
                job.done_bytes = before
                job.total_bytes -= item.size
        if job.move and job.purge:
            _put_away(job)
            for folder, _ in job.folders:
                taken = [s for s, _ in job.moved + job.purged if s.is_relative_to(folder)]
                count, problems = put_away_leftovers(
                    taken, folder.parent, keep={folder.parent}, purge=job.purge
                )
                job.tidied += count
                job.problems += problems
    except OSError as e:
        job.problems.append(f"{'Moving' if job.move else 'Copying'} stopped: {e}")
    finally:
        job.running = False
        job.current = ""
