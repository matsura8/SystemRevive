"""Parts of the repair engine that need no disks or root."""
import pytest

from revive import causes, repair, report
from revive.runner import NotAllowed, RepairRunner


def test_every_repair_named_by_a_cause_is_known():
    repair._load()
    unknown = {c.repair for c in causes.CAUSES.values() if c.repair} - set(repair.PLAYBOOKS)
    # A person's job, or planned for Phase 4 (needs Windows' own tools or a new BCD).
    assert unknown == {"disk.clone_first", "fs.ntfs.check", "win.boot.rebuild_bcd", "win.sfc", "win.update.revert"}


def test_playbooks_are_used_and_have_a_risk():
    repair._load()
    named = {c.repair for c in causes.CAUSES.values()}
    for p in repair.PLAYBOOKS.values():
        assert p.id in named, f"nothing leads to {p.id}"
        assert p.risk in (1, 2, 3) and isinstance(p.reveals, tuple)


@pytest.mark.parametrize("argv", [
    ("e2fsck", "-y", "/dev/sda1"), ("mount", "-o", "rw", "/dev/sda1", "/mnt"), ("sgdisk", "-e", "/dev/sda"),
    ("grub-install", "/dev/nvme0n1"), ("dd", "if=/dev/zero", "of=/dev/loop3"), ("bash", "-c", "true"),
])
def test_repair_tools_only_reach_the_trial_copy(argv):
    with pytest.raises(NotAllowed):
        RepairRunner(["/dev/loop3", "/dev/loop3p1"]).run(*argv)


def data(applied, findings=()):
    return {"version": "x", "started": 0, "seconds": 1, "findings": list(findings), "systems": [], "disks": [], "notes": [],
            "read_only": True, "commands": [], "repairs": {
                "applied": applied, "failed": [], "problem": "", "undo": "undo/1", "commands": [],
                "steps": [{"playbook": "p", "cause": "c", "title": "Fix it", "target": "disk", "risk": 2, "done": ["did"], "warnings": []}]}}


def test_report_never_claims_a_trial_was_written():
    assert "nothing was written" in "\n".join(report.repair_text(data(False)))
    assert report.repaired(data(False)) == [] and len(report.repaired(data(True))) == 1
    assert "Remove the stick and restart" in report.verdict(data(True))
    left = {"severity": "critical", "title": "Still broken", "id": "x"}
    assert "a problem is left: Still broken" in report.verdict(data(True, [left]))
