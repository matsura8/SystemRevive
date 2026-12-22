"""Runs external tools during diagnosis.

Diagnosis must not change target disks (PLAN.md §9), so only the programs
listed here can be started, and every call is recorded for the report.
"""
from __future__ import annotations

import os
import subprocess
import time
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence

# Program -> arguments that make it write to a disk. Anything not listed can't run.
READ_ONLY: Dict[str, Sequence[str]] = {
    "blkid": (),
    "blockdev": ("--setrw", "--flushbufs"),
    "btrfs": ("--repair", "rescue", "balance", "device"),
    "dmesg": ("-C", "-c", "--clear"),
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
MUST_HAVE = {"e2fsck": "-n", "fsck.fat": "-n", "xfs_repair": "-n"}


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
    words = set(argv[1:])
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
    if prog in MUST_HAVE and MUST_HAVE[prog] not in words:
        raise NotAllowed(f"{prog} needs {MUST_HAVE[prog]} during diagnosis")


class Runner:
    def __init__(self) -> None:
        self.log: List[Dict[str, object]] = []

    def run(self, *argv: str, timeout: float = 60) -> Result:
        check_allowed(argv)
        start = time.monotonic()
        env = dict(os.environ, LC_ALL="C", LANG="C")
        try:
            p = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True,
                               timeout=timeout, env=env)
            r = Result(list(argv), p.returncode, p.stdout.decode("utf-8", "replace"),
                       p.stderr.decode("utf-8", "replace"))
        except subprocess.TimeoutExpired:
            r = Result(list(argv), -1, timed_out=True)
        except OSError as exc:
            r = Result(list(argv), -1, err=str(exc))
        r.seconds = time.monotonic() - start
        self.log.append({"argv": r.argv, "rc": r.rc, "seconds": round(r.seconds, 2),
                         "timed_out": r.timed_out, "stderr": r.err[-400:]})
        return r


def missing_tool(name: str) -> Optional[str]:
    from shutil import which
    return None if which(name) else name
