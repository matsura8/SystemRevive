"""Fast fault matrix: breaks disk images and diagnoses them in a container.

Run in the systemrevive-dev image, privileged, with the guests in /fixtures.
"""
import collections
import hashlib
import os

import pytest

from cases import CASES, base_image, loop_nodes, make

if os.geteuid() != 0 or not os.path.exists("/fixtures/uefi.raw"):
    pytest.skip("needs root and the guest disks in /fixtures", allow_module_level=True)

loop_nodes()


@pytest.fixture(scope="session", autouse=True)
def bases(tmp_path_factory):
    import fcntl
    with open("/tmp/bases.lock", "w") as lock:      # several pytest workers share /fixtures
        fcntl.flock(lock, fcntl.LOCK_EX)
        for name in ("winuefi", "winbios"):
            base_image(name)


def digest(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


@pytest.mark.parametrize("c", CASES, ids=lambda c: c.id)
def test_case(c, tmp_path):
    from revive.scan import Scan
    disk = make(c, str(tmp_path / "disk.raw"))
    try:
        before = digest(disk)
        data = Scan(images=[disk], firmware=c.firmware).run().to_dict()
        assert digest(disk) == before, "the diagnosis changed the disk"
    finally:
        os.unlink(disk)
    assert not [n for n in data["notes"] if "step failed" in n], data["notes"]
    problems = [f for f in data["findings"] if f["severity"] != "info"]
    shown = [(f["id"], f["detail"], f["evidence"]) for f in problems]
    if not c.expect:
        assert not problems, shown
        return
    assert problems, "nothing was reported"
    assert problems[0]["id"] == c.expect, shown
    extra = {f["id"] for f in problems if not f["result_of"]} - {c.expect, *c.also}
    assert not extra, f"false extra findings: {extra} {shown}"


def test_ids_are_unique():
    assert not [k for k, n in collections.Counter(c.id for c in CASES).items() if n > 1]
