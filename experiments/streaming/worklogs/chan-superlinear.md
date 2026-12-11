# chan-superlinear: why chan_dense beats the ideal speedup

Agent: read-only investigation. Run: `experiments/streaming/investigate/runs/20261202-143023-prune-speed-srv/` (all logs verified).
Table: `python3 experiments/streaming/tools/chan_counter_ratios.py` (ratios are derived: berkeley_full / variant).

## Step 1: equal work and timed region (hypothesis 1): ruled out
- `src/prune_bench.c:152-157` `v_dense_auto` is the only code path for variants 1-3. Same `tiled_matmul_auto` call, same flags
  (WS, no bias, no activation, identity scales, full_C). Only `L_BN` differs (strides B and C = `L_BN`).
- Same M, K from `gen/gen_prune.py:50-54` (chan keeps `nn*num//4` columns, packed into a K x BN B; `gen_prune.py:92`).
- Timed region identical (`prune_bench.c:171-181`): after poison and evict_l2, `read_cycles` before the call to after
  fence. Output is the narrow C (M x BN); no scatter back to full N anywhere. Warm-up uses the same code on a corner.
- So chan does less work only by exactly f in N. No extra work in berkeley_full. Not an artifact of unequal work.

## Step 2: tiling (hypothesis 2): not the cause
Derived by reading `gemmini.h:1257-1330` (tiled_matmul_auto, WS, double buffered: spad 8192 rows, acc 512 rows from
`gemmini_params.h` BANK_NUM 4, BANK_ROWS 4096, ACC_ROWS 1024) and replaying it in a scratch script (not kept):
tile (I,J,K) = 5,5,48 for bert_qkv and bert_ffn1 (all f); 5,5,51 for bert_ffn2 and rn50_conv (rn50 f25: 6,4,51);
small 4,J,16; edge 3,J,8. Tile counts (I0,J0,K0), derived: ffn1 full 2,39,1 / f25 2,10,1; ffn2 full 2,10,4 / f25 2,3,4;
rn50 full 3,4,3 / f25 3,1,3; qkv full 2,10,1 / f25 2,3,1.
- Tile shape does not grow when N shrinks (except rn50 f25), so no extra K or M reuse. Loop order is i0, j0, k0
  (`gemmini.h:~800-830`); A is reused over j0 when I0*K0<=2 (ffn1, qkv) for both full and chan alike.
- Counter check: rdma_bytes falls LESS than f (ffn1 f25 3.54x, ffn2 3.66x, rn50 3.37x, qkv 3.15x), so DMA traffic does
  not shrink superlinearly. Hypothesis 2 (more reuse) is rejected.

## Step 3: counters (hypothesis 3)
Total ratio vs ex_active ratio, f25: ffn1 4.54 vs 4.05; ffn2 4.09 vs 3.94; rn50 4.33 vs 3.94; qkv 3.62 vs 3.80.
- ex_active (array busy) scales ~f: ffn1 f25 4.05, f50 1.99, f75 1.34. The compute really is ~4x less.
- The surplus is in time the array is NOT busy: nonex = total - ex_active. ffn1: full 255538, f75 95665, f50 90558,
  f25 24696 (not proportional to N: falls about 10x for 4x less N).
- ex_frac (ex_active/total): ffn1 full 0.822, f50 0.868, f75 0.902, f25 0.922. The dense run wastes more time.
- rdma_active, load_active, wdma_active, store_active all fall by MORE than f on ffn1 f25 (5.50, 5.97, 5.02, 4.92 x).
  rdma bytes per rdma_active cycle: ffn1 full 12.9 vs f25 20.1 B/cycle; same layer, same tile shape. The DMA moves
  fewer bytes per busy cycle on the big matrix: memory-system stalls grow with footprint.
- Cross-check: ffn1 f25 (B = 768x768 = 590 KB, derived from dims) and bert_qkv full (B = 768x768) have almost identical
  ex_frac (0.922 vs 0.921) and nonex (24696 vs 25028) and the same tile shape. Efficiency follows the B footprint.
  Counter-example: rn50 full (B 590 KB) is 0.851, so footprint is not the only factor (K0=3, M padding 196->208).
- Small layers (small, edge) are below ideal: fixed overheads (nonex ~2k-5k cycles) dominate; ex_active ratio is ~ideal on edge (3.98).

## Verdict
Not an artifact of the benchmark (same work, same region, same code path, same tile shape). It is a real property of
the measured stock chip + cold-cache protocol: the full-size run stalls the array more (18% idle on ffn1, vs 8% for
f25). Cause class: memory hierarchy cost that grows with B footprint and row stride (full B = 2.36 MB, stride 3072 B,
vs 590 KB, stride 768 B; L2 = 512 KB per `prune_bench.c:128` comment). Which mechanism (L2 capacity and B re-read
for I0=2, TLB reach, DRAM row locality, dirty C write-back) is UNRESOLVED: the counters cannot separate them.
Note that "ideal 4x" is a compute ratio; ex_active (not 4) is the fair compute reference.

## Fair benchmark would need (not implemented)
- Control `berkeley_slices`: the dense layer run as N/f' narrow calls on B column slices with the full-layer strides
  (stride_B = N), summing cycles; same total work and same footprint per call as chan, but no change to the weights'
  layout. Compare chan_dense against it to isolate packing/stride/footprint from compute.
- Or report chan speedup beside the ex_active ratio and say that the part above it is memory-system, not Gemmini compute.
- A footprint sweep (same GEMM, B at 0.25/0.5/1/2 MB) would separate L2 capacity from TLB/stride. Needs server quota.

## RESUME HERE
Done: steps 1-3, script, verdict. Running: nothing. Findings above. Next (needs user): decide whether to add the
berkeley_slices control or footprint sweep; README/paper numbers untouched.

## Decision 2026-12-10 (user): option 1. The paper reports both the total-cycle speedup and the ex_active (compute-only) ratio for chan_dense. The part above the ex_active ratio is attributed to the memory system (mechanism unresolved). No new sims (no slices control, no footprint sweep).
