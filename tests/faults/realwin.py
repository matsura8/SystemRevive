"""Faults in a real Windows: break it, repair it, start it (test_real_windows.py).

    realwin.py prepare <bare disk> <disk>    a Windows from make-windows.sh gets boot files and a signal
    realwin.py faults <uefi|bios> [names]    break and repair copies of the prepared Windows

A Windows of another build can have a name like uefi26300. Faults that need a Windows ISO are only tried if WINDOWS_ISO names one.

Everything lies on an XFS volume in one file, where a copy of a 48 GB disk takes no time and no space.
"""
import contextlib
import json
import os
import struct
import subprocess
import sys

sys.path[:0] = [os.path.dirname(os.path.abspath(__file__)), os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")]
from disk import Image, loop_nodes, sh                  # noqa: E402

VOLUME, HERE = os.environ.get("REALWIN_VOLUME", "/fixtures/realwin.xfs"), "/realwin"
SIGNAL = "SYSTEMREVIVE-WINDOWS-IS-UP"
CONFIG = "Windows/System32/config"


@contextlib.contextmanager
def volume(write=True):
    """Only one container may have it open at a time."""
    if not os.path.exists(VOLUME):
        sh("truncate", "-s", "200G", VOLUME)
        sh("mkfs.xfs", "-q", "-m", "reflink=1", VOLUME)
    os.makedirs(HERE, exist_ok=True)
    sh("mount", "-o", "loop" + ("" if write else ",ro,norecovery"), VOLUME, HERE)
    try:
        yield HERE
    finally:
        sh("umount", HERE)


def copy(a, b):
    sh("cp", "--reflink=auto", "--sparse=always", a, b)


def image(path, fw):
    """A guest's disk. "uefi-tpm" (realwin_tpm.py) has BitLocker; what is behind it is then in its place."""
    if "tpm" not in fw:
        return Image(path)
    import sealed
    with open(f"{HERE}/{fw}.key.json") as f:
        return sealed.Sealed(path, windows_part(Image(path)), json.load(f)["recovery"], "bitlocker")


def keys(path, fw):
    if "tpm" not in fw:
        return None
    import sealed
    return sealed.key_of(image(path, fw))


def board(path, fw):
    """The folder with the TPM and the firmware settings that belong to a disk."""
    return path + ".board" if "tpm" in fw else ""


def copy_pc(a, b, fw):
    copy(a, b)
    if board(b, fw):
        sh("cp", "-rT", board(a, fw), board(b, fw))              # always the same few files


def windows_part(img):
    return max(img.parts().values(), key=lambda p: p.size).number


def repair(path, firmware, undo="", keys=None):
    """Diagnose, repair and write: (trial, findings before, findings after)."""
    os.environ.setdefault("REVIVE_LIVE_ROOT", "/fixtures/live")
    from revive import repair as engine
    from revive.scan import Scan
    before = Scan(images=[path], firmware=firmware, keys=keys).run()
    trial = engine.try_repairs(before, media=os.environ.get("WINDOWS_ISO", ""))
    try:
        if trial.steps:
            engine.commit(trial, undo or f"{path}.undo")
    finally:
        trial.close()
    after = Scan(images=[path], firmware=firmware, keys=keys).run()
    return trial, before, after


def add_signal(root):
    """A service that writes to the serial port, and a clean shutdown at the end of Windows' setup."""
    from revive.checks.windows import hivex_open
    h = hivex_open(f"{root}/{CONFIG}/SYSTEM", write=True)
    services = h.node_get_child(h.node_get_child(h.root(), "ControlSet001"), "Services")
    node = h.node_add_child(services, "ReviveSignal")
    text = lambda s: (s + "\0").encode("utf-16-le")                                            # noqa: E731
    h.node_set_values(node, [
        {"key": "Type", "t": 4, "value": struct.pack("<I", 0x10)}, {"key": "Start", "t": 4, "value": struct.pack("<I", 2)},
        {"key": "ErrorControl", "t": 4, "value": struct.pack("<I", 0)}, {"key": "ObjectName", "t": 1, "value": text("LocalSystem")},
        {"key": "ImagePath", "t": 2, "value": text("%SystemRoot%\\system32\\cmd.exe /c C:\\revive.cmd")}])
    h.commit(None)
    with open(f"{root}/revive.cmd", "w", newline="\r\n") as f:
        f.write(f"@echo off\necho {SIGNAL}> COM1\n")
    os.makedirs(f"{root}/Windows/Setup/Scripts", exist_ok=True)
    with open(f"{root}/Windows/Setup/Scripts/SetupComplete.cmd", "w", newline="\r\n") as f:
        f.write("@echo off\necho SETUP-COMPLETE> COM1\npowercfg /h off\nshutdown /s /f /t 40\n")


def prepare(bare, path):
    copy(bare, path)
    img = Image(path)
    with img.mounted(windows_part(img)) as root:
        add_signal(root)
    trial, _, after = repair(path, "bios" if "bios" in path else "uefi")
    print([s.playbook.id for s in trial.steps], [f.id for f in after.findings])


if __name__ == "__main__":
    loop_nodes()
    if sys.argv[1] == "prepare":
        with contextlib.nullcontext() if sys.argv[3].startswith("/") else volume():
            prepare(sys.argv[2], os.path.join(HERE, sys.argv[3]))
    else:
        from realwin_cases import run
        with volume():
            done = run(sys.argv[2], sys.argv[3:])
            path = f"{HERE}/{sys.argv[2]}.json"
            old = json.load(open(path)) if len(sys.argv) > 3 and os.path.exists(path) else {}
            with open(path, "w") as f:
                json.dump({**old, **done}, f)
            print(json.dumps(done, indent=1))
