"""Encrypted drives: opened with the right key, for reading only, and the key shows up nowhere.

The BitLocker disks were encrypted by Windows itself (make-bitlocker.ps1); the LUKS ones are made here."""
import contextlib
import json
import os
import re
import subprocess

import pytest

from cases import base_image, loop_nodes
from disk import Image
from test_matrix import digest

if os.geteuid() != 0 or not os.path.exists("/fixtures/uefi.raw"):
    pytest.skip("needs root and the guest disks in /fixtures", allow_module_level=True)

loop_nodes()
os.environ["DM_DISABLE_UDEV"] = "1"
BITLOCKER = "/fixtures/bitlocker"
real = pytest.mark.skipif(not os.path.exists(f"{BITLOCKER}/xts.raw"), reason="run make-bitlocker.ps1 on Windows first")
PHRASE = "correct horse Bäckerei 7"


def scan(disk, keys=None, **kw):
    from revive.scan import Scan
    before = digest(disk)
    s = Scan(images=[disk], firmware=kw.pop("firmware", "uefi"), keys=keys, **kw).run()
    assert digest(disk) == before, "the disk was changed"
    left = subprocess.run("losetup -l -n -O BACK-FILE; dmsetup ls", shell=True, capture_output=True, text=True).stdout
    assert disk not in left, "a device was left open"
    return s


def faults(s):
    return [f.id for f in s.findings if f.severity != "info"]


@pytest.fixture
def bitlocker(tmp_path):
    def get(kind):
        disk = str(tmp_path / f"{kind}.raw")
        subprocess.run(["cp", "--sparse=always", f"{BITLOCKER}/{kind}.raw", disk], check=True)
        with open(f"{BITLOCKER}/{kind}.json", encoding="utf-8-sig") as f:
            return disk, json.load(f)
    return get


def id_of(disk):
    return next(v.crypt.id for v in scan(disk).storage.volumes if v.crypt)


@contextlib.contextmanager
def inside(disk, key):
    """The contents of partition 3, for changing them."""
    name = "test-" + os.urandom(4).hex()
    with Image(disk).dev(3) as dev:
        subprocess.run(["cryptsetup", "open", "--type", "bitlk", "--key-file=-", dev, name], input=key.encode(), check=True)
        where = f"/tmp/{name}"
        os.mkdir(where)
        try:
            subprocess.run(["ntfs-3g", f"/dev/mapper/{name}", where], check=True)
            try:
                yield where
            finally:
                subprocess.run(["umount", where], check=True)
        finally:
            subprocess.run(["cryptsetup", "close", name], check=True)


@real
def test_without_a_key_it_stays_locked_and_names_the_key(bitlocker):
    disk, keys = bitlocker("xts")
    s = scan(disk, {})
    f = next(f for f in s.findings if f.id == "fs.locked")
    assert f.evidence == [("Recovery key ID", keys["id"].strip("{}").upper())]
    assert not s.systems and faults(s) == [] and s.to_dict()["locked"] == [{"name": "xts.raw:3", "kind": "BitLocker"}]


@real
@pytest.mark.parametrize("kind, which", [("xts", "recovery"), ("xts", "password"), ("cbc", "recovery")])
def test_opens_with_the_key(kind, which, bitlocker):
    disk, keys = bitlocker(kind)
    s = scan(disk, {id_of(disk): keys[which]}, thorough=True)
    assert [x.name for x in s.systems] == ["Windows 11 Pro 24H2"] and faults(s) == [], s.notes
    data = json.dumps(s.to_dict(), default=str)
    assert keys[which] not in data and keys[which].replace("-", "") not in data
    assert s.to_dict()["locked"] == [] and any("opened for reading only with your key" in n for n in s.notes)


@real
def test_paused_protection_needs_no_key(bitlocker):
    disk, _ = bitlocker("paused")
    s = scan(disk, {})
    assert s.systems and faults(s) == [] and any("no key was needed" in n for n in s.notes), s.notes
    assert not scan(disk, None).systems


@real
def test_wrong_key(bitlocker):
    disk, _ = bitlocker("xts")
    other = "-".join(f"{n * 11:06d}" for n in range(100, 108))
    s = scan(disk, {id_of(disk): other})
    assert not s.systems and "xts.raw:3 wasn't unlocked: this key doesn't fit." in s.notes, s.notes


def luks(tmp_path, version, lvm, base="bios"):
    """The bios guest with its root in LUKS, with or without LVM inside, as Linux installers set it up."""
    disk = str(tmp_path / "disk.raw")
    subprocess.run(["cp", "--sparse=always", base_image("bios"), disk], check=True)
    img, name = Image(disk), "test-" + os.urandom(4).hex()
    old = subprocess.run(["blkid", "-p", "-O", str(img.parts()[1].start), "-s", "UUID", "-o", "value", disk],
                         capture_output=True, text=True).stdout.strip()
    sh = lambda *a, **k: subprocess.run(a, check=True, capture_output=True, **k)
    with img.mounted(1) as d:
        sh("tar", "-C", d, "-cf", disk + ".tar", ".")
    with img.dev(1) as dev:
        sh("wipefs", "-a", dev)
        sh("cryptsetup", "luksFormat", "--batch-mode", "--type", version, "--pbkdf", "pbkdf2", "--pbkdf-force-iterations", "1000",
           "--key-file=-", dev, input=PHRASE.encode())
        sh("cryptsetup", "open", "--key-file=-", dev, name, input=PHRASE.encode())
        top, vg, cfg = f"/dev/mapper/{name}", "vg" + os.urandom(4).hex(), \
            ["--devices", f"/dev/mapper/{name}", "--config", "activation{udev_sync=0 udev_rules=0} global{locking_type=1}"]
        try:
            if lvm:
                sh("lvm", "pvcreate", *cfg, "-ff", "-y", top)
                sh("lvm", "vgcreate", *cfg, vg, top)
                sh("lvm", "lvcreate", *cfg, "-y", "-Wn", "-Zn", "-l", "100%FREE", "-n", "root", vg)
                top = f"/dev/mapper/{vg}-root"
            sh("mkfs.ext4", "-q", "-U", old, top)
            where = f"/tmp/{name}"
            os.mkdir(where)
            sh("mount", top, where)
            try:
                sh("tar", "-C", where, "-xf", disk + ".tar")
                with open(f"{where}/etc/fstab", "r+") as f:
                    text = f.read()
                    f.seek(0)
                    f.truncate()
                    f.write(re.sub(r"^UUID=\S+(\s+/\s)", rf"/dev/mapper/{vg + '-root' if lvm else 'sda1_crypt'}\1", text, flags=re.M))
            finally:
                sh("umount", where)
        finally:
            if lvm:
                subprocess.run(["lvm", "vgchange", *cfg, "-an", vg], capture_output=True)
            sh("cryptsetup", "close", name)
    os.unlink(disk + ".tar")
    return disk


@pytest.mark.parametrize("version, lvm", [("luks1", False), ("luks2", False), ("luks2", True)])
def test_linux(version, lvm, tmp_path):
    disk = luks(tmp_path, version, lvm)
    assert not scan(disk, {}, firmware="bios").systems
    s = scan(disk, {id_of(disk): PHRASE}, firmware="bios")
    assert len(s.systems) == 1 and faults(s) == [], (faults(s), s.notes)
    assert PHRASE not in json.dumps(s.to_dict(), default=str, ensure_ascii=False)
    s = scan(disk, {id_of(disk): "wrong"}, firmware="bios")
    assert not s.systems and any("this key doesn't fit" in n for n in s.notes)


@real
def test_command_line(bitlocker):
    disk, keys = bitlocker("cbc")
    run = lambda text: subprocess.run(["python3", "-m", "revive", "scan", "--unlock", "--quiet", "--image", disk, "--firmware", "uefi"],
                                      input=text, capture_output=True, text=True)
    r = run(keys["recovery"].replace("-", " ") + "\n")
    assert "Windows 11 Pro 24H2" in r.stdout and keys["recovery"] not in r.stdout + r.stderr, r.stdout + r.stderr
    r = run(keys["recovery"][:-1] + "\n")
    assert "This one has 47" in r.stderr and "Windows 11 Pro" not in r.stdout
