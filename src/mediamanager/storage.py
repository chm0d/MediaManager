"""Mounted drives and how full they are."""

from __future__ import annotations

import plistlib
import re
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from mediamanager.settings import Settings

_MOUNT_LINE = re.compile(r"^(.+?) on (/.*?)(?: type (\S+))? \(([^()]*)\)$")
_NETWORK = {"smbfs", "afpfs", "nfs", "nfs4", "webdav", "cifs"}
_FORMATS = {
    "apfs": "APFS", "hfs": "Mac OS Extended", "ntfs": "NTFS", "exfat": "ExFAT", "msdos": "FAT",
    "smbfs": "SMB", "afpfs": "AFP", "nfs": "NFS",
}
_LOW_PERCENT = 10


@dataclass
class Drive:
    name: str
    path: str
    device: str
    format: str
    read_only: bool
    network: bool = False
    total: int = 0
    free: int = 0
    answered: bool = True  # False when a drive does not report its size in time
    connection: str = ""  # Filled in by add_details, as it can take long
    encrypted: bool | None = None
    health: str = ""
    disk_image: bool = False
    used_for: list[str] = field(default_factory=list)
    shares_with: list[str] = field(default_factory=list)

    @property
    def used(self) -> int:
        return self.total - self.free

    @property
    def percent_used(self) -> int:
        return round(100 * self.used / self.total) if self.total else 0

    @property
    def low(self) -> bool:
        return self.answered and not self.read_only and self.free * 100 < self.total * _LOW_PERCENT

    @property
    def pool(self) -> str:
        """APFS volumes with the same pool share their free space."""
        found = re.match(r"/dev/(disk\d+)s", self.device)
        return found.group(1) if found and self.format == "APFS" else self.device


def _run(*command: str, timeout: float) -> bytes:
    """Output of a command, or nothing if it fails or takes too long."""
    try:
        return subprocess.run(command, capture_output=True, timeout=timeout, check=False).stdout
    except (OSError, subprocess.TimeoutExpired):
        return b""


def parse_mounts(text: str) -> list[Drive]:
    """Drives in the output of mount: the startup disk and what is in /Volumes."""
    drives = []
    for line in text.splitlines():
        found = _MOUNT_LINE.match(line)
        if not found:
            continue
        device, path, kind, options = found.groups()
        flags = [o.strip() for o in options.split(",")]
        kind = kind or flags[0]
        if path != "/" and not path.startswith(("/Volumes/", "/mnt/", "/media/")):
            continue
        drives.append(Drive(
            name="Startup disk" if path == "/" else Path(path).name,
            path=path, device=device, format=_FORMATS.get(kind, kind),
            # macOS seals its own part of the startup disk; your files can be written
            read_only=path != "/" and ("read-only" in flags or "ro" in flags),
            network=kind in _NETWORK,
        ))
    return drives


def _add_space(drive: Drive) -> None:
    lines = _run("df", "-kP", drive.path, timeout=8).decode(errors="replace").splitlines()
    found = re.search(r"\s(\d+)\s+(\d+)\s+(-?\d+)\s+\d+%\s", lines[-1]) if len(lines) > 1 else None
    if found:
        drive.total = int(found.group(1)) * 1024
        drive.free = max(int(found.group(3)), 0) * 1024
    drive.answered = drive.total > 0


_details: dict[tuple[str, str], dict] = {}
_details_lock = threading.Lock()


def _read_details(drive: Drive) -> dict:
    """What diskutil knows. Takes seconds for a sleeping drive."""
    try:
        return plistlib.loads(_run("diskutil", "info", "-plist", drive.path, timeout=40))
    except (plistlib.InvalidFileException, ValueError, OverflowError):
        return {}


def _add_details(drive: Drive, info: dict) -> None:
    if drive.network:
        drive.connection = "Network"
        return
    bus = info.get("BusProtocol", "")
    drive.disk_image = bus == "Disk Image"
    if bus:
        where = "Internal" if info.get("Internal") else bus
        drive.connection = f"{where} SSD" if info.get("SolidState") else where
    if "Encryption" in info:
        drive.encrypted = bool(info["Encryption"])
    health = info.get("SMARTStatus", "")
    drive.health = "" if health == "Not Supported" else health


def _note_uses(drives: list[Drive], settings: Settings, scanned: str | None) -> None:
    uses = [("Scanned folder", scanned), ("Movies", settings.movies_dir),
            ("TV shows", settings.tv_dir), ("Purge", settings.purge_dir)]
    for use, folder in uses:
        on = [d for d in drives if folder and Path(folder).is_relative_to(d.path)]
        # The startup disk contains every path, so the longest match is the right one.
        # A folder in /Volumes that only matches it is on a drive that is not connected.
        best = max(on, key=lambda d: len(d.path), default=None)
        if best and not (best.path == "/" and folder.startswith("/Volumes/")):
            best.used_for.append(use)


def list_drives(
    settings: Settings, scanned: str | None = None, wait_for_details: bool = False
) -> tuple[list[Drive], bool]:
    """Mounted drives, and whether all of their details are known.

    Without waiting, details are only there if they were read before.
    """
    drives = parse_mounts(_run("mount", timeout=8).decode(errors="replace"))
    with ThreadPoolExecutor(max_workers=16) as pool:
        list(pool.map(_add_space, drives))
        if wait_for_details:
            with _details_lock:
                new = [d for d in drives if (d.device, d.path) not in _details and not d.network]
                for drive, info in zip(new, pool.map(_read_details, new)):
                    _details[drive.device, drive.path] = info

    complete = True
    for drive in drives:
        info = _details.get((drive.device, drive.path))
        complete = complete and (info is not None or drive.network)
        _add_details(drive, info or {})
        drive.shares_with = [
            d.name for d in drives if d is not drive and d.pool == drive.pool
        ]
    _note_uses(drives, settings, scanned)
    drives.sort(key=lambda d: (d.disk_image, d.path != "/", d.name.casefold()))
    return drives, complete


def totals(drives: list[Drive]) -> tuple[int, int]:
    """Capacity and free space of real drives, counting shared space once."""
    pools = {d.pool: d for d in drives if not d.disk_image}
    return sum(d.total for d in pools.values()), sum(d.free for d in pools.values())
