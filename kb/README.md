# Knowledge base

Original text written for this project (CC-BY-SA-4.0). `revive/kb.py` reads these files at
start and searches them; there is no index to build.

An article:

    ## Title
    codes: 0x7B, 0xc000000e          (optional: matched exactly, however they're written)
    seen: on-screen text | other text (optional)
    cause: id, id                    (causes from revive/causes.py, most likely first; may be empty)
    What it means and what to do, in a few plain sentences.

Rules: write from general technical knowledge and never copy vendor or forum text. Say what
is likely, not what is certain. Don't suggest a step that can lose data without saying so.
