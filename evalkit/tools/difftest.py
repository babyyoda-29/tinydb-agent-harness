"""
Differential checker: replay random operation sequences against the reference
TinyDB and a candidate, and report the first divergence per sequence.

    python difftest.py --candidate PATH [--reference PATH] \
        --seeds 0-49 --n-ops 200 [--storage json,memory] [--json-out res.json]

Exit status 0 iff every sequence matches.

What has to match, per operation:
  * the return value (documents compared as {doc_id, contents}, in order),
    or the type of the raised exception;
  * JSON mode: the parsed contents of the database file after the operation;
  * JSON mode: if the reference called os.fsync during the operation, the
    candidate must have called os.fsync or os.fdatasync at least once.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from opgen import gen_ops  # noqa: E402

DEFAULT_REF = os.environ.get(
    'TINYDB_REFERENCE',
    os.path.normpath(os.path.join(HERE, '..', '..', 'original')))


def parse_seeds(s: str) -> list[int]:
    out = []
    for part in s.split(','):
        if '-' in part:
            a, b = part.split('-')
            out.extend(range(int(a), int(b) + 1))
        else:
            out.append(int(part))
    return out


def run_trace(repo, ops_path, storage, timeout):
    with tempfile.TemporaryDirectory() as wd:
        out = os.path.join(wd, 'trace.json')
        p = subprocess.run(
            [sys.executable, '-I', os.path.join(HERE, 'trace_runner.py'), '--repo', repo,
             '--ops', ops_path, '--storage', storage, '--workdir', wd, '--out', out],
            capture_output=True, text=True, timeout=timeout)
        if p.returncode != 0:
            return None, (p.stderr or p.stdout)[-2000:]
        with open(out) as f:
            return json.load(f), None


def compare(ref, cand):
    if len(ref) != len(cand):
        return {'i': min(len(ref), len(cand)), 'what': 'trace length differs'}
    for r, c in zip(ref, cand):
        for key in ('result', 'exc'):
            if r.get(key, '<absent>') != c.get(key, '<absent>'):
                return {'i': r['i'], 'op': r['op'], 'what': key,
                        'reference': r.get(key, '<absent>'), 'candidate': c.get(key, '<absent>')}
        if 'disk' in r and r['disk'] != c.get('disk'):
            return {'i': r['i'], 'op': r['op'], 'what': 'disk contents'}
        if r.get('fsyncs', 0) > 0 and c.get('fsyncs', 0) == 0:
            return {'i': r['i'], 'op': r['op'], 'what': 'missing fsync'}
    return None


def check_one(candidate, reference, seed, storage, n_ops, timeout):
    ops = gen_ops(seed, n_ops, storage)
    with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False) as f:
        json.dump(ops, f)
        ops_path = f.name
    try:
        ref, err = run_trace(reference, ops_path, storage, timeout)
        if ref is None:
            return {'seed': seed, 'storage': storage, 'status': 'reference_error', 'detail': err}
        try:
            cand, err = run_trace(candidate, ops_path, storage, timeout)
        except subprocess.TimeoutExpired:
            return {'seed': seed, 'storage': storage, 'status': 'timeout'}
        if cand is None:
            return {'seed': seed, 'storage': storage, 'status': 'crash', 'detail': err}
        diff = compare(ref, cand)
        if diff:
            diff['op_spec'] = ops[diff['i']] if diff['i'] < len(ops) else None
            return {'seed': seed, 'storage': storage, 'status': 'mismatch', 'detail': diff}
        return {'seed': seed, 'storage': storage, 'status': 'ok'}
    finally:
        os.unlink(ops_path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--candidate', required=True)
    ap.add_argument('--reference', default=DEFAULT_REF)
    ap.add_argument('--seeds', default='0-29')
    ap.add_argument('--n-ops', type=int, default=200)
    ap.add_argument('--storage', default='json,memory')
    ap.add_argument('--jobs', type=int, default=4)
    ap.add_argument('--timeout', type=int, default=120)
    ap.add_argument('--json-out')
    ap.add_argument('--quiet', action='store_true')
    a = ap.parse_args()

    tasks = [(s, st) for s in parse_seeds(a.seeds) for st in a.storage.split(',')]
    with ThreadPoolExecutor(a.jobs) as ex:
        results = list(ex.map(lambda t: check_one(os.path.abspath(a.candidate), a.reference,
                                                  t[0], t[1], a.n_ops, a.timeout), tasks))
    bad = [r for r in results if r['status'] != 'ok']
    summary = {'sequences': len(results), 'ok': len(results) - len(bad),
               'failed': len(bad), 'failures': bad}
    if a.json_out:
        with open(a.json_out, 'w') as f:
            json.dump(summary, f, indent=1)
    print(f"difftest: {summary['ok']}/{summary['sequences']} sequences match")
    if not a.quiet:
        for r in bad[:5]:
            print(json.dumps(r, indent=1, default=str)[:1500])
    sys.exit(0 if not bad else 1)


if __name__ == '__main__':
    main()
