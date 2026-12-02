# accuracy-diag: diagnose int8 PTQ drop and 25%-pattern collapse (MRPC)

Agent worklog. Diagnose and plan only; no tracked code edited, no training runs, server quota 0.
Inputs: worklogs/accuracy.md ("MRPC results, 21 runs"), experiments/accuracy/{nm_acc.py,run_config.py,...},
experiments/accuracy/results/mrpc_accuracy.csv (the brief's `results/mrpc_accuracy.csv` lives here).
Diag scripts: experiments/accuracy/diag/*.py (new), logs: experiments/accuracy/diag/logs/.

## Step log
- 2026-11-23 read code + logs. Checkpoints present for 12 runs only (dense x3, 2:4/4:8/8:16 x3).
  The 9 runs of 1:4/2:8/4:16 have none: run_queue.sh:69 passes --save only for dense|2:4|4:8|8:16 (by design).
- Hardware grouping: gemmini_nm.h header "weights w are k x j ... every group of m rows keeps n values"
  (groups along k = reduction dim, per output column). nm_acc.py:46 groups along `in` per output row of
  W[out,in]; B = W^T so these are the same groups. Mask axis matches hardware.
- gemmini_nm.h:44 `_Static_assert((NM_N) >= 1 && (NM_M) == 2 * (NM_N), "sparse mode needs m == 2*n")`:
  hardware has no 1:4/2:8/4:16 mode; a 25% model would run on the 2N:M hardware with extra zero weights.
- Final train loss (train.log "epoch=2 done loss="): 1:4 0.563/0.538/0.589, 2:8 0.490/0.491/0.499,
  4:16 0.464/0.471/0.478; 2:4 0.232/0.159/0.185; dense 0.284/0.210/0.225. Train-set majority entropy
  ln-loss = 0.631 (train pos 2474/3668 = 0.6745, diag/logs/int8_probe-dense-s1.log "data" line).
  25% runs underfit (loss barely under the predict-majority loss); no divergence/NaN.
- Majority baseline measured: val pos 279/408, acc 0.6838, F1 0.8122 (diag/logs/int8_probe-dense-s1.log).
- Wrote diag/int8_probe.py (repro gate vs train.log, per-layer range stats, ablations) and
  diag/sparsity_probe.py (one-shot prune accuracy, kept frac, energy kept). Running on seed 1:
  logs diag/logs/int8_probe-dense-s1.log, diag/logs/sparsity_probe-s1.log.
- int8_probe dense s1 (diag/logs/int8_probe-dense-s1.log): REPRO OK (fp32 0.843137, int8 0.686275 = train.log).
  Weights-only int8 acc 0.843137 (no drop) -> the drop is activation quantization only.
  GROUP lines: ffn_out (FFN 2nd Linear, input = GELU output) amax/p99.99 mean 8.3 max 39.4, share of real-token
  inputs that round to 0 under the max scale mean 0.606 max 0.986 (layer.9: amax 92.51, p99.99 4.86, zero 0.986;
  layer.10: amax 144.20, p99.99 3.66, zero 0.984; layer.2: 68.60 / 4.22 / 0.974). One channel per layer
  (1046, 2189, 1072) sets the scale. ffn_in (input = LayerNorm output) amax 41-103 from channels 381/308,
  zero share mean 0.294. qkv / attn_out zero share ~0.10. Known BERT outlier-channel effect.
- sparsity_probe s1 (diag/logs/sparsity_probe-s1.log): non-pruned params zero_frac 0 in all 4 ckpts
  (embeddings/pooler/classifier not masked); 50% ckpts kept 0.500000 per layer, N:M OK; one-shot 25% prune
  kept frac 0.250000 per layer (all 7 steps). Energy (sum w^2) kept: dense->50% 0.868-0.920; 50%->25%
  0.713-0.778; dense->1:4 0.619-0.641. One-shot fp32 acc: dense->2:4 0.343, 2:4->1:4 0.316 (pred_pos 0.000),
  4:8->2:8 0.316, 8:16->4:16 0.316. 2:4 recovered from 0.343 to 0.848 in 3 epochs, so the retrain loop works;
  25% retrains start from a deeper hole (energy ~0.72-0.78 vs ~0.87-0.92) and stop at loss 0.46-0.59.
- int8 ablations dense s1 (diag/logs/int8_probe-dense-s1.log, fp32 0.843137, recipe int8 0.686275):
  W-only 0.843137; A-only 0.742647; only qkv 0.852941; only attn_out 0.845588; only ffn_in 0.838235;
  only ffn_out 0.747549; all but qkv 0.713235; all but attn_out 0.693627; all but ffn_in 0.754902;
  all but ffn_out 0.840686. Per-tensor clip (all 72): p99.99 0.752451, p99.9 0.622549, MSE 0.718137.
  => ffn_out input quantization causes nearly all the drop (alone -9.6 pts; removing it leaves -0.25 pts);
  ffn_in adds a second-order loss once ffn_out is also int8. Clipping does not fix it (clipping the outlier
  channel hurts as much as coarse resolution).
- dense s2 quick (diag/logs/int8_probe-dense-s2.log): REPRO OK (0.867647 / 0.700980); same pattern,
  ffn_out amax/p99.99 mean 9.4 max 50.0, zero share max 0.993.
- Launched quick probes with new variants (pad-excluded max, SmoothQuant a=0.5/0.75, +ffn_out fp32):
  diag/logs/int8_probe-dense-s1-quick.log, dense-s2 (already running with new script).
- dense s2 quick (diag/logs/int8_probe-dense-s2.log; fp32 0.867647, recipe int8 0.700980): p99.99 0.803922,
  p99.9 0.767157, MSE 0.674020, max on real tokens only 0.720588, SmoothQuant a=0.5 all 72 0.397059,
  a=0.5 + ffn_out fp32 0.867647, a=0.75 all 72 0.470588, a=0.75 + ffn_out fp32 0.865196.
  SmoothQuant with per-tensor weights wrecks ffn_out (moves the outlier into one weight column, which then
  sets the per-tensor weight scale); on the other 60 Linears it is lossless.
- Added "all but ffn_out int8" to --quick; launched quick probes 2:4 s1 then dense s3 (sequential,
  scratchpad q.sh), logs diag/logs/int8_probe-2_4-s1.log, int8_probe-dense-s3.log.
- Added OCS (outlier channel splitting) variant + --ocs-only flag to int8_probe.py; queued OCS-only runs on
  dense s1, s2 (logs diag/logs/int8_probe-ocs-dense-s1.log, -s2.log). 25% run wall time ~22 min each
  (queues/full2/STATUS START/END, e.g. 2:8 1 03:46:38 -> 04:08:37).

## Diagnosis 2: 25% patterns (1:4, 2:8, 4:16) collapse / underfit -> DESIGN CHOICE (training budget)
Ruled out (no bug found):
- Mask axis: nm_acc.py:46-59 groups along `in` per output row = gemmini_nm.h "k x j ... every group of m rows"
  of B = W^T (reduction dim). test_nm.py checks it against an nm_prune port (accuracy.md, PASS).
- Kept fraction: one-shot 25% prune kept 0.250000 in every one of 72 layers (sparsity_probe-s1.log ONESHOT).
- Embeddings/pooler/classifier unmasked: zero_frac 0.00e+00 in all 4 ckpts (sparsity_probe-s1.log CKPT).
- Mask fixed before training: apply_nm (run_config.py:371) runs before A.train builds AdamW (nm_acc.py:148),
  custom_from_mask keeps pruned weights at 0; verify after retrain OK (train.log "nm verify after retrain").
- Retrain loop works: dense->2:4 one-shot 0.343 -> 0.848 after retrain (sparsity_probe-s1.log, CSV).
- Q/K/V/attn-out/FFN all pruned: every one is a weight matmul Gemmini can run sparse; consistent with HW.
Cause: one-shot 50%->25% prune keeps only 0.713-0.778 of the weight energy (dense->50%: 0.868-0.920) and
drops every model to all-negative (acc 0.316, pred_pos 0.000); 345 steps at peak lr 2e-5 then end at train
loss 0.46-0.59 vs 0.631 for predicting the majority (train.log "epoch=2 done"), i.e. underfit. The ASP
recipe (one-shot, fixed mask, retrain with the dense recipe) is designed for 50% (2:4); at 75% on a 3.7k-
example task it does not recover. Recipe choice, documented in accuracy.md "Method decisions".
Side note: gemmini_nm.h:44 static-asserts NM_M == 2*NM_N, so 25% patterns have no hardware mode yet.
- dense s1 quick (diag/logs/int8_probe-dense-s1-quick.log): max real tokens only 0.713235 (recipe 0.686275);
  SmoothQuant a=0.5 all 0.441176, a=0.5 + ffn_out fp32 0.848039, a=0.75 all 0.612745, a=0.75 + ffn_out fp32 0.833333.
- 2:4 s1 quick (diag/logs/int8_probe-2_4-s1.log): REPRO fp32 0.848039 / int8 0.664216; all but ffn_out int8
  0.828431. Same cause in a sparse model.
- OCS dense s1 (diag/logs/int8_probe-ocs-dense-s1.log): q=0.99 extra K qkv +1.40% attn_out +1.04%
  ffn_in +3.23% ffn_out +1.27%; acc 0.848039 f1 0.891608 (fp32 0.843137; recipe int8 0.686275).
  Per-tensor int8 W and A kept; fully recovers.

## Diagnosis 1: int8 PTQ drop -> DESIGN CHOICE (per-tensor max scale vs BERT outliers) + one minor BUG
Checked and fine: weights quantized after N:M masking (finalize_masks run_config.py:382 before quantize :406;
verify_nm_int8 OK); weights symmetric max|w|/127 (nm_acc.py:208), round-half-even, clamp [-128,127] (only
-128 is unreachable for weights; harmless); exact integer accumulate + one float scale s_w*s_x (nm_acc.py:217-220)
matches Gemmini int32 acc + acc_scale; LN/GELU/softmax/QK^T/AV/embeddings/pooler/classifier stay fp32 and output
stays float (both more lenient than the chip, so they cannot cause the drop); eval uses the quantized model
(run_config.py:409). The harness reproduces every recorded number (REPRO OK in each diag log).
Root cause: per-tensor max scale on the input of the FFN second Linear (`output.dense`, input = GELU output).
One channel per layer reaches 68-144 while p99.99 is ~4, so 97-99% of inputs round to 0 in layers 2, 9, 10
(int8_probe-dense-s1.log STATS/GROUP). Weights-only int8 costs 0.000; int8 on ffn_out alone costs 0.096;
everything except ffn_out costs 0.0025 (dense s1); 2:4 s1 all-but-ffn_out 0.828 vs fp32 0.848. Seed spread:
the scale is set by one outlier token/channel, which differs per model and calib sample.
Clipping within per-tensor does not fix it (p99.99 0.752/0.804, MSE 0.718/0.674 on s1/s2): the outlier
channel carries signal. SmoothQuant with per-tensor weights fails on ffn_out (0.441/0.397) but is lossless on
the other 60 Linears.
BUG (minor): nm_acc.py:233 `float(inp[0].abs().max())` takes the max over padded positions (dynamic padding,
batches of 64, nm_acc.py:237). Pads never reach the logits and do not exist at batch-1 on Gemmini, yet set
the scale (layer.11 qkv amax 29.54 all vs 23.49 real tokens). Real-token max: s1 0.713 vs 0.686, s2 0.721 vs
0.701 (+2-3 pts). Does not close the gap on its own.
- OCS dense s2 (diag/logs/int8_probe-ocs-dense-s2.log): q=0.99 extra K qkv +1.38% attn_out +1.04% ffn_in +3.22%
  ffn_out +1.28%; acc 0.862745 f1 0.902439 (fp32 0.867647, recipe 0.700980). OCS dense s1 q=0.999 (+0.13-0.25% K):
  0.830882 (int8_probe-ocs-dense-s1.log).
- dense s3 quick (diag/logs/int8_probe-dense-s3.log): REPRO 0.850490 / 0.779412; all but ffn_out 0.845588;
  p99.99 0.816176; p99.9 0.705882. Queued OCS-only on 2:4 s1, 4:8 s1 (int8_probe-ocs-2_4-s1.log, -4_8-s1.log).

## Fix plans
### calib-pad-fix (BUG, int8; small, no methodology change)
- nm_acc.py:226-241 `calibrate`: keep the batch's `att.bool()` in a dict set inside the loop (:237) before each
  forward; hook (:232-234) takes `inp[0][mask].abs().max()` (real tokens only). Docstring: "over real tokens".
- New test `experiments/accuracy/test_calib.py`: tiny random BertForSequenceClassification (12 layers so
  pruned_linears finds 72; hidden 32, heads 2, intermediate 64). Rows of lengths 5/20/37. Check: calibrate on
  one padded batch == max over calibrate([row]) per row (no pads), all 72 layers, rel 1e-6. NEG/mutant: a local
  copy of the old all-positions max must differ from the per-row result in >= 1 layer (pick a seed where it
  does; assert it), proving the check catches the bug. Runtime < 1 min.
- Never touch recorded runs. New `reeval_int8.py`: loads a run's checkpoint, re-evals fp32 (must equal the run's
  train.log RESULT fp32 within 1e-6, else exit 1), re-verifies N:M, calibrates, writes
  `reeval/<ts>-mrpc-<pat>-s<seed>-<recipe>/` (run.info with parent run + ckpt sha256, train.log RESULT lines,
  result.json, SHA256SUMS, DONE). collect.py: add `--runs`/`--out` args so it builds a separate CSV.
- run_queue.sh:69: pass --save for every pattern (418 MB per ckpt, `du`; 885 GB free, `df`), so future int8
  changes need no retrain.
- Reruns: int8 only. 12 runs with ckpts: re-eval ~3 min each = ~40 min [E] (diag eval times 85-100 s + load).
  9 x 25% runs have no ckpt: retrain + save, 22 min each = ~3.3 h [E] (queues/full2/STATUS), or fold into the
  25% decision below. fp32 numbers are unchanged by this fix.
### int8 recipe (DESIGN CHOICE; options for the user, per-tensor activation scale kept in all)
- A. Keep per-tensor max (+calib-pad-fix), report as naive PTQ: s1/s2 0.713/0.721 vs fp32 0.843/0.868. No
  method change; int8 stays ~13 pts down and seed-noisy.
- B. Outlier channel splitting (OCS): channels with calib max above T = 99th pct of per-channel maxes are sent
  as k = ceil(max/T) equal copies of x/k against duplicated weight columns. Gemmini still sees per-tensor int8
  W and A; cost +1.0-3.2% K (q=0.99). Measured: s1 0.848 (fp32 0.843), s2 0.863 (fp32 0.868).
  Method change (preprocessing + extra MACs on the speed axis; duplicate columns must be placed N:M-legally,
  i.e. <= N copies per M-group, roughly 2x the extra K on 50% patterns [E]) -> needs user + spec. RECOMMENDED.
- C. Keep the 12 ffn_out Linears fp32 on CPU: s1 0.841, 2:4 s1 0.828, s3 0.846. Moves 1/3 of encoder Linear
  MACs (768x3072 of 4x768^2+2x768x3072 per layer) off Gemmini -> hurts the speed claim. Not recommended.
- D. QAT (per-tensor fake-quant in the retrain): retrains all 21 runs ~7.7 h [E]; most work, changes training.
### 25% retrain recipe (DESIGN CHOICE)
- S1. Report as-is: "fine-tune-only ASP (3 ep, lr 2e-5) does not recover 75% N:M on MRPC". No method change;
  25% Pareto points sit near majority (0.684/0.812).
- S2. Longer/hotter 25% stage, optionally with logit distillation from the same-seed dense model: e.g. 10 ep,
  lr 5e-5..1e-4. 1:4 epoch = 418 s (train.log) -> ~70 min/run, 9 runs ~10.5 h [E]; +KD ~14 h [E]. Method change
  (budget differs per pattern; must be stated) -> user. RECOMMENDED as a 1-seed pilot first (1:4 s1, ~70 min [E]).
- S3. Gradual pruning (mask updated during training, e.g. SR-STE or 2:4->1:4 over epochs): changes the fixed-mask
  ASP method, more code, similar time. Only if S2 pilot fails.

## Final numbers (acc; each REPRO-gated against its run's train.log)
| ckpt | fp32 | recipe int8 | real-token max | all but ffn_out | p99.99 clip | OCS q=0.99 | OCS q=0.999 |
|---|---|---|---|---|---|---|---|
| dense s1 | 0.843137 | 0.686275 | 0.713235 | 0.840686 | 0.752451 | 0.848039 | 0.830882 |
| dense s2 | 0.867647 | 0.700980 | 0.720588 | - | 0.803922 | 0.862745 | 0.857843 |
| dense s3 | 0.850490 | 0.779412 | 0.779412 | 0.845588 | 0.816176 | 0.830882 | 0.838235 |
| 2:4 s1 | 0.848039 | 0.664216 | - | 0.828431 | - | 0.843137 | 0.845588 |
| 4:8 s1 | 0.838235 | 0.740196 | - | - | - | 0.843137 | 0.848039 |
Sources: diag/logs/int8_probe-dense-s1.log, -dense-s1-quick.log, -dense-s2.log, -dense-s3.log, -2_4-s1.log,
-ocs-dense-s1.log, -ocs-dense-s2.log, -ocs-2_4-s1.log, -ocs-4_8-s1.log. OCS spread vs fp32: -2.0 to +0.5 pts over 5 ckpts.
int8_probe.py grew during the session (smooth, OCS, --ocs-only added); older logs lack the later variants.
Note: the 4:8 s1 checkpoint at q=0.999 beats its fp32 (0.848 vs 0.838): within n=408 noise (1 example = 0.0025).

## RESUME HERE
Done: diagnosis of both findings, fix plans (sections above). Diag scripts experiments/accuracy/diag/
{int8_probe.py,sparsity_probe.py}, logs in diag/logs/. No tracked file edited, no training run, server unused.
Running: nothing.
Findings: (1) int8 drop = DESIGN (per-tensor max scale vs BERT ffn_out outlier channels) + minor BUG
(calibration max includes pad tokens, +0 to +2.7 pts). OCS keeps per-tensor int8 on Gemmini and recovers to
-2.0..+0.5 pts of fp32 at +1-3% K. (2) 25% collapse = DESIGN (ASP one-shot + 3 ep lr 2e-5 underfits at 75%);
mask axis, kept fraction, unmasked embeddings/classifier all verified correct.
Next: user decisions (int8 option A/B/C/D; 25% option S1/S2/S3); then a Sonnet agent implements
calib-pad-fix + chosen int8 option + reeval_int8.py; 25% hardware mode question (gemmini_nm.h:44 m == 2n).
