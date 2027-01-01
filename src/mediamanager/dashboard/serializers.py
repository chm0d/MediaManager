"""Convert dataclass models to JSON-safe dicts."""

from __future__ import annotations

from typing import Any, Dict

from mediamanager.copier import CopyJob
from mediamanager.models import DuplicateGroup, MediaFile, RenameAction

from .state import ActivityEntry
from .thumbs import thumb_id


def format_size(size_bytes: int) -> str:
    size = float(size_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(size) < 1024:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} PB"


def format_capacity(size_bytes: int) -> str:
    """Size in units of 1000, as printed on drives and shown by Finder."""
    size = float(size_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 999.5:  # Would round to 1000
            return f"{size:.0f} {unit}"
        size /= 1000
    return f"{size:.2f} TB"


def format_time_left(seconds: float) -> str:
    if seconds < 60:
        return "less than a minute left"
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"{minutes} min left"
    return f"{minutes // 60} h {minutes % 60} min left"


def copy_job_to_dict(job: CopyJob) -> Dict[str, Any]:
    detail = ""
    if job.running and job.total_bytes:
        detail = f"{format_size(job.done_bytes)} of {format_size(job.total_bytes)}"
    left = job.seconds_left
    return {
        "running": job.running,
        "percent": job.percent,
        "summary": job.summary(),
        "detail": detail,
        "speed": f"{format_size(int(job.speed))}/s" if job.speed else "",
        "time_left": format_time_left(left) if left is not None else "",
        "problems": job.problems[:20],
    }


def media_file_to_dict(mf: MediaFile) -> Dict[str, Any]:
    return {
        "source": str(mf.source),
        "filename": mf.source.name,
        "thumb": thumb_id(mf.source),
        "size": mf.size_bytes,
        "size_fmt": format_size(mf.size_bytes),
        "extension": mf.extension,
        "type": mf.parsed.media_type.value,
        "title": mf.title,
        "year": mf.year or "",
        "episode_code": mf.parsed.episode_code,
        "episode_title": mf.episode_title,
        "tmdb_id": mf.metadata.tmdb_id if mf.metadata else None,
        "tmdb_matched": mf.metadata is not None,
    }


def rename_action_to_dict(action: RenameAction) -> Dict[str, Any]:
    return {
        "source": str(action.source),
        "source_name": action.source.name,
        "thumb": thumb_id(action.source),
        "destination": str(action.destination),
        "dest_name": action.destination.name,
        "size": action.media_file.size_bytes,
        "size_fmt": format_size(action.media_file.size_bytes),
        "type": action.media_file.parsed.media_type.value,
    }


def duplicate_group_to_dict(group: DuplicateGroup) -> Dict[str, Any]:
    wasted = sum(d.size_bytes for d in group.duplicates)
    return {
        "canonical": media_file_to_dict(group.canonical),
        "duplicates": [media_file_to_dict(d) for d in group.duplicates],
        "match_reason": group.match_reason,
        "wasted_bytes": wasted,
        "wasted_fmt": format_size(wasted),
    }


def activity_to_dict(entry: ActivityEntry) -> Dict[str, Any]:
    return {
        "timestamp": entry.timestamp,
        "operation": entry.operation,
        "detail": entry.detail,
        "file_count": entry.file_count,
    }
