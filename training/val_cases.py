#!/usr/bin/env python3
"""Writes the texts kept out of training as test cases, for model/evaluate.py: val_cases.py OUT.jsonl

These are for choosing between trained models; tests/ai/ is only for judging the one that was chosen."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__))))
from generate import texts                                   # noqa: E402

with open(sys.argv[1], "w", encoding="utf-8", newline="\n") as f:
    for n, row in enumerate(texts()[1]):
        kind = "unknown" if row["cause"] == "unknown" else "mixed" if row["said"] and row["log"] else "said" if row["said"] else "logs"
        f.write(json.dumps({"id": f"v{n}", "kind": kind, "said": row["said"], "findings": [], "logs": [row["log"]] if row["log"] else [],
                            "expect": [row["cause"]], "note": ""}, ensure_ascii=False) + "\n")
