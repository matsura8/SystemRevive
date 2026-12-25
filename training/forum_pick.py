#!/usr/bin/env python3
"""Chooses which forum posts are worth reading, about equally many per cause, and prints them in short numbered form.

    forum_pick.py OUT_FOLDER --parts 6 [--per 24] [--other 260] [--after READ_FOLDER] POSTS.jsonl ...

Most posts have nothing to do with a listed cause, so words in the accepted answer decide what is looked
at. They only choose posts; the cause is worked out by whoever reads them (forum_brief.md).
With --after, posts of earlier rounds are left out, causes that are still rare get more places, posts like
those that turned out useless are avoided, and none are taken from the test share.
"""
import argparse
import collections
import glob
import json
import math
import os
import random
import re
import zlib

A, Q = "answer", "question"
CUES = {   # cause: words in the accepted answer, words in the question
    "hw.disk.failing": (r"(?:drive|disk|hdd|ssd) (?:is|was|has|had)? ?(?:fail|dying|dead|died|bad)|replace the (?:drive|disk|hdd)|reallocated", r"smart|click|bad sector|slow"),
    "hw.disk.read_errors": (r"bad (?:sector|block)|ddrescue|unrecoverable|read error", r"i/o error|read error|medium error|unreadable"),
    "hw.disk.cable": (r"\b(?:sata|data|power)? ?cable|loose|reseat|different (?:sata )?port", r"disappear|crc|sata|not detect|ata\d"),
    "hw.disk.worn": (r"wear|worn|write endurance|life ?(?:left|time)|tbw|percentage used", r"ssd|wear|life"),
    "hw.disk.none": (r"(?:drive|disk|ssd) (?:is )?(?:not|isn.t) (?:detected|recogni|found|seen)|dead (?:drive|disk)", r"no boot(?:able)? device|not detected|disk not found|bios (?:does ?n.t|doesn.t) (?:see|detect|show)"),
    "hw.ram.errors": (r"(?:bad|faulty|defective|broken) (?:ram|memory|stick|dimm|module)|memtest|(?:ram|memory) (?:was|is) (?:bad|fault)", r"blue ?screen|bsod|crash|memory|panic|ram"),
    "hw.cpu.machine_check": (r"overclock|vcore|cpu (?:was|is) (?:bad|fault)|machine check|whea", r"machine check|whea|mce|0x124|overclock"),
    "hw.thermal": (r"overheat|thermal paste|heat ?sink|dust|too hot|cooling", r"shut|turns? off|powers? off|hot|temperature"),
    "hw.clock_reset": (r"cmos batter|cr2032|coin cell|replace the battery|bios battery", r"date|time|clock|settings|cmos|checksum"),
    "hw.battery_worn": (r"battery (?:is|was) (?:dead|worn|old|bad)|new battery|replace the battery", r"battery|charger|plugged"),
    "disk.gpt.primary_damaged": (r"backup (?:gpt|partition table|header)|gdisk|recovery and transformation", r"gpt|partition table|corrupt"),
    "disk.table.missing": (r"testdisk|partition table", r"unallocated|unknown partition table|no partition|initiali[sz]e|partition table"),
    "disk.partition.lost": (r"testdisk|undelete|recover the partition|recreate the partition", r"delet\w+ (?:the |a |my |wrong )*(?:partition|volume)|partition (?:is |has )?(?:gone|missing|disappeared|lost)|no such partition"),
    "disk.mbr.boot_code_missing": (r"fixmbr|bootsect|install-mbr|(?:rewrite|restore|repair|fix) (?:the )?mbr|grub-install", r"blinking cursor|flashing cursor|black screen|mbr|dd if"),
    "disk.mbr.no_active": (r"\bactive\b|boot flag|bootable flag", r"active|missing operating|operating system not found|invalid partition|boot flag|bootmgr"),
    "disk.grub_core_missing": (r"bios.?boot|bios_grub|core\.img|embed|grub-install /dev/sd", r"\bgrub\b.{0,40}(?:only|just|stuck|hang|_)|grub loading|word grub|core"),
    "uefi.esp.missing": (r"(?:create|recreate|make|no) (?:an? |the )?(?:new )?(?:efi|esp)|bcdboot|efi (?:system )?partition (?:is |was )?(?:missing|deleted)", r"(?:delet|format|remov|clon|lost)\w*.{0,60}(?:efi|system reserved|100 ?mb|esp|partition)"),
    "uefi.esp.damaged": (r"(?:efi|esp).{0,40}(?:corrupt|damaged|fsck|format)|fsck\.(?:v?fat|msdos)|dosfsck", r"efi|esp|vfat|fat32"),
    "uefi.no_boot_entry": (r"efibootmgr|boot entry|bootx64|nvram|fallback", r"(?:bios|firmware|uefi) (?:update|flash|reset|upgrade)|boots? (?:straight |directly )?(?:in)?to (?:the )?(?:bios|uefi|setup)|boot entr|boot option"),
    "uefi.stale_entry": (r"efibootmgr.{0,30}-b|delete (?:the |that )?(?:boot )?entr|remove (?:the |that )?(?:old |boot )?entr", r"(?:old|removed|deleted|uninstalled|leftover|still).{0,60}(?:entry|ubuntu|boot (?:menu|option))"),
    "fw.mode_mismatch": (r"\bcsm\b|legacy (?:mode|boot|bios)|(?:switch|change|set)\w* .{0,30}(?:uefi|legacy)|uefi mode", r"csm|legacy|uefi|bios mode"),
    "fs.superblock_damaged": (r"superblock|e2fsck -b|mke2fs -n|mkfs.{0,20}-n", r"superblock|wrong fs type"),
    "fs.corrupt": (r"fsck|chkdsk|xfs_repair|btrfs", r"fsck|inconsisten|corrupt|initramfs|busybox|structure needs|read.only"),
    "fs.full": (r"(?:disk|drive|partition|root|/boot) (?:is |was |were )?(?:full|out of space)|free (?:up )?(?:some )?space|autoremove|apt-get clean|inode", r"no space|full|100%|login loop|low disk"),
    "fs.locked": (r"recovery key|bitlocker|luks|cryptsetup|suspend", r"bitlocker|recovery key|luks|crypt|passphrase"),
    "fs.ntfs_dirty": (r"dirty bit|chkntfs|chkdsk", r"every (?:boot|start|time)|scanning|checking file system|chkdsk"),
    "linux.fstab.missing_device": (r"fstab", r"emergency mode|waiting for|not (?:ready|present)|dependency failed|a start job|maintenance|give up waiting"),
    "linux.fstab.missing_swap": (r"swap.{0,80}(?:uuid|fstab|resume)|(?:fstab|resume).{0,80}swap", r"start job|1 ?min|90|slow|swap|gave up waiting for suspend"),
    "linux.fstab.invalid": (r"(?:typo|syntax|mistake|wrong|error|invalid|incorrect|missing).{0,60}fstab|fstab.{0,60}(?:typo|syntax|mistake|wrong|invalid|option)", r"(?:edit|add|chang|modif)\w*.{0,60}fstab|fstab"),
    "linux.kernel.missing": (r"(?:reinstall|install).{0,30}(?:linux-image|kernel)|vmlinuz|no kernel", r"vmlinuz|kernel.{0,40}(?:missing|not found|removed|deleted|purge)|load the kernel first|file not found"),
    "linux.kernel.damaged": (r"(?:corrupt|truncated|incomplete).{0,40}kernel|kernel.{0,40}(?:corrupt|truncated)|reinstall.{0,30}kernel", r"invalid magic|premature end|bad shim|kernel.{0,20}(?:corrupt|format)|invalid arch"),
    "linux.initramfs.missing": (r"update-initramfs|mkinitramfs|mkinitcpio|dracut|initrd", r"unknown-?block\(?0|unable to mount root|initrd|no init"),
    "linux.initramfs.damaged": (r"(?:corrupt|incomplete|broken|truncated).{0,40}init(?:ramfs|rd)|/boot.{0,30}full", r"initramfs unpacking|unpacking failed|unable to mount root|out of memory.{0,40}init"),
    "linux.modules.missing": (r"linux-(?:modules|image-extra)|depmod|/lib/modules", r"modprobe|lib/modules|module.{0,30}not found|(?:keyboard|mouse|wifi|network).{0,60}(?:kernel|update|upgrade)"),
    "linux.grub.config_missing": (r"update-grub|grub-mkconfig|configfile|grub\.cfg", r"grub>|minimal bash|grub prompt|grub command line|grub shell"),
    "linux.grub.files_missing": (r"grub-install|normal\.mod|insmod normal|set prefix|boot-repair", r"grub ?rescue|normal\.mod|unknown filesystem|symbol"),
    "linux.boot.wrong_root": (r"uuid|root=|update-grub|blkid", r"alert!|does not exist|gave up waiting|clon|uuid|dropping to a shell"),
    "linux.bootloader.missing": (r"(?:reinstall|install|restore|repair) (?:the )?grub|boot-repair|grub-install", r"(?:install|updat|upgrad)\w* (?:of )?windows|windows (?:10|8|7).{0,40}(?:update|install|boots directly)|grub.{0,20}(?:gone|missing|disappeared)"),
    "linux.packages.unfinished": (r"dpkg --configure|apt(?:-get)? (?:-f install|install -f|--fix-broken)", r"(?:interrupt|power|crash|abort|froze|battery|closed).{0,80}(?:upgrad|updat|install)|(?:upgrad|updat)\w*.{0,80}(?:interrupt|power|crash|abort|froze|battery|closed)"),
    "linux.init.missing": (r"/sbin/init|reinstall systemd|systemd-sysv|init=", r"no (?:working )?init|kill init|/sbin/init|libc"),
    "win.bcd.missing": (r"bootrec|bcdboot|rebuildbcd|bcdedit", r"0xc000000f|0xc0000034|boot configuration data|\bbcd\b"),
    "win.bcd.damaged": (r"rebuildbcd|bcdboot|corrupt.{0,20}bcd|bcd.{0,20}corrupt", r"0xc0000098|0xc000014c|valid information|contains errors"),
    "win.bcd.wrong_device": (r"bcdedit|bcdboot|osdevice|clon|startup repair", r"0xc000000e|0xc0000225|inaccessible|(?:clon|migrat|mov)\w*.{0,80}(?:ssd|drive|disk)"),
    "win.bootmgr.missing": (r"bootmgr|bootsect|bcdboot|active", r"bootmgr is missing|bootmgr"),
    "win.loader.missing": (r"winload|bcdboot|bootrec|sfc", r"winload"),
    "win.system_files.missing": (r"sfc|dism|system file|replace.{0,30}(?:file|dll)|copy", r"ntoskrnl|hal\.dll|system32.{0,40}(?:missing|corrupt)|c0000135|file is missing"),
    "win.driver.boot_disabled": (r"ahci|raid|storage (?:driver|controller)|msahci|iastor|rst|safe mode|start.{0,8}\b0\b", r"0x0*7b|inaccessible|ahci|raid|new motherboard"),
    "win.registry.damaged": (r"regback|registry|config\\", r"config\\|registry|hive|c0000218"),
    "win.update.pending": (r"revertpending|pending\.xml|uninstall.{0,30}update|dism|softwaredistribution|safe mode", r"configuring|undoing|reverting|working on updates|update.{0,60}(?:loop|stuck|restart|reboot)"),
    "win.bugcheck": (r"driver|minidump|dump", r"bsod|blue ?screen|0x000000|irql|stop code"),
    "win.hibernated": (r"fast ?(?:start|boot)|hibernat|hiberfil|powercfg|remove_hiberfile", r"hibernat|refused to mount|read.only|unclean|wake|resum"),
}
AWAY = {"live-usb", "bootable-media", "windows-installer", "usb-installation", "macos", "macbook", "mac", "macbook-pro", "osx", "raspberry-pi", "virtualbox",
        "virtual-machine", "vmware", "pxe", "netboot", "system-installation", "installation", "arm", "android", "wubi", "server", "embedded", "imac", "apple"}


def sentences(text):
    out = []
    for part in re.split(r"(?<=[.!?])\s+|\n+", text):
        while part:
            out.append(part[:220])
            part = part[220:]
    return [s.strip() for s in out if len(s.strip()) > 2]


def short(r):
    lines, used = [f"### {r['id']}", f"[0] {r['title']}"], 0
    for i, s in enumerate(sentences(r["text"]), 1):
        if used > 1000:
            break
        lines.append(f"[{i}] {s}")
        used += len(s)
    for i, c in enumerate(r["code"][:3], 1):
        lines.append(f"<c{i}> " + " / ".join(x.strip()[:110] for x in c.splitlines() if x.strip())[:350])
    return "\n".join(lines) + "\nANSWER: " + r["answer"].replace("\n", " ")[:600] + ("" if not r["answer_code"] else " <code> " + r["answer_code"][0].replace("\n", " / ")[:100])


def lines(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def is_test(i):
    """One post in four is for testing, by its number, before anyone reads it."""
    return zlib.crc32(i.encode()) % 4 == 0


def words(r):
    grab = re.compile(r"[a-z0-9_./-]{3,}").findall
    return {"t:" + w for w in grab(r["title"].lower())} | set(grab(r["text"][:1200].lower())) | {"a:" + w for w in grab(r["answer"][:700].lower())}


def learn(sets, good):
    """Naive Bayes on whether a word occurs: a weight per word."""
    n = {True: sum(good), False: len(good) - sum(good)}
    seen = {True: collections.Counter(), False: collections.Counter()}
    for s, g in zip(sets, good):
        seen[g].update(s)
    return {w: math.log((seen[True][w] + 1) / (n[True] + 2)) - math.log((seen[False][w] + 1) / (n[False] + 2))
            for w in set(seen[True]) | set(seen[False]) if seen[True][w] + seen[False][w] >= 4}


def usefulness(folders, rows):
    """How likely a post names a cause (-1 to 1), learned from earlier rounds. Also what they brought per cause."""
    old = {r["id"]: r for d in folders for r in lines(os.path.join(d, "chosen.jsonl"))}
    label = {r["id"]: r["cause"] for d in folders for path in glob.glob(os.path.join(d, "labels*.jsonl")) for r in lines(path)}
    sets, good = [words(old[i]) for i in label], [c not in ("skip", "unknown") for c in label.values()]

    def score(weights, s):
        return math.tanh(sum(weights.get(w, 0) for w in s) / 12)
    trial = []                                             # does it work on posts it hasn't seen?
    for k in range(5):
        weights = learn([s for n, s in enumerate(sets) if n % 5 != k], [g for n, g in enumerate(good) if n % 5 != k])
        trial += [(score(weights, s), g) for n, (s, g) in enumerate(zip(sets, good)) if n % 5 == k]
    best = sorted(trial, reverse=True)[:len(trial) // 4]
    print(f"useful: {sum(good) / len(good):.0%} of all, {sum(g for _, g in best) / len(best):.0%} of the most promising quarter")
    weights = learn(sets, good)
    return set(old), {r["id"]: score(weights, words(r)) for r in rows}, collections.Counter(label.values())


def main():
    p = argparse.ArgumentParser()
    p.add_argument("out"), p.add_argument("posts", nargs="+")
    p.add_argument("--parts", type=int, default=6), p.add_argument("--per", type=int, default=24), p.add_argument("--other", type=int, default=260)
    p.add_argument("--after", action="append", default=[])
    a = p.parse_args()
    r = random.Random(7)
    rows = [json.loads(line) for path in a.posts for line in open(path, encoding="utf-8")]
    rows = [x for x in rows if not set(x["tags"]) & AWAY and x["license"].startswith("CC BY-SA")]
    old, chance, had = usefulness(a.after, rows) if a.after else (set(), {}, {})
    if a.after:
        rows = [x for x in rows if x["id"] not in old and not is_test(x["id"])]
    ranked = collections.defaultdict(list)
    for x in rows:
        q, ans = (x["title"] + " " + x["text"] + " " + " ".join(x["code"])).lower(), (x["answer"] + " " + " ".join(x["answer_code"])).lower()
        for cause, (ca, cq) in CUES.items():
            na, nq = len(set(re.findall(ca, ans))), len(set(re.findall(cq, q)))
            if na and nq:
                ranked[cause].append((min(na, 3) + min(nq, 3) + (len(x["text"]) < 900) + min(max(x["score"], 0), 5) / 5
                                      + r.random() + 5 * chance.get(x["id"], 0), x["id"]))
    by_id, chosen = {x["id"]: x for x in rows}, {}
    for cause in sorted(ranked, key=lambda c: len(ranked[c])):      # rare causes choose first
        n = min(had.get(cause, 0), a.per // 2) if had else 0
        for _, i in sorted(ranked[cause], reverse=True):
            if n == a.per:
                break
            if i not in chosen:
                chosen[i], n = cause, n + 1
    rest = [i for i in by_id if i not in chosen]
    chosen.update({i: "" for i in (sorted(rest, key=chance.get)[-a.other:] if chance and a.other else r.sample(rest, a.other))})
    order = list(chosen)
    r.shuffle(order)
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "chosen.jsonl"), "w", encoding="utf-8", newline="\n") as f:
        f.writelines(json.dumps(by_id[i], ensure_ascii=False) + "\n" for i in order)
    for k in range(a.parts):
        with open(os.path.join(a.out, f"part{k + 1}.txt"), "w", encoding="utf-8", newline="\n") as f:
            f.write("\n\n".join(short(by_id[i]) for i in order[k::a.parts]) + "\n")
    print(len(rows), "posts to choose from,", len(order), "chosen;", {c: min(len(v), a.per) for c, v in ranked.items() if len(v) < a.per})


if __name__ == "__main__":
    main()
