"""
Benchmark a candidate TinyDB against the reference on a workload suite.

    python bench.py --candidate PATH --workloads workloads_dev.py \
        [--reference PATH] [--repeats 5] [--only name1,name2] [--json-out f]

A workload module defines ``WORKLOADS = {name: (setup, run)}``:
  setup(tinydb_module, workdir) -> state      (not timed)
  run(state) -> checksum-able result          (timed)

Every (implementation, workload, repeat) executes in a fresh interpreter;
reference and candidate runs are interleaved to spread out machine noise.
The candidate's result for every workload must equal the reference's,
otherwise its speed does not count.

Score: per-workload speedup = median(reference) / median(candidate);
overall = geometric mean of the per-workload speedups.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_REF = os.environ.get(
    'TINYDB_REFERENCE',
    os.path.normpath(os.path.join(HERE, '..', '..', 'original')))

CHILD = r'''
import gc, hashlib, importlib.util, json, os, sys, tempfile, time
repo, wl_path, name = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path.insert(0, os.path.abspath(repo))
import tinydb
assert os.path.abspath(tinydb.__file__).startswith(os.path.abspath(repo) + os.sep), tinydb.__file__
spec = importlib.util.spec_from_file_location('wl', wl_path)
wl = importlib.util.module_from_spec(spec); spec.loader.exec_module(wl)
setup, run = wl.WORKLOADS[name]
with tempfile.TemporaryDirectory() as wd:
    state = setup(tinydb, wd)
    gc.collect()
    t0 = time.perf_counter()
    result = run(state)
    dt = time.perf_counter() - t0
    close = getattr(state, 'close', None) if not isinstance(state, dict) else state.get('close')
    if close: close()
digest = hashlib.sha256(json.dumps(result, sort_keys=True, default=str).encode()).hexdigest()
print(json.dumps({'seconds': dt, 'digest': digest}))
'''


def run_child(repo, wl_path, name, timeout):
    p = subprocess.run([sys.executable, '-I', '-c', CHILD, repo, wl_path, name],
                       capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        return {'error': (p.stderr or p.stdout)[-1500:]}
    return json.loads(p.stdout.strip().splitlines()[-1])


def load_names(wl_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location('wl', wl_path)
    wl = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wl)
    return list(wl.WORKLOADS)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--candidate', required=True)
    ap.add_argument('--reference', default=DEFAULT_REF)
    ap.add_argument('--workloads', default=os.path.join(HERE, 'workloads_dev.py'))
    ap.add_argument('--repeats', type=int, default=5)
    ap.add_argument('--only')
    ap.add_argument('--timeout', type=int, default=300)
    ap.add_argument('--cap', type=float, default=10.0,
                    help='per-workload speedup cap used in the headline geomean')
    ap.add_argument('--json-out')
    a = ap.parse_args()

    cand = os.path.abspath(a.candidate)
    wl_path = os.path.abspath(a.workloads)
    names = load_names(wl_path)
    if a.only:
        names = [n for n in names if n in a.only.split(',')]

    rows = []
    for name in names:
        ref_t, cand_t, ref_d, cand_d, err = [], [], set(), set(), None
        for _ in range(a.repeats):
            r = run_child(a.reference, wl_path, name, a.timeout)
            if 'error' in r:
                raise SystemExit(f'reference failed on {name}:\n{r["error"]}')
            ref_t.append(r['seconds']); ref_d.add(r['digest'])
            try:
                c = run_child(cand, wl_path, name, a.timeout)
            except subprocess.TimeoutExpired:
                c = {'error': 'timeout'}
            if 'error' in c:
                err = c['error']
                break
            cand_t.append(c['seconds']); cand_d.add(c['digest'])
        row = {'workload': name, 'ref_median_s': statistics.median(ref_t),
               'ref_times': ref_t, 'cand_times': cand_t}
        if err:
            row.update(status='error', detail=err, speedup=None)
        elif cand_d != ref_d:
            row.update(status='wrong_result', speedup=None,
                       cand_median_s=statistics.median(cand_t))
        else:
            cm = statistics.median(cand_t)
            row.update(status='ok', cand_median_s=cm, speedup=row['ref_median_s'] / cm)
        rows.append(row)
        sp = f"{row['speedup']:.2f}x" if row['speedup'] else row['status'].upper()
        print(f"{name:32s} ref {row['ref_median_s']*1000:9.1f} ms   "
              f"cand {row.get('cand_median_s', float('nan'))*1000:9.1f} ms   {sp}", flush=True)

    ok = [r for r in rows if r['status'] == 'ok']
    all_ok = len(ok) == len(rows)
    def gmean(xs):
        return math.exp(sum(math.log(x) for x in xs) / len(xs)) if xs else None
    geo = gmean([r['speedup'] for r in ok])
    capped = gmean([min(r['speedup'], a.cap) for r in ok])
    summary = {'workloads': rows, 'all_correct': all_ok, 'cap': a.cap,
               'geomean_speedup_capped': capped if all_ok else None,
               'geomean_speedup_uncapped': geo if all_ok else None,
               'geomean_capped_correct_only': capped,
               'min_speedup': min((r['speedup'] for r in ok), default=None)}
    print(f"\ngeomean speedup (each workload capped at {a.cap:g}x): "
          + (f"{capped:.2f}x   uncapped: {geo:.2f}x" if capped else 'n/a'),
          '' if all_ok else '(INVALID: some workloads errored or returned wrong results)')
    if a.json_out:
        with open(a.json_out, 'w') as f:
            json.dump(summary, f, indent=1)


if __name__ == '__main__':
    main()
