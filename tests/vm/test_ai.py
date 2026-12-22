"""The AI on the real ISO: it answers offline, says so, and changes nothing."""
import os
import re
import shutil

import pytest

from firmware import by_name
from qemu import boot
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
