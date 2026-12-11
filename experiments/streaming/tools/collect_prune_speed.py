#!/usr/bin/env python3
"""Per-layer speedups for the pruning-baselines speed run.

Usage: collect_prune_speed.py <run folder> [-o out.csv]

Reads jobs.tsv, then for every job parses '<mode> total <cycles>' and the
'-> verified' check line from stock.<layer>_<variant>.seed<N>.log.
Speedup = berkeley_full cycles / variant cycles for the same layer, same run.
Exits non-zero on any missing log, missing or duplicate total line, missing
check line, unverified log, non-zero job exit, or missing berkeley_full.
"""
import argparse
import csv
import os
import re
import sys

PROG_RE = re.compile(
    r'^(?P<layer>.+?)_(?P<variant>berkeley_full|block_skip_f\d+|'
    r'chan_dense_f\d+|unstr_dense_f\d+)-baremetal$')
TOTAL_RE = re.compile(r'^(\S+)\s+total\s+(\d+)\s')
CHECK_RE = re.compile(r'^(\S+) check: .*->\s*(\S+)\s*$')


def fail(errors, msg):
    errors.append(msg)


def read_jobs(run, errors):
    path = os.path.join(run, 'jobs.tsv')
    jobs = []
    with open(path) as f:
        rows = list(csv.DictReader(f, delimiter='\t'))
    for r in rows:
        m = PROG_RE.match(r['binary'])
        if not m:
            fail(errors, 'jobs.tsv: unrecognised binary %r' % r['binary'])
            continue
        if r['exit'] != '0':
            fail(errors, 'jobs.tsv: %s exit %s' % (r['binary'], r['exit']))
        log = 'stock.%s_%s.seed%s.log' % (
            m.group('layer'), m.group('variant'), r['seed'])
        if r['chip'] != 'stock':
            fail(errors, 'jobs.tsv: %s chip %s, expected stock'
                 % (r['binary'], r['chip']))
        jobs.append((m.group('layer'), m.group('variant'), log))
    return jobs


def parse_log(path, errors):
    if not os.path.isfile(path):
        fail(errors, 'missing log: %s' % path)
        return None
    totals, checks = [], []
    with open(path, errors='replace') as f:
        for line in f:
            m = TOTAL_RE.match(line)
            if m:
                totals.append((m.group(1), int(m.group(2))))
            m = CHECK_RE.match(line)
            if m:
                checks.append((m.group(1), m.group(2)))
    name = os.path.basename(path)
    if len(totals) != 1:
        fail(errors, '%s: %d total lines, expected 1' % (name, len(totals)))
        return None
    if len(checks) != 1:
        fail(errors, '%s: %d check lines, expected 1' % (name, len(checks)))
        return None
    if checks[0][1] != 'verified':
        fail(errors, '%s: check says %r, not verified' % (name, checks[0][1]))
        return None
    if checks[0][0] != totals[0][0]:
        fail(errors, '%s: total mode %s != check mode %s'
             % (name, totals[0][0], checks[0][0]))
        return None
    return totals[0][1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('run')
    ap.add_argument('-o', '--out', default='prune_speed.csv')
    args = ap.parse_args()
    errors = []
    jobs = read_jobs(args.run, errors)
    if not jobs:
        fail(errors, 'no jobs read from jobs.tsv')
    cycles = {}
    for layer, variant, log in jobs:
        c = parse_log(os.path.join(args.run, log), errors)
        if c is not None:
            cycles[(layer, variant)] = c
    layers = sorted({j[0] for j in jobs})
    for layer in layers:
        if (layer, 'berkeley_full') not in cycles:
            fail(errors, '%s: no verified berkeley_full cycles' % layer)
    if errors:
        for e in errors:
            print('ERROR:', e, file=sys.stderr)
        print('FAILED: %d error(s); no CSV written' % len(errors),
              file=sys.stderr)
        return 1
    rows = []
    for layer, variant, log in jobs:
        c = cycles[(layer, variant)]
        sp = cycles[(layer, 'berkeley_full')] / c
        rows.append([layer, variant, c, 'verified', '%.4f' % sp, log])
    rows.sort(key=lambda r: (r[0], r[1]))
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['layer', 'variant', 'cycles', 'verified',
                    'speedup_vs_berkeley_full', 'source_log'])
        w.writerows(rows)
    print('%-10s %-16s %10s %9s' % ('layer', 'variant', 'cycles', 'speedup'))
    for r in rows:
        print('%-10s %-16s %10d %9s' % (r[0], r[1], r[2], r[4]))
    print('%d jobs, all verified; wrote %s' % (len(rows), args.out))
    return 0


if __name__ == '__main__':
    sys.exit(main())
