#!/usr/bin/env bash
# prune_spike.sh <bin_dir> <log_dir> [name_glob]: every program in <bin_dir>/*/ on Spike (scratch libgemmini via --extlib,
# never installed), in parallel. SPIKE_LIB overrides the library (default build/spike/nm24). Pass = "sbench passed" in the log.
# EXPECT_FAIL=1 inverts it (NEG / mutant programs must end with "sbench FAILED" and a MISMATCH line).
set -o pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cy="${CHIPYARD_DIR:-$HOME/chipyard}"
bin="$1" out="$2" glob="${3:-*}"
lib="${SPIKE_LIB:-$here/build/spike/nm24/libgemmini.so}"
base="$(conda info --base 2>/dev/null || echo "$HOME/miniforge3")"
source "$base/etc/profile.d/conda.sh"; conda deactivate 2>/dev/null || true
source "$cy/env.sh" > /dev/null
export LD_LIBRARY_PATH="$RISCV/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
mkdir -p "$out"
pids=(); names=()
for b in "$bin"/*/$glob-baremetal; do
  n="$(basename "$b" -baremetal)"
  timeout "${SPIKE_TIMEOUT:-3600}" spike --extlib="$lib" --extension=gemmini "$b" > "$out/$n.log" 2>&1 & pids+=($!); names+=("$n")
  while [ "$(jobs -rp | wc -l)" -ge "${PAR:-6}" ]; do wait -n || true; done
done
fails=0
for i in "${!pids[@]}"; do
  wait "${pids[i]}"; rc=$?
  l="$out/${names[i]}.log"
  if [ "${EXPECT_FAIL:-0}" = 1 ]; then
    if [ $rc -ne 0 ] && grep -q 'sbench FAILED' "$l" && grep -q -- '-> MISMATCH' "$l"; then echo "pass(failed as expected)  ${names[i]}"
    else echo "FAIL  ${names[i]} did not fail the check (rc $rc)"; fails=$((fails + 1)); fi
  else
    if [ $rc -eq 0 ] && grep -q '^sbench passed' "$l" && grep -q -- '-> verified' "$l"; then echo "pass  ${names[i]}  $(grep -h 'total' "$l" | awk '{print $1, $3}')"
    else echo "FAIL  ${names[i]} (rc $rc)"; fails=$((fails + 1)); fi
  fi
done
echo "logs: $out"
[ $fails -eq 0 ]
