"""Hardware health: disks, memory, processor, heat, clock, battery."""
from __future__ import annotations

import datetime
import glob
import json
import os
import re
import subprocess
import time

from revive.storage import _sys, human

BUILD_FILE = "/etc/systemrevive-build"


def _int(text: str) -> int:
    try:
        return int(text)
    except ValueError:
        return 0


def check(scan) -> None:
    if not scan.live:
        return
    _memory(scan)
    _heat(scan)
    _clock(scan)
    _battery(scan)


def _memory(scan) -> None:
    for kind, cause_severity in (("ue_count", "critical"), ("ce_count", "warning")):
        for path in glob.glob(f"/sys/devices/system/edac/mc/mc*/{kind}"):
            n = _int(_sys(path))
            if n:
                word = "uncorrectable" if kind == "ue_count" else "corrected"
                scan.add("hw.ram.errors", "Memory", f"{n} {word} memory errors since start.",
                         [(path, str(n))], 0.95, severity=cause_severity)


def _heat(scan) -> None:
    for path in glob.glob("/sys/class/hwmon/hwmon*/temp*_input"):
        now, crit = _int(_sys(path)) / 1000, _int(_sys(path.replace("_input", "_crit"))) / 1000
        if 40 < crit < 130 and crit <= now < 150:
            name = _sys(path.replace("_input", "_label")) or _sys(os.path.join(os.path.dirname(path), "name"))
            scan.add("hw.thermal", name or "Temperature sensor", f"{now:.0f} °C, limit {crit:.0f} °C.",
                     [(path, f"{now} >= {crit}")])


def _clock(scan) -> None:
    built = _int(_sys(BUILD_FILE))
    # The raw hardware clock: systemd moves the system clock forward by itself.
    rtc = _sys("/sys/class/rtc/rtc0/since_epoch")
    if built and rtc and _int(rtc) < built - 2 * 86400:
        shown = datetime.datetime.fromtimestamp(_int(rtc), datetime.timezone.utc).strftime("%Y-%m-%d %H:%M")
        scan.add("hw.clock_reset", "Hardware clock", f"The clock says {shown}.",
                 [("/sys/class/rtc/rtc0", f"{shown} UTC, but SystemRevive was built later")])


def _battery(scan) -> None:
    for d in glob.glob("/sys/class/power_supply/*"):
        if _sys(f"{d}/type") != "Battery" or _sys(f"{d}/scope") == "Device":
            continue
        for unit in ("energy", "charge"):
            full, design = _int(_sys(f"{d}/{unit}_full")), _int(_sys(f"{d}/{unit}_full_design"))
            if design and full and full / design < 0.5:
                scan.add("hw.battery_worn", "Battery", f"It holds {100 * full // design}% of its original charge.",
                         [(d, f"{unit}_full {full} of {design}")])


# --- disks -----------------------------------------------------------------------

def check_disks(scan) -> None:
    if not scan.storage.disks:
        scan.add("hw.disk.none", "Internal disks", "None found.", [("/sys/block", "no disk besides SystemRevive's own")])
        return
    for d in scan.storage.disks:
        if scan.live and d.bus not in ("image", "virtio_blk", "virtio_scsi", "hv_storvsc"):
            r = scan.runner.run("smartctl", "-a", "-j", d.dev, timeout=30)
            try:
                judge_smart(scan, d, json.loads(r.out))
            except ValueError:
                pass
        _sample(scan, d)


def judge_smart(scan, d, s: dict) -> None:
    """Rules on smartctl's JSON; split out so recorded reports can test it."""
    attrs = {a["id"]: a for a in s.get("ata_smart_attributes", {}).get("table", [])}
    raw = {i: a.get("raw", {}).get("value", 0) for i, a in attrs.items()}
    nvme = s.get("nvme_smart_health_information_log", {})
    d.smart = {k: v for k, v in {
        "passed": s.get("smart_status", {}).get("passed"),
        "hours": s.get("power_on_time", {}).get("hours"),
        "temperature": s.get("temperature", {}).get("current"),
        "used_percent": nvme.get("percentage_used"),
    }.items() if v is not None}
    name = f"{d.name} ({d.model or 'disk'}, {human(d.size)})"

    proof = []
    if d.smart.get("passed") is False:
        proof.append(("SMART", "overall health: FAILED"))
    # Raw values of 197/198/187 are plain counts on nearly all drives; 5 needs more care.
    for i, text, limit in ((197, "sectors waiting to be replaced", 0), (198, "unreadable sectors", 0),
                           (5, "sectors already replaced", 50), (187, "uncorrectable errors", 5)):
        if limit < raw.get(i, 0) < 1 << 32:
            proof.append((f"SMART attribute {i}", f"{raw[i]} {text}"))
    if nvme.get("critical_warning", 0) & 0x0D:       # spare low, unreliable, read-only
        proof.append(("NVMe health", f"critical warning {nvme['critical_warning']:#04x}"))
    if nvme.get("media_errors", 0) > 0:
        proof.append(("NVMe health", f"{nvme['media_errors']} data errors"))
    if proof:
        certain = d.smart.get("passed") is False or len(proof) > 1 or raw.get(197, 0) > 0
        scan.add("hw.disk.failing", name, "; ".join(t for _, t in proof) + ".", proof,
                 0.95 if certain else 0.7, severity="critical" if certain else "warning", disk=d)
    crc = raw.get(199, 0)
    if 10 < crc < 1 << 32:
        scan.add("hw.disk.cable", name, f"{crc} transfer errors counted.", [("SMART attribute 199", str(crc))],
                 0.7, disk=d)
    if nvme.get("percentage_used", 0) >= 100:
        scan.add("hw.disk.worn", name, f"{nvme['percentage_used']}% of the rated life is used.",
                 [("NVMe health", f"percentage_used {nvme['percentage_used']}")], disk=d)


def _sample(scan, d) -> None:
    """Read a little data from 48 places spread over the disk."""
    bad, start = [], time.monotonic()
    try:
        fd = os.open(d.dev, os.O_RDONLY)
    except OSError:
        return
    try:
        for i in range(48):
            off = (d.size - 65536) * i // 47 // 4096 * 4096
            try:
                os.pread(fd, 65536, max(off, 0))
            except OSError:
                bad.append(off)
            if time.monotonic() - start > 15:
                break
    finally:
        os.close(fd)
    if bad:
        _read_error(scan, d, f"{len(bad)} of 48 test reads failed", "test reads", bad[:5])


def _read_error(scan, d, text: str, source: str, where) -> None:
    scan.add("hw.disk.read_errors", f"{d.name} ({d.model or 'disk'}, {human(d.size)})", text + ".",
             [(source, f"{text}: {where}")], 0.95, disk=d)


def check_kernel_log(scan) -> None:
    """Last step: reading the disks above made the kernel log any errors."""
    if not scan.live:
        return
    log = scan.runner.run("dmesg", "-k").out
    names = {d.name: d for d in scan.storage.disks}
    hits: dict = {}
    for m in re.finditer(r"(?:I/O error|critical medium error), dev (\w+), sector (\d+) op 0x0", log):
        if m.group(1) in names:
            hits.setdefault(m.group(1), []).append(m.group(2))
    for name, sectors in hits.items():
        _read_error(scan, names[name], f"The kernel logged {len(sectors)} read errors", "kernel log", sectors[:5])
    mce = [l for l in log.splitlines() if re.search(r"\[Hardware Error\]|Machine check events logged", l)
           and "Corrected error" not in l]
    if mce:
        scan.add("hw.cpu.machine_check", "Processor", "The processor logged a hardware error.",
                 [("kernel log", "\n".join(mce[:4]))], 0.8)


def stress(minutes: int) -> int:
    """Memory and processor test. Memory in use by this system isn't covered."""
    with open("/proc/meminfo") as f:
        free = next(int(l.split()[1]) for l in f if l.startswith("MemAvailable")) // 1024
    size, cpus, failed = max(free * 7 // 10, 64), os.cpu_count() or 1, []
    print(f"Processor test: {cpus} threads, {max(minutes // 3, 1)} min", flush=True)
    r = subprocess.run(["stress-ng", "--cpu", str(cpus), "--cpu-method", "all", "--verify", "--temp-path", "/tmp",
                        "--timeout", f"{max(minutes // 3, 1)}m"])
    if r.returncode:
        failed.append("The processor made calculation errors or the test crashed.")
    print(f"\nMemory test: {size} MB, one full pass, stopped after {minutes} min", flush=True)
    done = True
    try:
        r = subprocess.run(["memtester", f"{size}M", "1"], timeout=minutes * 60)
        if r.returncode & 6:                 # 2: stuck address, 4: other test
            failed.append("The memory has errors. Test one module at a time and replace the bad one.")
        elif r.returncode:
            done = False
    except subprocess.TimeoutExpired:
        done = False
    print("\n" + ("\n".join(failed) if failed else "No errors found." if done else
                  "No errors found, but the memory pass didn't finish. Use --minutes to allow more time."))
    return 1 if failed else 0
