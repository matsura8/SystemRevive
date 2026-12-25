#!/usr/bin/env python3
"""Checks files in training/stories/: check_stories.py FILE.jsonl ...

One JSON object per line:
  cause  an id from revive/causes.py, or "unknown"
  said   what the user says, or ""
  log    {"source": "...", "text": "line\\nline"} or null
  sure   high, medium or low: how far the text supports the cause
  why    one plain sentence that names the clue in this text and what it means ("" for forum posts)
  from   forum posts only: address, authors and licence
"""
import collections
import json
import os
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from revive import ai, kb                                    # noqa: E402
from revive.causes import CAUSES                             # noqa: E402


def problems(row):
    if set(row) - {"from"} != {"cause", "said", "log", "sure", "why"}:
        return ["needs exactly the fields cause, said, log, sure, why"]
    out = []
    if row["cause"] not in CAUSES and row["cause"] != ai.UNKNOWN:
        out.append(f"cause {row['cause']} doesn't exist")
    if row["sure"] not in ai.SURE:
        out.append("sure must be high, medium or low")
    if not row["said"] and not row["log"]:
        out.append("neither said nor log")
    if len(row["said"]) > 600:
        out.append("said is longer than 600 characters")
    if row["log"] and (set(row["log"]) != {"source", "text"} or not row["log"]["text"].strip()):
        out.append("log needs source and text")
    if not 25 <= len(row["why"]) <= 155 and "from" not in row:
        out.append(f"why has {len(row['why'])} characters, needs 25 to 155")
    if row["why"] and ai.UNSAFE.search(row["why"]):
        out.append(f"why contains \"{ai.UNSAFE.search(row['why']).group()}\", which the program filters out; say it differently")
    return out


def load(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def main():
    seen, bad, rows = {}, 0, []
    for path in sys.argv[1:]:
        for n, row in enumerate(load(path), 1):
            found = problems(row)
            key = kb.norm(row.get("said", "") + (row.get("log") or {}).get("text", ""))[:60]
            if key in seen:
                found.append(f"starts like {seen[key]}")
            seen[key] = f"{os.path.basename(path)}:{n}"
            for p in found:
                bad += 1
                print(f"{path}:{n}: {p}")
            rows.append(row)
    count = collections.Counter(r["cause"] for r in rows)
    kinds = collections.Counter("both" if r["said"] and r["log"] else "said" if r["said"] else "log" for r in rows)
    print(f"{len(rows)} texts, {bad} problems; {dict(kinds)}; sure: {dict(collections.Counter(r['sure'] for r in rows))}; "
          f"median length said: {statistics.median([len(r['said']) for r in rows if r['said']] or [0]):.0f}")
    print("by cause: " + ", ".join(f"{c} {n}" for c, n in sorted(count.items())))
    sys.exit(bool(bad))


if __name__ == "__main__":
    main()
