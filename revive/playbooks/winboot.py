"""How Windows starts: boot files and the boot configuration, rebuilt from the PC's own Windows (PLAN.md §8.1).

Does what Microsoft's bcdboot does, without it: every file comes from Windows/Boot on the Windows drive.
"""
from __future__ import annotations

import os
import re
import struct
from typing import Dict, List, Optional, Tuple

from revive import bcd, winfiles
from revive.checks.windows import SYS32
from revive.repair import Cannot, Context, bitlocker, playbook
from revive.storage import Root, Volume

MIB = 1 << 20
DBX = "/sys/firmware/efi/efivars/dbx-d719b2cb-3d3a-4596-a3bc-dad00e67656f"
OLD_KEY = b"Microsoft Windows Production PCA 2011"
UNTRIED = "The way Windows starts is set up again. This was tested on Windows 11 only, in virtual machines."


def _is_uefi(v: Volume) -> bool:
    return bool(v.disk and v.disk.table.kind == "gpt")


def _windows(ctx: Context, boot: Volume) -> List:
    """The installed Windows systems this boot partition can start, those on its own disk first."""
    uefi = _is_uefi(boot)
    found = [s for s in ctx.scan.systems if s.kind == "windows" and s.disk and _is_uefi(s.volume) == uefi]
    found.sort(key=lambda s: s.disk.name != boot.disk.name)
    if not found or found[0].disk.name != boot.disk.name:
        if any(bitlocker(v) and not (v.crypt and v.crypt.opened) for v in ctx.scan.storage.volumes):
            raise Cannot("Windows is on a drive locked by BitLocker. Unlock it with K first; its boot files are needed for this repair.")
        if not found:
            raise Cannot("No Windows was found that these boot files could start.")
    return found


def _tree(root: Root, folder: str) -> Dict[str, str]:
    """{path below `folder`: path in `root`} of all files."""
    top, out = root.resolve(folder), {}
    for base, _, names in os.walk(top) if top else ():
        for n in names:
            rel = os.path.relpath(os.path.join(base, n), top).replace("\\", "/")
            out[rel] = f"{folder}/{rel}"
    return out


def _old_key_blocked(ctx: Context) -> bool:
    """Has this PC's Secure Boot been told to refuse boot managers with Microsoft's 2011 signature?"""
    if not ctx.scan.live:
        return False
    try:
        with open(DBX, "rb") as f:
            return OLD_KEY in f.read()
    except OSError:
        return False


def boot_files(root: Root, uefi: bool, new_key: bool = False) -> Dict[str, bytes]:
    """{path on the boot partition: contents}, from the Windows drive."""
    wanted: Dict[str, str] = {}
    if uefi:
        home = "EFI/Microsoft/Boot"
        wanted.update({f"{home}/{k}": v for k, v in _tree(root, "Windows/Boot/EFI").items()})
        wanted.update({f"{home}/Resources/{k}": v for k, v in _tree(root, "Windows/Boot/Resources").items()})
        fonts = _tree(root, "Windows/Boot/Fonts")
        if new_key:                          # the same files, signed with the 2023 key
            for n in ("bootmgfw", "bootmgr"):
                wanted[f"{home}/{n}.efi"] = f"Windows/Boot/EFI_EX/{n}_EX.efi"
            fonts = {k.replace("_EX.", "."): v for k, v in _tree(root, "Windows/Boot/Fonts_EX").items()} or fonts
        wanted.update({f"{home}/Fonts/{k}": v for k, v in fonts.items()})
    else:
        for k, v in _tree(root, "Windows/Boot/PCAT").items():
            wanted[{"bootmgr": "bootmgr", "bootnxt": "BOOTNXT"}.get(k.lower(), f"Boot/{k}")] = v
        wanted.update({f"Boot/Fonts/{k}": v for k, v in _tree(root, "Windows/Boot/Fonts").items()})
        wanted.update({f"Boot/Resources/{k}": v for k, v in _tree(root, "Windows/Boot/Resources").items()})
    out = {}
    for to, source in wanted.items():
        data = root.read(source, 64 * MIB)
        if data is not None:
            out[to] = data
    manager = "EFI/Microsoft/Boot/bootmgfw.efi" if uefi else "bootmgr"
    if not out.get(manager) or uefi and winfiles.damage(out[manager]):
        raise Cannot("The Windows folder has no usable copy of the boot files" + (" for this PC's Secure Boot." if new_key else "."))
    return out


def _put(root: Root, rel: str, data: bytes) -> None:
    folder, cur = os.path.dirname(rel), root.path
    for part in folder.split("/") if folder else ():
        cur = root._pick(cur, part)
        if not os.path.isdir(cur):
            os.mkdir(cur)
    path = root._pick(cur, os.path.basename(rel))
    with open(path, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def _needs(root: Root, rel: str) -> bool:
    """Is this file missing, empty or a damaged program?"""
    size = root.size(rel)
    if not size:
        return True
    return rel.lower().endswith(".efi") and bool(winfiles.damage(root.read(rel, size + 1) or b""))


def place_files(ctx: Context, root: Root, files: Dict[str, bytes], uefi: bool) -> None:
    """Add what's missing. Intact files stay: they may be newer than the copies in the Windows folder."""
    first = re.compile(r"(bootmgfw\.efi|^bootmgr|BOOTNXT|boot\.stl|winsipolicy\.p7b|CIPolicies/.*|Fonts/(segoe?n?_slboot|wgl4_boot)\.ttf|\.mui)$", re.I)
    missing = {k: v for k, v in files.items() if _needs(root, k)}
    if uefi and all(_needs(root, f"EFI/BOOT/{n}") for n in ("BOOTX64.EFI", "BOOTAA64.EFI")):
        data = files["EFI/Microsoft/Boot/bootmgfw.efi"]
        machine = struct.unpack_from("<H", data, struct.unpack_from("<I", data, 60)[0] + 4)[0]
        missing[f"EFI/BOOT/{'BOOTAA64' if machine == 0xAA64 else 'BOOTX64'}.EFI"] = data
    free = root.free()[0] - 2 * MIB
    cost = lambda items: sum(len(v) + 4096 for v in items.values())                              # noqa: E731
    if cost(missing) > free:
        missing = {k: v for k, v in missing.items() if first.search(k)}
        if cost(missing) > free:
            raise Cannot("The boot partition is too full for Windows' boot files.")
    for rel, data in missing.items():
        _put(root, rel, data)
    if missing:
        ctx.did(f"{len(missing)} Windows boot file{'s were' if len(missing) > 1 else ' was'} copied back from the Windows folder.")


def _locale(root: Root, old: str = "") -> str:
    there = [d for d in root.list(SYS32) if re.fullmatch(r"[a-z]{2,3}-[A-Za-z-]{2,}", d)
             and (root.exists(f"{SYS32}/{d}/winload.efi.mui") or root.exists(f"{SYS32}/{d}/winload.exe.mui"))]
    if old.lower() in (d.lower() for d in there):
        return old
    return there[0] if len(there) == 1 else "en-US"


def _recovery(ctx: Context, storage, s) -> Tuple[Optional[bcd.Place], str]:
    """Where this Windows keeps its recovery system, and the number it knows it by."""
    here = [v for v in storage.volumes if v.root and v.disk and v.disk.name == s.disk.name and not v.behind
            and v.root.exists("Recovery/WindowsRE/Winre.wim") and v.root.exists("Recovery/WindowsRE/boot.sdi")]
    home = next((v for v in storage.volumes if v.name == s.volume.name), None)
    text = (home.root.read(f"{SYS32}/Recovery/ReAgent.xml", MIB) or b"").decode("utf-8", "replace") if home and home.root else ""
    m = re.search(r'<WinreBCD\s+id="(\{[0-9a-fA-F-]{36}\})"', text)
    known = m.group(1).lower() if m and set(m.group(1)) - set("{}-0") else ""
    return (bcd.place_of(here[0]), known) if len(here) == 1 else (None, "")


def _remove_logs(root: Root, store: str) -> None:
    """They belong to the old file; Windows would apply them to the new one."""
    folder, name = os.path.split(store)
    for n in root.list(folder):
        if re.fullmatch(re.escape(name) + r"\.LOG\d?", n, re.I):
            os.unlink(root.resolve(f"{folder}/{n}"))


def _name(system: str) -> str:
    m = re.search(r"Windows (?:Server )?[\w.]+", system)
    return m.group(0) if m else "Windows"


def store_path(uefi: bool) -> str:
    return "EFI/Microsoft/Boot/BCD" if uefi else "Boot/BCD"


def _old(ctx: Context, root: Root, store: str) -> Tuple[Optional[bcd.Store], bytes]:
    """The present boot configuration, if it's in order apart from what it says."""
    data = root.read(store, 64 * MIB) or b""
    if len(data) < 4096 or data[:4] != b"regf" or struct.unpack_from("<I", data, 4)[0] != struct.unpack_from("<I", data, 8)[0]:
        return None, data
    if ctx.hive(root, store)[1]:
        return None, data
    copy = os.path.join(ctx.tmp, "old-bcd")
    with open(copy, "wb") as f:
        f.write(data)
    try:
        return bcd.Store(copy), data
    except (ValueError, RuntimeError, OSError):
        return None, data


def rebuild(ctx: Context, boot: Volume, keep_store: bool = False) -> None:
    """Boot files, and unless `keep_store` a boot configuration for every Windows found."""
    uefi, systems = _is_uefi(boot), _windows(ctx, boot)
    store, entries = store_path(uefi), []
    with ctx.looking() as storage:
        homes = {v.name: v for v in storage.volumes if v.root}
        first = homes.get(systems[0].volume.name)
        if not first:
            raise Cannot("The Windows drive can't be opened.")
        files = boot_files(first.root, uefi, uefi and _old_key_blocked(ctx))
        template = first.root.read(f"{SYS32}/config/BCD-Template", 16 * MIB)
        for s in systems:
            home = homes.get(s.volume.name)
            if home:
                where, number = _recovery(ctx, storage, s)
                entries.append(bcd.Entry(bcd.place_of(home), _name(s.name), _locale(home.root), recovery=where, recovery_id=number))
        # The first sectors of a Windows partition hold the program that starts bootmgr.
        starter = b"" if uefi else ctx.read(first.dev, 0, 8192)
        disk_id = boot.disk.table.disk_id
    if not keep_store:
        if not template:
            raise Cannot("The Windows folder has no template for the boot configuration.")
        new = os.path.join(ctx.tmp, "new-bcd")
        with open(new, "wb") as f:
            f.write(template)
        try:
            bcd.fill(new, uefi, bcd.place_of(boot), entries)
        except (ValueError, RuntimeError) as exc:
            raise Cannot(f"A new boot configuration couldn't be made: {exc}.") from exc
        with open(new, "rb") as f:
            template = f.read()
    if not disk_id.strip("0-"):
        raise Cannot("The disk has no ID, so Windows can't be told where it is.")
    ctx.needs_ok(UNTRIED)
    with ctx.mounted(boot) as root:
        place_files(ctx, root, files, uefi)
        if not keep_store:
            old = root.read(store, 64 * MIB)
            if old:
                ctx.keep(store, old)
            _remove_logs(root, store)
            _put(root, store, template)
            ctx.did(f"A new boot configuration was made for {', '.join(e.name for e in entries)}"
                    + (", with its recovery system." if any(e.recovery for e in entries) else "."))
            if old:
                ctx.did("Changes someone made to the old boot menu are not in the new one.")
    if not uefi and boot.fs.type == "ntfs":
        _fix_starter(ctx, boot, starter)


def _fix_starter(ctx: Context, boot: Volume, starter: bytes) -> None:
    """The boot partition's first sectors must hold Windows' small starting program, too."""
    word = "BOOTMGR".encode("utf-16-le")
    now = ctx.read(boot.dev, 0, 8192)
    if word in now or word not in starter or now[3:11] != b"NTFS    ":
        return
    new = bytearray(starter)
    new[3:0x54] = now[3:0x54]                                  # this partition's own measurements
    struct.pack_into("<HH", new, 0x18, 63, 255)
    struct.pack_into("<I", new, 0x1C, boot.part.start // boot.disk.sector)
    ctx.write(boot.dev, 0, bytes(new))
    ctx.did("The starting program in the boot partition's first sectors was written again.")


def _boot_volume(ctx: Context, f) -> Volume:
    v = ctx.volume(f.volume)
    if not v.part or v.behind:
        raise Cannot("The boot files are in an unusual place.")
    return v


@playbook("win.boot.rebuild_bcd", "Set up again how Windows starts", 3, boot_chain=True, reveals=("win.",))
def rebuild_bcd(ctx, f):
    boot = _boot_volume(ctx, f)
    if f.id == "win.bootmgr.missing":
        return rebuild(ctx, boot, keep_store=not ctx.scan.has("win.bcd.missing", "win.bcd.damaged"))
    if f.id == "win.bcd.wrong_device" and _correct(ctx, boot):
        return None
    return rebuild(ctx, boot)


def _correct(ctx: Context, boot: Volume, path: str = "") -> bool:
    """Change only the wrong places in the boot configuration; own settings stay. False if that isn't possible."""
    systems = [s for s in _windows(ctx, boot) if s.disk.name == boot.disk.name]
    if len(systems) != 1:
        return False                                            # it isn't clear which one the entry meant
    store = store_path(_is_uefi(boot))
    with ctx.looking() as storage:
        recovery, _ = _recovery(ctx, storage, systems[0])
        windows = bcd.place_of(next(v for v in storage.volumes if v.name == systems[0].volume.name))
    with ctx.mounted(boot) as root:
        usable, old = _old(ctx, root, store)
        if not usable:
            return False
        del usable
        fix = bcd.Fix(windows, bcd.place_of(boot), recovery, path)
        copy = os.path.join(ctx.tmp, "old-bcd")
        try:
            done = bcd.correct(copy, fix)
        except (ValueError, RuntimeError):
            return False
        ctx.needs_ok(UNTRIED)
        ctx.keep(store, old)
        _remove_logs(root, store)
        with open(copy, "rb") as f:
            _put(root, store, f.read())
    ctx.did(f"The boot configuration names the right partitions again ({systems[0].volume.name} for Windows).")
    for text in done:
        ctx.did(text)
    return True


def correct_loader(ctx: Context, f, path: str) -> bool:
    """The default entry names a program that doesn't exist, though Windows' own loader is there."""
    s = next((s for s in ctx.scan.systems if s.kind == "windows" and s.volume.name == f.volume), None)
    boot = s and s.facts.get("boot_volume")
    return bool(boot) and _correct(ctx, ctx.volume(boot), path)
