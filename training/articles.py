#!/usr/bin/env python3
"""Picks Microsoft support articles about startup, disk and crash problems, in the form forum_pick.py uses.

    articles.py SupportArticles-docs-main > OUT.jsonl

https://github.com/MicrosoftDocs/SupportArticles-docs, text CC BY 4.0. The symptoms take the place of the question,
cause and solution that of the answer. Only the standard library, so it can run where the articles are.
"""
import glob
import json
import os
import re
import sys

WANT = re.compile(r"\bboot|(?:windows|computer|server|device|system)\b.{0,30}\b(?:start|restart|crash|hang|stops? responding)|start(?:up|ing)? (?:problem|issue|windows|error|fail)|stop (?:error|code)|"
                  r"blue screen|bug ?check|0xc00000|0x000000|black screen|\bbcd\b|bootmgr|winload|ntoskrnl|winre|recovery environment|registry .{0,20}corrupt|corrupt|chkdsk|"
                  r"\bdis[ck]s?\b|\bhdd|\bssd|event id (?:7|9|11|15|41|51|55|129|153|157)\b|bitlocker|recovery key|hibernat|fast startup|sata|ahci|partition|volume|ntfs|reboot|\bata\b|raid|ahci|memory error|whea", re.I)
AWAY = re.compile(r"hyper-v|cluster|iscsi|san\b|app-v|quota|dfs|vss|shadow|backup|wsus|pxe|printer|spooler|event viewer|service fails|active directory|domain|outlook|sysprep|tpm|deploy|azure|intune", re.I)
SYMPTOM, REASON = re.compile(r"symptom|^summary|^introduction|^issue|^problem|^scenario|error message", re.I), re.compile(r"cause|resol|solution|workaround|more information|how to fix|^fix|^step|mitigat", re.I)


def tidy(text):
    code = [c.strip() for c in re.findall(r"```\w*\n(.*?)```", text, re.S)]
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)|:::image.*?:::|<[^>\n]+>|\[!INCLUDE[^\]]*\]\([^)]*\)", " ", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    quoted = re.findall(r"^>\s*(?!\[!)(.+)$", text, re.M)
    text = re.sub(r"^>\s*\[!\w+\].*$|^>\s?|[*`]|^\s*[-+]\s+|^\s*\d+\.\s+", " ", text, flags=re.M)
    return re.sub(r"[ \t]+", " ", re.sub(r"\s*\n\s*", "\n", text)).strip(), code + (["\n".join(q.strip() for q in quoted)] if quoted else [])


def main():
    root, n = sys.argv[1], 0
    for path in sorted(glob.glob(os.path.join(root, "support", "windows*", "**", "*.md"), recursive=True)):
        if not os.path.isfile(path):
            continue
        raw = open(path, encoding="utf-8", errors="replace").read()
        head, _, body = raw.partition("\n---")[0], None, raw.partition("\n---")[2]
        title = (re.search(r"^title:\s*(.+)$", head, re.M) or [None, ""])[1].strip().strip("'\"")
        about = (re.search(r"^description:\s*(.+)$", head, re.M) or [None, ""])[1]
        if "/includes/" in path or not WANT.search(title) or AWAY.search(title):
            continue
        front, back, side = [], [], 0
        for part in re.split(r"^(?=#{1,4} )", body, flags=re.M):
            name = part.split("\n", 1)[0].lstrip("# ").strip()
            side = 1 if REASON.search(name) else 0 if SYMPTOM.search(name) else side
            (back if side else front).append(part if part[:1] != "#" else part.partition("\n")[2])
        text, code = tidy("\n".join(front))
        answer, answer_code = tidy("\n".join(back))
        text = re.sub(r"^This (?:article|step-by-step).*?(?:&nbsp;|\n|$)", "", text.replace("&nbsp;", " &nbsp;"), flags=re.S)
        text = re.sub(r"^\s*(?:(?:Windows|All)[^\n]{0,120}?&nbsp;|&nbsp;|\d{6,7}\s)+", "", text.replace("\xa0", " "))
        text = text.replace("&nbsp;", " ")
        text = re.sub(r"_(?:Applies to|Original).*?_ ?|^(?:Applies to|Original (?:product version|KB number)):.*$", "", text, flags=re.M).strip("_ \n")
        if len(text) < 80 or len(answer) < 40:
            continue
        n += 1
        rel = os.path.relpath(path, os.path.join(root, "support")).replace(os.sep, "/")[:-3]
        print(json.dumps({"id": f"microsoft-support/{n}", "url": "https://learn.microsoft.com/troubleshoot/" + rel, "title": title, "tags": [], "date": "", "score": 0,
                          "text": text[:4000], "code": code[:3], "author": "Microsoft", "license": "CC BY 4.0", "answer": answer[:2500],
                          "answer_code": answer_code[:2], "answer_author": "Microsoft"}))


if __name__ == "__main__":
    main()
