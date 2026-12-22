"""Do repaired guests start again? Boots what test_repair.py kept.

Run in the systemrevive-test image. The disks were broken, repaired and written
back by SystemRevive; the same disks don't start without the repair
(test_stops_boot.py).
"""
import glob
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cases import CASES          # noqa: E402
from guestvm import boot         # noqa: E402

DIR = "/fixtures/repaired"
GUESTS = [c for c in CASES if os.path.exists(f"{DIR}/{c.id}.raw")]
if not glob.glob(f"{DIR}/*.raw"):
    pytest.skip(f"no disks in {DIR}", allow_module_level=True)


@pytest.mark.parametrize("c", GUESTS, ids=lambda c: c.id)
def test_boots(c):
    ok, log = boot(f"{DIR}/{c.id}.raw", c.firmware, timeout=240,
                   stop=r"emergency mode|grub rescue>|grub>|Kernel panic|\(initramfs\)|No bootable|"
                        r"you need to load the kernel first")
    assert ok, re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", log)[-600:]
