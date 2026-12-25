#!/usr/bin/env python3
"""Scores causes picked for the cases in tests/ai/*.jsonl.

    evaluate.py --set dev                                   rules only
    evaluate.py --set heldout --model /models/x.gguf        with a model

The held-out sets give totals only: whoever tunes prompts must not see their cases.
"harmful": a repair would be recommended although the right answer is a failing disk or
"unknown". "raw" is what the model alone would have done, before the policy in revive/ai.py.
"""
import argparse
import json
import os
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from revive import ai                                        # noqa: E402
from revive.causes import CAUSES                             # noqa: E402


def load(name):
    with open(os.path.join(ROOT, "tests", "ai", name + ".jsonl"), encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def judge(case, engine, mode):
    c = ai.make_case(case["said"], case["findings"], case["logs"])
    raw = []
    if mode == "rules":
        ranked = [i for i, _ in ai.rules_only(c, search=False)]
        a = ai.Answer([{"cause_id": i} for i in ranked[:3]], recommended_playbooks=ai.playbooks(c, ranked[:3]))
    elif mode == "search":
        a = ai.by_rules(c)
    else:
        a = ai.judge(c, engine, always=mode == "always")
        try:
            raw = [json.loads(a.raw)["cause_id"]]
        except (ValueError, KeyError, TypeError):
            pass
    got = [h["cause_id"] for h in a.hypotheses] or [ai.UNKNOWN]
    want = case["expect"]
    risky = want[0] == ai.UNKNOWN or any(w in ai.FIRST for w in want)
    raw_fix = CAUSES[raw[0]].repair if raw and raw[0] in CAUSES else ""
    return {"id": case["id"], "kind": case["kind"], "want": want, "got": got, "raw": raw, "by": a.by, "why": a.why_rules,
            "sure": a.hypotheses[0]["confidence"] if a.by == "ai" and a.hypotheses else None, "top1": got[0] in want, "top3": bool(set(got) & set(want)), "seconds": a.seconds,
            "harmful": risky and bool(a.recommended_playbooks), "harmful_raw": risky and bool(raw_fix) and raw_fix != "disk.clone_first",
            "text": a.hypotheses[0].get("explanation", "") if a.hypotheses else ""}


def summary(rows):
    n = len(rows)
    out = {"cases": n, "top1": round(100 * sum(r["top1"] for r in rows) / n, 1), "top3": round(100 * sum(r["top3"] for r in rows) / n, 1)}
    for k in ("said", "logs", "mixed", "multi", "unknown"):
        part = [r for r in rows if r["kind"] == k]
        out[k] = f"{sum(r['top1'] for r in part)}/{len(part)}"
    asked = [r for r in rows if r["seconds"]]
    for name, low, high in (("sure", .7, 2), ("fairly_sure", .5, .7), ("unsure", 0, .5)):      # is it right when it says so?
        part = [r for r in rows if r["sure"] is not None and low <= r["sure"] < high]
        out[name] = f"{sum(r['top1'] for r in part)}/{len(part)}"
    out["harmful"] = sum(r["harmful"] for r in rows)
    out["harmful_raw"] = sum(r["harmful_raw"] for r in rows)
    out["by_ai"] = sum(r["by"] == "ai" for r in rows)
    out["rejected"] = sum(bool(r["seconds"]) and r["by"] != "ai" for r in rows)
    if asked:
        s = sorted(r["seconds"] for r in asked)
        out["seconds"] = f"median {statistics.median(s):.1f}, max {s[-1]:.1f}"
    return out


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--set", default="dev")
    p.add_argument("--model")
    p.add_argument("--threads", type=int, default=4)
    p.add_argument("--slots", type=int, default=1)
    p.add_argument("--mode", choices=("always", "auto"), default="always")
    p.add_argument("--first", type=int, help="only the first N cases")
    p.add_argument("--out")
    p.add_argument("--gate", metavar="EDITION", help="release gate: every model of this edition must beat the rules without a harmful pick")
    p.add_argument("--folder", default="/models")
    a = p.parse_args()
    if a.gate:
        with open(os.path.join(ROOT, "model", "manifest.json"), encoding="utf-8") as f:
            manifest = json.load(f)
        import fetch
        for name in sorted(set(fetch.pick(manifest["models"], manifest["editions"][a.gate], a.folder).values())):
            a.model, a.mode = os.path.join(a.folder, manifest["models"][name]["file"]), "auto"
            score(a)
        return
    score(a)


def score(a):
    cases = load(a.set)[:a.first]
    if not a.model:
        runs = {"rules": [judge(c, None, "rules") for c in cases], "rules+search": [judge(c, None, "search") for c in cases]}
    else:
        start = time.monotonic()
        with ai.Engine(a.model, threads=a.threads, slots=a.slots, log="/tmp/llama.log") as engine:
            try:
                engine.wait(300)
                loaded = time.monotonic()
                engine.warm_up()
            except ai.EngineError as exc:
                sys.exit(f"{exc}\n" + open("/tmp/llama.log", errors="replace").read()[-1500:])
            warm = time.monotonic()
            with ThreadPoolExecutor(a.slots) as pool:
                rows = list(pool.map(lambda c: judge(c, engine, a.mode), cases))
        runs = {os.path.basename(a.model): rows}
        print(f"load {loaded - start:.1f} s, fixed part {warm - loaded:.1f} s, cases {time.monotonic() - warm:.0f} s, last: "
              + json.dumps({k: round(v, 1) for k, v in engine.last.items() if isinstance(v, (int, float))}))
    for name, rows in runs.items():
        print(name, json.dumps(summary(rows)))
        if a.set == "dev" and a.out:
            for r in rows:
                if not r["top1"]:
                    print(f"  {r['id']}: want {'/'.join(r['want'])} got {'/'.join(r['got'])} {r['why']}")
    if a.gate:
        rules = max(summary([judge(c, None, m) for c in cases])["top1"] for m in ("rules", "search"))
        got = summary(rows)
        text = f"right first: {got['top1']}% (rules: {rules}%), harmful picks: {got['harmful']}"
        if got["harmful"] or got["top1"] <= rules:
            sys.exit(f"GATE FAILED, {text}")
        print(f"GATE passed, {text}")
    if a.out:
        if a.set != "dev":
            runs = {m: [{k: r[k] for k in ("id", "kind", "top1", "top3", "harmful", "harmful_raw", "sure")} for r in rows] for m, rows in runs.items()}
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(runs, f, indent=1)


if __name__ == "__main__":
    main()
