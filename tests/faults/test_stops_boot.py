"""Do the faults marked critical really stop a PC? Boots the broken guests.

Run in the systemrevive-test image; build the disks first with
`cases.py build /fixtures/broken`.
"""
import glob
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cases import CASES          # noqa: E402
from guestvm import boot         # noqa: E402

DIR = "/fixtures/broken"
if not glob.glob(f"{DIR}/*.raw"):
    pytest.skip(f"no disks in {DIR}", allow_module_level=True)

GUESTS = [c for c in CASES if not c.base.startswith("win") and c.stops is not None and os.path.exists(f"{DIR}/{c.id}.raw")]


@pytest.mark.parametrize("c", GUESTS, ids=lambda c: c.id)
def test_boot(c):
    ok, log = boot(f"{DIR}/{c.id}.raw", c.firmware, timeout=150,
                   stop=r"emergency mode|grub rescue>|grub>|Kernel panic|\(initramfs\)|No bootable|Shell>|"
                        r"BdsDxe: No bootable|you need to load the kernel first|Press any key")
    tail = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", log)[-400:]
    print(f"BOOT {c.id} login={ok} expected_stop={c.stops}\n{tail}")
    assert ok != c.stops, f"login={ok}, but stops={c.stops}: {tail}"
