"""The real ISO with a Windows ISO beside it on the stick: core files of a real Windows, damaged everywhere, come back by themselves.

Needs REVIVE_WINDOWS_ISO=<ISO of the Windows on the test disks>, a privileged container, and the disks from
    WINDOWS_ISO=<it> python3 tests/faults/realwin.py faults uefi core-files-damaged-everywhere        (the same for bios)
with their volume mounted: mount -o loop,ro,norecovery /fixtures/realwin.xfs /realwin
"""
import os
import re
import subprocess
import sys

import pytest

from firmware import by_name
from qemu import boot, copy_patiently
from test_diagnosis import needs
from test_repair import REPAIRED

sys.path[:0] = [os.path.join(os.path.dirname(__file__), "..", "faults"), os.path.join(os.path.dirname(__file__), "..", "..")]
WINDOWS_ISO = os.environ.get("REVIVE_WINDOWS_ISO", "")
BROKEN = "/realwin/{}-core-files-damaged-everywhere-broken.raw"


def add_windows(path):
    """What the user does: copy the Windows ISO to the drive REVIVE-DATA of the stick."""
    from disk import loop_nodes, sh
    from revive import stick
    loop_nodes()
    with open(path, "r+b") as f:
        f.truncate(os.path.getsize(path) + os.path.getsize(WINDOWS_ISO))
    with open(path, "rb") as f:
        action, start, length = stick.plan(f, os.path.getsize(path))
    assert action == "create"
    stick.add_entry(path, start, length)
    loop = sh("losetup", "-f", "--show", "-o", start, "--sizelimit", length, path).strip()
    where = path + ".mnt"
    os.mkdir(where)
    try:
        sh("mkfs.ntfs", "-Q", "-F", "-L", stick.DATA_LABEL, loop)
        sh("ntfs-3g", loop, where)
        try:
            copy_patiently(WINDOWS_ISO, os.path.join(where, os.path.basename(WINDOWS_ISO)))
        finally:
            sh("umount", where)
    finally:
        sh("losetup", "-d", loop)


@pytest.mark.skipif(not WINDOWS_ISO, reason="needs the ISO of a real Windows")
@pytest.mark.parametrize("fw", [pytest.param(fw, marks=needs(BROKEN.format(fw))) for fw in ("uefi", "bios")])
def test_files_from_the_windows_iso(fw, stick, runs_dir, tmp_path):
    import winvm
    base = BROKEN.format(fw)
    add_windows(stick)
    disk = str(tmp_path / "disk.qcow2")
    subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", "-b", base, "-F", "raw", disk], check=True)
    r = boot(by_name(fw), stick, os.path.join(runs_dir, f"windows-media-{fw}"), internal_disk=disk, until=REPAIRED, keep_stick=True,
             timeout=600, mem_mib=4096)
    print("\n".join(re.findall(r"REVIVE-(?:MEDIA|REPAIR|DIAG):[^\r\n]*", r.text)))
    assert "REVIVE-MEDIA: build=" in r.text and re.search(r"playbook=win\.sfc[^\r\n]*applied=1", r.text), r.tail()
    ok, seconds = winvm.boot(disk, fw, os.path.join(runs_dir, f"windows-media-{fw}", "windows"), fmt="qcow2", timeout=240)
    assert ok, f"Windows isn't up after {seconds} s"
