#!/usr/bin/env python3
"""forum_check.py PART.txt LABELS.jsonl: is every post labelled, in the agreed form?"""
import collections
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from revive.causes import CAUSES                             # noqa: E402

posts = {}
for block in re.split(r"^### (?=\S+/\d+$)", open(sys.argv[1], encoding="utf-8").read(), flags=re.M)[1:]:
    posts[block.split("\n", 1)[0].strip()] = ({int(n): len(t) for n, t in re.findall(r"^\[(\d+)\] (.*)$", block, re.M)},
                                              {int(n) for n in re.findall(r"^<c(\d)>", block, re.M)})
bad, seen, count = 0, set(), collections.Counter()
for n, line in enumerate(open(sys.argv[2], encoding="utf-8"), 1):
    r, say = json.loads(line), []
    if r["id"] not in posts or r["id"] in seen:
        say.append("no such post, or labelled twice")
    else:
        s, c = posts[r["id"]]
        if r["cause"] not in CAUSES and r["cause"] not in ("unknown", "skip"):
            say.append(f"cause {r['cause']} doesn't exist")
        if r["cause"] != "skip":
            if r["sure"] not in ("high", "medium", "low", "none"):
                say.append("sure is wrong")
            if not set(r["s"]) <= set(s) or not set(r["c"]) <= c or not (r["s"] or r["c"]) or len(r["c"]) > 2:
                say.append("s or c is wrong")
            elif sum(s[i] for i in r["s"]) > 620:
                say.append(f"sentences have {sum(s[i] for i in r['s'])} characters together, at most 600")
    seen.add(r["id"])
    count[r["cause"]] += 1
    for t in say:
        bad += 1
        print(f"line {n} {r['id']}: {t}")
missing = [i for i in posts if i not in seen]
print(f"{len(seen)} of {len(posts)} posts, {bad} problems; missing: {missing[:5]}")
print(dict(count.most_common()))
sys.exit(bool(bad or missing))
