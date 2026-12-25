"""Repairs inside BitLocker and LUKS drives: the faults of cases.py, behind encryption.

For each: the same repairs work as on the open disk, the keys and headers around the contents stay as they are, the
backup shows nothing that was inside, and undo brings back the broken disk byte for byte.
"""
import json
import os
import re
import subprocess
import time

import pytest

import sealed
from cases import CASES, REPAIR, loop_nodes
from disk import Image, sh

if os.geteuid() != 0 or not os.path.exists("/fixtures/uefi.raw"):
    pytest.skip("needs root and the guest disks in /fixtures", allow_module_level=True)

from revive import repair, undo                               # noqa: E402
from revive.scan import Scan                                  # noqa: E402
from test_repair import MAY_CHANGE, bases, digest, files      # noqa: E402,F401

loop_nodes()
sealed.own_mounts()
real = pytest.mark.skipif(not os.path.exists(f"{sealed.BITLOCKER}/xts.raw"), reason="run make-bitlocker.ps1 on Windows first")
HOOK = os.path.isdir("/fixtures/crypt-debs")
KEEP = "/fixtures/repaired-encrypted"
WINDOWS = [c for c in CASES if c.base == "winuefi" and not c.id.startswith("bitlocker")]
LINUX = [c for c in CASES if c.base == "uefi" and c.id not in (
    "clone-new-uuid", "grub-wrong-root-uefi", "fstab-missing-swap",      # about UUIDs; here drives go by their mapping's name
    "ext4-wiped")]                                             # inside LUKS there is no partition type to say what is missing
# Without cryptsetup's startup part in the guest a new startup image can't open the drive, and must be refused.
WITHOUT_HOOK = {**dict.fromkeys(("initramfs-missing-uefi", "initramfs-empty", "initramfs-garbage", "initramfs-cut-short"), "no"),
                **dict.fromkeys(("superblock-hides-missing-initramfs", "three-faults-at-once-uefi"), "partly")}


def outside(img):
    """Everything of the encrypted partition that isn't contents, straight from the disk."""
    from revive.storage import Storage
    from revive.runner import Runner
    st = Storage(Runner(), [img.path], keys=key_of(img))
    try:
        st.discover()
        return next((v.crypt.seal for v in st.volumes if v.crypt), "")
    finally:
        st.close()


_keys = {}


def key_of(img):
    if img.path not in _keys:
        _keys[img.path] = sealed.key_of(img)
    return _keys[img.path]


def nothing_left(disk):
    """Devices are gone once nobody has them open. With many tests at once that can take a moment."""
    for _ in range(20):
        out = subprocess.run("losetup -l -n -O BACK-FILE; dmsetup ls", shell=True, capture_output=True, text=True).stdout
        if disk not in out and os.path.basename(disk) not in out:
            return
        time.sleep(0.5)
    assert False, f"still in use after 10 s: {[x for x in out.splitlines() if os.path.basename(disk) in x]}"


def check(c, img, tmp_path, want):
    keys = key_of(img)
    assert len(keys) == 1
    header = outside(img)
    assert header
    with img.dev(img.num):                       # open once, not for every write
        c.inject(img)
    disk, base = img.path, str(tmp_path / "undo")
    broken = digest(disk)
    before = files(disk, keys)
    scan = Scan(images=[disk], firmware="uefi", keys=keys).run()
    assert not c.expect or c.expect in [f.id for f in scan.findings], [(f.id, f.detail) for f in scan.findings]
    trial = repair.try_repairs(scan)
    shown = "\n".join(repair.describe(trial) + [f"   not repaired: {x['id']}: {x['why']}" for x in trial.failed] + [trial.problem])
    print(shown)
    try:
        assert digest(disk) == broken, "trying a repair changed the disk"
        fixed = c.expect in [s.cause for s in trial.steps]
        if want in ("no", "none"):
            assert not fixed, shown
            assert want == "none" or any(x["id"] == c.expect and x["why"] for x in trial.failed), shown
        else:
            assert fixed, shown
            assert want != "ask" or trial.risk == 3, shown
        if not trial.steps:
            return trial
        commands = json.dumps(trial.to_dict(), ensure_ascii=False)
        assert img.key not in commands and img.key.replace("-", "") not in commands
        session = repair.commit(trial, base)
    finally:
        trial.close()
    nothing_left(disk)
    assert outside(img) == header, "keys or headers were changed"

    data = Scan(images=[disk], firmware="uefi", keys=keys).run().to_dict()
    left = [(f["id"], f["detail"]) for f in data["findings"] if f["severity"] == "critical"]
    refused = {x["id"] for x in trial.failed}
    assert not [x for x in left if x[0] not in refused] and (not left or want in ("no", "partly")), left
    after, allowed = files(disk, keys), re.compile("|".join(
        p for s in trial.steps for k, p in MAY_CHANGE.items() if s.cause.startswith(k)) or "$^")
    if any("hibernated" in w for s in trial.steps for w in s.warnings):
        allowed = re.compile(allowed.pattern + r"|^hiberfil\.sys$")
    lost = [k for k in before if k not in after and not allowed.search(k[2])]
    changed = [k for k in before if k in after and after[k] != before[k] and not allowed.search(k[2])
               and not re.match(r"(grub|vmlinuz|initrd|config|System\.map|efi)", k[2])]      # /boot is a drive of its own here
    lost = [k for k in lost if not re.match(r"(grub|vmlinuz|initrd|damaged)", k[2])]
    assert not lost and not changed, f"lost {lost[:5]} changed {changed[:5]}"

    inside = [s for s in trial.steps if any("inside an encrypted drive" in w for w in s.warnings)]
    if inside and len(inside) == len(trial.steps):
        assert not os.path.exists(f"{session.folder}/files"), "readable copies of what was inside"
    for name in os.listdir(session.folder):
        if os.path.isfile(f"{session.folder}/{name}"):
            with open(f"{session.folder}/{name}", "rb") as f:
                text = f.read()
            assert img.key.encode() not in text
    if img.kind == "bitlocker" or c.stops:
        os.makedirs(KEEP, exist_ok=True)
        sh("cp", "--sparse=always", disk, f"{KEEP}/{c.id}.raw")
    undo.Session.load(session.folder).undo(undo.disk_list([disk]))
    assert digest(disk) == broken, "undo didn't restore the disk exactly"
    return trial


@real
@pytest.mark.parametrize("c", WINDOWS, ids=lambda c: c.id)
def test_bitlocker(c, tmp_path):
    img = sealed.bitlocker(str(tmp_path / f"{os.urandom(4).hex()}.raw"), "cbc" if sum(map(ord, c.id)) % 3 == 0 else "xts")
    check(c, img, tmp_path, "no" if c.id == "win-partition-lost"       # a BitLocker drive doesn't tell its size
          else REPAIR.get(c.id, "auto") if c.expect else "none")


@pytest.mark.parametrize("c", LINUX, ids=lambda c: c.id)
def test_luks(c, tmp_path):
    img = sealed.linux(str(tmp_path / f"{os.urandom(4).hex()}.raw"), with_lvm=sum(map(ord, c.id)) % 3 != 0)
    want = REPAIR.get(c.id, "auto") if c.expect else "none"
    if not HOOK:
        want = WITHOUT_HOOK.get(c.id, want)
    if c.id == "gpt-both-zeroed":                              # a LUKS drive doesn't tell its size
        want = "no"
    check(c, img, tmp_path, want)


@pytest.mark.skipif(not HOOK, reason="run make-crypt-debs.sh first")
@pytest.mark.parametrize("inside", [True, False], ids=["key file in the image", "key file left out"])
def test_startup_image_needs_the_key_file(tmp_path, inside):
    """Debian puts a key file into the startup image only if told to. Without it the drive would stay locked."""
    img = sealed.linux(str(tmp_path / f"{os.urandom(4).hex()}.raw"), True)
    with img.mounted(2) as d:
        os.mkdir(f"{d}/etc/keys")
        with open(f"{d}/etc/keys/root.key", "w") as f:
            f.write("not the real one")
        os.chmod(f"{d}/etc/keys/root.key", 0o600)
        with open(f"{d}/etc/crypttab") as f:
            table = f.read().replace(" none ", " /etc/keys/root.key ")
        with open(f"{d}/etc/crypttab", "w") as f:
            f.write(table)
        if inside:
            with open(f"{d}/etc/cryptsetup-initramfs/conf-hook", "a") as f:
                f.write("KEYFILE_PATTERN=/etc/keys/*.key\n")
    with img.dev(img.num):
        next(c for c in LINUX if c.id == "initramfs-missing-uefi").inject(img)
    trial = repair.try_repairs(Scan(images=[img.path], firmware="uefi", keys=key_of(img)).run())
    trial.close()
    assert bool(trial.steps) == inside, trial.failed
    assert inside or any("couldn't ask for the key" in x["why"] for x in trial.failed)


def test_startup_image_without_cryptsetup_is_refused(tmp_path):
    img = sealed.linux(str(tmp_path / f"{os.urandom(4).hex()}.raw"), True, hook=False)
    with img.dev(img.num):
        next(c for c in LINUX if c.id == "initramfs-missing-uefi").inject(img)
    before = digest(img.path)
    trial = repair.try_repairs(Scan(images=[img.path], firmware="uefi", keys=key_of(img)).run())
    trial.close()
    assert not trial.steps and any("couldn't ask for the key" in x["why"] for x in trial.failed), trial.failed
    assert digest(img.path) == before


# --- when things go wrong -------------------------------------------------------------

def driver_off(tmp_path):
    img = sealed.bitlocker(str(tmp_path / f"{os.urandom(4).hex()}.raw"))
    next(c for c in WINDOWS if c.id == "ahci-driver-disabled").inject(img)
    return img


def tried(img):
    trial = repair.try_repairs(Scan(images=[img.path], firmware="uefi", keys=key_of(img)).run())
    assert trial.steps, trial.failed
    return trial


@real
@pytest.mark.parametrize("writes", [0, 1])
def test_power_loss_while_writing(tmp_path, writes):
    """Putting the old contents back needs no key: the backup holds what was on the disk, encrypted."""
    img = driver_off(tmp_path)
    before, trial, base = digest(img.path), tried(img), str(tmp_path / "undo")
    pid = os.fork()
    if pid == 0:
        write, count = undo._Target.write, [0]

        def cut(self, off, data):
            if count[0] == writes:
                os.pwrite(self.fd, bytes(data[:512]), off)
                os._exit(9)
            count[0] += 1
            write(self, off, data)
        undo._Target.write = cut
        repair.commit(trial, base)
        os._exit(0)
    assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 9, "the repair was over before the power loss"
    trial.close()
    s = undo.sessions(base)[0]
    assert s.interrupted and (writes == 0 or digest(img.path) != before)
    s.undo(undo.disk_list([img.path]))
    assert digest(img.path) == before


def used_since(img, tmp_path, use):
    base = str(tmp_path / "undo")
    trial = tried(img)
    repair.commit(trial, base)
    s = undo.sessions(base)[0]
    assert s.info["disks"][0]["guards"], "nothing would tell that the drive was used"
    use()
    now = digest(img.path)
    with pytest.raises(undo.CannotWrite, match="was used since"):
        s.undo(undo.disk_list([img.path]))
    assert digest(img.path) == now


@real
def test_no_undo_after_windows_used_the_drive(tmp_path):
    img = driver_off(tmp_path)

    def use():
        with img.mounted(3) as d:
            with open(f"{d}/Users/new.txt", "w") as f:
                f.write("written after the repair" * 1000)
    used_since(img, tmp_path, use)


@pytest.mark.parametrize("with_lvm", [True, False])
def test_no_undo_after_linux_used_the_drive(tmp_path, with_lvm):
    img = sealed.linux(str(tmp_path / f"{os.urandom(4).hex()}.raw"), with_lvm)
    next(c for c in LINUX if c.id == "fstab-missing-device-uefi").inject(img)

    def use():
        with img.mounted(2) as d:
            with open(f"{d}/home/new.txt", "w") as f:
                f.write("written after the repair")
    used_since(img, tmp_path, use)


@real
def test_without_the_key_nothing_inside_is_touched(tmp_path):
    img = driver_off(tmp_path)
    for keys in (None, {}):
        trial = repair.try_repairs(Scan(images=[img.path], firmware="uefi", keys=keys).run())
        trial.close()
        assert not trial.steps


@real
def test_paused_drives_are_only_read(tmp_path):
    path = str(tmp_path / f"{os.urandom(4).hex()}.raw")
    img = sealed.bitlocker(path, "xts")
    sh("cp", "--sparse=always", f"{sealed.BITLOCKER}/paused.raw", path)
    before = digest(path)
    scan = Scan(images=[path], firmware="uefi", keys={}).run()
    win = scan.systems[0]
    f = scan.add("fs.ntfs_dirty", win.volume.describe(), volume=win.volume)
    from revive import repair as r
    r._load()
    assert "protection is paused" in r.refusal(scan, scan.add("win.driver.boot_disabled", "x", volume=win.volume))
    assert f and img and digest(path) == before


@real
def test_a_repair_that_changes_the_encryption_is_dropped(tmp_path, monkeypatch):
    img = driver_off(tmp_path)
    before = digest(img.path)
    repair._load()
    good = repair.PLAYBOOKS["win.driver.enable"]

    def bad(ctx, f):
        good.run(ctx, f)
        raw = next(n for d in ctx.storage.disks for n in [d.dev])
        ctx.write(raw, img.parts()[3].start + 600, b"\xff" * 16)
    import dataclasses
    monkeypatch.setitem(repair.PLAYBOOKS, "win.driver.enable", dataclasses.replace(good, run=bad))
    trial = repair.try_repairs(Scan(images=[img.path], firmware="uefi", keys=key_of(img)).run())
    trial.close()
    assert not trial.steps and any("encryption data" in x["why"] or "can't be" in x["why"] for x in trial.failed), trial.failed
    assert digest(img.path) == before


@real
def test_the_same_repair_outside_with_and_without_the_key(tmp_path):
    img = sealed.bitlocker(str(tmp_path / f"{os.urandom(4).hex()}.raw"))
    keys = key_of(img)
    Image(img.path).write(512, b"\0" * 512)
    got = []
    for k in (None, keys):
        trial = repair.try_repairs(Scan(images=[img.path], firmware="uefi", keys=k).run())
        got.append([(x.cause, x.risk, x.warnings) for x in trial.steps])
        trial.close()
    assert got[0] == got[1] and got[0][0][0] == "disk.gpt.primary_damaged"


@real
def test_command_line(tmp_path):
    img = driver_off(tmp_path)
    before, base = digest(img.path), str(tmp_path / "undo")
    run = lambda *a, text="": subprocess.run(["python3", "-m", "revive", *a, "--image", img.path], input=text, capture_output=True, text=True)
    r = run("repair", "--firmware", "uefi", "--unlock", "--yes", "--backup", base, text=img.key + "\n")
    assert r.returncode == 0 and "Turn a needed Windows driver back on" in r.stdout and img.key not in r.stdout + r.stderr, r.stdout + r.stderr
    assert digest(img.path) != before
    r = run("undo", "--backup", base)
    assert r.returncode == 0 and digest(img.path) == before, r.stdout + r.stderr


@pytest.mark.parametrize("always", [False, True], ids=["once", "always"])
def test_drive_that_does_not_open_for_the_repair(always, tmp_path, monkeypatch):
    """It's tried a second time. If that fails too, the report says why."""
    from revive.storage import Storage
    c = next(c for c in LINUX if c.id == "fstab-missing-device-uefi")
    img = sealed.linux(str(tmp_path / f"{os.urandom(4).hex()}.raw"), with_lvm=True)
    with img.dev(img.num):
        c.inject(img)
    keys, tries, real_open = key_of(img), [], Storage._open_with

    def fails(self, v, key):
        if self.writable and (always or not tries):
            tries.append(v.name)
            return "", "Cannot allocate memory"
        return real_open(self, v, key)
    monkeypatch.setattr(Storage, "_open_with", fails)
    trial = repair.try_repairs(Scan(images=[img.path], firmware="uefi", keys=keys).run())
    try:
        assert tries
        if always:
            assert any(x["id"] == c.expect and "Cannot allocate memory" in x["why"] for x in trial.failed), trial.failed
        else:
            assert c.expect in [s.cause for s in trial.steps], trial.failed
    finally:
        trial.close()
    nothing_left(img.path)
