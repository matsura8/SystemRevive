"""Linux repairs: fstab, kernel, startup image, boot loader, packages (PLAN.md §8.4).

What a system's own tools can do is left to them (guest.py). Only Debian-family
systems are covered by tests; the others follow their documented commands.
"""
from __future__ import annotations

import glob
import hashlib
import os
import re
import shutil
import stat
from contextlib import nullcontext
from typing import Dict, List, Optional, Tuple

from revive.checks import linux as checks
from revive.guest import Guest
from revive.playbooks.filesystems import clean_caches
from revive.repair import Cannot, Context, playbook, stamp
from revive.scan import System
from revive.storage import human

MIB = 1 << 20
LIVE = os.environ.get("REVIVE_LIVE_ROOT", "/")        # tests point this at another Debian tree
AFTER_BOOT_CONFIG = ("linux.kernel.", "linux.initramfs.", "linux.modules.", "linux.boot.", "linux.grub.")


# --- fstab ----------------------------------------------------------------------------

def _line(f: List[str]) -> str:
    return "\t".join(f)


def _root_line(system: System, uuid: str, kind: str) -> List[str]:
    return [f"UUID={uuid}", "/", kind, "errors=remount-ro" if kind.startswith("ext") else "defaults", "0",
            "1" if kind.startswith("ext") else "0"]


@playbook("linux.fstab.fix", "Correct the list of drives Linux mounts at startup", 2)
def fix_fstab(ctx, f):
    system = ctx.linux(f)
    with Guest(ctx, system) as g:
        st, out, text = ctx.storage, [], g.text("etc/fstab")
        named = {id(v) for _, x in checks._fstab(g.root) for v in [st.find(x[0])] if v}
        changed = 0
        for raw in text.splitlines():
            words = raw.split()
            new = None
            if words and not words[0].startswith("#"):
                new, why = _corrected(ctx, g, words, named)
            if new is None:
                out.append(raw)
                continue
            changed += 1
            out += [f"# SystemRevive {stamp()}: {why}. The line was:", f"#{raw}"] + ([_line(new)] if new else [])
            ctx.did(f"/etc/fstab, {words[1] if len(words) > 1 else words[0]}: {why}.")
        if not changed:
            raise Cannot("No line in /etc/fstab could be corrected automatically.")
        g.write("etc/fstab", ("\n".join(out) + "\n").encode())
        g.relabel()


def _corrected(ctx: Context, g: Guest, w: List[str], named) -> Tuple[Optional[List[str]], str]:
    """(new fields, what was done); None = leave the line alone, [] = turn it off."""
    st = ctx.storage
    if len(w) < 3:
        return [], "this line was incomplete, so it was turned off"
    w = w + ["defaults", "0", "0"][len(w) - 3:] if len(w) < 6 else list(w)
    spec, where, kind, opts = w[:4]
    flags = opts.split(",")
    if "noauto" in flags or "nofail" in flags or "bind" in flags or kind in checks.PSEUDO or spec.startswith("//"):
        return None, ""
    vol = st.find(spec)
    if vol and vol.fs.type and not vol.fs.damaged:
        if not any(k in checks.FS_TYPES or k in checks.PSEUDO or k.startswith("fuse") for k in kind.split(",")):
            w[2] = vol.fs.type
            return w, f"the drive type was corrected from {kind} to {vol.fs.type}"
        if not where.startswith("/") and where not in ("none", "swap"):
            return [], "this line had no valid folder, so it was turned off"
        return None, ""
    if vol or not re.match(r"(UUID|PARTUUID|LABEL|PARTLABEL)=|/dev/(disk/by-|mapper/)", spec):
        return None, ""
    if where == "/":
        w[0], w[2] = f"UUID={g.volume.fs.uuid}", g.volume.fs.type
        return w, "it now points to the drive Linux is really on"
    if kind == "swap":
        free = [v for v in st.volumes if v.fs.type == "swap" and id(v) not in named and v.disk.name == g.volume.disk.name]
        if len(free) == 1:
            w[0] = f"UUID={free[0].fs.uuid}"
            return w, "it now points to the swap space that's there"
    if where in ("/boot/efi", "/efi") and g.esp:
        w[0], w[2] = f"UUID={g.esp.fs.uuid}", "vfat"
        return w, "it now points to the EFI partition that's there"
    w[3] = ("defaults" if opts == "defaults" else opts) + ",nofail,x-systemd.device-timeout=10s"
    return w, "this drive isn't connected, so Linux no longer waits for it"


def _boot_volume(ctx: Context, parts, root) -> Optional[object]:
    """The one drive that holds kernels and a boot menu, when / has none."""
    found = []
    for v in parts:
        if v is root or v.fs.damaged or not v.fs.type.startswith(("ext", "xfs", "btrfs")):
            continue
        try:
            with ctx.mounted(v, write=False) as r:
                if any(n.startswith("vmlinuz") for n in r.list("/")) and (r.list("grub") or r.list("grub2") or r.list("loader")):
                    found.append(v)
        except Cannot:
            continue
    return found[0] if len(found) == 1 else None


@playbook("linux.fstab.rebuild", "Make a new list of drives for Linux to mount", 2, reveals=AFTER_BOOT_CONFIG)
def rebuild_fstab(ctx, f):
    system = ctx.linux(f)
    with Guest(ctx, system) as g:
        if g.volume.fs.type == "btrfs" and system.root.path != system.btrfs_top:
            raise Cannot("This system uses btrfs subvolumes, so the list has to be written by hand.")
        root = _root_line(system, g.volume.fs.uuid, g.volume.fs.type)
        if g.volume.aliases:
            root[0] = g.volume.aliases[0]
        lines = [f"# Made by SystemRevive on {stamp()} from the drives that were found.", _line(root)]
        parts = [v for v in ctx.storage.volumes if v.disk and v.disk.name == g.volume.disk.name]
        boot = None if _versions(g) else _boot_volume(ctx, parts, g.volume)
        if boot:
            lines.append(_line([f"UUID={boot.fs.uuid}", "/boot", boot.fs.type, "defaults", "0", "2"]))
        if g.esp:
            lines.append(_line([f"UUID={g.esp.fs.uuid}", g.esp_at, "vfat", "umask=0077", "0", "1"]))
        for v in parts:
            if v.fs.type == "swap":
                lines.append(_line([f"UUID={v.fs.uuid}", "none", "swap", "sw", "0", "0"]))
        g.write("etc/fstab", ("\n".join(lines) + "\n").encode())
        g.relabel()
        others = [v.describe() for v in parts if v.fs.type.startswith(("ext", "xfs", "btrfs")) and v.name != g.volume.name and v is not boot]
    if others:
        ctx.needs_ok("These drives aren't in the new list, and may need to be added by hand: " + ", ".join(others))
    return f"/etc/fstab was written again with {len(lines) - 1} drives."


# --- startup image --------------------------------------------------------------------

def _versions(g: Guest) -> List[str]:
    """Kernels that are complete: file, and drivers."""
    out = []
    for name in g.root.list("boot"):
        m = re.fullmatch(r"vmlinuz-(\d\S*)", name)
        if m and _kernel_ok(g, name) and g.root.list(f"lib/modules/{m.group(1)}/kernel"):
            out.append(m.group(1))
    return out


def _kernel_ok(g: Guest, name: str) -> bool:
    head, size = g.root.read(f"boot/{name}", 0x210) or b"", g.root.size(f"boot/{name}") or 0
    return size > 500_000 and (head[0x202:0x206] == b"HdrS" or head[:2] in (b"MZ", b"\x1f\x8b"))


def _image_name(g: Guest, version: str) -> str:
    return {"rhel": f"boot/initramfs-{version}.img", "suse": f"boot/initrd-{version}"}.get(g.family, f"boot/initrd.img-{version}")


def make_initramfs(ctx: Context, g: Guest, version: str) -> None:
    """The image must hold all drivers: made here, it can't see the PC it's for."""
    what = "Building the startup image"
    if g.free("boot") < 150 * MIB:
        clean_caches(g)
    if g.has("update-initramfs"):
        extra = "etc/initramfs-tools/conf.d/zz-systemrevive"
        g.write(extra, b"MODULES=most\n")
        try:
            g.remove(f"boot/initrd.img-{version}")
            table = _marked_crypttab(ctx, g)
            with g.shown("etc/crypttab", table.encode("utf-8", "surrogateescape")) if table else nullcontext():
                g.run("update-initramfs", "-c", "-k", version, what=what)
        finally:
            g.remove(extra)
    elif g.has("dracut"):
        g.run("dracut", "--force", "--no-hostonly", "--kver", version, "/" + _image_name(g, version), what=what)
    elif g.has("mkinitcpio"):
        if g.volume.behind:
            raise Cannot("The startup image of an encrypted system like this one has to be built by hand.")
        g.run("mkinitcpio", "-P", "-S", "autodetect", what=what)
        return
    else:
        raise Cannot("The system has no tool that builds the startup image.")
    if (g.root.size(_image_name(g, version)) or 0) < 1 * MIB:
        raise Cannot("The new startup image is incomplete.")
    if g.volume.behind and not _can_unlock(ctx, g, version):
        raise Cannot("The new startup image couldn't ask for the key of the encrypted drive, so it isn't used.")


def _is_for(ctx: Context, line: List[str], c) -> bool:
    """Is this line of a crypttab about the encrypted drive `c`?"""
    return len(line) > 1 and (line[0] == ctx.storage.names.get(c.id) or c.id in line[1])


def _marked_crypttab(ctx: Context, g: Guest) -> str:
    """Debian's tools ask the kernel which encrypted drives the system is on. Here they aren't allowed to, and would leave
    out all of them. An entry with the option "initramfs" is always used. "" if nothing has to be marked."""
    lines = (g.root.read("etc/crypttab") or b"").decode("utf-8", "surrogateescape").splitlines()
    out = []
    for text in lines:
        f = text.split()
        if len(f) in (3, 4) and not f[0].startswith("#") and any(_is_for(ctx, f, c) for c in g.volume.under):
            options = f[3].split(",") if len(f) == 4 else []
            if "initramfs" not in options:
                text = " ".join([*f[:3], ",".join([*options, "initramfs"])])
        out.append(text)
    return "\n".join(out) + "\n" if out != lines else ""


def _can_unlock(ctx: Context, g: Guest, version: str) -> bool:
    """Would this startup image open the encrypted drive Linux is on?"""
    image = "/" + _image_name(g, version)
    if g.has("unmkinitramfs"):                       # it must hold the tool, and a line for every drive the system is on
        place = "tmp/revive-image"
        g.run("unmkinitramfs", image, "/" + place, what="Checking the startup image")
        try:
            tool, usable = False, []
            for part in [place] + [f"{place}/{n}" for n in g.root.list(place)]:
                tool = tool or any(g.root.exists(f"{part}/{d}/cryptsetup") for d in ("sbin", "usr/sbin", "bin", "usr/bin"))
                for f in (l.split() for l in g.text(f"{part}/cryptroot/crypttab").splitlines()):
                    # A key in a file only helps if the image holds that file.
                    if len(f) > 2 and (f[2] == "none" or "keyscript=" in "".join(f[3:])
                                       or f[2].startswith("/cryptroot/") and g.root.exists(part + f[2])):
                        usable.append(f)
            return tool and all(any(_is_for(ctx, f, c) for f in usable) for c in g.volume.under)
        finally:
            shutil.rmtree(g.root.resolve(place) or "", ignore_errors=True)
    lister = g.has("lsinitrd", "lsinitcpio")
    return bool(lister) and "cryptsetup" in g.run(lister, image, what="Checking the startup image").out


@playbook("linux.initramfs.rebuild", "Build the Linux startup image again", 2)
def rebuild_initramfs(ctx, f):
    system = ctx.linux(f)
    with Guest(ctx, system) as g:
        _, entries = checks._entries(g.root, None)
        wanted = [m.group(1) for e in entries for m in [re.search(r"vmlinuz-(\d\S*)$", e["kernel"])] if m]
        usable = _versions(g)
        todo = [v for v in dict.fromkeys(wanted + usable) if v in usable]
        if not todo and not g.has("mkinitcpio"):
            raise Cannot("There is no complete kernel to build it for.")
        bad = [v for v in todo if _image_problem(g, v)] or todo[:1]
        for version in bad:
            make_initramfs(ctx, g, version)
            ctx.did(f"/{_image_name(g, version)} was built again.")
        if not todo:
            make_initramfs(ctx, g, "")
        if entries and not entries[0]["initrd"]:
            make_config(ctx, g)
        g.relabel()


def _image_problem(g: Guest, version: str) -> str:
    from revive import initrd
    path = g.root.resolve(_image_name(g, version))
    if not path:
        return "missing"
    with open(path, "rb") as f:
        return initrd.problem(f, os.path.getsize(path))


# --- boot loader ----------------------------------------------------------------------

def _grub(g: Guest, what: str) -> str:
    return g.has(f"grub-{what}", f"grub2-{what}")


def _grub_dir(g: Guest) -> str:
    return "boot/grub2" if g.root.list("boot/grub2") else "boot/grub"


def make_config(ctx: Context, g: Guest) -> None:
    tool = _grub(g, "mkconfig")
    if not tool:
        raise Cannot("The system has no tool that makes the GRUB menu.")
    # Without a startup image GRUB writes an entry that names the drive as it is
    # called here, and that can't start.
    for version in _versions(g):
        if _image_problem(g, version):
            make_initramfs(ctx, g, version)
            ctx.did(f"/{_image_name(g, version)} was built again.")
    path = f"{_grub_dir(g)}/grub.cfg"
    ctx.keep(path, g.root.read(path))
    g.run(tool, "-o", "/" + path, what="Making the GRUB menu")
    entries = checks._entries(g.root, None)[1]
    if not entries:
        raise Cannot("The new GRUB menu has no entries.")
    if any(re.search(r"root=/dev/(loop|dm-|mapper/revive-)", e["args"]) for e in entries):
        raise Cannot("The new GRUB menu doesn't name the system's drive in a way that works outside of SystemRevive.")
    ctx.did(f"The GRUB menu /{path} was made again.")


@playbook("linux.grub.config", "Make the boot menu again", 2, boot_chain=True, reveals=AFTER_BOOT_CONFIG)
def grub_config(ctx, f):
    system = ctx.linux(f)
    if f.id == "linux.boot.wrong_root":
        return _new_ids(ctx, f, system)
    with Guest(ctx, system) as g:
        if not checks._entries(g.root, None)[1]:
            make_config(ctx, g)
        if not (g.esp and not _stub(g)):
            g.relabel()
            return
    install_grub(ctx, system)


def _stub(g: Guest) -> str:
    base = g.esp_at.strip("/") + "/EFI"
    return next((f"{base}/{d}/grub.cfg" for d in g.root.list(base) if g.root.exists(f"{base}/{d}/grub.cfg")), "")


def _new_ids(ctx: Context, f, system: System) -> str:
    """Replace the ID of the drive that's gone with the one Linux is on now."""
    old = {m for _, t in f.evidence for m in re.findall(
        r"(?:root=UUID=|--fs-uuid\s.*?|search\.fs_uuid\s+|--fs-uuid\s+)([0-9A-Fa-f]{8}-[0-9A-Fa-f-]{27})", t)}
    old = {o for o in old if not ctx.storage.find("UUID=" + o)}
    if not old:
        raise Cannot("The boot menu names its drive in a way that can't be corrected automatically.")
    with Guest(ctx, system) as g:
        new, changed = g.volume.fs.uuid, []
        esp = g.esp_at.strip("/")
        places = ["boot/grub/grub.cfg", "boot/grub2/grub.cfg", "etc/default/grub", "etc/kernel/cmdline"]
        places += [f"{d}/{n}" for d in ("boot/loader/entries", f"{esp}/loader/entries") for n in g.root.list(d)]
        places += [f"{esp}/EFI/{d}/grub.cfg" for d in g.root.list(f"{esp}/EFI")] if esp else []
        for path in places:
            text = g.text(path)
            fixed = text
            for o in old:
                fixed = fixed.replace(o, new)
            if fixed != text:
                g.write(path, fixed.encode())
                changed.append("/" + path)
        if not changed:
            raise Cannot("No boot configuration file names the missing drive.")
        g.relabel()
        ctx.did(f"The ID of the drive Linux is on was corrected in {', '.join(changed)}.")
    return ""


@playbook("linux.grub.install", "Install the GRUB boot loader again", 2, boot_chain=True,
          reveals=AFTER_BOOT_CONFIG + ("uefi.",))
def grub_install(ctx, f):
    d = f.disk
    linux = [s for s in ctx.scan.systems if s.kind == "linux" and s.disk and s.disk.name == d]
    return install_grub(ctx, linux[0] if len(linux) == 1 else ctx.linux(f))


def install_grub(ctx: Context, system: System) -> str:
    with Guest(ctx, system) as g:
        tool, folder = _grub(g, "install"), _grub_dir(g)
        what = "Installing GRUB"
        if not system.needs_uefi:
            disk = ctx.disk(system.disk.name).dev
            if tool and g.root.exists("usr/lib/grub/i386-pc/boot.img"):
                g.run(tool, "--target=i386-pc", "--recheck", disk, what=what)
            elif os.path.exists("/usr/lib/grub/i386-pc/boot.img"):
                ctx.run("grub-install", "--target=i386-pc", f"--boot-directory={g.dir}/boot", disk, what=what)
            else:
                raise Cannot("The files needed to install GRUB aren't there.")
            ctx.did("GRUB was installed in the start of the disk.")
        else:
            if not g.esp:
                raise Cannot("The EFI partition can't be opened.")
            if g.root.exists("usr/lib/systemd/boot/efi/systemd-bootx64.efi") and not g.root.list(folder):
                g.run("bootctl", "install", f"--esp-path={g.esp_at}", "--no-variables", what="Installing systemd-boot")
                ctx.did("The systemd boot loader was installed on the EFI partition.")
                return ""
            if not tool or not g.root.list("usr/lib/grub/x86_64-efi"):
                raise Cannot("The system's packages for the EFI boot loader have to be installed again.")
            if g.family in ("rhel",):
                raise Cannot("On this system the boot loader comes from packages (shim, grub2-efi). Install them again.")
            base = f"{g.esp_at.strip('/')}/EFI"
            common = [tool, "--target=x86_64-efi", "--no-nvram", f"--efi-directory={g.esp_at}"]
            name = _loader_folder(g, base)
            g.run(*common, *((f"--bootloader-id={name}",) if name else ()), what=what)
            # The fallback place: fill it if it's empty, refresh it if GRUB is there already.
            if not any(g.root.exists(f"{base}/BOOT/{n}") for n in ("BOOTX64.EFI", "BOOTIA32.EFI")) \
                    or g.root.exists(f"{base}/BOOT/grubx64.efi"):
                g.run(*common, "--removable", what=what)
            ctx.did(f"GRUB was installed on the EFI partition ({g.esp.name}).")
        if not checks._entries(g.root, None)[1]:
            make_config(ctx, g)
        g.relabel()
    return ""


def _loader_folder(g: Guest, base: str) -> str:
    """Where this system's GRUB is or was: signed GRUB looks for its settings only there."""
    have = [d for d in g.root.list(base) if d.lower() not in ("boot", "microsoft")
            and any(n.lower().startswith("grub") for n in g.root.list(f"{base}/{d}"))]
    own = str(g.system.facts.get("id") or "")
    if own in [d.lower() for d in have] or not have:
        return own
    return have[0] if len(have) == 1 else ""


# --- files that belong to packages ------------------------------------------------------

def _dpkg_files(g: Guest, package: str) -> Tuple[Dict[str, str], List[str]]:
    """(file -> MD5, all paths) from the package database."""
    base = next((f"var/lib/dpkg/info/{n[:-5]}" for n in g.root.list("var/lib/dpkg/info")
                 if n in (f"{package}.list", f"{package}:amd64.list")), "")
    sums = dict(reversed(l.split("  ", 1)) for l in g.text(base + ".md5sums").splitlines() if "  " in l) if base else {}
    return sums, [l.strip("/") for l in g.text(base + ".list").splitlines()] if base else []


def restore_files(ctx: Context, g: Guest, packages: List[str], folders: Tuple[str, ...]) -> Tuple[List[str], List[str]]:
    """Copy missing or damaged package files from SystemRevive itself, but only
    where they are byte for byte the ones the system's package list asks for.
    Returns (restored, still missing)."""
    restored, missing = [], []
    for package in packages:
        sums, listed = _dpkg_files(g, package)
        for path in listed:
            if not path.startswith(folders):
                continue
            here, want = os.path.join(LIVE, path), sums.get(path)
            if want:
                size = g.root.size(path)
                if size and not path.startswith("boot/vmlinuz"):
                    continue
                if size and hashlib.md5(g.root.read(path, 256 * MIB) or b"").hexdigest() == want:
                    continue
                source = _live_file(path, want)
                if not source:
                    missing.append(path)
                    continue
                with open(source, "rb") as src:
                    data = src.read()
                _make_dirs(g, os.path.dirname(path))
                g.remove(path)
                g.write(path, data, stat.S_IMODE(os.stat(source).st_mode))
                restored.append(path)
            elif os.path.islink(here) and not g.root.is_link(path) and not g.root.exists(path) and _same_version(g, package):
                parent = _make_dirs(g, os.path.dirname(path))
                os.symlink(os.readlink(here), os.path.join(parent, os.path.basename(path)))
                restored.append(path)
    return restored, missing


def _live_file(path: str, md5: str) -> str:
    places = [os.path.join(LIVE, path)]
    if path.startswith("boot/vmlinuz"):
        places += glob.glob("/run/live/medium/live/vmlinuz*")
    for p in places:
        try:
            with open(p, "rb") as f:
                if hashlib.file_digest(f, "md5").hexdigest() == md5:
                    return p
        except OSError:
            continue
    return ""


def _make_dirs(g: Guest, rel: str) -> str:
    path = g.root.resolve(rel)
    if path:
        return path
    parent = _make_dirs(g, os.path.dirname(rel)) if rel.strip("/") else g.dir
    path = os.path.join(parent, os.path.basename(rel))
    os.mkdir(path, 0o755)
    return path


def _package_version(text: str, package: str) -> str:
    package = package.split(":")[0]
    m = re.search(rf"^Package: {re.escape(package)}\n(?:.+\n)*?Version: (\S+)$", text, re.M)
    return m.group(1) if m else ""


def _same_version(g: Guest, package: str) -> bool:
    try:
        with open(os.path.join(LIVE, "var/lib/dpkg/status"), encoding="utf-8", errors="replace") as f:
            ours = _package_version(f.read(), package)
    except OSError:
        return False
    return bool(ours) and ours == _package_version(g.root.text("var/lib/dpkg/status", 64 << 20) or "", package)


@playbook("linux.base.reinstall", "Put missing system files back", 2)
def base_reinstall(ctx, f):
    system = ctx.linux(f)
    with Guest(ctx, system) as g:
        names = [n[:-5] for n in g.root.list("var/lib/dpkg/info") if n.endswith(".list")]
        if not names:
            raise Cannot("Install the system's base packages again, or restore them from a backup.")
        folders = ("usr/bin/", "usr/sbin/", "usr/lib/", "usr/lib64/", "bin/", "sbin/", "lib/", "lib64/")
        restored, missing = restore_files(ctx, g, names, folders)
        if restored:
            ctx.did(f"{len(restored)} missing system files were put back, among them /{restored[0]}.")
        if missing:
            ctx.did(f"{len(missing)} more are missing, for example /{missing[0]}. Reinstall their packages later.")
        g.relabel()
    if not restored:
        raise Cannot("SystemRevive doesn't have the exact versions of the missing files. Reinstall the base packages.")


# --- kernel ----------------------------------------------------------------------------

@playbook("linux.kernel.reinstall", "Give Linux a working kernel again", 2, boot_chain=True, reveals=AFTER_BOOT_CONFIG)
def reinstall_kernel(ctx, f):
    system = ctx.linux(f)
    with Guest(ctx, system) as g:
        version = _put_back_kernel(ctx, g) or _cached_kernel(ctx, g) or _older_kernel(ctx, g) or _own_kernel(ctx, g)
        if _image_problem(g, version):
            make_initramfs(ctx, g, version)
            ctx.did(f"The startup image for kernel {version} was built.")
        make_config(ctx, g)
        g.relabel()


def _put_back_kernel(ctx: Context, g: Guest) -> str:
    """The exact files, if SystemRevive happens to run the same kernel."""
    names = [n[:-5] for n in g.root.list("var/lib/dpkg/info") if re.fullmatch(r"linux-(image|modules)\S*-\d\S*\.list", n)]
    restored, missing = restore_files(ctx, g, names, ("boot/", "lib/modules/", "usr/lib/modules/")) if names else ([], [])
    if not restored or missing:
        return ""
    m = next((m for p in restored for m in [re.search(r"(?:vmlinuz-|modules/)(\d[^/]*)", p)] if m), None)
    if not m or m.group(1) not in _versions(g):
        return ""
    if g.has("depmod"):
        g.run("depmod", m.group(1), what="Listing the kernel's drivers")
    ctx.did(f"The missing files of kernel {m.group(1)} were put back ({len(restored)} files).")
    return m.group(1)


def _cached_kernel(ctx: Context, g: Guest) -> str:
    """A kernel package that's still in the download folder."""
    folder = "var/cache/apt/archives"
    for name in sorted(g.root.list(folder), reverse=True):
        if re.match(r"linux-(image|modules)-\d\S*\.deb$", name) and g.has("dpkg"):
            try:
                g.run("dpkg", "-i", f"/{folder}/{name}", what="Installing the kernel package")
            except Cannot:
                continue
    good = _versions(g)
    if good:
        return ""                        # _older_kernel picks it up and says so
    return ""


def _older_kernel(ctx: Context, g: Guest) -> str:
    good = _versions(g)
    if not good:
        return ""
    version = max(good, key=_order)
    _set_aside(ctx, g, good)
    ctx.did(f"Linux now starts with kernel {version}, which is complete.")
    return version


def _order(version: str) -> List[int]:
    return [int(x) for x in re.findall(r"\d+", version)]


def _set_aside(ctx: Context, g: Guest, good: List[str]) -> None:
    """Rename broken kernels, or the boot menu would offer them first."""
    for name in g.root.list("boot"):
        m = re.fullmatch(r"vmlinuz-(\d\S*)", name)
        if m and m.group(1) not in good:
            path = os.path.join(g.root.resolve("boot"), name)
            os.replace(path, os.path.join(os.path.dirname(path), "damaged-" + name))
            ctx.did(f"The unusable kernel /boot/{name} was renamed to damaged-{name}.")


def _own_kernel(ctx: Context, g: Guest) -> str:
    """Last resort: SystemRevive's own Debian kernel."""
    kernels = glob.glob(os.path.join(LIVE, "boot/vmlinuz-*")) + glob.glob("/run/live/medium/live/vmlinuz*")
    modules = [p for p in glob.glob(os.path.join(LIVE, "usr/lib/modules/*")) if os.path.isdir(f"{p}/kernel")]
    if not kernels or not modules:
        raise Cannot("There is no kernel to install.")
    version, need = os.path.basename(modules[0]), 0
    for base, _, names in os.walk(modules[0]):
        need += sum(os.path.getsize(os.path.join(base, n)) for n in names if not os.path.islink(os.path.join(base, n)))
    if g.free("lib/modules") < need + 200 * MIB and clean_caches(g) >= 0 and g.free("lib/modules") < need + 200 * MIB:
        raise Cannot(f"SystemRevive's own kernel could be installed, but that needs {human(need + 200 * MIB)} of free space.")
    target = os.path.join(_make_dirs(g, "lib/modules"), version)
    shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(modules[0], target, symlinks=True, ignore=shutil.ignore_patterns("build", "source"))
    with open(kernels[0], "rb") as f:
        data = f.read()
    g.write(f"boot/vmlinuz-{version}", data)
    config = os.path.join(LIVE, f"boot/config-{version}")
    if os.path.exists(config):
        shutil.copyfile(config, os.path.join(g.root.resolve("boot"), f"config-{version}"))
    _set_aside(ctx, g, [version])
    ctx.did(f"SystemRevive's own kernel (Debian {version}) was installed, because the system has no complete one. "
            "Reinstall the system's kernel package once it runs, then remove this one.")
    if g.family != "debian":
        ctx.needs_ok("Linux would start with a Debian kernel. With Secure Boot on, this system's boot loader will refuse it.")
    return version


# --- packages ----------------------------------------------------------------------------

@playbook("linux.packages.finish", "Finish the interrupted software update", 2, reveals=("linux.",))
def finish_packages(ctx, f):
    system = ctx.linux(f)
    with Guest(ctx, system) as g:
        if not g.has("dpkg"):
            raise Cannot("Finish the update with the system's own package manager.")
        g.run("dpkg", "--force-confdef", "--force-confold", "--configure", "-a", timeout=1800, what="Finishing the update")
        g.relabel()
    return "All half-installed packages were set up."
