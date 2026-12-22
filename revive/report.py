"""Turns a finished scan into text, HTML, JSON and serial lines."""
from __future__ import annotations

import html
import json
import os
import time
from typing import Dict, List

from revive.storage import human

WORDS = {"critical": "PROBLEM", "warning": "WARNING", "info": "NOTE"}


def verdict(data: Dict) -> str:
    """One sentence that answers "what's wrong with my PC?"."""
    found = [f for f in data["findings"] if f["severity"] != "info"]
    critical = [f for f in found if f["severity"] == "critical"]
    if critical:
        return f"Most likely cause: {critical[0]['title']}."
    if found:
        return f"Nothing was found that stops the PC from starting. {len(found)} smaller problem" \
               f"{'s' if len(found) > 1 else ''} found."
    if not data["disks"]:
        return "No disk could be examined."
    if not data["systems"]:
        return "No fault was found, but no Windows or Linux system was found either."
    return "No fault was found."


def text(data: Dict, width: int = 78) -> str:
    import textwrap
    out = ["", verdict(data), ""]
    for s in data["systems"]:
        out.append(f"  System: {s['name']} on {s['volume']}")
    for d in data["disks"]:
        out.append(f"  Disk:   {d['name']} {d['model']} {human(d['size'])}".rstrip())
    out.append("")
    for f in data["findings"]:
        out.append(f"[{WORDS[f['severity']]}] {f['title']}")
        out.append(f"    Where: {f['target']}")
        for part in (f["detail"], f["why"], "What to do: " + f["advice"]):
            if part:
                out += textwrap.wrap(part, width, initial_indent="    ", subsequent_indent="    ")
        if f["result_of"]:
            out.append("    Probably a result of a problem above.")
        out.append("")
    out += [f"Note: {n}" for n in data["notes"]]
    return "\n".join(out)


def serial_lines(data: Dict) -> List[str]:
    lines = [f"REVIVE-FINDING: id={f['id']} severity={f['severity']} confidence={f['confidence']}"
             for f in data["findings"]]
    return lines + [f"REVIVE-DIAG: done count={len(data['findings'])} seconds={data['seconds']}"]


CSS = """
:root{color-scheme:light dark;--bg:#f6f7f9;--card:#fff;--ink:#1b1f24;--soft:#5b6470;--line:#d9dee5;
--critical:#b3261e;--warning:#8a5a00;--info:#2f5f98}
@media(prefers-color-scheme:dark){:root{--bg:#14171b;--card:#1d2126;--ink:#e8ebef;--soft:#a3acb8;--line:#343b44;
--critical:#ff8a80;--warning:#f0b64a;--info:#8ab8f0}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,sans-serif}
main{max-width:52rem;margin:0 auto;padding:2rem 1rem}h1{font-size:1.6rem;margin:0 0 .25rem}
h2{font-size:1.15rem;margin:2rem 0 .75rem}h3{font-size:1.05rem;margin:0}p{margin:.5rem 0}
.soft{color:var(--soft)}.card{background:var(--card);border:1px solid var(--line);border-radius:8px;
padding:1rem 1.1rem;margin:0 0 .8rem}.sev{font-weight:600;font-size:.85rem}
.critical{color:var(--critical)}.warning{color:var(--warning)}.info{color:var(--info)}
pre{white-space:pre-wrap;overflow-wrap:anywhere;margin:.3rem 0;font:13px/1.45 ui-monospace,monospace}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%}
td,th{text-align:left;padding:.35rem .7rem .35rem 0;border-bottom:1px solid var(--line);vertical-align:top}
summary{cursor:pointer}
"""


def to_html(data: Dict) -> str:
    e = lambda x: html.escape(str(x if x is not None else ""))      # noqa: E731
    when = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(data["started"]))
    p = ["<!DOCTYPE html><html lang=en><head><meta charset=utf-8>",
         "<meta name=viewport content='width=device-width,initial-scale=1'>",
         "<meta http-equiv=Content-Security-Policy content=\"default-src 'none'; style-src 'unsafe-inline'\">",
         f"<title>SystemRevive report {e(when)}</title><style>{CSS}</style></head><body><main>",
         f"<h1>{e(verdict(data))}</h1>",
         f"<p class=soft>SystemRevive {e(data['version'])}, {e(when)}. "
         + ("Nothing on the disks was changed.</p>" if data["read_only"] else
            "Some disks couldn't be locked against writing; those were not opened.</p>")]
    if data["findings"]:
        p.append("<h2>What was found</h2>")
    for f in data["findings"]:
        sure = "very likely" if f["confidence"] >= .9 else "likely" if f["confidence"] >= .7 else "possible"
        p.append(f"<section class=card><div class='sev {e(f['severity'])}'>{WORDS[f['severity']].capitalize()}, {sure}</div>"
                 f"<h3>{e(f['title'])}</h3><p class=soft>{e(f['target'])}</p>")
        if f["detail"]:
            p.append(f"<p>{e(f['detail'])}</p>")
        p.append(f"<p>{e(f['why'])}</p><p><strong>What to do:</strong> {e(f['advice'])}</p>")
        if f["result_of"]:
            p.append("<p class=soft>This is probably a result of another problem in this report.</p>")
        if f["evidence"]:
            p.append(f"<details><summary>Evidence ({e(f['id'])})</summary>")
            p += [f"<p class=soft>{e(v['source'])}</p><pre>{e(v['text'])}</pre>" for v in f["evidence"]]
            p.append("</details>")
        p.append("</section>")
    p.append("<h2>Systems</h2><div class='card scroll'><table><tr><th>Name<th>Where<th>Starts with</tr>")
    for s in data["systems"]:
        mode = {True: "UEFI", False: "BIOS"}.get(s["needs_uefi"], "unknown")
        p.append(f"<tr><td>{e(s['name'])}<td>{e(s['volume'])}<td>{mode}</tr>")
    p.append("</table></div><h2>Disks</h2>")
    for d in data["disks"]:
        health = ", ".join(f"{k} {v}" for k, v in d["health"].items())
        p.append(f"<div class='card scroll'><h3>{e(d['name'])} {e(d['model'])}</h3><p class=soft>{e(human(d['size']))}, "
                 f"{e(d['bus'])}, {e(d['table'])} partition table{'; ' + e(health) if health else ''}</p>"
                 "<table><tr><th>Part<th>Type<th>Label<th>Size</tr>")
        for v in d["volumes"]:
            p.append(f"<tr><td>{e(v['name'])}<td>{e(v['type'] or 'unknown')}{' (damaged)' if v['damaged'] else ''}"
                     f"<td>{e(v['label'])}<td>{e(human(v['size']))}</tr>")
        p.append("</table></div>")
    if data["notes"]:
        p.append("<h2>Notes</h2><ul>" + "".join(f"<li>{e(n)}</li>" for n in data["notes"]) + "</ul>")
    p.append("<details><summary>Commands that were run</summary><pre>")
    p += [e(f"{' '.join(c['argv'])}  -> {c['rc']}") + "\n" for c in data["commands"]]
    p.append("</pre></details></main></body></html>")
    return "".join(p)


def save(data: Dict, directory: str, stem: str = "report") -> List[str]:
    """Write report.html and report.json; returns the paths."""
    os.makedirs(directory, exist_ok=True)
    paths = []
    for ext, body in (("html", to_html(data)), ("json", json.dumps(data, indent=1, default=str))):
        path = os.path.join(directory, f"{stem}.{ext}")
        with open(path + ".tmp", "w", encoding="utf-8", errors="replace") as f:
            f.write(body)
            f.flush()
            os.fsync(f.fileno())
        os.replace(path + ".tmp", path)
        paths.append(path)
    return paths
