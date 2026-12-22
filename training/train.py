#!/usr/bin/env python3
"""Fine-tunes a base model on generate.py's examples and saves it with the changes merged in.

    train.py BASE_FOLDER TRAIN.jsonl OUT_FOLDER [--epochs 1] [--rank 16]

LoRA: the original weights stay fixed, two small matrices per layer learn. Only the answers
count for the loss, not the questions. Needs PyTorch, transformers and a GPU with 12 GB.
Then: convert_hf_to_gguf.py OUT_FOLDER, llama-quantize ... Q4_K_M (see docs/ai.md).
"""
import argparse
import json
import math
import random
import time

import torch
from torch import nn
from transformers import AutoModelForCausalLM, AutoTokenizer

TARGETS = ("q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj", "input_linear", "output_linear")


class Lora(nn.Module):
    def __init__(self, base, rank, scale):
        super().__init__()
        self.base, self.scale = base, scale
        self.a = nn.Parameter(torch.empty(rank, base.in_features, device=base.weight.device, dtype=torch.float32))
        self.b = nn.Parameter(torch.zeros(base.out_features, rank, device=base.weight.device, dtype=torch.float32))
        nn.init.kaiming_uniform_(self.a, a=math.sqrt(5))

    def forward(self, x):
        return self.base(x) + (x @ self.a.T.to(x.dtype)) @ self.b.T.to(x.dtype) * self.scale

    @torch.no_grad()
    def merged(self):
        self.base.weight += (self.b @ self.a * self.scale).to(self.base.weight.dtype)
        return self.base


def swap(model, make):
    for parent in list(model.modules()):
        for name, child in list(parent.named_children()):
            new = make(name, child)
            if new is not None:
                setattr(parent, name, new)


def encode(tok, row):
    """Token ids and labels; the question's labels are -100 (ignored)."""
    m = row["messages"]
    ask = tok.apply_chat_template(m[:-1], tokenize=False, add_generation_prompt=True, enable_thinking=False)
    q = tok(ask, add_special_tokens=False)["input_ids"]
    a = tok(m[-1]["content"] + tok.eos_token, add_special_tokens=False)["input_ids"]
    return q + a, [-100] * len(q) + a


def batches(data, size, pad):
    order = sorted(range(len(data)), key=lambda i: len(data[i][0]) + random.random() * 60)
    groups = [order[i:i + size] for i in range(0, len(order), size)]
    random.shuffle(groups)
    for g in groups:
        n = max(len(data[i][0]) for i in g)
        ids = torch.tensor([data[i][0] + [pad] * (n - len(data[i][0])) for i in g])
        lab = torch.tensor([data[i][1] + [-100] * (n - len(data[i][1])) for i in g])
        mask = torch.tensor([[1] * len(data[i][0]) + [0] * (n - len(data[i][0])) for i in g])
        yield ids.cuda(), lab.cuda(), mask.cuda()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("base"), p.add_argument("data"), p.add_argument("out")
    p.add_argument("--epochs", type=int, default=1)
    p.add_argument("--rank", type=int, default=16)
    p.add_argument("--lr", type=float, default=2e-4)
    p.add_argument("--batch", type=int, default=2)
    p.add_argument("--accumulate", type=int, default=4)
    p.add_argument("--limit", type=int)
    p.add_argument("--save-memory", action="store_true", help="5 GB instead of 14; faster too if the card would run full")
    a = p.parse_args()
    random.seed(1), torch.manual_seed(1)
    tok = AutoTokenizer.from_pretrained(a.base, local_files_only=True)
    model = AutoModelForCausalLM.from_pretrained(a.base, dtype=torch.bfloat16, local_files_only=True, attn_implementation="sdpa").cuda()
    model.requires_grad_(False)
    swap(model, lambda n, m: Lora(m, a.rank, 2.0) if n in TARGETS and isinstance(m, nn.Linear) else None)
    if a.save_memory:
        model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    model.config.use_cache = False
    model.train()
    params = [x for x in model.parameters() if x.requires_grad]
    print(f"{sum(x.numel() for x in params) / 1e6:.1f} M parameters learn", flush=True)
    with open(a.data, encoding="utf-8") as f:
        data = [encode(tok, json.loads(line)) for line in f][:a.limit]
    steps = a.epochs * len(data) // (a.batch * a.accumulate)
    opt = torch.optim.AdamW(params, lr=a.lr, weight_decay=0.01)
    plan = torch.optim.lr_scheduler.LambdaLR(opt, lambda s: min((s + 1) / 20, 0.5 * (1 + math.cos(math.pi * min(s / max(steps, 1), 1))) + 0.02))
    scale = getattr(model.config, "logits_scaling", 1.0)      # Granite
    start, step, n, total = time.time(), 0, 0, 0.0
    for _ in range(a.epochs):
        for ids, lab, mask in batches(data, a.batch, tok.pad_token_id or 0):
            hidden = model.model(input_ids=ids, attention_mask=mask).last_hidden_state[:, :-1]
            keep = lab[:, 1:] != -100                         # work out words only where they count
            loss = nn.functional.cross_entropy(model.lm_head(hidden[keep]).float() / scale, lab[:, 1:][keep])
            (loss / a.accumulate).backward()
            n, total = n + 1, total + loss.item()
            if n % a.accumulate == 0:
                nn.utils.clip_grad_norm_(params, 1.0)
                opt.step(), plan.step(), opt.zero_grad(set_to_none=True)
                step += 1
                if step % 25 == 0:
                    print(f"step {step}/{steps} loss {total / (25 * a.accumulate):.4f} {time.time() - start:.0f} s "
                          f"{torch.cuda.max_memory_allocated() / 2**30:.1f} GB", flush=True)
                    total = 0.0
    swap(model, lambda n, m: m.merged() if isinstance(m, Lora) else None)
    model.config.use_cache = True
    model.save_pretrained(a.out, safe_serialization=True)
    tok.save_pretrained(a.out)
    print(f"saved to {a.out}")


if __name__ == "__main__":
    main()
