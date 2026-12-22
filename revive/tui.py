"""Full-screen result browser for the boot console (standard library only)."""
from __future__ import annotations

import curses
import textwrap
from typing import Dict, List, Tuple

from revive.report import WORDS, verdict

KEYS = "Up/Down select   Enter details   R scan again   S shell   B restart   P power off"


def lines_for(f: Dict, width: int) -> List[Tuple[str, bool]]:
    """(text, bold) lines of the detail view."""
    out: List[Tuple[str, bool]] = [(f["title"], True), (f["target"], False), ("", False)]
    parts = [("", f["detail"]), ("Why", f["why"]), ("What to do", f["advice"])]
    if f["result_of"]:
        parts.append(("", "This is probably a result of another problem in the list."))
    for head, body in parts:
        if body:
            if head:
                out.append((head, True))
            out += [(l, False) for l in textwrap.wrap(body, width)] + [("", False)]
    if f["evidence"]:
        out.append((f"Evidence ({f['id']})", True))
        for ev in f["evidence"]:
            out += [(l, False) for l in textwrap.wrap(ev["source"] + ":", width)]
            for raw in ev["text"].splitlines():
                out += [("  " + l, False) for l in textwrap.wrap(raw, width - 2)]
    return out


def _put(win, y: int, x: int, text: str, attr: int = 0) -> None:
    h, w = win.getmaxyx()
    if 0 <= y < h and x < w - 1:
        try:
            win.addnstr(y, x, text, w - x - 1, attr)
        except curses.error:
            pass


def _screen(win, data: Dict, saved: str) -> str:
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    colors = {}
    if curses.has_colors():
        curses.start_color()
        curses.use_default_colors()
        for i, (sev, c) in enumerate((("critical", curses.COLOR_RED), ("warning", curses.COLOR_YELLOW),
                                      ("info", curses.COLOR_CYAN)), 1):
            curses.init_pair(i, c, -1)
            colors[sev] = curses.color_pair(i) | curses.A_BOLD
    items, pos, detail, scroll = data["findings"], 0, False, 0
    while True:
        win.erase()
        h, w = win.getmaxyx()
        _put(win, 0, 1, f"SystemRevive {data['version']}", curses.A_BOLD)
        head = textwrap.wrap(verdict(data), max(w - 4, 20))
        for i, line in enumerate(head):
            _put(win, 2 + i, 1, line, curses.A_BOLD)
        top, room = 3 + len(head), h - 6 - len(head)
        if detail and items:
            body = lines_for(items[pos], min(max(w - 4, 20), 96))
            scroll = max(0, min(scroll, len(body) - room))
            for i, (line, bold) in enumerate(body[scroll:scroll + room]):
                _put(win, top + i, 2, line, curses.A_BOLD if bold else 0)
        else:
            if not items:
                names = ", ".join(s["name"] for s in data["systems"]) or "none"
                _put(win, top, 2, f"Systems found: {names}")
            first = max(0, pos - room // 2 + 1)
            for i, f in enumerate(items[first:first + room // 2]):
                y, on = top + 2 * i, first + i == pos
                _put(win, y, 1, ">" if on else " ", curses.A_BOLD)
                _put(win, y, 3, f"{WORDS[f['severity']]:8}", colors.get(f["severity"], curses.A_BOLD))
                _put(win, y, 12, f["title"], curses.A_REVERSE if on else 0)
                _put(win, y + 1, 12, f["target"], curses.A_DIM)
        _put(win, h - 2, 1, saved)
        _put(win, h - 1, 1, "Up/Down scroll   Esc or Q back" if detail else KEYS, curses.A_REVERSE)
        win.refresh()
        key = win.getch()
        if detail:
            if key in (27, ord("q"), ord("Q"), curses.KEY_LEFT, curses.KEY_BACKSPACE, 10, 13):
                detail = False
            elif key in (curses.KEY_DOWN, ord("j"), ord(" "), curses.KEY_NPAGE):
                scroll += 1 if key in (curses.KEY_DOWN, ord("j")) else room - 1
            elif key in (curses.KEY_UP, ord("k"), curses.KEY_PPAGE):
                scroll -= 1 if key in (curses.KEY_UP, ord("k")) else room - 1
        elif key in (curses.KEY_DOWN, ord("j")):
            pos = min(pos + 1, max(len(items) - 1, 0))
        elif key in (curses.KEY_UP, ord("k")):
            pos = max(pos - 1, 0)
        elif key in (10, 13, curses.KEY_ENTER, curses.KEY_RIGHT) and items:
            detail, scroll = True, 0
        elif key in (ord("r"), ord("R")):
            return "rescan"
        elif key in (ord("s"), ord("S")):
            return "shell"
        elif key in (ord("b"), ord("B")):
            return "reboot"
        elif key in (ord("p"), ord("P")):
            return "poweroff"


def show(data: Dict, saved: str = "") -> str:
    """Returns rescan | shell | reboot | poweroff."""
    import os
    os.environ.setdefault("ESCDELAY", "50")
    return curses.wrapper(_screen, data, saved)
