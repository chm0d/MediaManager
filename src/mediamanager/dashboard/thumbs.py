"""Video thumbnails made with ffmpeg and cached on disk."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Optional

from .dolby import ipt_to_rgb

CACHE_DIR = Path.home() / ".cache" / "mediamanager-thumbs"
WIDTH = 480
SEEK_SECONDS = (120, 5, 0)  # Skip past logos; fall back for short clips
_slots = threading.BoundedSemaphore(2)


def thumb_id(source: Path) -> str:
    """Stable id, so pages never pass file paths to the thumbnail route."""
    return hashlib.sha1(os.fsencode(source)).hexdigest()


def _is_dolby_profile_5(source: Path) -> bool:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return False
    command = [
        ffprobe, "-v", "error", "-select_streams", "v:0", "-of", "default=nk=1:nw=1",
        "-show_entries", "stream_side_data=dv_profile", f"file:{source}",
    ]
    result = subprocess.run(command, capture_output=True, timeout=30, check=False)
    return result.stdout.split()[:1] == [b"5"]


def _write_frame(ffmpeg: str, source: Path, seek: int, dolby: bool, target: Path) -> None:
    """Save the picture at seek seconds; writes nothing if there is none."""
    base = [ffmpeg, "-nostdin", "-v", "error", "-y"]
    read = [*base, "-ss", str(seek), "-i", f"file:{source}", "-frames:v", "1"]
    scale = f"scale={WIDTH}:-2"
    if not dolby:
        command = [*read, "-vf", scale, str(target)]
        subprocess.run(command, capture_output=True, timeout=30, check=False)
        return

    command = [*read, "-vf", f"{scale},format=yuv444p16le", "-f", "rawvideo", "-"]
    planes = subprocess.run(command, capture_output=True, timeout=30, check=False).stdout
    height = len(planes) // (WIDTH * 6)
    if height:
        command = [
            ffmpeg, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-s", f"{WIDTH}x{height}", "-i", "-", "-frames:v", "1", str(target),
        ]
        subprocess.run(
            command, input=ipt_to_rgb(planes), capture_output=True, timeout=30, check=False
        )


def get_thumbnail(source: Path) -> Optional[Path]:
    """Return a cached JPEG for the video, creating it if needed. None if impossible."""
    ffmpeg = shutil.which("ffmpeg")
    try:
        mtime = source.stat().st_mtime_ns
    except OSError:
        return None

    cached = CACHE_DIR / f"{thumb_id(source)}-{mtime}-v2.jpg"
    if cached.exists():
        return cached
    if not ffmpeg:
        return None

    with _slots:
        if cached.exists():
            return cached
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        # Write to a temporary name so a half-written image is never served
        tmp = cached.with_name(f"{cached.stem}.{threading.get_ident()}.tmp.jpg")
        try:
            dolby = _is_dolby_profile_5(source)
            for seek in SEEK_SECONDS:
                _write_frame(ffmpeg, source, seek, dolby, tmp)
                if tmp.exists() and tmp.stat().st_size > 0:
                    tmp.replace(cached)
                    return cached
        except (OSError, subprocess.TimeoutExpired):
            pass
        finally:
            tmp.unlink(missing_ok=True)
    return None
