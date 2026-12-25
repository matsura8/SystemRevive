"""Windows beyond starting up: damaged files, wrong registry settings, event logs, crashes and signs of malware.

Everything here only reports. Each rule was tried on a healthy, heavily used Windows 11 so that it
stays quiet there.
"""
from __future__ import annotations

import os
import re
import struct
import time
from collections import Counter
from typing import Dict, List, Optional, Tuple

from revive import eventlog, minidump, winfiles, winstore
from revive.causes import STOP_CODES

SYS32 = "Windows/System32"
QUICK_SECONDS = 15                     # for program files, in the diagnosis that runs by itself
DAY = 86400


# --- paths in the registry ---------------------------------------------------------

def local_path(text: str) -> str:
    """'\\SystemRoot\\System32\\drivers\\x.sys' -> 'Windows/System32/drivers/x.sys'; "" if it's not on Windows' drive."""
    t = text.strip().strip('"').replace("/", "\\")
    t = re.sub(r"^\\\?\?\\", "", t)
    t = re.sub(r"^(?:\\?SystemRoot|%SystemRoot%|%windir%)\\", r"Windows\\", t, flags=re.I)
    t = re.sub(r"^%SystemDrive%\\", "", t, flags=re.I)
    t = re.sub(r"^%ProgramFiles%\\", r"Program Files\\", t, flags=re.I)
    t = re.sub(r"^%ProgramData%\\", r"ProgramData\\", t, flags=re.I)
    if re.match(r"^system32\\", t, re.I):
        t = "Windows\\" + t
    m = re.match(r"^([A-Za-z]):\\(.*)$", t)
    if m:
        t = m.group(2) if m.group(1).upper() == "C" else ""
    elif t.startswith("\\") or "%" in t:
        return ""
    return t.replace("\\", "/")


def program_of(command: str) -> str:
    """The program in a command line, without its arguments."""
    c = command.strip()
    if c.startswith('"'):
        return c[1:].split('"')[0]
    m = re.match(r"^(.*?\.(?:exe|com|bat|cmd|scr|vbs|js|ps1|dll))(?=[\s,]|$)", c, re.I)
    return m.group(1) if m else c.split(" ")[0]


# --- registry files ----------------------------------------------------------------

def hive_damage(path: str, seconds: float = 6) -> str:
    """Walks through all blocks and cells of a registry file. "" = nothing wrong."""
    end = time.monotonic() + seconds
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        head = f.read(4096)
        if len(head) < 512 or head[:4] != b"regf":
            return "has no valid header" if size else "is empty"
        total, at = struct.unpack_from("<I", head, 40)[0], 0
        if 4096 + total > size:
            return "is cut short"
        while at < total:
            f.seek(4096 + at)
            top = f.read(32)
            if top[:4] != b"hbin" or struct.unpack_from("<I", top, 4)[0] != at:
                return f"has a damaged block at {4096 + at:#x}"
            length = struct.unpack_from("<I", top, 8)[0]
            if not length or length % 4096 or at + length > total:
                return f"has a damaged block at {4096 + at:#x}"
            if time.monotonic() < end:
                f.seek(4096 + at)
                block, cell = f.read(length), 32
                while cell < length:
                    n = abs(struct.unpack_from("<i", block, cell)[0])
                    if n < 8 or n % 8 or cell + n > length:
                        return f"has a damaged entry at {4096 + at + cell:#x}"
                    cell += n
            at += length
    return ""


def check_hives(scan, s) -> None:
    root, bad = s.root, []
    known = " ".join(t for f in scan.findings if f.id == "win.registry.damaged" and f.volume == s.volume.name for t, _ in f.evidence)
    for name in ("SYSTEM", "SOFTWARE", "SAM", "SECURITY", "DEFAULT"):
        rel = f"{SYS32}/config/{name}"
        if known.endswith("\\" + name) or f"\\{name} " in known + " ":
            continue
        path = root.resolve(rel)
        if not path:
            if name in ("SAM", "SECURITY"):
                bad.append((name, "is missing"))
            continue
        try:
            problem = hive_damage(path)
        except (OSError, struct.error) as exc:
            problem = f"can't be read ({type(exc).__name__})"
        if problem:
            bad.append((name, problem))
    if bad:
        scan.add("win.registry.partly_damaged", s.name, " ".join(f"The registry file {n} {p}." for n, p in bad),
                 [(f"\\Windows\\System32\\config\\{n}", p) for n, p in bad], 0.85, volume=s.volume,
                 severity="critical" if any(n != "DEFAULT" and p in ("is missing", "is empty", "has no valid header") for n, p in bad) else "")


# --- registry settings -------------------------------------------------------------

SERVICES = {"RpcSs": "critical", "DcomLaunch": "critical", "RpcEptMapper": "critical", "LSM": "critical", "BrokerInfrastructure": "",
            "ProfSvc": "", "PlugPlay": "", "Power": "", "EventLog": "", "SamSs": "", "nsi": "", "SystemEventsBroker": "",
            "CoreMessagingRegistrar": "", "UserManager": "", "gpsvc": "", "CryptSvc": "", "Winmgmt": ""}
FILTERS = {"{4d36e967-e325-11ce-bfc1-08002be10318}": ("disks", "critical"), "{71a27cdd-812a-11d0-bec7-08002be2092f}": ("drives", "critical"),
           "{4d36e96a-e325-11ce-bfc1-08002be10318}": ("disk controllers", "critical"),
           "{4d36e97b-e325-11ce-bfc1-08002be10318}": ("disk controllers", "critical"),
           "{4d36e96b-e325-11ce-bfc1-08002be10318}": ("keyboards", "warning"), "{4d36e96f-e325-11ce-bfc1-08002be10318}": ("mice", "warning"),
           "{4d36e965-e325-11ce-bfc1-08002be10318}": ("CD and DVD drives", "warning")}


# Windows can't open its own drive without these, though most of them aren't marked as essential.
ALWAYS_NEEDED = ("disk", "partmgr", "volmgr", "mountmgr", "volume", "pci", "acpi", "fltmgr")


def driver_file(hive, node, name: str) -> str:
    image = hive.get(node, "ImagePath")
    return local_path(image) if isinstance(image, str) and image else f"{SYS32}/drivers/{name}.sys"


def check_system_settings(scan, s, hive, control: int, services: int) -> None:
    root, v = s.root, s.volume
    names = {n.lower(): (n, node) for n, node in hive.children(services).items()}

    gone = []
    for name, node in names.values():
        start, kind = hive.get(node, "Start"), hive.get(node, "Type")
        if start not in (0, 1) or kind not in (1, 2):
            continue
        rel = driver_file(hive, node, name)
        if rel and not root.exists(rel):
            gone.append((name, rel, start == 0 and (hive.get(node, "ErrorControl") == 3 or name.lower() in ALWAYS_NEEDED)))
    if gone:
        # For the repair: a driver that removed software left behind must not stand in the way of an essential one.
        essential = [p for _, p, c in gone if c]
        scan.add("win.driver.file_missing", s.name, f"Missing: {', '.join(n for n, _, _ in gone[:6])}.",
                 [(f"SYSTEM registry, Services\\{n}", f"\\{p}".replace("/", "\\") + " doesn't exist" + (" (marked as essential)" if c else ""))
                  for n, p, c in gone[:6]], 0.85, severity="critical" if any(c for _, _, c in gone) else "",
                 volume=v).about += essential or [p for _, p, _ in gone]

    classes = {k.lower(): n for k, n in hive.children(hive.node(*control, "Class") or 0).items()} if hive.node(*control, "Class") else {}
    for guid, (what, severity) in FILTERS.items():
        for kind in ("UpperFilters", "LowerFilters"):
            for name in hive.get(classes.get(guid), kind) or []:
                known = names.get(str(name).lower())
                problem = "isn't in the list of drivers" if not known else \
                    "is turned off" if hive.get(known[1], "Start") == 4 else ""
                if known and not problem:
                    rel = driver_file(hive, known[1], known[0])
                    problem = "has no file" if rel and not root.exists(rel) else ""
                if problem:
                    scan.add("win.driver.filter_broken", f"{s.name}, {what}", f"The extra driver {name} for {what} {problem}.",
                             [(f"SYSTEM registry, Control\\Class\\{guid}", f"{kind}: {name}, which {problem}")], 0.85,
                             severity=severity, volume=v)

    off = [n for n in SERVICES if n.lower() in names and hive.get(names[n.lower()][1], "Start") == 4]
    if off:
        scan.add("win.service.disabled", s.name, f"Turned off: {', '.join(off)}.",
                 [(f"SYSTEM registry, Services\\{n}", "Start = 4 (never)") for n in off[:6]], 0.8,
                 severity="critical" if any(SERVICES[n] for n in off) else "", volume=v)

    windows = hive.get(hive.node(*control, "Session Manager", "SubSystems"), "Windows")
    if hive.node(*control, "Session Manager", "SubSystems") and "csrss.exe" not in str(windows or "").lower():
        scan.add("win.session.settings", s.name, "The entry for the core services (csrss.exe) is missing or wrong.",
                 [("SYSTEM registry, Session Manager\\SubSystems", f"Windows = {windows or 'not set'}")], 0.9, volume=v)

    setup = hive.node("Setup")
    if hive.get(setup, "SystemSetupInProgress") == 1 or hive.get(setup, "SetupType") in (1, 2, 4):
        scan.add("win.setup_unfinished", s.name, "",
                 [("SYSTEM registry, Setup", f"SystemSetupInProgress = {hive.get(setup, 'SystemSetupInProgress')}, "
                   f"SetupType = {hive.get(setup, 'SetupType')}, CmdLine = {hive.get(setup, 'CmdLine') or ''}")], 0.7, volume=v)


def check_software_settings(scan, s, hive) -> None:
    root, v = s.root, s.volume
    nt = ("Microsoft", "Windows NT", "CurrentVersion")
    logon = hive.node(*nt, "Winlogon")
    if logon:
        shell, user = hive.get(logon, "Shell"), hive.get(logon, "Userinit")
        problems = []
        programs = [p.strip() for p in str(user or "").split(",") if p.strip()]
        if user is not None and not any(os.path.basename(local_path(p) or p.replace("\\", "/")).lower() == "userinit.exe" for p in programs):
            problems.append(("Userinit", user, True))
        for p in programs:
            rel = local_path(p) if "\\" in p else f"{SYS32}/{p}"
            if rel and not root.exists(rel):
                problems.append(("Userinit", p + " (doesn't exist)", True))
            elif os.path.basename(rel).lower() != "userinit.exe":
                problems.append(("Userinit", p, False))
        if shell is not None and str(shell).strip().strip('"').lower() not in ("explorer.exe", "c:\\windows\\explorer.exe"):
            program = program_of(str(shell))
            rel = local_path(program) if "\\" in program else ""
            missing = not str(shell).strip() or bool(rel) and not root.exists(rel)
            problems.append(("Shell", str(shell) + (" (doesn't exist)" if missing else ""), missing))
        if problems:
            scan.add("win.signin.settings", s.name, "; ".join(f"{k}: {t}" for k, t, _ in problems) + ".",
                     [("SOFTWARE registry, Winlogon", f"{k} = {t}") for k, t, _ in problems], 0.8,
                     severity="critical" if any(c for _, _, c in problems) else "", volume=v)

    classes = hive.node("Classes")
    if classes:
        command = hive.get(hive.node("Classes", "exefile", "shell", "open", "command"), "")
        kind = hive.get(hive.node("Classes", ".exe"), "")
        if (command is not None and " ".join(str(command).split()) != '"%1" %*') or (kind is not None and str(kind).lower() != "exefile"):
            scan.add("win.exe_association", s.name, "", [("SOFTWARE registry, Classes", f".exe = {kind}; exefile opens with: {command}")],
                     0.9, volume=v)

    policy = hive.node("Policies", "Microsoft", "Windows Defender")
    realtime = hive.node("Policies", "Microsoft", "Windows Defender", "Real-Time Protection")
    if hive.get(policy, "DisableAntiSpyware") == 1 or hive.get(realtime, "DisableRealtimeMonitoring") == 1:
        scan.add("win.defender_off", s.name, "", [("SOFTWARE registry, Policies\\Microsoft\\Windows Defender", "turned off")], 0.8, volume=v)

    _check_profiles(scan, s, hive, hive.node(*nt, "ProfileList"))
    _check_autostart(scan, s, hive)


def _check_profiles(scan, s, hive, node) -> None:
    kids = hive.children(node) if node else {}
    for sid, key in kids.items():
        if not re.match(r"S-1-(?:5-21|12-1)-", sid):
            continue
        path = str(hive.get(key, "ProfileImagePath") or "")
        rel, problem = local_path(path), ""
        if sid.lower().endswith(".bak"):
            problem = "Windows set this profile aside and uses a temporary one"
        elif rel and s.root.exists(rel):
            try:
                file = s.root.resolve(rel + "/NTUSER.DAT")
                problem = "its settings file is missing" if not file else hive_damage(file, 2)
                if problem and file:
                    problem = f"its settings file {problem}"
            except (OSError, struct.error):
                problem = "its settings file can't be read"
        if problem:
            scan.add("win.profile.damaged", f"{s.name}, {path or sid}", f"{problem[0].upper()}{problem[1:]}.",
                     [("SOFTWARE registry, ProfileList", f"{sid}: {path}"), ("profile", problem)], 0.8, volume=s.volume)


# --- programs that start by themselves ---------------------------------------------

ODD_PLACE = re.compile(r"\\(?:temp|tmp)\\|\\\$recycle\.bin\\|\\users\\public\\|\\perflogs\\|\\windows\\(?:fonts|debug|tasks)\\|"
                       r"^[a-z]:\\programdata\\[^\\]+$|^[a-z]:\\users\\[^\\]+\\appdata\\(?:roaming|local)\\[^\\]+$", re.I)
ODD_COMMAND = re.compile(r"powershell[^|]*\s-(?:e|en|enc|enco\w*)\s+[a-z0-9+/=]{40}|mshta(?:\.exe)?\"?\s+(?:https?:|javascript:|vbscript:)|"
                         r"regsvr32[^|]*/i:https?:|(?:iwr|irm|downloadstring|invoke-webrequest)\b.*https?:|bitsadmin.*/transfer", re.I)
ODD_SCRIPT = re.compile(r"[wc]script(?:\.exe)?\"?\s.*\\appdata\\.*\.(?:vbs|js|jse|vbe|wsf)", re.I)
DOUBLE = re.compile(r"\.(?:pdf|docx?|xlsx?|jpe?g|png|txt)\.(?:exe|scr|com|bat|cmd|js|vbs)$", re.I)


def odd(command: str) -> str:
    """Why this start command is unusual, "" if it isn't."""
    program = os.path.expandvars(program_of(command)) if os.name != "nt" else program_of(command)
    program = re.sub(r"^%(?:temp|tmp)%", r"C:\\Temp\\x", program, flags=re.I)
    if ODD_PLACE.search(program):
        return "it starts from a temporary, shared or odd folder"
    if ODD_COMMAND.search(command) or ODD_SCRIPT.search(command):
        return "it runs a hidden command or a script"
    if DOUBLE.search(program):
        return "its name pretends to be a document"
    return ""


def _run_keys(hive, *prefix: str) -> List[Tuple[str, str]]:
    out = []
    for key in ("Run", "RunOnce"):
        for name, value in hive.values(hive.node(*prefix, "Microsoft", "Windows", "CurrentVersion", key)).items():
            if isinstance(value, str) and value:
                out.append((f"{key}: {name}", value))
    return out


def _check_autostart(scan, s, soft) -> None:
    root, found = s.root, _run_keys(soft) + _run_keys(soft, "WOW6432Node")
    options = soft.node("Microsoft", "Windows NT", "CurrentVersion", "Image File Execution Options")
    debuggers = []
    for name in ("sethc.exe", "utilman.exe", "osk.exe", "magnify.exe", "narrator.exe", "explorer.exe", "taskmgr.exe", "userinit.exe",
                 "winlogon.exe", "logonui.exe", "regedit.exe", "msmpeng.exe", "mpcmdrun.exe", "securityhealthservice.exe"):
        node = options and soft.h.node_get_child(options, name)
        value = soft.get(node, "Debugger") if node else None
        # Process Explorer puts itself in place of the Task Manager, which is fine.
        if value and not re.search(r"procexp|systeminformer|processhacker", str(value), re.I):
            debuggers.append((f"instead of {name}", str(value)))
    for user in root.list("Users"):
        path = root.resolve(f"Users/{user}/NTUSER.DAT")
        if not path or root.is_link(f"Users/{user}"):
            continue
        try:
            from revive.checks.windows import Hive
            hive = Hive(path)
            found += [(f"{user}, {n}", c) for n, c in _run_keys(hive, "Software")]
        except (RuntimeError, OSError):
            pass
        folder = f"Users/{user}/AppData/Roaming/Microsoft/Windows/Start Menu/Programs/Startup"
        found += [(f"{user}, startup folder", f"C:\\{folder}\\{n}".replace("/", "\\")) for n in root.list(folder)
                  if re.search(r"\.(?:exe|scr|com|bat|cmd|vbs|vbe|js|jse|wsf|hta|ps1)$", n, re.I)]
    found += _tasks(root)
    bad = [(n, c, why) for n, c in found if (why := odd(c) or (
        "scripts and programs aren't normally put straight into the startup folder" if n.endswith("startup folder") else ""))]
    bad += [(n, c, "it runs in place of a Windows program") for n, c in debuggers]
    if bad:
        scan.add("mal.autostart", s.name, "; ".join(f"{program_of(c)} ({why})" for _, c, why in bad[:4]) + ".",
                 [(n, c[:300]) for n, c, _ in bad[:8]], 0.5, volume=s.volume)


def _tasks(root, limit: int = 1500) -> List[Tuple[str, str]]:
    top = root.resolve(f"{SYS32}/Tasks")
    out: List[Tuple[str, str]] = []
    for folder, _, files in os.walk(top) if top else ():
        for name in files:
            limit -= 1
            if limit < 0:
                return out
            rel = os.path.relpath(os.path.join(folder, name), root.path).replace(os.sep, "/")
            text = root.text(rel, 1 << 18) or ""
            for m in re.finditer(r"<Command>([^<]*)</Command>(?:\s*<Arguments>([^<]*)</Arguments>)?", text):
                command, args = m.group(1).strip(), (m.group(2) or "").strip()
                out.append((f"scheduled task {name}", (f'"{command}" {args}' if " " in command and '"' not in command else f"{command} {args}").strip()))
    return out


GUARDED = re.compile(r"(?:^|\.)(?:windowsupdate\.com|update\.microsoft\.com|wdcp\.microsoft\.com|kaspersky\.\w+|avast\.com|avg\.com|"
                     r"bitdefender\.\w+|eset\.com|malwarebytes\.\w+|mcafee\.com|norton\.com|symantec\.com|sophos\.com|virustotal\.com|"
                     r"trendmicro\.com|avira\.com|f-secure\.com|clamav\.net)$", re.I)


def check_hosts(scan, s) -> None:
    text = s.root.text(f"{SYS32}/drivers/etc/hosts", 4 << 20) or ""
    hits = [" ".join(l.split()) for l in text.splitlines()
            if not l.lstrip().startswith("#") and any(GUARDED.search(h) for h in l.split("#")[0].split()[1:])]
    if hits:
        scan.add("mal.blocked_sites", s.name, f"{len(hits)} such address{'es' if len(hits) > 1 else ''}.",
                 [("hosts file", "\n".join(hits[:8]))], 0.7, volume=s.volume)


# --- program files -----------------------------------------------------------------

NEEDED = ("ntoskrnl.exe", "hal.dll", "ntdll.dll", "ci.dll", "kernel32.dll", "kernelbase.dll", "smss.exe", "csrss.exe", "csrsrv.dll",
          "wininit.exe", "winlogon.exe", "services.exe", "lsass.exe", "lsasrv.dll", "samsrv.dll", "win32k.sys", "win32kbase.sys",
          "win32kfull.sys", "win32u.dll", "user32.dll", "gdi32.dll", "gdi32full.dll", "advapi32.dll", "rpcrt4.dll", "sechost.dll",
          "msvcrt.dll", "ucrtbase.dll", "combase.dll", "svchost.exe", "winload.efi", "winload.exe", "winresume.efi", "bootvid.dll",
          "kdcom.dll", "pshed.dll", "userinit.exe", "logonui.exe", "dwm.exe", "crypt32.dll", "bcryptprimitives.dll")


def check_program_files(scan, s, start_drivers: List[str]) -> None:
    """The files needed for starting first, then as many of the others as time allows."""
    root = s.root
    first = [f"{SYS32}/{n}" for n in NEEDED if root.exists(f"{SYS32}/{n}")] + [d for d in start_drivers if root.exists(d)]
    needed = {p.lower() for p in first}
    rest = ["Windows/explorer.exe"] if root.exists("Windows/explorer.exe") else []
    for folder in (SYS32, f"{SYS32}/drivers", "Windows/SysWOW64"):
        rest += [f"{folder}/{n}" for n in root.list(folder) if n.lower().endswith((".dll", ".exe", ".sys", ".drv"))]
    todo = first + [r for r in dict.fromkeys(rest) if r.lower() not in needed]
    end = time.monotonic() + QUICK_SECONDS
    bad, checked, closed, shown = [], 0, 0, time.monotonic()
    for i, rel in enumerate(todo):
        if not scan.thorough and time.monotonic() > end:
            break
        if scan.thorough and time.monotonic() - shown > 5:
            shown = time.monotonic()
            scan.progress(f"Checking Windows' program files, {100 * i // len(todo)}%")
        size = root.size(rel)
        if size == 0 and scan.has("win.system_files.missing", volume=s.volume) and rel.lower() in needed:
            continue                          # already reported as empty
        if size is None or size > winfiles.MAX_FILE:
            closed += size is None
            continue
        data = root.read(rel, size + 1)       # asking for more than there is would cost a big buffer each time
        if data is None:                      # compressed by Windows in a way Linux can't read
            closed += 1
            continue
        checked += 1
        problem = "can't be read completely" if len(data) < size else winfiles.damage(data)
        if problem:
            bad.append((rel, problem))
    s.facts["program_files_checked"], s.facts["program_files"] = checked, len(todo)
    if bad:
        worst = [b for b in bad if b[0].lower() in needed]
        show = worst + [b for b in bad if b not in worst]
        name = lambda p: p.rsplit("/", 1)[-1]                                                # noqa: E731
        scan.add("win.system_files.damaged", s.name,
                 f"{len(bad)} damaged file{'s' if len(bad) > 1 else ''}: {', '.join(f'{name(p)} ({why})' for p, why in show[:5])}"
                 + (" and others." if len(bad) > 5 else "."),
                 [("\\" + p.replace("/", "\\"), why) for p, why in show[:12]], 0.9, volume=s.volume,
                 severity="critical" if worst else "").about += [p for p, _ in show]
    if checked + closed < len(todo):
        scan.notes.append(f"{checked} of {len(todo)} Windows program files were checked for damage, those needed for starting first. "
                          "Press C to check all of them.")
    elif closed:
        scan.notes.append(f"{closed} of {len(todo)} Windows program files couldn't be checked, because Windows stored them compressed.")


def check_again(scan, s) -> None:
    """On the trial copy: what's left of the damaged files found before."""
    for f in scan.inherited:
        if f.volume != s.volume.name:
            continue
        left = [p for p in f.about if winfiles.damage(s.root.read(p, winfiles.MAX_FILE) or b"")]
        if left == f.about:
            scan.findings.append(f)
        elif left:
            scan.add(f.id, f.target, f"{len(left)} damaged file{'s' if len(left) > 1 else ''} left: "
                     f"{', '.join(p.rsplit('/', 1)[-1] for p in left[:5])}.",
                     [("\\" + p.replace("/", "\\"), "still damaged") for p in left[:12]], f.confidence, volume=s.volume,
                     severity="critical" if any(p.lower().rsplit("/", 1)[-1] in NEEDED for p in left) else "warning").about += left


def check_store(scan, s) -> None:
    """Files that Windows' own tools couldn't repair, going by their logs: here, or on the stick after a hand-off. Are they still damaged?"""
    size = s.root.size("Windows/Logs/CBS/CBS.log") or 0
    text = (s.root.read("Windows/Logs/CBS/CBS.log", 8 << 20, max(0, size - (8 << 20))) or b"").decode("utf-8", "replace")
    named = winstore.lost_files(text)
    if s.volume.part and s.volume.disk:
        from revive.handoff import volume_id
        try:
            named.update(scan.reported.get(volume_id(s.volume)) or {})
        except ValueError:                               # a disk without an ID
            pass
    left = {p: sums for p, sums in named.items() if winstore.still_lost(s.root, p, sums)}
    if not left:
        return
    scan.lost_in_store[s.volume.name] = left
    names = list(dict.fromkeys(p.rsplit("/", 1)[-1] for p in left))
    f = scan.add("win.component_store.damaged", s.name, f"{len(left)} file{'s' if len(left) > 1 else ''}: {', '.join(names[:5])}"
                 + (" and others." if len(names) > 5 else "."), [("Log of Windows' own check", "\n".join(list(left)[:10]))], 0.9, volume=s.volume)
    f.about += [f"{winstore.STORE}/{p}" for p in left]


def check_servicing_log(scan, s) -> None:
    """What sfc and Windows' own servicing wrote down."""
    path = s.root.resolve("Windows/Logs/CBS/CBS.log")
    if not path:
        return
    size = s.root.size("Windows/Logs/CBS/CBS.log") or 0
    text = (s.root.read("Windows/Logs/CBS/CBS.log", 8 << 20, max(0, size - (8 << 20))) or b"").decode("utf-8", "replace")
    broken = re.findall(r"\[SR\] Cannot repair member file[^\"'\[]*(?:\[l:\d+[^\]]*\])?[\"']([^\"']+)[\"']", text)
    verified = text.rfind("[SR] Verify complete")
    if broken and text.rfind("[SR] Cannot repair member file") > verified - 200000:
        names = list(dict.fromkeys(broken))
        scan.add("win.system_files.damaged", s.name, f"Windows' own check couldn't repair {', '.join(names[:5])}.",
                 [("CBS.log (sfc)", "\n".join(names[:10]))], 0.75, volume=s.volume)
    lines = [l for l in text.splitlines() if re.search(r"CBS_E_STORE_CORRUPTION|ERROR_SXS_COMPONENT_STORE_CORRUPT|0x80073712|0x800f081f", l)
             and ", Error" in l]
    if lines and not winstore.lost_files(text):          # else check_store has looked at the files themselves
        scan.add("win.component_store.damaged", s.name, "", [("CBS.log", "\n".join(l[:220] for l in lines[-4:]))], 0.65, volume=s.volume)


# --- event logs --------------------------------------------------------------------

LOGS = f"{SYS32}/winevt/Logs"
DISK = {("disk", 7), ("disk", 11), ("disk", 51), ("disk", 52), ("disk", 153), ("disk", 154), ("disk", 157), ("ntfs", 55),
        ("microsoft-windows-ntfs", 55), ("storahci", 129), ("stornvme", 129), ("iastora", 129), ("iastorac", 129), ("iastorvd", 129)}
WHEA = {("microsoft-windows-whea-logger", n) for n in (1, 18, 20, 46, 47)}
STOPPED = {("eventlog", 6008), ("microsoft-windows-kernel-power", 41)}
STARTED = {("eventlog", 6005), ("microsoft-windows-kernel-general", 12)}
OTHER = {("microsoft-windows-wer-systemerrorreporting", 1001), ("microsoft-windows-windowsupdateclient", 19),
         ("microsoft-windows-windowsupdateclient", 20), ("microsoft-windows-kernel-general", 5), ("microsoft-windows-kernel-power", 86),
         ("service control manager", 7026)}
# Errors every PC logs. They'd only hide the ones that matter.
NOISE = re.compile(r"distributedcom|smartcard|scardsvr|dns-client|kerberos|netlogon|netbt|bthusb|bthmini|schannel|time-service|dhcp|"
                   r"tcpip|bowser|browser|printservice|terminalservices|hyper-v|wlan|b57|e1|rtl|netwtw|tpm|capi2|perflib|search|"
                   r"restartmanager|security-spp|appmodel|vss|group ?policy", re.I)
DESKTOP = ("explorer.exe", "winlogon.exe", "logonui.exe", "dwm.exe", "userinit.exe", "sihost.exe", "startmenuexperiencehost.exe",
           "shellexperiencehost.exe", "lsass.exe", "csrss.exe", "fontdrvhost.exe")


def _log(s, name: str) -> str:
    rel = f"{LOGS}/{name}.evtx"
    return s.root.resolve(rel) if s.root.size(rel) else ""


def _read(scan, s, name: str, want) -> List[eventlog.Event]:
    """Newest first. A damaged log must not stop the other checks."""
    path, end = _log(s, name), time.monotonic() + 15
    if not path:
        return []
    try:
        found = list(eventlog.events(path, want, lambda: time.monotonic() > end))
        s.facts.setdefault("event_logs", []).append(name)
        return found
    except Exception as exc:
        scan.notes.append(f"The Windows event log {name} couldn't be read completely ({type(exc).__name__}).")
        return []


def check_events(scan, s) -> None:
    v = s.volume
    wanted = DISK | WHEA | STOPPED | STARTED | OTHER
    system = _read(scan, s, "System", lambda p, i, l: (p.lower(), i) in wanted or l in (1, 2) and not NOISE.search(p))
    newest = max((e.time for e in system), default=0)

    def recent(events, days: int = 30):
        return [e for e in events if newest - e.time < days * DAY]

    def of(kinds):
        return recent(e for e in system if (e.provider.lower(), e.id) in kinds)

    def lines(events, n: int = 5) -> str:
        return "\n".join(e.text() for e in events[:n])

    disk, hardware = of(DISK), of(WHEA)
    if disk:
        scan.add("hw.windows_disk_errors", s.name, f"{len(disk)} disk errors in the last 30 days Windows ran.",
                 [("System event log", lines(disk))], 0.7, volume=v)
    if hardware:
        scan.add("hw.windows_hw_errors", s.name, f"{len(hardware)} hardware errors in the last 30 days Windows ran.",
                 [("System event log", lines(hardware))], 0.7, volume=v)
    hot = of({("microsoft-windows-kernel-power", 86)})
    if hot:
        scan.add("hw.thermal", s.name, f"Windows shut down {len(hot)} times because the PC was too hot.",
                 [("System event log", lines(hot))], 0.85, volume=v)

    # Kernel-Power 41 says whether the crash had a stop code, and whether the power button was held down.
    off = of({("microsoft-windows-kernel-power", 41)})
    plain = [e for e in off if e.data.get("BugcheckCode", "0") in ("0", "") and e.data.get("PowerButtonTimestamp", "0") in ("0", "")]
    if len(plain) >= 3:
        scan.add("win.unexpected_shutdowns", s.name, f"{len(plain)} times in the last 30 days Windows ran.",
                 [("System event log", lines(plain))], 0.6, volume=v)
    crashes = []
    for e in of({("microsoft-windows-wer-systemerrorreporting", 1001)}):
        m = re.search(r"0x([0-9a-f]{8})\b", " ".join(e.data.values()), re.I)
        if m:
            crashes.append((int(m.group(1), 16), e))
    s.facts["crash_events"] = [(code, e.time) for code, e in crashes]

    healed = of({("microsoft-windows-kernel-general", 5)})
    if healed:
        scan.add("win.registry.recovered", s.name, "", [("System event log", lines(healed))], 0.75, volume=v)
    _updates(scan, s, of({("microsoft-windows-windowsupdateclient", 19), ("microsoft-windows-windowsupdateclient", 20)}))

    _application(scan, s, newest)
    _defender(scan, s)

    starts = [e.time for e in system if (e.provider.lower(), e.id) in STARTED]
    since = max(starts, default=newest - DAY)
    if newest - since < 120 and len(starts) > 1:             # the last start itself broke off: include the one before
        since = sorted(starts)[-2]
    last = [e for e in system if e.time >= since and e.level in (1, 2) and not NOISE.search(e.provider)
            or e.time >= since and (e.provider.lower(), e.id) == ("service control manager", 7026)]
    seen, short = Counter((e.provider, e.id) for e in last), []
    for e in last:
        if seen.pop((e.provider, e.id), 0):
            short.append(e)
    if short:
        scan.add("win.last_errors", s.name, "", [("System event log, last time Windows ran", lines(short, 8))], 0.5, volume=v)


def _updates(scan, s, events: List[eventlog.Event]) -> None:
    done, failed = set(), {}
    for e in events:                                         # newest first
        title = e.data.get("updateTitle") or e.data.get("updateGuid") or ""
        if e.id == 19:
            done.add(title)
        elif title and title not in done:
            failed.setdefault(title, []).append(e)
    failed = {t: ev for t, ev in failed.items() if "defender" not in t.lower() and not re.match(r"9[A-Z0-9]{11}", t)}     # not Store apps
    if failed:
        code = lambda e: next((f"0x{int(x, 0) & 0xFFFFFFFF:08X}" for k, x in e.data.items()                             # noqa: E731
                               if k.lower() == "errorcode" and re.fullmatch(r"-?\d+|0x[0-9a-fA-F]+", x)), "no code")
        scan.add("win.update.failed", s.name, f"{len(failed)} update{'s' if len(failed) > 1 else ''} not installed.",
                 [("System event log", "\n".join(f"{t[:120]}: error {code(ev[0])}, {len(ev)} tries" for t, ev in list(failed.items())[:6]))],
                 0.7, volume=s.volume)


def _application(scan, s, newest: float) -> None:
    kinds = {("application error", 1000), ("microsoft-windows-wininit", 1001), ("microsoft-windows-user profiles service", 1511),
             ("microsoft-windows-user profiles service", 1515), ("microsoft-windows-user profiles service", 1508),
             ("microsoft-windows-user profiles service", 1502)}
    events = [e for e in _read(scan, s, "Application", lambda p, i, l: (p.lower(), i) in kinds) if newest - e.time < 30 * DAY]
    crashes: Dict[str, List[eventlog.Event]] = {}
    profiles = []
    for e in events:
        values = list(e.data.values())
        if e.id == 1000 and values:
            crashes.setdefault((e.data.get("AppName") or values[0]).lower(), []).append(e)
        elif e.id == 1001:
            m = re.search(r"(\d+)\s+KB in bad sectors", " ".join(values))
            if m and int(m.group(1)):
                scan.add("hw.windows_disk_errors", s.name, "Windows' disk check found unreadable places on the disk.",
                         [("Application event log (chkdsk)", m.group(0))], 0.8, volume=s.volume)
        elif "user profiles" in e.provider.lower():
            profiles.append(e)
    for app in DESKTOP:
        hits = crashes.get(app, [])
        if len(hits) >= 5:
            values = list(hits[0].data.values())
            module = hits[0].data.get("ModuleName") or (values[3] if len(values) > 3 else "")
            scan.add("win.app_crashing", s.name, f"{app} crashed {len(hits)} times" + (f", last in {module}" if module else "") + ".",
                     [("Application event log", "\n".join(e.text() for e in hits[:4]))], 0.6, volume=s.volume)
    if profiles:
        scan.add("win.profile.damaged", s.name, "Windows signed someone in with a temporary profile.",
                 [("Application event log", "\n".join(e.text() for e in profiles[:4]))], 0.65, volume=s.volume)


def _defender(scan, s) -> None:
    provider = "microsoft-windows-windows defender"
    events = _read(scan, s, "Microsoft-Windows-Windows Defender%4Operational",
                   lambda p, i, l: p.lower() == provider and i in (1116, 1117, 1118, 1119))
    newest = max((e.time for e in events), default=0)
    state: Dict[str, eventlog.Event] = {}
    for e in events:                                         # newest first: the last word on each detection
        if newest - e.time < 90 * DAY:
            state.setdefault(e.data.get("Detection ID") or str(e.record), e)
    left = [e for e in state.values() if e.id != 1117 or e.data.get("Error Code", "0x00000000") not in ("0x00000000", "0x0", "0")]
    if left:
        def show(e):
            return f"{time.strftime('%Y-%m-%d', time.gmtime(e.time))} {e.data.get('Threat Name', 'unknown')}: {e.data.get('Path', '')}"[:260]
        names = list(dict.fromkeys(e.data.get("Threat Name", "unknown") for e in left))
        scan.add("mal.seen_by_windows", s.name, f"Not shown as removed: {', '.join(names[:4])}.",
                 [("Defender event log", "\n".join(show(e) for e in left[:6]))], 0.7, volume=s.volume)


# --- crashes -----------------------------------------------------------------------

def check_crashes(scan, s) -> None:
    from revive.checks.windows import _mtime, bugcheck
    root = s.root
    files = [f"Windows/Minidump/{n}" for n in root.list("Windows/Minidump") if n.lower().endswith(".dmp")]
    files = [f for f in files + ["Windows/MEMORY.DMP"] if _mtime(root, f)]
    # "Recent" is measured against when Windows last ran, not against today.
    last_run = max([_mtime(root, f"{SYS32}/config/SYSTEM"), _mtime(root, f"{LOGS}/System.evtx")] + [_mtime(root, f) for f in files])
    found: Dict[int, List[Tuple[float, str]]] = {}
    blamed: Dict[str, List[Tuple[str, str, float]]] = {}
    for f in sorted(files, key=lambda f: -_mtime(root, f))[:20]:
        when, name = _mtime(root, f), f.rsplit("/", 1)[-1]
        if last_run - when > 30 * DAY:
            continue
        head = root.read(f, 4 << 20 if "/Minidump/" in f else 0x2000) or b""
        code = bugcheck(head)
        if code is None:
            continue
        day = time.strftime("%Y-%m-%d", time.gmtime(when))
        found.setdefault(code, []).append((when, f"{day} {name}"))
        dump = minidump.parse(head)
        driver, why, sure = dump.suspect() if dump else ("", "", 0)
        if driver:
            blamed.setdefault(driver.lower(), []).append((f"{day} {name}, stop code 0x{code:X}: {driver}, {why}", driver, sure))
    for code, when in s.facts.pop("crash_events", []):       # the log remembers crashes whose dump is gone
        if not any(abs(when - t) < 1800 for t, _ in found.get(code, [])):
            found.setdefault(code, []).append((when, time.strftime("%Y-%m-%d", time.gmtime(when)) + " System event log"))
    for code, seen in found.items():
        label, points_to = STOP_CODES.get(code, ("", ""))
        scan.add("win.bugcheck", f"{s.name}, stop code 0x{code:08X}",
                 f"{label or 'Unknown code'}, seen {len(seen)} time{'s' if len(seen) > 1 else ''}."
                 + (f" This usually points to {points_to}." if points_to else ""),
                 [("crash records", "\n".join(t for _, t in seen[:5]))], 0.8, volume=s.volume)
    for hits in sorted(blamed.values(), key=lambda h: -len(h))[:2]:
        driver = hits[0][1]
        path = f"{SYS32}/drivers/{driver}"
        maker = winfiles.maker(root.read(path, root.size(path) or 0) or b"") if root.exists(path) else ""
        scan.add("win.driver.crashing", f"{s.name}, {driver}",
                 f"{driver}{f' from {maker}' if maker else ''} is named in {len(hits)} crash record{'s' if len(hits) > 1 else ''}.",
                 [("crash records", "\n".join(t for t, _, _ in hits[:5]))], min(0.95, max(h[2] for h in hits) + 0.05 * (len(hits) - 1)),
                 volume=s.volume)


def check(scan, s, soft, system, control: Optional[Tuple[str, ...]], services: Optional[int]) -> None:
    """soft, system: the opened registry files, None if they can't be used."""
    drivers: List[str] = []

    def boot_drivers():
        for name, node in system.children(services).items():
            if system.get(node, "Start") == 0:
                drivers.append(driver_file(system, node, name))

    steps = [("registry files", lambda: check_hives(scan, s)), ("hosts file", lambda: check_hosts(scan, s)),
             ("event logs", lambda: check_events(scan, s)), ("crash records", lambda: check_crashes(scan, s)),
             ("servicing log", lambda: check_servicing_log(scan, s)), ("file store", lambda: check_store(scan, s))]
    if system and services:
        steps += [("startup drivers", boot_drivers), ("system settings", lambda: check_system_settings(scan, s, system, control, services))]
    if soft:
        steps.append(("program settings", lambda: check_software_settings(scan, s, soft)))
    if scan.storage.overlay:                                 # a repair touches only files known to be damaged
        steps.append(("program files", lambda: check_again(scan, s)))
    else:
        steps.append(("program files", lambda: check_program_files(scan, s, [d for d in drivers if d])))
    for what, step in steps:
        try:
            step()
        except Exception as exc:                             # one odd file must not hide the other results
            scan.notes.append(f"Windows' {what} couldn't be checked completely ({type(exc).__name__}: {str(exc)[:120]}).")
