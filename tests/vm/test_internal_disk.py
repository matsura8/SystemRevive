"""The rescue system must not write to internal disks on its own (PLAN.md §9).

Regression test: live-boot used to mount every partition while looking for the
USB stick. A read-only mount still replays an ext4 journal, which changed the
disk of the PC being rescued.
"""
import hashlib
import os
import subprocess

from firmware import by_name
from qemu import boot


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def make_dirty_ext4(path):
    """An ext4 disk with an unreplayed journal, like a PC that lost power."""
    with open(path, "wb") as f:
        f.truncate(256 << 20)
    subprocess.run(["mkfs.ext4", "-q", "-F", path], check=True)
    payload = path + ".block"
    with open(payload, "wb") as f:
        f.write(b"\xa5" * 4096)
    subprocess.run(["debugfs", "-w", "-f", "-", path], check=True, text=True,
                   input=f"jo\njw -b 20000 {payload}\njc\n", capture_output=True)
    os.remove(payload)
    header = subprocess.run(["dumpe2fs", "-h", path], check=True, text=True,
                            capture_output=True).stdout
    assert "needs_recovery" in header, "test setup: journal is clean"


def test_dirty_internal_disk_is_not_modified(iso, runs_dir, tmp_path):
    disk = str(tmp_path / "internal.raw")
    make_dirty_ext4(disk)
    before = sha256(disk)
    result = boot(by_name("uefi"), iso, os.path.join(runs_dir, "internal-disk"),
                  internal_disk=disk)
    assert result.booted, "did not boot with an internal disk attached\n" + result.tail()
    assert sha256(disk) == before, "booting changed the internal disk"
