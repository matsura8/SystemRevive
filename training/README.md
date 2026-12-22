# Fine-tuning

| File | What it is |
|---|---|
| `stories.txt` | Hand-written: what users say and what logs show, for every cause and for "unknown" |
| `harvest.py` | Breaks the test disks of `tests/faults`, scans them, and keeps findings and true cause |
| `generate.py` | Mixes both, plus the knowledge base's texts, into questions in the exact form `revive/ai.py` asks |
| `train.py` | LoRA fine-tuning on one GPU, merged into the weights |

Nothing from `tests/ai/` may get in here; `generate.py` refuses to write data that contains it.
Whoever extends the stories shouldn't read `tests/ai/heldout.jsonl`.

```sh
# 1. scans of broken disks (about half a minute)
docker run --rm --privileged --tmpfs /tmp:size=10g,exec -v "$PWD":/src -v systemrevive-fixtures:/fixtures \
  -w /src systemrevive-dev python3 training/harvest.py out/ai/scans.jsonl
# 2. examples
docker run --rm -v "$PWD":/src -w /src systemrevive-test \
  python3 training/generate.py out/ai/train.jsonl --count 4000 --seed 11 --scans out/ai/scans.jsonl
# 3. training (BASE: the original weights from Hugging Face, see base in model/manifest.json)
python training/train.py BASE out/ai/train.jsonl out/train/model --save-memory
# 4. to one small file; both tools are part of llama.cpp (build/llama.Containerfile)
python convert_hf_to_gguf.py out/train/model --outfile model-f16.gguf --outtype f16
llama-quantize model-f16.gguf model-Q4_K_M.gguf Q4_K_M
# 5. does it help? Compare with the untrained model before using it.
scripts/ai-eval.sh dev out/ai model-Q4_K_M.gguf
```
