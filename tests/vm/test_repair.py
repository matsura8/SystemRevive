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
from test_diagnosis import DIR, DONE, needs
from test_internal_disk import sha256

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "faults"))
import guestvm                   # noqa: E402
from cases import CASES as ALL  # noqa: E402

REPAIRED = r"REVIVE-REPAIR: done applied=(\d+)[^\r\n]*[\r\n]"
CASES = ["three-faults-at-once-uefi", "mbr-code-zeroed", "superblock-hides-missing-initramfs", "kernel-missing-uefi"]
# Stand-ins without Windows' own files: can't be started.
WINDOWS = ["regback-system-garbage-uefi", "ntoskrnl-missing-uefi"]


def disk_of(name):
    return f"{DIR}/{name}.raw"


def broken(name, tmp_path):
    disk = str(tmp_path / "disk.raw")
    shutil.copy(disk_of(name), disk)
    return next(c for c in ALL if c.id == name), disk


@pytest.mark.parametrize("name", [pytest.param(n, marks=needs(disk_of(n))) for n in CASES + WINDOWS])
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


@needs(disk_of("win-esp-formatted"))
def test_windows_boot_files_after_typing_yes(stick, runs_dir, tmp_path):
    """Rebuilding Windows' boot configuration is never automatic: F, then YES."""
    c, disk = broken("win-esp-formatted", tmp_path)
    before = sha256(disk)
    menu = r"REVIVE-AI:[\s\S]*" + DONE                          # nothing is repaired by itself, then the AI has a look
    typed = [(menu, 5, "f"), (menu, 40, "shift-y"), (menu, 1, "shift-e"), (menu, 1, "shift-s"), (menu, 1, "ret")]
    r = boot(by_name(c.firmware), stick, os.path.join(runs_dir, "repair-yes"), internal_disk=disk,
             until=r"REVIVE-REPAIR: done applied=[1-9]", keep_stick=True, timeout=300, keys=typed)
    assert "REVIVE-REPAIR: done applied=0" in r.text.split("REVIVE-AI:")[0], "something was repaired without asking\n" + r.tail()
    assert re.search(r"REVIVE-REPAIR: done applied=[1-9]", r.text), r.tail()
    assert "severity=critical" not in r.text[r.text.rindex("REVIVE-SAVE:"):], r.tail()
    assert sha256(disk) != before


@needs(disk_of(CASES[0]))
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


@needs(disk_of("fallback-loader-removed"))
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


@needs(disk_of(CASES[0]))
def test_diagnose_mode_changes_nothing(stick, runs_dir, tmp_path):
    c, disk = broken(CASES[0], tmp_path)
    before = sha256(disk)
    r = boot(by_name(c.firmware), stick, os.path.join(runs_dir, "diagnose-mode"), internal_disk=disk,
             until=r"REVIVE-REPAIR: ", keep_stick=True, timeout=150, keys=[(MENU, 0, "d")])
    assert re.search(DONE, r.text), r.tail()
    assert r.fields.get("mode") == "diagnose", r.fields
    assert "REVIVE-REPAIR" not in r.text and sha256(disk) == before


@needs(disk_of("ntoskrnl-missing-uefi"))
def test_started_from_the_stick_as_a_whole(stick, runs_dir, tmp_path):
    """If a slow stick's partitions show up late, the live system mounts the whole stick, and Linux refuses to mount the data
    partition beside it. Reports and backups must be saved all the same."""
    c, disk = broken("ntoskrnl-missing-uefi", tmp_path)
    old = b"locales=en_US.UTF-8 keyboard-layouts=us"
    with open(stick, "r+b") as f:
        head = f.read(32 << 20)                                    # the boot menu
        assert head.count(old) > 5
        f.seek(0)
        f.write(head.replace(old, b"live-media=/dev/sdb".ljust(len(old))))
    r = boot(by_name(c.firmware), stick, os.path.join(runs_dir, "repair-whole"), internal_disk=disk,
             until=REPAIRED, keep_stick=True, timeout=300)
    assert "Report saved on this stick" in r.text and re.search(r"done applied=[1-9]", r.text), r.tail()


@needs(disk_of(CASES[0]))
def test_nothing_is_written_without_a_backup(iso, runs_dir, tmp_path):
    """A stick that can't hold the backup: repairs are worked out, but not written."""
    c, disk = broken(CASES[0], tmp_path)
    before = sha256(disk)
    r = boot(by_name(c.firmware), iso, os.path.join(runs_dir, "no-backup"), internal_disk=disk,
             until=REPAIRED, timeout=300)
    assert "note=no place for the backup" in r.text, r.tail()
    assert sha256(disk) == before
