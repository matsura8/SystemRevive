"""Searches the knowledge base (kb/*.md): exact codes, on-screen text, then words.

The articles are read into an SQLite FTS5 index in memory; for a few hundred
articles that takes milliseconds, so there's no index file to keep up to date.
"""
from __future__ import annotations

import glob
import os
import re
import sqlite3
import threading
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Dict, List, Tuple

from revive.causes import CAUSES

FOLDERS = ("/usr/share/systemrevive/kb", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "kb"))
# Words that say nothing about a fault. FTS weighs rare words higher, but in a small
# collection "my" can still look rare.
STOP = set("""a an and are as at be been but by can can't cant do does doesn't doesnt for from get gets go had has have i i'm if in
into is it it's its just me my no not now of on only or so some that the then there they this to up was we were what when which
will with won't wont you your after before since again anymore any all also am because
der die das ein eine und ist nicht mein meine ich mit nach auf el la los un una mi y no se es que le les un une mon ma et est ne pas je""".split())


@dataclass
class Article:
    title: str
    codes: Tuple[int, ...] = ()
    seen: Tuple[str, ...] = ()
    causes: Tuple[str, ...] = ()
    body: str = ""
    exact: bool = False                        # found by its codes and texts only, not by similar words
    score: float = field(default=0.0, compare=False)


def norm(s: str) -> str:
    return re.sub(r"[^\w]+", " ", s.lower()).strip()


def codes_in(text: str) -> List[int]:
    """0x7B, 0x0000007b, "c000000e" and "stop 7b" all count."""
    t = text.lower()
    out = [int(h, 16) for h in re.findall(r"0x0*([0-9a-f]{1,8})\b", t)]
    out += [int(h, 16) for h in re.findall(r"\b(c0[02][0-9a-f]{5})\b", t)]
    out += [int(h, 16) for h in re.findall(r"\b(?:stop|code|error|fehler|codigo|código|erreur)[: ]+(?:code )?0*([0-9a-f]{2,3})\b", t)
            if re.search(r"\d", h)]
    return list(dict.fromkeys(out))


def parse(text: str) -> List[Article]:
    out = []
    head, *blocks = re.split(r"^## ", text, flags=re.M)
    exact = bool(re.search(r"^match: exact$", head, re.M))
    for block in blocks:
        lines = block.strip().splitlines()
        meta, body = {}, []
        for line in lines[1:]:
            m = re.match(r"(codes|seen|cause):\s*(.*)$", line)
            if m and not body:
                meta[m.group(1)] = m.group(2)
            elif line.strip() and not line.startswith("source: "):        # credits, for readers of the file
                body.append(line.strip())
        out.append(Article(
            lines[0].strip(), tuple(int(c, 16) for c in re.findall(r"0x([0-9a-fA-F]+)", meta.get("codes", ""))),
            tuple(s.strip() for s in meta.get("seen", "").split(" | ") if s.strip()),
            tuple(c.strip() for c in meta.get("cause", "").split(",") if c.strip()), " ".join(body), exact))
    return out


@lru_cache(maxsize=1)
def articles() -> Tuple[Article, ...]:
    folder = next((f for f in FOLDERS if os.path.isdir(f)), "")
    out: List[Article] = []
    for path in sorted(glob.glob(os.path.join(folder, "*.md"))):
        if os.path.basename(path) != "README.md":
            with open(path, encoding="utf-8") as f:
                out += parse(f.read())
    # Every cause is an article too, so nothing in the catalogue is left out.
    out += [Article(c.title, (), c.symptoms, (c.id,), f"{c.why} {c.advice}") for c in CAUSES.values() if c.for_ai]
    return tuple(out)


LOCK = threading.Lock()                        # the AI warms up in a thread of its own


@lru_cache(maxsize=1)
def _index() -> sqlite3.Connection:
    db = sqlite3.connect(":memory:", check_same_thread=False)
    db.execute("CREATE VIRTUAL TABLE kb USING fts5(title, seen, body, tokenize='porter unicode61')")
    db.executemany("INSERT INTO kb(rowid, title, seen, body) VALUES (?,?,?,?)",
                   [(i, a.title, " | ".join(a.seen), a.body) for i, a in enumerate(articles()) if not a.exact])
    return db


def search(text: str, limit: int = 5) -> List[Article]:
    """Best articles first, with a score: 1 = the exact code or text, below 0.6 = related words."""
    want = norm(text)
    scores: Dict[int, float] = {}
    if len(want) < 2:
        return []
    codes = set(codes_in(text))
    for i, a in enumerate(articles()):
        s = 1.0 if codes & set(a.codes) else 0.0
        for seen in a.seen:
            n = norm(seen)
            if len(n) >= 5 and f" {n} " in f" {want} ":
                s = max(s, 0.8 + min(len(n), 40) / 200)          # longer texts are surer
            elif len(want) >= 8 and want in n:
                s = max(s, 0.75)
        if s:
            scores[i] = s
    words = [w for w in dict.fromkeys(want.split()) if w not in STOP and len(w) > 1][:40]
    if words:
        with LOCK:
            rows = _index().execute(
                "SELECT rowid, bm25(kb, 2.0, 3.0, 1.0) FROM kb WHERE kb MATCH ? ORDER BY 2 LIMIT 20",
                (" OR ".join('"' + w.replace('"', "") + '"' for w in words),)).fetchall()
        if rows:
            best = -rows[0][1] or 1.0
            for i, rank in rows:
                scores[i] = scores.get(i, 0) + 0.6 * (-rank / best) * min(1.0, best / 12)
    out = []
    for i, s in sorted(scores.items(), key=lambda x: -x[1])[:limit]:
        a = articles()[i]
        out.append(Article(a.title, a.codes, a.seen, a.causes, a.body, a.exact, round(s, 3)))
    return out


def causes_of_codes(text: str) -> List[str]:
    """Causes of the articles about the exact codes in the text, main cause first."""
    codes = set(codes_in(text))
    return list(dict.fromkeys(c for a in articles() if codes & set(a.codes) for c in a.causes))


def causes_for(text: str, limit: int = 4) -> List[Tuple[str, float]]:
    """Causes the best articles point to, strongest first."""
    votes: Dict[str, float] = {}
    for rank, a in enumerate(search(text, 6)):
        for place, c in enumerate(a.causes):
            votes[c] = votes.get(c, 0) + a.score / (1 + rank) / (1 + 0.7 * place)
    return sorted(votes.items(), key=lambda x: -x[1])[:limit]
