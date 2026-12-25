"""Turns a finished scan into text, HTML, JSON and serial lines."""
from __future__ import annotations

import html
import json
import os
import time
from typing import Dict, List

from revive.storage import human

WORDS = {"critical": "PROBLEM", "warning": "WARNING", "info": "NOTE", "hint": "MAYBE"}


def hints(data: Dict) -> List[Dict]:
    """Likely causes no check confirmed, in the form of findings."""
    ai = data.get("ai") or {}
    by = "The AI's guess" if ai.get("by") == "ai" else "Matches what you described"
    return [{"id": h["cause_id"], "severity": "hint", "confidence": h["confidence"], "title": h["title"],
             "target": f"{by}; no check has confirmed it", "detail": h["explanation"] if h["explanation"] != h["why"] else "",
             "why": h["why"], "advice": h["advice"], "result_of": None, "evidence": h["evidence"]}
            for h in ai.get("hypotheses", []) if not h["confirmed"] and h["confidence"] >= 0.3]


def ai_text(data: Dict) -> List[str]:
    """What the AI adds to the confirmed findings, and what it would like to know."""
    ai, out = data.get("ai") or {}, []
    if ai.get("said") and not ai.get("hypotheses"):
        out.append(ai.get("note") or "What you described doesn't point to a known cause.")
    if ai.get("by") == "ai":
        serious = [f for f in data["findings"] if f["severity"] == "critical"]
        top = next((h for h in ai["hypotheses"] if h["confirmed"]), None)
        if top and len(serious) > 1:
            out.append(f"Deal with this first: {top['title']}. {top['explanation']}")
    if ai.get("question") and not ai.get("note"):
        out.append(f"It would help to know: {ai['question']}")
    return out


def repaired(data: Dict) -> List[Dict]:
    """The repairs that were written to the disks."""
    r = data.get("repairs") or {}
    return r.get("steps", []) if r.get("applied") else []


def verdict(data: Dict) -> str:
    """One sentence that answers "what's wrong with my PC?"."""
    done, handed = repaired(data), data.get("handoff") or {}
    if handed.get("waiting"):
        return "Windows' own repair tools haven't run yet."
    if handed.get("results") and not any(f["severity"] == "critical" for f in data["findings"]):
        if all(x["ok"] for x in handed["results"]):
            return "Windows' own repair tools are done. Nothing was found that stops the PC from starting. Remove the stick and restart."
        return "Windows' own repair tools are done, but couldn't repair everything."
    if done:
        left = [f for f in data["findings"] if f["severity"] == "critical"]
        what = f"{len(done)} repair{'s' if len(done) > 1 else ''} made"
        return f"{what}, but a problem is left: {left[0]['title']}." if left else \
            f"{what}. Nothing else was found that stops the PC from starting. Remove the stick and restart."
    found = [f for f in data["findings"] if f["severity"] != "info"]
    critical = [f for f in found if f["severity"] == "critical"]
    if critical:
        return f"Most likely cause: {critical[0]['title']}."
    maybe = hints(data)
    if maybe:
        return f"No check found what stops the PC. Going by {'what you described' if data['ai']['said'] else 'the logs'}, " \
               f"it may be this: {maybe[0]['title']}."
    if found:
        return f"Nothing was found that stops the PC from starting. {len(found)} smaller problem" \
               f"{'s' if len(found) > 1 else ''} found."
    if not data["disks"]:
        return "No disk could be examined."
    if not data["systems"]:
        return "No fault was found, but no Windows or Linux system was found either."
    return "No fault was found."


def repair_text(data: Dict) -> List[str]:
    r = data.get("repairs") or {}
    out = []
    if data.get("handoff"):
        from revive.handoff import report_lines
        out += report_lines(data["handoff"])
    if r.get("steps"):
        out.append("Repairs that were made:" if r["applied"] else "Repairs that worked on a trial copy (nothing was written):")
        for i, s in enumerate(r["steps"], 1):
            out.append(f"  {i}. {s['title']} ({s['target']})")
            out += [f"     - {t}" for t in s["done"]] + [f"     ! {t}" for t in s["warnings"]]
    if r.get("failed"):
        out.append("Not repaired:")
        out += [f"  - {f['title']} ({f['target']}): {f['why']}" for f in r["failed"]]
    if r.get("problem"):
        out.append(f"  {r['problem']}")
    if r.get("undo"):
        out.append(f"To take the repairs back: revive undo    (backup: {r['undo']})")
    return out + [""] if out else []


def text(data: Dict, width: int = 78) -> str:
    import textwrap
    out = ["", verdict(data), ""] + ai_text(data) + repair_text(data)
    for s in data["systems"]:
        out.append(f"  System: {s['name']} on {s['volume']}")
    for m in data.get("media") or []:
        out.append(f"  Windows files for repairs: {m['name']} ({m['windows']}, build {m['build']}, {m['languages']})")
    for d in data["disks"]:
        out.append(f"  Disk:   {d['name']} {d['model']} {human(d['size'])}".rstrip())
    out.append("")
    for f in data["findings"] + hints(data):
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
    r = data.get("repairs") or {}
    lines = [f"REVIVE-REPAIR: playbook={s['playbook']} cause={s['cause']} risk={s['risk']} applied={int(r['applied'])}"
             for s in r.get("steps", [])]
    lines += [f"REVIVE-HANDOFF: task={x['task']} ok={int(x['ok'])} code={x['code']}" for x in (data.get("handoff") or {}).get("results", [])]
    lines += [f"REVIVE-MEDIA: build={m['build']} arch={m['arch']}" for m in data.get("media") or []]
    lines += [f"REVIVE-REFUSED: id={f['id']}" for f in r.get("failed", [])]
    lines += [f"REVIVE-FINDING: id={f['id']} severity={f['severity']} confidence={f['confidence']}"
             for f in data["findings"]]
    lines += [f"REVIVE-NOTE: {n}"[:300] for n in data["notes"][:10]]
    ai = data.get("ai")
    if ai:
        top = ai["hypotheses"][0]["cause_id"] if ai["hypotheses"] else "unknown"
        lines.append(f"REVIVE-AI: by={ai['by']} top={top} seconds={ai['seconds']} why={ai['why_rules'] or '-'}")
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
.critical{color:var(--critical)}.warning{color:var(--warning)}.info,.hint{color:var(--info)}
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
         + ("The repairs below were written to the disks; the old contents were saved first.</p>" if repaired(data) else
            "Nothing on the disks was changed.</p>" if data["read_only"] else
            "Some disks couldn't be locked against writing; those were not opened.</p>")]
    r = data.get("repairs") or {}
    if r.get("steps"):
        p.append("<h2>Repairs made</h2>" if r["applied"] else "<h2>Repairs that worked on a trial copy (not written)</h2>")
        for s in r["steps"]:
            p.append(f"<section class=card><h3>{e(s['title'])}</h3><p class=soft>{e(s['target'])}</p><ul>"
                     + "".join(f"<li>{e(t)}</li>" for t in s["done"])
                     + "".join(f"<li><strong>{e(t)}</strong></li>" for t in s["warnings"]) + "</ul></section>")
        if r.get("undo"):
            p.append(f"<p class=soft>To take them back, start SystemRevive again and press U before the PC has been used, or run "
                     f"<code>revive undo</code>. Backup: {e(r['undo'])}</p>")
    if r.get("problem"):
        p.append(f"<p>{e(r['problem'])}</p>")
    if r.get("failed"):
        p.append("<h2>Not repaired</h2><ul>" + "".join(
            f"<li>{e(f['title'])} <span class=soft>({e(f['target'])})</span>: {e(f['why'])}</li>" for f in r["failed"]) + "</ul>")
    p += [f"<p>{e(t)}</p>" for t in ai_text(data)]
    if data["findings"]:
        p.append("<h2>Still there after the repairs</h2>" if repaired(data) else "<h2>What was found</h2>")
    for i, f in enumerate(data["findings"] + hints(data)):
        if i == len(data["findings"]):
            p.append("<h2>What it may also be</h2><p class=soft>" + (
                "Suggested by the AI on this stick, which can be wrong. " if data["ai"]["by"] == "ai" else "Found by comparing texts. ")
                + "No check confirmed these, and they were not used for repairs.</p>")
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
    p.append("</table></div>")
    p += [f"<p class=soft>Windows files for repairs: {e(m['name'])} ({e(m['windows'])}, build {e(m['build'])}, {e(m['languages'])})</p>"
          for m in data.get("media") or []]
    p.append("<h2>Disks</h2>")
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
    p += [e(f"{' '.join(c['argv'])}  -> {c['rc']}") + "\n" for c in data["commands"] + r.get("commands", [])]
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
