"""Repairs: plan, try on a copy, check, write (PLAN.md §8 and §9).

`Trial` works through the findings of a diagnosis on a copy-on-write layer
(overlay.py). After every step the whole diagnosis runs again on the result. A
step counts only if its fault is gone and nothing got worse; otherwise its
changes are dropped. Nothing reaches a disk before `commit`, and commit saves
the old contents first (undo.py).

Risk (PLAN.md §9): 1 = reversible, 2 = reversible with the backup,
3 = needs the user's explicit OK, never done automatically.
"""
from __future__ import annotations

import contextlib
import os
import re
import tempfile
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterator, List, Optional, Tuple

from revive import fsprobe, undo
from revive.overlay import Overlay, OverlayError
from revive.runner import NotAllowed, RepairRunner, Result
from revive.scan import Finding, Scan, System, clean
from revive.storage import Disk, Root, Storage, Volume

MIB = 1 << 20
MAX_STEPS = 12
CHECKERS = ("e2fsck", "xfs_repair", "btrfs", "fsck.fat", "ntfsfix")
FAILING = ("hw.disk.failing", "hw.disk.read_errors")


class Cannot(Exception):
    """A playbook can't fix this here; the text says why, for the user."""


UNCLEAN = ("Windows didn't close {} properly, and its last changes can't be completed here. Start Windows once and shut it down, "
           "if it still can.")


class Unclean(Cannot):
    """An NTFS drive with unfinished changes in its journal."""


@dataclass(frozen=True)
class Playbook:
    id: str
    title: str
    risk: int
    run: Callable[["Context", Finding], Optional[str]]
    boot_chain: bool = False                 # changes what BitLocker measures
    reveals: Tuple[str, ...] = ()            # faults that can't be seen before this is fixed


PLAYBOOKS: Dict[str, Playbook] = {}


def playbook(id: str, title: str, risk: int, boot_chain: bool = False, reveals: Tuple[str, ...] = ()):
    def add(fn):
        PLAYBOOKS[id] = Playbook(id, title, risk, fn, boot_chain, reveals)
        return fn
    return add


def _load() -> None:
    from revive.playbooks import disk, filesystems, linux, uefi, winboot, windows  # noqa: F401


@dataclass
class Step:
    playbook: Playbook
    cause: str
    target: str
    disk: str
    risk: int = 1
    done: List[str] = field(default_factory=list)       # what was changed, in plain words
    warnings: List[str] = field(default_factory=list)   # what the user must know before agreeing

    def to_dict(self) -> Dict[str, object]:
        return {"playbook": self.playbook.id, "title": self.playbook.title, "cause": self.cause, "target": self.target,
                "disk": self.disk, "risk": self.risk, "done": self.done, "warnings": self.warnings}


class Context:
    """What a playbook may use. Everything here refers to the trial copy."""

    def __init__(self, overlay: Overlay, scan: Scan, step: Step, media: str = ""):
        self.overlay, self.scan, self.step = overlay, scan, step
        self.media = media                              # folder that may hold a Windows ISO
        self.run_tool = RepairRunner(overlay.devices)
        names = {v.crypt.id: v.crypt.mapper for v in scan.unlocked() if v.crypt.mapper}
        self.storage = Storage(self.run_tool, overlay=overlay, writable=True, keys=scan.keys, names=names)
        self.files: Dict[str, bytes] = {}               # old versions of changed settings files
        self.firmware: List[Tuple[str, ...]] = []       # boot entry changes, done after the disks
        self.firmware_only = False
        self.private = False                            # something inside an encrypted drive was opened for writing
        self.tmp = tempfile.mkdtemp(prefix="step-", dir=overlay.dir)

    # -- telling the user --

    def did(self, text: str) -> None:
        self.step.done.append(clean(text, 300))

    def needs_ok(self, why: str) -> None:
        self.step.risk = 3
        if why not in self.step.warnings:
            self.step.warnings.append(why)

    # -- tools --

    def run(self, *argv: str, timeout: float = 900, ok: Tuple[int, ...] = (0,), what: str = "") -> Result:
        if argv[0] in CHECKERS:
            for dev in argv[1:]:
                self.changing(dev)
        for wait in (0.5,) * 40 + (0,):              # these refuse, before doing anything, a drive that's in use
            r = self.run_tool.run(*argv, timeout=timeout)
            if r.ok or not wait or argv[0] not in CHECKERS or not re.search(r"in use|is mounted|busy", r.out + r.err):
                break
            time.sleep(wait)
        if r.timed_out:
            raise Cannot(f"{what or argv[0]} took too long.")
        if r.rc not in ok:
            lines = [l for l in clean(r.err or r.out, 4000).splitlines() if l.strip()]
            raise Cannot(f"{what or os.path.basename(argv[0])} failed: {' / '.join(lines[-3:])[:300]}")
        return r

    def mount(self, kind: str, opts: str, dev: str, where: str, what: str) -> None:
        for wait in (0.5,) * 40 + (0,):              # something else may still be letting go of it
            r = self.run_tool.run("mount", "-t", kind, "-o", opts, dev, where)
            if r.ok or not wait or "busy" not in r.err:
                break
            time.sleep(wait)
        if not r.ok:
            raise Cannot(f"{what} failed: {clean(r.err, 200)}")

    def ntfs(self, opts: str, dev: str, where: str) -> Result:
        for wait in (0.5,) * 40 + (0,):              # it needs the drive for itself
            r = self.run_tool.run("ntfs-3g", "-o", opts, dev, where, timeout=900)
            if r.ok or not wait or "busy" not in r.err:
                break
            time.sleep(wait)
        return r

    # -- disks and volumes --

    def disk(self, name: str) -> Disk:
        d = next((d for d in self.storage.disks if d.name == name), None)
        if not d:
            raise Cannot("The disk isn't available for repairs.")
        return d

    def open(self) -> None:
        """Find what is on the trial copy. If a drive that was open for the diagnosis isn't there now, something may
        only have been in the way for a moment: try once more."""
        self.storage.discover()
        if self._not_open():
            self.storage.close()
            time.sleep(3)
            self.storage.discover()

    def _not_open(self) -> List[str]:
        """Encrypted and LVM volumes that the diagnosis could open, and this can't."""
        here = {v.name for v in self.storage.volumes if not v.crypt or v.crypt.opened}
        return [v.name for v in self.scan.storage.volumes if (v.under or v.aliases) and v.name not in here
                and not any(c.free for c in v.under)]

    def volume(self, name: str) -> Volume:
        v = next((v for v in self.storage.volumes if v.name == name), None)
        if not v or v.crypt and not v.crypt.opened and any(x.name == name for x in self.scan.unlocked()):
            why = next((x.crypt.problem for x in self.storage.volumes if x.crypt and x.crypt.problem and not x.crypt.opened), "") \
                or (clean(self.storage.notes[-1], 200) if self.storage.notes else "")
            raise Cannot("The partition can't be opened for repairs" + (f": {why.rstrip('.')}." if why else "."))
        return v

    def changing(self, dev: str) -> None:
        """Called before a repair may write to a volume."""
        if not self.private and any(v.behind and v.dev == dev for v in self.storage.volumes):
            self.private = True
            self.step.warnings.append("This changes data inside an encrypted drive. That's new in SystemRevive, so have a copy "
                                      "of your important files and the drive's key at hand.")

    def read(self, dev: str, off: int, n: int) -> bytes:
        with open(dev, "rb", buffering=0) as f:
            f.seek(off)
            return f.read(n)

    def write(self, dev: str, off: int, data: bytes) -> None:
        if os.path.realpath(dev) not in self.run_tool.devices:
            raise NotAllowed(f"{dev} is not part of the trial copy")
        self.changing(dev)
        with open(dev, "r+b", buffering=0) as f:
            f.seek(off)
            if f.write(data) != len(data):
                raise Cannot("Writing to the trial copy failed.")
            os.fsync(f.fileno())

    @contextlib.contextmanager
    def looking(self) -> Iterator[Storage]:
        """All volumes mounted read-only."""
        self.storage.mount_all()
        try:
            yield self.storage
        finally:
            self.storage.unmount_all()

    @contextlib.contextmanager
    def mounted(self, v: Volume, write: bool = True, subvol: str = "") -> Iterator[Root]:
        where = tempfile.mkdtemp(prefix="vol-", dir=self.tmp)
        opts = "nosuid,nodev,noexec"
        if write:
            self.changing(v.dev)
        if v.fs.type == "ntfs":
            if write and Root_hibernated(self, v):
                self.needs_ok("Windows is hibernated or used Fast Startup. Its saved session will be discarded: "
                              "unsaved work in programs that were open is lost.")
                opts += ",remove_hiberfile"
            if write:
                self._writable(v, opts, where)
            else:
                r = self.ntfs("ro," + opts, v.dev, where)
                if not r.ok:
                    raise Cannot(f"Opening the Windows drive failed: {clean(r.err, 200)}")
        else:
            extra = {"xfs": ",nouuid"}.get(v.fs.type, "") + (f",subvol={subvol}" if subvol else "")
            self.mount(v.fs.type, ("rw," if write else "ro,") + opts + extra, v.dev, where, f"Opening {v.name}")
        try:
            yield Root(where, ignore_case=v.fs.type in ("ntfs", "vfat", "exfat"))
        finally:
            if not self.run_tool.run("umount", where).ok:
                self.run_tool.run("umount", "-l", where)

    def _writable(self, v: Volume, opts: str, where: str) -> None:
        """Open an NTFS drive for writing. After a crash its journal holds changes that aren't finished; ntfs-3g then opens it
        read-only or not at all. The kernel's own driver can finish them, as Windows would. ("force": it also takes a drive that
        is marked for checking.)"""
        for first in (True, False):
            r = self.ntfs("rw," + opts, v.dev, where)
            if r.ok and not os.statvfs(where).f_flag & os.ST_RDONLY:
                return
            if r.ok:
                self.run_tool.run("umount", where)
            if "unclean" not in r.err and not r.ok:
                raise Cannot(f"Opening the Windows drive failed: {clean(r.err, 200)}")
            if first:
                try:
                    self.mount("ntfs3", "rw,force,nosuid,nodev,noexec", v.dev, where, f"Completing the last changes on {v.name}")
                except Cannot:
                    break
                self.run("umount", where, what=f"Closing {v.name}")
                self.did(f"Windows hadn't closed {v.name} properly. The changes it hadn't finished were completed from the drive's journal.")
        raise Unclean(UNCLEAN.format(v.name))

    def linux(self, f: Finding) -> System:
        """The installed Linux a finding is about."""
        found = [s for s in self.scan.systems if s.kind == "linux"]
        for match in (lambda s: s.volume.name == f.volume, lambda s: s.disk and s.disk.name == f.disk,
                      lambda s: s.name == f.target):
            some = [s for s in found if match(s)]
            if len(some) == 1:
                return some[0]
        raise Cannot("It isn't clear which installed Linux this belongs to." if found else "No Linux system could be opened.")

    def hive(self, root: Root, rel: str):
        """(registry file or None, problem), read from a copy so the drive isn't kept busy."""
        from revive.checks.windows import open_hive
        data = root.read(rel, 512 * MIB)
        if data is None:
            return None, "is missing"
        copy = tempfile.mkdtemp(prefix="hive-", dir=self.tmp)
        with open(os.path.join(copy, "hive"), "wb") as f:
            f.write(data)
        return open_hive(Root(copy), "hive")

    def windows_here(self, disk: str = "") -> bool:
        """Is there a Windows (or BitLocker drive) on this disk, or anywhere?"""
        return any(s.kind == "windows" and (not disk or s.disk and s.disk.name == disk) for s in self.scan.systems) or \
            any(bitlocker(v) and (not disk or v.disk and v.disk.name == disk) for v in self.scan.storage.volumes)

    def keep(self, name: str, data: Optional[bytes]) -> None:
        """Save a readable copy of a file that is about to change."""
        if data is not None and len(data) < 256 * MIB:
            self.files.setdefault(name, data)

    def close(self) -> None:
        self.storage.close()


def bitlocker(v: Volume) -> bool:
    return v.fs.type == "bitlocker" or bool(v.crypt and v.crypt.kind == "bitlocker")


def Root_hibernated(ctx: Context, v: Volume) -> bool:
    return any(f.id == "win.hibernated" and f.volume == v.name for f in ctx.scan.findings)


# --- which findings, in which order ------------------------------------------------

WINDOWS_TOOLS = ("fs.ntfs.check", "win.update.revert")       # done by handoff.py, never as part of other repairs
PRESS_W = "Only Windows' own tools can do this. Press W in the list of results to start them."


def refusal(scan: Scan, f: Finding) -> str:
    """Why this finding must not be repaired, "" if it may be."""
    playbook = PLAYBOOKS.get(f.cause.repair)
    if not f.cause.repair or f.cause.repair == "disk.clone_first":
        return "This needs a person."
    if f.cause.repair in WINDOWS_TOOLS:
        return PRESS_W
    if f.id.startswith("win.") and any(x.id == "fs.corrupt" and x.volume == f.volume for x in scan.findings):
        return "The drive's file system has to be repaired first."
    if not playbook:
        return "This version can't repair this yet."
    disk = next((d for d in scan.storage.disks if d.name == f.disk), None)
    if not disk:
        return "It isn't clear which disk this belongs to."
    return unsafe(scan, disk, next((v for v in scan.storage.volumes if v.name == f.volume), None))


def unsafe(scan: Scan, disk: Disk, vol: Optional[Volume]) -> str:
    """Why nothing on this disk, or in this volume, may be repaired now."""
    if not disk.locked:
        return "The disk couldn't be locked against accidental writes."
    if any(x.id in FAILING and x.disk == disk.name for x in scan.findings):
        return "The disk is failing. Copy it to a healthy disk first, then repair the copy."
    if any(v.disk is disk and v.fs.type == "raid" for v in scan.storage.volumes) and not (vol and vol.part and vol.fs.type != "raid"):
        return "Systems on RAID aren't repaired automatically."
    if any(v.fs.type == "swap" and v.fs.flags.get("hibernated") for v in scan.storage.volumes if v.disk is disk):
        return "Linux is hibernated. Changing its drives now would damage them when it wakes up."
    if vol and vol.behind:
        around = [v.crypt for v in scan.unlocked() if v is vol or v.disk is disk]
        why = next((c.only_read for c in around if c.only_read), "")
        if why:
            return why
        if any(c.kind == "luks" for c in around) and any(v.fs.type == "luks" and v.disk is disk for v in scan.storage.volumes):
            return "Another encrypted drive on this disk is still locked, so it can't be checked whether Linux is hibernated. Unlock it too."
    return ""


@dataclass
class Trial:
    """The outcome of trying repairs. Close it, or commit it."""
    before: Scan
    after: Optional[Scan] = None
    overlay: Optional[Overlay] = None
    steps: List[Step] = field(default_factory=list)
    failed: List[Dict[str, str]] = field(default_factory=list)       # {"id", "title", "target", "why"}
    files: Dict[str, bytes] = field(default_factory=dict)
    firmware: List[Tuple[str, ...]] = field(default_factory=list)
    log: List[Dict[str, object]] = field(default_factory=list)
    session: Optional[undo.Session] = None
    problem: str = ""

    @property
    def risk(self) -> int:
        return max((s.risk for s in self.steps), default=0)

    def close(self) -> None:
        if self.overlay:
            self.overlay.close()
            self.overlay = None

    def to_dict(self) -> Dict[str, object]:
        return {"applied": bool(self.session and self.session.info["state"] == "done"),
                "steps": [s.to_dict() for s in self.steps], "failed": self.failed, "problem": self.problem,
                "undo": self.session.folder if self.session else "", "commands": self.log}


def try_repairs(before: Scan, max_risk: int = 3, warnings: bool = True,
                progress: Callable[[str], None] = lambda text: None, only: Tuple[str, ...] = (), media: str = "") -> Trial:
    """Work out repairs on a copy. `warnings`: also fix what doesn't stop the PC. `media`: where a Windows ISO may be."""
    _load()
    trial = Trial(before)
    refused = {}                               # (cause, target) -> why
    good: List[Tuple[str, str]] = []           # steps that worked, repeated after a restart
    tried = 0

    def wanted(scan: Scan) -> List[Finding]:
        out = []
        for f in scan.findings:
            key = (f.id, f.target)
            if f.severity == "info" or (f.severity == "warning" and not warnings) or key in refused:
                continue
            if only and f.id not in only:
                continue
            why = refusal(scan, f)
            if why:
                refused[key] = why
                continue
            parent = f.because
            if parent and parent.severity == "critical" and (parent.id, parent.target) not in refused:
                continue                       # goes away with its cause
            out.append(f)
        return out

    while True:
        trial.close()
        trial.steps, trial.files, trial.firmware, trial.after = [], {}, [], before
        if not wanted(before):
            break
        try:
            trial.overlay = Overlay([d for d in before.storage.disks if d.locked])
        except (OverlayError, OSError) as exc:
            trial.problem = f"Repairs can't be tried on this PC: {exc}"
            break
        again = False
        for _ in range(MAX_STEPS):
            todo = [f for f in wanted(trial.after) if (f.id, f.target) not in [(s.cause, s.target) for s in trial.steps]]
            # What already worked comes first, in the same order.
            todo.sort(key=lambda f: good.index((f.id, f.target)) if (f.id, f.target) in good else len(good))
            if not todo or tried > 3 * MAX_STEPS:
                break
            f, tried = todo[0], tried + 1
            progress(f"Trying: {PLAYBOOKS[f.cause.repair].title}")
            why, dirty = _attempt(trial, f, max_risk, progress, media)
            if why:
                refused[(f.id, f.target)] = why
                if dirty:                      # start over without this step
                    again = True
                    break
            elif (f.id, f.target) not in good:
                good.append((f.id, f.target))
        if not again:
            break
    left = {(f.id, f.target): f for scan in (before, trial.after) if scan for f in scan.findings if f.severity != "info"}
    for key, why in refused.items():
        f = left.get(key)
        if f and (trial.after is before or any((x.id, x.target) == key for x in trial.after.findings)):
            trial.failed.append({"id": f.id, "title": f.cause.title, "target": f.target, "why": why})
    return trial


def _attempt(trial: Trial, f: Finding, max_risk: int, progress, media: str = "") -> Tuple[str, bool]:
    """Run one playbook and check the result: (why it failed or "", copy was changed)."""
    ov, p, scan = trial.overlay, PLAYBOOKS[f.cause.repair], trial.after
    step = Step(p, f.id, f.target, f.disk, p.risk)
    ctx, why, used = None, "", None
    try:
        used = ov.used()
        ctx = Context(ov, scan, step, media)
        if p.boot_chain and any(bitlocker(v) for v in scan.storage.volumes):
            ctx.needs_ok("BitLocker may ask for the recovery key once at the next start. Make sure you have it "
                         "(aka.ms/recoverykey) before you agree.")
        ctx.open()
        text = p.run(ctx, f)
        if text:
            ctx.did(text)
        if step.risk > max_risk:
            why = "This repair needs your explicit OK: " + (" ".join(step.warnings) or p.title)
    except Cannot as exc:
        why = str(exc)
    except (OverlayError, NotAllowed, OSError, ValueError, KeyError, IndexError, RuntimeError) as exc:
        why = f"The repair stopped: {type(exc).__name__}: {clean(str(exc), 200)}"
    finally:
        if ctx:
            ctx.close()
            trial.log += ctx.run_tool.log
    try:
        dirty = ov.used() != used
        if why:
            return why, dirty
        ov.refresh()
        progress("Checking the result")
        after = scan.again(ov)
    except OverlayError as exc:
        return f"The repair stopped: {exc}.", True
    key = (f.id, f.target)
    if not ctx.firmware_only and any((x.id, x.target) == key and x.severity == f.severity for x in after.findings):
        return "The repair was tried on a copy, but didn't remove the fault.", dirty
    worse = _worse(scan, after, p)
    if worse:
        return f"The repair was tried on a copy, but caused another problem ({worse}).", dirty
    trial.steps.append(step)
    trial.after = after
    if not ctx.private:                        # what was inside an encrypted drive must not lie open on the stick
        for name, data in ctx.files.items():
            trial.files.setdefault(name, data)
    trial.firmware += ctx.firmware
    return "", dirty


def _worse(before: Scan, after: Scan, p: Playbook) -> str:
    """A serious fault that wasn't there before, in a place that could be seen before."""
    seen = {v.name for v in before.storage.volumes if v.was_open}
    old = {f.id for f in before.findings}
    for f in after.findings:
        if f.severity == "critical" and f.id not in old and f.volume in seen and not f.id.startswith(p.reveals or ("\0",)):
            return f.cause.title
    for s in before.systems:
        if not any(a.volume.name == s.volume.name and a.kind == s.kind for a in after.systems):
            return f"{s.name} can't be found any more"
    for v in before.unlocked():
        now = next((x.crypt for x in after.unlocked() if x.crypt.id == v.crypt.id), None)
        if not now:
            return f"the encrypted drive {v.name} can't be opened any more"
        if now.seal != v.crypt.seal:
            return f"the encryption data of {v.name} would change"
    return ""


# --- writing it ----------------------------------------------------------------------

def guards(scan: Scan) -> Callable[[Disk], List[Tuple[int, int]]]:
    """Places that change as soon as an installed system uses a volume again.
    If they still look the same, undoing is safe."""
    def places(disk: Disk) -> List[Tuple[int, int]]:
        out = []
        for v in scan.storage.volumes:
            if v.disk and v.disk.name == disk.name:
                out += v.live
            if v.disk and v.disk.name == disk.name and v.part and v.fs.type and not v.fs.damaged and not v.live:
                start = v.part.start
                out.append((start, min(MIB, v.size)))
                if v.fs.type == "ntfs":
                    out += [(start + off, n) for off, n in fsprobe.ntfs_live_areas(disk.path or disk.dev, start)]
        return out
    return places


def commit(trial: Trial, base: str) -> undo.Session:
    """Write the tried repairs to the disks. `base` is where the backup goes."""
    changes = trial.overlay.finish()
    if not changes and not trial.firmware:
        raise undo.CannotWrite("there's nothing to write")
    def places(disk):
        touched = next(c for c in changes if c.disk.name == disk.name).runs
        return [(off, n) for off, n in guards(trial.after)(disk) if _touched(trial.after, disk, touched, off)]
    session = undo.Session.prepare(base, changes, [s.to_dict() for s in trial.steps], trial.files)
    session.commit(changes, places)
    trial.session = session
    trial.close()
    if trial.firmware and trial.before.live:
        from revive.playbooks.uefi import change_entries
        before = undo.firmware_vars()
        problems = change_entries(trial.firmware)
        session.info["firmware"] = undo.firmware_diff(before, undo.firmware_vars())
        session._save()
        if problems:
            trial.problem = problems
    return session


def _touched(scan: Scan, disk: Disk, runs, off: int) -> bool:
    """Did the repair change the volume that `off` lies in?"""
    for v in scan.storage.volumes:
        if v.disk and v.disk.name == disk.name and v.part and v.part.start <= off < v.part.start + v.part.size:
            return any(o < v.part.start + v.part.size and o + n > v.part.start for o, n in runs)
    return False


def describe(trial: Trial) -> List[str]:
    out = []
    for i, s in enumerate(trial.steps, 1):
        out.append(f"{i}. {s.playbook.title} ({s.target})")
        out += [f"   - {t}" for t in s.done]
        out += [f"   ! {t}" for t in s.warnings]
    return out


def stamp() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def fstab_word(text: str) -> str:
    return re.sub(r"\s", "\\\\040", text)
