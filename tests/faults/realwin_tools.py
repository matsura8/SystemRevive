"""Windows' own repair tools on a real, damaged Windows (revive/handoff.py). Three steps, in two containers:

    dev:   realwin_tools.py make uefi:index bios:index ...     break a copy, prepare the hand-off to a stand-in stick
    test:  realwin_tools.py run  uefi:index ...                the PC starts its recovery system, which does the work
    dev:   realwin_tools.py read uefi:index ...                read the results as after a restart
    test:  realwin_tools.py start uefi:index ...               does Windows start? (the broken one must not, where noted)

scripts/wintools.sh runs all of it.
"""
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import realwin
from disk import Image, loop_nodes, sh
from realwin_cases import S32, scribble, spare

HERE, STICK_ID, STICK_START = realwin.HERE, 0x0B1E55ED, 2048 * 512
OUT = "/src/out/winre"
FAULTS = {}                     # name -> (stops Windows, tasks expected, what must be reported, function)


def fault(name, stops, tasks, expect):
    def add(fn):
        FAULTS[name] = (stops, tasks, expect, fn)
        return fn
    return add


def swap(d, name):
    """Damage a Windows file but not the store's copy, which is the same file under a second name."""
    path = f"{d}/{S32}/{name}"
    with open(path, "rb") as f:
        data = f.read()
    os.unlink(path)
    with open(path, "wb") as f:
        f.write(data)
    scribble(path)


@fault("fine", False, "chkdsk store sfc", {"chkdsk": True, "store": True, "sfc": True})
def _(img, part):
    pass


@fault("dirty", False, "chkdsk", {"chkdsk": True})
def _(img, part):
    with img.dev(part) as dev:
        sh("ntfsfix", dev)


@fault("index", True, "chkdsk store sfc", {"chkdsk": True, "store": True, "sfc": True})
def _(img, part):
    """The list of files in System32 is overwritten; the files themselves are still there."""
    with img.dev(part) as dev:
        text = subprocess.run(["ntfsinfo", "-f", "-v", "-F", "/Windows/System32", dev], capture_output=True, text=True).stdout
        runs = re.findall(r"^\s+0x[0-9a-f]+\s+0x([0-9a-f]+)\s+0x([0-9a-f]+)$", text.split("$INDEX_ALLOCATION")[1].split("Dumping")[0], re.M)
        assert runs, text[:500]
        with open(dev, "r+b") as f:
            for at, n in runs:
                f.seek(int(at, 16) * 4096)
                f.write(os.urandom(int(n, 16) * 4096))


@fault("mft", True, "chkdsk store sfc", {"chkdsk": True, "store": True, "sfc": True})
def _(img, part):
    """The first records of the drive's table of files; NTFS has a second copy of these."""
    start = img.parts()[part].start
    bs = img.read(start, 512)
    img.write(start + struct.unpack_from("<Q", bs, 48)[0] * struct.unpack_from("<H", bs, 11)[0] * bs[13], os.urandom(4096))


@fault("files", True, "chkdsk store sfc", {"chkdsk": True, "store": True, "sfc": True})
def _(img, part):
    with img.mounted(part) as d:
        for name in ("services.exe", "drivers/cng.sys", "notepad.exe"):
            swap(d, name)


@fault("lost", False, "chkdsk store sfc", {"chkdsk": True, "store": False, "sfc": False})
def _(img, part):
    """Windows' store has no good copy either."""
    with img.mounted(part) as d:
        assert spare(d, "notepad.exe")
        scribble(f"{d}/{S32}/notepad.exe")


# The next ones need WINDOWS_ISO. "found": "lost" once more, after its results were read and the lost file was taken from the ISO.
@fault("found", False, "chkdsk store sfc", {"chkdsk": True, "store": True, "sfc": True})
def _(img, part):
    pass


def recovery_images(img, change):
    """On whatever partition: Windows moves it."""
    for n, p in img.parts().items():
        with img.dev(n) as dev:
            ntfs = sh("sh", "-c", f"blkid -p -o value -s TYPE {dev} || true").strip() == "ntfs"
        if not ntfs:
            continue
        with img.mounted(n) as d:
            for path in (f"{d}/Recovery/WindowsRE/Winre.wim", f"{d}/{S32}/Recovery/Winre.wim"):
                if os.path.exists(path):
                    change(path)


@fault("nowinre", True, "chkdsk store sfc", {"chkdsk": True, "store": True, "sfc": True})
def _(img, part):
    """No recovery system, and damaged files."""
    recovery_images(img, os.unlink)
    FAULTS["files"][3](img, part)


@fault("badwinre", True, "chkdsk store sfc", {"chkdsk": True, "store": True, "sfc": True})
def _(img, part):
    """A recovery system with a damaged spot in the middle, and a damaged drive: the ISO's goes to the stick."""
    recovery_images(img, lambda path: scribble(path, n=1 << 20))
    FAULTS["index"][3](img, part)


NEEDS_ISO = ("found", "nowinre", "badwinre")


def pause(img, part):
    """BitLocker: Windows pauses the protection, as it does before a firmware update. "paused" goes on from this disk."""
    with img.mounted(part) as d:
        with open(f"{d}/revive.cmd", "a", newline="\r\n") as f:
            f.write("if exist C:\\revive-paused exit\necho x> C:\\revive-paused\nmanage-bde -protectors -disable C: -rebootcount 0\n"
                    ">COM1 echo REVIVE-BEGUN %errorlevel%\nshutdown /s /f /t 3\n")


@fault("paused", False, "chkdsk store sfc", {"chkdsk": True, "store": True, "sfc": True})
def _(img, part):
    """BitLocker with paused protection: the recovery system needs no key."""


def begin_update(feature, then):
    """Windows itself begins an update that needs a restart."""
    def damage(img, part):
        with img.mounted(part) as d:
            with open(f"{d}/revive.cmd", "a", newline="\r\n") as f:
                f.write('start "" /b cmd /c C:\\revive-update.cmd\n')       # a service has only 30 seconds
            with open(f"{d}/revive-update.cmd", "w", newline="\r\n") as f:
                f.write(BEGIN.replace("@FEATURE@", feature).replace("@THEN@", then))
    return damage


# "seed": Windows is shut down; started again, it finishes its update. "update" goes on from this disk.
# "stuck": the power fails, and Windows can't start any more, because the feature is a hypervisor, which doesn't run in this
# virtual machine. Its NTFS journal isn't finished; only the kernel in the ISO can do that, so tests/vm/test_windows_tools.py goes on.
FAULTS["pause"] = (False, "", None, lambda img, part: pause(img, part))
FAULTS["seed"] = (False, "", None, begin_update("SMB1Protocol", "shutdown /s /f /t 3"))
FAULTS["stuck"] = (False, "", None, begin_update("VirtualMachinePlatform", "exit"))


@fault("update", False, "chkdsk revert", {"chkdsk": True, "revert": True})
def _(img, part):
    pass


@fault("again", False, "chkdsk", {"chkdsk": True})
def _(img, part):
    """The drive from "dirty", which Windows has just corrected. SystemRevive writes to it again; chkdsk must find nothing."""


START_FROM = {"paused": "pause", "update": "seed", "found": "lost", "again": "dirty"}
BEGIN = """@echo off
if exist C:\\revive-begun goto state
echo x> C:\\revive-begun
dism /online /english /enable-feature /featurename:@FEATURE@ /all /norestart /quiet
>COM1 echo REVIVE-BEGUN %errorlevel%
@THEN@
exit
:state
for /f "tokens=3" %%s in ('dism /online /english /get-featureinfo /featurename:@FEATURE@ ^| find "State"') do >COM1 echo REVIVE-FEATURE %%s
"""


def paths(name):
    fw, what = name.split(":")
    return fw, what, f"{HERE}/tools-{fw}-{what}.raw", f"{HERE}/tools-{fw}-{what}-stick.raw", f"{HERE}/tools-{fw}-{what}-broken.raw"


ISO = os.environ.get("WINDOWS_ISO", "")


def scan(disk, fw, reported=None):
    os.environ.setdefault("REVIVE_LIVE_ROOT", "/fixtures/live")
    from revive import winmedia
    from revive.scan import Scan
    s = Scan(images=[disk], firmware=fw[:4], reported=reported, keys=realwin.keys(disk, fw))
    s.media = winmedia.look(ISO)
    return s.run()


def make(name):
    from revive import bcd, handoff
    fw, what, disk, stick, broken = paths(name)
    for p in (disk, stick, broken, f"{disk}.type"):
        if os.path.exists(p):
            os.unlink(p)
    realwin.copy_pc(f"{HERE}/tools-{fw}-{START_FROM[what]}.raw" if what in START_FROM else f"{HERE}/{fw}.raw", disk, fw)
    img = realwin.image(disk, fw)
    FAULTS[what][3](img, realwin.windows_part(img))
    realwin.copy_pc(disk, broken, fw)
    if what in ("seed", "stuck", "pause"):
        return {"tasks": ""}
    sh("truncate", "-s", "3G", stick)
    subprocess.run(["sfdisk", "-q", "--no-reread", stick], check=True, text=True,
                   input=f"label: dos\nlabel-id: {STICK_ID:#x}\n3 : start={STICK_START // 512}, type=7\n")
    with Image(stick).dev(3) as dev:
        sh("mkfs.ntfs", "-Q", "-F", "-L", "REVIVE-DATA", dev)
    s = scan(disk, fw)
    if what == "found":                            # what the stick remembers from "lost"
        from revive import repair as engine
        with Image(disk.replace("found", "lost-stick")).mounted(3) as base:
            known = {k: v for k, v in handoff.lost_files(base).items()}
        s = scan(disk, fw, known)
        assert [f.id for f in s.findings if f.severity != "info"] == ["win.component_store.damaged"], s.findings
        trial = engine.try_repairs(s, media=ISO)
        print(name, engine.describe(trial), trial.failed, flush=True)
        engine.commit(trial, f"{disk}.undo")
        trial.close()
        s = scan(disk, fw, known)
        assert not [f.id for f in s.findings if f.severity != "info"], s.findings
    job = next((j for j in handoff.jobs(s) if not handoff.refusal(s, j)), None)
    found = [f.id for f in s.findings if f.severity != "info"]
    if not job:
        return {"found": found, "problem": [handoff.refusal(s, j) for j in handoff.jobs(s)] or "no job"}
    if what == "again":
        job.tasks = ["chkdsk"]
    start = time.time()
    with Image(stick).mounted(3) as base:
        try:
            if ISO:                                # the hand-off looks for it on the stick
                sh("mkdir", "-p", f"{base}/iso")
                sh("mount", "-o", "loop,ro", ISO, f"{base}/iso")
            handoff.prepare(s, job, base, bcd.Place("", "", STICK_START, STICK_ID))
        except handoff.Cannot as exc:
            return {"found": found, "problem": str(exc)}
        finally:
            if ISO:
                sh("umount", f"{base}/iso")
                os.rmdir(f"{base}/iso")
        with open(handoff.folders(base)[0] + "/job.json") as f:
            lent = json.load(f)["recovery"].get("lent", "")
        there = sorted(os.listdir(f"{base}/winre"))
        if job.locked and "winre.wim" in there:    # then Windows' recovery system asks for the key
            shutil.copy(f"{HERE}/{fw}.key.json", f"{disk}.type")
        found += [f"lent to {'the drive' if lent else 'the stick' if 'winre.wim' in there else 'nobody'}"] if what in NEEDS_ISO else []
    return {"found": found, "tasks": " ".join(job.tasks), "prepared": round(time.time() - start)}


def wait_for(vm, pattern, limit):
    end = time.time() + limit
    while time.time() < end and vm.proc.poll() is None:
        m = re.search(pattern, vm.text())
        if m:
            return m.group(1)
        time.sleep(1)
    return None


def run(name):
    import winvm
    fw, what, disk, stick, _ = paths(name)
    if what in ("seed", "stuck", "pause"):
        vm, start = winvm.Machine(disk, fw[:4], write=True, mem=4096, cpus=6, board=realwin.board(disk, fw)), time.time()
        try:
            code = wait_for(vm, r"REVIVE-BEGUN (\d+)", 900)
            if what in ("seed", "pause"):
                vm.proc.wait(600)
            time.sleep(10)
            return {"ended": code == ("0" if what == "pause" else "3010"), "code": code, "seconds": round(time.time() - start)}
        finally:
            vm.close()                             # like pulling the plug
    vm, start = winvm.Machine(disk, fw[:4], write=True, stick=stick, once=True, mem=4096, cpus=6, board=realwin.board(disk, fw)), time.time()
    seen, key = [], ""
    if os.path.exists(f"{disk}.type"):
        with open(f"{disk}.type") as f:
            key = json.load(f)["recovery"]
    try:
        while time.time() - start < 1500 and vm.proc.poll() is None:
            time.sleep(2)
            if key and time.time() - start > 30:
                seen = (seen + [vm.still(f"{OUT}/{fw}-{what}-key.png")])[-6:]
                if len(seen) == 6 and len(set(seen)) <= 2:         # the question: only the cursor blinks
                    vm.type(key + "\n")
                    key = ""
            if int(time.time() - start) % 60 < 2:
                try:
                    vm.picture(f"{OUT}/{fw}-{what}-run.png")
                except (RuntimeError, OSError):
                    pass
        return {"ended": vm.proc.poll() is not None, "seconds": round(time.time() - start)}
    finally:
        vm.close()


def read(name):
    from revive import handoff
    fw, what, disk, stick, _ = paths(name)
    s = scan(disk, fw)
    if what in ("seed", "stuck", "pause"):
        return {"after": [f.id for f in s.findings if f.severity != "info"], "stick": [], "entry_left": [False, False]}
    with Image(stick).mounted(3) as base:
        r = handoff.finish(s, base)
        again = handoff.finish(s, base)
        left = sorted(os.listdir(f"{base}/winre"))
        folder = handoff.folders(base)[0]
        sh("rm", "-rf", f"{OUT}/log-{fw}-{what}")
        sh("cp", "-r", folder, f"{OUT}/log-{fw}-{what}")
    after = scan(disk, fw)
    for line in handoff.report_lines(r):
        print(f"{name}: {line}", flush=True)
    with open(f"{OUT}/log-{fw}-{what}/job.json") as f:
        info = json.load(f)
    by_id = {handoff.volume_id(v): v for v in after.storage.volumes if v.part}
    entry = handoff._left(after, by_id[info["boot"]], info)
    old, same = info["recovery"], None
    if old.get("lent"):
        with handoff._opened(after) as storage:
            same = not any(v.root and v.root.exists(old["lent"]) for v in storage.volumes)
    elif old:                                      # the PC's own recovery system must be what it was, to the byte
        with handoff._opened(after) as storage:
            wim = next(v for v in storage.volumes if v.name == by_id[old["volume"]].name).root.resolve(old["path"])
            same = os.path.getsize(wim) == old["size"] and handoff._digest(wim, old["size"]) == old["sha256"]
    return {"results": {x["task"]: x["ok"] for x in r["results"]} if r else None, "codes": {x["task"]: x["code"] for x in r["results"]} if r else None, "notes": r and r["notes"], "again": again, "stick": left,
            "entry_left": list(entry), "image_back": same, "after": [f.id for f in after.findings if f.severity != "info"]}


def start(name):
    import winvm
    fw, what, disk, _, broken = paths(name)
    if what in ("seed", "stuck", "update"):
        vm, begun = winvm.Machine(disk, fw[:4], cpus=6, board=realwin.board(disk, fw)), time.time()
        try:
            state = wait_for(vm, r"REVIVE-(?!BEGUN)\w+ (\w+)", 120 if what == "stuck" else 600)
            vm.picture(f"{OUT}/{fw}-{what}-fixed.png")
            return {"up": [bool(state), round(time.time() - begun)], "feature": state}
        finally:
            vm.close()
    with ThreadPoolExecutor(2) as pool:
        fixed = pool.submit(winvm.boot, disk, fw[:4], f"{OUT}/{fw}-{what}-fixed", 240, board=realwin.board(disk, fw))
        old = pool.submit(winvm.boot, broken, fw[:4], f"{OUT}/{fw}-{what}-broken", 60, board=realwin.board(broken, fw)) if FAULTS[what][0] else None
        return {"up": fixed.result(), "broken_up": old.result() if old else None}


def verdict(name, r):
    stops, tasks, expect, _ = FAULTS[name.split(":")[1]]
    bad = [f"{k}: {r.get(k)}" for k, want in (("tasks", tasks), ("results", expect), ("again", None), ("entry_left", [False, False]),
                                              ("ended", True)) if r.get(k) != want]
    if name.endswith(":seed") and "win.update.pending" not in r.get("after", []):
        bad.append("the unfinished update isn't noticed")
    if r.get("feature") != {"seed": "Enabled", "update": "Disabled"}.get(name.split(":")[1]):
        bad.append(f"the feature is {r.get('feature')}")
    if name.endswith(":again") and r.get("codes") != {"chkdsk": 0}:
        bad.append("chkdsk found errors after SystemRevive wrote to the drive")
    if r.get("image_back") is False:
        bad.append("the recovery system isn't what it was")
    if any("wim" in x or "sdi" in x for x in r.get("stick", ["wim"])):
        bad.append("the copy is still on the stick")
    if (r.get("up") or [False])[0] == name.endswith(":stuck"):
        bad.append("Windows starts" if r["up"][0] else "Windows doesn't start")
    if stops and (r.get("broken_up") or [True])[0]:
        bad.append("the broken one starts, too")
    return bad


if __name__ == "__main__":
    loop_nodes()
    step, names = sys.argv[1], sys.argv[2:]
    path = f"{OUT}/tools.json"
    done = json.load(open(path)) if os.path.exists(path) else {}
    with realwin.volume():
        with ThreadPoolExecutor({"make": 6, "read": 6, "run": 5, "start": 5}[step]) as pool:
            for name, r in zip(names, pool.map(globals()[step], names)):
                done[name] = {**({} if step == "make" else done.get(name, {})), **r}
                print(step, name, json.dumps(r), flush=True)
    with open(path, "w") as f:
        json.dump(done, f, indent=1)
    if step == "start":
        bad = {n: verdict(n, done[n]) for n in names}
        for n, b in bad.items():
            print("PASS" if not b else "FAIL", n, "; ".join(b))
        sys.exit(any(bad.values()))
