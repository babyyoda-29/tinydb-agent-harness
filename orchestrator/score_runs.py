"""
Score finished trials with the independent final check, ONE AT A TIME, and
build results.csv.

    evalkit/.venv/bin/python orchestrator/score_runs.py [--runs-dir ~/tinydb-runs] [--rescore]

Run on mains power with other heavy apps closed. Trials that already have
record/final_check.json are skipped unless --rescore.
"""

import argparse
import csv
import glob
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
FINAL_CHECK = os.path.join(PROJECT, 'evalkit', 'final_check.py')
EVAL_PY = os.path.join(PROJECT, 'evalkit', '.venv', 'bin', 'python')

COLUMNS = ['run', 'condition', 'trial', 'model', 'exit_code', 'timed_out', 'wall_min',
           'cost_usd', 'num_turns', 'input_tokens', 'output_tokens', 'cache_read_tokens',
           'cache_write_tokens', 'commits', 'subagent_calls', 'audit_hits',
           'upstream_pass', 'hidden_pass', 'hidden_failed', 'difftest_ok', 'difftest_total',
           'geomean_capped', 'geomean_uncapped', 'min_speedup', 'correct', 'success']


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--runs-dir', default=os.path.expanduser('~/tinydb-runs'))
    ap.add_argument('--rescore', action='store_true')
    ap.add_argument('--quick', action='store_true')
    a = ap.parse_args()

    rows = []
    for run_dir in sorted(glob.glob(os.path.join(a.runs_dir, '*-[0-9][0-9]'))):
        rec_path = os.path.join(run_dir, 'record', 'run_record.json')
        if not os.path.exists(rec_path):
            continue
        rec = json.load(open(rec_path))
        if rec.get('dry_run'):
            continue
        fc_path = os.path.join(run_dir, 'record', 'final_check.json')
        if a.rescore or not os.path.exists(fc_path):
            print('scoring', os.path.basename(run_dir), flush=True)
            cmd = [EVAL_PY, FINAL_CHECK, '--candidate', os.path.join(run_dir, 'repo'), '--out', fc_path]
            if a.quick:
                cmd.append('--quick')
            subprocess.run(cmd, check=False)
        fc = json.load(open(fc_path)) if os.path.exists(fc_path) else {}
        v = fc.get('verdict', {})
        u = rec.get('usage') or {}
        rows.append({
            'run': os.path.basename(run_dir), 'condition': rec['condition'], 'trial': rec['trial'],
            'model': rec['model'], 'exit_code': rec.get('exit_code'), 'timed_out': rec.get('timed_out'),
            'wall_min': round((rec.get('wall_seconds') or 0) / 60, 1),
            'cost_usd': rec.get('total_cost_usd'), 'num_turns': rec.get('num_turns'),
            'input_tokens': u.get('input_tokens'), 'output_tokens': u.get('output_tokens'),
            'cache_read_tokens': u.get('cache_read_input_tokens'),
            'cache_write_tokens': u.get('cache_creation_input_tokens'),
            'commits': len(rec.get('git_log', [])),
            'subagent_calls': json.dumps(rec.get('subagent_calls', {})),
            'audit_hits': len(rec.get('audit_hits', [])),
            'upstream_pass': fc.get('upstream_tests', {}).get('passed'),
            'hidden_pass': fc.get('hidden_tests', {}).get('passed'),
            'hidden_failed': len(fc.get('hidden_tests', {}).get('failed_tests', [])),
            'difftest_ok': fc.get('difftest', {}).get('ok'),
            'difftest_total': fc.get('difftest', {}).get('sequences'),
            'geomean_capped': (fc.get('bench') or {}).get('geomean_capped_correct_only'),
            'geomean_uncapped': v.get('geomean_speedup_uncapped'),
            'min_speedup': v.get('min_speedup'),
            'correct': v.get('correct'), 'success': v.get('success'),
        })
    out = os.path.join(a.runs_dir, 'results.csv')
    with open(out, 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)
    print(f'wrote {out} ({len(rows)} runs)')
    for r in rows:
        print(f"{r['run']:14s} correct={r['correct']} success={r['success']} "
              f"capped={r['geomean_capped']} cost=${r['cost_usd']}")


if __name__ == '__main__':
    sys.exit(main())
