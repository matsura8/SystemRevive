"""Runs the diagnosis: discover disks, run every check, rank the findings."""
from __future__ import annotations

import time
import traceback
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

from revive import __version__, sysinfo
from revive.causes import CAUSES, SEVERITY_ORDER, Cause
from revive.runner import Runner
from revive.storage import Disk, Root, Storage, Volume


def clean(text: str, limit: int = 600) -> str:
    """Text from a rescued disk, made safe to print on a terminal."""
    text = "".join(c if c == "\n" or c.isprintable() else " " for c in text.replace("\t", " "))
    return text.strip()[:limit]


@dataclass
class System:
    """An installed operating system."""
    kind: str                        # linux | windows
    name: str
    volume: Volume
    root: Root
    needs_uefi: Optional[bool] = None
    family: str = ""                 # debian, rhel, arch, suse
    facts: Dict[str, object] = field(default_factory=dict)
    btrfs_top: str = ""              # where the whole btrfs volume is mounted, not just / of the system

    @property
    def disk(self) -> Optional[Disk]:
        return self.volume.disk


@dataclass
class Finding:
    cause: Cause
    target: str
    detail: str
    severity: str
    confidence: float
    evidence: List[Tuple[str, str]] = field(default_factory=list)   # (source, text)
    disk: str = ""
    volume: str = ""
    because: Optional["Finding"] = None
    about: List[str] = field(default_factory=list)      # mount points (Linux) or files (Windows) it is about

    @property
    def id(self) -> str:
        return self.cause.id

    def to_dict(self) -> Dict[str, object]:
        c = self.cause
        return {"id": c.id, "severity": self.severity, "confidence": round(self.confidence, 2),
                "title": c.title, "target": self.target, "detail": self.detail, "why": c.why,
                "advice": c.advice, "repair": c.repair, "disk": self.disk, "volume": self.volume,
                "result_of": self.because.id if self.because else None,
                "evidence": [{"source": s, "text": t} for s, t in self.evidence]}


class Scan:
    def __init__(self, images: Optional[List[str]] = None, firmware: Optional[str] = None,
                 progress: Optional[Callable[[str], None]] = None, overlay=None, thorough: bool = False,
                 malware: Optional[str] = None, keys: Optional[Dict[str, str]] = None, reported: Optional[Dict[str, Dict]] = None):
        self.thorough = thorough                  # take the time to look at everything
        self.malware = malware                    # None: no malware scan; else a folder with signatures, or ""
        self.images = images or []
        self.live = not self.images
        # For image files we can't know how the PC starts unless told.
        self.firmware = firmware or (sysinfo.firmware_type() if self.live else None)
        self.runner = Runner()
        self.keys = keys                          # of encrypted drives; None: they stay locked
        self.storage = Storage(self.runner, self.images, overlay, keys=keys)
        self.systems: List[System] = []
        self.findings: List[Finding] = []
        self.notes: List[str] = []
        self.places: List[tuple] = []         # ("recovery", "store" or "media", volume, folder): for handoff.py and winmedia.py
        self.media: List[Dict[str, str]] = []           # Windows ISOs on the stick
        self.reported = reported or {}        # partition -> files that Windows' tools couldn't repair there (handoff.lost_files)
        self.lost_in_store: Dict[str, Dict] = {}        # volume -> those of them that are still damaged: {component/file: checksums}
        self.lost: List[tuple] = []           # (disk, offset, file system) outside every partition
        self.progress = progress or (lambda text: None)
        self.inherited: List[Finding] = []
        self.started = time.time()
        self.seconds = 0.0

    def add(self, cause: str, target: str, detail: str = "", evidence=(), confidence: float = 0.9,
            severity: str = "", disk: Optional[Disk] = None, volume: Optional[Volume] = None) -> Finding:
        c = CAUSES[cause]
        disk = disk or (volume.disk if volume else None)
        f = Finding(c, clean(target, 200), clean(detail), severity or c.severity, confidence,
                    [(clean(s, 200), clean(t)) for s, t in evidence],
                    disk.name if disk else "", volume.name if volume else "")
        for old in self.findings:            # the same fault seen twice: keep one, merge proof
            if (old.id, old.target) == (f.id, f.target):
                old.evidence += [e for e in f.evidence if e not in old.evidence]
                old.confidence = max(old.confidence, f.confidence)
                return old
        self.findings.append(f)
        return f

    def has(self, *causes: str, volume: Optional[Volume] = None) -> bool:
        return any(f.id in causes and (volume is None or f.volume == volume.name) for f in self.findings)

    def again(self, overlay=None) -> "Scan":
        """The same diagnosis on the trial copy of the disks (repair.py)."""
        other = Scan(self.images, self.firmware, self.progress if not overlay else None, overlay, keys=self.keys,
                     reported=self.reported)
        other.media = self.media
        other.inherited = [f for f in self.findings if f.id == "win.system_files.damaged"]      # slow to find again
        return other.run()

    def run(self) -> "Scan":
        from revive import handoff
        from revive.checks import boot, filesystems, hardware, linux, windows
        steps = [
            ("Checking hardware", hardware.check),
            ("Looking for disks", lambda s: s.storage.discover()),
            ("Checking disk health", hardware.check_disks),
            ("Checking partition tables", boot.check_tables),
            ("Checking file systems", filesystems.check_unmounted),
            ("Opening drives read-only", lambda s: s.storage.mount_all()),
            ("Checking drives", filesystems.check_mounted),
            ("Checking Linux", linux.check),
            ("Checking Windows", windows.check),
            ("Checking how the PC starts", boot.check_boot),
            ("Checking for read errors", hardware.check_kernel_log),
            ("Looking for Windows' own repair tools", handoff.look),
        ]
        if self.malware is not None and not self.storage.overlay:
            from revive import malware
            steps.append(("Looking for malware", lambda s: malware.check(s, s.malware)))
        if self.storage.overlay:             # the copy has no hardware of its own
            steps = [s for s in steps if s[1] not in (hardware.check, hardware.check_disks, hardware.check_kernel_log)]
        try:
            for text, step in steps:
                self.progress(text)
                try:
                    step(self)
                except Exception as exc:      # one broken check must not end the diagnosis
                    self.notes.append(f"{text}: this step failed ({type(exc).__name__}: {clean(str(exc), 200)})")
                    self.runner.log.append({"argv": [text], "rc": -1, "stderr": traceback.format_exc()[-1500:]})
        finally:
            self.storage.close()
        self.notes += self.storage.notes
        self._rank()
        self.seconds = time.time() - self.started
        return self

    def _rank(self) -> None:
        """Mark findings that are results of another one, then sort."""
        def first(ids, **match):
            return next((f for f in self.findings if f.id in ids
                         and all(getattr(f, k) == v for k, v in match.items())), None)

        for f in self.findings:
            if f.id.startswith(("fs.", "linux.", "win.")) and f.severity == "critical" and f.disk:
                f.because = first(("hw.disk.failing", "hw.disk.read_errors"), disk=f.disk)
            if f.id.startswith("win.") and f.volume:
                f.because = f.because or first(("fs.corrupt",), volume=f.volume)
            if f.id in ("linux.fstab.missing_device", "linux.boot.wrong_root", "win.bcd.wrong_device"):
                f.because = f.because or first(("fs.unrecognized", "fs.superblock_damaged", "disk.gpt.destroyed",
                                                "disk.table.missing", "disk.partition.lost"))
            if f.id == "linux.fstab.missing_device" and not f.because:
                # A drive ID that changed or a broken EFI partition shows up here too.
                esp = first(("uefi.esp.damaged", "uefi.esp.missing"))
                root = first(("linux.boot.wrong_root",), target=f.target)
                causes = [esp if w in ("/boot/efi", "/efi") else root if w == "/" else None for w in f.about]
                f.because = causes[0] if causes and all(causes) else None
            if not f.because and f.id in ("linux.kernel.missing", "linux.initramfs.missing", "linux.grub.config_missing"):
                f.because = first(("linux.fstab.missing",), target=f.target)      # a /boot of its own isn't found without it
            if not f.because and f.id == "linux.initramfs.damaged":
                f.because = first(("fs.full",))
        self.findings.sort(key=lambda f: (SEVERITY_ORDER[f.severity], f.because is not None, -f.confidence))

    def locked(self) -> List[Volume]:
        return [v for v in self.storage.volumes if v.crypt and not v.crypt.opened]

    def unlocked(self) -> List[Volume]:
        return [v for v in self.storage.volumes if v.crypt and v.crypt.opened]

    # -- results --

    @property
    def headline(self) -> Optional[Finding]:
        return next((f for f in self.findings if f.severity != "info"), None)

    def to_dict(self) -> Dict[str, object]:
        return {
            "version": __version__, "started": int(self.started), "seconds": round(self.seconds, 1),
            "firmware": self.firmware, "read_only": all(d.locked for d in self.storage.disks),
            "disks": [{"name": d.name, "model": d.model, "size": d.size, "bus": d.bus, "driver": d.driver,
                       "table": d.table.kind, "health": d.smart,
                       "volumes": [{"name": v.name, "size": v.size, "type": v.fs.type, "label": v.fs.label,
                                    "uuid": v.fs.uuid, "damaged": v.fs.damaged} for v in self.storage.volumes
                                   if v.disk is d]}
                      for d in self.storage.disks],
            "systems": [{"kind": s.kind, "name": s.name, "volume": s.volume.name, "needs_uefi": s.needs_uefi,
                         "facts": s.facts} for s in self.systems],
            "media": self.media,
            "locked": [{"name": v.name, "kind": v.crypt.name} for v in self.locked()],
            "findings": [f.to_dict() for f in self.findings],
            "notes": self.notes,
            "commands": self.runner.log,
        }
