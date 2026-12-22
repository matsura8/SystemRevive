#!/usr/bin/env python3
"""Download the models named in manifest.json and check them.

    fetch.py DIR [name ...]                  these models (default: all that were benchmarked)
    fetch.py --edition NAME DIR              the models this edition of the ISO needs
    fetch.py --place NAME DIR TARGET         check them again and copy them for the ISO

Only files whose size and SHA-256 match the manifest are kept.
"""
import hashlib
import json
import os
import shutil
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))


def good(path, m):
    if not os.path.exists(path) or os.path.getsize(path) != m["size"]:
        return False
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest() == m["sha256"]


def fetch(folder, name, m):
    path = os.path.join(folder, m["file"])
    if good(path, m):
        return f"{name}: already there"
    for tries in range(5, 0, -1):            # goes on where a broken download stopped
        have = os.path.getsize(path + ".part") if os.path.exists(path + ".part") else 0
        if have >= m["size"]:
            break
        req = urllib.request.Request(m["url"], headers={"User-Agent": "model-fetch", "Range": f"bytes={have}-"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r, open(path + ".part", "ab" if r.status == 206 else "wb") as out:
                while block := r.read(1 << 20):
                    out.write(block)
        except OSError:
            if tries == 1:
                raise
            time.sleep(5)
    if not good(path + ".part", m):
        os.unlink(path + ".part")
        raise SystemExit(f"{name}: the download doesn't match the manifest and was dropped")
    os.rename(path + ".part", path)
    return f"{name}: downloaded and checked ({m['size'] / 1e9:.2f} GB)"


def pick(models, chosen, folder):
    """This edition's models. One trained here isn't on any server yet, so others get the model it's based on."""
    out = {}
    for tier, name in chosen.items():
        m = models[name]
        if not m.get("url") and not good(os.path.join(folder, m["file"]), m):
            print(f"{name} isn't in {folder} and can't be downloaded; using {m['fallback']} instead", flush=True)
            name = m["fallback"]
        out[tier] = name
    return out


def place(models, chosen, folder, target):
    """standard.gguf and lite.gguf, by the memory tier they're for, with their licence notes."""
    os.makedirs(target, exist_ok=True)
    notes = ["The AI models on this stick. They run on this PC only and are used by SystemRevive.",
             "The licence texts are on the running system in /usr/share/common-licenses.", ""]
    for tier, name in chosen.items():
        m = models[name]
        src, dst = os.path.join(folder, m["file"]), os.path.join(target, tier + ".gguf")
        if not good(src, m):
            raise SystemExit(f"{name}: missing or damaged in {folder}; run fetch.py first")
        if not good(dst, m):
            shutil.copyfile(src, dst)
        notes += [f"{tier}.gguf: {m['base']}, licence {m['license']}", f"  from {m['url']}" if m.get("url") else f"  {m['changes']}", f"  SHA-256 {m['sha256']}"]
    for f in os.listdir(target):
        if f.endswith(".gguf") and f[:-5] not in chosen:
            os.unlink(os.path.join(target, f))
    with open(os.path.join(target, "README.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(notes) + "\n")


def main(*args):
    with open(os.path.join(HERE, "manifest.json"), encoding="utf-8") as f:
        manifest = json.load(f)
    models = manifest["models"]
    if args[0] == "--place":
        return place(models, pick(models, manifest["editions"].get(args[1], {}), args[2]), args[2], args[3])
    if args[0] == "--edition":
        folder, names = args[2], tuple(dict.fromkeys(pick(models, manifest["editions"].get(args[1], {}), args[2]).values()))
    else:
        folder, names = args[0], args[1:] or tuple(n for n, m in models.items() if m.get("url"))
    os.makedirs(folder, exist_ok=True)
    with ThreadPoolExecutor(4) as ex:
        for text in ex.map(lambda n: fetch(folder, n, models[n]), names):
            print(text, flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:])
