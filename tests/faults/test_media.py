"""Repairs with a Windows installation medium that the user has, on stand-in disks. The real thing: realwin_cases.py, realwin_tools.py."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "unit"))
from cases import base_image                                # noqa: E402
from disk import Image, loop_nodes, sh                                   # noqa: E402
from revive import bcd, handoff, repair, winfiles, winmedia, winstore    # noqa: E402
from revive.scan import Scan                                             # noqa: E402
from test_handoff import STICK, digest, files, job_of, locked_pc, recovery_system, store    # noqa: E402,F401
from test_winmedia import image                                          # noqa: E402
from winmade import program                                              # noqa: E402

COMPONENT = "amd64_microsoft-windows-services_31bf3856ad364e35_10.0.26100.5074_none_0b0e5aea1fe015d3"
REL, GOOD = "Windows/System32/services.exe", program("the real one", size=20000)
os.environ.setdefault("REVIVE_LIVE_ROOT", "/fixtures/live")


@pytest.fixture
def pc(tmp_path):
    """(disk, folder for the medium): services.exe and its only spare are damaged; Windows' lists of checksums know the right one."""
    loop_nodes()
    disk = str(tmp_path / "disk.raw")
    sh("cp", "--sparse=always", base_image("winuefi"), disk)
    bad = bytearray(GOOD)
    bad[9000] ^= 1
    with Image(disk).mounted(3) as d:
        spare = f"{d}/{winstore.STORE}/{COMPONENT}/services.exe"
        os.makedirs(os.path.dirname(spare))
        for path in [f"{d}/{REL}"] + [os.path.join(a, n) for a, _, names in os.walk(f"{d}/{winstore.STORE}") for n in names if "services.exe" in n]:
            if os.path.exists(path):
                os.unlink(path)
        with open(spare, "wb") as f:
            f.write(bad)
        os.link(spare, f"{d}/{REL}")
        cats = f"{d}/{winmedia.CATALOGUES}/one"
        os.makedirs(cats)
        with open(f"{cats}/a.cat", "wb") as f:
            f.write(b"0000" + winfiles.authentihash(GOOD, winfiles.layout(GOOD), "sha256") + b"0000")
    medium = tmp_path / "medium"
    medium.mkdir()
    return disk, medium


def scan(*disks, **how):
    return Scan(images=list(disks), firmware="uefi", **how).run()


def contents(disk, rel=REL):
    with Image(disk).mounted(3) as d:
        with open(f"{d}/{rel}", "rb") as f:
            return f.read()


def tried(disks, media="", write=True):
    trial = repair.try_repairs(scan(*disks), media=media)
    try:
        if trial.steps and write:
            repair.commit(trial, f"{disks[0]}.undo")
        return trial
    finally:
        trial.close()


def test_damaged_file_comes_from_the_medium(pc):
    disk, medium = pc
    image(medium, {f"{winstore.STORE}/{COMPONENT}/services.exe": GOOD})
    trial = tried([disk], str(medium))
    assert [s.playbook.id for s in trial.steps] == ["win.sfc"] and "medium" in trial.steps[0].done[0], trial.failed
    assert contents(disk) == contents(disk, f"{winstore.STORE}/{COMPONENT}/services.exe") == GOOD
    assert not [f.id for f in scan(disk).findings if f.id.startswith("win.system_files")]


def test_missing_everywhere(pc):
    disk, medium = pc
    image(medium, {f"{winstore.STORE}/{COMPONENT}/services.exe": GOOD})
    with Image(disk).mounted(3) as d:
        os.unlink(f"{d}/{REL}")
        os.unlink(f"{d}/{winstore.STORE}/{COMPONENT}/services.exe")
    assert tried([disk], str(medium)).steps
    assert contents(disk) == contents(disk, f"{winstore.STORE}/{COMPONENT}/services.exe") == GOOD


@pytest.mark.parametrize("what", ["nothing", "tampered", "other version"])
def test_no_help(pc, what):
    """The file stays as it is, and the user learns what would help."""
    disk, medium = pc
    old = digest(disk)
    if what != "nothing":
        component, data = (COMPONENT, program("evil", size=20000)) if what == "tampered" else (COMPONENT.replace("5074", "9457"), GOOD)
        image(medium, {f"{winstore.STORE}/{component}/services.exe": data})
    trial = tried([disk], str(medium))
    assert not trial.steps and digest(disk) == old
    why = next(f["why"] for f in trial.failed if f["id"] == "win.system_files.damaged")
    assert {"nothing": "Windows ISO from Microsoft", "tampered": "isn't the file that this Windows knows",
            "other version": "newest ISO of that version"}[what] in why, why


def test_installation_stick(pc, tmp_path):
    """A second drive with sources/install.wim, as Microsoft's own tool makes it."""
    disk, medium = pc
    image(medium, {f"{winstore.STORE}/{COMPONENT}/services.exe": GOOD})
    stick = str(tmp_path / "installer.raw")
    sh("truncate", "-s", "200M", stick)
    sh("sh", "-c", f"printf 'label: dos\\n2048,,c,*\\n' | sfdisk -q {stick}")
    with Image(stick).dev(1) as dev:
        sh("mkfs.fat", "-F", "32", "-n", "ESD-USB", dev)
    with Image(stick).mounted(1) as d:
        sh("cp", "-r", f"{medium}/sources", d)
    old, s = digest(stick), scan(disk, stick)
    assert [p for p in s.places if p[0] == "media"] and not [f.id for f in s.findings if f.disk == s.storage.disks[1].name]
    trial = tried([disk, stick])
    assert trial.steps and contents(disk) == GOOD and digest(stick) == old, trial.failed


def test_what_windows_reported_as_lost(pc):
    """Taken from the log of its own tools after a hand-off, with a checksum: also files that aren't programs."""
    import hashlib
    disk, medium = pc
    path = f"{COMPONENT}/settings.xml"
    image(medium, {f"{winstore.STORE}/{COMPONENT}/services.exe": GOOD, f"{winstore.STORE}/{path}": b"<right/>"})
    with Image(disk).mounted(3) as d:
        with open(f"{d}/{winstore.STORE}/{path}", "wb") as f:
            f.write(b"<wrong/>")
        with open(f"{d}/{REL}", "r+b") as f:
            f.write(GOOD)
    s = scan(disk)
    volume = handoff.volume_id(next(v for v in s.storage.volumes if v.name == s.systems[0].volume.name))
    s = scan(disk, reported={volume: {path: {hashlib.sha256(b"<right/>").hexdigest()}}})
    f, = [f for f in s.findings if f.id == "win.component_store.damaged"]
    assert "settings.xml" in f.detail
    trial = repair.try_repairs(s, media=str(medium))
    try:
        assert [x.playbook.id for x in trial.steps] == ["win.store.restore"], trial.failed
        repair.commit(trial, f"{disk}.undo")
    finally:
        trial.close()
    assert contents(disk, f"{winstore.STORE}/{path}") == b"<right/>"


@pytest.mark.parametrize("own", ["none", "damaged"])
@pytest.mark.parametrize("drive", ["healthy", "damaged"])
def test_recovery_system_from_the_medium(pc, tmp_path, own, drive, monkeypatch):
    monkeypatch.setattr(handoff, "SPARE_ROOM", 16 << 20)
    disk, medium = pc
    recovery_system(str(tmp_path), str(tmp_path / "re"))
    image(medium, {winmedia.RECOVERY: (tmp_path / "re/Winre.wim").read_bytes(), "x": b"x"})
    (medium / "boot").mkdir()
    (medium / "boot/boot.sdi").write_bytes(b"$SDI0001" + bytes(4088))
    stick = tmp_path / "stick"
    stick.mkdir()
    medium.rename(stick / "Windows 11")
    if own == "damaged":
        with Image(disk).mounted(3) as d:
            sh("mkdir", "-p", f"{d}/Recovery")
            sh("cp", "-r", tmp_path / "re", f"{d}/Recovery/WindowsRE")
            with open(f"{d}/Recovery/WindowsRE/Winre.wim", "r+b") as f:
                f.seek(500000)
                f.write(os.urandom(4096))
    assert own == "damaged" or all(handoff.refusal(x, j) for x in [scan(disk)] for j in handoff.jobs(x))
    before = store(disk)[0].all().keys()
    s = Scan(images=[disk], firmware="uefi")
    s.media = winmedia.look(str(stick))
    s.run()
    job, = [j for j in handoff.jobs(s) if not handoff.refusal(s, j)]
    assert (job.recovery is None) == (own == "none") and "comes from Microsoft" in " ".join(handoff.describe(job))
    job.damaged = drive == "damaged"
    handoff.prepare(s, job, str(stick), STICK)
    with Image(disk).mounted(3) as win, Image(disk).mounted(4) as small:            # not on a damaged drive
        places = [f"{d}/{n}" for d in (win, small) for n in os.listdir(d) if n.startswith("SystemRevive")]
        assert len(places) == 1 and places[0].startswith(win if drive == "healthy" else small)
        where = places[0]
        assert b"chkdsk" in winmedia._wimlib("extract", f"{where}/winre.wim", "1", "/revive/repair.cmd", "--to-stdout")
        assert os.path.exists(f"{where}/boot.sdi")
    manager = store(disk)[1]
    assert handoff.SEQUENCE in manager

    with files(disk) as (esp, _):                    # as if the boot manager had started it
        s2 = bcd.Store(f"{esp}/EFI/Microsoft/Boot/BCD")
        s2.drop(s2.all()[bcd.MANAGER], handoff.SEQUENCE)
        s2.save()
    r = handoff.finish(scan(disk), str(stick))
    assert not r["waiting"] and len(r["notes"]) == 1, r
    with Image(disk).mounted(3) as win, Image(disk).mounted(4) as small:
        assert not [n for d in (win, small) for n in os.listdir(d) if n.startswith("SystemRevive")]
    assert store(disk)[0].all().keys() == before and not os.path.exists(f"{stick}/winre/winre.wim")


@pytest.mark.parametrize("room", [True, False])
def test_borrowed_recovery_system_for_a_bitlocker_drive(locked_pc, tmp_path, room, monkeypatch):      # noqa: F811
    """It can't go to the locked drive, but to the small open partition if that has room. Only there is the key passed on."""
    img, stick, keys = locked_pc
    medium = tmp_path / "stick/Windows 11"
    medium.mkdir()
    with img.mounted(4) as d:
        image(medium, {winmedia.RECOVERY: open(f"{d}/Recovery/WindowsRE/Winre.wim", "rb").read(), "x": b"x"})
        sh("rm", "-r", f"{d}/Recovery")
        before = sorted(os.listdir(d))
    (medium / "boot").mkdir()
    (medium / "boot/boot.sdi").write_bytes(b"$SDI0001" + bytes(4088))
    if not room:
        monkeypatch.setattr(handoff, "_room_for", lambda ctx, job: [(v, 1 << 40) for v, _ in REAL(ctx, job)])
    s = Scan(images=[img.path], firmware="uefi", keys=keys)
    s.media = winmedia.look(stick)
    s.run()
    job = job_of(s)
    assert job.locked and not job.in_place and "may ask" in " ".join(handoff.describe(job))
    handoff.prepare(s, job, stick, STICK)
    half = os.path.exists(f"{handoff.folders(stick)[0]}/key.txt")
    with img.mounted(4) as d:
        lent = [n for n in os.listdir(d) if n.startswith("SystemRevive")]
        assert bool(lent) == room == half
        wim = f"{d}/{lent[0]}/winre.wim" if lent else f"{stick}/winre/winre.wim"
        assert ("key.txt" in winmedia._wimlib("dir", wim, "1").decode()) == room
        assert b"call :unlock" in winmedia._wimlib("extract", wim, "1", "/revive/repair.cmd", "--to-stdout")
    with img.mounted(1) as esp:
        s2 = bcd.Store(f"{esp}/EFI/Microsoft/Boot/BCD")
        s2.drop(s2.all()[bcd.MANAGER], handoff.SEQUENCE)
        s2.save()
    r = handoff.finish(Scan(images=[img.path], firmware="uefi").run(), stick)
    assert "didn't run" in r["notes"][0] and len(r["notes"]) == (1 if room else 2), r
    assert room or "0xc000000e" in r["notes"][1]                 # some PCs don't switch on the stick
    with img.mounted(4) as d:
        assert sorted(os.listdir(d)) == before
    assert not os.path.exists(f"{stick}/winre/winre.wim") and not os.path.exists(f"{handoff.folders(stick)[0]}/key.txt")


REAL = handoff._room_for
