#!/usr/bin/env python3
"""Makes training examples in exactly the form revive/ai.py asks its questions.

    generate.py OUT.jsonl [--count N] [--seed N] [--scans scans.jsonl]

Sources: stories.txt (hand-written), the knowledge base's on-screen texts, and real scans of
the broken test disks (harvest.py), whose fault is known because it was put there on purpose.
Nothing from tests/ai/ is used; check() makes sure of it.
"""
import argparse
import json
import os
import random
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from revive import ai, kb                                    # noqa: E402
from revive.causes import CAUSES                             # noqa: E402

U = ai.UNKNOWN
# Root cause -> what it leaves behind.
LEADS_TO = {
    "hw.disk.failing": ("fs.corrupt", "fs.superblock_damaged", "hw.windows_disk_errors", "win.system_files.missing", "hw.disk.read_errors",
                        "linux.initramfs.damaged", "win.registry.damaged", "linux.last_boot_failed"),
    "hw.disk.cable": ("hw.windows_disk_errors", "linux.last_boot_failed", "fs.dirty"),
    "hw.ram.errors": ("fs.corrupt", "win.bugcheck", "linux.initramfs.damaged", "win.registry.damaged"),
    "hw.thermal": ("fs.dirty", "win.bugcheck", "hw.cpu.machine_check"),
    "hw.clock_reset": ("fw.mode_mismatch",),
    "fs.full": ("linux.packages.unfinished", "linux.initramfs.damaged", "linux.kernel.damaged"),
    "disk.partition.lost": ("linux.grub.files_missing", "linux.fstab.missing_device", "linux.boot.wrong_root"),
    "disk.gpt.primary_damaged": ("uefi.no_boot_entry",),
    "uefi.esp.missing": ("win.bcd.missing", "win.bootmgr.missing", "uefi.stale_entry"),
    "uefi.esp.damaged": ("win.bcd.missing", "linux.bootloader.missing", "linux.last_boot_failed"),
    "linux.fstab.missing_device": ("linux.last_boot_failed",),
    "linux.fstab.invalid": ("linux.last_boot_failed",),
    "linux.packages.unfinished": ("linux.initramfs.missing", "linux.modules.missing"),
    "linux.modules.missing": ("linux.last_boot_failed",),
    "win.driver.boot_disabled": ("win.bugcheck", "win.startup_repair_failed"),
    "win.registry.damaged": ("win.startup_repair_failed", "fs.ntfs_dirty"),
    "win.update.pending": ("win.startup_repair_failed", "win.bugcheck"),
    "fs.corrupt": ("win.system_files.missing", "linux.last_boot_failed", "win.registry.damaged"),
}
SIDE = ("fs.dirty", "hw.battery_worn", "hw.disk.worn", "uefi.stale_entry", "win.hibernated", "fs.ntfs_dirty", "linux.fstab.missing_swap",
        "disk.gpt.backup_damaged")
OPEN = ("", "", "", "hi, ", "hello, please help. ", "it's my mum's pc. ", "not an expert, sorry. ", "urgent! ", "so ", "ok so ", "hallo, ")
END = ("", "", "", " what now?", " any idea?", " please help", " i need my files", " it worked fine before", " thanks", " no idea what to do")
SAYS = ("it says {}", "the screen shows {}", "i get {} when i switch it on", "message: {}", "{}", "there's something like \"{}\"", "after the logo: {}")
CHATTER = ("systemd[1]: Started Daily apt upgrade and clean activities.", "kernel: usb 1-3: New USB device found, idVendor=046d, idProduct=c31c",
           "kernel: ACPI: button: Power Button [PWRF]", "systemd[1]: Reached target Basic System.", "NetworkManager[702]: <info> manager: startup complete",
           "kernel: Bluetooth: hci0: Waiting for firmware download to complete", "kernel: input: AT Translated Set 2 keyboard as /devices/platform/i8042",
           "systemd-logind[655]: New seat seat0.", "kernel: snd_hda_intel 0000:00:1f.3: enabling device", "cron[811]: (CRON) INFO (Running @reboot jobs)")


def stories():
    out, cause = {}, ""
    with open(os.path.join(ROOT, "training", "stories.txt"), encoding="utf-8") as f:
        for line in f.read().splitlines():
            if line.startswith("@"):
                cause = line[1:].strip()
                out[cause] = {"said": [], "logs": []}
            elif line.startswith("s "):
                out[cause]["said"].append(line[2:])
            elif line.startswith("l "):
                source, _, text = line[2:].partition(": ")
                out[cause]["logs"].append({"source": source, "text": "\n".join(text.split(" / "))})
    return out


def typo(r, text):
    """People in trouble type badly."""
    out = list(text)
    for _ in range(r.choice((0, 0, 0, 1, 1, 2, 3))):
        i = r.randrange(1, max(len(out) - 1, 2))
        if i < len(out) and out[i].isalpha():
            out[i:i + 1] = r.choice(([], [out[i], out[i]], [out[i - 1]] if i else []))
    s = "".join(out)
    return s.upper() if r.random() < .03 else s.capitalize() if r.random() < .3 else s


def say(r, st, cause):
    a = r.choice(st[cause]["said"])
    if cause != U and r.random() < .2:                    # half of the story
        parts = [p for p in re.split(r"(?<=[,.]) ", a) if len(p) > 25]
        a = r.choice(parts) if parts else a
    return typo(r, r.choice(OPEN) + a + r.choice(END))


def noisy(r, log):
    lines = log["text"].splitlines()
    if "log" in log["source"] or "journal" in log["source"]:
        for _ in range(r.randrange(0, 6)):
            lines.insert(r.randrange(len(lines) + 1), r.choice(CHATTER))
    return {"source": log["source"], "text": "\n".join(lines)}


def example(case, cause, evidence):
    text = "The evidence doesn't point to one of the known causes." if cause == U else CAUSES[cause].why.split(". ")[0].rstrip(".") + "."
    answer = json.dumps({"evidence": evidence, "explanation": text[:160], "cause_id": cause, "confidence": "high"}, ensure_ascii=False)
    ai.validate(answer, case)                             # the examples must follow the rules themselves
    return {"messages": [{"role": "system", "content": ai.system_prompt()}, {"role": "user", "content": ai.user_prompt(case)},
                         {"role": "assistant", "content": answer}], "cause": cause}


def ids(case, cause):
    named = [e.id for e in case.evidence if e.cause == cause]
    return (named or [e.id for e in case.evidence if not e.cause] or [case.evidence[0].id])[:3]


def finding(c):
    return {"id": c, "detail": ""}


def make(r, st, scans):
    causes = [c for c in st if c != U]
    kind = r.choices(("said", "logs", "both", "text", "multi", "unknown", "scan"), (30, 16, 12, 8, 14, 13, 14 if scans else 0))[0]
    side = [finding(c) for c in r.sample(SIDE, r.choice((0, 0, 1, 1, 2)))]
    if kind == "scan":
        s = r.choice(scans)
        found = [dict(f) for f in s["findings"]]
        want = next((f["id"] for f in found if f["id"] == s["expect"]), None)
        if not want:
            return None
        said = say(r, st, want) if r.random() < .3 and st[want]["said"] else ""
        case = ai.from_scan({"findings": found, "systems": s["systems"], "firmware": s["firmware"], "disks": [1]}, said)
        return example(case, want, ids(case, want))
    if kind == "text":
        a = r.choice([a for a in kb.articles() if a.seen and a.causes])
        case = ai.make_case(typo(r, r.choice(OPEN) + r.choice(SAYS).format(r.choice(a.seen)) + r.choice(END)), [], [])
        return example(case, a.causes[0], ["e1"])
    if kind == "unknown":
        logs = [noisy(r, r.choice(st[U]["logs"]))] if r.random() < .4 else []
        case = ai.make_case(say(r, st, U) if not logs or r.random() < .3 else "", side if r.random() < .3 else [], logs)
        return example(case, U, [case.evidence[0].id])
    if kind == "multi":
        root = r.choice(list(LEADS_TO))
        found = [finding(c) for c in [root] + r.sample(LEADS_TO[root], min(len(LEADS_TO[root]), r.choice((1, 1, 2))))] + side[:1]
        found = list({f["id"]: f for f in found}.values())
        r.shuffle(found)
        said = say(r, st, root) if st[root]["said"] and r.random() < .4 else ""
        case = ai.make_case(said, found, [noisy(r, r.choice(st[root]["logs"]))] if st[root]["logs"] and r.random() < .3 else [])
        return example(case, root, ids(case, root))
    c = r.choice(causes)
    said = say(r, st, c) if kind in ("said", "both") and st[c]["said"] else ""
    logs = [noisy(r, r.choice(st[c]["logs"]))] if (kind in ("logs", "both") or not said) and st[c]["logs"] else []
    if not said and not logs:
        return None
    case = ai.make_case(said, side if kind == "both" else [], logs)
    return example(case, c, ids(case, c))


def check(rows):
    """No training text may appear in the evaluation sets."""
    held = set()
    for name in ("dev", "heldout"):
        with open(os.path.join(ROOT, "tests", "ai", name + ".jsonl"), encoding="utf-8") as f:
            for c in map(json.loads, f):
                held |= {kb.norm(t) for t in [c["said"]] + [x["text"] for x in c["logs"]] if len(kb.norm(t)) > 30}
    text = "\n".join(kb.norm(r["messages"][1]["content"]) for r in rows)
    return sum(h in text for h in held)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("out")
    p.add_argument("--count", type=int, default=4000)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--scans")
    a = p.parse_args()
    r, st = random.Random(a.seed), stories()
    scans = [json.loads(line) for line in open(a.scans, encoding="utf-8")] if a.scans else []
    rows, seen = [], set()
    for _ in range(a.count * 20):
        if len(rows) == a.count:
            break
        e = make(r, st, scans)
        if e and e["messages"][1]["content"] not in seen:
            seen.add(e["messages"][1]["content"])
            rows.append(e)
    leaked = check(rows)
    if leaked:
        sys.exit(f"{leaked} evaluation texts are in the training data")
    with open(a.out, "w", encoding="utf-8", newline="\n") as f:
        f.writelines(json.dumps(e, ensure_ascii=False) + "\n" for e in rows)
    print(f"{len(rows)} examples, {len({e['cause'] for e in rows})} causes, "
          f"{sum(e['cause'] == U for e in rows) / len(rows):.0%} unknown, no evaluation text among them")


if __name__ == "__main__":
    main()
