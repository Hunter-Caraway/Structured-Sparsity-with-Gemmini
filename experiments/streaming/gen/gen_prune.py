#!/usr/bin/env python3
"""Host-side data generator for the pruning-baseline speed benches (worklogs/pruning-baselines-spec.md).

Same layers, A and dense W as gen_data.py (same seeds). For every layer it writes, into <out>/<layer>/<tag>/:
  tags: full (no pruning, for the `berkeley` job), unstr_f50, chan_f75/f50/f25, block_f75/f50/f25
  A.bin     M x K int8
  B.bin     K x BN int8 row-major: what the kernel multiplies by (BN = N, or f*N for chan: the kept columns, packed)
  BMASK.bin (K/16) x (N/16) uint8, 1 = kept 16x16 block of B (block tags only; 1 byte of 1 otherwise)
  SREF.bin  int32 reference rows (NSAMPLE x BN) of C = A @ B (chan: the masked full GEMM restricted to kept channels)
  data.h, ref.json  as gen_data.py (hash over the whole reference C)
Masks (spec): unstr = top f*N*K weights by |w| (ties: lowest index of W in (N, K) order); chan = top f*N output
channels by L2 norm (ties: lowest index); block = top f*(K/16)*(N/16) 16x16 blocks by L2 norm (ties: lowest
block index, row-major over (K/16, N/16)). Weights are synthetic uniform int8; timing does not depend on values.

usage: gen_prune.py <out_dir> [layer ...]
"""
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gen_data as gd  # noqa: E402

DIM = gd.DIM
FRACS = {"f75": 3, "f50": 2, "f25": 1}  # numerator over 4


def top_idx(score, keep):
    """Indexes of the `keep` largest scores, ties to the lowest index; returned ascending."""
    order = np.argsort(-score.ravel(), kind="stable")[:keep]
    return np.sort(order)


def make_tag(kind, num, w, mm, kk, nn):
    """-> (B (K x BN int8), bmask or None, kept info dict)"""
    if kind == "full":
        return w, None, {"kept": kk * nn}
    if kind == "unstr":
        keep = kk * nn * num // 4
        assert keep * 4 == kk * nn * num
        idx = top_idx(np.abs(w.T.astype(np.int64)), keep)  # (N, K) order
        m = np.zeros(nn * kk, dtype=bool)
        m[idx] = True
        b = np.where(m.reshape(nn, kk).T, w, 0).astype(np.int8)
        return b, None, {"kept": int(keep), "nonzero": int(np.count_nonzero(b))}
    if kind == "chan":
        keep = nn * num // 4
        assert keep * 4 == nn * num and keep % DIM == 0, (nn, num)
        norm = (w.astype(np.int64) ** 2).sum(axis=0)
        cols = top_idx(norm, keep)
        return np.ascontiguousarray(w[:, cols]), None, {"kept": int(keep), "channels": cols.tolist()}
    if kind == "block":
        kb, nb = kk // DIM, nn // DIM
        keep = kb * nb * num // 4
        assert keep * 4 == kb * nb * num
        blocks = (w.astype(np.int64) ** 2).reshape(kb, DIM, nb, DIM).sum(axis=(1, 3))
        idx = top_idx(blocks, keep)
        bm = np.zeros(kb * nb, dtype=np.uint8)
        bm[idx] = 1
        bm = bm.reshape(kb, nb)
        b = (w.reshape(kb, DIM, nb, DIM) * bm[:, None, :, None]).reshape(kk, nn).astype(np.int8)
        for r in range(kb):
            for c in range(nb):
                assert (bm[r, c] == 1) == bool(np.any(b[r * DIM:(r + 1) * DIM, c * DIM:(c + 1) * DIM]))
        return b, bm, {"kept": int(keep)}
    if kind in ("blocktest_cols", "blocktest_none"):
        # test-only masks (never timed): "cols" keeps the even K tiles of column tile 0 only, so every other column
        # tile is empty (zero-weight path of block_skip); "none" keeps nothing (C must be all zero)
        kb, nb = kk // DIM, nn // DIM
        bm = np.zeros((kb, nb), dtype=np.uint8)
        if kind == "blocktest_cols":
            bm[::2, 0] = 1
        b = (w.reshape(kb, DIM, nb, DIM) * bm[:, None, :, None]).reshape(kk, nn).astype(np.int8)
        return b, bm, {"kept": int(bm.sum())}
    raise ValueError(kind)


def gen_layer(out, li, name, dims):
    mm, kk, nn = dims
    seed = gd.BASE_SEED + li
    rng = np.random.default_rng(seed)
    a = rng.integers(-128, 128, size=(mm, kk), dtype=np.int16).astype(np.int8)
    w = rng.integers(-128, 128, size=(kk, nn), dtype=np.int16).astype(np.int8)
    srows = gd.sample_rows(mm, rng)
    tags = [("full", "full", 4)] + [("unstr_f50", "unstr", 2)]
    tags += [(f"{k}_{f}", k, n) for k in ("chan", "block") for f, n in FRACS.items()]
    if name in ("edge", "small"):
        tags += [("blocktest_cols", "blocktest_cols", 0), ("blocktest_none", "blocktest_none", 0)]
    for tag, kind, num in tags:
        d = out / name / tag
        d.mkdir(parents=True, exist_ok=True)
        b, bm, info = make_tag(kind, num, w, mm, kk, nn)
        bn = b.shape[1]
        c = gd.exact_matmul(a, b)
        h = gd.fnv1a64_words(c)
        sref = c[srows].astype(np.int32)
        files = {"A.bin": a, "B.bin": b, "SREF.bin": sref.astype("<i4"),
                 "BMASK.bin": bm if bm is not None else np.ones((1, 1), dtype=np.uint8)}
        sums = {}
        for fn, arr in files.items():
            raw = np.ascontiguousarray(arr).tobytes()
            (d / fn).write_bytes(raw)
            sums[fn] = hashlib.sha256(raw).hexdigest()
        hdr = [f"// generated by experiments/streaming/gen/gen_prune.py; do not edit\n",
               f"// layer {name}: M={mm} K={kk} N={nn} BN={bn}, {tag}, data seed {seed}\n",
               "#ifndef SBENCH_DATA_H\n#define SBENCH_DATA_H\n#include <stdint.h>\n",
               f'#define L_NAME "{name}"\n#define L_TAG "{tag}"\n#define L_M {mm}\n#define L_K {kk}\n#define L_N {nn}\n',
               f"#define L_BN {bn}\n#define L_SEED {seed}\n",
               f"#define L_HASH 0x{h:016x}ULL\n#define L_NSAMPLE {len(srows)}\n",
               "static const int l_sample_rows[L_NSAMPLE] = {" + ", ".join(map(str, srows)) + "};\n",
               "extern const int8_t l_A[];\nextern const int8_t l_B[];\nextern const uint8_t l_BMASK[];\n",
               "extern const int32_t l_SREF[];\n"]
        for sym, fn in (("l_A", "A.bin"), ("l_B", "B.bin"), ("l_BMASK", "BMASK.bin"), ("l_SREF", "SREF.bin")):
            hdr.append(gd.incbin(sym, (d / fn).resolve()))
        hdr.append("#endif\n")
        (d / "data.h").write_text("".join(hdr))
        ref = {"layer": name, "tag": tag, "kind": kind, "M": mm, "K": kk, "N": nn, "BN": bn, "seed": seed,
               "hash": f"0x{h:016x}", "sample_rows": srows, "sha256": sums, "info": info}
        (d / "ref.json").write_text(json.dumps(ref) + "\n")
        print(f"{name:10s} {tag:10s} M={mm:4d} K={kk:5d} N={nn:5d} BN={bn:5d} hash=0x{h:016x}")


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    out = Path(sys.argv[1]).resolve()
    want = sys.argv[2:] or list(gd.LAYERS)
    for li, (name, dims) in enumerate(gd.LAYERS.items()):
        if name in want:
            gen_layer(out, li, name, dims)


if __name__ == "__main__":
    main()
