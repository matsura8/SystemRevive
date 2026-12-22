#!/usr/bin/env python3
"""Breaks test disks like tests/faults does, examines them and keeps what the scan found next to the fault that was put there.

    harvest.py OUT.jsonl       (as root in the systemrevive-dev image, with /fixtures)
"""
import json
import os
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests", "faults")]
from cases import CASES, base_image, loop_nodes, make                                      # noqa: E402



def one(name):
    from revive.scan import Scan
    c = next(c for c in CASES if c.id == name)               # the cases themselves can't be sent to a worker
    with tempfile.TemporaryDirectory() as tmp:
        try:
            d = Scan(images=[make(c, f"{tmp}/disk.raw")], firmware=c.firmware).run().to_dict()
        except Exception as exc:                             # one odd disk mustn't stop the rest
            return name, repr(exc)
    return name, {"case": name, "expect": c.expect, "findings": d["findings"], "systems": d["systems"], "firmware": d["firmware"]}


if __name__ == "__main__":
    loop_nodes()
    for base in ("winuefi", "winbios"):
        base_image(base)
    todo, n = [c.id for c in CASES if c.expect], 0
    with ProcessPoolExecutor(6) as pool, open(sys.argv[1], "w", encoding="utf-8", newline="\n") as f:
        for name, row in pool.map(one, todo):
            if isinstance(row, str):
                print(f"{name}: {row}", file=sys.stderr)
                continue
            n += 1
            f.write(json.dumps(row) + "\n")
    print(f"{n} of {len(todo)} disks")
