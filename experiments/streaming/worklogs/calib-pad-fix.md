# calib-pad-fix: int8 calibration max over real tokens only (accuracy pipeline)
Plan: worklogs/accuracy-diag.md "calib-pad-fix". Laptop only, server quota 0.

## Step log
- 2026-11-23 read plan. nm_acc.py calibrate edited: mask dict `cur`, hook takes max over `inp[0][mask]`.
- test_calib.py written, PASS (9/72 layers differ in NEG); mutant (HEAD nm_acc.py in scratch mut/) FAILS exit 1. reeval_int8.py written.
- collect.py --runs/--out added; default run rewrote results/mrpc_accuracy.csv byte-identical (sha256 118342bc...ce49d65a9 before and after, git shows no diff).
- run_queue.sh: --save for every pattern; new env RUNS_DIR (+ run_config.py --runs-dir) so retrain runs land in runs-retrain25/ (default collect would die on duplicate pattern/seed in runs/). Parents still read from runs/. 5.8 GB checkpoints now, 885 GB free.
- Launched chain (scratchpad chain.sh): reeval 12 runs -> reeval/, then queue calibpad25 (9 x 25%) -> runs-retrain25/. Logs queues/calibpad/{CHAIN,reeval.out}, queues/calibpad25/STATUS.
