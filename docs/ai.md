# The AI

A small language model on the stick helps where the checks alone can't decide: several
faults at once, logs no rule understands, or what you type in your own words. It runs on
the PC's processor, offline. It never decides about a repair.

## Using it

- After the diagnosis, the AI is asked by itself if there's something to weigh: two or more
  serious faults, an unsure finding, or logs that say "something failed" without a reason.
  If one clear fault was found, or nothing at all, it isn't asked.
- Press `T` in the results and type the message on the screen, or what happened before.
- In the shell: `revive scan --ai --said "it stopped after I changed raid to ahci"`, or
  `revive explain --ai "blue screen after cloning"`.

What it suggests without a check having confirmed it is marked **MAYBE**, with the evidence
it cites, and says so in the report.

| Memory | Model |
|---|---|
| less than 2 GB | none: rules and knowledge search only, and the report says so |
| 2 to 6 GB | `lite.gguf`: Granite 4.0 1B, fine-tuned for this project (1.0 GB) |
| 6 GB or more | `standard.gguf`: Qwen3.5 4B, unchanged (2.7 GB) |

## What keeps it in check

Everything below is in `revive/ai.py`, and tested in `tests/unit/test_ai.py` with a
stand-in model that gives wrong, broken and malicious answers.

1. **Rules first.** The model gets numbered evidence the checks collected, plus your words.
2. **Closed answers.** A grammar only lets it pick one of the causes in `revive/causes.py` or
   "unknown", and evidence numbers that exist. The answer is checked again afterwards. Anything
   odd, and the rules' own order is used.
3. **It can't overrule a finding.** A serious fault a check confirmed stays on top; the model
   may only order several of them. A failing disk always comes first. If you typed a known
   error code and the model names something that code doesn't stand for, the code wins.
4. **It doesn't choose repairs.** `recommended_playbooks` is worked out from confirmed
   findings, and is empty while a disk is failing. Repairs still go through the trial copy,
   the second diagnosis and your consent ([repair.md](repair.md)).
5. **Its words are filtered.** A sentence with a command, a link, or words such as "format"
   or "delete" is replaced by the project's own text for that cause. Logs may contain text
   that tries to give the AI instructions; the worst it can achieve is a wrong MAYBE.
6. **Offline.** `llama-server` listens on 127.0.0.1 with a random key, runs as an unprivileged
   user without any capabilities, and is started with `--offline`.

## Knowledge base

`kb/*.md` holds more than 200 short articles, written for this project: Windows stop codes and
boot errors, Linux and GRUB messages, S.M.A.R.T. attributes, firmware and "what happened
just before". `revive/kb.py` looks for exact codes and on-screen texts first, then for words
(SQLite FTS5, BM25). The model gets the best four; without a model they're used directly.
[kb/README.md](../kb/README.md) explains the format.

## How good is it?

Share of cases where the right cause came first. 110 held-out cases: what users say, bare
logs, both together, several findings at once, and cases where the right answer is
"unknown". "Harmful" counts repairs that would be recommended on a failing disk or without
a fault.

| | Right first | Among the first three | Harmful |
|---|---|---|---|
| Rules and known on-screen texts (as in Phase 2) | 36% | 48% | 0 |
| Rules and knowledge search, no AI | 53% | 78% | 0 |
| Lite model before fine-tuning, earlier prompt | 61% | 75% | 0 |
| Lite model before fine-tuning | 57% | 75% | 0 |
| **Lite model** | **66%** | 80% | 0 |
| Standard model, earlier prompt | 68% | 78% | 0 |
| **Standard model** | **71%** | 82% | 0 |

Both are better than no AI by more than chance (sign test over the cases: p = 0.01 and
0.0005). They're still wrong in about three of ten unclear cases, which is why their
suggestions are marked as guesses. Without the checks around it, the model alone would have
pointed to a wrong repair in 4 of the 110 cases, on a failing disk or without a fault. Its
weakest side is admitting that it doesn't know (8 and 10 of 16).

Expect a point or two of difference between runs: a second run of the Lite model gave 68% and
82%. The disk asks the model only when it's needed; scored that way the results are the same.

The held-out cases were scored twice, once per prompt; the prompt and the models were chosen
on the development cases.

The fine-tuned model isn't published yet. A build made elsewhere uses the untrained one: it
puts the right cause first a little more often than no AI (57% to 53%), but names it among
the first three less often (75% to 78%).

Time for an answer on 4 cores of a Ryzen 9 5950X, once with full and once with half the
processor time (a rough stand-in for a 4-core PC from 2015; no such PC was tested):

| | Load and prepare (during the diagnosis) | Answer |
|---|---|---|
| Lite | 10 s, half speed 17 s | 4 s, half speed 8 s |
| Standard | 20 s, half speed 38 s | 11 s, half speed 20 s |

Reading the model from a slow stick comes on top.

All eight candidates on the 60 development cases, untrained: Qwen3.5 4B 88%, Qwen3.5 2B
77%, Granite 4.0 1B 75%, Phi-4-mini 75%, Ministral 3 3B 70%, SmolLM3 3B 70%, Granite 4.2 3B
63%, Qwen3 1.7B 50%; rules and search 58%. (Phi-4-mini and SmolLM3 were scored with the
final prompt, the others with the one before it. With the final prompt the untrained Granite
1B dropped to 63% and the fine-tuned one reached 83%. The others also ran before a bug was
fixed that could mix up the articles when several questions were asked at once, so treat
these numbers as a rough order.)

## Building

`scripts/build.ps1` (or `make iso`) builds llama.cpp from a pinned release, downloads the
edition's models from the addresses in `model/manifest.json` and checks their SHA-256.
`-NoAI` (or `make iso AI=`) leaves it all out. The models are plain files in `/models` on
the stick; only the parts in use are read into memory.

## Measuring

```sh
docker run --rm -v "$PWD":/src systemrevive-llama python3 model/evaluate.py --set dev     # rules only
scripts/ai-eval.sh dev out/ai Qwen3.5-4B-Q4_K_M.gguf      # with models
make test-ai                                               # release gate, held-out cases
```

`tests/ai/dev.jsonl` (60 cases) is for tuning. `tests/ai/heldout.jsonl` (110 cases) isn't:
don't read it when you change prompts, articles or training data, or its result means
nothing. Both were written by an AI assistant that only knew the list of causes, so they
are no substitute for reports from real users.
