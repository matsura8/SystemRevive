"""The real ISO unlocks an encrypted drive, repairs what is inside, and takes it back without the key.

Disks: python3 tests/faults/sealed.py (privileged container)
"""
import json
import os
import re
import shutil
import sys

import pytest

from firmware import by_name
from qemu import boot
from test_diagnosis import DONE
from test_internal_disk import sha256

sys.path.append(os.path.join(os.path.dirname(__file__), "..", "faults"))
import guestvm                   # noqa: E402

DIR = "/fixtures/broken-encrypted"
REPAIRED = r"REVIVE-REPAIR: done applied=(\d+)[^\r\n]*[\r\n]"
UNLOCKED = r"REVIVE-UNLOCK:[\s\S]*" + DONE


@pytest.mark.parametrize("name, fault, mem", [("bitlocker", "win.driver.boot_disabled", 3072),
                                              ("luks", "linux.fstab.missing_device", 4096),
                                              ("luks-image", "linux.initramfs.missing", 4096)])
def test_unlock_repair_undo(name, fault, mem, stick, runs_dir, tmp_path):
    if not os.path.exists(f"{DIR}/{name}.raw"):
        pytest.skip("run tests/faults/sealed.py first")
    disk = str(shutil.copy(f"{DIR}/{name}.raw", tmp_path / "disk.raw"))
    before = sha256(disk)
    with open(f"{DIR}/{name}.json") as f:
        key = json.load(f)["key"].replace("-", "")
    typed = [(DONE, 6, "k")] + [(DONE, 3 if i == 0 else 0, k) for i, k in enumerate(key)] + [(DONE, 1, "ret")]
    typed += [(UNLOCKED, 10, "f"), (UNLOCKED, 25, "y"), (UNLOCKED, 25, "y")]
    r = boot(by_name("uefi"), stick, os.path.join(runs_dir, f"encrypted-{name}-1"), internal_disk=disk, keep_stick=True,
             until=REPAIRED, timeout=420, keys=typed, mem_mib=mem)
    assert "REVIVE-UNLOCK: locked=1 keys=1" in r.text, r.tail()
    first, second = r.text.split("REVIVE-UNLOCK: locked=1 keys=1")
    assert f"id={fault}" not in first and f"id={fault}" in second, r.tail()
    m = re.search(REPAIRED, second)
    assert m and int(m.group(1)) == 1 and "REVIVE-ERROR" not in r.text, r.tail()
    assert f"id={fault}" not in second[second.rindex("REVIVE-SAVE:"):], "the fault is still there\n" + r.tail()
    assert key not in r.text.replace("-", "") and sha256(disk) != before
    if name != "bitlocker":                                       # the stand-in for Windows can't be started
        ok, log = guestvm.boot(disk, "uefi", timeout=240, phrase=key, mem=2048)
        assert ok and "Please unlock disk" in log, log[-800:]

    r = boot(by_name("uefi"), stick, os.path.join(runs_dir, f"encrypted-{name}-2"), internal_disk=disk, keep_stick=True,
             until=r"REVIVE-UNDO: done", timeout=300, keys=[(DONE, 5, "u"), (DONE, 12, "y")], mem_mib=mem)
    assert "REVIVE-UNDO: done" in r.text, r.tail()
    assert sha256(disk) == before, "undo didn't bring back the old disk"
    with open(stick, "rb") as f:                                  # the key must not have been written anywhere on the stick
        f.seek(-(1 << 30), os.SEEK_END)
        while block := f.read(64 << 20):
            assert key.encode() not in block and key.encode("utf-16-le") not in block
