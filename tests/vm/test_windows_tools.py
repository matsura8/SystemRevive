"""The real ISO hands a repair to Windows' own recovery system and reads the results after the restart.

Needs real, damaged Windows disks from `scripts/wintools.sh uefi:dirty bios:dirty uefi:stuck bios:stuck`, and their volume mounted:
    mount -o loop,ro,norecovery /fixtures/realwin.xfs /realwin
"""
import os
import re
import subprocess
import sys
import time

import pytest

from firmware import by_name
from qemu import MENU, boot
from test_diagnosis import DONE, needs

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "faults"))
READY = r"REVIVE-HANDOFF: (?:ready|refused)[\s\S]*"
BACK = r"REVIVE-HANDOFF: ready[\s\S]*REVIVE-HANDOFF: task=[\s\S]*"          # one round, there and back
LISTED = r"REVIVE-(?:AI|DIAG):[\s\S]*" + DONE
BIOS_MENU = "Automatic boot in"


def windows(what):
    return pytest.mark.parametrize("fw", [pytest.param(fw, marks=needs(f"/realwin/tools-{fw}-{what}.raw")) for fw in ("uefi", "bios")])


def hand_over(fw, before=""):
    """Keys: W, YES, and in BIOS mode, where nothing can tell the PC what to start next, the choice in our start menu."""
    keys = [(before + LISTED, 10, "w"), (before + LISTED, 3, "shift-y"), (before + LISTED, 1, "shift-e"), (before + LISTED, 1, "shift-s"),
            (before + LISTED, 1, "ret")]
    if fw == "bios":            # there a letter only selects an entry
        keys += [(before + READY, 4, "y"), (before + READY + BIOS_MENU, 1, "b"), (before + READY + BIOS_MENU, 1, "ret")]
    return keys


def run(fw, what, stick, runs_dir, tmp_path, rounds=1):
    base = f"/realwin/tools-{fw}-{what}.raw"
    disk = str(tmp_path / "disk.qcow2")
    subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", "-b", base, "-F", "raw", disk], check=True)
    keys = [(MENU, 0, "g")] if fw == "uefi" else [(BIOS_MENU, 1, "g"), (BIOS_MENU, 1, "ret")]
    for i in range(rounds):
        keys += hand_over(fw, BACK * i)
    r = boot(by_name(fw), stick, os.path.join(runs_dir, f"windows-tools-{fw}-{what}"), internal_disk=disk, keep_stick=True, keys=keys,
             timeout=420 * rounds, mem_mib=4096, restart=True, until=BACK * rounds + "REVIVE-DIAG: done")
    print("\n".join(re.findall(r"REVIVE-(?:FINDING|HANDOFF|DIAG):[^\r\n]*", r.text)))
    return r, disk


@windows("dirty-broken")
def test_there_and_back(fw, stick, runs_dir, tmp_path):
    r, _ = run(fw, "dirty-broken", stick, runs_dir, tmp_path)
    assert "REVIVE-FINDING: id=fs.ntfs_dirty" in r.text, r.tail()
    assert "REVIVE-HANDOFF: ready tasks=chkdsk" in r.text, r.tail()
    assert re.search(r"REVIVE-HANDOFF: task=chkdsk ok=1 code=[012]", r.text), r.tail()
    after = r.text[r.text.index("REVIVE-HANDOFF: task="):]
    assert "id=fs.ntfs_dirty" not in after, after


@windows("stuck")
def test_update_that_stops_windows(fw, stick, runs_dir, tmp_path):
    """The power failed during the update, so the newest changes are only in the drive's journal. In the BIOS disk that includes
    the update itself: the first round brings it to light, the second takes it back."""
    import winvm
    rounds = 1 if fw == "uefi" else 2
    r, disk = run(fw, "stuck", stick, runs_dir, tmp_path, rounds)
    assert "tasks=chkdsk,revert" in r.text and re.search(r"task=revert ok=1 code=0", r.text), r.tail()
    if rounds == 2:
        assert "tasks=chkdsk,store,sfc" in r.text and "task=store ok=0" in r.text, r.tail()
    vm, end = winvm.Machine(disk, fw, write=True, fmt="qcow2"), time.time() + 400
    try:
        while time.time() < end and "REVIVE-FEATURE" not in vm.text():
            time.sleep(1)
        vm.picture(os.path.join(runs_dir, f"windows-tools-{fw}-stuck", "windows.png"))
        assert "REVIVE-FEATURE Disabled" in vm.text(), vm.text()[-300:]
    finally:
        vm.close()
