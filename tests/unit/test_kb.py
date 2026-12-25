"""The knowledge base: complete, consistent, searchable."""
import re

import pytest

from revive import kb
from revive.causes import CAUSES, STOP_CODES


def own():
    return kb.articles()[:len(kb.articles()) - sum(c.for_ai for c in CAUSES.values())]


def test_size_and_shape():
    assert len(own()) >= 200
    titles = [a.title for a in own()]
    assert len(set(titles)) == len(titles)
    for a in own():
        assert 60 <= len(a.body) <= 480, (a.title, len(a.body))
        assert a.seen or a.codes, a.title
        assert not set(a.causes) - set(CAUSES), a.title


def test_every_known_stop_code_has_an_article():
    known = {c for a in own() for c in a.codes}
    assert not [hex(c) for c in STOP_CODES if c not in known]


def test_every_code_is_explained_once():
    codes = [c for a in own() for c in a.codes]
    assert len(codes) == len(set(codes))


def test_no_dangerous_advice():
    for a in own():
        assert not re.search(r"https?://|\bformat it\b(?<!Don't format it)|bootrec|diskpart|rm -|mkfs", a.body.replace("Don't format it", "")), a.title


@pytest.mark.parametrize("text, title", [
    ("0x7b", "INACCESSIBLE_BOOT_DEVICE"), ("STOP: 0x0000007B (0xFFFFF880009A9928)", "INACCESSIBLE_BOOT_DEVICE"),
    ("it said c000000f", "0xc000000f"), ("stop code 7b", "INACCESSIBLE_BOOT_DEVICE"), ("Fehler 0xc000000e", "0xc000000e"),
    ("grub rescue>", "grub rescue"), ("my hard drive makes a clicking noise", "Clicking"),
    ("Kernel panic - not syncing: VFS: Unable to mount root fs on unknown-block(0,0)", "unable to mount root"),
])
def test_finds(text, title):
    assert title in kb.search(text)[0].title, [a.title for a in kb.search(text)]


@pytest.mark.parametrize("text, title", [
    ("Status: 0xc00000ba", "critical system driver"), ("error 0x80073712 when updating", "component store"),
    ("Windows Resource Protection found corrupt files but was unable to fix some of them.", "System File Checker"),
    ("File: \\Windows\\System32\\config\\system Status: 0xc000014c", "registry file"),
    ("it keeps booting into safe mode", "Safe Mode"), ("installed CrowdStrike yesterday", "Security software"),
])
def test_finds_messages_about_damage(text, title):
    assert title in " | ".join(a.title for a in kb.search(text, 4))      # the AI gets four


def test_exact_articles_are_not_found_by_similar_words():
    assert [a for a in own() if a.exact]
    hits = kb.search("bought a bigger drive, copied everything over, now a blue page says my pc needs repairing", 20)
    assert hits and not [a.title for a in hits if a.exact]


def test_credits_are_not_shown():
    assert not [a.title for a in own() if "source:" in a.body or "windows-server/" in a.body]


def test_nonsense_scores_low():
    assert not [a for a in kb.search("my cat sat on the windowsill") if a.score > 0.5]
    assert kb.search("") == []
    assert kb.search('"; DROP TABLE kb; -- * OR NEAR(') is not None


def test_search_from_several_threads():
    from concurrent.futures import ThreadPoolExecutor
    texts = [f"{w} disk error after update" for w in ("grub", "windows", "fstab", "clicking", "raid", "bitlocker", "clone", "battery")] * 40
    alone = [[a.title for a in kb.search(t)] for t in texts]
    with ThreadPoolExecutor(8) as pool:
        assert list(pool.map(lambda t: [a.title for a in kb.search(t)], texts)) == alone
