# Structured Sparsity with Gemmini

Adding 2:4, 4:8 and 8:16 structured (N:M) sparsity to UC Berkeley's [Gemmini](https://github.com/ucb-bar/gemmini)
AI accelerator in [Chipyard](https://github.com/ucb-bar/chipyard), and measuring it in cycle-accurate RTL
simulation (Verilator) against Berkeley's unmodified design. The write-up is a research paper due 15 December 2026.

## What this accomplishes

In N:M sparsity, every group of M weights keeps only N non-zero values (2 of every 4, 4 of every 8, or 8 of every
16). The kept weights are stored compressed at half size, with a few index bits each saying which values were kept,
so the hardware does half the multiplications.

This project:

- **Adds a sparse weight-stationary mode to Gemmini's RTL.** Each processing element holds index bits with its
  weight and an M:1 mux that picks the matching input activation. Sparse mode is switched on with `config_ex`
  rs1[10]. There are three new chip configs: `GemminiNMRocketConfig` (2:4), `GemminiNM48RocketConfig` (4:8) and
  `GemminiNM816RocketConfig` (8:16). Dense builds generate none of the new hardware.
- **Adds instructions that keep the sparse mode fed.** `NM_META_CMD` (funct 26) pushes, clears or loads index tiles
  into a 4-deep FIFO; `LOAD_IDX` (funct 27) and `LOOP_WS_CONFIG_NM` (funct 28) let Gemmini's `LOOP_WS` hardware
  loop run sparse layers (flag: `LOOP_WS` rs1[3]). A bank-split scratchpad layout puts the two activation halves in
  different banks, so both are read in the same cycle.
- **Adds a matching functional model to Spike** (Gemmini's `libgemmini` extension).
- **Adds software and tests.** `gemmini_nm.h` holds the prune/compress/pack helpers, the sparse-mode wrappers and
  the scratchpad tiler. Tests: `nm_sparse_{sw,matmul,debug,perf,loop,protocol,spad}`, plus negative (NEG) tests
  that must trigger every new assert.
- **Measures it against Berkeley's design**, on six real layer sizes, with every output checked against a CPU
  reference.

## Results

Every number below comes from a verified log; the log or run folder is named under each table. Server runs are under
`experiments/streaming/investigate/runs/`.

### Speed (Verilator, cycles)

Speedup = Berkeley's dense `LOOP_WS` tiled matmul / our sparse hardware loop (`sparse_loop`), same chip, same build.
Layers are listed from the most multiply-accumulates (M x K x N) to the fewest.

| Layer (M x K x N) | 2:4 | 4:8 | 8:16 |
|---|---|---|---|
| `bert_ffn1` (128 x 768 x 3072) | 1.31x | 1.20x | 1.15x |
| `bert_ffn2` (128 x 3072 x 768) | 1.53x | 1.41x | 1.34x |
| `rn50_conv` (196 x 2304 x 256) | 1.56x | 1.45x | 1.38x |
| `bert_qkv` (128 x 768 x 768) | 1.24x | 1.14x | 1.09x |
| `small` (64 x 256 x 128) | 1.18x | 1.13x | 1.11x |
| `edge` (36 x 128 x 64) | 1.10x | 1.02x | 1.02x |

Source: `summary.md` in `20261117-145939-nm24-flow`, `20261123-143835-nm48-flow` and `20261123-144244-nm816-flow`
(logs in `20261123-145434-nm24-srv`, `20261123-150442-nm48-srv`, `20261123-151155-nm816-srv`). Seed 1, 150M cycle
limit, DRAMSim2 memory model.

### Area (Yosys + Nangate45, standard-cell logic only, SRAM macros excluded)

| Chip | Logic area (um^2) | vs stock | Flip-flops |
|---|---|---|---|
| Stock (Berkeley) | 1,547,317 | - | 98,889 |
| 2:4 | 1,645,041 | +6.3% | 111,643 |
| 4:8 | 1,718,627 | +11.1% | 122,583 |
| 8:16 | 1,839,468 | +18.9% | 141,855 |

Source: `area.txt` in each folder under `experiments/streaming/area/runs/`.

### Accuracy (BERT-base on GLUE MRPC, 32-bit float, mean of seeds 1-3)

Change from the dense model, in percentage points (dense: 85.4% accuracy, 89.7% F1).

| Pattern | Accuracy vs dense | F1 vs dense |
|---|---|---|
| 2:4 | −0.7 | −0.4 |
| 4:8 | −0.2 | −0.2 |
| 8:16 | +0.2 | +0.1 |

All 72 linear layers in the encoder are pruned, then the model is retrained with the mask fixed. Source:
`experiments/accuracy/results/mrpc_accuracy.csv` (fp32 rows).

### Tests (Verilator, each sparse chip)

- Berkeley's 54 dense tests: 52 pass. `global_average` and `gemmini_counter` also fail on Berkeley's own chip
  (`experiments/streaming/worklogs/berkeley-issues.md`).
- Our sparse tests: 6 of 6 pass. NEG asserts: 32 of 32 fire with the expected message.

Source: the three `*-flow/summary.md` files above.

**Withdrawn:** the earlier `fair_perf` results (including the 1.44x / 1.36x figures in older drafts) were measured
with different program builds, cold instruction caches and seed-dependent state. Don't cite them. The results above
replace them.

## In progress

- **Paper** (due 15 Dec 2026). Abstract, Introduction, Design and Methodology are drafted. Background, Results and
  Conclusion are still to be written.
- **8-bit integer accuracy.** The calibration fix (max over real tokens, not padding) is done and re-evaluated in
  `experiments/accuracy/reeval/`. Int8 still runs well below fp32: dense scores 73.8%, and the sparse models are
  −2.6 (2:4), +3.3 (4:8) and +2.3 (8:16) points from that, with large seed-to-seed spread. The cause is a few outlier channels in BERT's feed-forward output that a single per-tensor scale
  can't cover (`experiments/streaming/worklogs/accuracy-diag.md`). Choosing and applying a fix is still open.
- **Area tooling.** The paper's area numbers come from the Nangate45 flow in `experiments/streaming/area/`. The older
  `./run-flow.sh area` step (sky130, `analysis/area.py`) has not been switched over yet.

## Future work (not in the paper)

- Comparison against other pruning methods (unstructured, channel and block) on Berkeley's chip. Speed runs are
  recorded in `experiments/streaming/results/prune_speed.csv`; the accuracy runs have not been done.
- 25% patterns (1:4, 2:8, 4:16). The hardware supports only N = M/2, and the first accuracy runs underfit at 75%
  pruning (`accuracy-diag.md`).

## Credit: what's Berkeley's and what's ours

This project builds on open-source work from UC Berkeley's Architecture Research group (ucb-bar). All of the
following is **their** work, used under its BSD license:

- **[Gemmini](https://github.com/ucb-bar/gemmini)**: the systolic-array accelerator, its RTL, ISA, and
  configs. Cite: H. Genc et al., "Gemmini: Enabling Systematic Deep-Learning Architecture Evaluation via
  Full-Stack Integration," DAC 2021.
- **[libgemmini](https://github.com/ucb-bar/libgemmini)**: Gemmini's Spike (ISA simulator) extension.
- **[gemmini-rocc-tests](https://github.com/ucb-bar/gemmini-rocc-tests)**: Gemmini's test programs and the
  `gemmini.h` software library.
- **[Chipyard](https://github.com/ucb-bar/chipyard)**: the SoC framework, Rocket core, Verilator flow, and
  toolchain this all runs in.

**Our** work is only the `sparse-nm` commits on top of Berkeley's code, plus everything in this repository. In
the forks, the base commits keep their original Berkeley authors, and every commit on `sparse-nm` after the
branch point is ours:

| Repo | What we added or changed (diff vs. Berkeley's base commit) |
|---|---|
| `gemmini` (from `8c3f9923`) | 14 commits, +1091/−72 lines: sparse mode in `PE`, `Tile`, `Mesh`, `MeshWithDelays`; index FIFO, index loader and the new commands in `ExecuteController`/`Controller`/`GemminiISA`/`LoadController`/`ReservationStation`; the sparse hardware loop and bank-split layout in `LoopMatmul`; the 2:4, 4:8 and 8:16 configs |
| `libgemmini` (from `ea8f7ed`) | 8 commits, +446/−52 lines in `gemmini.cc`, `gemmini.h`, `Makefile`: the Spike model of everything above |
| `gemmini-rocc-tests` (from `7c540b3`) | 8 commits, +2435/−1 lines: `include/gemmini_nm.h` and the `bareMetalC/nm_sparse_*.c` tests |
| This repo | Benchmarks, the verification and analysis scripts, `run-flow.sh`, worklogs, recorded runs and setup notes |

To see exactly what we changed, compare against Berkeley's base, for example
`git diff 8c3f9923 sparse-nm` in the gemmini fork.

## Run it yourself

### 0. Quick checks (no Chipyard needed, seconds)

```bash
git clone https://github.com/Hunter-Caraway/Structured-Sparsity-with-Gemmini.git
cd Structured-Sparsity-with-Gemmini
pip install numpy pandas matplotlib
python3 verification/independent_math_check.py  # sparse math == dense math in numpy, with fault injection
python3 verification/pattern_fidelity.py        # share of weight energy kept by 2:4, 4:8, paired 4:8
```

### 1. Install Chipyard

You need Linux with roughly 16 GB+ of RAM (32 GB+ for the bigger experiments) and about 60 GB of free disk.
Install Chipyard **1.14.0** (tested at `1.14.0-36-gbfa5699f`) by following the
[Chipyard docs](https://chipyard.readthedocs.io/).

**Chipyard must live at a path with no spaces or `:`** (the default is `~/chipyard`).

### 2. Switch Gemmini to the sparse-nm branches

The hardware and software changes are on a `sparse-nm` branch in each of three forks of Berkeley's repos. Each branch
starts from the commit that Chipyard 1.14.0 pins, so Berkeley's full history (and authorship) is kept underneath:

| Fork | Upstream | Branched from | Changes |
|---|---|---|---|
| [`Hunter-Caraway/gemmini`](https://github.com/Hunter-Caraway/gemmini/tree/sparse-nm) | `ucb-bar/gemmini` | `8c3f9923` | RTL: sparse PE mode, index FIFO and loader, sparse `LOOP_WS`, 2:4 / 4:8 / 8:16 configs |
| [`Hunter-Caraway/libgemmini`](https://github.com/Hunter-Caraway/libgemmini/tree/sparse-nm) | `ucb-bar/libgemmini` | `ea8f7ed` | Spike functional model of the sparse mode |
| [`Hunter-Caraway/gemmini-rocc-tests`](https://github.com/Hunter-Caraway/gemmini-rocc-tests/tree/sparse-nm) | `ucb-bar/gemmini-rocc-tests` | `7c540b3` | `gemmini_nm.h` helpers + `nm_sparse_*` tests |

The `gemmini` branch points its `libgemmini` and `gemmini-rocc-tests` submodules at the other two forks, so one
checkout gets all three:

```bash
cd ~/chipyard/generators/gemmini
git remote add nm https://github.com/Hunter-Caraway/gemmini.git
git fetch nm && git checkout -b sparse-nm nm/sparse-nm
git submodule sync software/libgemmini software/gemmini-rocc-tests
git submodule update --init software/libgemmini software/gemmini-rocc-tests
```

### 3. Build and run with `run-flow.sh`

Everything goes through one script (run `./run-flow.sh` alone to list every step). Set `CHIPYARD_DIR` if
Chipyard isn't at `~/chipyard`. Patterns are `nm24`, `nm48` and `nm816`.

```bash
./run-flow.sh check              # tools, simulators, branches, python
./run-flow.sh spike-lib nm24     # build the Gemmini Spike extension in a scratch dir (never installed)
./run-flow.sh tests              # build the dense tests and nm_sparse_*_24 / _48 / _816
./run-flow.sh spike nm24         # functional tests on Spike (seconds)
./run-flow.sh sim nm24           # build a Verilator simulator (long; needs FORCE_REBUILD=1)
./run-flow.sh pattern nm24       # one chip end to end: Spike stage, then the full Verilator run
./run-flow.sh pattern-finish nm24 <flow>   # copy back, verify and summarize once the run is done
```

`pattern` runs the 54 dense tests, the `nm_sparse_*` tests, the NEG asserts and the streaming benchmarks on the
pattern's chip (plus Berkeley's stock chip where needed), and writes
`experiments/streaming/investigate/runs/<stamp>-<pat>-flow/summary.md`. Each run folder holds the programs that
ran, `run.info` (commits, simulator hashes, flags), a job table and `SHA256SUMS`.

**Berkeley's stock simulator.** For the baseline, `GemminiRocketConfig` has to be built from **unmodified**
Gemmini sources. `./run-flow.sh sim dense` only builds it when gemmini, libgemmini and gemmini-rocc-tests are
checked out cleanly at Berkeley's base commits (`8c3f9923`, `ea8f7ed`, `7c540b3`); switch back to `sparse-nm`
afterwards. Every simulation runs with `BREAK_SIM_PREREQ=1`, so a run never rebuilds a simulator.

**Chip area.** `experiments/streaming/area/` synthesizes the `Gemmini` module from each simulator's generated
Verilog with Yosys and Nangate45 (`synth_area.sh`, then `parse_area.py --compare`).

**Accuracy.** `experiments/accuracy/` (see its README) trains and evaluates the MRPC models. It uses torch,
transformers and datasets from a separate venv.

**Gotchas:**

- Spike's N:M pattern is fixed at compile time: build it with `./run-flow.sh spike-lib <pat>` for each pattern.
- Chipyard's default `TIMEOUT_CYCLES` (10M) is too short; the script uses 150M.
- Use `run-binary-fast` with `LOADMEM=1` for timed runs. Plain `run-binary` writes a multi-GB instruction trace.

## Folder layout

| Path | What it is |
|---|---|
| `run-flow.sh` | The whole flow in one script: env check, Spike extension, tests, simulators, benchmarks |
| `experiments/streaming/` | The streaming benchmark (real layer sizes), its tools, area flow, worklogs and specs |
| `experiments/streaming/investigate/runs/` | Recorded server runs, one folder each, with checksums |
| `experiments/streaming/worklogs/` | One worklog per task, and the frozen specs for every ISA or hardware change |
| `experiments/accuracy/` | BERT MRPC pruning, retraining and int8 evaluation |
| `verification/` | The older `fair_perf` benchmark and the checking scripts (`verify_all.py`, `cross_check.py`, ...) |
| `analysis/` | Figure, time-split and (sky130) area scripts |
| `logs/setup/` | Chipyard setup and build logs |
| `tools/report-builders/` | Scripts that generate the PDF reports |
