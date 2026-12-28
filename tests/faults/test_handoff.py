"""Handing over to Windows' own tools, on stand-in disks: what is prepared, taken back, and refused.
What the tools then really do is tested by realwin_tools.py."""
import contextlib
import hashlib
import json
import os

import shutil
import subprocess

import pytest

import sealed
from cases import CASES, base_image, make
from disk import Image, loop_nodes, sh
from revive import bcd, handoff
from revive.scan import Scan

os.environ.setdefault("REVIVE_LIVE_ROOT", "/fixtures/live")
STICK = bcd.Place("", "", 1 << 20, 0x0B1E55ED)


def recovery_system(folder, where):
    """A small image file with what a real one has at the places that matter."""
    top = f"{folder}/image"
    os.makedirs(f"{top}/Windows/System32", exist_ok=True)
    with open(f"{top}/Windows/System32/winpeshl.ini", "w") as f:
        f.write("[LaunchApp]\r\nAppPath=X:\\sources\\recovery\\recenv.exe\r\n")
    with open(f"{top}/Windows/System32/big.dll", "wb") as f:
        f.write(os.urandom(1 << 20))
    os.makedirs(where, exist_ok=True)
    sh("wimlib-imagex", "capture", top, f"{where}/Winre.wim", "Windows Recovery", "--boot")
    with open(f"{where}/boot.sdi", "wb") as f:
        f.write(b"$SDI0001" + bytes(4088))


@pytest.fixture
def pc(tmp_path):
    """(disk image, folder that stands for the stick); the recovery system is on the Windows drive."""
    loop_nodes()
    c = next(c for c in CASES if c.id == "ntfs-dirty")
    disk = str(tmp_path / "disk.raw")

    base_image(c.base)
    make(c, disk)
    with Image(disk).mounted(3) as d:
        recovery_system(str(tmp_path), f"{d}/Recovery/WindowsRE")
    stick = tmp_path / "stick"
    stick.mkdir()
    return disk, str(stick)


def scan(disk):
    return Scan(images=[disk], firmware="uefi").run()


@contextlib.contextmanager
def files(disk):
    with Image(disk).mounted(1) as esp, Image(disk).mounted(3) as win:
        yield esp, win


def digest(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def job_of(s):
    jobs = [j for j in handoff.jobs(s) if not handoff.refusal(s, j)]
    assert len(jobs) == 1, [handoff.refusal(s, j) for j in handoff.jobs(s)]
    return jobs[0]


def store(disk):
    with files(disk) as (esp, _):
        path = f"{os.path.dirname(disk)}/bcd"
        shutil.copy(f"{esp}/EFI/Microsoft/Boot/BCD", path)
    s = bcd.Store(path)
    return s, s.elements(s.all()[bcd.MANAGER])


def test_prepared_and_taken_back(pc):
    disk, stick = pc
    with files(disk) as (_, win):
        old = digest(f"{win}/Recovery/WindowsRE/Winre.wim")
    before = store(disk)[0].all().keys()
    s = scan(disk)
    job = job_of(s)
    assert job.tasks == ["chkdsk"] or "store" in job.tasks
    job.damaged = False                                          # else the copy on the stick is used, see below
    handoff.prepare(s, job, stick, STICK)
    with open(handoff.folders(stick)[0] + "/job.json") as f:
        info = json.load(f)
    _, manager = store(disk)
    assert manager[handoff.SEQUENCE] == [info["entry"]]
    with files(disk) as (_, win):
        wim = f"{win}/Recovery/WindowsRE/Winre.wim"
        assert digest(wim) != old
        text = subprocess.run(["wimlib-imagex", "extract", wim, "1", "/revive/repair.cmd", "--to-stdout"], capture_output=True).stdout.decode()
    assert os.path.basename(handoff.folders(stick)[0]) in text

    # Not started yet: nothing is cleaned up.
    r = handoff.finish(scan(disk), stick)
    assert r["waiting"] and not r["results"]

    # The boot manager took the entry off its list, but the recovery system never ran.
    with files(disk) as (esp, _):
        s2 = bcd.Store(f"{esp}/EFI/Microsoft/Boot/BCD")
        s2.drop(s2.all()[bcd.MANAGER], handoff.SEQUENCE)
        s2.save()
    r = handoff.finish(scan(disk), stick)
    assert not r["waiting"] and not r["results"] and "didn't run" in r["notes"][0] and len(r["notes"]) == 1, r
    with files(disk) as (_, win):
        assert digest(f"{win}/Recovery/WindowsRE/Winre.wim") == old
    after, manager = store(disk)
    assert after.all().keys() == before and handoff.SEQUENCE not in manager
    assert handoff.finish(scan(disk), stick) is None


def test_copy_on_the_stick_when_the_drive_is_damaged(pc, monkeypatch):
    disk, stick = pc
    with files(disk) as (_, win):
        old = digest(f"{win}/Recovery/WindowsRE/Winre.wim")
    s = scan(disk)
    job = job_of(s)
    assert job.damaged
    # A real disk, unlike an image file, can't be opened a second time while the trial copy holds it.
    monkeypatch.setattr(handoff, "_opened", lambda scan: pytest.fail("the disk was opened beside the trial copy"))
    handoff.prepare(s, job, stick, STICK)
    assert os.path.exists(f"{stick}/winre/winre.wim") and os.path.exists(f"{stick}/winre/boot.sdi")
    with files(disk) as (_, win):
        assert digest(f"{win}/Recovery/WindowsRE/Winre.wim") == old


def test_nothing_changes_when_it_cannot_be_prepared(pc, monkeypatch):
    disk, stick = pc
    old = digest(disk)
    s = scan(disk)
    job = job_of(s)
    job.damaged = False
    monkeypatch.setattr(handoff, "_wimlib", lambda *a, **k: (_ for _ in ()).throw(handoff.Cannot("no")))
    with pytest.raises(handoff.Cannot):
        handoff.prepare(s, job, stick, STICK)
    assert digest(disk) == old and handoff.finish(scan(disk), stick) is None


def test_saved_session_is_dropped(pc):
    """If Windows woke up from hibernation after its drive was corrected, it would damage it."""
    disk, stick = pc
    with files(disk) as (esp, win):
        with open(f"{win}/hiberfil.sys", "wb") as f:
            f.write(b"HIBR" + bytes(8188))
        s = bcd.Store(f"{esp}/EFI/Microsoft/Boot/BCD")
        s.put(s.all()[bcd.MANAGER], handoff.WAKE_UP, b"\x01")
        s.save()
    s = scan(disk)
    job = job_of(s)
    assert job.hibernated and any("hibernated" in line for line in handoff.describe(job))
    job.damaged = False
    handoff.prepare(s, job, stick, STICK)
    _, manager = store(disk)
    assert handoff.SEQUENCE in manager and handoff.WAKE_UP not in manager
    with open(handoff.folders(stick)[0] + "/repair.cmd") as f:
        assert "hiberfil.sys" in f.read()


def test_refused(pc):
    disk, stick = pc
    s = scan(disk)
    job = job_of(s)
    s.firmware = "bios"
    assert "mode" in handoff.refusal(s, job)
    s.firmware = "uefi"
    s.add("hw.disk.failing", "sda", disk=job.volume.disk)
    assert "failing" in handoff.refusal(s, job)
    job.recovery = None
    assert "no Windows recovery system" in handoff.refusal(s, job)
    with files(disk) as (_, win):
        shutil.rmtree(f"{win}/Recovery")
    s = scan(disk)
    assert all(handoff.refusal(s, j) for j in handoff.jobs(s))


@pytest.fixture
def locked_pc(tmp_path):
    """Windows behind BitLocker, its recovery system on the small partition that Windows makes for it."""
    if not os.path.exists(f"{sealed.BITLOCKER}/xts.raw"):
        pytest.skip("run make-bitlocker.ps1 on Windows first")
    loop_nodes()
    disk = str(tmp_path / "disk.raw")
    img = sealed.bitlocker(disk)
    with img.dev(4) as d:
        sh("mkfs.ntfs", "-Q", "-F", d)
    with img.mounted(4) as d:
        recovery_system(str(tmp_path), f"{d}/Recovery/WindowsRE")
    stick = tmp_path / "stick"
    stick.mkdir()
    return img, str(stick), sealed.key_of(img)


def halves(img, stick):
    """(on the stick, in the PC's recovery system), as numbers"""
    out = []
    path = f"{handoff.folders(stick)[0]}/key.txt"
    out.append(open(path).read().split() if os.path.exists(path) else None)
    with img.mounted(4) as d:
        r = subprocess.run(["wimlib-imagex", "extract", f"{d}/Recovery/WindowsRE/Winre.wim", "1", "/revive/key.txt", "--to-stdout"], capture_output=True)
    return out + [r.stdout.decode().split() if r.returncode == 0 else None]


def everything(folder):
    return b"".join(open(os.path.join(top, n), "rb").read() for top, _, names in os.walk(folder) for n in names)


def test_the_key_never_lies_in_one_place(locked_pc):
    img, stick, keys = locked_pc
    look = lambda: Scan(images=[img.path], firmware="uefi", keys=keys).run()                                 # noqa: E731
    with img.mounted(4) as d:
        old = digest(f"{d}/Recovery/WindowsRE/Winre.wim")
    assert all(v.behind for j in handoff.jobs(look()) for v in [j.volume])
    s = look()
    job = job_of(s)
    assert job.locked and job.in_place and any("two halves" in line for line in handoff.describe(job))
    handoff.prepare(s, job, stick, STICK)
    a, b = halves(img, stick)
    assert "-".join(f"{(10 ** 6 + int(x) - int(y)) % 10 ** 6:06d}" for x, y in zip(a, b)) == img.key
    secrets = [img.key.encode(), img.key.replace("-", "").encode(), " ".join(b).encode()]
    assert not [x for x in secrets if x in everything(stick)]                 # neither the key nor the PC's half
    with open(img.path, "rb") as f:
        assert img.key.encode() not in f.read()

    # The recovery system took the entry away and deleted the stick's half, as its script does.
    folder = handoff.folders(stick)[0]
    with open(f"{folder}/job.json") as f:
        info = json.load(f)
    with img.mounted(1) as esp:
        s2 = bcd.Store(f"{esp}/EFI/Microsoft/Boot/BCD")
        s2.drop(s2.all()[bcd.MANAGER], handoff.SEQUENCE)
        for guid in (info["entry"], info["options"]):
            s2.remove(guid)
        s2.save()
    os.unlink(f"{folder}/key.txt")
    with open(f"{folder}/status.txt", "w") as f:
        f.write("started D:\nlocked\n")
    r = handoff.finish(look(), stick)
    assert not r["results"] and "couldn't be opened" in r["notes"][0] and len(r["notes"]) == 1, r
    assert halves(img, stick) == [None, None]
    assert not [x for x in secrets if x in everything(stick)]
    raw = img.raw(img.parts()[4].start, img.parts()[4].size)
    assert " ".join(b).encode() not in raw and not [n for n in os.listdir("/run/revive") if n.startswith("back-")]
    with img.mounted(4) as d:
        assert digest(f"{d}/Recovery/WindowsRE/Winre.wim") == old


def test_not_started_with_bitlocker(locked_pc):
    """The one-time entry is still there: both it and the halves go."""
    img, stick, keys = locked_pc
    look = lambda: Scan(images=[img.path], firmware="uefi", keys=keys).run()                                 # noqa: E731
    s = look()
    handoff.prepare(s, job_of(s), stick, STICK)
    with img.mounted(1) as esp:
        s2 = bcd.Store(f"{esp}/EFI/Microsoft/Boot/BCD")
        before = set(s2.all())
        s2.drop(s2.all()[bcd.MANAGER], handoff.SEQUENCE)
        s2.save()
    r = handoff.finish(Scan(images=[img.path], firmware="uefi").run(), stick)       # needs no key
    assert "didn't run" in r["notes"][0] and len(r["notes"]) == 1 and halves(img, stick) == [None, None], r
    with img.mounted(1) as esp:
        after = set(bcd.Store(f"{esp}/EFI/Microsoft/Boot/BCD").all())
    assert len(before - after) == 2


def test_key_is_typed_when_the_recovery_system_is_on_the_stick(locked_pc):
    img, stick, keys = locked_pc
    with img.mounted(4) as d, img.mounted(3) as win:
        shutil.copytree(f"{d}/Recovery", f"{win}/Recovery", dirs_exist_ok=True)
        shutil.rmtree(f"{d}/Recovery")
    s = Scan(images=[img.path], firmware="uefi", keys=keys).run()
    job = job_of(s)
    assert job.locked and not job.in_place and any("once more" in line for line in handoff.describe(job))
    handoff.prepare(s, job, stick, STICK)
    names = subprocess.run(["wimlib-imagex", "dir", f"{stick}/winre/winre.wim", "1"], capture_output=True, text=True).stdout
    assert "/revive/repair.cmd" in names and "key.txt" not in names
    assert not os.path.exists(f"{handoff.folders(stick)[0]}/key.txt") and img.key.encode() not in everything(stick)


def test_locked_drive_gets_no_job(locked_pc):
    img, _, keys = locked_pc
    s = Scan(images=[img.path], firmware="uefi").run()
    assert s.locked() and not handoff.jobs(s)
    s = Scan(images=[img.path], firmware="uefi", keys={k: "a password" for k in keys}).run()
    assert not handoff.jobs(s)
