"""What is broken in the real Windows. Each entry must stop it from starting, and the repair must bring it back."""
import os
import sys
import time

import realwin
from disk import sh

S32 = "Windows/System32"
CASES = {}


def case(name, part, firmwares=("uefi", "bios")):
    """part: "boot", "windows" or "disk" (then the function gets the image)"""
    def add(fn):
        CASES[name] = (part, firmwares, fn)
        return fn
    return add


def store(d):
    return next(p for p in (f"{d}/EFI/Microsoft/Boot/BCD", f"{d}/Boot/BCD") if os.path.exists(p))


def spare(d, name):
    """The store's own copy of a System32 file, the same file under a second name."""
    want = os.stat(f"{d}/{S32}/{name}").st_ino
    top = f"{d}/Windows/WinSxS"
    for part in os.listdir(top):
        p = f"{top}/{part}/{name.rsplit('/', 1)[-1]}"
        if part.startswith("amd64") and os.path.exists(p) and os.stat(p).st_ino == want:
            return p
    raise AssertionError(f"no second name for {name}")


def scribble(path, at=None, n=4096):
    size = os.path.getsize(path)
    with open(path, "r+b") as f:
        f.seek(size // 2 if at is None else at)
        f.write(os.urandom(min(n, size)))


@case("bcd-gone", "boot")
def _(d):
    os.unlink(store(d))


@case("bcd-garbage", "boot")
def _(d):
    scribble(store(d), 0, 1 << 20)
    for end in (".LOG", ".LOG1", ".LOG2"):        # Windows would recover the file from these
        if os.path.exists(store(d) + end):
            scribble(store(d) + end, 0, 1 << 20) if os.path.getsize(store(d) + end) else None


@case("bcd-names-another-partition", "disk", ("uefi",))
def _(img):
    sh("sgdisk", "-u", f"{realwin.windows_part(img)}:R", img.path)        # as after cloning to another disk


@case("disk-has-a-new-id", "disk")
def _(img):
    if img.read(450, 1) == b"\xee":
        sh("sgdisk", "-G", img.path)
    else:
        img.write(440, os.urandom(4))


@case("boot-manager-gone", "boot")
def _(d):
    for p in (f"{d}/bootmgr", f"{d}/EFI/Microsoft/Boot/bootmgfw.efi", f"{d}/EFI/Boot/bootx64.efi", f"{d}/EFI/BOOT/BOOTX64.EFI"):
        if os.path.exists(p):
            os.unlink(p)


@case("boot-manager-damaged", "boot", ("uefi",))
def _(d):
    for p in (f"{d}/EFI/Microsoft/Boot/bootmgfw.efi", f"{d}/EFI/BOOT/BOOTX64.EFI"):
        scribble(p)


@case("boot-partition-formatted", "disk")
def _(img):
    boot = next(p for p in img.parts().values() if p.is_esp or p.active)
    with img.dev(boot.number) as dev:
        sh(*(("mkfs.fat", "-F", "32") if boot.is_esp else ("mkfs.ntfs", "-Q", "-F")), dev)


@case("boot-partition-overwritten", "disk", ("uefi",))
def _(img):
    img.write(next(p for p in img.parts().values() if p.is_esp).start, os.urandom(16 << 20))


@case("winload-gone", "windows")
def _(d):
    for n in ("winload.efi", "winload.exe"):
        os.unlink(f"{d}/{S32}/{n}")


@case("winload-damaged-in-the-store-too", "windows", ("uefi",))
def _(d):
    spare(d, "winload.efi")                       # one file with two names, so this hits both
    sh("truncate", "-s", "0", f"{d}/{S32}/winload.efi")


@case("kernel-gone", "windows")
def _(d):
    os.unlink(f"{d}/{S32}/ntoskrnl.exe")


@case("kernel-damaged-in-the-store-too", "windows")
def _(d):
    spare(d, "ntoskrnl.exe")
    scribble(f"{d}/{S32}/ntoskrnl.exe", n=65536)


@case("ntdll-empty", "windows")
def _(d):
    spare(d, "ntdll.dll")
    sh("truncate", "-s", "0", f"{d}/{S32}/ntdll.dll")


@case("many-core-files-gone", "windows", ("uefi",))
def _(d):
    for n in ("smss.exe", "csrss.exe", "wininit.exe", "services.exe", "lsass.exe", "winlogon.exe", "kernel32.dll"):
        os.unlink(f"{d}/{S32}/{n}")


@case("disk-driver-file-gone", "windows")
def _(d):
    os.unlink(f"{d}/{S32}/drivers/disk.sys")


@case("disk-driver-off", "windows")
def _(d):
    from revive.checks.windows import hivex_open
    h = hivex_open(f"{d}/{realwin.CONFIG}/SYSTEM", write=True)
    node = h.root()
    for k in ("ControlSet001", "Services", "disk"):
        node = h.node_get_child(node, k)
    h.node_set_value(node, {"key": "Start", "t": 4, "value": b"\4\0\0\0"})
    h.commit(None)


NEEDS_ISO = []


def lose(d, name):
    """Damage a file and its spare copies. Usually it's one file with two names; the packed copies are deleted."""
    path = spare(d, name)
    scribble(path, n=65536)
    backup = f"{d}/Windows/WinSxS/Backup"
    for n in os.listdir(backup):
        if f"_{name.lower()}_" in n.lower():
            os.unlink(f"{backup}/{n}")
    return path


@case("core-files-damaged-everywhere", "windows")
def _(d):
    for n in ("services.exe", "ntoskrnl.exe", "winlogon.exe"):
        lose(d, n)


@case("core-files-gone-everywhere", "windows")
def _(d):
    for n in ("lsass.exe", "smss.exe", "kernel32.dll"):
        os.unlink(lose(d, n))
        os.unlink(f"{d}/{S32}/{n}")


NEEDS_ISO += ["core-files-damaged-everywhere", "core-files-gone-everywhere"]


@case("nothing-broken", "windows")
def _(d):
    pass


def shared(path):
    """{offset: place on the volume} of every 4 KB block with data."""
    sh("sync", "-f", path)
    out = {}
    for line in sh("filefrag", "-e", "-b4096", path).splitlines():
        cells = [c.strip() for c in line.split(":")]
        if cells[0].isdigit() and "unwritten" not in line:
            first, place, count = int(cells[1].split("..")[0]), int(cells[2].split("..")[0]), int(cells[3])
            out.update(zip(range(first, first + count), range(place, place + count)))
    return out


def same(a, b):
    """Are two copies equal? Blocks they share needn't be read."""
    if os.path.getsize(a) != os.path.getsize(b):
        return False
    x, y = shared(a), shared(b)
    with open(a, "rb") as f, open(b, "rb") as g:
        for n in x.keys() | y.keys():
            if x.get(n) != y.get(n):
                f.seek(n * 4096)
                g.seek(n * 4096)
                if f.read(4096) != g.read(4096):
                    return False
    return True


def one(job):
    firmware, name = job
    part, _, fn = CASES[name]
    base, broken, fixed = (f"{realwin.HERE}/{x}.raw" for x in (firmware, f"{firmware}-{name}-broken", f"{firmware}-{name}-fixed"))
    for p in (broken, fixed):
        if os.path.exists(p):
            os.unlink(p)
    realwin.copy_pc(base, broken, firmware)
    img, start, keys = realwin.image(broken, firmware), time.monotonic(), realwin.keys(broken, firmware)
    if part == "disk":
        fn(img)
    else:
        number = realwin.windows_part(img) if part == "windows" else \
            next(p.number for p in img.parts().values() if p.is_esp or p.active)
        with img.mounted(number) as d:
            fn(d)
    realwin.copy_pc(broken, fixed, firmware)
    trial, before, after = realwin.repair(fixed, firmware[:4], f"{realwin.HERE}/undo-{firmware}-{name}", keys)
    bad = lambda scan: [f"{f.id}: {f.detail}"[:160] for f in scan.findings if f.severity == "critical"]            # noqa: E731
    out = {"found": bad(before), "steps": [[s.playbook.id, s.risk, s.done] for s in trial.steps], "left": bad(after),
           "failed": [[x["id"], x["why"]] for x in trial.failed], "problem": trial.problem}
    if trial.steps:
        from revive import undo
        realwin.copy(fixed, f"{fixed}.keep")
        undo.Session.load(trial.session.folder).undo(undo.disk_list([fixed]))
        out["undo_exact"] = same(fixed, broken)
        os.replace(f"{fixed}.keep", fixed)
    out["seconds"] = round(time.monotonic() - start)
    print(name, out["seconds"], "s", file=sys.stderr, flush=True)
    return name, out


def run(firmware, names, side_by_side=9):
    from concurrent.futures import ProcessPoolExecutor
    names = names or [n for n, c in CASES.items() if firmware[:4] in c[1] and (n not in NEEDS_ISO or os.environ.get("WINDOWS_ISO"))]
    with ProcessPoolExecutor(side_by_side) as pool:
        return dict(pool.map(one, [(firmware, n) for n in names]))
