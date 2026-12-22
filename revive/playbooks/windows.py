"""Windows registry repairs. Boot files and the boot configuration (BCD) need
Windows' own tools and follow in Phase 4."""
from __future__ import annotations

import os
import re
import struct
from typing import Dict

from revive.checks.windows import SYS32, Hive
from revive.repair import Cannot, Context, playbook

CONFIG = f"{SYS32}/config"


def _changed_by_logs(head: bytes) -> bool:
    """Two counters in the header differ while changes wait in the log files."""
    first, second = struct.unpack_from("<II", head, 4)
    return first != second


def _replace(ctx: Context, root, rel: str, data: bytes) -> None:
    """New contents for an existing file; its permissions stay."""
    ctx.keep(rel, root.read(rel, 256 << 20))
    with open(root.resolve(rel), "r+b") as f:
        f.write(data)
        f.truncate()
        f.flush()
        os.fsync(f.fileno())


@playbook("win.driver.enable", "Turn a needed Windows driver back on", 2)
def enable_driver(ctx, f):
    import hivex
    names = sorted({m for source, _ in f.evidence for m in re.findall(r"Services\\([\w-]+)", source)})
    rel = f"{CONFIG}/SYSTEM"
    done = []
    with ctx.mounted(ctx.volume(f.volume)) as root:
        head = root.read(rel, 512) or b""
        if len(head) < 512 or _changed_by_logs(head):
            raise Cannot("The registry has unfinished changes, which only Windows itself can complete.")
        copy = os.path.join(ctx.tmp, "SYSTEM")
        with open(copy, "wb") as out:
            out.write(root.read(rel, 512 << 20))
        view = Hive(copy)
        current = view.get(view.node("Select"), "Current") or 1
        h = hivex.Hivex(copy, write=True)
        services = h.root()
        for key in (f"ControlSet{current:03d}", "Services"):
            services = h.node_get_child(services, key)
        nodes: Dict[str, int] = {h.node_name(c).lower(): c for c in h.node_children(services)}
        for name in names:
            node = nodes.get(name.lower())
            if not node:
                raise Cannot(f"The driver {name} isn't registered at all; Windows has to install it again.")
            was = view.get(node, "Start")
            h.node_set_value(node, {"key": "Start", "t": 4, "value": struct.pack("<I", 0)})
            override = h.node_get_child(node, "StartOverride")
            if override:
                h.node_delete_child(override)
            done.append(f"The driver {name} is loaded at startup again (Start was {was}{', with an override' if override else ''}).")
        h.commit(None)
        with open(copy, "rb") as new:
            data = new.read()
        _replace(ctx, root, rel, data)
    for text in done:
        ctx.did(text)


@playbook("win.registry.restore", "Restore a registry file from Windows' own backup", 2, reveals=("win.",))
def restore_registry(ctx, f):
    names = sorted({m for s, _ in f.evidence for m in re.findall(r"config\\(\w+)", s)} or {"SYSTEM"})
    with ctx.mounted(ctx.volume(f.volume)) as root:
        for name in names:
            backup = f"{CONFIG}/RegBack/{name}"
            problem = ctx.hive(root, backup)[1]
            if problem:
                raise Cannot(f"Windows has no usable backup of {name}. (Since 2018 it only makes one if told to.)")
            data = root.read(backup, 512 << 20)
            rel = f"{CONFIG}/{name}"
            if root.exists(rel):
                _replace(ctx, root, rel, data)
            else:
                path = os.path.join(root.resolve(CONFIG), name)
                with open(path, "wb") as out:
                    out.write(data)
            for ending in (".LOG1", ".LOG2", ".LOG"):       # they belong to the damaged file
                log = root.resolve(rel + ending)
                if log:
                    os.replace(log, log + ".old")
            ctx.did(f"{name} was replaced with the backup copy. Settings changed since that backup are lost.")
