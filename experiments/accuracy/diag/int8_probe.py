"""Diagnose the int8 PTQ accuracy drop on one saved MRPC checkpoint (read-only, no training).

Usage (venv ~/venvs/sparsity-acc), from experiments/accuracy:
  python diag/int8_probe.py --run runs/<run dir> [--quick]

Steps, each logged:
  1. fp32 eval and int8 eval with nm_acc's own recipe; both must match the run's train.log RESULT lines
     (proves this harness reproduces the recorded numbers), else exit 1.
  2. per-layer input range stats on the same 512 calibration examples: max over all positions vs real
     tokens only, p99.9 / p99.99, share of inputs that round to 0, and the top outlier channels.
  3. ablations (same per-tensor scales unless stated): weights-only int8, activations-only int8, one
     layer group quantized alone, all but one group, and per-tensor clipped scales (percentile, MSE).
"""

import argparse
import json
import re
import sys
import time
from pathlib import Path

import torch
import torch.nn as nn

ACC_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ACC_DIR))
import nm_acc as A  # noqa: E402

GROUPS = {
    "qkv": ("attention.self.query", "attention.self.key", "attention.self.value"),
    "attn_out": ("attention.output.dense",),
    "ffn_in": ("intermediate.dense",),
    "ffn_out": ("output.dense",),
}
NBINS = 8192
CUR_MASK = {}


def group_of(name):
    # "attention.output.dense" also ends in "output.dense"; test the attention groups first
    for g in ("qkv", "attn_out", "ffn_in"):
        if any(name.endswith(s) for s in GROUPS[g]):
            return g
    if name.endswith("output.dense"):
        return "ffn_out"
    raise ValueError(name)


class QLinear(nn.Module):
    """Same arithmetic as nm_acc.Int8Linear, with switches for weight / activation quantization."""

    def __init__(self, lin, x_clip, qw=True, qa=True, smooth=None, split=None):
        super().__init__()
        w = lin.weight.detach().double()
        # smooth: per-input-channel factor folded into W and divided out of x (offline, per-tensor stays)
        self.smooth = None if smooth is None else smooth.double()
        if self.smooth is not None:
            w = w * self.smooth[None, :]
        self.qw, self.qa = qw, qa
        # split: per-input-channel copy count k (outlier channel splitting); a channel sent as k equal
        # int8 copies of x/k against a duplicated weight column, so Gemmini still sees per-tensor int8
        self.split = None if split is None else split.double()
        self.s_w = float(w.abs().max()) / 127.0
        self.s_x = float(x_clip) / 127.0
        # integer operands and one output scale, so W+A is bit-identical to Int8Linear
        self.w = torch.clamp(torch.round(w / self.s_w), -128, 127) if qw else w
        self.bias = None if lin.bias is None else lin.bias.detach().double()

    def forward(self, x):
        xd = x.double()
        if self.smooth is not None:
            xd = xd / self.smooth
        if self.qa:
            k = 1.0 if self.split is None else self.split
            xd = k * torch.clamp(torch.round(xd / (k * self.s_x)), -128, 127)
        y = (xd @ self.w.t()) * ((self.s_x if self.qa else 1.0) * (self.s_w if self.qw else 1.0))
        if self.bias is not None:
            y = y + self.bias
        return y.to(x.dtype)


def set_layers(model, mods):
    for name, mod in mods.items():
        parent, child = name.rsplit(".", 1)
        setattr(model.get_submodule(parent), child, mod)


@torch.no_grad()
def collect_stats(model, calib, pad_id, lins):
    """Two passes over calib: max |x| (all / real tokens), then a histogram of real-token |x| per layer."""
    amax_all, amax_real, chan_max = {}, {}, {}
    hist = {}
    phase = {"p": 1}

    def hook(mod, inp, _out, name):
        x = inp[0].detach()
        real = x[CUR_MASK["m"].bool()]  # [tokens, in]
        a = x.abs()
        if phase["p"] == 1:
            amax_all[name] = max(amax_all.get(name, 0.0), float(a.max()))
            amax_real[name] = max(amax_real.get(name, 0.0), float(real.abs().max()))
            cm = real.abs().amax(0)
            chan_max[name] = cm if name not in chan_max else torch.maximum(chan_max[name], cm)
        else:
            h = torch.histc(real.abs().float(), bins=NBINS, min=0.0, max=amax_real[name])
            hist[name] = h if name not in hist else hist[name] + h

    hooks = [lin.register_forward_hook(lambda m, i, o, n=n: hook(m, i, o, n)) for n, lin in lins]
    model.eval()
    for p in (1, 2):
        phase["p"] = p
        for ids, tt, att, _ in A.batches(calib, 64, pad_id):
            CUR_MASK["m"] = att
            model(input_ids=ids, token_type_ids=tt, attention_mask=att)
    for h in hooks:
        h.remove()
    return amax_all, amax_real, chan_max, hist


def pct_from_hist(h, top, q):
    c = torch.cumsum(h.double(), 0)
    k = int(torch.searchsorted(c, q * c[-1]))
    return (k + 1) * top / NBINS


def mse_clip(h, top):
    """Per-tensor clip that minimises int8 quantization MSE of the histogram (bin centres)."""
    centres = (torch.arange(NBINS, dtype=torch.float64) + 0.5) * top / NBINS
    best, best_c = None, top
    for f in torch.linspace(0.02, 1.0, 99, dtype=torch.float64):
        c = float(f) * top
        s = c / 127.0
        q = torch.clamp(torch.round(centres / s), -128, 127) * s
        err = float((h.double() * (q - centres) ** 2).sum())
        if best is None or err < best:
            best, best_c = err, c
    return best_c


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--threads", type=int, default=8)
    ap.add_argument("--quick", action="store_true", help="repro + clip variants only")
    ap.add_argument("--ocs-only", action="store_true", help="repro + stats + OCS variants only")
    args = ap.parse_args()
    torch.set_num_threads(args.threads)

    run = Path(args.run).resolve()
    res = json.loads((run / "result.json").read_text())
    log_txt = (run / "train.log").read_text()
    rec = {p: float(a) for p, a in re.findall(r"RESULT precision=(\w+) .*? accuracy=([\d.]+)", log_txt)}
    ckpt = res.get("checkpoint")
    if not ckpt or not Path(ckpt).is_dir():
        sys.exit(f"no checkpoint for {run}")
    seed = res["seed"]

    def log(msg):
        print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)

    log(f"run {run.name} pattern={res['pattern']} seed={seed} ckpt={ckpt}")
    log(f"recorded fp32={rec['fp32']:.6f} int8={rec['int8']:.6f} (train.log RESULT lines)")

    from transformers import AutoModelForSequenceClassification, AutoTokenizer
    tok = AutoTokenizer.from_pretrained(A.MODEL_NAME)
    train_data, val_data = A.load_data(tok)
    pos = sum(r[2] for r in val_data)
    tpos = sum(r[2] for r in train_data)
    log(f"data train={len(train_data)} (pos {tpos}, {tpos / len(train_data):.4f}) "
        f"val={len(val_data)} (pos {pos}, majority acc {pos / len(val_data):.4f}, "
        f"F1 {2 * pos / (2 * pos + (len(val_data) - pos)):.4f})")
    model = AutoModelForSequenceClassification.from_pretrained(ckpt, num_labels=2)
    pad = tok.pad_token_id

    g = torch.Generator().manual_seed(1000 + seed)
    calib_idx = torch.randperm(len(train_data), generator=g)[:A.HPARAMS["calib_examples"]].tolist()
    calib = [train_data[i] for i in calib_idx]
    lins = A.pruned_linears(model)
    orig = dict(lins)

    def ev(tag):
        t = time.time()
        r = A.evaluate(model, val_data, pad)
        log(f"EVAL {tag}: acc={r['accuracy']:.6f} f1={r['f1']:.6f} ({time.time() - t:.0f}s)")
        return r

    r = ev("fp32")
    if abs(r["accuracy"] - rec["fp32"]) > 1e-6:
        sys.exit("REPRO FAIL fp32")
    amax_rec = A.calibrate(model, calib, pad)
    A.quantize_int8(model, amax_rec)
    r = ev("int8 nm_acc recipe (max calib, all 72)")
    if abs(r["accuracy"] - rec["int8"]) > 1e-6:
        sys.exit("REPRO FAIL int8")
    log("REPRO OK: fp32 and int8 match train.log")
    set_layers(model, orig)

    amax_all, amax_real, chan_max, hist = collect_stats(model, calib, pad, lins)
    if any(abs(amax_all[n] - amax_rec[n]) > 1e-9 * max(1.0, amax_rec[n]) for n in amax_rec):
        sys.exit("stats pass disagrees with nm_acc.calibrate amax")
    p999 = {n: pct_from_hist(hist[n], amax_real[n], 0.999) for n in hist}
    p9999 = {n: pct_from_hist(hist[n], amax_real[n], 0.9999) for n in hist}
    mse = {n: mse_clip(hist[n], amax_real[n]) for n in hist}
    log("STATS layer group amax_all amax_real p99.9 p99.99 mse_clip zero_frac top_chans(max)")
    for n, _ in lins:
        h = hist[n].double()
        # share of real-token inputs with |x| < s_x/2 under the recorded max scale -> they quantize to 0
        s_half = amax_all[n] / 127.0 / 2
        zero = float(h[: max(1, int(s_half / amax_real[n] * NBINS))].sum() / h.sum())
        cm = chan_max[n]
        top = torch.topk(cm, 3)
        tops = ",".join(f"{int(i)}({float(v):.1f})" for v, i in zip(top.values, top.indices))
        log(f"STATS {n[len('bert.encoder.'):]} {group_of(n)} {amax_all[n]:.2f} {amax_real[n]:.2f} "
            f"{p999[n]:.2f} {p9999[n]:.2f} {mse[n]:.2f} {zero:.3f} {tops}")
    for grp in GROUPS:
        ns = [n for n, _ in lins if group_of(n) == grp]
        ratio = [amax_all[n] / p9999[n] for n in ns]
        zf = []
        for n in ns:
            h = hist[n].double()
            zf.append(float(h[: max(1, int(amax_all[n] / 254 / amax_real[n] * NBINS))].sum() / h.sum()))
        log(f"GROUP {grp}: layers={len(ns)} amax/p99.99 mean={sum(ratio) / len(ratio):.1f} "
            f"max={max(ratio):.1f}; zero_frac mean={sum(zf) / len(zf):.3f} max={max(zf):.3f}")

    def run_cfg(tag, clip, which=lambda n: True, qw=True, qa=True, smooth=None, split=None):
        mods = {n: (QLinear(lin, clip[n], qw, qa, None if smooth is None else smooth[n],
                            None if split is None else split[n]) if which(n) else lin)
                for n, lin in orig.items()}
        set_layers(model, mods)
        r = ev(tag)
        set_layers(model, orig)
        return r

    run_cfg("QLinear W+A max (must equal recipe)", amax_all)
    if args.ocs_only:
        pass
    elif not args.quick:
        run_cfg("weights only int8 (A fp32)", amax_all, qa=False)
        run_cfg("activations only int8 (W fp32)", amax_all, qw=False)
        for grp in GROUPS:
            run_cfg(f"only {grp} int8", amax_all, which=lambda n, g=grp: group_of(n) == g)
        for grp in GROUPS:
            run_cfg(f"all but {grp} int8", amax_all, which=lambda n, g=grp: group_of(n) != g)
    else:
        run_cfg("all but ffn_out int8", amax_all, which=lambda n: group_of(n) != "ffn_out")
    if not args.ocs_only:
        run_cfg("per-tensor clip p99.99 (all 72)", p9999)
        run_cfg("per-tensor clip p99.9 (all 72)", p999)
        run_cfg("per-tensor clip MSE (all 72)", mse)
        run_cfg("max calib on real tokens only (pads excluded)", amax_real)
    for alpha in (() if args.ocs_only else (0.5, 0.75)):
        # SmoothQuant: s_j = max|x_j|^a / max|W_:,j|^(1-a); amax of x/s is max_j(chan_max_j / s_j)
        sm, clip = {}, {}
        for n, lin in orig.items():
            wmax = lin.weight.detach().double().abs().amax(0).clamp(min=1e-8)
            xmax = chan_max[n].double().clamp(min=1e-8)
            s = xmax ** alpha / wmax ** (1 - alpha)
            sm[n] = s
            clip[n] = float((xmax / s).max())
        run_cfg(f"SmoothQuant alpha={alpha}, per-tensor W/A, max calib real tokens", clip, smooth=sm)
        run_cfg(f"SmoothQuant alpha={alpha}, ffn_out kept fp32", clip, smooth=sm,
                which=lambda n: group_of(n) != "ffn_out")
    for q in (0.99, 0.999):
        # OCS: target range T = q-quantile of per-channel max; channels above T split into ceil(max/T)
        split, clip, extra = {}, {}, {}
        for n in orig:
            cm = chan_max[n].double()
            t = float(torch.quantile(cm, q))
            k = torch.ceil(cm / t).clamp(min=1)
            split[n], clip[n] = k, float((cm / k).max())
            g = group_of(n)
            a, b = extra.get(g, (0, 0))
            extra[g] = (a + int((k - 1).sum()), b + cm.numel())
        log(f"OCS q={q}: extra K per group " + " ".join(f"{g}=+{a / b:.4f}" for g, (a, b) in extra.items()))
        run_cfg(f"OCS q={q} all 72, per-tensor W/A int8, max calib real tokens", clip, split=split)
    log("END")


if __name__ == "__main__":
    main()
