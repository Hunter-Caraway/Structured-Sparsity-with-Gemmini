// pruning-baseline speed bench (worklogs/pruning-baselines-spec.md): one real-size int8 layer on Berkeley's stock chip,
// C (M x BN int32) = A (M x K) * B (K x BN); data from the host (gen/gen_prune.py -> data.h), the cpu only hashes C and
// compares sampled rows. Same measurement protocol, output lines and checks as stream_bench.c (copied; that file is
// unchanged): warm-up on a small corner, C and accumulator poisoned, L2 evicted, timed region = read_cycles() before the
// call .. last mvout + fence.
// variants, one per program (-DPB_VARIANT=<n>):
//   1 berkeley     tiled_matmul_auto(..., WS), full int32 output, the data's B as is (tag "full": unpruned)
//   2 unstr_dense  the same call on unstructured-masked B (tag unstr_f50)
//   3 chan_dense   the same call on the shrunken GEMM, N' = BN = f*N (tag chan_f*)
//   4 block_skip   tiled_matmul_block_skip() (prune_kernels.h): only the kept 16x16 blocks of B (tag block_f*); the block
//                  map l_BMASK is read inside the timed region
// test builds: -DPB_NEG corrupts one element of C before the check (the check must say MISMATCH, exit 1);
//              -DPB_MUTANT drops one kept block in block_skip, or one column tile in the other variants (same result)
// build: -DSBENCH_DATA=\"<.../data.h>\" -DPB_VARIANT=<n>

#include <stdint.h>
#include <stddef.h>
#include <stdlib.h>
#include <stdio.h>
#include "include/gemmini_testutils.h"
#include "include/gemmini_counter.h"
#include "prune_kernels.h"
#include SBENCH_DATA

#ifndef PB_VARIANT
#error "define PB_VARIANT (1 berkeley, 2 unstr_dense, 3 chan_dense, 4 block_skip)"
#endif

#define POISON ((acc_t)0x5A5A5A5A)
#define JUNK_BYTES (2u << 20)

static acc_t c_out[L_M][L_BN] row_align_acc(1);
static acc_t poison_tile[DIM][DIM] row_align_acc(1);
static elem_t junk[JUNK_BYTES] __attribute__((aligned(64)));
static size_t TI, TJ;

#define NCTR 8
static const int ctr_ids[NCTR] = {
  EXE_ACTIVE_CYCLE, RDMA_ACTIVE_CYCLE, WDMA_ACTIVE_CYCLE, LOAD_ACTIVE_CYCLE,
  STORE_ACTIVE_CYCLE, RESERVATION_STATION_FULL_CYCLES, LOOP_MATMUL_ACTIVE_CYCLES, RDMA_BYTES_REC
};
static const char * ctr_names[NCTR] = {
  "ex_active", "rdma_active", "wdma_active", "load_active", "store_active", "rs_full", "loop_matmul_active", "rdma_bytes"
};
static uint32_t ctr_vals[NCTR];
static void ctr_start(void) { counter_reset(); for (int i = 0; i < NCTR; i++) counter_configure(i, ctr_ids[i]); }
// read live, after the fence (everything idle, so nothing still counts). no snapshot: Berkeley's CounterFile picks
// external vs internal for the whole snapshot by the snapshot command's own counter index (0), so a snapshot
// returns the wrong value for the external counter rdma_bytes (seen as 0 in the pilot run)
static void ctr_stop(void) { for (int i = 0; i < NCTR; i++) ctr_vals[i] = counter_read(i); }

// every accumulator row = POISON (mvin of a poison tile), then all of C = POISON by mvouts of poisoned acc tiles
// (the DMA writes C much faster than the cpu could; poison_selftest() checks it once)
static void poison(void) {
  const uint32_t acc = (uint32_t)1 << (ADDR_LEN - 1), full = (uint32_t)1 << (ADDR_LEN - 3);
  gemmini_config_ld(DIM * sizeof(acc_t));
  for (uint32_t r = 0; r < ACC_ROWS; r += DIM) gemmini_mvin(&poison_tile[0][0], acc | r);
  gemmini_config_st(L_BN * sizeof(acc_t));
  for (size_t y = 0; y < L_M; y += DIM)
    for (size_t x = 0; x < L_BN; x += DIM)
      gemmini_extended_mvout(&c_out[y][x], acc | full | (uint32_t)(((y / DIM * (L_BN / DIM) + x / DIM) * DIM) % ACC_ROWS),
                             DIM, L_M - y < DIM ? L_M - y : DIM);
  gemmini_fence();
}

// once: every value of C reads back as POISON after poison() (C first set to something else by the cpu)
static int poison_selftest(void) {
  for (size_t y = 0; y < L_M; y++)
    for (size_t x = 0; x < L_BN; x++) c_out[y][x] = 0;
  poison();
  for (size_t y = 0; y < L_M; y++)
    for (size_t x = 0; x < L_BN; x++)
      if (c_out[y][x] != POISON) { printf("poison did not reach C at (%d,%d); sbench FAILED\n", (int)y, (int)x); return 0; }
  printf("poison reaches all of C (%d values)\n", L_M * L_BN);
  return 1;
}

// push A, W and C out of the L2 (512 KiB, 8 ways, random replacement) and so out of the L1s (the L2 is inclusive):
// 2 MiB = 4x the L2, so a line survives with p ~ (7/8)^32 = 1.4%.
static void evict_l2(void) {
  gemmini_config_ld(MAX_BLOCK_LEN * DIM);
  for (uint32_t off = 0; off < JUNK_BYTES; off += DIM * MAX_BLOCK_LEN * DIM)
    gemmini_extended_mvin(junk + off, (off / DIM) % BANK_ROWS, MAX_BLOCK_LEN * DIM, DIM);
  gemmini_fence();
}

// 64-bit FNV-1a in 4 interleaved lanes over C read as uint64 words (two int32 each, little-endian), lanes folded
// with FNV-1a at the end; gen_data.py computes the same. 4 lanes hide the multiply latency.
static uint64_t hash_c(void) {
  const uint64_t P = 0x100000001B3ULL;
  const uint64_t * w = (const uint64_t *)&c_out[0][0];
  const size_t nw = (size_t)L_M * L_BN / 2;
  uint64_t h0 = 0xCBF29CE484222325ULL, h1 = h0 + 1, h2 = h0 + 2, h3 = h0 + 3;
  for (size_t i = 0; i < nw; i += 4) {
    h0 = (h0 ^ w[i]) * P; h1 = (h1 ^ w[i + 1]) * P; h2 = (h2 ^ w[i + 2]) * P; h3 = (h3 ^ w[i + 3]) * P;
  }
  uint64_t h = 0xCBF29CE484222325ULL;
  h = (h ^ h0) * P; h = (h ^ h1) * P; h = (h ^ h2) * P; h = (h ^ h3) * P;
  return h;
}
_Static_assert(((size_t)L_M * L_BN) % 8 == 0, "hash_c needs M*N to be a multiple of 8");

// 1 if C is right: hash of all of C + full compare of the sampled rows
static int verify(const char * name) {
  const uint64_t h = hash_c();
  int rows_ok = 0, first_bad = 1;
  for (int s = 0; s < L_NSAMPLE; s++) {
    const int r = l_sample_rows[s];
    int ok = 1;
    for (size_t x = 0; x < L_BN; x++)
      if (c_out[r][x] != l_SREF[s * L_BN + x]) {
        if (first_bad) { printf("%s mismatch at (%d,%d): got %d want %d\n", name, r, (int)x, c_out[r][x], l_SREF[s * L_BN + x]); first_bad = 0; }
        ok = 0;
        break;
      }
    rows_ok += ok;
  }
  const int good = h == L_HASH && rows_ok == L_NSAMPLE;
  printf("%s check: hash 0x%016llx expected 0x%016llx, sampled rows %d/%d -> %s\n", name, (unsigned long long)h,
         (unsigned long long)L_HASH, rows_ok, L_NSAMPLE, good ? "verified" : "MISMATCH");
  return good;
}

// ---- the variants: (M, N, K) may be a sub-problem (warm-up); strides are the full layer's ----
static void v_dense_auto(size_t m, size_t n, size_t k) {
#ifdef PB_MUTANT
  if (n == L_BN && n > DIM) n -= DIM;  // mutant: last column tile never computed
#endif
  tiled_matmul_auto(m, n, k, (const elem_t *)l_A, (const elem_t *)l_B, NULL, &c_out[0][0],
                    L_K, L_BN, L_BN, L_BN, MVIN_SCALE_IDENTITY, MVIN_SCALE_IDENTITY, MVIN_SCALE_IDENTITY,
                    NO_ACTIVATION, ACC_SCALE_IDENTITY, 0, false, false, false, true, false, 0, WS);
}
static void v_block_skip(size_t m, size_t n, size_t k) {
  tiled_matmul_block_skip(m, n, k, (const elem_t *)l_A, L_K, (const elem_t *)l_B, L_BN, l_BMASK, L_BN / DIM, &c_out[0][0], L_BN, TI, TJ);
}

static int run(void (*v)(size_t, size_t, size_t), const char * name) {
  // warm-up: same code path on a small corner of the layer (i-cache, branch predictors), untimed, unchecked
  poison();
  v(L_M < 2 * DIM ? L_M : 2 * DIM, L_BN < 128 ? L_BN : 128, L_K < 128 ? L_K : 128);
  gemmini_fence();
  // timed run from cold caches
  const uint64_t p0 = read_cycles();
  poison();
  const uint64_t p1 = read_cycles();
  evict_l2();
  const uint64_t p2 = read_cycles();
  ctr_start();
  const uint64_t start = read_cycles();
  v(L_M, L_BN, L_K);
  const uint64_t issued = read_cycles();
  gemmini_fence();
  const uint64_t end = read_cycles();
  ctr_stop();
#ifdef PB_NEG
  c_out[L_M / 2][L_BN - 1] += 1;  // NEG test: the check below must fail
#endif
  printf("%-13s total %10llu  cpu_issue_done %10llu |", name, (unsigned long long)(end - start),
         (unsigned long long)(issued - start));
  for (int i = 0; i < NCTR; i++) printf(" %s=%u", ctr_names[i], ctr_vals[i]);
  printf("\n");
  const int good = verify(name);
  printf("%s overhead (untimed): poison %llu  evict_l2 %llu  check %llu cycles\n", name, (unsigned long long)(p1 - p0),
         (unsigned long long)(p2 - p1), (unsigned long long)(read_cycles() - end));
  return good;
}

int main(void) {
  pk_tiles(L_M, L_BN, &TI, &TJ);
  const char * name = PB_VARIANT == 1 ? "berkeley" : PB_VARIANT == 2 ? "unstr_dense" : PB_VARIANT == 3 ? "chan_dense" : "block_skip";
  printf("prunebench: layer=%s tag=%s variant=%s M=%d K=%d N=%d BN=%d TI=%d TJ=%d data_seed=%d\n", L_NAME, L_TAG, name,
         L_M, L_K, L_N, L_BN, (int)TI, (int)TJ, L_SEED);
  gemmini_flush(0);
  for (int y = 0; y < DIM; y++)
    for (int x = 0; x < DIM; x++) poison_tile[y][x] = POISON;

  if (!poison_selftest()) exit(1);
  const int good = run(PB_VARIANT == 4 ? v_block_skip : v_dense_auto, name);
  printf("sbench end cycle %llu\n", (unsigned long long)read_cycles());
  if (!good) { printf("sbench FAILED (0 of 1 runs verified)\n"); exit(1); }
  printf("sbench passed (1 of 1 runs verified)\n");
  exit(0);
}
