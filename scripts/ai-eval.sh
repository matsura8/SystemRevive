#!/bin/bash
# Scores models one after the other, eight questions at a time on all cores (models side by
# side fight over the memory). Answers are what counts here; use --slots 1 --threads 4 for speed.
#   scripts/ai-eval.sh dev|heldout FOLDER model.gguf ...
set -u
set_name=$1 dir=$2; shift 2
mkdir -p "$dir"
for m in "$@"; do
  out="$dir/$set_name-$(basename "$m" .gguf)"
  docker run --rm --network none -v "${REPO:-$PWD}:/src" -v systemrevive-models:/models systemrevive-llama \
    python3 model/evaluate.py --set "$set_name" --model "/models/$m" --threads 16 --slots 8 --out "$out.json" > "$out.txt" 2>&1
  grep '"cases"' "$out.txt" || tail -5 "$out.txt"
done
