# merge-pruning-baselines (2026-12-10)
Verification (laptop worktree /home/hunter/gemmini-sparsity-pb, branch pruning-baselines):
- git status clean at start.
- `sha256sum -c SHA256SUMS` in investigate/runs/20261202-143023-prune-speed-srv: all OK, rc 0.
- `collect_prune_speed.py <run> -o scratch.csv` rc 0; `cmp` with results/prune_speed.csv rc 0 (identical, 48 rows + header).
- `chan_counter_ratios.py` rc 0.
- `experiments/accuracy/test_calib.py` (~/venvs/sparsity-acc/bin/python) rc 0: PASS and PASS (NEG).
- `parse_area.py --compare` on stock, nm24, nm48, nm816 runs (from experiments/streaming/area) rc 0.
- Largest added file: yosys.log 10.7 MB (<50 MB); no checkpoints, no secrets by name.
- pruning-baselines-spec.md is tracked on the branch; line 3 says STATUS: FROZEN.
- Decision (option 1) appended to chan-superlinear.md, committed.

## RESUME HERE
Done: verification, decision commit. Next: push, PR, merge, fetch, report.
