"""The real ISO repairs a broken disk by itself, and the repaired system starts.

Disks: tests/faults/cases.py build /fixtures/broken
"""
import os
import re
import shutil
import sys

import pytest

from firmware import by_name
from qemu import MENU, boot
from test_diagnosis import DIR, DONE
from test_internal_disk import sha256

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "faults"))
import guestvm                   # noqa: E402
from cases import CASES as ALL  # noqa: E402

REPAIRED = r"REVIVE-REPAIR: done applied=(\d+)[^\r\n]*[\r\n]"
CASES = ["three-faults-at-once-uefi", "mbr-code-zeroed", "superblock-hides-missing-initramfs", "kernel-missing-uefi"]
WINDOWS = ["regback-system-garbage-uefi"]        # stand-in without Windows' own files: can't be started


@pytest.fixture
def stick(iso, tmp_path):
    path = str(tmp_path / "stick.img")
    shutil.copy(iso, path)
    os.truncate(path, os.path.getsize(path) + (1 << 30))        # room for the undo backup
    return path


def broken(name, tmp_path):
    if not os.path.exists(f"{DIR}/{name}.raw"):
        pytest.skip(f"{name} isn't built")
    disk = str(tmp_path / "disk.raw")
    shutil.copy(f"{DIR}/{name}.raw", disk)
    return next(c for c in ALL if c.id == name), disk


@pytest.mark.parametrize("name", CASES + WINDOWS)
def test_automatic_repair(name, stick, runs_dir, tmp_path):
    c, disk = broken(name, tmp_path)
    r = boot(by_name(c.firmware), stick, os.path.join(runs_dir, "repair-" + name), internal_disk=disk,
             until=REPAIRED, keep_stick=True, timeout=300)
    m = re.search(REPAIRED, r.text)
    assert m and int(m.group(1)) > 0, "nothing was repaired\n" + r.tail()
    last = r.text[r.text.rindex("REVIVE-DIAG: done"):]
    assert "severity=critical" not in r.text[r.text.rindex("REVIVE-SAVE:"):], last
    if name not in WINDOWS:
        ok, log = guestvm.boot(disk, c.firmware, timeout=240)
        assert ok, log[-800:]


def test_undo_from_the_console(stick, runs_dir, tmp_path):
    c, disk = broken(CASES[0], tmp_path)
    before = sha256(disk)
    r = boot(by_name(c.firmware), stick, os.path.join(runs_dir, "undo-1"), internal_disk=disk,
             until=REPAIRED, keep_stick=True, timeout=300)
    assert re.search(REPAIRED, r.text) and sha256(disk) != before, r.tail()
    r = boot(by_name(c.firmware), stick, os.path.join(runs_dir, "undo-2"), internal_disk=disk,
             until=r"REVIVE-UNDO: done", keep_stick=True, timeout=300, keys=[(DONE, 5, "u"), (DONE, 12, "y")])
    assert "REVIVE-UNDO: done" in r.text, r.tail()
    assert sha256(disk) == before, "undo didn't bring back the old disk"


def test_firmware_boot_entry(stick, runs_dir, tmp_path):
    """No boot entry and no fallback loader: both are made, and undo removes both."""
    c, disk = broken("fallback-loader-removed", tmp_path)
    before, first = sha256(disk), os.path.join(runs_dir, "entry-1")
    r = boot(by_name(c.firmware), stick, first, internal_disk=disk, until=REPAIRED, keep_stick=True, timeout=300)
    assert re.search(r"REVIVE-REPAIR: done applied=1[\r\n]", r.text), r.tail()
    assert "id=uefi.no_boot_entry" not in r.text[r.text.rindex("REVIVE-SAVE:"):]
    ok, log = guestvm.boot(disk, c.firmware, timeout=240)
    assert ok, log[-800:]
    r = boot(by_name(c.firmware), stick, os.path.join(runs_dir, "entry-2"), internal_disk=disk, vars_from=first,
             until=r"REVIVE-UNDO: done[\s\S]*" + DONE, keep_stick=True, timeout=300, keys=[(DONE, 5, "u"), (DONE, 12, "y")])
    assert "id=uefi.no_boot_entry" in r.text[r.text.rindex("REVIVE-UNDO: done"):], "the entry is still there\n" + r.tail()
    assert sha256(disk) == before


def test_diagnose_mode_changes_nothing(stick, runs_dir, tmp_path):
    c, disk = broken(CASES[0], tmp_path)
    before = sha256(disk)
    r = boot(by_name(c.firmware), stick, os.path.join(runs_dir, "diagnose-mode"), internal_disk=disk,
             until=r"REVIVE-REPAIR: ", keep_stick=True, timeout=150, keys=[(MENU, 0, "d")])
    assert re.search(DONE, r.text), r.tail()
    assert r.fields.get("mode") == "diagnose", r.fields
    assert "REVIVE-REPAIR" not in r.text and sha256(disk) == before


def test_nothing_is_written_without_a_backup(iso, runs_dir, tmp_path):
    """A stick that can't hold the backup: repairs are worked out, but not written."""
    c, disk = broken(CASES[0], tmp_path)
    before = sha256(disk)
    r = boot(by_name(c.firmware), iso, os.path.join(runs_dir, "no-backup"), internal_disk=disk,
             until=REPAIRED, timeout=300)
    assert "note=no place for the backup" in r.text, r.tail()
    assert sha256(disk) == before
