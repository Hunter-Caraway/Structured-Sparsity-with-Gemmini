#!/usr/bin/env bash
# prune_srv_launch.sh <bin_dir>: upload the 48 pruning-baseline speed programs (scripts/prune_build.sh output) to a new run
# folder ~/sinv/runs/<stamp>-prune-speed-srv on the server and start tools/pattern_srv_driver.sh there (nohup setsid), on
# Berkeley's stock simulator (GemminiRocketConfig; never built or modified). Jobs are ordered longest first. QUOTA (default 12).
# Needs the existing SSH socket (VPN). Prints the run folder; STATUS in it says RUNNING/ALL_DONE.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
bin="$(cd "${1:?bin dir}" && pwd)"
quota="${QUOTA:-12}"
tmo="${TIMEOUT_CYCLES:-150000000}"
opts=(-o ControlPath=/tmp/claude-1000/cm-%C -o BatchMode=yes)
host=ai-user@ai-1769.floridapoly.org
srv() { ssh "${opts[@]}" "$host" "$@"; }
ssh "${opts[@]}" -O check "$host" 2>/dev/null || { echo "SSH socket down (VPN?)" >&2; exit 1; }
stamp="$(date +%Y%m%d-%H%M%S)-prune-speed-srv"
rrun="/home/ai-user/sinv/runs/$stamp"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

# layers by recorded stock wall time, longest first (investigate/runs/20261123-145434-nm24-srv/jobs.tsv)
layers=(bert_ffn1 bert_ffn2 rn50_conv bert_qkv small edge)
{
  printf 'chip\tcfg\tprog\tseed\ttimeout\n'
  for L in "${layers[@]}"; do
    for v in berkeley_full unstr_dense_f50 block_skip_f75 block_skip_f50 block_skip_f25 chan_dense_f75 chan_dense_f50 chan_dense_f25; do
      printf 'stock\tGemminiRocketConfig\t%s_%s-baremetal\t1\t%s\n' "$L" "$v" "$tmo"
    done
  done
} > "$work/jobs.ordered.tsv"
progs=()
while IFS=$'\t' read -r chip cfg prog _; do [ "$chip" = chip ] || progs+=("$prog"); done < "$work/jobs.ordered.tsv"
[ "${#progs[@]}" -eq 48 ] || { echo "expected 48 programs, got ${#progs[@]}" >&2; exit 1; }
for p in "${progs[@]}"; do [ -f "$bin/${p%%_*}/$p" ] || [ -f "$(find "$bin" -name "$p" | head -1)" ] || { echo "missing $p" >&2; exit 1; }; done
mkdir -p "$work/bin" "$work/ref"
for p in "${progs[@]}"; do cp "$(find "$bin" -name "$p" | head -1)" "$work/bin/"; done
(cd "$work/bin" && sha256sum -- * > "$work/bin.sha256")
for p in "${progs[@]}"; do
  src="$(find "$bin" -name "$p" | head -1)"
  L="$(basename "$(dirname "$src")")"; t="${p#"${L}_"}"; t="${t%-baremetal}"
  case "$t" in berkeley_full) d=full ;; unstr_dense_f50) d=unstr_f50 ;; chan_dense_*) d="chan_${t##*_}" ;; block_skip_*) d="block_${t##*_}" ;; esac
  cp "$here/build/prune-data/$L/$d/ref.json" "$work/ref/${p%-baremetal}.json"
done
sim=/home/ai-user/chipyard/sims/verilator/simulator-chipyard.harness-GemminiRocketConfig
simsha="$(srv "sha256sum $sim | cut -d' ' -f1")"
srv "[ ! -e $rrun ]"
srv "mkdir -p $rrun/bin $rrun/ref"
echo "$quota" > "$work/QUOTA"
{
  echo "stamp=$stamp"
  echo "purpose=pruning-baselines speed half (worklogs/pruning-baselines-spec.md): berkeley, unstr_dense f50, block_skip, chan_dense x f 75/50/25, 6 layers"
  echo "host=$(srv 'echo "$(hostname) $(uname -r) nproc=$(nproc)"')"
  echo "quota=$quota (QUOTA file; the driver never starts a job while 12 simulator-chip* processes run)"
  echo "git.gemmini-sparsity=$(git -C "$here" rev-parse HEAD) branch=$(git -C "$here" rev-parse --abbrev-ref HEAD)$(git -C "$here" diff --quiet HEAD && echo '' || echo ' (uncommitted changes)')"
  echo "git.gemmini-rocc-tests=$(git -C "$HOME/chipyard/generators/gemmini/software/gemmini-rocc-tests" rev-parse HEAD) (headers only; no change made)"
  for f in src/prune_bench.c src/prune_kernels.h gen/gen_prune.py scripts/prune_build.sh; do echo "$(basename "$f").sha256=$(sha256sum "$here/$f" | cut -d' ' -f1)"; done
  echo "sim.stock=GemminiRocketConfig sha256=$simsha (recorded stock build: 84c2264ab08524b8e6b6f822b53ebb8613e381219e5ccb8144ad9cc9543b75e4)"
  echo "timeout_cycles=$tmo per job"
  echo "runner=tools/pattern_srv_driver.sh (simulator called directly with make run-binary-fast LOADMEM=1 arguments)"
  echo "programs=built on the laptop by scripts/prune_build.sh, Spike pass logs in investigate/runs/20261202-pruning-speed-spike; sha256 in bin.sha256"
} > "$work/run.info"
(cd "$work/bin" && tar -cf - -- *) |
  srv "python3 -c 'import sys, tarfile; tarfile.open(fileobj=sys.stdin.buffer, mode=\"r|\").extractall(\"$rrun/bin\", filter=\"data\")'"
for f in run.info jobs.ordered.tsv QUOTA bin.sha256; do srv "cat > $rrun/$f" < "$work/$f"; done
for r in "$work"/ref/*.json; do srv "cat > $rrun/ref/$(basename "$r")" < "$r"; done
srv "cat > $rrun/pattern_srv_driver.sh" < "$here/tools/pattern_srv_driver.sh"
srv "cd $rrun/bin && sha256sum -c --quiet ../bin.sha256"
srv "cd $rrun && (nohup setsid bash pattern_srv_driver.sh > driver.out 2>&1 < /dev/null &)" < /dev/null
sleep 10
echo "run folder: $rrun"
echo "STATUS: $(srv "cat $rrun/STATUS" || echo none)"
