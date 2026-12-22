Autonomy: unsupervised

# Plan: Gemmini N:M sparsity, continued work

Status: onboarding (2026-12-21). This is a state-and-options document. No new milestone is approved yet. The
Stage 2 plan and its second opinion come after the user picks the next research thread (see "Open decisions").

## Rules: which instructions win
1. **The user's global playbook** (`~/.claude/CLAUDE.md`) governs roles (the master chat orchestrates and agents do
   the work), model choice per task, usage-limit fallbacks, and git in unsupervised mode. Agents may commit and push
   only to `t3/...` or `feat/...` branches, never to `main`. There is one PR per subsystem or milestone, and the
   user reviews at merge.
2. **The repo's `AGENTS.md`** still binds every agent, including in unsupervised mode:
   - No simulator rebuild without the user's approval.
   - At most 12 simulations on the server at once.
   - Never modify recorded run folders, logs or `verification/bin/`.
   - Spec before code (`STATUS: FROZEN`).
   - Every number cites its log.
   - `// changed:` tags in Berkeley code.
   - The dense build stays unchanged.
3. **The repo's `CLAUDE.md`** sets coordinator habits (monitoring, VPN steps, 50-line reports). Where its model
   defaults differ from the global model table, the global table wins.
4. Anything destructive, secret-related, or touching real hardware still needs the user's OK. Long builds and sims
   also need the user's OK first, with a time estimate.

## Where things live
| What | Where |
|---|---|
| This repo (docs, scripts, benchmarks, results) | `~/.t3/projects/structured-sparsity-with-gemmini` (T3 project "Gemmini Sparsity") |
| RTL fork | `Hunter-Caraway/gemmini` @ `sparse-nm` = `7b19c038` (2026-11-17), 14 commits on `8c3f9923` |
| Spike model fork | `Hunter-Caraway/libgemmini` @ `sparse-nm` = `4886238d`, 8 commits on `ea8f7ed` |
| Tests fork | `Hunter-Caraway/gemmini-rocc-tests` @ `sparse-nm` = `2ad1fd36`, 8 commits on `7c540b3` |
| Chipyard + simulators | server only: `ai-user@ai-1769.floridapoly.org:/home/ai-user/chipyard`, runs in `~/sinv/runs/` |

Verified 2026-12-21:
- The gemmini `sparse-nm` submodule pointers equal the libgemmini and rocc-tests heads.
- `.gitmodules` points at the Hunter-Caraway forks.
- 8:16 (`GemminiNM816RocketConfig`) and bank-split (`ec91f132`, `d185001a`) are on the pushed `sparse-nm`. The
  "not pushed" note in `worklogs/bank-split-impl.md:47` is stale.
- libgemmini `master`'s 7 extra commits are upstream Berkeley commits, not ours.
- Every remote branch of this repo is merged into `main`.

## Current state (numbers from README, sources cited there)
- **Done:**
  - 2:4, 4:8 and 8:16 sparse weight-stationary mode in RTL, Spike and tests, plus `LOOP_WS` sparse loop and
    bank-split.
  - Speedup over Berkeley's dense `LOOP_WS`: 1.09–1.56x (2:4), 1.02–1.45x (4:8), 1.02–1.38x (8:16).
    Source: `experiments/streaming/investigate/runs/*-flow/summary.md`.
  - Area: +6.3 / +11.1 / +18.9 % logic (`experiments/streaming/area/runs/*/area.txt`).
  - BERT-base MRPC fp32 accuracy within noise of dense (`experiments/accuracy/results/mrpc_accuracy.csv`).
  - Tests: 52 of Berkeley's 54 dense tests pass. `global_average` and `gemmini_counter` also fail on Berkeley's own
    chip, so this is not a regression. 6/6 sparse tests and 32/32 NEG tests pass.
- **In progress (README):**
  - Accuracy for the other pruning baselines (speed is done, `experiments/streaming/results/prune_speed.csv`).
  - Int8 accuracy fix (`worklogs/accuracy-diag.md`, RESUME HERE).
  - Switching `run-flow.sh area` to Nangate45.
- **Future work (README):** lower-density patterns 1:4, 2:8 and 4:16 (needs N < M/2 hardware and a better
  retraining recipe), and FPGA or place-and-route implementation.
- **Draft, not frozen:** `worklogs/wide-act-fix-spec.md` (4x-wide activations for the 25% patterns).

### Known inconsistencies to resolve (not fixed yet)
- The README int8 numbers come from `experiments/accuracy/reeval/` (after the calibration fix). The CSV still holds
  the pre-fix int8 rows, because `collect.py` ignores `reeval/`. The CSV does not back the README's int8 claims.
- Int8 seed spread (dense 71–78 %) is larger than the claimed sparse-vs-dense gaps (±3 points) with 3 seeds.
- `experiments/accuracy/queues/calibpad25/`: the 2:8 s1 run stopped mid-epoch on the old machine (`/home/hunter`).
  It is dead, and 2:8 s2/s3 and 4:16 were never queued.
- `diag/int8_probe` found that outlier-channel splitting gives 83–86 % int8 on one seed each (dense and 2:4). This
  is not in the README or the CSV. It is the leading candidate fix.
- `worklogs/pruning-baselines-speed.md:70`: block_skip slowdown anomalies are waiting on a decision.
- `fixes-wip/` holds superseded 2026-11-03 fixlogs from the old machine, and nothing references them.
- `sparsity.code-workspace` and the accuracy `run.info` files use `/home/hunter/...` paths.

## Milestone 0: working environment (blocks everything)
This laptop has none of the following: Chipyard, conda, a RISC-V gcc, spike, verilator, java/sbt, the accuracy venv
(`~/venvs/sparsity-acc`), `gpclient` (VPN client), or `~/.ssh`. Even the laptop stages of `run-flow.sh`
(`spike-lib`, `tests`, `spike`, `check`) cannot run here.

Options (time estimates are rough and unmeasured):
- **A. Native Chipyard 1.14.0 on the laptop** at `~/chipyard`, the same commit as the server
  (`1.14.0-36-gbfa5699f`). This means conda env + toolchains + submodules, with the forks checked out at
  `sparse-nm`. Matches what `run-flow.sh` expects. Estimate: about 1–3 h and tens of GB.
  This gives Spike, test builds and `sbt` compile locally.
- **B. A container** (docker/podman are installed) with Chipyard 1.14.0. Same capability, isolated, but
  `run-flow.sh` would need path changes.
- **C. Server only.** Run the Spike and sbt stages on `ai-1769` as well. No local setup, but every step needs the VPN,
  and `run-flow.sh` assumes Spike runs locally.
- **Accuracy venv** (any option): `python -m venv ~/venvs/sparsity-acc` + torch (CPU) / transformers / datasets.
  This is minutes, and CPU training is about 20–40 min per run on 16 cores.

Only the user can do these steps:
- Install `gpclient` (sudo).
- Create an SSH key and authorize it on `ai-1769`.
- Connect the VPN.

After that, `run-flow.sh` needs `ControlPath=/tmp/claude-1000/cm-%C`. Check that this path still matches this
machine's uid before relying on it.

## Candidate next milestones (each waits on a user decision)
1. **Int8 PTQ fix.** Apply outlier-channel splitting (or another recipe) across all patterns and 3+ seeds. Then
   make `collect.py` and the CSV back every README int8 number. Laptop CPU only, no simulator.
2. **Pruning-baselines accuracy.** Unstructured, channel and block accuracy runs (spec FROZEN in
   `worklogs/pruning-baselines-spec.md`). Also resolve the block_skip anomalies.
3. **25 % patterns.** Retraining recipe for 1:4, 2:8 and 4:16. If those are to run on the array, freeze
   `wide-act-fix-spec.md` and implement it in RTL and Spike (needs a server rebuild, which needs approval).
4. **Area tooling.** Switch `run-flow.sh area` to the Nangate45 flow.
5. **Hardware implementation** (FPGA or place-and-route): no spec yet.
6. **Housekeeping.** Archive `fixes-wip/`, fix the `/home/hunter` paths, and add a small test suite for this repo's
   own Python scripts (it has none; `verify_all.py` is the closest thing).

## Open decisions for the user
1. Paper: was it submitted, and is there a new target or venue? This sets priorities.
2. Environment route: A, B or C above. Will you do the VPN and SSH setup?
3. Which research thread comes next: 1, 2, 3, 4 or 5 above.
4. Archive or delete `fixes-wip/`?

## Progress notes
- 2026-12-21: Onboarding. Cloned the repo, registered the T3 project, surveyed the repo and forks with Haiku
  readers, and wrote this file. Fixed stale facts in `AGENTS.md` and `CLAUDE.md` (branch `t3/onboarding`).
