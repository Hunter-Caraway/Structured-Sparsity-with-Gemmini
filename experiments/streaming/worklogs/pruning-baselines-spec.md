# pruning-baselines spec: unstructured, channel and block pruning as Pareto comparison points

STATUS: FROZEN (2026-12-02, coordinator; user request 2026-12-02: "unstructured, channel pruning, and block sparsity
... 3d pareto frontier of speedup vs accuracy vs chip area")

Software only. No ISA, RTL or Spike-model change. All three methods run on Berkeley's stock chip
(`GemminiRocketConfig`), so their area axis = stock area (1,547,317.2 um^2 logic,
`experiments/streaming/area/runs/20261117-145438-GemminiRocketConfig-nangate45-area/area.txt`).

## Shared definitions (accuracy and speed streams must both follow these)
- Kept fractions f: 0.75, 0.50, 0.25. Per layer (not global): each pruned layer keeps exactly f of its unit.
- Pruned layers: the same set the N:M pipeline prunes (`experiments/accuracy/nm_acc.py`); embeddings and classifier unmasked.
- Weight W in PyTorch is (out, in) = (N, K). Gemmini WS: B = W^T, shape (K, N).
- Score = magnitude of the fp32 dense parent weights; ties broken by lowest index (deterministic).
- **unstructured** (`unstr`): keep the top f*N*K weights by |w| in each layer.
- **channel** (`chan`): keep the top f*N output channels (rows of W) by L2 norm. f*N must be a multiple of 16
  (true for 768 and 3072 at all three f). On Gemmini this is a dense GEMM with N' = f*N.
- **block** (`block`): 16x16 blocks of W (16 = Gemmini DIM), keep the top f*(N/16)*(K/16) blocks per layer by
  block L2 norm. On Gemmini: skip all-zero 16x16 blocks of B.
- Training: identical recipe to N:M (parent = dense run of the same seed, fixed mask, same epochs/LR/eval,
  int8 PTQ with the calib-pad-fix calibration). Seeds 1, 2, 3. 3 methods x 3 f x 3 seeds = 27 runs.
- int8 comparisons for these runs use the calib-pad-fix numbers (`experiments/accuracy/reeval/`), not the
  pre-fix `results/mrpc_accuracy.csv` int8 column. fp32 is comparable with the existing CSV.

## Speed stream
- Layers: the same 6 as the streaming benches (bert_qkv, bert_ffn1, bert_ffn2, rn50_conv, edge, small), same dims.
- Cycle timing on Gemmini does not depend on weight values, only on the mask structure. Speed benches use
  synthetic weights with the mask rule above applied to seeded random values; the kept count is exact.
- New variants (existing variants and output line formats unchanged):
  - `unstr_dense`: stock Berkeley dense path on unstructured-masked weights (confirms value-independence).
  - `chan_dense`: Berkeley dense path on the shrunken GEMM (N' = f*N); output checked against the CPU
    reference of the masked full GEMM restricted to kept channels.
  - `block_skip`: software loop that issues only nonzero 16x16 B blocks; verified against the CPU reference.
- Speedup = stock `berkeley` cycles / variant cycles, same stock build, verified outputs only.
- Spike pass (scratch build, `--extlib`) before any server run. Each new output check gets a NEG test
  (deliberately corrupted output must fail the check).

## Changelog
- 2026-12-02: created and frozen.
- 2026-12-02: `unstr_dense` speed runs at f = 0.50 only (6 jobs, not 18). Timing is value-independent, so one f
  confirms it; unstr speedup at 0.75/0.25 = the same-run `berkeley` cycles. Accuracy still runs all three f.
  Why: stock jobs are slow (bert_ffn1 44,621 s wall, `investigate/runs/20261123-145434-nm24-srv/jobs.tsv`).
