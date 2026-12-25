"""Parts of the repair engine that need no disks or root."""
import types

import pytest

from revive import causes, repair, report
from revive.runner import NotAllowed, RepairRunner


def test_every_repair_named_by_a_cause_is_known():
    repair._load()
    unknown = {c.repair for c in causes.CAUSES.values() if c.repair} - set(repair.PLAYBOOKS)
    # A person's job, or needs Windows' own tools (handoff.py).
    assert unknown == {"disk.clone_first", *repair.WINDOWS_TOOLS}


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


class _Mounts:
    """Answers like ntfs-3g and mount do for a drive that wasn't closed properly."""

    def __init__(self, journal):
        self.journal, self.clean, self.calls = journal, False, []

    def run(self, *argv, timeout=0):
        from revive.runner import Result
        self.calls.append(argv[0] if argv[0] != "mount" else argv[2])
        if argv[0] == "ntfs-3g" and not self.clean:
            return Result(list(argv), 14, err="The disk contains an unclean file system (0, 0).\nMetadata kept in Windows cache, refused to mount.")
        if argv[0] == "mount":
            self.clean = self.journal
            return Result(list(argv), 0 if self.journal else 32, err="" if self.journal else "unknown filesystem type 'ntfs3'")
        return Result(list(argv), 0)


@pytest.mark.parametrize("journal", [True, False])
def test_a_crashed_windows_drive(tmp_path, journal):
    """Its last changes are completed before anything is written; if that can't be done, nothing is."""
    from types import SimpleNamespace
    ctx = object.__new__(repair.Context)
    ctx.run_tool, ctx.step = _Mounts(journal), SimpleNamespace(done=[])
    v = SimpleNamespace(name="sda3", dev="/dev/sda3")
    if journal:
        ctx._writable(v, "nosuid", str(tmp_path))
        assert ctx.run_tool.calls == ["ntfs-3g", "ntfs3", "umount", "ntfs-3g"] and "journal" in ctx.step.done[0]
    else:
        with pytest.raises(repair.Unclean, match="sda3"):
            ctx._writable(v, "nosuid", str(tmp_path))
        assert not ctx.step.done


def test_trial_copy_that_fails_at_once_gives_its_reason():
    """Not a crash over a number that was never read."""
    class Broken:
        def used(self):
            raise repair.OverlayError("the trial copy is gone")
    f = types.SimpleNamespace(id="x", target="sda1", disk="sda", cause=types.SimpleNamespace(repair=next(iter(repair.PLAYBOOKS))))
    why, dirty = repair._attempt(types.SimpleNamespace(overlay=Broken(), after=None, log=[]), f, 3, print)
    assert "the trial copy is gone" in why and dirty
