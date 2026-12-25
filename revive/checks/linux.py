"""Installed Linux systems: what they need to start, and whether it's there."""
from __future__ import annotations

import re
from typing import List, Optional, Tuple

from revive import initrd, ptable
from revive.checks.filesystems import check_space
from revive.scan import System
from revive.storage import Root

FAMILIES = {"debian": "debian", "ubuntu": "debian", "fedora": "rhel", "rhel": "rhel", "centos": "rhel",
            "arch": "arch", "suse": "suse", "opensuse": "suse"}
PSEUDO = {"proc", "sysfs", "tmpfs", "devpts", "devtmpfs", "none", "overlay", "nfs", "nfs4", "cifs", "fuse", "bind"}


def check(scan) -> None:
    for v in list(scan.storage.volumes):
        if not v.root or v.fs.type in ("vfat", "ntfs", "exfat"):
            continue
        candidates = [v.root]
        if v.fs.type == "btrfs":        # Ubuntu, openSUSE and Fedora keep / in a subvolume
            candidates += [Root(v.root.resolve(s)) for s in ("@", "root", "@rootfs") if v.root.list(s)]
        for root in candidates:
            system = _detect(v, root)
            if system:
                system.btrfs_top = v.root.path
                scan.systems.append(system)
                _check_system(scan, system)
                break


def _detect(v, root) -> Optional[System]:
    text = root.text("etc/os-release") or root.text("usr/lib/os-release") or ""
    if not text and not (root.list("etc") and (root.list("usr/lib") or root.list("var/lib/dpkg"))):
        return None
    info = dict(re.findall(r'^(\w+)="?([^"\n]*)"?$', text, re.M))
    ids = (info.get("ID", "") + " " + info.get("ID_LIKE", "")).split()
    family = next((FAMILIES[i] for i in ids if i in FAMILIES), "")
    return System("linux", info.get("PRETTY_NAME", "Linux"), v, root, family=family, facts={"id": info.get("ID", "").lower()})


def _fstab(root) -> List[Tuple[int, List[str]]]:
    out = []
    for n, line in enumerate((root.text("etc/fstab") or "").splitlines(), 1):
        f = line.split("#")[0].split() if line.lstrip().startswith("#") else line.split()
        if len(f) >= 3:
            out.append((n, f + ["defaults"] * (4 - len(f))))
    return out


def _name_drives(scan, root) -> None:
    """What this system calls the encrypted drives we opened; fstab and GRUB use these names."""
    drives = [v for v in scan.storage.volumes if v.crypt and v.crypt.opened and v.crypt.kind == "luks"]
    table = [f for f in (l.split("#")[0].split() for l in (root.text("etc/crypttab") or "").splitlines()) if len(f) >= 2]
    for v in drives:
        ids = {f"UUID={v.crypt.id}", f"/dev/disk/by-uuid/{v.crypt.id}", f"PARTUUID={v.partuuid}", f"/dev/disk/by-partuuid/{v.partuuid}"}
        name = next((f[0] for f in table if f[1].strip("\"'") in ids), "") or \
            (table[0][0] if len(table) == len(drives) == 1 and table[0][1].startswith("/dev/") else "")
        if not name and not v.crypt.mapper:
            name = f"luks-{v.crypt.id}"                       # systemd's own choice
        if re.fullmatch(r"[\w.+-]{1,100}", name) and name != "control":
            v.crypt.mapper = name
            if f"/dev/mapper/{name}" not in v.aliases:
                v.aliases.append(f"/dev/mapper/{name}")


def _check_system(scan, s: System) -> None:
    root, st = s.root, scan.storage
    _name_drives(scan, root)
    fstab = _fstab(root)
    locked = scan.has("fs.locked") or bool(scan.unlocked())      # we open them under names of our own

    # Attach separate /boot, /boot/efi, /usr and /var so paths below resolve.
    esp = None
    for _, (spec, where, kind, *_rest) in fstab:
        vol = st.find(spec)
        if vol and vol.root and where in ("/boot", "/boot/efi", "/efi", "/usr", "/var"):
            root.overlays[where] = vol.root
            if where in ("/boot/efi", "/efi") or (where == "/boot" and vol.fs.type == "vfat"):
                esp = vol
    if not esp and s.disk:
        esp = next((v for v in st.esps() if v.disk is s.disk and v.root), None)
    table = s.disk.table if s.disk else ptable.PartTable()
    bios_boot = any(p.type == ptable.BIOS_BOOT for p in table.parts)
    s.needs_uefi = (any(f[1] in ("/boot/efi", "/efi") for _, f in fstab)
                    or (table.kind == "gpt" and not bios_boot)) if table.kind != "none" else None
    s.facts["esp"] = esp.name if esp else None

    _check_fstab(scan, s, fstab, locked)
    _check_fstab_syntax(scan, s)
    _check_core(scan, s)
    _check_boot_files(scan, s, esp, locked)
    _check_packages(scan, s)
    _check_journal(scan, s)
    check_space(scan, s, "The main drive", s.volume, 100 << 20)
    boot = next((st.find(f[0]) for _, f in fstab if f[1] == "/boot"), None)
    check_space(scan, s, "/boot", boot, 30 << 20)


def _check_fstab(scan, s, fstab, locked) -> None:
    if not fstab:
        # Some systems (systemd auto-detection, images) run without one.
        severity = "critical" if s.root.exists("usr/bin/dpkg") or s.family else "warning"
        scan.add("linux.fstab.missing", s.name, "", [("/etc/fstab", "missing or empty")], 0.7, severity, volume=s.volume)
        return
    for n, (spec, where, kind, opts, *_rest) in fstab:
        optlist = opts.split(",")
        if kind in PSEUDO or "noauto" in optlist or "bind" in optlist or spec.startswith("//"):
            continue
        by_id = re.match(r"(UUID|PARTUUID|LABEL|PARTLABEL)=|/dev/disk/by-(uuid|partuuid|label|partlabel)/", spec)
        by_mapper = spec.startswith("/dev/mapper/") or re.match(r"/dev/(?!disk/|sd|hd|vd|nvme|mmcblk|md)[\w.-]+/[\w.-]+$", spec)
        if not by_id and not by_mapper:
            continue             # /dev/sda1 style names change between systems: can't judge
        if scan.storage.find(spec) or (locked and not by_id):
            continue
        proof = [(f"/etc/fstab line {n}", " ".join((spec, where, kind, opts))),
                 ("drives found", ", ".join(f"{v.name}={v.fs.uuid}" for v in scan.storage.volumes if v.fs.uuid))]
        if kind == "swap":
            scan.add("linux.fstab.missing_swap", s.name, f"Swap {spec} was not found.", proof, volume=s.volume)
        elif "nofail" not in optlist:
            scan.add("linux.fstab.missing_device", s.name, f"{spec}, needed for {where}, was not found.", proof,
                     0.6 if locked else 0.95, volume=s.volume).about.append(where)


def _check_core(scan, s) -> None:
    root = s.root
    if not any(root.exists(p) for p in ("sbin/init", "usr/sbin/init", "etc/init", "bin/init")):
        scan.add("linux.init.missing", s.name, "/sbin/init doesn't exist or points nowhere.",
                 [("/sbin/init", "missing")], volume=s.volume)
    elif root.list("lib/x86_64-linux-gnu") and not root.exists("lib64/ld-linux-x86-64.so.2"):
        scan.add("linux.init.missing", s.name, "The program loader (ld-linux) is missing, so nothing can run.",
                 [("/lib64/ld-linux-x86-64.so.2", "missing")], volume=s.volume)


FS_TYPES = set("""adfs affs apfs auto autofs bcachefs btrfs cramfs ecryptfs efivarfs erofs exfat ext2 ext3 ext4 f2fs
fat gfs2 hfs hfsplus hpfs hugetlbfs iso9660 jffs2 jfs minix msdos nilfs2 ntfs ntfs3 ntfs-3g ocfs2 pstore ramfs
reiser4 reiserfs romfs rootfs securityfs squashfs swap sysv ubifs udf ufs umsdos vfat virtiofs xfs zfs 9p ceph
glusterfs lustre afs smb3 smbfs davfs cgroup cgroup2 configfs debugfs tracefs mqueue binfmt_misc rpc_pipefs
zonefs vboxsf""".split())


def _check_fstab_syntax(scan, s) -> None:
    for n, raw in enumerate((s.root.text("etc/fstab") or "").splitlines(), 1):
        f = raw.split()
        if not f or f[0].startswith("#"):
            continue
        opts = f[3].split(",") if len(f) > 3 else []
        kinds = f[2].split(",") if len(f) > 2 else []
        problem = ""
        if len(f) < 3:
            problem = "is incomplete"
        elif not f[1].startswith("/") and f[1] not in ("none", "swap"):
            problem = f'has no valid folder ("{f[1]}")'
        elif not any(k in FS_TYPES or k in PSEUDO or k.startswith("fuse") for k in kinds):
            problem = f'names an unknown file system type ("{f[2]}")'
        if problem and not {"nofail", "noauto"} & set(opts):
            scan.add("linux.fstab.invalid", s.name, f"Line {n} {problem}.", [(f"/etc/fstab line {n}", raw)], 0.9,
                     volume=s.volume)


# --- boot configuration -------------------------------------------------------------

def _entries(root, esp) -> Tuple[str, List[dict]]:
    """(source file, boot entries) from GRUB or boot loader spec files."""
    for cfg in ("boot/grub/grub.cfg", "boot/grub2/grub.cfg"):
        text = root.text(cfg)
        if text and text.strip():
            found = []
            for block in re.split(r"^\s*menuentry\s", text, flags=re.M)[1:]:
                kernel = re.search(r"^\s*linux(?:16|efi)?\s+(\S+)(.*)$", block, re.M)
                if not kernel:
                    continue
                initrd = re.search(r"^\s*initrd(?:16|efi)?\s+(.+)$", block, re.M)
                found.append({"kernel": kernel.group(1), "args": kernel.group(2),
                              "initrd": initrd.group(1).split() if initrd else [],
                              "search": re.findall(r"--fs-uuid.*?\s([0-9A-Fa-f-]{8,36})\s*$", block, re.M)})
            if found:
                return cfg, found
    for base, where in ((root, "boot/loader/entries"), (esp.root if esp else None, "loader/entries")):
        found = []
        for name in reversed(base.list(where)) if base else []:
            text = base.text(f"{where}/{name}") or ""
            get = lambda key: re.findall(rf"^{key}\s+(.+)$", text, re.M)      # noqa: E731
            if get("linux"):
                found.append({"kernel": get("linux")[0].strip(), "args": " ".join(get("options")),
                              "initrd": [w for l in get("initrd") for w in l.split() if not w.startswith("$")],
                              "search": []})
        if found:
            return where, found
    return "", []


def _boot_file(root, esp, path: str) -> Optional[Tuple[Root, str]]:
    """Where a path from the boot configuration really is. It's relative to
    whatever volume holds it, which may be /, /boot, a subvolume or the ESP."""
    path = re.sub(r"^\([^)]*\)", "", path)
    tries = [(root, path), (root, "boot/" + path.lstrip("/")), (root, re.sub(r"^/@?(root|rootfs)?/", "/", path))]
    if esp and esp.root:
        tries.append((esp.root, path))
    return next(((r, p) for r, p in tries if r.exists(p)), None)


def _check_boot_files(scan, s, esp, locked) -> None:
    root, v = s.root, s.volume
    source, entries = _entries(root, esp)
    grub_dir = next((d for d in ("boot/grub", "boot/grub2") if root.list(d)), "")
    uki = esp and esp.root and esp.root.list("EFI/Linux")
    if not entries:
        if grub_dir:
            cfg = f"/{grub_dir}/grub.cfg"
            blank = root.exists(cfg)
            if not (blank and "blscfg" in (root.text(cfg) or "")):
                scan.add("linux.grub.config_missing", s.name, f"{cfg} is {'empty or has no entries' if blank else 'missing'}.",
                         [(cfg, "no boot entries" if blank else "missing")], volume=v)
        elif not uki and not root.list("boot"):
            scan.add("linux.kernel.missing", s.name, "/boot is empty.", [("/boot", "empty")], 0.8, volume=v)
        _check_kernels(scan, s)
        return

    first = entries[0]
    kernel = _boot_file(root, esp, first["kernel"])
    others = [e for e in entries[1:] if _boot_file(root, esp, e["kernel"])]
    if not kernel:
        more = " An older kernel is still there: choose it under Advanced options." if others else ""
        scan.add("linux.kernel.missing", s.name, f"{first['kernel']} doesn't exist.{more}",
                 [("/" + source, f"linux {first['kernel']}"), (first["kernel"], "missing")], 0.95, volume=v)
    else:
        head, size = kernel[0].read(kernel[1], 0x210) or b"", kernel[0].size(kernel[1])
        # x86 kernels carry "HdrS"; EFI and other architectures start with MZ or gzip.
        if size is not None and (size < 500_000 or not (head[0x202:0x206] == b"HdrS" or head[:2] in (b"MZ", b"\x1f\x8b"))):
            scan.add("linux.kernel.damaged", s.name, f"{first['kernel']} isn't a usable kernel ({size} bytes).",
                     [(first["kernel"], f"{size} bytes, no kernel header" if size else "empty")], 0.95, volume=v)
    if first["initrd"]:
        for path in first["initrd"]:
            got = _boot_file(root, esp, path)
            if not got:
                if re.search(r"ucode|microcode", path):
                    continue
                scan.add("linux.initramfs.missing", s.name, f"{path} doesn't exist.",
                         [("/" + source, f"initrd {path}"), (path, "missing")], 0.95, volume=v)
            else:
                _check_initrd(scan, s, got[0], got[1])
    elif kernel and (re.search(r"UUID=|/dev/mapper", first["args"]) or _needs_image(s, first["kernel"])):
        # root=UUID=... can't work without an initramfs to look the ID up.
        scan.add("linux.initramfs.missing", s.name, "The boot entry has no startup image, but needs one.",
                 [("/" + source, f"linux {first['kernel']} {first['args'].strip()[:120]} (no initrd line)")],
                 0.85, volume=v)

    m = re.search(r"\broot=(\S+)", first["args"])
    if m and re.match(r"UUID=|PARTUUID=|LABEL=", m.group(1)) and not scan.storage.find(m.group(1)) and not locked:
        scan.add("linux.boot.wrong_root", s.name, f"The boot entry looks for {m.group(1)}, which isn't on this PC.",
                 [("/" + source, f"root={m.group(1)}"), (s.volume.name, f"UUID={v.fs.uuid}")], 0.95, volume=v)
    else:
        for uid in first["search"]:
            if not scan.storage.find("UUID=" + uid):
                scan.add("linux.boot.wrong_root", s.name, f"GRUB looks for drive {uid}, which isn't on this PC.",
                         [("/" + source, f"search --fs-uuid {uid}")], 0.7, volume=v)
    version = re.search(r"vmlinuz-(\d\S+)$", first["kernel"])
    if kernel and version and not root.list(f"lib/modules/{version.group(1)}"):
        scan.add("linux.modules.missing", s.name, f"/lib/modules/{version.group(1)} is missing or empty.",
                 [("/lib/modules", ", ".join(root.list("lib/modules")) or "empty")], volume=v)
    _check_grub_install(scan, s, esp, grub_dir)


def _needs_image(s, kernel: str) -> bool:
    """Is the driver for / a separate module, so that the kernel can't open it alone?"""
    version = re.search(r"vmlinuz-(\d\S+)$", kernel)
    return bool(version and any(n.startswith(s.volume.fs.type) for n in s.root.list(
        f"lib/modules/{version.group(1)}/kernel/fs/{s.volume.fs.type}")))


def _check_kernels(scan, s) -> None:
    """Without usable boot entries, still say when kernels or images are gone."""
    names = s.root.list("boot")
    kernels = [n for n in names if n.startswith(("vmlinuz", "bzImage", "Image"))]
    if names and not kernels:
        scan.add("linux.kernel.missing", s.name, "/boot has no kernel.", [("/boot", ", ".join(names[:12]))], 0.9,
                 volume=s.volume)
    elif kernels and not any(n.startswith(("initrd", "initramfs")) for n in names):
        scan.add("linux.initramfs.missing", s.name, "/boot has kernels but no startup image.",
                 [("/boot", ", ".join(names[:12]))], 0.9, volume=s.volume)


def _check_initrd(scan, s, root, path) -> None:
    size = root.size(path) or 0
    try:
        with open(root.resolve(path) or "", "rb") as f:
            problem = initrd.problem(f, size)
    except OSError as exc:
        problem = f"can't be read ({exc.strerror})"
    if problem:
        scan.add("linux.initramfs.damaged", s.name, f"{path} {problem}.", [(path, f"{size} bytes, {problem}")], 0.9,
                 volume=s.volume)


def _check_grub_install(scan, s, esp, grub_dir) -> None:
    root, d = s.root, s.disk
    if grub_dir and d and d.table.boot_code == "grub" and not s.needs_uefi \
            and not root.exists(f"{grub_dir}/i386-pc/normal.mod"):
        scan.add("linux.grub.files_missing", s.name, f"/{grub_dir}/i386-pc/normal.mod is missing.",
                 [(f"/{grub_dir}/i386-pc", "normal.mod missing")], volume=s.volume)
    if not (s.needs_uefi and esp and esp.root):
        return
    loaders = [f"EFI/{d_}/{f}" for d_ in esp.root.list("EFI") if d_.lower() not in ("microsoft",)
               for f in esp.root.list(f"EFI/{d_}") if f.lower().endswith(".efi")]
    if not loaders and not esp.root.list("EFI/Linux"):
        scan.add("linux.bootloader.missing", s.name, f"{esp.name} has no Linux boot loader.",
                 [(f"{esp.name}:/EFI", ", ".join(esp.root.list("EFI")) or "empty")], 0.95, volume=esp)
    # Signed GRUB (started by shim) reads its first settings from grub.cfg next to it.
    signed = [d_ for d_ in esp.root.list("EFI") if {"shim", "grub"} <= {f.lower()[:4] for f in esp.root.list(f"EFI/{d_}")}]
    own = [d_ for d_ in signed if d_.lower() == s.facts.get("id")]
    if signed and grub_dir and not any(esp.root.exists(f"EFI/{d_}/grub.cfg") for d_ in own or esp.root.list("EFI")):
        scan.add("linux.grub.config_missing", s.name, f"grub.cfg is missing on {esp.name}, so GRUB can't find the boot menu.",
                 [(f"{esp.name}:/EFI/{(own or signed)[0]}/grub.cfg", "missing")], 0.95, volume=esp)
    # GRUB on the EFI partition only knows where the real menu is from this small file.
    for d_ in esp.root.list("EFI"):
        text = esp.root.text(f"EFI/{d_}/grub.cfg") or ""
        m = re.search(r"search(?:\.fs_uuid|\s.*--fs-uuid.*?)\s+([0-9A-Fa-f-]{36}|[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4})", text)
        if m and not scan.storage.find("UUID=" + m.group(1)) and not scan.has("fs.locked"):
            scan.add("linux.boot.wrong_root", s.name, f"The boot loader looks for drive {m.group(1)}, which isn't on this PC.",
                     [(f"{esp.name}:/EFI/{d_}/grub.cfg", m.group(0)), (s.volume.name, f"UUID={s.volume.fs.uuid}")],
                     0.95, volume=s.volume)


# --- the rest -----------------------------------------------------------------------

def _check_packages(scan, s) -> None:
    text = s.root.text("var/lib/dpkg/status", 64 << 20)
    if text is None:
        return
    broken = []
    for block in text.split("\n\n"):          # field order differs between packages
        m = re.search(r"^Status: \S+ \S+ (half-installed|half-configured|unpacked|triggers-\w+)$", block, re.M)
        if m:
            broken.append(((re.search(r"^Package: (\S+)", block, re.M) or ["", "?"])[1], m.group(1)))
    journal = [n for n in s.root.list("var/lib/dpkg/updates") if n.isdigit()]
    if broken or journal:
        names = ", ".join(f"{p} ({state})" for p, state in broken[:8])
        scan.add("linux.packages.unfinished", s.name, names or "The package manager stopped halfway.",
                 [("/var/lib/dpkg", names or f"{len(journal)} unfinished steps")], 0.9, volume=s.volume)


def _check_journal(scan, s) -> None:
    path = s.root.resolve("var/log/journal")
    if not path or not s.root.list("var/log/journal"):
        return
    r = scan.runner.run("journalctl", "-D", path, "-b", "-p", "4", "-n", "400", "--no-pager", "-o", "short", timeout=40)
    bad = [l for l in r.out.splitlines() if re.search(
        r"Failed to mount|Dependency failed for|emergency (mode|shell)|I/O error|Timed out waiting for device|"
        r"Remounting filesystem read-only|Out of memory: Killed", l)]
    if bad:
        scan.add("linux.last_boot_failed", s.name, f"{len(bad)} serious messages.",
                 [("system journal, last start", "\n".join(bad[-6:]))], 0.8, volume=s.volume)
