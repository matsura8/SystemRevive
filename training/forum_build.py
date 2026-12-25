#!/usr/bin/env python3
"""Turns labelled forum posts into training texts and test cases.

    forum_build.py READ_FOLDER ... --second          the test share, for a second reader who hasn't seen the first labels
    forum_build.py READ_FOLDER ...               writes training/stories/forum.jsonl and tests/ai/forum.jsonl

One post in four is for testing, chosen by its number before anyone read it. A test case counts only if two
readers agree on the cause; if the words alone don't show it, "unknown" is accepted too.
Labels whose reader called the cause itself debatable can be listed in READ_FOLDER/doubtful.txt; they are left out.
"""
import argparse
import collections
import glob
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "training")]
from forum_pick import is_test as test_share, lines, sentences, short      # noqa: E402

# Seen by whoever tunes the model while the scripts were written.
SEEN = """superuser.com/1612114 askubuntu.com/223379 superuser.com/662250 askubuntu.com/689713 askubuntu.com/1061595 superuser.com/1003079
superuser.com/579593 superuser.com/430182 superuser.com/153480 askubuntu.com/710454 askubuntu.com/1366216 askubuntu.com/144436
superuser.com/387933 superuser.com/1500477 unix.stackexchange.com/178666 superuser.com/1045512""".split()


# Readers may differ here: both answers are fair.
NEAR = ({"hw.disk.failing", "hw.disk.read_errors"}, {"win.bugcheck", "unknown"}, {"win.bcd.missing", "win.bcd.damaged"})
CRASH = re.compile(r"blue ?screen|\bbsod\b|stop code|0x000000|bugcheck", re.I)


def is_test(i):
    return i not in SEEN and not i.startswith("microsoft-support/") and test_share(i)


def text_of(post, label):
    parts = [post["title"]] + sentences(post["text"])
    said = " ".join(p if p[-1] in ".!?:" else p + "." for p in (parts[n] for n in sorted(set(label["s"]))))
    code = "\n".join(post["code"][n - 1] for n in label["c"])
    return said[:600], {"source": label["src"] or "command output", "text": code[:3000]} if code.strip() else None


def origin(post):
    return {"url": post["url"], "authors": [post["author"], post["answer_author"]], "license": post["license"]}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("folder", nargs="+"), p.add_argument("--second", action="store_true")
    a = p.parse_args()
    posts = {r["id"]: r for d in a.folder for r in lines(os.path.join(d, "chosen.jsonl"))}
    labels = {r["id"]: r for d in a.folder for path in sorted(glob.glob(os.path.join(d, "labels*.jsonl"))) for r in lines(path)}
    doubt = {i for d in a.folder for path in glob.glob(os.path.join(d, "doubtful.txt")) for i in open(path, encoding="utf-8").read().split()}
    good = {i: r for i, r in labels.items() if r["cause"] != "skip" and i not in doubt}
    test = [i for i in good if is_test(i)]
    if a.second:
        half = (len(test) + 1) // 2
        for n, ids in enumerate((test[:half], test[half:]), 1):
            with open(os.path.join(a.folder[0], f"second{n}.txt"), "w", encoding="utf-8", newline="\n") as f:
                f.write("\n\n".join(short(posts[i]) for i in ids) + "\n")
        print(len(labels), "labelled,", len(good), "usable,", len(test), "of them for testing")
        return
    second = {r["id"]: r for d in a.folder for path in sorted(glob.glob(os.path.join(d, "again*.jsonl"))) for r in lines(path)}
    train, cases, apart = [], [], 0
    for i, r in good.items():
        said, log = text_of(posts[i], r)
        if is_test(i):
            both = {second[i]["cause"], r["cause"]}
            if len(both) > 1 and both not in NEAR:
                apart += 1
                continue
            hidden = "none" in (r["sure"], second[i]["sure"]) and r["cause"] != "unknown"
            kind = "unknown" if r["cause"] == "unknown" else "mixed" if said and log else "said" if said else "logs"
            cases.append({"id": "f-" + i.replace("/", "-"), "kind": kind, "said": said, "findings": [], "logs": [log] if log else [],
                          "expect": [r["cause"]] + sorted(both - {r["cause"]}) + ["unknown"] * hidden, "note": "hidden" if hidden else "", "from": origin(posts[i])})
        else:
            if r["cause"] == "unknown" and CRASH.search(said + json.dumps(log)) and "driver" in posts[i]["answer"].lower():
                r = dict(r, cause="win.bugcheck", sure="medium")
            lost = r["sure"] == "none"
            train.append({"cause": "unknown" if lost else r["cause"], "said": said, "log": log, "sure": "medium" if lost else r["sure"], "why": "",
                          "from": origin(posts[i])})
    for path, rows in ((os.path.join(ROOT, "training", "stories", "forum.jsonl"), train), (os.path.join(ROOT, "tests", "ai", "forum.jsonl"), cases)):
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    print(f"{len(train)} to train on ({sum(r['cause'] == 'unknown' for r in train)} unknown, {len({r['cause'] for r in train})} causes, "
          f"sure {dict(collections.Counter(r['sure'] for r in train))}); {len(cases)} test cases ({sum(c['kind'] == 'unknown' for c in cases)} unknown, "
          f"{sum(c['note'] == 'hidden' for c in cases)} with hidden cause, {len({c['expect'][0] for c in cases})} causes); the readers disagreed on {apart}")


if __name__ == "__main__":
    main()
