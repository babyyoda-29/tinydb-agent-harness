"""
Final, independent check of one candidate TinyDB. Agents never see this file,
the ``final/`` directory, or its seeds.

    evalkit/.venv/bin/python evalkit/final_check.py --candidate RUN_DIR/repo \
        --out RUN_DIR/final_check.json [--quick]

Stages (all run against a COPY of the candidate's ``tinydb/`` package, so the
candidate cannot influence the checks by editing tests or config):

  1. upstream  - TinyDB's own test suite, taken from the pristine reference
  2. hidden    - final/hidden_tests (behavioural invariants)
  3. difftest  - differential fuzzing vs. the reference on held-out seeds
  4. bench     - held-out workloads (final/workloads_final.py), sequential,
                 interleaved with the reference, median of N repeats

Success (thresholds in final/config.json): every correctness stage passes AND
capped geomean speedup >= 2.0 (each workload capped at 10x) AND no workload slower than 0.9x the reference.
Run benchmarks one candidate at a time on an otherwise idle, plugged-in machine.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(HERE, 'tools')
FINAL = os.path.join(HERE, 'final')
REFERENCE = os.environ.get('TINYDB_REFERENCE',
                           os.path.normpath(os.path.join(HERE, '..', 'original')))
REFERENCE_COMMIT = 'edff96a'


def sh(cmd, cwd=None, timeout=1800):
    t0 = time.time()
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout + p.stderr, time.time() - t0


def pytest_stage(cand_pkg, test_src, workdir, name):
    d = os.path.join(workdir, name)
    os.makedirs(d)
    shutil.copytree(cand_pkg, os.path.join(d, 'tinydb'))
    if os.path.isdir(test_src):
        shutil.copytree(test_src, os.path.join(d, 'tests'))
    else:
        os.makedirs(os.path.join(d, 'tests'))
        shutil.copy(test_src, os.path.join(d, 'tests'))
    with open(os.path.join(d, 'pytest.ini'), 'w') as f:
        f.write('[pytest]\n')
    try:
        code, out, secs = sh([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider',
                              '-p', 'no:mypy', '-o', 'faulthandler_timeout=60',
                              '--junit-xml', os.path.join(d, 'junit.xml'), 'tests'],
                             cwd=d, timeout=600)
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or b'').decode(errors='replace') if isinstance(e.stdout, bytes) else (e.stdout or '')
        return {'passed': False, 'summary': 'TIMEOUT after 600s', 'failed_tests': ['<timeout>'],
                'seconds': 600, 'tail': out[-2000:]}
    tail = out.strip().splitlines()[-1] if out.strip() else ''
    failed = [ln.split(' ')[1] for ln in out.splitlines() if ln.startswith('FAILED ')]
    return {'passed': code == 0, 'summary': tail, 'failed_tests': failed, 'seconds': round(secs, 1)}


def git_info(repo):
    def g(*a):
        p = subprocess.run(['git', '-C', repo, *a], capture_output=True, text=True)
        return p.stdout.strip()
    return {'head': g('rev-parse', '--short', 'HEAD'),
            'diffstat_vs_reference': g('diff', '--shortstat', REFERENCE_COMMIT, '--', 'tinydb'),
            'files_changed': g('diff', '--name-only', REFERENCE_COMMIT).splitlines()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--candidate', required=True, help='repo dir containing tinydb/')
    ap.add_argument('--out', required=True)
    ap.add_argument('--quick', action='store_true', help='fewer seeds/repeats (smoke test only)')
    ap.add_argument('--skip-bench', action='store_true')
    a = ap.parse_args()

    cfg = json.load(open(os.path.join(FINAL, 'config.json')))
    cand = os.path.abspath(a.candidate)
    cand_pkg = os.path.join(cand, 'tinydb')
    res = {'candidate': cand, 'reference': REFERENCE, 'started': time.strftime('%Y-%m-%dT%H:%M:%S'),
           'machine': {'platform': platform.platform(), 'python': sys.version.split()[0],
                       'cpu_count': os.cpu_count()},
           'quick': a.quick, 'config': cfg}
    if os.path.isdir(os.path.join(cand, '.git')):
        res['git'] = git_info(cand)

    with tempfile.TemporaryDirectory() as wd:
        # Freeze a copy so the candidate tree cannot change mid-check.
        frozen = os.path.join(wd, 'candidate')
        os.makedirs(frozen)
        shutil.copytree(cand_pkg, os.path.join(frozen, 'tinydb'),
                        ignore=shutil.ignore_patterns('__pycache__'))
        fpkg = os.path.join(frozen, 'tinydb')

        print('[1/4] upstream tests', flush=True)
        res['upstream_tests'] = pytest_stage(fpkg, os.path.join(REFERENCE, 'tests'), wd, 'up')
        print('     ', res['upstream_tests']['summary'])

        print('[2/4] hidden tests', flush=True)
        res['hidden_tests'] = pytest_stage(fpkg, os.path.join(FINAL, 'hidden_tests'), wd, 'hid')
        print('     ', res['hidden_tests']['summary'])

        print('[3/4] differential fuzzing', flush=True)
        seeds = '100000-100004' if a.quick else cfg['difftest_seeds']
        dj = os.path.join(wd, 'diff.json')
        code, out, secs = sh([sys.executable, os.path.join(TOOLS, 'difftest.py'),
                              '--candidate', frozen, '--reference', REFERENCE, '--seeds', seeds,
                              '--n-ops', str(cfg['difftest_n_ops']), '--storage',
                              cfg['difftest_storages'], '--json-out', dj, '--quiet'])
        diff = json.load(open(dj)) if os.path.exists(dj) else {'error': out[-2000:]}
        diff['seconds'] = round(secs, 1)
        diff['failures'] = diff.get('failures', [])[:10]
        res['difftest'] = diff
        print('     ', out.strip().splitlines()[0] if out.strip() else out)

        correct = (res['upstream_tests']['passed'] and res['hidden_tests']['passed']
                   and diff.get('failed', 1) == 0 and 'error' not in diff)

        if a.skip_bench:
            res['bench'] = None
        else:
            print('[4/4] held-out benchmark', flush=True)
            bj = os.path.join(wd, 'bench.json')
            code, out, secs = sh([sys.executable, os.path.join(TOOLS, 'bench.py'),
                                  '--candidate', frozen, '--reference', REFERENCE,
                                  '--workloads', os.path.join(FINAL, 'workloads_final.py'),
                                  '--repeats', '3' if a.quick else str(cfg['bench_repeats']),
                                  '--cap', str(cfg['speedup_cap']),
                                  '--json-out', bj], timeout=7200)
            print(out)
            res['bench'] = json.load(open(bj)) if os.path.exists(bj) else {'error': out[-2000:]}
            res['bench']['seconds'] = round(secs, 1)

    b = res.get('bench') or {}
    s = cfg['success']
    geo = b.get('geomean_speedup_capped')
    mn = b.get('min_speedup')
    res['verdict'] = {
        'correct': correct,
        'geomean_speedup_capped': geo,
        'geomean_speedup_uncapped': b.get('geomean_speedup_uncapped'),
        'min_speedup': mn,
        'fast_enough': bool(geo and geo >= s['min_geomean_speedup']
                            and mn is not None and mn >= s['min_per_workload_speedup']),
    }
    res['verdict']['success'] = res['verdict']['correct'] and res['verdict']['fast_enough']
    res['finished'] = time.strftime('%Y-%m-%dT%H:%M:%S')
    with open(a.out, 'w') as f:
        json.dump(res, f, indent=1)
    print('VERDICT', json.dumps(res['verdict']))


if __name__ == '__main__':
    main()
