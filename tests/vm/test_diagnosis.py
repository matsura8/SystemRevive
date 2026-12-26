"""The real ISO, booted next to a broken disk, must name the fault and leave
the disk unchanged. Disks: tests/faults/cases.py build /fixtures/broken
"""
import glob
import os
import re
import shutil
import subprocess
import sys

import pytest

from firmware import by_name
from qemu import boot, copy_patiently
from test_internal_disk import sha256

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "faults"))
from cases import CASES          # noqa: E402

DIR = "/fixtures/broken"
DISKS = [c for c in CASES if os.path.exists(f"{DIR}/{c.id}.raw")]
DONE = r"REVIVE-DIAG: done[^\r\n]*[\r\n]"


def needs(*files):
    """Skip before the stick is copied for the test, not after."""
    return pytest.mark.skipif(not all(map(os.path.exists, files)), reason="not built: " + ", ".join(files))


def findings(text):
    return re.findall(r"REVIVE-FINDING: id=(\S+) severity=(\S+)", text)


@pytest.mark.skipif(not glob.glob(f"{DIR}/*.raw"), reason="no broken disks built")
@pytest.mark.parametrize("c", [pytest.param(c, id=c.id) for c in DISKS])
def test_finds_fault(c, iso, runs_dir):
    disk = f"{DIR}/{c.id}.raw"
    # UEFI firmware (EDK II) repairs a GPT with one good copy by itself, before
    # anything is started from a disk. Use BIOS to see the fault, and to be sure
    # that a changed disk is our doing.
    one_good_copy = c.expect in ("disk.gpt.primary_damaged", "disk.gpt.backup_damaged")
    firmware = "bios" if one_good_copy else c.firmware
    before = sha256(disk)
    r = boot(by_name(firmware), iso, os.path.join(runs_dir, "diag-" + c.id), internal_disk=disk, until=DONE)
    assert re.search(DONE, r.text), "no diagnosis\n" + r.tail()
    assert sha256(disk) == before, "the diagnosis changed the disk"
    got = [i for i, sev in findings(r.text) if sev != "info"]
    want = c.expect if c.live is None else c.live
    assert got[:1] == ([want] if want else []), got


def test_report_is_saved_on_the_stick(iso, runs_dir, tmp_path):
    """Two starts from the same writable stick: one partition, two reports."""
    stick, own = str(tmp_path / "stick.img"), str(tmp_path / "original.iso")
    copy_patiently(iso, own)
    shutil.copy(own, stick)
    image = os.path.getsize(own)
    size = os.path.getsize(stick) + (1 << 30)
    os.truncate(stick, size)
    for _ in range(2):
        r = boot(by_name("uefi"), stick, os.path.join(runs_dir, "stick"), until=DONE, keep_stick=True)
        assert "Report saved on this stick" in r.text, r.tail()
    with open(stick, "rb") as f, open(own, "rb") as orig:
        mbr, old = f.read(512), orig.read(512)
        assert mbr[:478] + mbr[494:] == old[:478] + old[494:], "more than the new entry changed"
        while block := orig.read(1 << 20):
            assert f.read(len(block)) == block, "the image itself was changed"
        start, count = (int.from_bytes(mbr[i:i + 4], "little") * 512 for i in (486, 490))
        assert start >= image and start + count <= size
        f.seek(start)
        part = str(tmp_path / "data.img")
        with open(part, "wb") as out:
            shutil.copyfileobj(f, out)
    listing = subprocess.run(["ntfsls", "-p", "/reports", part], capture_output=True, text=True, check=True).stdout
    folders = [l for l in listing.split() if l[:2] == "20"]
    assert len(folders) == 2, listing
    html = subprocess.run(["ntfscat", part, f"/reports/{folders[0]}/report.html"], capture_output=True, check=True).stdout
    assert b"SystemRevive report" in html
