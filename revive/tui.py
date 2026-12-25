"""Full-screen result browser for the boot console (standard library only)."""
from __future__ import annotations

import curses
import textwrap
import time
from typing import Dict, List, Tuple

from revive.report import WORDS, ai_text, hints, repair_text, verdict

UNLOCK_KEY = "K unlock  "
KEYS = "Enter open  T tell  C check all  R again  S shell  B restart  P off"
REPAIR_KEYS = "F repair  U undo  "
WINDOWS_KEY = "W Windows' tools  "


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


def _screen(win, data: Dict, saved: str, repairs: bool) -> str:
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
    items, pos, detail, scroll = data["findings"] + hints(data), 0, False, 0
    while True:
        win.erase()
        h, w = win.getmaxyx()
        _put(win, 0, 1, f"SystemRevive {data['version']}", curses.A_BOLD)
        head = textwrap.wrap(verdict(data), max(w - 4, 20))
        for line in ai_text(data) + repair_text(data)[:max(h - 14, 0)]:
            head += textwrap.wrap(line, max(w - 4, 20), subsequent_indent="    ")
        head = head[:max(h - 10, 1)]
        for i, line in enumerate(head):
            _put(win, 2 + i, 1, line, curses.A_BOLD)
        keys = (REPAIR_KEYS + (WINDOWS_KEY if data.get("windows_tools") else "") if repairs else "") + (UNLOCK_KEY if data.get("locked") else "") + KEYS
        bar = ["Up/Down scroll   Esc or Q back"] if detail else textwrap.wrap(keys.replace(" ", "\0").replace("\0\0", "  "), max(w - 3, 20))
        bar = [b.replace("\0", " ") for b in bar]
        top, room = 3 + len(head), h - 5 - len(head) - len(bar)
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
        _put(win, h - 1 - len(bar), 1, saved)
        for i, line in enumerate(bar):
            _put(win, h - len(bar) + i, 1, line, curses.A_REVERSE)
        win.refresh()
        key = win.getch()
        if detail:
            if key in (27, ord("q"), ord("Q"), curses.KEY_LEFT, curses.KEY_BACKSPACE, 10, 13):
                detail = False
            elif key in (curses.KEY_DOWN, ord("j"), ord(" "), curses.KEY_NPAGE):
                scroll += 1 if key in (curses.KEY_DOWN, ord("j")) else room - 1
            elif key in (curses.KEY_UP, ord("k"), curses.KEY_PPAGE):
                scroll -= 1 if key in (curses.KEY_UP, ord("k")) else room - 1
        elif key == curses.KEY_DOWN:
            pos = min(pos + 1, max(len(items) - 1, 0))
        elif key == curses.KEY_UP:
            pos = max(pos - 1, 0)
        elif key in (10, 13, curses.KEY_ENTER, curses.KEY_RIGHT) and items:
            detail, scroll = True, 0
        elif key in (ord("f"), ord("F")) and repairs:
            return "repair"
        elif key in (ord("u"), ord("U")) and repairs:
            return "undo"
        elif key in (ord("w"), ord("W")) and repairs and data.get("windows_tools"):
            return "windows"
        elif key in (ord("k"), ord("K")) and data.get("locked"):
            return "unlock"
        elif key in (ord("t"), ord("T")):
            return "tell"
        elif key in (ord("c"), ord("C")):
            return "everything"
        elif key in (ord("r"), ord("R")):
            return "rescan"
        elif key in (ord("s"), ord("S")):
            return "shell"
        elif key in (ord("b"), ord("B")):
            return "reboot"
        elif key in (ord("p"), ord("P")):
            return "poweroff"


def show(data: Dict, saved: str = "", repairs: bool = False) -> str:
    """Returns rescan | everything | unlock | repair | undo | windows | tell | shell | reboot | poweroff."""
    import os
    os.environ.setdefault("ESCDELAY", "50")
    return curses.wrapper(_screen, data, saved, repairs)


def _ask(win, title: str, lines: List[str], word: str, seconds: int, what: str, yes: str) -> bool:
    end, typed, scroll = time.monotonic() + seconds, "", 0
    win.timeout(250 if seconds else -1)
    while True:
        win.erase()
        h, w = win.getmaxyx()
        body = [x for l in lines for x in (textwrap.wrap(l, max(w - 4, 20), subsequent_indent="     ") or [""])]
        scroll = max(0, min(scroll, len(body) - (h - 6)))
        _put(win, 0, 1, title, curses.A_BOLD)
        for i, line in enumerate(body[scroll:scroll + h - 6]):
            _put(win, 2 + i, 2, line, curses.A_BOLD if line.lstrip().startswith("!") else 0)
        if len(body) > h - 6:
            _put(win, h - 3, 1, "Up/Down: more text", curses.A_DIM)
        left = int(end - time.monotonic()) + 1
        if seconds:
            text = f"{what} in {max(left, 0)} seconds. Press any key to stop it."
        elif word:
            text = f"Type {word} and press Enter to {yes}. Esc: don't.   > {typed}"
        else:
            text = f"Y: {yes}   N: don't"
        _put(win, h - 1, 1, text, curses.A_REVERSE)
        win.refresh()
        key = win.getch()
        if key == curses.KEY_RESIZE:
            continue
        if seconds:
            if key != -1:
                return False
            if left <= 0:
                return True
        elif key in (curses.KEY_DOWN, curses.KEY_NPAGE):
            scroll += 1 if key == curses.KEY_DOWN else h - 7
        elif key in (curses.KEY_UP, curses.KEY_PPAGE):
            scroll -= 1 if key == curses.KEY_UP else h - 7
        elif key == 27 or (not word and key in (ord("n"), ord("N"))):
            return False
        elif not word:
            if key in (ord("y"), ord("Y")):
                return True
        elif key in (10, 13, curses.KEY_ENTER):
            if typed == word:
                return True
            typed = ""
        elif key in (8, 127, curses.KEY_BACKSPACE):
            typed = typed[:-1]
        elif 32 <= key < 127:
            typed = (typed + chr(key))[-12:]


def ask(title: str, lines: List[str], word: str = "", seconds: int = 0, what: str = "Writing starts",
        yes: str = "write this to the disk") -> bool:
    """Show what would be written. With `seconds`, silence means yes and any key no;
    otherwise the user must press Y, or type `word`."""
    import os
    os.environ.setdefault("ESCDELAY", "50")
    return curses.wrapper(_ask, title, lines, word, seconds, what, yes)


def _tell(win, title: str, lines: List[str], secret: bool = False) -> str:
    curses.curs_set(1)
    text, hidden = "", secret
    while True:
        win.erase()
        h, w = win.getmaxyx()
        _put(win, 0, 1, title, curses.A_BOLD)
        y = 2
        for line in lines:
            for part in textwrap.wrap(line, max(w - 4, 20)) or [""]:
                _put(win, y, 1, part)
                y += 1
        # A recovery key has to be compared with the paper, so its digits are shown. Passwords aren't.
        plain = not hidden or (text and all(c.isdigit() or c in "- " for c in text) and len(text) > 5)
        shown = textwrap.wrap((text if plain else "*" * len(text)) + "_", max(w - 6, 20), drop_whitespace=False)[-max(h - y - 4, 1):]
        for i, part in enumerate(shown):
            _put(win, y + 1 + i, 3, part, curses.A_BOLD)
        _put(win, h - 1, 1, "Enter go on   Esc back" + ("   Tab show or hide" if secret else ""), curses.A_REVERSE)
        win.refresh()
        try:
            key = win.get_wch()
        except curses.error:
            continue
        if key in ("\n", "\r", curses.KEY_ENTER):
            return text if secret else text.strip()
        if key == "\x1b":
            return ""
        if key == "\t" and secret:
            hidden = not hidden
        elif key in (curses.KEY_BACKSPACE, "\x7f", "\b"):
            text = text[:-1]
        elif isinstance(key, str) and key.isprintable() and len(text) < 600:
            text += key


def tell(title: str, lines: List[str], secret: bool = False) -> str:
    """A line of text from the user, "" if they went back. secret: a password or key."""
    import os
    os.environ.setdefault("ESCDELAY", "50")
    return curses.wrapper(_tell, title, lines, secret)
