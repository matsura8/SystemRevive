"""Do repaired guests start again? Boots what test_repair.py kept.

Run in the systemrevive-test image. The disks were broken, repaired and written
back by SystemRevive; the same disks don't start without the repair
(test_stops_boot.py).
"""
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cases import CASES          # noqa: E402
from guestvm import boot         # noqa: E402
from sealed import PHRASE        # noqa: E402

DIR = "/fixtures/repaired"
ENCRYPTED = "/fixtures/repaired-encrypted"     # by test_repair_encrypted.py; these ask for their passphrase
STOP = r"emergency mode|grub rescue>|grub>|Kernel panic|\(initramfs\)|No bootable|you need to load the kernel first"
GUESTS = [c for c in CASES if os.path.exists(f"{DIR}/{c.id}.raw")]
LUKS = [c for c in CASES if c.base == "uefi" and os.path.exists(f"{ENCRYPTED}/{c.id}.raw")]
if not GUESTS + LUKS:
    pytest.skip(f"no disks in {DIR}", allow_module_level=True)


def tail(log):
    return re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", log)[-600:]


@pytest.mark.parametrize("c", [pytest.param(c, id=c.id) for c in GUESTS])
def test_boots(c):
    ok, log = boot(f"{DIR}/{c.id}.raw", c.firmware, timeout=240, stop=STOP)
    assert ok, tail(log)


@pytest.mark.parametrize("c", [pytest.param(c, id=c.id) for c in LUKS])
def test_encrypted_boots(c):
    ok, log = boot(f"{ENCRYPTED}/{c.id}.raw", "uefi", timeout=240, stop=STOP, phrase=PHRASE)
    assert "Please unlock disk" in log, tail(log)
    assert ok, tail(log)
