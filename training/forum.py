#!/usr/bin/env python3
"""Picks questions about PCs that don't start, with their accepted answers, from a Stack Exchange archive.

    bsdtar -xOf superuser.com.7z Posts.xml | python -I training/forum.py superuser.com OUT.jsonl

The archives are CC BY-SA: every line keeps the address, the authors' numbers and the licence of
question and answer. Nothing but the standard library is used, and the input is only ever text.
"""
import html
import json
import re
import sys
from xml.etree import ElementTree

TAGS = set("""boot bsod grub grub2 uefi windows-boot bootloader boot-loader chkdsk bcd bcdedit disk-failure smart mbr gpt bitlocker
hard-drive-failure hard-drive-recovery partition-recovery bootmgr bootrec boot-failure boot-repair emergency-mode initramfs fstab fsck
kernel-panic efi secure-boot dual-boot systemd-boot startup-repair crash memory-test memtest memtest86 overheating cmos bios
black-screen windows-startup disk-corruption filesystem-corruption corruption initrd dracut busybox superblock
data-recovery testdisk hibernate fast-startup windows-update upgrade kernel memory-error swap mount""".split())
TROUBLE = re.compile(
    r"(?:won.?t|will not|does ?n.?t|does not|do(?:es)? not|not|can.?t|cannot|unable to|fail\w* to|never|stopped|no longer|refus\w+ to)\W+(?:\w+\W+){0,3}"
    r"(?:re)?(?:boot|start|load|turn on|come up)|unbootable|not bootable|no bootable|boot (?:loop|fail|error|problem|issue)|stuck (?:at|on|in)|"
    r"grub ?rescue|grub>|emergency mode|kernel panic|initramfs\)|busybox|blue ?screen|bsod|black screen|0xc00\w+|inaccessible|"
    r"operating system not found|missing operating|bootmgr|automatic repair|startup repair|winload|hangs? (?:at|on|during|while)|"
    r"boot device|(?:shuts?|powers?) (?:down|off)|I/O error|bad (?:sector|superblock)|smart (?:status|error|fail)|reboots? (?:it|again|every)", re.I)
PRIVATE = ((re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[mail]"), (re.compile(r"\b(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}\b", re.I), "[address]"),
           (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), "[address]"), (re.compile(r"((?:/home/|\\Users\\))[^\s/\\:]+"), r"\1user"),
           (re.compile(r"(serial number:?\s*)\S+", re.I), r"\1[number]"), (re.compile(r"https?://\S+"), "[link]"))


def clean(text):
    for find, new in PRIVATE:
        text = find.sub(new, text)
    return text


def plain(body):
    """(prose, [code blocks])"""
    code = [html.unescape(re.sub(r"<[^>]+>", "", c)).strip() for c in re.findall(r"<pre[^>]*>(.*?)</pre>", body, re.S)]
    text = re.sub(r"<pre[^>]*>.*?</pre>", " ", body, flags=re.S)
    text = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<(?:br|/p|/li|/h\d)[^>]*>", "\n", text)))
    return clean(re.sub(r"[ \t]+", " ", re.sub(r"\s*\n\s*", "\n", text)).strip()), [clean(c) for c in code if c]


def main():
    site, out = sys.argv[1:3]
    waiting, n, seen = {}, 0, 0
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        for line in sys.stdin.buffer:
            if b"<row " not in line or not (b'PostTypeId="1"' in line and b"AcceptedAnswerId" in line or b'PostTypeId="2"' in line):
                continue
            if b'PostTypeId="2"' in line and int(line.split(b'Id="', 1)[1].split(b'"', 1)[0]) not in waiting:
                continue
            p = ElementTree.fromstring(line.decode("utf-8", "replace").strip()).attrib
            text, code = plain(p.get("Body", ""))
            if p["PostTypeId"] == "1":
                seen += 1
                tags = set(re.findall(r"[^<>|]+", p.get("Tags", "")))
                if (not tags & TAGS or int(p.get("Score", 0)) < 0 or not 80 <= len(text) <= 4000
                        or not TROUBLE.search(p["Title"] + "\n" + text)):
                    continue
                waiting[int(p["AcceptedAnswerId"])] = {
                    "id": f"{site}/{p['Id']}", "url": f"https://{site}/questions/{p['Id']}", "title": clean(p["Title"]), "tags": sorted(tags),
                    "date": p["CreationDate"][:10], "score": int(p.get("Score", 0)), "text": text, "code": code,
                    "author": p.get("OwnerUserId", ""), "license": p.get("ContentLicense", "")}
            else:
                q = waiting.pop(int(p["Id"]))
                q["answer"], q["answer_code"] = text, code
                q["answer_id"], q["answer_author"], q["answer_license"] = p["Id"], p.get("OwnerUserId", ""), p.get("ContentLicense", "")
                f.write(json.dumps(q, ensure_ascii=False) + "\n")
                n += 1
    print(f"{site}: {n} of {seen} answered questions, {len(waiting)} without their answer")


if __name__ == "__main__":
    main()
