"""Keys for encrypted drives: what the user typed, and which key a drive wants.

A key is only ever kept in memory. It reaches cryptsetup through a pipe, never as an argument, so it can't
show up in the report, in the list of commands, or in anything the AI gets. The one exception is handoff.py: Windows'
own tools need the recovery key after a restart, and get it in two halves, one on the stick and one on the PC.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Tuple

KINDS = {"bitlocker": "BitLocker", "luks": "LUKS"}


@dataclass
class Crypt:
    """The encryption around a volume."""
    kind: str                                  # bitlocker | luks
    id: str = ""                               # tells drives apart; the key is remembered under this
    label: str = ""                            # BitLocker: "PC-NAME Windows 12/23/2026"
    key_ids: List[str] = field(default_factory=list)      # recovery keys that fit, as Windows shows them
    password: bool = False                     # BitLocker: can also be opened with a password
    tpm: bool = False                          # BitLocker: the PC's security chip opens it for an unchanged Windows startup
    free: bool = False                         # protection is paused: the key lies open on the drive
    opened: bool = False
    problem: str = ""                          # why the key didn't open it
    only_read: str = ""                        # why repairs can't write to it, "" if they can
    seal: str = ""                             # checksum of everything on the drive that isn't contents: keys, headers
    mapper: str = ""                           # the name the installed Linux opens it under

    @property
    def name(self) -> str:
        return KINDS[self.kind]


def tidy(kind: str, typed: str) -> Tuple[str, str]:
    """(key as the drive wants it, what is wrong with it). Finds typing mistakes in recovery keys."""
    if kind != "bitlocker":
        return typed, "" if typed else "Nothing was typed."
    digits = re.sub(r"[\s\-\u2010-\u2015]", "", typed)
    if not digits:
        return "", "Nothing was typed."
    if not re.fullmatch(r"[0-9]+", digits) or len(digits) < 30:
        return typed.strip(), ""               # a password
    if len(digits) != 48:
        return "", f"A recovery key has 48 digits. This one has {len(digits)}."
    groups = [digits[i:i + 6] for i in range(0, 48, 6)]
    wrong = [i for i, g in enumerate(groups, 1) if int(g) % 11 or int(g) // 11 > 65535]
    if wrong:
        some = " and ".join(filter(None, [", ".join(map(str, wrong[:-1])), str(wrong[-1])]))
        return "", f"There is a typing mistake in block {some} ({', '.join(groups[i - 1] for i in wrong)})."
    return "-".join(groups), ""


def parse_table(text: str) -> List[Tuple[int, int, str, str, int]]:
    """`dmsetup table`: (start, length, kind, device below as "major:minor", offset there), in bytes."""
    out = []
    for line in text.splitlines():
        w = line.split()
        if len(w) < 3 or not (w[0].isdigit() and w[1].isdigit()):
            continue
        dev, off = {"crypt": w[6:8], "linear": w[3:5]}.get(w[2], ["", "0"]) if len(w) > 4 else ["", "0"]
        out.append((int(w[0]) * 512, int(w[1]) * 512, w[2], dev, int(off) * 512))
    return out


def parse_dump(text: str) -> Crypt:
    """What `cryptsetup bitlkDump` says about a BitLocker drive."""
    head, _, rest = text.partition("Keyslots:")
    def value(name: str) -> str:
        m = re.search(rf"^{name}:[ \t]*(\S.*)$", head, re.M)
        return "".join(c for c in m.group(1) if c.isprintable()).strip()[:80] if m else ""
    c = Crypt("bitlocker", value("GUID"), value("Description"))
    for guid, how in re.findall(r"GUID:\s+(\S+)\s+Protection:\s+VMK protected with (.+)", rest):
        if how.startswith("recovery"):
            c.key_ids.append(guid.upper())
        elif how.startswith("passphrase"):
            c.password = True
        elif how.startswith("TPM"):
            c.tpm = True
        elif how.startswith("clear"):
            c.free = True
    return c
