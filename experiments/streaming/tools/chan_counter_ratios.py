#!/usr/bin/env python3
"""Counter ratios berkeley_full / chan_dense_f* for the pruning-baselines speed run (worklogs/chan-superlinear.md).

usage: chan_counter_ratios.py [run_dir]
Reads stock.<layer>_<variant>.seed1.log. Every value comes from the `total` line of that log; exits non-zero when a
log is missing, has no total line, or lacks the "-> verified" check line. Ratios are derived (full / variant).
"""
import re
import sys
from pathlib import Path

RUN = "experiments/streaming/investigate/runs/20261202-143023-prune-speed-srv"
LAYERS = ["bert_ffn1", "bert_ffn2", "rn50_conv", "bert_qkv", "small", "edge"]
VARIANTS = ["chan_dense_f75", "chan_dense_f50", "chan_dense_f25"]
IDEAL = {"chan_dense_f75": 4 / 3, "chan_dense_f50": 2.0, "chan_dense_f25": 4.0}
KEYS = ["total", "ex_active", "rdma_bytes", "rdma_active", "load_active", "wdma_active", "store_active", "rs_full",
        "loop_matmul_active"]


def parse(path):
    if not path.is_file():
        sys.exit(f"missing log: {path}")
    text = path.read_text(errors="replace")
    if not re.search(r"check: .*-> verified", text):
        sys.exit(f"unverified log: {path}")
    m = re.search(r"^\S+\s+total\s+(\d+)\s+cpu_issue_done\s+\d+ \|(.*)$", text, re.M)
    if not m:
        sys.exit(f"no total line: {path}")
    vals = {"total": int(m.group(1))}
    for k, v in re.findall(r"(\w+)=(\d+)", m.group(2)):
        vals[k] = int(v)
    for k in KEYS:
        if k not in vals:
            sys.exit(f"counter {k} missing: {path}")
    return vals


def main():
    run = Path(sys.argv[1] if len(sys.argv) > 1 else RUN)
    print("ratio = berkeley_full / variant (derived); ideal compute ratio in header")
    print(f"{'layer':10s} {'var':5s} {'ideal':>5s} " + " ".join(f"{k[:9]:>9s}" for k in KEYS))
    for layer in LAYERS:
        full = parse(run / f"stock.{layer}_berkeley_full.seed1.log")
        for var in VARIANTS:
            v = parse(run / f"stock.{layer}_{var}.seed1.log")
            print(f"{layer:10s} {var[-3:]:5s} {IDEAL[var]:5.2f} " + " ".join(f"{full[k] / v[k]:9.2f}" for k in KEYS))
    print()
    print("absolute, derived: nonex = total - ex_active; ex_frac = ex_active/total; Bpc = rdma_bytes/rdma_active")
    print(f"{'layer':10s} {'var':5s} {'total':>9s} {'ex':>9s} {'nonex':>8s} {'ex_frac':>7s} {'Bpc':>6s} {'rdma_act/tot':>12s}")
    for layer in LAYERS:
        for var in ["berkeley_full"] + VARIANTS:
            v = parse(run / f"stock.{layer}_{var}.seed1.log")
            print(f"{layer:10s} {var.replace('chan_dense_', '').replace('berkeley_', ''):5s} {v['total']:9d} {v['ex_active']:9d} {v['total'] - v['ex_active']:8d} "
                  f"{v['ex_active'] / v['total']:7.3f} {v['rdma_bytes'] / v['rdma_active']:6.1f} "
                  f"{v['rdma_active'] / v['total']:12.3f}")


if __name__ == "__main__":
    main()
