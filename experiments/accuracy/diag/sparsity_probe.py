"""Diagnose the 25% N:M (1:4, 2:8, 4:16) accuracy collapse from saved checkpoints (read-only, no training).

Usage (venv ~/venvs/sparsity-acc), from experiments/accuracy:
  python diag/sparsity_probe.py --seed 1

For the dense and 50% checkpoints of one seed, logs:
  - zero fraction of parameters outside the 72 pruned encoder Linears (must be ~0: not masked);
  - per-layer kept fraction of the saved 50% weights (target 0.5) and of the same weights one-shot pruned
    to the 25% pattern with nm_acc.nm_mask (target 0.25);
  - share of squared weight magnitude kept by each prune step, per layer group;
  - fp32 MRPC accuracy, F1 and predicted-positive share right after each one-shot prune (no retrain).
The recorded 25% runs start from exactly this one-shot pruned state (run_config.py apply_nm).
"""

import argparse
import json
import sys
import time
from pathlib import Path

import torch

ACC_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ACC_DIR))
import nm_acc as A  # noqa: E402

STEPS = [  # (parent pattern, target pattern)
    ("dense", "2:4"), ("dense", "4:8"), ("dense", "8:16"),
    ("2:4", "1:4"), ("4:8", "2:8"), ("8:16", "4:16"), ("dense", "1:4"),
]


def group_of(name):
    for key, g in (("attention.self", "qkv"), ("attention.output", "attn_out"),
                   ("intermediate", "ffn_in"), ("output.dense", "ffn_out")):
        if key in name:
            return g
    raise ValueError(name)


def find_run(pattern, seed):
    tag = pattern.replace(":", "_")
    runs = sorted(p for p in (ACC_DIR / "runs").glob(f"*-mrpc-{tag}-s{seed}") if (p / "DONE").is_file())
    if len(runs) != 1:
        sys.exit(f"expected one finished run for {pattern} s{seed}, found {len(runs)}")
    return runs[0]


@torch.no_grad()
def evaluate(model, data, pad):
    model.eval()
    preds, ys = [], []
    for ids, tt, att, y in A.batches(data, 64, pad):
        preds.append(model(input_ids=ids, token_type_ids=tt, attention_mask=att).logits.argmax(-1))
        ys.append(y)
    p, y = torch.cat(preds), torch.cat(ys)
    tp = int(((p == 1) & (y == 1)).sum())
    fp = int(((p == 1) & (y == 0)).sum())
    fn = int(((p == 0) & (y == 1)).sum())
    return float((p == y).float().mean()), 2 * tp / max(1, 2 * tp + fp + fn), float(p.float().mean())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--threads", type=int, default=8)
    args = ap.parse_args()
    torch.set_num_threads(args.threads)

    def log(msg):
        print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)

    from transformers import AutoModelForSequenceClassification, AutoTokenizer
    tok = AutoTokenizer.from_pretrained(A.MODEL_NAME)
    _, val = A.load_data(tok)
    pad = tok.pad_token_id

    models = {}
    for pat in ("dense", "2:4", "4:8", "8:16"):
        run = find_run(pat, args.seed)
        res = json.loads((run / "result.json").read_text())
        model = AutoModelForSequenceClassification.from_pretrained(res["checkpoint"], num_labels=2)
        models[pat] = model
        enc = {n for n, _ in A.pruned_linears(model)}
        z = t = 0
        for n, p in model.named_parameters():
            if not any(n == e + ".weight" for e in enc):
                z += int((p == 0).sum())
                t += p.numel()
        acc, f1, ppos = evaluate(model, val, pad)
        log(f"CKPT {pat} s{args.seed} {run.name}: recorded fp32 acc={res['eval']['fp32']['accuracy']:.6f}; "
            f"re-eval acc={acc:.6f} f1={f1:.6f} pred_pos={ppos:.3f}; non-pruned params zero_frac={z / t:.2e}")
        if pat != "dense":
            n_, m_ = map(int, pat.split(":"))
            fr = [float((lin.weight != 0).float().mean()) for _, lin in A.pruned_linears(model)]
            A.verify_nm(model, n_, m_)
            log(f"CKPT {pat} per-layer kept frac min={min(fr):.6f} max={max(fr):.6f} (target 0.5), N:M check OK")

    for parent, target in STEPS:
        n, m = map(int, target.split(":"))
        model = models[parent]
        keep_w = {}
        energy = {}
        fracs = []
        for name, lin in A.pruned_linears(model):
            w = lin.weight.detach()
            keep_w[name] = w.clone()
            mask = A.nm_mask(w, n, m)
            e_all = float((w.double() ** 2).sum())
            e_kept = float(((w * mask).double() ** 2).sum())
            g = group_of(name)
            a, b = energy.get(g, (0.0, 0.0))
            energy[g] = (a + e_kept, b + e_all)
            lin.weight.data.mul_(mask)
            fracs.append(float((lin.weight != 0).float().mean()))
        A.verify_nm(model, n, m)
        acc, f1, ppos = evaluate(model, val, pad)
        es = " ".join(f"{g}={k / t:.3f}" for g, (k, t) in energy.items())
        log(f"ONESHOT {parent}->{target} s{args.seed}: kept frac per layer min={min(fracs):.6f} "
            f"max={max(fracs):.6f}; energy kept {es}; fp32 acc={acc:.6f} f1={f1:.6f} pred_pos={ppos:.3f}")
        for name, lin in A.pruned_linears(model):
            lin.weight.data.copy_(keep_w[name])
    log("END")


if __name__ == "__main__":
    main()
