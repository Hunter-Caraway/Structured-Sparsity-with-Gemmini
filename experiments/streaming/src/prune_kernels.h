// block_skip kernel for the pruning-baseline benches (worklogs/pruning-baselines-spec.md). Software only: plain
// Gemmini WS instructions, no hardware loop, no sparse mode. Runs on Berkeley's stock chip.
//
// C (M x N int32) = A (M x K) * B (K x N), where B is zero outside the 16x16 blocks marked in bmask
// (bmask[kt * ldm + j] != 0 means block (kt, j) of B is kept). Only kept blocks are loaded and multiplied.
//   - same blocking as the stream tiler: C in blocks of TI x TJ tiles (TI*TJ*DIM <= ACC_ROWS/2), alternating
//     accumulator halves, each kept weight tile preloaded once per block and reused for its TI row tiles
//   - the work list of a block is the K tiles that hold at least one kept block in its TJ columns ("items");
//     an item loads the A tiles of that K tile and the kept B tiles, then preloads/computes them. loads of item g+1 are
//     issued before the computes of item g (NBUF scratchpad buffers), like the stream tiler's steps
//   - a column tile with no kept block at all would leave its C tile unwritten: it gets one compute with a
//     zero weight tile (mvin'd once from a zero buffer), so C is 0 there as the reference says
//   - the work list is built inside the timed region from bmask (reading bmask is part of the cost)
// requirements: N % DIM == 0, K % DIM == 0.
#ifndef PRUNE_KERNELS_H
#define PRUNE_KERNELS_H

#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include "include/gemmini_testutils.h"

#define PK_REQUIRE(cond) do { if (!(cond)) { printf("prune_kernels.h:%d: %s failed\n", __LINE__, #cond); exit(1); } } while (0)
#define PK_NBUF 4

// same block shape as nm_stream_tiles(): up to 8 row tiles, then as many column tiles as half the accumulator holds
static inline void pk_tiles(size_t M, size_t N, size_t * TI, size_t * TJ) {
  const size_t mt = (M + DIM - 1) / DIM, nt = N / DIM, max_tiles = (ACC_ROWS / 2) / DIM;
  size_t ti = mt < 8 ? mt : 8;
  size_t tj = max_tiles / ti;
  if (tj > nt) tj = nt;
  *TI = ti;
  *TJ = tj;
}

typedef struct { uint32_t blk, kt, mask, zmask; } pk_item;
// capacity: row blocks x column blocks x K tiles of the biggest layer (bert_ffn1 / bert_ffn2: 2304), with margin
#define PK_MAX_ITEMS 4096
static pk_item pk_items[PK_MAX_ITEMS];
static elem_t pk_zero_tile[DIM][DIM] __attribute__((aligned(64)));

static void tiled_matmul_block_skip(size_t M, size_t N, size_t K, const elem_t * A, size_t lda, const elem_t * B,
    size_t ldb, const uint8_t * bmask, size_t ldm, acc_t * C, size_t ldc, size_t TI, size_t TJ) {
  const uint32_t acc_bit = (uint32_t)1 << (ADDR_LEN - 1), accum_bit = (uint32_t)1 << (ADDR_LEN - 2),
                 full_bit = (uint32_t)1 << (ADDR_LEN - 3);
  const size_t MT = (M + DIM - 1) / DIM, NT = N / DIM, KT = K / DIM;
  const size_t RB = (MT + TI - 1) / TI, JB = (NT + TJ - 1) / TJ;
  PK_REQUIRE(M >= 1 && N % DIM == 0 && K % DIM == 0 && K >= DIM && TI >= 1 && TJ >= 1 && TJ <= 32);
  PK_REQUIRE(TI * TJ * DIM <= ACC_ROWS / 2 && 2 * TI * DIM <= BANK_ROWS && 2 * TJ * DIM + DIM <= BANK_ROWS);
#define PK_A_SP(buf) ((uint32_t)(((buf) % 2) * BANK_ROWS + ((buf) / 2) * TI * DIM))
#define PK_W_SP(buf) ((uint32_t)((2 + (buf) % 2) * BANK_ROWS + ((buf) / 2) * TJ * DIM))
  const uint32_t zero_sp = (uint32_t)(4 * BANK_ROWS - DIM);

  // ---- work list ----
  size_t n = 0;
  for (size_t blk = 0; blk < RB * JB; blk++) {
    const size_t j0 = (blk % JB) * TJ, tj = NT - j0 < TJ ? NT - j0 : TJ;
    uint32_t empty = 0;  // column tiles with no kept block (over this call's K range)
    for (size_t j = 0; j < tj; j++) {
      size_t kt = 0;
      while (kt < KT && !bmask[kt * ldm + j0 + j]) kt++;
      if (kt == KT) empty |= (uint32_t)1 << j;
    }
    int have = 0;
    for (size_t kt = 0; kt < KT; kt++) {
      uint32_t m = 0;
      for (size_t j = 0; j < tj; j++) if (bmask[kt * ldm + j0 + j]) m |= (uint32_t)1 << j;
      if (!m) continue;
      PK_REQUIRE(n < PK_MAX_ITEMS);
      pk_items[n].blk = (uint32_t)blk; pk_items[n].kt = (uint32_t)kt;
      pk_items[n].zmask = have ? 0 : empty;
      pk_items[n].mask = m | pk_items[n].zmask;
      n++; have = 1;
    }
    if (!have) {  // every column of the block is empty
      PK_REQUIRE(n < PK_MAX_ITEMS);
      pk_items[n].blk = (uint32_t)blk; pk_items[n].kt = 0; pk_items[n].zmask = empty; pk_items[n].mask = empty;
      n++;
    }
  }

  gemmini_config_ex(WEIGHT_STATIONARY, NO_ACTIVATION, 0);
  gemmini_extended3_config_ld(lda * sizeof(elem_t), MVIN_SCALE_IDENTITY, false, 0);
  gemmini_extended3_config_ld(ldb * sizeof(elem_t), MVIN_SCALE_IDENTITY, false, 1);
  gemmini_extended3_config_ld(DIM * sizeof(elem_t), MVIN_SCALE_IDENTITY, false, 2);
  gemmini_config_st(ldc * sizeof(acc_t));
  gemmini_extended_mvin3(&pk_zero_tile[0][0], zero_sp, DIM, DIM);

  uint32_t seen = 0;  // column tiles of the current block that already hold a partial sum
  for (size_t g = 0; g <= n; g++) {
    // ---- loads of item g (issued one item ahead of its computes) ----
    if (g < n) {
      const pk_item * it = &pk_items[g];
      const size_t buf = g % PK_NBUF, i0 = (it->blk / JB) * TI, j0 = (it->blk % JB) * TJ;
      const size_t ti = MT - i0 < TI ? MT - i0 : TI, tj = NT - j0 < TJ ? NT - j0 : TJ;
      for (size_t i = 0; i < ti; i++) {
        const size_t r = (i0 + i) * DIM, rows = M - r < DIM ? M - r : DIM;
        gemmini_extended_mvin(A + r * lda + it->kt * DIM, PK_A_SP(buf) + i * DIM, DIM, rows);
      }
      const uint32_t load = it->mask & ~it->zmask;
      for (size_t j = 0; j < tj; ) {
        if (!((load >> j) & 1)) { j++; continue; }
        size_t run = 1;
        while (j + run < tj && run < MAX_BLOCK_LEN && ((load >> (j + run)) & 1)) run++;
        gemmini_extended_mvin2(B + it->kt * DIM * ldb + (j0 + j) * DIM, PK_W_SP(buf) + j * DIM, run * DIM, DIM);
        j += run;
      }
    }
    if (g == 0) continue;

    // ---- preload/computes of item h = g - 1 ----
    const size_t h = g - 1;
    const pk_item * it = &pk_items[h];
    const size_t buf = h % PK_NBUF, i0 = (it->blk / JB) * TI, j0 = (it->blk % JB) * TJ;
    const size_t ti = MT - i0 < TI ? MT - i0 : TI, tj = NT - j0 < TJ ? NT - j0 : TJ;
    const uint32_t acc_base = (uint32_t)((it->blk % 2) * (ACC_ROWS / 2));
    const uint32_t a_sp = PK_A_SP(buf);
    uint32_t mask = it->mask;
#ifdef PB_MUTANT
    { const uint32_t real = mask & ~it->zmask;  // mutant: drops the lowest kept block of item 1
      if (h == 1 && real) mask &= ~(real & (~real + 1)); }
#endif
    if (h == 0 || pk_items[h - 1].blk != it->blk) seen = 0;
    for (size_t j = 0; j < tj; j++) {
      if (!((mask >> j) & 1)) continue;
      const uint32_t w = ((it->zmask >> j) & 1) ? zero_sp : PK_W_SP(buf) + j * DIM;
      const uint32_t cflags = acc_bit | (((seen >> j) & 1) ? accum_bit : 0);
      size_t rows = M - i0 * DIM < DIM ? M - i0 * DIM : DIM;
      gemmini_extended_preload(w, cflags | (acc_base + j * DIM), DIM, DIM, DIM, rows);
      gemmini_extended_compute_preloaded(a_sp, GARBAGE_ADDR, DIM, rows, DIM, DIM);
      for (size_t i = 1; i < ti; i++) {
        const size_t r = (i0 + i) * DIM;
        rows = M - r < DIM ? M - r : DIM;
        gemmini_extended_preload(GARBAGE_ADDR, cflags | (acc_base + (i * TJ + j) * DIM), DIM, DIM, DIM, rows);
        gemmini_extended_compute_accumulated(a_sp + i * DIM, GARBAGE_ADDR, DIM, rows, DIM, DIM);
      }
      seen |= (uint32_t)1 << j;
    }
    // ---- mvouts of the block after its last item ----
    if (h + 1 == n || pk_items[h + 1].blk != it->blk) {
      for (size_t i = 0; i < ti; i++) {
        const size_t r = (i0 + i) * DIM, rows = M - r < DIM ? M - r : DIM;
        for (size_t j = 0; j < tj; j++)
          gemmini_extended_mvout(C + r * ldc + (j0 + j) * DIM, acc_bit | full_bit | (acc_base + (i * TJ + j) * DIM), DIM, rows);
      }
    }
  }
#undef PK_A_SP
#undef PK_W_SP
}

#endif
