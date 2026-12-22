"""Partition tables and boot sectors (PLAN.md §8.5)."""
from __future__ import annotations

import os
import struct
import time
from typing import List, Optional, Tuple

from revive import fsprobe, ptable, ptwrite
from revive.checks.boot import _probe_at
from revive.repair import Cannot, Context, playbook
from revive.storage import Disk, human

MIB = 1 << 20
MBR_CODE = ("/usr/lib/syslinux/mbr/mbr.bin", "/usr/lib/SYSLINUX/mbr.bin")
SEARCH_SECONDS = 900
GUESS = "SystemRevive worked out the partitions from what is on the disk. Compare the list with what you " \
        "remember before you agree."


def _reader(ctx: Context, d: Disk):
    return lambda off, n: ctx.read(d.dev, off, n)


def _apply(ctx: Context, d: Disk, pieces) -> None:
    for off, data in pieces:
        ctx.write(d.dev, off, data)


@playbook("disk.gpt.restore_primary", "Restore the partition table from its backup", 2, boot_chain=True)
def restore_primary(ctx, f):
    return _copy_gpt(ctx, f)


@playbook("disk.gpt.restore_backup", "Make a new backup of the partition table", 2)
def restore_backup(ctx, f):
    return _copy_gpt(ctx, f)


def _copy_gpt(ctx: Context, f) -> str:
    d = ctx.disk(f.disk)
    got = ptwrite.gpt_load(_reader(ctx, d), d.size, d.sector)      # read again: firmware may have fixed it
    if not got:
        raise Cannot("Neither copy of the partition table is usable any more.")
    try:
        _apply(ctx, d, ptwrite.gpt_store(got[0], got[1], d.size, d.sector))
    except ValueError as exc:
        raise Cannot(f"The copy can't be written: {exc}.") from exc
    first = ctx.read(d.dev, 0, 512)
    if not d.table.protective_mbr and not any(first[446:510]):
        ctx.write(d.dev, 0, ptwrite.protective_mbr(first, d.size, d.sector))
    return f"Both copies of the partition list are the same again ({len(d.table.parts)} partitions)."


@playbook("disk.mbr.fix_signature", "Write the boot sector's end marker back", 2, boot_chain=True,
          reveals=("disk.", "linux.", "win."))
def fix_signature(ctx, f):
    ctx.write(ctx.disk(f.disk).dev, 510, b"\x55\xaa")
    return "The two marker bytes at the end of the first sector are back."


@playbook("disk.mbr.set_active", "Mark the partition Windows starts from", 1, boot_chain=True)
def set_active(ctx, f):
    d = ctx.disk(f.disk)
    with ctx.looking():
        vols = [v for v in d.volumes if v.part and v.part.number <= 4 and v.root]
        fits = [v for v in vols if v.root.exists("bootmgr") and v.root.exists("Boot/BCD")] or \
               [v for v in vols if v.root.exists("bootmgr") or v.root.exists("Boot/BCD")]
        if len(fits) != 1:
            raise Cannot("It isn't clear which partition Windows starts from.")
        number = fits[0].part.number
    for n in range(1, 5):
        ctx.write(d.dev, 446 + 16 * (n - 1), b"\x80" if n == number else b"\0")
    return f"Partition {number} is marked as the active one."


@playbook("disk.mbr.write_code", "Write the boot code in the first sector", 2, boot_chain=True)
def write_code(ctx, f):
    d = ctx.disk(f.disk)
    linux = [s for s in ctx.scan.systems if s.kind == "linux" and s.disk and s.disk.name == d.name]
    if linux:
        from revive.playbooks.linux import install_grub
        return install_grub(ctx, ctx.linux(f) if len(linux) > 1 else linux[0])
    if d.table.kind != "mbr":
        raise Cannot("There is no boot code for this kind of disk.")
    code = next((open(p, "rb").read() for p in MBR_CODE if os.path.exists(p)), b"")
    if not 0 < len(code) <= 440:
        raise Cannot("The boot code isn't included in this build.")
    ctx.write(d.dev, 0, code.ljust(440, b"\0"))
    return "Standard boot code was written. It starts the active partition, as the original did."


# --- partitions that got lost --------------------------------------------------------

def _boot_ids(ctx: Context, d: Disk, off: int, size: int) -> Optional[Tuple[str, str]]:
    """(partition id, disk id) Windows expects, from the BCD on a found partition."""
    from revive.checks.windows import parse_device, read_bcd
    from revive.storage import Volume
    r = ctx.run("losetup", "-r", "-f", "--show", "-o", str(off), "--sizelimit", str(size), d.dev)
    loop = r.out.strip()
    ctx.run_tool.own(loop)
    try:
        v = Volume("found", loop, size, fsprobe.probe(loop), d)
        with ctx.mounted(v, write=False) as root:
            for store in ("EFI/Microsoft/Boot/BCD", "Boot/BCD"):
                hive, problem = ctx.hive(root, store)
                if not problem:
                    entry, _ = read_bcd(hive)
                    if entry and isinstance(entry["osdevice"], bytes):
                        return parse_device(entry["osdevice"])
    except (Cannot, RuntimeError):
        pass
    finally:
        ctx.run("losetup", "-d", loop)
    return None


def _kind(ctx: Context, d: Disk, off: int, fs: fsprobe.FsInfo, size: int) -> Tuple[str, int, str]:
    """(GPT type, MBR type, name) for a found file system."""
    if fs.type == "vfat":
        r = ctx.run("losetup", "-r", "-f", "--show", "-o", str(off), "--sizelimit", str(size), d.dev)
        ctx.run_tool.own(r.out.strip())
        try:
            from revive.storage import Volume
            with ctx.mounted(Volume("found", r.out.strip(), size, fs, d), write=False) as root:
                if root.exists("EFI"):
                    return ptable.ESP, 0xEF, "EFI system partition"
        except Cannot:
            pass
        finally:
            ctx.run("losetup", "-d", r.out.strip())
        return ptable.MS_BASIC, 0x0C, ""
    if fs.type in ("ntfs", "exfat"):
        return ptable.MS_BASIC, 0x07, ""
    if fs.type == "swap":
        return ptable.LINUX_SWAP, 0x82, ""
    if fs.type == "lvm":
        return "e6d6d379-f507-44c2-a23c-238f2a3df928", 0x8E, ""
    return ptable.LINUX_FS, 0x83, ""


def _length(ctx: Context, d: Disk, off: int, fs: fsprobe.FsInfo, stop: int) -> int:
    size = fsprobe.extent(fs, lambda o, n: ctx.read(d.dev, off + o, n))
    size = (size + d.sector - 1) // d.sector * d.sector
    return size if 0 < size <= stop - off else 0


def restore_entry(ctx: Context, d: Disk, only: str = "") -> str:
    """Add entries for file systems found between the partitions."""
    found = [(off, fs) for disk, off, fs in ctx.scan.lost if disk.name == d.name and (not only or fs.type == only)]
    if not found:
        raise Cannot("The missing partition wasn't found on the disk.")
    ctx.needs_ok(GUESS)
    esp_ids = [_boot_ids(ctx, d, p.start, p.size) for p in d.table.parts if p.is_esp]
    for off, fs in found:
        stop = min([p.start for p in d.table.parts if p.start > off] + [d.size - 34 * d.sector])
        size = _length(ctx, d, off, fs, stop)
        if not size:
            raise Cannot("The size of the missing partition can't be determined.")
        gpt_type, mbr_type, name = _kind(ctx, d, off, fs, size)
        if d.table.kind == "gpt":
            header, table, esize = ptwrite.gpt_load(_reader(ctx, d), d.size, d.sector)
            used = {p.uuid for p in d.table.parts}
            want = next((i for i in esp_ids if i), None)
            guid = want[0] if fs.type == "ntfs" and want and len(want[0]) == 36 and want[0] not in used else ""
            free = [n for n in range(len(table) // esize) if not any(table[n * esize:n * esize + 16])]
            slot = _slot(free, [(p.number - 1, p.start) for p in d.table.parts], off)
            table[slot * esize:slot * esize + 128] = ptwrite.gpt_entry(gpt_type, off, size, d.sector, guid, name)
            _apply(ctx, d, ptwrite.gpt_store(header, table, d.size, d.sector))
        else:
            sector = ctx.read(d.dev, 0, 512)
            free = [n for n in range(4) if not any(sector[446 + 16 * n:462 + 16 * n])]
            if not free:
                raise Cannot("The partition list has no free place.")
            slot = _slot(free, [(p.number - 1, p.start) for p in d.table.parts if p.number <= 4], off)
            active = not any(p.active for p in d.table.parts)
            ctx.write(d.dev, 446 + 16 * slot, ptwrite.mbr_entry(mbr_type, off, size, d.sector, active))
        ctx.did(f"Partition {slot + 1} is back in the list: {fs.type}, {human(size)}, starting at {human(off)}.")
        d.table = ptable.read(d.dev, d.size, d.sector)
    return ""


def _slot(free: List[int], taken: List[Tuple[int, int]], off: int) -> int:
    """The free place that keeps partitions in the order they have on the disk."""
    for n in free:
        if all((m < n) == (start < off) for m, start in taken):
            return n
    return free[0]


@playbook("disk.table.restore_entry", "Put a lost partition back in the list", 3, boot_chain=True,
          reveals=("disk.", "linux.", "win.", "uefi.", "fs."))
def restore_lost(ctx, f):
    return restore_entry(ctx, ctx.disk(f.disk))


@playbook("disk.table.search", "Rebuild the partition table by searching the disk", 3, boot_chain=True,
          reveals=("disk.", "linux.", "win.", "uefi.", "fs."))
def search(ctx, f):
    d = ctx.disk(f.disk)
    ctx.needs_ok(GUESS)
    end_of_disk = d.size - 34 * d.sector
    stop, off, found = time.monotonic() + SEARCH_SECONDS, MIB, []
    old = _found_at(ctx, d, 63 * 512)                  # where Windows XP and older began
    if old:
        off, found = old
    while off < end_of_disk:
        if time.monotonic() > stop:
            raise Cannot("Searching the disk took too long. Use testdisk from the shell.")
        got = _found_at(ctx, d, off)
        if got:
            next_off, more = got
            found += more
            off = -(-next_off // MIB) * MIB
        else:
            off += MIB
    if not found:
        raise Cannot("No partitions were found on the disk.")

    kinds = [_kind(ctx, d, o, fs, size) for o, fs, size in found]
    ids = next((i for i in (_boot_ids(ctx, d, o, size) for o, fs, size in found if fs.type in ("vfat", "ntfs")) if i), None)
    head = ctx.read(d.dev, 0, 512)
    gpt = d.table.kind == "gpt" or any(k[0] == ptable.ESP for k in kinds) or d.size > 2 << 40
    if gpt:
        entries, used = [], False
        for (o, fs, size), (gpt_type, _, name) in zip(found, kinds):
            guid = ""
            if fs.type == "ntfs" and ids and len(ids[0]) == 36 and not used and _has_windows(ctx, d, o, size):
                guid, used = ids[0], True
            entries.append(ptwrite.gpt_entry(gpt_type, o, size, d.sector, guid, name))
        disk_guid = ids[1] if ids and len(ids[1]) == 36 else ""
        _apply(ctx, d, ptwrite.gpt_new(d.size, d.sector, entries, disk_guid) + [(0, ptwrite.protective_mbr(head, d.size, d.sector))])
    else:
        if len(found) > 4:
            raise Cannot("More than four partitions were found. Use testdisk from the shell.")
        signature = int(ids[1], 16) if ids and len(ids[1]) == 8 else 0
        entries = [ptwrite.mbr_entry(mbr, o, size, d.sector, i == 0)
                   for i, ((o, fs, size), (_, mbr, _)) in enumerate(zip(found, kinds))]
        ctx.write(d.dev, 0, ptwrite.mbr_new(head, entries, signature))
    for o, fs, size in found:
        label = f' "{fs.label}"' if fs.label else ""
        ctx.did(f"Found: {fs.type}{label}, {human(size)}, starting at {human(o)}.")
    return f"A new partition list with {len(found)} entries was written."


def _found_at(ctx: Context, d: Disk, off: int):
    """(where to go on, [(offset, file system, size)]) when something starts at `off`."""
    head = ctx.read(d.dev, off, 4096)
    fs = _probe_at(d, off)
    if not fs and head[4086:4096] in (b"SWAPSPACE2", b"SWAP-SPACE"):
        fs = fsprobe.FsInfo("swap")
    if not fs and head[512:520] == b"LABELONE":
        fs = fsprobe.FsInfo("lvm")
    if not fs and (head[:6] == b"LUKS\xba\xbe" or head[3:11] == b"-FVE-FS-"):
        raise Cannot("There is an encrypted partition on the disk, and its size can't be determined.")
    size = _length(ctx, d, off, fs, d.size) if fs else 0
    return (off + size, [(off, fs, size)]) if size else None


def _has_windows(ctx: Context, d: Disk, off: int, size: int) -> bool:
    from revive.storage import Volume
    loop = ctx.run("losetup", "-r", "-f", "--show", "-o", str(off), "--sizelimit", str(size), d.dev).out.strip()
    ctx.run_tool.own(loop)
    try:
        with ctx.mounted(Volume("found", loop, size, fsprobe.probe(loop), d), write=False) as root:
            return root.exists("Windows/System32")
    except Cannot:
        return False
    finally:
        ctx.run("losetup", "-d", loop)


assert struct.calcsize("<BBBBBBBBII") == 16
