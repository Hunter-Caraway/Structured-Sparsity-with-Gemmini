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

## 2026-12-02 step 3: Spike, commit, server launch
- Spike (scratch libgemmini `build/spike/nm24`, `--extlib`): logs `experiments/streaming/investigate/runs/20261202-pruning-speed-spike/`
  (on branch `pruning-baselines`, commit 4653905): `full/` 52 pass (48 programs + 4 test-mask programs), `neg/` 48 of 48 fail
  the check as required, `mut/` 47 of 48 fail as required (edge_chan_dense_f25 has BN=16, so the "drop one column tile" mutant
  is a no-op there; expected). `blocktest_cols/none` (empty column tiles, no kept block) pass, so the zero-weight path is covered.
  Spike cycle numbers are not timing. No shared file touched, so Berkeley's 54 dense tests not re-run (nothing they use changed).
- Server: stock sim sha256 84c2264a... (same as recorded). Run folder `~/sinv/runs/20261202-143023-prune-speed-srv`,
  driver pid 1414262 (`pattern_srv_driver.sh`, nohup setsid), QUOTA 12, 48 jobs longest-first, timeout 150M cycles each.
  STATUS file: `<run folder>/STATUS` (RUNNING / ALL_DONE). Launcher: `experiments/streaming/tools/prune_srv_launch.sh`.
- Finish estimate [E, not measured]: stock ffn1 two-variant job took 44,621 s (`20261123-145434-nm24-srv/jobs.tsv`); one-variant
  jobs here are likely about half, so the longest finish ~6-12 h, whole run ~8-14 h; block_skip may be slower.

## 2026-12-10 step 4: copy back, collect script
- Copied `~/sinv/runs/20261202-143023-prune-speed-srv` (153 files incl. bin/) to
  `experiments/streaming/investigate/runs/20261202-143023-prune-speed-srv/` (python3 tarfile over the ssh socket; read-only on server).
  sha256 of all 153 files on both ends: lists identical (diff empty). `sha256sum -c SHA256SUMS` on the laptop copy: all OK (151 entries).
- `experiments/streaming/tools/collect_prune_speed.py <run> -o <csv>`: reads jobs.tsv, parses `<mode> total N` and the `-> verified` line per log,
  speedup = berkeley_full / variant per layer. Exit 1 (no CSV) on missing log, not exactly one total or check line, not verified, job exit != 0, no berkeley_full.
- Output: `experiments/streaming/results/prune_speed.csv` (48 rows, all verified).
- NEG (temp copies in scratchpad, run folder untouched): (a) edge_block_skip_f25 check line -> MISMATCH: rc=1; (b) small_chan_dense_f50 log deleted: rc=1;
  (c) edge_berkeley_full total line broken: rc=1 (2 errors). No CSV written in any of them.
- Findings (from the CSV): block_skip is slower than berkeley_full in 16 of 18 cases (6 layers x 3 fractions); only bert_ffn2 f25 (1.17), small f25 (1.09)
  are faster. chan_dense f25 speedups (3.6-4.5x on large layers) exceed the 4x kept-fraction ideal on bert_ffn1/ffn2/rn50_conv; f75 ones (1.30-1.49) mostly exceed 1.33.
  Not investigated.

## RESUME HERE
- Done: code, Spike tests, commit 4653905; server run finished and copied back with checksums verified; collect script + CSV + NEG tests (step 4).
- Running: nothing.
- Findings: see step 4.
- Next: user decision on the anomalies (block_skip slowdowns, chan_dense above the ideal ratio); plots/paper numbers need user approval.
