"""Repairs inside the Windows drive: registry and program files. How Windows starts is in winboot.py."""
from __future__ import annotations

import os
import re
import struct
from typing import Dict, List, Tuple

from revive import winfiles, winmedia, winstore
from revive.checks.windows import SYS32, Hive, hivex_open
from revive.repair import PRESS_W, Cannot, Context, playbook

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
        h = hivex_open(copy, write=True)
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


# --- program files -------------------------------------------------------------------

def _spare(store: winstore.Store, root, rel: str):
    """(the store's own copy or None, contents) of an undamaged spare for `rel`."""
    kinds = {s.component if not (m := winstore.COMPONENT.match(s.component)) else m.group(2).lower() for s in store.spares(rel)}
    good = list(store.good(rel))
    if len(kinds) > 1 and len({d for _, d in good}) > 1:
        # Different files share this name. The damaged one may still be tied to its place in the store.
        good = [(s, d) for s, d in good if not s.packed and winstore.same_file(root, s.path, rel)]
    return good[0] if good else (None, b"")


def restore_file(root, store: winstore.Store, rel: str) -> str:
    """Bring back one program file. Returns "" or why it isn't possible."""
    spare, data = _spare(store, root, rel)
    if not spare:
        return NO_SPARE
    path = root.resolve(rel)
    if path:                                    # new contents, same file: permissions and links stay
        target = path
    else:
        folder, name = rel.rsplit("/", 1)
        parent = root.resolve(folder)
        if not parent:
            return "its folder is gone"
        target = os.path.join(parent, name)
        plain = [s for s in store.spares(rel) if not s.packed and s.version == spare.version and s.component == spare.component]
        if plain:                               # the way Windows itself does it: a second name for the store's file
            source = root.resolve(plain[0].path)
            os.link(source, target)
            if not winfiles.damage(root.read(rel, winfiles.MAX_FILE) or b""):
                return ""
    _write(target, data)
    return ""


def _write(path: str, data: bytes) -> None:
    with open(path, "r+b" if os.path.lexists(path) else "wb") as f:
        f.write(data)
        f.truncate()
        f.flush()
        os.fsync(f.fileno())


NO_SPARE = "Windows has no undamaged spare copy"
OLD_VERSION = "the installation medium doesn't have the version that this PC needs"


class Media:
    """Files from the user's Windows installation media, for one Windows."""

    def __init__(self, media, root, store: winstore.Store, edition: str):
        self.media, self.root, self.store, self.edition = media, root, store, edition
        self.known = winmedia.Catalogues(root)
        self.used: Dict[str, int] = {}

    def fetch(self, wanted: Dict[str, set]) -> Tuple[Dict[str, bytes], Dict[str, str]]:
        """{component/file: checksums, if known} -> (contents by path, why not by path). Only exactly what this Windows expects."""
        found, why = {}, {}
        for m in self.media:
            left = {p.lower(): (p, sums) for p, sums in wanted.items() if p not in found}
            for low, data in m.fetch(m.choose(self.edition), [p for p, _ in left.values()]).items():
                path, sums = left[low]
                if winmedia.genuine(data, sums, self.known):
                    found[path] = data
                    self.used[m.name] = self.used.get(m.name, 0) + 1
                    why.pop(path, None)
                else:
                    why[path] = f"the copy in {m.name} isn't the file that this Windows knows"
        return found, {p: why.get(p) or self.missing(p) for p in wanted if p not in found}

    def missing(self, path: str) -> str:
        if not self.media:
            return NO_SPARE
        return f"{OLD_VERSION} ({winstore.COMPONENT.match(path).group(4)})"

    def names(self) -> str:
        return " and ".join(f"{m.name} (build {m.about()['build']})" for m in self.media)

    def restore(self, rel: str) -> str:
        """Bring back one program file. Returns "" or why it isn't possible."""
        if not self.media:
            return NO_SPARE
        name = rel.rsplit("/", 1)[-1]
        home, some = self.store.home(rel)
        if not some:                            # gone from the store too: which of this PC's components had it?
            small, here = "/syswow64/" in rel.lower(), {d.lower(): d for d in self.store.folders}
            some = {here[d.lower()] for m in self.media for d in m.holders(m.choose(self.edition), name) if d.lower() in here
                    and d.lower().startswith(("wow64_", "x86_") if small else ("amd64_", "arm64_"))}
            home = winstore.newest(sorted(some))
        if not home:
            return "it isn't clear which of several files with this name it was" if some else OLD_VERSION
        path = f"{home}/{name}"
        data, why = self.fetch({path: set()})
        if path not in data:
            return why[path]
        put_back(self.root, path, data[path])
        target, source = self.root.resolve(rel), self.root.resolve(f"{winstore.STORE}/{path}")
        if not target:                          # the way Windows itself does it: a second name for the store's file
            parent = self.root.resolve(rel.rsplit("/", 1)[0])
            if not parent:
                return "its folder is gone"
            os.link(source, os.path.join(parent, name))
        elif not os.path.samefile(target, source):
            _write(target, data[path])
        return ""


def put_back(root, path: str, data: bytes) -> None:
    """Write a file of Windows' store (component/file)."""
    target = root.resolve(f"{winstore.STORE}/{path}")
    if not target:
        folder, name = f"{winstore.STORE}/{path}".rsplit("/", 1)
        parent = root.resolve(folder)
        if not parent:
            raise Cannot("A folder of Windows' store is gone.")
        target = os.path.join(parent, name)
    _write(target, data)


def _reasons(ctx: Context, f, failed, media: Media) -> str:
    """Why files couldn't be replaced, and what the user can do about it."""
    names: Dict[str, List[str]] = {}
    for name, why in failed:
        names.setdefault(why, []).append(name)
    text = "; ".join(f"{', '.join(n[:4])}{f' and {len(n) - 4} more' if len(n) > 4 else ''}: {why}" for why, n in list(names.items())[:3]) + "."
    if any(why == NO_SPARE for why in names):
        return f"{text} {winmedia.HOW}"
    if any(why.startswith(OLD_VERSION) for why in names):
        s = next((s for s in ctx.scan.systems if s.volume.name == f.volume), None)
        build = ".".join(str(s.facts[k]) for k in ("build", "update") if s.facts.get(k)) if s else ""
        return f"{text} It's {media.names()}. This PC has {s.name if s else 'another Windows'}" + (f", build {build}" if build else "") + \
            ". Microsoft's newest ISO of that version is the most likely to help."
    return text


def _edition(ctx: Context, f) -> str:
    return next((str(s.facts.get("edition") or "") for s in ctx.scan.systems if s.volume.name == f.volume), "")


def _names(f) -> list:
    """Files a finding is about, as paths on the Windows drive."""
    return [p for p in f.about if p.lower().startswith("windows/")]


@playbook("win.sfc", "Bring back Windows' program files", 2, reveals=("win.",))
def restore_files(ctx, f):
    files, loaders = _names(f), ("winload.efi", "winload.exe")
    if not files:
        raise Cannot("It isn't known which files are affected.")
    if f.id == "win.loader.missing" and files[0].rsplit("/", 1)[-1].lower() not in loaders:
        # The boot configuration names something Windows never had.
        s = next((s for s in ctx.scan.systems if s.volume.name == f.volume), None)
        right = f"{SYS32}/{loaders[0] if s and s.needs_uefi else loaders[1]}"
        from revive.playbooks.winboot import correct_loader
        if correct_loader(ctx, f, "\\" + right.replace("/", "\\").replace("System32", "system32")):
            return None
        raise Cannot("The boot configuration names a program that isn't part of Windows.")
    done, failed = [], []
    with winmedia.for_repair(ctx, f.volume) as found, ctx.mounted(ctx.volume(f.volume)) as root:
        store = winstore.Store(root)
        media, own = Media(found, root, store, _edition(ctx, f)), 0
        for rel in files:
            try:
                why = restore_file(root, store, rel)
                own += not why
                if why == NO_SPARE:
                    why = media.restore(rel)
            except winmedia.Unusable as exc:
                why = f"the installation medium can't be read ({exc})"
            except OSError as exc:
                why = f"it can't be written ({exc.strerror})"
            (failed if why else done).append((rel.rsplit("/", 1)[-1], why))
    if failed:
        text = _reasons(ctx, f, failed, media)
        if not done or f.severity == "critical":
            raise Cannot(f"Not every file can be brought back. {text}")
        ctx.step.warnings.append(f"Still damaged: {text}")
    where = (["Windows' own store"] if own else []) + sorted(media.used)
    return f"{len(done)} file{'s' if len(done) > 1 else ''} came back from {' and '.join(where)}: {', '.join(n for n, _ in done[:6])}" \
        + (" and others." if len(done) > 6 else ".")


@playbook("win.store.restore", "Repair Windows' own store of its files from an installation medium", 2, reveals=("win.",))
def restore_store(ctx, f):
    volume = ctx.volume(f.volume)
    lost = ctx.scan.lost_in_store.get(f.volume) or {}
    if not lost:
        raise Cannot("The log doesn't say which files are affected. " + PRESS_W)
    with winmedia.for_repair(ctx, f.volume) as found, ctx.mounted(volume) as root:
        media = Media(found, root, winstore.Store(root), _edition(ctx, f))
        try:
            data, why = media.fetch(lost)
        except winmedia.Unusable as exc:
            raise Cannot(f"The installation medium can't be read: {exc}") from exc
        for path, contents in data.items():
            put_back(root, path, contents)
    text = _reasons(ctx, f, [(p.rsplit("/", 1)[-1], w) for p, w in why.items()], media) if why else ""
    if not data:
        raise Cannot(f"The damaged files can't be replaced. {text}")
    if why:
        ctx.step.warnings.append(f"Still damaged: {text}")
    names = [p.rsplit("/", 1)[-1] for p in data]
    ctx.did(f"{len(names)} file{'s' if len(names) > 1 else ''} came back from {' and '.join(sorted(media.used))}: {', '.join(names[:6])}"
            + (" and others." if len(names) > 6 else "."))
    return "Windows can now repair the rest by itself: press W afterwards, or run \"sfc /scannow\" in Windows."
