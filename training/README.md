# Fine-tuning

| File | What it is |
|---|---|
| `stories.txt` | Hand-written: what users say and what logs show, for every cause and for "unknown" |
| `harvest.py` | Breaks the test disks of `tests/faults`, scans them, and keeps findings and true cause |
| `stories/forum.jsonl` | Real forum posts and Microsoft support articles with the cause their answer proves; see below |
| `generate.py` | Mixes all of it, plus the knowledge base's texts, into questions in the exact form `revive/ai.py` asks |
| `val_cases.py` | The one text in eight that is never trained on, as cases for choosing between models |
| `train.py` | LoRA fine-tuning on one GPU, merged into the weights |

The Lite model in use was trained before `kb/windows-damage.md` was added. The examples quote the knowledge
base, so the commands below now give slightly different ones.

Nothing from `tests/ai/` may get in here; `generate.py` refuses to write data that contains it.
Whoever extends the stories shouldn't read `heldout.jsonl`, `heldout2.jsonl` or `forum.jsonl` there.

```sh
# 1. scans of broken disks (about half a minute)
docker run --rm --privileged --tmpfs /tmp:size=10g,exec -v "$PWD":/src -v systemrevive-fixtures:/fixtures \
  -w /src systemrevive-dev python3 training/harvest.py out/ai/scans.jsonl
# 2. examples
docker run --rm -v "$PWD":/src -w /src systemrevive-test \
  python3 training/generate.py out/ai/train.jsonl --count 4600 --seed 12 --unknown 0.45 \
  --scans out/ai/scans.jsonl --val out/ai/val.jsonl
# 3. training (BASE: the original weights from Hugging Face, see base in model/manifest.json)
python training/train.py BASE out/ai/train.jsonl out/train/model --seed 12 --save-memory --val out/ai/val.jsonl
# 4. to one small file; both tools are part of llama.cpp (build/llama.Containerfile)
python convert_hf_to_gguf.py out/train/model --outfile model-f16.gguf --outtype f16
llama-quantize model-f16.gguf model-Q4_K_M.gguf Q4_K_M
# 5. does it help? Compare with the model in use. Choose on these two sets only.
scripts/ai-eval.sh dev out/ai model-Q4_K_M.gguf
python training/val_cases.py out/ai/valcases.jsonl
scripts/ai-eval.sh ../../out/ai/valcases out/ai model-Q4_K_M.gguf
# 6. judge the chosen one, once
for set in heldout heldout2 forum; do scripts/ai-eval.sh $set out/ai model-Q4_K_M.gguf; done
```

## Real texts

`stories/forum.jsonl` comes from two places. Every entry names its page, authors and licence in `from`.

| Source | Licence | Got from |
|---|---|---|
| Super User, Ask Ubuntu, Unix & Linux Stack Exchange | CC BY-SA 2.5, 3.0 or 4.0, depending on the post's date | Stack Exchange's data dump of April 2024 on archive.org |
| Microsoft support articles (`articles.py`) | CC BY 4.0 | [MicrosoftDocs/SupportArticles-docs](https://github.com/MicrosoftDocs/SupportArticles-docs) |

The entries are shortened: only the sentences and output that show the fault, chosen by number, never reworded.
AI assistants read the posts and gave each the cause that its accepted answer proves, following `forum_brief.md`.
No person has checked their labels. Causes that a reader called debatable are left out.

```sh
python -I training/forum.py ...                       # posts about PCs that don't start, out of the archives
python training/forum_pick.py READ ... --parts 6      # a mix worth reading, as numbered sentences; --after for more later
python training/forum_check.py READ/part1.txt READ/labels1.jsonl
python training/forum_build.py READ ... --second      # one post in four is for testing: a second reader labels those
python training/forum_build.py READ ...               # writes stories/forum.jsonl and tests/ai/forum.jsonl
```
