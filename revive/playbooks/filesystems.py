"""File system repairs."""
from __future__ import annotations

import os
import struct
from typing import Optional, Set

from revive.repair import PRESS_W, Cannot, Context, playbook
from revive.storage import Volume, human

MIB = 1 << 20
COUNT_LIMIT = 2_000_000
MANY = 200                           # files lost by a repair before we ask first


def _names(ctx: Context, v: Volume) -> Optional[Set[str]]:
    """Every file on a volume, or None when it can't be opened."""
    out: Set[str] = set()
    try:
        with ctx.mounted(v, write=False) as root:
            for base, dirs, files in os.walk(root.path):
                out.update(os.path.relpath(os.path.join(base, n), root.path) for n in dirs + files)
                if len(out) > COUNT_LIMIT:
                    return None
    except (Cannot, OSError):
        return None
    return out


def _compare(ctx: Context, v: Volume, before: Optional[Set[str]]) -> None:
    """Say what the repair did to the files, and ask first when it's a lot."""
    after = _names(ctx, v)
    if after is None:
        raise Cannot("The file system still can't be opened after the repair.")
    rescued = [n for n in after if n.startswith("lost+found/") and n.count("/") == 1 and (before is None or n not in before)]
    if rescued:
        ctx.did(f"{len(rescued)} items without a name were saved in the folder lost+found of this drive.")
    gone = [n for n in before - after if not n.startswith("lost+found/")] if before else []
    if gone:
        ctx.did(f"{len(gone)} entries were damaged and are no longer in their place, for example /{sorted(gone)[0]}.")
    if len(gone) + len(rescued) > MANY:
        ctx.needs_ok(f"The damage is large: {len(gone) + len(rescued)} files or folders lose their place or name. "
                     "Copy important data off the drive before you agree.")


def fix_ext(ctx: Context, v: Volume, *extra: str) -> None:
    for i in range(3):
        # 1 = fixed, 2 = fixed and restart advised, 4 = something is left
        r = ctx.run("e2fsck", "-f", "-y", *(extra if i == 0 else ()), v.dev, timeout=7200, ok=(0, 1, 2, 3, 4, 5, 6, 7, 12),
                    what="The file system repair (e2fsck)")
        if r.rc in (0, 1, 2) and i:
            return
    raise Cannot("The file system repair (e2fsck) couldn't fix everything.")


def fix_xfs(ctx: Context, v: Volume) -> None:
    try:                             # finish what the log still holds
        with ctx.mounted(v):
            pass
    except Cannot:
        pass
    r = ctx.run("xfs_repair", v.dev, timeout=7200, ok=(0, 1, 2, 4), what="The file system repair (xfs_repair)")
    if r.rc == 2:
        ctx.needs_ok("The drive's log is damaged and has to be cleared. The last changes before the crash may be lost.")
        ctx.run("xfs_repair", "-L", v.dev, timeout=7200, what="The file system repair (xfs_repair)")
    elif r.rc:
        raise Cannot("The file system repair (xfs_repair) couldn't fix everything.")


def fix_fat(ctx: Context, v: Volume) -> None:
    ctx.run("fsck.fat", "-a", "-w", v.dev, ok=(0, 1), what="The file system repair (fsck.fat)")
    ctx.run("fsck.fat", "-n", v.dev, what="Checking the repaired file system")


@playbook("fs.check", "Repair the file system", 2, reveals=("linux.", "win.", "fs.", "uefi."))
def check(ctx, f):
    v = ctx.volume(f.volume)
    kind = v.fs.type
    if kind == "btrfs":
        raise Cannot("Btrfs repairs can make things worse. Copy the data off, then use 'btrfs check' from the shell.")
    if kind == "ntfs" and f.id == "fs.corrupt":
        raise Cannot(PRESS_W)
    before = _names(ctx, v)
    if kind.startswith("ext"):
        fix_ext(ctx, v)
    elif kind == "xfs":
        fix_xfs(ctx, v)
    elif kind == "vfat":
        fix_fat(ctx, v)
    elif kind == "ntfs":
        ctx.run("ntfsfix", v.dev, what="The basic NTFS repair")
        ctx.did("Windows will check this drive at its next start.")
    else:
        raise Cannot(f"There is no repair for {kind or 'this kind of drive'}.")
    _compare(ctx, v, before)
    return "The file system was repaired and is free of errors." if kind != "ntfs" else ""


@playbook("fs.restore_superblock", "Restore a file system's header from its backup", 2,
          reveals=("linux.", "win.", "fs.", "uefi."))
def restore_superblock(ctx, f):
    v = ctx.volume(f.volume)
    if not restore_header(ctx, v):
        raise Cannot("No usable backup of the header was found.")
    v.fs.damaged = ""
    _compare(ctx, v, None)
    return f"The main header of {v.name} was restored from the backup copy on the disk."


def restore_header(ctx: Context, v: Volume) -> bool:
    kind, at = v.fs.type, v.fs.flags.get("backup_at", 0)
    if kind.startswith("ext"):
        block = 1024 << struct.unpack_from("<I", ctx.read(v.dev, at, 1024), 24)[0]
        fix_ext(ctx, v, "-b", str(at // block), "-B", str(block))
    elif kind == "ntfs" and at:
        ctx.write(v.dev, 0, ctx.read(v.dev, at, 512))
    elif kind == "vfat" and at:
        ctx.write(v.dev, 0, ctx.read(v.dev, at, 1024))         # boot sector and the free-space sector after it
        fix_fat(ctx, v)
    elif kind == "xfs":
        fix_xfs(ctx, v)
    elif kind == "btrfs":
        ctx.run("btrfs", "rescue", "super-recover", "-y", v.dev, ok=(0, 2), what="Restoring the header")
    else:
        return False
    return True


@playbook("fs.free_space", "Free some space", 1)
def free_space(ctx, f):
    from revive.guest import Guest
    system = ctx.linux(f)
    with Guest(ctx, system) as g:
        freed = clean_caches(g)
    if freed < 50 * MIB:
        raise Cannot("There's almost nothing that can be removed safely. Delete or move some large files.")
    return f"{human(freed)} of downloaded packages and old log files were removed."


def clean_caches(g) -> int:
    """Remove downloaded packages and archived journals; returns bytes freed."""
    freed = 0
    for folder, endings in (("var/cache/apt/archives", (".deb",)), ("var/cache/pacman/pkg", (".zst", ".xz", ".sig")),
                            ("var/cache/dnf", (".rpm",)), ("var/cache/libdnf5", (".rpm",)), ("var/cache/zypp/packages", (".rpm",)),
                            ("var/log/journal", (".journal",))):
        base = g.root.resolve(folder)
        for where, _, names in os.walk(base) if base else ():
            for n in names:
                path = os.path.join(where, n)
                if n.endswith(endings) and (not n.endswith(".journal") or "@" in n) and not os.path.islink(path):
                    freed += os.path.getsize(path)
                    os.unlink(path)
    return freed
