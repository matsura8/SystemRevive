"""The fault matrix: what is broken, and what the diagnosis must say.

Each case breaks a copy of a healthy disk in one way. `expect` is the cause
that must come first in the report. `stops` says whether the guest really
fails to boot (checked in QEMU by test_faults_stop_boot).

    cases.py build DIR [case ...]     write broken images for the QEMU tests
"""
import os
import re
import struct
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))

import winfix                                          # noqa: E402
import winmade                                         # noqa: E402
from disk import Image, loop_nodes, sh                 # noqa: E402
from regf import build as hive                         # noqa: E402
from winfix import TMP                                 # noqa: E402

MISSING = "deadbeef-0000-4000-8000-000000000000"


@dataclass
class Case:
    id: str
    base: str                      # uefi | bios | winuefi | winbios
    expect: str                    # cause id, "" = healthy
    inject: object
    stops: bool = False            # Linux guests only
    also: list = field(default_factory=list)      # other findings that are fine
    firmware: str = ""
    live: str = None               # expected on the real ISO, when it can see more than an image shows


CASES = []


def case(id, base, expect, stops=False, also=()):
    def add(fn):
        CASES.append(Case(id, base, expect, fn, stops, list(also), "bios" if "bios" in base else "uefi"))
        return fn
    return add


def root_part(img):
    return 2 if len(img.parts()) == 3 else 1          # uefi guest: ESP, root, swap


def edit(path, pattern, new, count=0):
    with open(path) as f:
        old = f.read()
    text, n = re.subn(pattern, new, old, count=count, flags=re.M)
    assert n, f"{pattern} not found in {path}"
    with open(path, "w") as f:
        f.write(text)


def on_root(fn):
    def inject(img):
        with img.mounted(root_part(img)) as d:
            fn(d)
    return inject


def linux(id, expect, stops=False, bases=("uefi",), also=()):
    def add(fn):
        for b in bases:
            case(f"{id}-{b}" if len(bases) > 1 else id, b, expect, stops, also)(on_root(fn))
        return fn
    return add


# --- healthy controls: nothing may be reported ----------------------------------
for _b in ("uefi", "bios", "winuefi", "winbios"):
    case(f"healthy-{_b}", _b, "")(lambda img: None)


def convert(kind):
    """Move the bios guest's root to another file system."""
    def inject(img):
        with img.mounted(1) as d:
            sh("tar", "-C", d, "-cf", img.path + ".tar", ".")
        old = sh("blkid", "-p", "-O", img.parts()[1].start, "-s", "UUID", "-o", "value", img.path).strip()
        with img.dev(1) as dev:
            sh("wipefs", "-a", dev)
            sh(f"mkfs.{kind}", "-f", dev)
        new = sh("blkid", "-p", "-O", img.parts()[1].start, "-s", "UUID", "-o", "value", img.path).strip()
        with img.mounted(1) as d:
            sh("tar", "-C", d, "-xf", img.path + ".tar")
            edit(f"{d}/etc/fstab", rf"UUID={old}(\s+/\s+)ext4\s+\S+", rf"UUID={new}\1{kind} defaults")
            edit(f"{d}/boot/grub/grub.cfg", old, new)
        os.unlink(img.path + ".tar")
        with img.whole() as (disk, parts), tempfile.TemporaryDirectory() as d:
            sh("mount", parts[1], d)           # GRUB must be able to read the new file system
            try:
                sh("grub-install", "--target=i386-pc", f"--boot-directory={d}/boot", disk)
            finally:
                sh("umount", d)
    return inject


case("healthy-xfs", "bios", "")(convert("xfs"))
case("healthy-btrfs", "bios", "")(convert("btrfs"))


# --- Linux: configuration and files -----------------------------------------------
@linux("fstab-missing-device", "linux.fstab.missing_device", True, ("uefi", "bios"))
def _(d):
    with open(f"{d}/etc/fstab", "a") as f:
        f.write(f"UUID={MISSING} /data ext4 defaults 0 2\n")


@linux("fstab-nofail-is-fine", "")
def _(d):
    with open(f"{d}/etc/fstab", "a") as f:
        f.write(f"UUID={MISSING} /data ext4 defaults,nofail 0 2\nUUID={MISSING} /usb ext4 noauto 0 0\n")


@linux("fstab-missing-swap", "linux.fstab.missing_swap")
def _(d):
    edit(f"{d}/etc/fstab", r"^UUID=\S+(\s+\S+\s+swap)", rf"UUID={MISSING}\1")


@linux("kernel-missing", "linux.kernel.missing", True, ("uefi", "bios"))
def _(d):
    sh("bash", "-c", f"rm {d}/boot/vmlinuz-*")


@linux("initramfs-missing", "linux.initramfs.missing", True, ("uefi", "bios"))
def _(d):
    sh("bash", "-c", f"rm {d}/boot/initrd.img-*")


@linux("initramfs-empty", "linux.initramfs.damaged", True)
def _(d):
    sh("bash", "-c", f"truncate -s 0 {d}/boot/initrd.img-*")


@linux("initramfs-garbage", "linux.initramfs.damaged", True)
def _(d):
    sh("bash", "-c", f"for f in {d}/boot/initrd.img-*; do dd if=/dev/urandom of=$f bs=1M count=8; done")


@linux("initramfs-cut-short", "linux.initramfs.damaged", True)
def _(d):
    sh("bash", "-c", f"for f in {d}/boot/initrd.img-*; do s=$(stat -c%s $f); truncate -s $((s/3)) $f; done")


@linux("modules-missing", "linux.modules.missing", True)
def _(d):
    sh("bash", "-c", f"rm -r {d}/usr/lib/modules/*")


@linux("grub-cfg-missing", "linux.grub.config_missing", True, ("uefi", "bios"))
def _(d):
    os.unlink(f"{d}/boot/grub/grub.cfg")


@linux("grub-cfg-empty", "linux.grub.config_missing", True)
def _(d):
    sh("truncate", "-s", "0", f"{d}/boot/grub/grub.cfg")


@linux("grub-modules-missing", "linux.grub.files_missing", True, ("bios",))
def _(d):
    sh("rm", "-r", f"{d}/boot/grub/i386-pc")


@linux("grub-wrong-root", "linux.boot.wrong_root", True, ("uefi", "bios"))
def _(d):
    edit(f"{d}/boot/grub/grub.cfg", r"root=UUID=\S+", f"root=UUID={MISSING}")


@linux("init-missing", "linux.init.missing", True)
def _(d):
    for p in ("usr/sbin/init", "usr/lib/systemd/systemd"):
        if os.path.lexists(f"{d}/{p}"):
            os.unlink(f"{d}/{p}")


@linux("dpkg-interrupted", "linux.packages.unfinished")
def _(d):
    edit(f"{d}/var/lib/dpkg/status", r"^(Package: login\n(?:.+\n)*?Status: install ok )installed", r"\1half-configured")


@linux("root-full", "fs.full")
def _(d):
    import subprocess
    subprocess.run(["dd", "if=/dev/zero", f"of={d}/var/big", "bs=1M"], capture_output=True)


@case("clone-new-uuid", "uefi", "linux.boot.wrong_root", True, also=["linux.fstab.missing_device"])
def _(img):
    with img.dev(2) as dev:
        sh("e2fsck", "-fy", dev)
        sh("tune2fs", "-U", "11111111-2222-4333-8444-555555555555", dev)


# --- boot sector, partition table, EFI ----------------------------------------------
@case("mbr-code-zeroed", "bios", "disk.mbr.boot_code_missing", True)
def _(img):
    img.write(0, b"\0" * 440)


@case("mbr-signature-gone", "bios", "disk.mbr.signature_missing", True, also=["fw.mode_mismatch"])
def _(img):
    img.write(510, b"\0\0")


@case("mbr-sector-zeroed", "bios", "disk.table.missing", True)
def _(img):
    img.write(0, b"\0" * 512)


@case("grub-core-zeroed", "bios", "disk.grub_core_missing", True)
def _(img):
    img.write(512, b"\0" * ((1 << 20) - 512))


@case("gpt-primary-zeroed", "uefi", "disk.gpt.primary_damaged")
def _(img):
    img.write(512, b"\0" * 512)


@case("gpt-entries-garbage", "uefi", "disk.gpt.primary_damaged")
def _(img):
    img.write(1024, os.urandom(4096))


@case("gpt-backup-zeroed", "uefi", "disk.gpt.backup_damaged")
def _(img):
    img.write(-512, b"\0" * 512)


@case("gpt-both-zeroed", "uefi", "disk.gpt.destroyed", True)
def _(img):
    img.write(512, b"\0" * 33 * 512)
    img.write(-33 * 512, b"\0" * 33 * 512)


@case("esp-boot-sector-zeroed", "uefi", "uefi.esp.damaged", True)
def _(img):
    img.write(img.parts()[1].start, b"\0" * 512)


@case("esp-wiped", "uefi", "uefi.esp.damaged", True)
def _(img):
    img.write(img.parts()[1].start, b"\0" * (8 << 20))


@case("esp-empty", "uefi", "linux.bootloader.missing", True)
def _(img):
    with img.mounted(1) as d:
        sh("rm", "-r", f"{d}/EFI")


@case("esp-deleted", "uefi", "uefi.esp.missing", True, also=["linux.fstab.missing_device"])
def _(img):
    sh("sgdisk", "-d", "1", img.path)


# --- file systems ----------------------------------------------------------------------
@case("ext4-superblock-zeroed", "uefi", "fs.superblock_damaged", True)
def _(img):
    img.write(img.parts()[2].start + 1024, b"\0" * 1024)


@case("ext4-superblock-zeroed-bios", "bios", "fs.superblock_damaged", True)
def _(img):
    img.write(img.parts()[1].start + 1024, b"\0" * 1024)


@case("ext4-inode-damage", "uefi", "fs.corrupt", True)
def _(img):
    with img.dev(2) as dev:
        sh("debugfs", "-w", "-R", "clri /etc/hostname", dev)
        sh("debugfs", "-w", "-R", "clri /var/lib/dpkg", dev)


@case("ext4-error-flag", "bios", "fs.corrupt")
def _(img):
    with img.dev(1) as dev:
        sh("debugfs", "-w", "-R", "ssv state 2", dev)


@case("ext4-wiped", "uefi", "fs.unrecognized", True, also=["linux.fstab.missing_device"])
def _(img):
    p = img.parts()[2]
    chunk = os.urandom(1 << 20)
    for off in range(0, p.size - (1 << 20), 1 << 20):
        img.write(p.start + off, chunk)


@case("ext4-unclean-journal", "bios", "")
def _(img):
    with img.dev(1) as dev:
        sh("debugfs", "-w", "-R", "feature needs_recovery", dev)


def fake_fs(kind, damage):
    def inject(img):
        convert(kind)(img)
        damage(img, img.parts()[1])
    return inject


case("xfs-superblock-zeroed", "bios", "fs.superblock_damaged", True)(fake_fs("xfs", lambda i, p: i.write(p.start, b"\0" * 512)))
case("btrfs-superblock-zeroed", "bios", "fs.superblock_damaged", True)(
    fake_fs("btrfs", lambda i, p: i.write(p.start + 65536, b"\0" * 4096)))
case("xfs-metadata-damage", "bios", "fs.corrupt", True)(
    fake_fs("xfs", lambda i, p: i.write(p.start + 512, os.urandom(1024))))


# --- Windows (placeholder files, real structures) ------------------------------------------
def windows(id, expect, bases=("winuefi", "winbios"), part="win", also=()):
    """part: which partition is mounted for the injector."""
    def add(fn):
        for b in bases:
            num = {("winuefi", "win"): 3, ("winbios", "win"): 2}.get((b, part), 1)

            def inject(img, num=num, b=b):
                with img.mounted(num) as d:
                    fn(d, "EFI/Microsoft/Boot" if b == "winuefi" else "Boot")
            case(f"{id}-{b[3:]}" if len(bases) > 1 else id, b, expect, also=also)(inject)
        return fn
    return add


@windows("bcd-missing", "win.bcd.missing", part="boot")
def _(d, boot):
    os.unlink(f"{d}/{boot}/BCD")


@windows("bcd-garbage", "win.bcd.damaged", part="boot")
def _(d, boot):
    with open(f"{d}/{boot}/BCD", "r+b") as f:
        f.write(os.urandom(2048))


@windows("bcd-empty", "win.bcd.damaged", ("winuefi",), part="boot")
def _(d, boot):
    sh("truncate", "-s", "0", f"{d}/{boot}/BCD")


@windows("bcd-no-windows-entry", "win.bcd.damaged", ("winuefi",), part="boot")
def _(d, boot):
    hive(TMP, winfix.bcd_tree(b"", "", with_entry=False))
    sh("cp", TMP, f"{d}/{boot}/BCD")


@windows("bcd-wrong-partition", "win.bcd.wrong_device", part="boot")
def _(d, boot):
    wrong = winfix.device(MISSING, winfix.DISK) if "EFI" in boot else winfix.device(start=777 << 20, signature=winfix.SIGNATURE)
    hive(TMP, winfix.bcd_tree(wrong, "\\Windows\\system32\\winload.efi"))
    sh("cp", TMP, f"{d}/{boot}/BCD")


@windows("bootmgfw-missing", "win.bootmgr.missing", ("winuefi",), part="boot")
def _(d, boot):
    os.unlink(f"{d}/{boot}/bootmgfw.efi")


@windows("bootmgr-missing", "win.bootmgr.missing", ("winbios",), part="boot")
def _(d, boot):
    os.unlink(f"{d}/bootmgr")


@windows("winload-missing", "win.loader.missing")
def _(d, boot):
    os.unlink(f"{d}/Windows/System32/winload.efi")
    os.unlink(f"{d}/Windows/System32/winload.exe")


@windows("ntoskrnl-missing", "win.system_files.missing")
def _(d, boot):
    os.unlink(f"{d}/Windows/System32/ntoskrnl.exe")


@windows("ntdll-empty", "win.system_files.missing", ("winuefi",))
def _(d, boot):
    sh("truncate", "-s", "0", f"{d}/Windows/System32/ntdll.dll")


@windows("system-hive-missing", "win.registry.damaged", ("winuefi",))
def _(d, boot):
    os.unlink(f"{d}/Windows/System32/config/SYSTEM")


@windows("system-hive-garbage", "win.registry.damaged")
def _(d, boot):
    with open(f"{d}/Windows/System32/config/SYSTEM", "r+b") as f:
        f.write(os.urandom(4096))


@windows("software-hive-zeroed", "win.registry.damaged", ("winuefi",))
def _(d, boot):
    p = f"{d}/Windows/System32/config/SOFTWARE"
    n = os.path.getsize(p)
    with open(p, "r+b") as f:
        f.write(b"\0" * n)


def _system(d, **changes):
    hive(TMP, winfix.system_tree(**changes))
    sh("cp", TMP, f"{d}/Windows/System32/config/SYSTEM")


@windows("ahci-driver-disabled", "win.driver.boot_disabled", ("winuefi",))
def _(d, boot):
    _system(d, storahci=4)


@windows("disk-driver-disabled", "win.driver.boot_disabled", ("winbios",))
def _(d, boot):
    _system(d, disk=4)


@windows("volmgr-missing", "win.driver.boot_disabled", ("winuefi",))
def _(d, boot):
    _system(d, volmgr=None)


@windows("update-pending", "win.update.pending", ("winuefi",))
def _(d, boot):
    os.makedirs(f"{d}/Windows/WinSxS", exist_ok=True)
    with open(f"{d}/Windows/WinSxS/pending.xml", "w") as f:
        f.write("<PendingTransaction/>")


@windows("bluescreen-7b", "win.bugcheck", ("winuefi",))
def _(d, boot):
    os.makedirs(f"{d}/Windows/Minidump")
    head = bytearray(4096)
    head[:8] = b"PAGEDU64"
    struct.pack_into("<I", head, 0x38, 0x7B)
    with open(f"{d}/Windows/Minidump/122026-1000-01.dmp", "wb") as f:
        f.write(head)


@windows("hibernated-is-a-note", "", ("winuefi",))
def _(d, boot):
    with open(f"{d}/hiberfil.sys", "wb") as f:
        f.write(b"HIBR" + b"\0" * 8188)


@windows("windows-drive-full", "fs.full", ("winuefi",))
def _(d, boot):
    import subprocess
    subprocess.run(["dd", "if=/dev/zero", f"of={d}/Users/big", "bs=64K"], capture_output=True)


@case("ntfs-boot-sector-zeroed", "winuefi", "fs.superblock_damaged", also=["win.bcd.wrong_device"])
def _(img):
    img.write(img.parts()[3].start, b"\0" * 512)


@case("ntfs-mft-destroyed", "winuefi", "fs.mount_failed")
def _(img):
    start = img.parts()[3].start
    bs = img.read(start, 512)
    cluster = struct.unpack_from("<H", bs, 11)[0] * bs[13]
    for field_at in (48, 56):                     # MFT and its mirror
        img.write(start + struct.unpack_from("<Q", bs, field_at)[0] * cluster, os.urandom(16384))


@case("ntfs-dirty", "winuefi", "fs.ntfs_dirty")
def _(img):
    with img.dev(3) as dev:
        sh("ntfsfix", dev)


@case("ntfs-folder-list-damaged", "winuefi", "fs.corrupt", also=["win.loader.missing", "win.system_files.missing"])
def _(img):
    with img.mounted(3) as d:                      # enough files that the list doesn't fit next to the folder's name
        for i in range(400):
            open(f"{d}/Windows/System32/some-long-file-name-{i}.dll", "w").close()
    with img.dev(3) as dev:
        text = subprocess.run(["ntfsinfo", "-f", "-v", "-F", "/Windows/System32", dev], capture_output=True, text=True).stdout
        runs = re.findall(r"^\s+0x[0-9a-f]+\s+0x([0-9a-f]+)\s+0x([0-9a-f]+)$", text.split("$INDEX_ALLOCATION")[1], re.M)
        size = int(re.search(r"Cluster Size: (\d+)", subprocess.run(["ntfsinfo", "-m", dev], capture_output=True, text=True).stdout).group(1))
        with open(dev, "r+b") as f:
            for at, n in runs:
                f.seek(int(at, 16) * size)
                f.write(os.urandom(int(n, 16) * size))


@case("win-esp-formatted", "winuefi", "win.bcd.missing", also=["win.bootmgr.missing"])
def _(img):
    with img.dev(1) as dev:
        sh("mkfs.fat", "-F", "32", dev)


@case("win-esp-destroyed", "winuefi", "uefi.esp.damaged")
def _(img):
    img.write(img.parts()[1].start, os.urandom(8 << 20))


@case("win-esp-deleted", "winuefi", "uefi.esp.missing")
def _(img):
    sh("sgdisk", "-d", "1", img.path)


@case("win-gpt-primary-zeroed", "winuefi", "disk.gpt.primary_damaged")
def _(img):
    img.write(512, b"\0" * 512 * 33)


@case("win-mbr-code-zeroed", "winbios", "disk.mbr.boot_code_missing")
def _(img):
    img.write(0, b"\0" * 440)


@case("win-mbr-no-active", "winbios", "disk.mbr.no_active")
def _(img):
    img.write(446, b"\0")


@case("bitlocker-bcd-missing", "winuefi", "win.bcd.missing")
def _(img):
    img.write(img.parts()[3].start + 3, b"-FVE-FS-")
    with img.mounted(1) as d:
        os.unlink(f"{d}/EFI/Microsoft/Boot/BCD")


@case("bitlocker-healthy", "winuefi", "")
def _(img):
    img.write(img.parts()[3].start + 3, b"-FVE-FS-")


# --- second set: written after the engine, run once before any fix (docs/diagnosis.md) ---------
def to_lvm(img, extra=None):
    """The bios guest's root on an LVM volume (not started in QEMU: the guest has no LVM)."""
    vg = "vg" + os.urandom(4).hex()
    with img.mounted(1) as d:
        sh("tar", "-C", d, "-cf", img.path + ".tar", ".")
    udev = ["--config", "activation{udev_sync=0 udev_rules=0} global{locking_type=1}"]
    with img.dev(1) as dev:
        only = ["--devices", dev]
        sh("wipefs", "-a", dev)
        sh("lvm", "pvcreate", *only, *udev, "-ff", "-y", dev)
        sh("lvm", "vgcreate", *only, *udev, vg, dev)
        sh("lvm", "lvcreate", *only, *udev, "-y", "-Zn", "-Wn", "-l", "100%FREE", "-n", "root", vg)
        try:
            node = f"/dev/mapper/{vg}-root"
            sh("mkfs.ext4", "-q", "-F", node)
            with tempfile.TemporaryDirectory() as d:
                sh("mount", node, d)
                try:
                    sh("tar", "-C", d, "-xf", img.path + ".tar")
                    edit(f"{d}/etc/fstab", r"^UUID=\S+(\s+/\s)", rf"{node}\1")
                    edit(f"{d}/boot/grub/grub.cfg", r"root=UUID=\S+", f"root={node}")
                    edit(f"{d}/boot/grub/grub.cfg", r"^.*--fs-uuid.*$", "")
                    if extra:
                        extra(d)
                finally:
                    sh("umount", d)
        finally:
            sh("lvm", "vgchange", *only, *udev, "-an", vg)
            os.unlink(img.path + ".tar")


case("lvm-healthy", "bios", "", None)(to_lvm)
case("lvm-initramfs-missing", "bios", "linux.initramfs.missing", None)(
    lambda img: to_lvm(img, lambda d: sh("bash", "-c", f"rm {d}/boot/initrd.img-*")))


@case("luks-root", "bios", "", None)
def _(img):
    img.write(img.parts()[1].start, b"LUKS\xba\xbe\0\2" + b"\0" * 160 + MISSING.encode() + b"\0" * 4000)


@linux("fstab-empty", "linux.fstab.missing", None)
def _(d):
    sh("truncate", "-s", "0", f"{d}/etc/fstab")


@linux("fstab-bad-type", "linux.fstab.invalid", True)
def _(d):
    edit(f"{d}/etc/fstab", r"(/boot/efi\s+)vfat", r"\1vfta")


@linux("ld-so-missing", "linux.init.missing", True)
def _(d):
    sh("bash", "-c", f"rm -f {d}/usr/lib64/ld-linux-x86-64.so.2 {d}/usr/lib/x86_64-linux-gnu/ld-linux-x86-64.so.2")


@linux("kernel-empty", "linux.kernel.damaged", True)
def _(d):
    sh("bash", "-c", f"truncate -s 0 {d}/boot/vmlinuz-*")


@case("ext4-journal-garbage", "bios", "fs.corrupt", None)
def _(img):
    with img.dev(1) as dev:
        block = int(sh("debugfs", "-R", "bmap <8> 0", dev).split()[-1])
        size = int(re.search(r"Block size:\s+(\d+)", sh("dumpe2fs", "-h", dev)).group(1))
    img.write(img.parts()[1].start + block * size, os.urandom(4096))


@case("ext4-descriptors-zeroed", "uefi", "fs.corrupt", None)
def _(img):
    img.write(img.parts()[2].start + 4096, b"\0" * 4096)


@case("esp-fat-garbage", "uefi", "uefi.esp.damaged", None, also=["fs.corrupt", "linux.bootloader.missing"])
def _(img):
    img.write(img.parts()[1].start + 32 * 512, os.urandom(1 << 20))


@case("esp-grub-stub-missing", "uefi", "linux.grub.config_missing", True)
def _(img):
    with img.mounted(1) as d:
        sh("bash", "-c", f"rm -f {d}/EFI/*/grub.cfg")


@case("mbr-root-entry-lost", "bios", "disk.partition.lost", True)
def _(img):
    img.write(446, b"\0" * 16)


@windows("loader-path-wrong", "win.loader.missing", ("winuefi",), part="boot")
def _(d, boot):
    hive(TMP, winfix.bcd_tree(winfix.device(winfix.WIN, winfix.DISK), "\\Windows\\system32\\winloadx.efi"))
    sh("cp", TMP, f"{d}/{boot}/BCD")


@windows("system-hive-cut-short", "win.registry.damaged", ("winuefi",))
def _(d, boot):
    sh("truncate", "-s", "4096", f"{d}/Windows/System32/config/SYSTEM")


@windows("bcd-cut-short", "win.bcd.damaged", part="boot")
def _(d, boot):
    sh("truncate", "-s", "4200", f"{d}/{boot}/BCD")


@windows("bootmgfw-empty", "win.bootmgr.missing", ("winuefi",), part="boot")
def _(d, boot):
    sh("truncate", "-s", "0", f"{d}/{boot}/bootmgfw.efi")


@case("win-boot-partition-formatted", "winbios", "win.bcd.missing", also=["win.bootmgr.missing"])
def _(img):
    with img.dev(1) as dev:
        sh("mkfs.ntfs", "-Q", "-F", dev)


# Both answers are right; the lost partition is the cause, the wrong device its result.
@case("win-partition-lost", "winuefi", "disk.partition.lost", also=["win.bcd.wrong_device"])
def _(img):
    sh("sgdisk", "-d", "3", img.path)


@case("win-two-faults", "winuefi", "disk.gpt.primary_damaged", also=["win.bcd.missing"])
def _(img):
    with img.mounted(1) as d:
        os.unlink(f"{d}/EFI/Microsoft/Boot/BCD")
    img.write(512, b"\0" * 512)


SECOND = [c.id for c in CASES[[c.id for c in CASES].index("lvm-healthy"):]]


@case("fallback-loader-removed", "uefi", "", True)
def _(img):
    # Fine on a PC whose firmware has an entry for it; the test VM has none.
    with img.mounted(1) as d:
        sh("rm", "-r", f"{d}/EFI/BOOT")


CASES[-1].live = "uefi.no_boot_entry"


# --- third set: for the repairs, run once before any fix (docs/repair.md) -------------------------
def _regback(d, names=("SYSTEM",)):
    os.makedirs(f"{d}/Windows/System32/config/RegBack", exist_ok=True)
    for n in names:
        sh("cp", f"{d}/Windows/System32/config/{n}", f"{d}/Windows/System32/config/RegBack/{n}")


@windows("regback-system-garbage", "win.registry.damaged")
def _(d, boot):
    _regback(d)
    with open(f"{d}/Windows/System32/config/SYSTEM", "r+b") as f:
        f.write(os.urandom(4096))
    for n in ("LOG1", "LOG2"):
        winfix._put(f"{d}/Windows/System32/config/SYSTEM.{n}")


@windows("regback-software-missing", "win.registry.damaged", ("winuefi",))
def _(d, boot):
    _regback(d, ("SOFTWARE",))
    os.unlink(f"{d}/Windows/System32/config/SOFTWARE")


@windows("driver-off-and-hibernated", "win.driver.boot_disabled", ("winuefi",))
def _(d, boot):
    _system(d, stornvme=4)
    with open(f"{d}/hiberfil.sys", "wb") as f:
        f.write(b"HIBR" + b"\0" * 8188)


@windows("driver-off-unfinished-registry", "win.driver.boot_disabled", ("winuefi",))
def _(d, boot):
    _system(d, storahci=4)
    with open(f"{d}/Windows/System32/config/SYSTEM", "r+b") as f:
        head = bytearray(f.read(512))
        struct.pack_into("<I", head, 4, struct.unpack_from("<I", head, 8)[0] + 1)
        x = 0
        for (w,) in struct.iter_unpack("<I", bytes(head[:508])):
            x ^= w
        struct.pack_into("<I", head, 508, x)
        f.seek(0)
        f.write(head)


@case("bitlocker-gpt-primary-zeroed", "winuefi", "disk.gpt.primary_damaged")
def _(img):
    img.write(img.parts()[3].start + 3, b"-FVE-FS-")
    img.write(512, b"\0" * 512)


def _forget_kernel_sums(d):
    """As if the kernel came from another build than SystemRevive's."""
    sh("bash", "-c", f"sed -i 's/^[0-9a-f]*/00000000000000000000000000000000/' {d}/var/lib/dpkg/info/linux-image-*.md5sums")


@linux("kernel-missing-other-build", "linux.kernel.missing", True, ("uefi", "bios"))
def _(d):
    _forget_kernel_sums(d)
    sh("bash", "-c", f"rm {d}/boot/vmlinuz-*")


@linux("modules-missing-other-build", "linux.modules.missing", True)
def _(d):
    _forget_kernel_sums(d)
    sh("bash", "-c", f"rm -r {d}/usr/lib/modules/*")


@linux("new-kernel-damaged-old-one-fine", "linux.kernel.damaged", True)
def _(d):
    _forget_kernel_sums(d)
    v = next(n for n in os.listdir(f"{d}/usr/lib/modules"))
    new = v.replace("6.12.", "6.13.", 1)
    os.makedirs(f"{d}/usr/lib/modules/{new}/kernel")
    winfix._put(f"{d}/usr/lib/modules/{new}/kernel/x.ko")
    winfix._put(f"{d}/boot/vmlinuz-{new}", b"")
    sh("cp", f"{d}/boot/initrd.img-{v}", f"{d}/boot/initrd.img-{new}")
    edit(f"{d}/boot/grub/grub.cfg", re.escape(v), new)


@linux("three-faults-at-once", "linux.fstab.missing_device", True, ("uefi", "bios"),
       also=["linux.initramfs.missing", "linux.grub.config_missing"])
def _(d):
    sh("bash", "-c", f"rm {d}/boot/initrd.img-* {d}/boot/grub/grub.cfg")
    with open(f"{d}/etc/fstab", "a") as f:
        f.write(f"UUID={MISSING} /data ext4 defaults 0 2\n")


@case("superblock-hides-missing-initramfs", "uefi", "fs.superblock_damaged", True)
def _(img):
    with img.mounted(2) as d:
        sh("bash", "-c", f"rm {d}/boot/initrd.img-*")
    img.write(img.parts()[2].start + 1024, b"\0" * 1024)


def after_convert(kind, fn):
    def inject(img):
        convert(kind)(img)
        with img.mounted(1) as d:
            fn(d)
    return inject


for _k in ("xfs", "btrfs"):
    case(f"{_k}-initramfs-missing", "bios", "linux.initramfs.missing", True)(
        after_convert(_k, lambda d: sh("bash", "-c", f"rm {d}/boot/initrd.img-*")))
    case(f"{_k}-grub-cfg-missing", "bios", "linux.grub.config_missing", True)(
        after_convert(_k, lambda d: os.unlink(f"{d}/boot/grub/grub.cfg")))
case("lvm-grub-cfg-missing", "bios", "linux.grub.config_missing", None)(
    lambda img: to_lvm(img, lambda d: os.unlink(f"{d}/boot/grub/grub.cfg")))


@case("linux-hibernated", "bios", "linux.initramfs.missing", None)
def _(img):
    with img.mounted(1) as d:
        sh("bash", "-c", f"rm {d}/boot/initrd.img-*")
    img.write(img.parts()[2].start + 4086, b"S1SUSPEND\0")


def separate_boot(fn):
    """The bios guest with /boot on a partition of its own (in place of the swap)."""
    def inject(img):
        with img.dev(2) as dev:
            sh("wipefs", "-a", dev)
            sh("mkfs.ext4", "-q", "-F", dev)
            new = sh("blkid", "-p", "-s", "UUID", "-o", "value", dev).strip()
        with img.whole() as (disk, parts), tempfile.TemporaryDirectory() as d:
            sh("mount", parts[1], d)
            try:
                os.rename(f"{d}/boot", f"{d}/boot.old")
                os.mkdir(f"{d}/boot")
                old = re.search(r"UUID=(\S+)\s+/\s", open(f"{d}/etc/fstab").read()).group(1)
                edit(f"{d}/etc/fstab", r"^UUID=\S+\s+\S+\s+swap.*$", f"UUID={new} /boot ext4 defaults 0 2")
                sh("mount", parts[2], f"{d}/boot")
                try:
                    sh("bash", "-c", f"cp -a {d}/boot.old/. {d}/boot/ && rm -r {d}/boot.old")
                    edit(f"{d}/boot/grub/grub.cfg", r"(--fs-uuid.*)" + old, r"\g<1>" + new)
                    edit(f"{d}/boot/grub/grub.cfg", r"(\s(?:linux|initrd)\s+)/boot/", r"\1/")
                    sh("grub-install", "--target=i386-pc", f"--boot-directory={d}/boot", disk)
                    if fn:
                        fn(d)
                finally:
                    sh("umount", f"{d}/boot")
            finally:
                sh("umount", d)
    return inject


case("separate-boot-healthy", "bios", "")(separate_boot(None))
case("separate-boot-initramfs-missing", "bios", "linux.initramfs.missing", True)(
    separate_boot(lambda d: sh("bash", "-c", f"rm {d}/boot/initrd.img-*")))
case("separate-boot-kernel-missing", "bios", "linux.kernel.missing", True)(
    separate_boot(lambda d: sh("bash", "-c", f"rm {d}/boot/vmlinuz-*")))
case("separate-boot-grub-cfg-missing", "bios", "linux.grub.config_missing", True)(
    separate_boot(lambda d: os.unlink(f"{d}/boot/grub/grub.cfg")))

# --- fourth set: Windows beyond starting up ----------------------------------------------------
CONFIG, LOGS = "Windows/System32/config", "Windows/System32/winevt/Logs"
FOURTH_FROM = len(CASES)
DEFENDER, UPDATES = "Microsoft-Windows-Windows Defender", "Microsoft-Windows-WindowsUpdateClient"


def _software(d, **kw):
    hive(TMP, winfix.software_tree(**kw))
    sh("cp", TMP, f"{d}/{CONFIG}/SOFTWARE")


def _events(d, *events, log="System"):
    """events: (provider, id, level, seconds before the end, data)"""
    new = [(p, i, level, winfix.NOW - ago, data) for p, i, level, ago, data in events]
    old = winfix.healthy_events() if log == "System" else []
    winfix._put(f"{d}/{LOGS}/{log}.evtx", winmade.event_log(sorted(old + new, key=lambda e: e[3])))


@windows("core-file-bit-flipped", "win.system_files.damaged", ("winuefi",))
def _(d, boot):
    with open(f"{d}/Windows/System32/ntdll.dll", "r+b") as f:
        f.seek(3000)
        f.write(b"\x91")


@windows("other-file-zeroed", "win.system_files.damaged", ("winbios",))
def _(d, boot):
    winfix._put(f"{d}/Windows/System32/shell32.dll", b"\0" * 8704)


@windows("boot-driver-cut-short", "win.system_files.damaged", ("winuefi",))
def _(d, boot):
    sh("truncate", "-s", "4096", f"{d}/Windows/System32/drivers/volsnap.sys")


@windows("sfc-gave-up", "win.system_files.damaged", ("winuefi",))
def _(d, boot):
    winfix._put(f"{d}/Windows/Logs/CBS/CBS.log",
                b'2026-09-20 10:11:12, Info                  CSI    00000220 [SR] Cannot repair member file [l:12]"comctl32.dll" of '
                b"Microsoft.Windows.Common-Controls, version 6.0.26100.1, arch amd64 in the store, hash mismatch\r\n")


@windows("store-damaged", "win.component_store.damaged", ("winuefi",))
def _(d, boot):
    winfix._put(f"{d}/Windows/Logs/CBS/CBS.log", b"2026-09-20 10:11:12, Error                 CBS    Failed to pin deployment "
                                                 b"[HRESULT = 0x80073712 - ERROR_SXS_COMPONENT_STORE_CORRUPT]\r\n")


@windows("essential-driver-file-gone", "win.driver.file_missing", ("winuefi",))
def _(d, boot):
    os.unlink(f"{d}/Windows/System32/drivers/volsnap.sys")


@windows("removed-antivirus-left-a-driver", "win.driver.file_missing", ("winbios",))
def _(d, boot):
    _system(d, extra={"oldav": {"@Start": 1, "@Type": 2, "@ErrorControl": 1, "@ImagePath": "system32\\drivers\\oldav.sys"}})


@windows("driver-gone-and-antivirus-left-one", "win.driver.file_missing", ("winuefi",))
def _(d, boot):
    _system(d, extra={"oldav": {"@Start": 1, "@Type": 2, "@ErrorControl": 1, "@ImagePath": "system32\\drivers\\oldav.sys"}})
    os.unlink(f"{d}/Windows/System32/drivers/volsnap.sys")


@windows("disk-filter-gone", "win.driver.filter_broken", ("winuefi",))
def _(d, boot):
    _system(d, control={"Class": {winfix.CLASS: {"@UpperFilters": ["partmgr", "snapman"]}}})


@windows("userinit-gone", "win.signin.settings", ("winuefi",))
def _(d, boot):
    _software(d, logon={"@Userinit": "C:\\Windows\\system32\\userinlt.exe,"})


@windows("shell-replaced", "win.signin.settings", ("winbios",))
def _(d, boot):
    winfix._put(f"{d}/ProgramData/svc/shell.exe", winmade.program("x", "Nobody"))
    _software(d, logon={"@Shell": "C:\\ProgramData\\svc\\shell.exe"})


@windows("csrss-entry-lost", "win.session.settings", ("winuefi",))
def _(d, boot):
    _system(d, control={"Session Manager": {"SubSystems": {"@Windows": ""}}})


@windows("rpc-service-off", "win.service.disabled", ("winuefi",))
def _(d, boot):
    _system(d, extra={"RpcSs": {"@Start": 4, "@Type": 32, "@ErrorControl": 1}})


@windows("sam-zeroed", "win.registry.partly_damaged", ("winuefi",))
def _(d, boot):
    winfix._put(f"{d}/{CONFIG}/SAM", b"\0" * 8192)


@windows("programs-do-not-open", "win.exe_association", ("winuefi",))
def _(d, boot):
    _software(d, exe='"C:\\Users\\Kim\\av.exe" "%1" %*')


@windows("setup-never-finished", "win.setup_unfinished", ("winuefi",))
def _(d, boot):
    _system(d, setup={"@SystemSetupInProgress": 1, "@SetupType": 2, "@CmdLine": "oobe\\windeploy.exe"})


@windows("safe-mode-stuck", "win.safe_mode_stuck", ("winuefi",), part="boot")
def _(d, boot):
    tree = winfix.bcd_tree(winfix.device(winfix.WIN, winfix.DISK), "\\Windows\\system32\\winload.efi")
    tree["Objects"][winfix.LOADER]["Elements"]["25000080"] = {"@Element": b"\0" * 8}
    hive(TMP, tree)
    sh("cp", TMP, f"{d}/{boot}/BCD")


@windows("profile-zeroed", "win.profile.damaged", ("winuefi",))
def _(d, boot):
    winfix._put(f"{d}/Users/Kim/NTUSER.DAT", b"\0" * 8192)


@windows("profile-set-aside", "win.profile.damaged", ("winbios",))
def _(d, boot):
    _software(d, profiles={winfix.SID + ".bak": {"@ProfileImagePath": "C:\\Users\\Kim"}})


@windows("updates-fail", "win.update.failed", ("winuefi",))
def _(d, boot):
    _events(d, *[(UPDATES, 20, 2, n * 3600, {"errorCode": "0x800f0922", "updateTitle": "Cumulative Update KB5000002"}) for n in (30, 20, 10)])


@windows("update-failed-then-worked", "", ("winuefi",))
def _(d, boot):
    title = {"updateTitle": "Cumulative Update KB5000002"}
    _events(d, (UPDATES, 20, 2, 9000, {"errorCode": "0x800f0922", **title}), (UPDATES, 19, 4, 5000, title))


@windows("disk-errors-in-log", "hw.windows_disk_errors", ("winuefi",))
def _(d, boot):
    _events(d, *[("disk", 7, 2, n * 60, {"0": "\\Device\\Harddisk0\\DR0"}) for n in range(1, 6)])


@windows("power-keeps-failing", "win.unexpected_shutdowns", ("winuefi",))
def _(d, boot):
    _events(d, *[("Microsoft-Windows-Kernel-Power", 41, 1, n * 7200, {"BugcheckCode": "0", "PowerButtonTimestamp": "0"}) for n in range(1, 5)])


@windows("registry-was-recovered", "win.registry.recovered", ("winuefi",))
def _(d, boot):
    _events(d, ("Microsoft-Windows-Kernel-General", 5, 2, 600, {"ExtraString": "\\SystemRoot\\System32\\Config\\SOFTWARE"}))


@windows("crash-only-in-the-log", "win.bugcheck", ("winuefi",))
def _(d, boot):
    _events(d, ("Microsoft-Windows-WER-SystemErrorReporting", 1001, 2, 600,
                {"param1": "0x00000133 (0x0000000000000001, 0x0000000000001e00, 0xfffff80000000000, 0x0000000000000000)"}))


@windows("desktop-keeps-crashing", "win.app_crashing", ("winuefi",))
def _(d, boot):
    _events(d, *[("Application Error", 1000, 2, n * 60, {"AppName": "explorer.exe", "ModuleName": "badext64.dll"}) for n in range(1, 8)],
            log="Application")


@windows("defender-found-something", "mal.seen_by_windows", ("winuefi",))
def _(d, boot):
    what = {"Detection ID": "{A}", "Threat Name": "Trojan:Win32/Test", "Path": "file:_C:\\Users\\Kim\\x.exe"}
    _events(d, (DEFENDER, 1116, 3, 900, what), (DEFENDER, 1118, 2, 800, {**what, "Error Code": "0x80508023"}), log=DEFENDER + "%4Operational")


@windows("defender-removed-it", "", ("winuefi",))
def _(d, boot):
    what = {"Detection ID": "{A}", "Threat Name": "Trojan:Win32/Test"}
    _events(d, (DEFENDER, 1116, 3, 900, what), (DEFENDER, 1117, 4, 800, {**what, "Error Code": "0x00000000"}), log=DEFENDER + "%4Operational")


@windows("starts-from-temp", "mal.autostart", ("winuefi",))
def _(d, boot):
    _software(d, run={"@Updater": "C:\\Users\\Kim\\AppData\\Local\\Temp\\upd.exe -s"})


@windows("security-sites-blocked", "mal.blocked_sites", ("winuefi",))
def _(d, boot):
    with open(f"{d}/Windows/System32/drivers/etc/hosts", "ab") as f:
        f.write(b"127.0.0.1 www.malwarebytes.com\r\n127.0.0.1 update.microsoft.com\r\n")


@windows("driver-crashes-windows", "win.driver.crashing", ("winuefi",), also=["win.bugcheck"])
def _(d, boot):
    drivers = [("ntoskrnl.exe", 0xFFFFF80000000000, 0x1000000), ("badnic.sys", 0xFFFFF80010000000, 0x20000)]
    for i in (1, 2):
        winfix._put(f"{d}/Windows/Minidump/12202{i}-1000-01.dmp", winmade.crash_dump(0xD1, (0, 2, 0, 0xFFFFF80010001234), drivers))
    winfix._put(f"{d}/Windows/System32/drivers/badnic.sys", winmade.program("x", "Bad Networks Inc."))


@windows("damaged-log-is-no-fault", "", ("winuefi",))
def _(d, boot):
    with open(f"{d}/{LOGS}/System.evtx", "r+b") as f:
        f.seek(4096 + 700)
        f.write(os.urandom(3000))


FOURTH = [c.id for c in CASES[FOURTH_FROM:]]

THIRD = [c.id for c in CASES[[c.id for c in CASES].index("regback-system-garbage-uefi"):] if c.id not in FOURTH]


# What repairing must lead to: "auto" (also without asking) unless listed here.
#   ask = works, but only after the user's explicit OK     no = refused, with a reason
#   partly = the main fault is repaired, another one isn't
REPAIR = {
    **dict.fromkeys(("mbr-sector-zeroed", "gpt-both-zeroed", "esp-deleted", "mbr-root-entry-lost", "win-partition-lost",
                     "win-esp-deleted", "driver-off-and-hibernated",
                     "bitlocker-gpt-primary-zeroed"), "ask"),
    # a repair could do damage
    **dict.fromkeys(("linux-hibernated", "driver-off-unfinished-registry"), "no"),
    # gone for good
    **dict.fromkeys(("ext4-wiped", "ntfs-mft-destroyed", "root-full", "windows-drive-full"), "no"),
    # no backup to restore from
    **dict.fromkeys(("system-hive-missing", "system-hive-garbage-uefi", "system-hive-garbage-bios", "software-hive-zeroed",
                     "system-hive-cut-short", "volmgr-missing"), "no"),
    # how Windows starts: always asks first, until more versions of Windows were tested
    **dict.fromkeys(("bcd-missing-uefi", "bcd-missing-bios", "bcd-garbage-uefi", "bcd-garbage-bios", "bcd-empty",
                     "bcd-no-windows-entry", "bcd-wrong-partition-uefi", "bcd-wrong-partition-bios", "bootmgfw-missing",
                     "bootmgr-missing", "win-esp-formatted", "win-esp-destroyed", "loader-path-wrong", "win-two-faults",
                     "bcd-cut-short-uefi", "bcd-cut-short-bios", "bootmgfw-empty", "win-boot-partition-formatted"), "ask"),
    # needs Windows' own tools, or the key of the drive
    **dict.fromkeys(("update-pending", "bluescreen-7b", "ntfs-dirty", "ntfs-folder-list-damaged", "bitlocker-bcd-missing"), "no"),
    **{i: "no" for i in FOURTH},                 # these checks only report, except:
    **dict.fromkeys(("core-file-bit-flipped", "essential-driver-file-gone"), "auto"),
    "driver-gone-and-antivirus-left-one": "partly",       # the scanner's entry stays, as a warning
}


def base_image(name, fixtures="/fixtures"):
    path = f"{fixtures}/{name}.raw"
    here = os.path.dirname(os.path.abspath(__file__))
    made_by = max(os.path.getmtime(f"{here}/{n}") for n in ("winfix.py", "winmade.py", "regf.py"))
    if name.startswith("win") and (not os.path.exists(path) or os.path.getmtime(path) < made_by):
        tmp = f"{path}.{os.getpid()}"
        (winfix.make_uefi if name == "winuefi" else winfix.make_bios)(tmp)
        os.replace(tmp, path)
    return path


def make(c, path, fixtures="/fixtures"):
    sh("cp", "--sparse=always", base_image(c.base, fixtures), path)
    c.inject(Image(path))
    return path


if __name__ == "__main__":
    loop_nodes()
    out, names = sys.argv[2], sys.argv[3:]
    os.makedirs(out, exist_ok=True)
    for c in CASES:
        if c.id in names or (not names and not c.base.startswith("win")):
            make(c, f"{out}/{c.id}.raw")
            print(c.id, flush=True)
