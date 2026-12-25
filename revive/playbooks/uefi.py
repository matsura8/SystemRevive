"""The EFI system partition and the firmware's boot entries."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from typing import List, Optional, Tuple

from revive.repair import Cannot, Context, playbook
from revive.storage import Root, Volume

LOADERS = ("shimx64.efi", "systemd-bootx64.efi", "grubx64.efi")
BOOTMGR = "EFI/Microsoft/Boot/bootmgfw.efi"


@playbook("uefi.esp.repair", "Repair the EFI system partition", 2, boot_chain=True,
          reveals=("linux.", "win.", "uefi.", "fs."))
def repair_esp(ctx, f):
    from revive.playbooks.filesystems import restore_header
    v = ctx.volume(f.volume)
    fixed = False
    if v.fs.type == "vfat":
        try:
            if v.fs.damaged:
                restore_header(ctx, v)
            else:
                from revive.playbooks.filesystems import fix_fat
                fix_fat(ctx, v)
            v.fs.damaged = ""
            with ctx.mounted(v, write=False) as root:
                fixed = bool(_programs(root))
        except (Cannot, OSError):
            pass
    if fixed:
        return f"{v.name} was repaired; its files are still there."
    return _format(ctx, v)


def _programs(root: Root) -> List[str]:
    return [f"EFI/{d}/{n}" for d in root.list("EFI") for n in root.list(f"EFI/{d}")
            if n.lower().endswith(".efi") and root.size(f"EFI/{d}/{n}")]


def _format(ctx: Context, v: Volume) -> str:
    """Nothing on it can be saved: make it new and let the systems fill it."""
    from revive.playbooks.linux import install_grub
    linux = [s for s in ctx.scan.systems if s.kind == "linux" and s.needs_uefi and s.disk and s.disk.name == v.disk.name]
    windows = ctx.windows_here(v.disk.name)
    if len(linux) != 1 and not (windows and not linux):
        raise Cannot("It has to be made new, but it isn't clear which system should fill it.")
    serial = _old_id(ctx, linux[0]) if linux else ""
    ctx.run("mkfs.fat", "-F", "32", "-n", "SYSTEM" if windows else "ESP", *(("-i", serial) if serial else ()), v.dev, what="Formatting")
    from revive.fsprobe import probe
    v.fs = probe(v.dev)
    ctx.did(f"Nothing on {v.name} could be saved, so it was formatted again" + (" with its old ID." if serial else "."))
    if windows:
        from revive.playbooks.winboot import rebuild
        rebuild(ctx, v)
    return install_grub(ctx, linux[0]) if linux else ""


def _old_id(ctx: Context, linux) -> str:
    """The ID the partition had, from the Linux system's own list of drives."""
    from revive.checks.linux import _fstab
    serial = ""
    with ctx.mounted(ctx.volume(linux.volume.name), write=False,
                     subvol="" if linux.root.path == linux.btrfs_top else os.path.basename(linux.root.path)) as root:
        for _, (spec, where, *_rest) in _fstab(root):
            m = re.fullmatch(r"UUID=\"?([0-9A-Fa-f]{4})-([0-9A-Fa-f]{4})\"?", spec)
            if m and where in ("/boot/efi", "/efi", "/boot"):
                serial = (m.group(1) + m.group(2)).upper()
                if where == "/boot":
                    raise Cannot("The lost partition also held the Linux kernel.")
    return serial


@playbook("uefi.esp.create", "Bring the EFI system partition back", 3, boot_chain=True,
          reveals=("linux.", "win.", "uefi.", "fs."))
def create_esp(ctx, f):
    from revive.playbooks.disk import restore_entry
    return restore_entry(ctx, ctx.disk(f.disk), only="vfat")


# --- firmware boot entries --------------------------------------------------------------

def find_loader(root: Root) -> Optional[str]:
    """The boot loader an installed system put on its EFI partition."""
    for want in LOADERS:
        for path in _programs(root):
            if path.lower().endswith("/" + want) and not path.lower().startswith("efi/boot/"):
                return path
    return BOOTMGR if root.size(BOOTMGR) else None


def add_fallback(root: Root, loader: str) -> bool:
    """Copy the loader to the place every firmware tries when it has no entry."""
    if any(root.exists(f"EFI/BOOT/{n}") for n in ("BOOTX64.EFI", "BOOTIA32.EFI")):
        return False
    source = os.path.dirname(root.resolve(loader))
    target = root.resolve("EFI/BOOT") or os.path.join(root.resolve("EFI"), "BOOT")
    os.makedirs(target, exist_ok=True)
    # shim starts GRUB from its own folder, so that one has to come along.
    for name in os.listdir(source) if "shim" in loader.lower() else ():
        if re.fullmatch(r"(grub|mm)x64\.efi", name, re.I):
            shutil.copyfile(f"{source}/{name}", f"{target}/{name}")
    shutil.copyfile(root.resolve(loader), f"{target}/BOOTX64.EFI")
    return True


@playbook("uefi.entry.create", "Tell the firmware what to start", 1, boot_chain=True)
def create_entry(ctx, f):
    d = ctx.disk(f.disk)
    esps = [v for v in ctx.storage.esps() if v.disk is d and v.fs.type == "vfat"]
    for v in esps:
        with ctx.mounted(v) as root:
            loader = find_loader(root)
            if not loader:
                continue
            if add_fallback(root, loader):
                ctx.did(f"The boot loader was also copied to {v.name}:/EFI/BOOT, where every firmware looks.")
            label = "Windows Boot Manager" if "microsoft" in loader.lower() else \
                next((s.name for s in ctx.scan.systems if s.kind == "linux" and s.disk and s.disk.name == d.name), "Linux")
            ctx.firmware.append(("create", d.name, str(v.part.number), label.split(" GNU")[0], "\\" + loader.replace("/", "\\")))
            return f"The firmware gets a boot entry for {label}."
    raise Cannot("No boot loader was found that the entry could point to.")


@playbook("uefi.entry.fix", "Remove a boot entry that leads nowhere", 1)
def fix_entry(ctx, f):
    m = re.match(r"Boot([0-9A-F]{4}) ", f.target)
    if not m:
        raise Cannot("The entry's number is unknown.")
    ctx.firmware_only = True
    ctx.firmware.append(("delete", m.group(1)))
    return f"The entry {f.target} is removed from the firmware's list."


def _start_next(disk: str, part: str, partuuid: str) -> List[str]:
    """Windows' boot manager on this partition comes next, once. After that the stick comes first, until undo puts the old
    order back. Returns problems."""
    from revive.checks.boot import ENTRY

    def ask(*argv: str) -> str:
        r = subprocess.run(["efibootmgr", *argv], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        if r.returncode:
            raise OSError((r.stderr or r.stdout).strip()[:200])
        return r.stdout

    def entry(text: str) -> str:
        return next((m.group(1) for m in ENTRY.finditer(text) if m.group(5).lower() == partuuid
                     and m.group(6).lower().replace("\\", "/").strip("/") == BOOTMGR.lower()), "")
    try:
        now = ask("-v")
        number = entry(now)
        if not number:
            ask("-q", "-c", "-d", f"/dev/{disk}", "-p", part, "-L", "Windows Boot Manager", "-l", "\\" + BOOTMGR.replace("/", "\\"))
            now = ask("-v")
            number = entry(now)
        if not number:
            return ["there is no entry for Windows"]
        ask("-q", "-n", number)
    except OSError as exc:
        return [str(exc)]
    me, order = (re.search(rf"^{k}: (\S+)", now, re.M) for k in ("BootCurrent", "BootOrder"))
    if me and order:
        rest = [n for n in order.group(1).split(",") if n != me.group(1)]
        try:
            ask("-q", "-o", ",".join([me.group(1)] + rest))
        except OSError:
            pass                                   # then the PC starts Windows afterwards, not the stick
    return []


def change_entries(actions: List[Tuple[str, ...]]) -> str:
    """Runs after the disks were written. Returns a problem, or ""."""
    problems = []
    for action in actions:
        if action[0] == "start":
            problems += _start_next(*action[1:])
            continue
        if action[0] == "create":
            _, disk, part, label, loader = action
            cmd = ["efibootmgr", "-q", "-c", "-d", f"/dev/{disk}", "-p", part, "-L", label, "-l", loader]
        else:
            cmd = ["efibootmgr", "-q", "-B", "-b", action[1]]
        r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        if r.returncode:
            problems.append((r.stderr or r.stdout).strip()[:200])
    return "The firmware didn't accept the boot entry: " + "; ".join(problems) if problems else ""
