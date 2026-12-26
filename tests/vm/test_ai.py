"""The AI on the real ISO: it answers offline, says so, and changes nothing."""
import os
import re
import shutil

import pytest

from firmware import by_name
from qemu import boot, copy_patiently
from test_diagnosis import DIR, DONE
from test_internal_disk import sha256

AI = r"REVIVE-AI: by=(\w+) top=(\S+) seconds=(\S+) why=([^\r\n]*)[\r\n]"
# Press T, type a stop code, Enter.
TELL = [(DONE, 6, "t")] + [(DONE, 2 if i == 0 else 0, k) for i, k in enumerate("0x7b")] + [(DONE, 1, "ret")]


HEALTHY = "/fixtures/winuefi.raw"        # stand-in Windows disk without a fault


@pytest.mark.skipif(not os.path.exists(HEALTHY), reason="no guest disks built")
@pytest.mark.parametrize("mem, by", [(1536, "rules"), (3072, "ai"), (6656, "ai")])      # no AI, Lite, Standard
def test_what_the_user_types(mem, by, iso, runs_dir, tmp_path):
    """The checks find nothing, so the typed stop code decides."""
    disk = shutil.copy(HEALTHY, tmp_path / "disk.raw")       # QEMU locks the file it uses
    before = sha256(disk)
    r = boot(by_name("uefi"), iso, os.path.join(runs_dir, f"ai-tell-{mem}"), internal_disk=str(disk),
             until=AI + r"[\s\S]*" + DONE, timeout=420, keys=TELL, mem_mib=mem)
    m = re.search(AI, r.text)
    assert m, r.tail()
    assert (m.group(1), m.group(2)) == (by, "win.driver.boot_disabled"), m.group(0)
    assert by == "ai" or "memory" in m.group(4)
    assert "REVIVE-ERROR" not in r.text and "REVIVE-REPAIR" not in r.text
    assert sha256(disk) == before


@pytest.mark.skipif(not os.path.exists(HEALTHY), reason="no guest disks built")
def test_check_all(iso, runs_dir, tmp_path):
    """Key C: every Windows program file, then the malware scan, which has no signatures here and says so."""
    disk = shutil.copy(HEALTHY, tmp_path / "disk.raw")
    before = sha256(disk)
    r = boot(by_name("uefi"), iso, os.path.join(runs_dir, "check-all"), internal_disk=str(disk),
             until=DONE + r"[\s\S]*" + DONE, timeout=420, keys=[(DONE, 6, "c")])
    second = r.text.split("REVIVE-DIAG: done")[1]
    assert "REVIVE-NOTE: No malware scan was made: there are no signatures" in second, r.tail()
    assert "REVIVE-ERROR" not in r.text and "couldn't be checked" not in r.text
    assert not re.findall(r"severity=(?:critical|warning)", second), r.tail()
    assert sha256(disk) == before


def test_malware_scan_with_signatures_from_the_stick(iso, runs_dir, tmp_path):
    """Key C with signatures on the stick: the file is found and named, and the disk stays as it is."""
    if not os.path.exists("/fixtures/malware/data.img"):
        pytest.skip("run tests/faults/make_malware.py first")
    disk = str(shutil.copy("/fixtures/malware/disk.raw", tmp_path / "disk.raw"))
    before = sha256(disk)
    stick = str(tmp_path / "stick.img")
    copy_patiently(iso, stick)
    os.truncate(stick, os.path.getsize(stick) + (1 << 30))
    r = boot(by_name("uefi"), stick, os.path.join(runs_dir, "malware-1"), until=DONE, keep_stick=True)   # makes the data partition
    assert "Report saved on this stick" in r.text, r.tail()
    with open(stick, "r+b") as f, open("/fixtures/malware/data.img", "rb") as data:
        f.seek(int.from_bytes(f.read(512)[486:490], "little") * 512)
        shutil.copyfileobj(data, f)
    r = boot(by_name("uefi"), stick, os.path.join(runs_dir, "malware-2"), internal_disk=disk, keep_stick=True,
             until=DONE + r"[\s\S]*" + DONE, timeout=420, keys=[(DONE, 6, "c")])
    first, second = r.text.split("REVIVE-DIAG: done")[:2]
    assert "id=mal.found" in second and "id=mal.found" not in first, r.tail()
    assert "REVIVE-NOTE: ClamAV looked at" in second and "REVIVE-ERROR" not in r.text
    assert "Report saved on this stick" in second
    assert sha256(disk) == before


@pytest.mark.skipif(not os.path.exists("/fixtures/bitlocker/xts.raw"), reason="run make-bitlocker.ps1 first")
def test_unlocking_bitlocker(iso, runs_dir, tmp_path):
    """Key K and the recovery key: Windows is found inside, the key is never shown on the serial line, nothing changes."""
    import json
    disk = str(shutil.copy("/fixtures/bitlocker/xts.raw", tmp_path / "disk.raw"))
    before = sha256(disk)
    with open("/fixtures/bitlocker/xts.json", encoding="utf-8-sig") as f:
        key = json.load(f)["recovery"].replace("-", "")
    typed = [(DONE, 6, "k")] + [(DONE, 3 if i == 0 else 0, k) for i, k in enumerate(key)] + [(DONE, 1, "ret")]
    r = boot(by_name("uefi"), iso, os.path.join(runs_dir, "unlock"), internal_disk=disk,
             until=r"REVIVE-UNLOCK:[\s\S]*" + DONE, timeout=420, keys=typed)
    first, second = r.text.split("REVIVE-UNLOCK: locked=1 keys=1")
    assert "id=fs.locked" in first and "id=fs.locked" not in second, r.tail()
    assert "opened for reading only with your key" in second and "REVIVE-ERROR" not in r.text, r.tail()
    assert not re.findall(r"severity=(?:critical|warning)", second), r.tail()
    assert key not in r.text.replace("-", "")
    assert sha256(disk) == before


def test_several_faults_are_put_in_order(iso, runs_dir, tmp_path):
    """Stick without room for a backup: repairs stop, the AI still explains, the disk stays as it is."""
    broken = f"{DIR}/three-faults-at-once-uefi.raw"
    if not os.path.exists(broken):
        pytest.skip("no broken disks built")
    disk = str(shutil.copy(broken, tmp_path / "disk.raw"))
    before = sha256(disk)
    r = boot(by_name("uefi"), iso, os.path.join(runs_dir, "ai-three"), internal_disk=disk, until=AI, timeout=420)
    m = re.search(AI, r.text)
    assert m and m.group(1) == "ai", r.tail()
    assert f"REVIVE-FINDING: id={m.group(2)} severity=critical" in r.text, "names something no check found"
    assert sha256(disk) == before
