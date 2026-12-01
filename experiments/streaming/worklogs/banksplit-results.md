# banksplit-results

Goal: copy back and verify the 2026-11-23 bank-split server runs (nm24, nm48, nm816, rot180 stock), fetch nm24 area, launch nm48 area.

## Step 1 (2026-12-01): tooling
- Copy back + verify: `run-flow.sh pattern-finish <pat> <flow folder>` (tar over ssh via server python3 tarfile, sha256 check, parse_fixa.py, collect.py, verify_all.py --mode run, area flow, summary).
  It would also launch the area flow (`synth_area.sh`) for each pattern; I set `AREA_FLOW=/bin/true` so no area run starts from it. Area handled separately (fetch_area.sh, parse_area.py).
- Server run folders nm24/nm48/nm816 all have run.info, SHA256SUMS, STATUS=ALL_DONE (first ls head had cut them off). Not an anomaly.

## Step 2: copy back (2026-12-01, `run-flow.sh pattern-finish` with AREA_FLOW=/bin/true)
- Copied to `experiments/streaming/investigate/runs/<same name>`; SHA256SUMS ok and server vs local file-list sha256 identical (flow folder `copyback.*.sha256`, `finish.out`).
  nm24 `20261123-145434-nm24-srv`, nm48 `20261123-150442-nm48-srv`, nm816 `20261123-151155-nm816-srv`: 122 logs each. Flow folders: `20261117-145939-nm24-flow`, `20261123-143835-nm48-flow`, `20261123-144244-nm816-flow`.
- rot180 stock `20261123-143334-rot180-stock-srv` copied by the same tar method, 12 files, SHA256SUMS ok, server/local lists identical.

## Step 3: verification (verify_all.py --mode run, outputs `<flow>/verify_all.out`)
Each nm run: ALL CHECKS PASSED (89 checks, 0 skipped). summary.md per flow: Berkeley dense 52/54, nm_sparse_* 6/6, RTL NEG asserts 32/32, streaming benches all [v], no [NOT VERIFIED], no "(timeout)" in any log.
jobs.tsv: 34 non-zero exits per run = 32 NEG (expected assert texts matched) + 2 known Berkeley fails:
- `global_average` (B5) and `gemmini_counter` (B4), `worklogs/berkeley-issues.md`; decisive line `SimTSI.scala:21 assert(!error, "*** FAILED *** (exit code = %d)")` in `<run>/<chip>.global_average.seed1.log` and `.gemmini_counter.seed1.log`. They also fail on stock.
Real failures: 0 in all three runs. The flow's exit non-zero comes only from these 2 known Berkeley entries.
rot180 stock: jobs.tsv exit 0 at 381,465 s wall (cap 2,000,000,000); log `stock.conv_with_input_dilation_and_rot180.seed1.log`: "CPU conv took 166308315 cycles", "Gemmini conv took 108231 cycles", $finish. Source prints the mismatch dump only on failure and none is in the log: output matched. verify_all.py --mode run ALL CHECKS PASSED (7 checks, 2 skipped). The nm runs' rot180 jobs also exit 0 (jobs.tsv line 123).
Anomalies: none in run folders (run.info, SHA256SUMS, STATUS present in all). rot180 run.info records the old pre-bank-split source hashes (stock sim, unchanged).

## Step 4: nm24 area
Fetched `area/runs/20261123-151810-GemminiNMRocketConfig-nangate45-area` (fetch_area.sh, sha256sum -c OK). `parse_area.py --compare` vs stock `20261117-145438-...`: logic 1,547,317.2 -> 1,645,040.6 um^2 (+6.32%), flops 98,889 -> 111,643 (+12.90%), cells 996,536 -> 1,036,310, SRAM bits 2,621,440 both (area.txt of each run).

## Step 5: nm48 area launched
`~/area/runs/20261201-150231-GemminiNM48RocketConfig-nangate45-area`, `synth_area.sh GemminiNM48RocketConfig nangate45`, nohup setsid, sims 0 on box, sv2v running. nm816 area not launched.

## RESUME HERE
Done: steps 1-5. Running: nm48 area (path above). Next: wait STATUS DONE, fetch_area.sh, parse_area.py --compare. Key cycle tables use summary.md in each flow folder (verified only, same build).
