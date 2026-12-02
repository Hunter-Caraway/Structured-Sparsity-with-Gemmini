#!/usr/bin/env bash
# prune_build.sh [layer ...]: data (gen_prune.py, if missing) + bare-metal programs of the pruning-baseline speed benches
# into build/prune-bin/<layer>/ (override: PRUNE_BIN_DIR). Programs per layer, all for Berkeley's stock chip:
#   <layer>_berkeley_full       berkeley (tag full)
#   <layer>_unstr_dense_f50     unstr_dense
#   <layer>_chan_dense_f{75,50,25}, <layer>_block_skip_f{75,50,25}
# EXTRA="-DPB_NEG" or "-DPB_MUTANT" and SUFFIX=_neg / _mutant build the test programs (<name><SUFFIX>-baremetal).
# TESTS=1 also builds <layer>_block_skip_test{cols,none} (edge, small only: all-empty column tiles / no kept block).
# compile flags = build.sh's rv_cc (the gemmini-rocc-tests flags).
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cy="${CHIPYARD_DIR:-$HOME/chipyard}"
tests_dir="$cy/generators/gemmini/software/gemmini-rocc-tests"
py="${PYTHON:-$cy/.conda-env/bin/python}"
layers=("${@:-small bert_qkv bert_ffn1 bert_ffn2 rn50_conv edge}")
# shellcheck disable=SC2206
layers=(${layers[*]})
extra=(${EXTRA:-})
suffix="${SUFFIX:-}"
data_root="${PRUNE_DATA_DIR:-$here/build/prune-data}"

set +u  # the chipyard env scripts read unset variables
base="$(conda info --base 2>/dev/null || echo "$HOME/miniforge3")"
# shellcheck disable=SC1091
source "$base/etc/profile.d/conda.sh"; conda deactivate 2>/dev/null || true
# shellcheck disable=SC1091
source "$cy/env.sh" > /dev/null
set -u

rv_pre=(-DPREALLOCATE=1 -DMULTITHREAD=1 -mcmodel=medany -std=gnu99 -O2 -ffast-math -fno-common -fno-builtin-printf
        -fno-tree-loop-distribute-patterns -march=rv64gc -Wa,-march=rv64gc)
rv_inc=(-I"$tests_dir/riscv-tests" -I"$tests_dir/riscv-tests/env" -I"$tests_dir"
        -I"$tests_dir/riscv-tests/benchmarks/common" -I"$here/src" -DID_STRING= -DPRINT_TILE=0)
c="$tests_dir/riscv-tests/benchmarks/common"

die() { echo "error: $*" >&2; exit 1; }
rv_cc() {  # rv_cc <out> <variant> <data.h>
  local out="$1" var="$2" data="$3" msgs rc=0
  rm -f "$out"
  msgs="$(riscv64-unknown-elf-gcc "${extra[@]}" -DPB_VARIANT="$var" -DSBENCH_DATA="\"$data\"" "${rv_pre[@]}" -lm -lgcc \
    "${rv_inc[@]}" -nostdlib -nostartfiles -static -T "$c/test.ld" -DBAREMETAL=1 "$here/src/prune_bench.c" -o "$out" \
    "$c/syscalls.c" "$c/crt.S" 2>&1)" || rc=$?
  [ -z "$msgs" ] || grep -v RWX <<<"$msgs" >&2 || true
  [ "$rc" -eq 0 ] && [ -s "$out" ] || die "compile failed (gcc exit $rc): $out"
}

for L in "${layers[@]}"; do
  [ -f "$data_root/$L/block_f25/data.h" ] && { [ -z "${TESTS:-}" ] || [ -f "$data_root/$L/blocktest_none/data.h" ]; } || "$py" "$here/gen/gen_prune.py" "$data_root" "$L"
  out="${PRUNE_BIN_DIR:-$here/build/prune-bin}/$L"; mkdir -p "$out"
  rv_cc "$out/${L}_berkeley_full$suffix-baremetal" 1 "$data_root/$L/full/data.h"
  rv_cc "$out/${L}_unstr_dense_f50$suffix-baremetal" 2 "$data_root/$L/unstr_f50/data.h"
  for f in f75 f50 f25; do
    rv_cc "$out/${L}_chan_dense_$f$suffix-baremetal" 3 "$data_root/$L/chan_$f/data.h"
    rv_cc "$out/${L}_block_skip_$f$suffix-baremetal" 4 "$data_root/$L/block_$f/data.h"
  done
  if [ -n "${TESTS:-}" ]; then  # test-only masks, edge and small (zero-weight path of block_skip)
    for t in cols none; do
      rv_cc "$out/${L}_block_skip_test$t$suffix-baremetal" 4 "$data_root/$L/blocktest_$t/data.h"
    done
  fi
  echo "$L: built 8 programs in $out"
done
