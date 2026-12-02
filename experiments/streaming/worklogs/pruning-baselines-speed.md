# pruning-baselines-speed: speed half of pruning-baselines-spec.md

Spec: `experiments/streaming/worklogs/pruning-baselines-spec.md` (FROZEN 2026-12-02).
Task: variants `unstr_dense`, `chan_dense`, `block_skip` x f in {0.75, 0.50, 0.25} x 6 streaming layers, stock chip
(`GemminiRocketConfig`), Spike-verified + NEG + mutant, then server run with stock `berkeley` in the same run.

## 2026-12-02 step 1 (reading; stopped early for a model switch)
Read so far:
- Spec (whole).
- `experiments/streaming/README.md`: bench = `src/stream_bench.c` (258 lines), data = `gen/gen_data.py` (229 lines,
  `.incbin` data + numpy reference, hash `ref.json`), scripts `scripts/build.sh`, `spike_*.sh`, `run_rtl.sh`,
  `collect.py`. Check = FNV-1a hash of all C + 8 sampled rows; warm-up, poison, L2 eviction before each timed run.
- Latest flow: `run-flow.sh` step `pattern` (lines 1-200 read; stage details further down not read yet),
  `experiments/streaming/tools/pattern_flow.py`, `pattern_srv_driver.sh`, `pattern_srv_build.sh` (not read yet).
- Reference run `experiments/streaming/investigate/runs/20261123-145434-nm24-srv/`: stock logs
  `stock.<layer>_24_dense.seed1.log` hold both `berkeley` and `dense_stream` lines (e.g. bert_qkv berkeley
  317164 cycles, verified, `stock.bert_qkv_24_dense.seed1.log`). Wall times in its `jobs.tsv`: stock bert_ffn1
  44621 s, bert_ffn2 12532 s, bert_qkv 7346 s (so a 60-job run at 12-wide is likely > 1 day; estimate only).
- gemmini-rocc-tests is on branch `current-working-branch` (clean, HEAD 2ad1fd3), not `sparse-nm`. The streaming
  bench lives in this repo, so rocc-tests may need no change.

No code written, no branches created, nothing launched on the server.

## 2026-12-02 step 2 (resumed by a second agent): plan and implementation
Branch/worktree: `pruning-baselines` in worktree `/home/hunter/gemmini-sparsity-pb` (from `current-working-branch` 783b5a5).
This worklog stays in the main checkout (untracked); a copy is committed on the branch at the end.
Plan (spec changelog: unstr_dense at f=0.50 only):
- Existing `stream_bench.c`, `gen_data.py`, `gemmini_nm.h`, rocc-tests are NOT touched. New files only:
  `experiments/streaming/gen/gen_prune.py`, `src/prune_kernels.h`, `src/prune_bench.c`, `scripts/prune_build.sh`,
  `scripts/prune_spike.sh`, server launcher (later).
- One program = one variant (so 48 jobs): `<layer>_berkeley_full` (6), `<layer>_unstr_dense_f50` (6),
  `<layer>_chan_dense_f{75,50,25}` (18), `<layer>_block_skip_f{75,50,25}` (18). Berkeley uses unpruned weights (tag full),
  so unstr_dense vs berkeley is a real value-independence check.
- Masks per spec in `gen_prune.py` (same A and dense W as gen_data.py, same seeds). chan: B packed to K x f*N, reference =
  A @ B'; block: B zero outside kept 16x16 blocks, plus a (K/16) x (N/16) byte map `l_BMASK`.
- block_skip design choice: (a) software issue, adapted from the stream tiler (`nm_stream_impl`): per output block,
  only K tiles with a kept block are visited, A tile and kept B tiles are mvin'd, preload/compute only kept blocks;
  empty column tiles get one zero-weight compute so C is 0. Rejected (b) compaction + LOOP_WS: the K compaction differs
  per column tile, so A would need gathering per column tile too (CPU copies of ~K*N*f bytes plus M*K per tile, far more than
  Berkeley's whole run of 1.4M cycles on ffn1), and LOOP_WS A is shared across all J tiles. The work list and the mask read are
  inside the timed region (documented in the files).
- NEG: `-DPB_NEG` flips one C element before the check; mutant: `-DPB_MUTANT` drops one kept block (block_skip) / one
  column tile (others). Test-only masks `blocktest_cols` (empty column tiles) and `blocktest_none` for edge and small.

## RESUME HERE
- Done: reading listed above. No files changed except this worklog (uncommitted, untracked).
- Running: nothing (no server jobs, no local jobs).
- Findings: bench source + data generator are in this repo (`experiments/streaming/src/stream_bench.c`,
  `gen/gen_data.py`); stock reference logs already contain `berkeley` cycles per layer.
- Next steps:
  1. Read `src/stream_bench.c`, `gen/gen_data.py`, `scripts/build.sh`, `spike_all.sh`, run-flow.sh `pattern` stage
     (spike + srv parts), `tools/pattern_flow.py`, `tools/pattern_srv_driver.sh`, `worklogs/server.md`.
  2. Create branch `pruning-baselines` from `current-working-branch` in this repo.
  3. Write plan here: gen_data masks (unstr / chan / block, top-|w| with lowest-index ties, exact kept count);
     variants as new run_mask bits or new programs; block_skip design (a) per-block software issue vs (b) compaction
     + LOOP_WS, pick faster correct one; NEG tests per new check; mutant (block_skip dropping one block).
  4. Spike all 54 configs + NEG + mutant, then server upload/launch (quota 12, stock sim only), hand back.
