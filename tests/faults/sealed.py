"""Encrypted test disks whose insides can be broken with the faults of cases.py.

BitLocker: the disks Windows made (make-bitlocker.ps1). Linux: the uefi guest, set up as installers do it:
    1 EFI partition, 2 LUKS (with LVM: root and swap; without: root), 3 /boot
"""
import contextlib
import json
import os
import re
import subprocess
import tempfile

from disk import Image, sh

PHRASE = "correct horse Bäckerei 7"
BITLOCKER = "/fixtures/bitlocker"
os.environ["DM_DISABLE_UDEV"] = "1"


def own_mounts():
    """Each test process gets mounts of its own. Repairs run programs in a copy of the mount table, so tests side by
    side would keep each other's drives busy. And names of its own for opened drives: the kernel gives a closed drive's number to
    the next one, so for a moment another test's old name leads to our drive. LVM may pick that one, and fail when it's gone."""
    if hasattr(os, "unshare"):
        os.unshare(os.CLONE_NEWNS)
        sh("mount", "--make-rprivate", "/")
        new = tempfile.mkdtemp()                            # all of /dev: LVM doesn't look into a mount below it
        sh("mount", "-t", "tmpfs", "-o", "mode=755,size=8m", "dev", new)
        sh("cp", "-a", "--one-file-system", "/dev/.", new)
        for d in ("pts", "shm", "mqueue"):
            if os.path.ismount(f"/dev/{d}"):
                sh("mount", "--bind", f"/dev/{d}", f"{new}/{d}")
        sh("mount", "--move", new, "/dev")


def quiet(*argv, **kw):
    subprocess.run([str(a) for a in argv], check=True, capture_output=True, **kw)


def lvm(what, dev, *args):
    r = subprocess.run(["lvm", what, "--nohints", "--devices", dev, "--config", "activation{udev_sync=0 udev_rules=0}", *map(str, args)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout


class Sealed(Image):
    """An Image whose partition `num` is encrypted. dev, mounted, read and write give what is inside."""

    def __init__(self, path, num, key, kind="luks", vg="", name=""):
        super().__init__(path)
        self.num, self.key, self.kind, self.vg, self.name = num, key, kind, vg, name
        self._now = ""                                          # the opened contents, while somebody uses them

    @contextlib.contextmanager
    def dev(self, num=None):
        if num == self.num and self._now:
            yield self._now
            return
        with super().dev(num) as raw:
            if num != self.num:
                yield raw
                return
            name = self.name or "test-" + os.urandom(4).hex()
            quiet("cryptsetup", "open", "--type", "bitlk" if self.kind == "bitlocker" else "luks", "--key-file=-", raw, name,
                  input=self.key.encode())
            top = f"/dev/mapper/{name}"
            try:
                if self.vg:
                    lvm("vgchange", top, "-ay", self.vg)
                self._now = f"/dev/mapper/{self.vg}-root" if self.vg else top
                yield self._now
            finally:
                self._now = ""
                if self.vg:
                    lvm("vgchange", top, "-an", self.vg)
                quiet("cryptsetup", "close", name)

    def _inside(self, off):
        p = self.parts()[self.num]
        return off - p.start if p.start <= off < p.start + p.size else None

    def read(self, off, n):
        at = self._inside(off)
        if at is None:
            return super().read(off, n)
        with self.dev(self.num) as d, open(d, "rb") as f:
            f.seek(at)
            return f.read(n)

    def write(self, off, data):
        at = self._inside(off)
        if at is None:
            return super().write(off, data)
        with self.dev(self.num) as d, open(d, "r+b") as f:
            size = f.seek(0, os.SEEK_END)                    # a little smaller than the partition
            f.seek(min(at, size))
            f.write(data[:max(0, size - at)])
            f.flush()
            os.fsync(f.fileno())

    @contextlib.contextmanager
    def mounted(self, num):
        with super().mounted(num) as d:
            if num != self.num or self.kind == "bitlocker":
                yield d
                return
            with Image.dev(self, 3) as boot:                    # the injectors expect /boot in its place
                sh("mount", boot, f"{d}/boot")
                try:
                    yield d
                finally:
                    sh("umount", f"{d}/boot")

    def raw(self, off, n):
        return Image.read(self, off, n)


def bitlocker(path, kind="xts"):
    quiet("cp", "--sparse=always", f"{BITLOCKER}/{kind}.raw", path)
    with open(f"{BITLOCKER}/{kind}.json", encoding="utf-8-sig") as f:
        return Sealed(path, 3, json.load(f)["recovery"], "bitlocker")


def linux(path, with_lvm=True, hook=True, phrase=PHRASE, slow=False):
    """A Linux of its own: names of mappings and volume groups count for the whole machine, and tests run side by side."""
    tag = os.urandom(3).hex()
    name, vg = f"sda2_{tag}", f"vg{tag}" if with_lvm else ""
    with open(path, "wb") as f:
        f.truncate(1900 << 20)
    img = Sealed(path, 2, phrase, vg=vg, name=name)
    sh("sfdisk", "-q", path, input="label: gpt\nsize=100M, type=U, name=ESP\nsize=1500M, type=L, name=crypt\ntype=L, name=boot\n")
    with Image.dev(img, 2) as raw:
        # slow: what installers set up, which takes 1 GB of memory to open
        how = ("argon2id", "--pbkdf-memory", 1048576, "--pbkdf-force-iterations", 4) if slow else ("pbkdf2", "--pbkdf-force-iterations", 1000)
        quiet("cryptsetup", "luksFormat", "--batch-mode", "--type", "luks2", "--pbkdf", *how, "--key-file=-", raw, input=phrase.encode())
        uuid = sh("cryptsetup", "luksUUID", raw).strip()
        if with_lvm:
            quiet("cryptsetup", "open", "--key-file=-", raw, name, input=phrase.encode())
            top = f"/dev/mapper/{name}"
            lvm("pvcreate", top, "-ff", "-y", top)
            lvm("vgcreate", top, vg, top)
            lvm("lvcreate", top, "-y", "-Wn", "-Zn", "-an", "-L", "1360M", "-n", "root", vg)
            lvm("lvcreate", top, "-y", "-Wn", "-Zn", "-an", "-l", "100%FREE", "-n", "swap", vg)
            lvm("vgchange", top, "-ay", vg)
            quiet("mkswap", f"/dev/mapper/{vg}-swap")
            lvm("vgchange", top, "-an", vg)
            quiet("cryptsetup", "close", name)
    with Image.dev(img, 1) as d:
        quiet("mkfs.vfat", "-F32", "-n", "ESP", d)
        esp = sh("blkid", "-p", "-s", "UUID", "-o", "value", d).strip()
    with Image.dev(img, 3) as d:
        quiet("mkfs.ext4", "-q", d)
        boot = sh("blkid", "-p", "-s", "UUID", "-o", "value", d).strip()
    root = f"/dev/mapper/{vg}-root" if with_lvm else f"/dev/mapper/{name}"
    with img.dev(2) as d, tempfile.TemporaryDirectory() as t:
        quiet("mkfs.ext4", "-q", d)
        sh("mount", d, t)
        done = [t]
        try:
            os.mkdir(f"{t}/boot")
            for num, where in ((3, "boot"), (1, "boot/efi")):
                p = img.parts()[num]
                os.makedirs(f"{t}/{where}", exist_ok=True)
                sh("mount", "-o", f"loop,offset={p.start},sizelimit={p.size}", path, f"{t}/{where}")
                done.append(f"{t}/{where}")
            sh("tar", "-C", t, "-xf", "/fixtures/root.tar", "--exclude=./dev/*")
            with open(f"{t}/etc/fstab", "w") as f:
                f.write(f"{root} / ext4 errors=remount-ro 0 1\nUUID={boot} /boot ext4 defaults 0 2\n"
                        f"UUID={esp} /boot/efi vfat umask=0077 0 1\n" + (f"/dev/mapper/{vg}-swap none swap sw 0 0\n" if with_lvm else ""))
            with open(f"{t}/etc/crypttab", "w") as f:
                f.write(f"{name} UUID={uuid} none luks,discard\n")
            with open(f"{t}/etc/hostname", "w") as f:
                f.write("guest-crypt\n")
            sh("chroot", t, "chpasswd", input="root:guest\n")
            with open(f"{t}/etc/default/grub", "w") as f:
                f.write('GRUB_TIMEOUT=0\nGRUB_CMDLINE_LINUX="console=ttyS0"\nGRUB_TERMINAL=serial\nGRUB_DISABLE_OS_PROBER=true\n')
            for kind, where in (("proc", "proc"), ("sysfs", "sys")):
                sh("mount", "-t", kind, kind, f"{t}/{where}")
                done.append(f"{t}/{where}")
            sh("mount", "--bind", "/dev", f"{t}/dev")
            done.append(f"{t}/dev")
            debs = [n for n in os.listdir(f"{BITLOCKER}/../crypt-debs")] if hook and os.path.isdir(f"{BITLOCKER}/../crypt-debs") else []
            if debs:                                     # cryptsetup-initramfs, so that it can really start
                sh("cp", "-r", f"{BITLOCKER}/../crypt-debs", f"{t}/tmp/debs")
                sh("chroot", t, "sh", "-c", "DEBIAN_FRONTEND=noninteractive dpkg -i /tmp/debs/*.deb && rm -r /tmp/debs")
            common = ["chroot", t, "grub-install", "--target=x86_64-efi", "--no-nvram", "--uefi-secure-boot", "--efi-directory=/boot/efi"]
            sh(*common, "--bootloader-id=debian")
            sh(*common, "--removable")
            sh("chroot", t, "update-grub")
            with open(f"{t}/boot/grub/grub.cfg") as f:
                assert re.search(rf"root={root}\s", f.read())
        finally:
            for m in reversed(done):
                sh("umount", m)
    return img


def key_of(img):
    from revive.scan import Scan
    s = Scan(images=[img.path], firmware="uefi", keys={}).run()
    return {v.crypt.id: img.key for v in s.locked()}


if __name__ == "__main__":                       # broken disks for tests/vm/test_encrypted.py
    from cases import CASES, loop_nodes
    loop_nodes()
    own_mounts()
    out = "/fixtures/broken-encrypted"
    os.makedirs(out, exist_ok=True)
    for name, fault in (("bitlocker", "ahci-driver-disabled"), ("luks", "fstab-missing-device-uefi"),
                        ("luks-image", "initramfs-missing-uefi")):
        path = f"{out}/{name}.raw"
        img = bitlocker(path) if name == "bitlocker" else linux(path, phrase="opensesame7", slow=True)
        next(c for c in CASES if c.id == fault).inject(img)
        with open(f"{out}/{name}.json", "w") as f:
            json.dump({"key": img.key}, f)
        print(name, flush=True)
