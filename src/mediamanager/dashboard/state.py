"""In-memory session state for the dashboard."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from mediamanager.copier import CopyJob
from mediamanager.missing import ShowReport
from mediamanager.models import DuplicateGroup, MediaFile, RenameAction

from .thumbs import thumb_id


@dataclass
class ActivityEntry:
    timestamp: str
    operation: str
    detail: str
    file_count: int = 0


@dataclass
class AppState:
    last_scan_path: Optional[str] = None
    last_scan_time: Optional[str] = None
    media_files: List[MediaFile] = field(default_factory=list)
    rename_actions: List[RenameAction] = field(default_factory=list)
    duplicate_groups: List[DuplicateGroup] = field(default_factory=list)
    activity_log: List[ActivityEntry] = field(default_factory=list)
    scan_in_progress: bool = False
    organize_in_progress: bool = False
    copy_job: Optional[CopyJob] = None
    shows: List[ShowReport] = field(default_factory=list)
    problems: List[str] = field(default_factory=list)
    thumb_sources: Dict[str, Path] = field(default_factory=dict)

    def index_thumbnails(self):
        """Call whenever files are scanned or moved."""
        self.thumb_sources = {thumb_id(mf.source): mf.source for mf in self.media_files}

    @property
    def copying(self) -> bool:
        return self.copy_job is not None and self.copy_job.running

    @property
    def busy(self) -> Optional[str]:
        """Why a scan or move cannot start now, or None."""
        if self.scan_in_progress:
            return "A scan is already running. Wait for it to finish."
        if self.organize_in_progress:
            return "Files are being moved. Wait for that to finish."
        if self.copying and self.copy_job.move:
            return "Files are being transferred to the library. Wait for that to finish."
        return None

    def log_activity(self, operation: str, detail: str, file_count: int = 0):
        self.activity_log.insert(
            0,
            ActivityEntry(
                timestamp=datetime.now().isoformat(timespec="seconds"),
                operation=operation,
                detail=detail,
                file_count=file_count,
            ),
        )

    @property
    def missing_count(self) -> int:
        return sum(show.missing_count for show in self.shows)

    @property
    def total_size(self) -> int:
        return sum(mf.size_bytes for mf in self.media_files)

    @property
    def movie_count(self) -> int:
        return sum(1 for mf in self.media_files if mf.parsed.media_type.value == "movie")

    @property
    def tv_count(self) -> int:
        return sum(1 for mf in self.media_files if mf.parsed.media_type.value == "tv")

    @property
    def unknown_count(self) -> int:
        return sum(1 for mf in self.media_files if mf.parsed.media_type.value == "unknown")

    @property
    def wasted_space(self) -> int:
        return sum(
            sum(d.size_bytes for d in g.duplicates) for g in self.duplicate_groups
        )
