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

`kb/*.md` holds 250 short articles, written for this project: Windows stop codes and
boot errors, Linux and GRUB messages, S.M.A.R.T. attributes, firmware and "what happened
just before". `revive/kb.py` looks for exact codes and on-screen texts first, then for words
(SQLite FTS5, BM25). The model gets the best four; without a model they're used directly.
[kb/README.md](../kb/README.md) explains the format.

`kb/windows-damage.md` covers damaged Windows files, the registry, failed updates and sign-in trouble,
with facts from Microsoft's support articles (CC BY 4.0, named in each entry). It's found only by exact
codes and texts. Found by similar words too, it pushed better notes aside. The test cases hardly ever
show these messages, so the scores below say nothing about how much it helps.

## How good is it?

Share of cases where the right cause came first, on three sets of cases the models were neither
trained nor chosen on:

- **Written cases**, 110 and 100: what users say, bare logs, both together, several findings at
  once, and cases where the right answer is "unknown". An AI assistant wrote them.
- **Forum posts**, 160: real posts from Super User, Ask Ubuntu and Unix & Linux Stack Exchange. In
  half of them (81) the post doesn't show the cause, so "unknown" is right.

| | Written, first set | Written, second set | Forum posts | Harmful |
|---|---|---|---|---|
| Rules and known on-screen texts (as in Phase 2) | 36% | 24% | 44% | 0 |
| Rules and knowledge search, no AI | 53% | 29% | 17% | 0 |
| Lite model before fine-tuning | 57% | 36% | 31% | 0 |
| Lite model, first fine-tuning | 66% | 50% | 28% | 0 |
| **Lite model** | **70%** | **58%** | **64%** | 0 |
| **Standard model** | **71%** | **51%** | **35%** | 0 |

"Harmful" counts repairs that would be recommended on a failing disk or without a fault. Without
the checks around it, the Lite model alone would have pointed to one in 2, 3 and 10 cases.

What the second fine-tuning changed, and what it didn't:

- It learned to say that it doesn't know. On forum posts that don't show the cause it now says so
  in 66 of 81 cases; before in 4, the Standard model in 11.
- It didn't get better at naming the cause. Where a forum post does show it, the Lite model finds
  it in 37 of 79 cases; before in 41, the Standard model in 45. These differences are within
  chance. On the written cases with a cause it went from 65 to 65 of 94 and from 42 to 46 of 85.
- When it says it's sure about a forum post it's right in 35 of 66 cases, before in 41 of 154. So
  a suggestion is still wrong about every second time there, which is why it's marked as a guess.

The Lite model beats rules with knowledge search on each set by more than chance (sign test over
the cases: p = 0.003 or less). Against the first fine-tuning only the forum result is beyond
chance (p < 0.0001; the written sets 0.56 and 0.17).

Expect a point or two of difference between runs. The first written set was scored several times
during the project, the other two once per model. An AI assistant decided which cause a forum
post shows, from its accepted answer; no person has checked that. The Lite model learned from other
posts of the same forums, labelled the same way, which favours it over the Standard model there.

The fine-tuned model isn't published yet. A build made elsewhere uses the untrained one.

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
1B dropped to 63%; the fine-tuned one now in use reached 87%. The others also ran before a bug was
fixed that could mix up the articles when several questions were asked at once, so treat
these numbers as a rough order.)

## What the Lite model was trained on

4,600 examples made by `training/generate.py`: hand-written texts, scans of disks broken on
purpose, the knowledge base, and a pool of 946 real texts from the three forums and Microsoft's
support articles. [training/README.md](../training/README.md) has the commands and sources.

The forum texts are under CC BY-SA 2.5, 3.0 or 4.0 and the articles under CC BY 4.0; every entry in
`training/stories/forum.jsonl` names its page, authors and licence. The base model is under
Apache-2.0. Whether a share-alike licence on training texts reaches the trained weights is legally
unsettled, so decide that before the model is published.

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

`tests/ai/dev.jsonl` (60 cases) is for tuning, and so are the texts `training/val_cases.py`
writes. `heldout.jsonl` (110), `heldout2.jsonl` (100) and `forum.jsonl` (160) aren't: don't read
them when you change prompts, articles or training data, and score only the model you have already
chosen, or their results mean nothing.
