"""Test calibrate(): the max must ignore padding. Run: ~/venvs/sparsity-acc/bin/python test_calib.py"""

import sys

import torch
from transformers import BertConfig, BertForSequenceClassification

import nm_acc as A

PAD = 0


def make(seed):
    torch.manual_seed(seed)
    cfg = BertConfig(vocab_size=100, hidden_size=32, num_hidden_layers=12, num_attention_heads=2,
                     intermediate_size=64, max_position_embeddings=64, num_labels=2)
    model = BertForSequenceClassification(cfg).eval()
    rows = []
    for L in (5, 20, 37):
        ids = torch.randint(1, 100, (L,)).tolist()
        tt = [0] * (L // 2) + [1] * (L - L // 2)
        rows.append((ids, tt, 0))
    return model, rows


@torch.no_grad()
def calibrate_all_positions(model, calib_data, pad_id):
    """Copy of the old calibrate(): max over every position, padding included (NEG reference)."""
    amax = {}
    hooks = []
    for name, lin in A.pruned_linears(model):
        def h(mod, inp, _out, name=name):
            amax[name] = max(amax.get(name, 0.0), float(inp[0].abs().max()))
        hooks.append(lin.register_forward_hook(h))
    model.eval()
    for ids, tt, att, _ in A.batches(calib_data, 64, pad_id):
        model(input_ids=ids, token_type_ids=tt, attention_mask=att)
    for h in hooks:
        h.remove()
    return amax


def main():
    model, rows = make(0)
    padded = A.calibrate(model, rows, PAD)  # one batch of 3 rows, padded to 37
    if len(padded) != 72:
        sys.exit(f"FAIL: {len(padded)} layers calibrated")
    alone = {}
    for r in rows:
        for k, v in A.calibrate(model, [r], PAD).items():
            alone[k] = max(alone.get(k, 0.0), v)
    bad = [k for k in alone if abs(padded[k] - alone[k]) > 1e-6 * max(1.0, alone[k])]
    if bad:
        sys.exit(f"FAIL: padded batch differs from per-row max in {len(bad)} layers, e.g. {bad[0]}")
    print("PASS: padded-batch max == per-row max in all 72 layers")

    old = calibrate_all_positions(model, rows, PAD)
    diff = [k for k in alone if abs(old[k] - alone[k]) > 1e-6 * max(1.0, alone[k])]
    if not diff:
        sys.exit("FAIL (NEG): old all-positions max equals per-row max; test cannot detect the bug")
    print(f"PASS (NEG): old all-positions max differs in {len(diff)}/72 layers")


if __name__ == "__main__":
    main()
