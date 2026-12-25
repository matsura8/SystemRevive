# Training texts

One file per area, one JSON object per line. `python training/check_stories.py training/stories/*.jsonl`
checks them. Original texts, CC-BY-SA-4.0. **Whoever writes here must not have read anything in
`tests/ai/` or any other test cases.**

{"cause":"linux.kernel.missing","said":"...","log":{"source":"boot screen","text":"line\nline"},"sure":"high","why":"..."}

`said` or `log` may be empty (`""`, `null`), not both. About half are only `said`, a quarter only
`log`, a quarter both, telling the same story.

- **said**: how people really write, 60 to 500 characters, mostly 120 to 300. They ramble, mention things that
  don't matter, get terms wrong, leave the important part to the end, or give half of it. Different
  people: a pupil, a pensioner, an office worker, a gamer, a technician writing notes; some with typing
  errors; about one in eight not in English (German, Spanish, French, Italian, Portuguese, Dutch, Polish).
  No more than a third quote the exact error text. Never the cause's title.
- **log**: real program output, 3 to 12 lines, exact format, with some harmless lines and different device names,
  versions and distributions. Sources such as `kernel log`, `system journal, last start`, `boot screen`,
  `smartctl`, `Windows event log`, `SrtTrail.txt`, `fdisk`, `efibootmgr`, `file check`, `crash record`.
- **Neighbours**: for causes that are easily confused, write pairs that differ in the detail that decides
  (a file that is missing or one that is damaged; the EFI partition or another partition; wrong ID or no
  disk at all). The model has to learn that detail.
- **sure**: `high` if the text settles it, `medium` if it's clearly the best guess, `low` if it's only a hint.
  About 60/28/12. If the text doesn't point to a cause at all, the cause is `unknown`.
- **why**: one plain sentence of 25 to 155 characters for the user: first the clue in *this* text, then what
  it means. "The kernel files were removed from /boot, so the menu has nothing to load." Not the
  same sentence twice. No commands, and not the words format, erase, wipe, delete, disable, download,
  call, phone, pay, turn off (the program filters them; "deleted" and "turned off" are fine).
- The right cause is the root cause: what must be dealt with first. A failing disk or bad memory comes
  before the damage it causes. If a message names the missing or damaged file, that file is the cause.
  `hw.disk.failing` needs signs from the disk itself.
- No template with words swapped. Every text its own situation.
