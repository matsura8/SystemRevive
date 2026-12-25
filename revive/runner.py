"""Runs external tools during diagnosis and repair.

Diagnosis must not change target disks (PLAN.md §9), so only the programs
listed here can be started, and every call is recorded for the report. Repairs
may use tools that write, but only on devices of the trial copy (overlay.py).
"""
from __future__ import annotations

import os
import re
import subprocess
import time
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence

# Program -> arguments that make it write to a disk. Anything not listed can't run.
READ_ONLY: Dict[str, Sequence[str]] = {
    "blkid": (),
    "blockdev": ("--setrw", "--flushbufs"),
    "clamscan": ("--remove", "--move", "--copy", "--log", "-l"),
    "btrfs": ("--repair", "rescue", "balance", "device"),
    "cryptsetup": ("--persistent", "--refresh", "--allow-discards", "--header", "--header-backup-file"),
    "dislocker": (),
    "dmesg": ("-C", "-c", "--clear"),
    "dmsetup": ("--showkeys",),
    "e2fsck": ("-y", "-p", "-a", "-D"),
    "efibootmgr": ("-c", "-C", "-B", "-o", "-n", "-N", "-O", "-a", "-A", "-t", "-T"),
    "fsck.fat": ("-a", "-r", "-w", "-y"),
    "journalctl": ("--vacuum-size", "--vacuum-time", "--rotate", "--flush"),
    "losetup": (),
    "lsblk": (),
    "lvm": ("lvremove", "vgremove", "pvremove", "lvcreate", "vgcreate", "pvcreate"),
    "mdadm": ("--create", "--zero-superblock", "--grow", "--add", "--remove", "--fail"),
    "mount": ("rw", "remount"),
    "ntfs-3g": ("rw", "remove_hiberfile", "recover"),
    "smartctl": ("-s", "-t", "-o", "-S"),
    "umount": (),
    "xfs_repair": ("-L",),
}
# Tools that repair unless told not to: the flag that must be there.
MUST_HAVE = {"e2fsck": "-n", "fsck.fat": "-n", "xfs_repair": "-n", "dislocker": "-r"}


class NotAllowed(RuntimeError):
    """A diagnosis step tried to start a tool in a way that could write."""


@dataclass
class Result:
    argv: List[str]
    rc: int
    out: str = ""
    err: str = ""
    timed_out: bool = False
    seconds: float = 0.0

    @property
    def ok(self) -> bool:
        return self.rc == 0


def check_allowed(argv: Sequence[str]) -> None:
    prog = os.path.basename(argv[0])
    if prog not in READ_ONLY:
        raise NotAllowed(f"{prog} is not on the diagnosis allow-list")
    words = set(argv[1:]) | {a.split("=")[0] for a in argv[1:] if a.startswith("--")}
    for i, arg in enumerate(argv[1:-1], 1):
        if arg == "-o":  # mount options: check each one
            words.update(argv[i + 1].split(","))
    bad = words.intersection(READ_ONLY[prog])
    if prog in ("mount", "ntfs-3g"):
        bad.discard("-o")
        if "ro" not in words and "--bind" not in words:
            bad.add("(missing ro)")
    if bad:
        raise NotAllowed(f"{prog}: refused {', '.join(sorted(bad))}")
    if prog == "cryptsetup":
        if argv[1] not in ("open", "close", "bitlkDump") or argv[1] == "open" and "--readonly" not in words:
            raise NotAllowed(f"cryptsetup: refused {argv[1]}" + (" without --readonly" if argv[1] == "open" else ""))
    if prog == "dmsetup" and argv[1] != "table":
        raise NotAllowed(f"dmsetup: refused {argv[1]}")
    if prog in MUST_HAVE and MUST_HAVE[prog] not in words:
        raise NotAllowed(f"{prog} needs {MUST_HAVE[prog]} during diagnosis")


class Runner:
    def __init__(self) -> None:
        self.log: List[Dict[str, object]] = []

    def check(self, argv: Sequence[str]) -> None:
        check_allowed(argv)

    def own(self, dev: str) -> None:
        """Called when a step made a new device from one it already had."""

    def run(self, *argv: str, timeout: float = 60, wrap: Optional[Callable[[List[str]], List[str]]] = None,
            secret: Optional[str] = None) -> Result:
        """wrap: puts the program into a sandbox (malware.py). secret: a key for its input; it isn't recorded."""
        self.check(argv)
        start = time.monotonic()
        env = dict(os.environ, LC_ALL="C", LANG="C")
        if os.path.basename(argv[0]) == "cryptsetup" and not os.path.isdir("/run/udev/data"):
            env["DM_DISABLE_UDEV"] = "1"
        given = {"stdin": subprocess.DEVNULL} if secret is None else {"input": secret.encode()}
        try:
            p = subprocess.run(wrap(list(argv)) if wrap else argv, capture_output=True, **given,
                               timeout=timeout, env=env)
            r = Result(list(argv), p.returncode, p.stdout.decode("utf-8", "replace"),
                       p.stderr.decode("utf-8", "replace"))
        except subprocess.TimeoutExpired as exc:
            r = Result(list(argv), -1, (exc.stdout or b"").decode("utf-8", "replace"), timed_out=True)
        except OSError as exc:
            r = Result(list(argv), -1, err=str(exc))
        r.seconds = time.monotonic() - start
        self.log.append({"argv": r.argv, "rc": r.rc, "seconds": round(r.seconds, 2),
                         "timed_out": r.timed_out, "stderr": r.err[-400:]})
        return r


# Programs a repair may start. They can write, so check() looks at the devices.
REPAIR = {"blkid", "btrfs", "cryptsetup", "dmsetup", "e2fsck", "fsck.fat", "grub-install", "losetup", "lvm", "mkfs.fat", "mount", "ntfs-3g",
          "ntfsfix", "tune2fs", "umount", "unshare", "xfs_repair"}


class RepairRunner(Runner):
    """Tools for repairs. No argument may name a device outside the trial copy;
    the real disks are locked in the kernel as well."""

    def __init__(self, devices: Sequence[str]) -> None:
        super().__init__()
        self.devices = {os.path.realpath(d) for d in devices}

    def own(self, dev: str) -> None:
        self.devices.add(os.path.realpath(dev))

    def check(self, argv: Sequence[str]) -> None:
        prog = os.path.basename(argv[0])
        if prog not in REPAIR:
            raise NotAllowed(f"{prog} is not on the repair allow-list")
        if prog == "dmsetup":
            check_allowed(argv)
        if prog == "cryptsetup":                 # opens and closes drives; never changes keys or headers
            words = {a.split("=")[0] for a in argv[1:]}
            if argv[1] not in ("open", "close", "bitlkDump") or words.intersection(READ_ONLY[prog]):
                raise NotAllowed(f"cryptsetup: refused {' '.join(argv[1:3])}")
            if argv[1] == "close" and os.path.realpath(f"/dev/mapper/{argv[-1]}") not in self.devices:
                raise NotAllowed(f"cryptsetup: {argv[-1]} is not part of the trial copy")
        for arg in argv[1:]:
            for dev in re.findall(r"(?:^|(?<=[=,]))/dev/[^,]*", arg):
                if os.path.realpath(dev) not in self.devices:
                    raise NotAllowed(f"{prog}: {dev} is not part of the trial copy")


def missing_tool(name: str) -> Optional[str]:
    from shutil import which
    return None if which(name) else name
