"""Tests for the list of drives."""

import plistlib

import pytest

from mediamanager import storage
from mediamanager.dashboard.serializers import format_capacity
from mediamanager.settings import Settings
from mediamanager.storage import list_drives, totals

MOUNTS = """\
/dev/disk3s1s1 on / (apfs, sealed, local, read-only, journaled)
devfs on /dev (devfs, local, nobrowse)
/dev/disk3s5 on /System/Volumes/Data (apfs, local, journaled)
/dev/disk7s1 on /Volumes/TV (apfs, local, nodev)
/dev/disk7s2 on /Volumes/TV (old) (apfs, local, nodev)
/dev/disk5s2 on /Volumes/Dump (ntfs, local, read-only, fskit)
/dev/disk9 on /Volumes/Installer (hfs, local, read-only)
//me@nas/films on /Volumes/films (smbfs, nodev)
/dev/disk8s1 on /Volumes/Stuck (exfat, local)
"""
KB = {"/": (500, 50), "/Volumes/TV": (3000, 1000), "/Volumes/TV (old)": (3000, 1000),
      "/Volumes/Dump": (4000, 10), "/Volumes/Installer": (1, 0), "/Volumes/films": (900, 30)}


@pytest.fixture(autouse=True)
def system(monkeypatch):
    def run(*command, timeout):
        if command[0] == "mount":
            return MOUNTS.encode()
        path = command[-1]
        if command[0] == "df":
            if path not in KB:
                return b""  # Timed out
            total, free = KB[path]
            # df counts only the volume itself as used, not others in its pool
            return f"Filesystem 1024-blocks Used Available Capacity Mounted on\nx y {total} 7 {free} 9% {path}\n".encode()
        bus = {"/Volumes/Installer": "Disk Image", "/": "Apple Fabric"}.get(path, "USB")
        return plistlib.dumps({"BusProtocol": bus, "Internal": path == "/",
                               "SolidState": path == "/", "SMARTStatus": "Not Supported"})

    monkeypatch.setattr(storage, "_run", run)
    monkeypatch.setattr(storage, "_details", {})


def drives(**kwargs):
    found, complete = list_drives(Settings(tv_dir="/Volumes/TV (old)/Shows",
                                           movies_dir="/Volumes/Gone/Films"), **kwargs)
    return {d.name: d for d in found}, complete


def test_space_and_state():
    by_name, complete = drives(scanned="/Users/me/Downloads")
    assert not complete
    assert set(by_name) == {
        "Startup disk", "TV", "TV (old)", "Dump", "Installer", "films", "Stuck",
    }
    tv, dump = by_name["TV"], by_name["Dump"]
    assert (tv.total, tv.free, tv.percent_used) == (3000 * 1024, 1000 * 1024, 67)
    assert tv.shares_with == ["TV (old)"] and not tv.read_only
    assert dump.read_only and not by_name["Startup disk"].read_only
    assert by_name["films"].low and by_name["films"].connection == "Network"
    assert not by_name["Stuck"].answered
    # A folder on a drive that is not connected is not on the startup disk
    assert by_name["Startup disk"].used_for == ["Scanned folder"]
    assert by_name["TV (old)"].used_for == ["TV shows"] and tv.used_for == []


def test_details_are_read_once_and_then_known():
    by_name, complete = drives(wait_for_details=True)
    assert complete and by_name["Startup disk"].connection == "Internal SSD"
    assert by_name["Installer"].disk_image and by_name["TV"].connection == "USB"
    assert drives()[1]


def test_totals_count_shared_space_once_and_no_disk_images():
    found, _ = list_drives(Settings(), wait_for_details=True)
    assert totals(found) == ((500 + 3000 + 4000 + 900) * 1024, (50 + 1000 + 10 + 30) * 1024)


def test_capacity_is_written_as_on_the_drive():
    sizes = [0, 536829952, 494384795648, 999995129856, 8001528246272]
    assert [format_capacity(s) for s in sizes] == ["0 B", "537 MB", "494 GB", "1.00 TB", "8.00 TB"]
