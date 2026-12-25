"""Does a real Windows start again after its repair? Runs in the systemrevive-test container, with /dev/kvm, after
`realwin.py faults`. Each broken disk must fail to start, or its repair would prove nothing."""
import json
import os

import pytest

import realwin
import winvm

HERE, SHOTS = "/realwin", os.environ.get("SHOTS", "/src/out/win/shots")
SECURE = bool(os.environ.get("SECURE"))
DONE = {fw: json.load(open(f"{HERE}/{fw}.json")) for fw in os.environ.get("GUESTS", "uefi bios").split() if os.path.exists(f"{HERE}/{fw}.json")}
if not DONE:
    pytest.skip("needs the disks made by realwin.py", allow_module_level=True)
ALL = [(fw, name) for fw, cases in DONE.items() for name in cases]


@pytest.mark.parametrize("fw, name", ALL, ids=lambda x: x)
def test_repaired(fw, name):
    r = DONE[fw][name]
    assert not r["left"], r
    assert r["steps"] and r.get("undo_exact") or name == "nothing-broken" and not r["steps"], r
    ok, seconds = winvm.boot(f"{HERE}/{fw}-{name}-fixed.raw", fw[:4], f"{SHOTS}/{fw}-{name}-fixed", secure=fw[:4] == "uefi" and SECURE,
                             board=realwin.board(f"{HERE}/{fw}-{name}-fixed.raw", fw))
    assert ok, f"not up after {seconds} s, see {SHOTS}/{fw}-{name}-fixed.png"


@pytest.mark.parametrize("fw, name", [x for x in ALL if x[1] != "nothing-broken"], ids=lambda x: x)
def test_broken_does_not_start(fw, name):
    ok, seconds = winvm.boot(f"{HERE}/{fw}-{name}-broken.raw", fw[:4], f"{SHOTS}/{fw}-{name}-broken", timeout=60, secure=fw[:4] == "uefi" and SECURE,
                             board=realwin.board(f"{HERE}/{fw}-{name}-broken.raw", fw))
    assert not ok, f"started anyway after {seconds} s"
