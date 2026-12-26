import glob
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from qemu import copy_patiently      # noqa: E402

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
RUNS = os.path.join(os.path.dirname(__file__), "runs")


@pytest.fixture(scope="session")
def iso():
    path = os.environ.get("REVIVE_ISO")
    if not path:
        candidates = sorted(glob.glob(os.path.join(REPO, "out", "*.iso")), key=os.path.getmtime)
        path = candidates[-1] if candidates else None
    if not path or not os.path.exists(path):
        pytest.skip("no ISO found: build one first or set REVIVE_ISO")
    return path


@pytest.fixture
def runs_dir():
    return RUNS


@pytest.fixture
def stick(iso, tmp_path):
    path = str(tmp_path / "stick.img")
    copy_patiently(iso, path)
    os.truncate(path, os.path.getsize(path) + (1 << 30))        # room for the undo backup
    yield path
    os.unlink(path)                                             # 5 GB for each test; the logs are in runs/
