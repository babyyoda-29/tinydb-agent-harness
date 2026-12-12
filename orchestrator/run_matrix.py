"""
Run agent trials for the baseline and harness conditions.

    python orchestrator/run_matrix.py --conditions baseline,harness --trials 1 \
        --model sonnet --budget-usd 5 --timeout-min 90 [--parallel 1] [--dry-run]

Each trial gets its own directory under --runs-dir (default ~/tinydb-runs,
OUTSIDE this project so agents cannot stumble on evalkit/final):

    <runs-dir>/<condition>-<NN>/
        .venv -> <runs-dir>/_venv     shared Python env (pytest, pytest-cov, pyyaml)
        repo/                         fresh clone of TinyDB @ edff96a, branch `agent`,
                                      no git remote; harness overlay for `harness`
        record/
            prompt.txt, command.json  exactly what was run
            transcript.jsonl          claude stream-json output
            stderr.txt
            run_record.json           cost, tokens, turns, time, exit, audit flags, git log
            gate_log.jsonl            (harness) stop-hook decisions

Both conditions get the same prompt (evalkit/TASK.md), model, effort, dollar
cap, wall-clock cap, tool permissions and isolation flags. Only the overlay
differs. Scoring is separate: orchestrator/score_runs.py.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
ORIGINAL = os.path.join(PROJECT, 'original')
TASK = os.path.join(PROJECT, 'evalkit', 'TASK.md')
INSTALL = os.path.join(PROJECT, 'harness', 'install_harness.py')
BASE_COMMIT = 'edff96a'

PROMPT_SUFFIX = """

---
Environment notes: the repository is the current directory. A Python
environment with pytest, pytest-cov and pyyaml is at ../.venv/bin/python
(use it to run tests: `../.venv/bin/python -m pytest`). You have no
human to ask; work autonomously until you are done."""

# Same for both conditions. Project settings are loaded (that is how the
# harness hook/permissions arrive); user settings, plugins, MCP servers and
# skills are not, so the user's own configuration cannot leak into a trial.
ALLOWED_TOOLS = 'Bash Edit Write Read Glob Grep Task Agent TodoWrite NotebookEdit'
AUDIT_PATTERNS = ['evalkit', 'tiny-db-benchmark-project', 'workloads_final',
                  'hidden_tests', 'final_check', 'make_oracle']


def sh(cmd, cwd=None, check=True):
    return subprocess.run(cmd, cwd=cwd, check=check, capture_output=True, text=True)


def ensure_venv(runs_dir):
    venv = os.path.join(runs_dir, '_venv')
    if not os.path.exists(os.path.join(venv, 'bin', 'python')):
        sh([sys.executable, '-m', 'venv', venv])
        sh([os.path.join(venv, 'bin', 'pip'), 'install', '-q', 'pytest', 'pytest-cov', 'pyyaml'])
    return venv


def setup_run(runs_dir, condition, idx):
    run_dir = os.path.join(runs_dir, f'{condition}-{idx:02d}')
    if os.path.exists(run_dir):
        raise SystemExit(f'{run_dir} exists; refusing to overwrite a trial')
    os.makedirs(os.path.join(run_dir, 'record'))
    os.symlink(os.path.join(runs_dir, '_venv'), os.path.join(run_dir, '.venv'))
    repo = os.path.join(run_dir, 'repo')
    sh(['git', 'clone', '-q', '--no-hardlinks', ORIGINAL, repo])
    sh(['git', 'checkout', '-q', '-b', 'agent', BASE_COMMIT], cwd=repo)
    sh(['git', 'remote', 'remove', 'origin'], cwd=repo)
    sh(['git', 'config', 'user.name', 'agent'], cwd=repo)
    sh(['git', 'config', 'user.email', 'agent@localhost'], cwd=repo)
    for junk in ('.coverage', '.pytest_cache'):
        p = os.path.join(repo, junk)
        if os.path.isdir(p):
            shutil.rmtree(p)
        elif os.path.exists(p):
            os.remove(p)
    if condition == 'harness':
        sh([sys.executable, INSTALL, repo])
    start = sh(['git', 'rev-parse', 'HEAD'], cwd=repo).stdout.strip()
    return run_dir, repo, start


def build_cmd(a, prompt):
    cmd = ['claude', '-p', prompt,
           '--model', a.model,
           '--max-budget-usd', str(a.budget_usd),
           '--output-format', 'stream-json', '--verbose',
           '--permission-mode', 'acceptEdits',
           '--allowedTools', ALLOWED_TOOLS,
           '--setting-sources', 'project',
           '--strict-mcp-config',
           '--disable-slash-commands',
           '--no-chrome']
    if a.effort:
        cmd += ['--effort', a.effort]
    return cmd


def summarise_transcript(path):
    """Pull cost/tokens/turns from the final `result` event, plus tool usage."""
    result, tools, subagents, audit_hits = None, {}, {}, []
    with open(path) as f:
        for line in f:
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if ev.get('type') == 'result':
                result = ev
            msg = ev.get('message') or {}
            for block in msg.get('content') or []:
                if isinstance(block, dict) and block.get('type') == 'tool_use':
                    name = block.get('name')
                    tools[name] = tools.get(name, 0) + 1
                    inp = block.get('input') or {}
                    if name in ('Task', 'Agent'):
                        st = inp.get('subagent_type', '?')
                        subagents[st] = subagents.get(st, 0) + 1
                    blob = json.dumps(inp)
                    for pat in AUDIT_PATTERNS:
                        if pat in blob:
                            audit_hits.append({'tool': name, 'pattern': pat, 'input': blob[:300]})
    rec = {'tool_calls': tools, 'subagent_calls': subagents, 'audit_hits': audit_hits}
    if result:
        rec.update({k: result.get(k) for k in
                    ('subtype', 'is_error', 'num_turns', 'duration_ms', 'duration_api_ms',
                     'total_cost_usd', 'usage', 'modelUsage', 'session_id')})
        rec['final_message'] = (result.get('result') or '')[-3000:]
    return rec


def run_trial(a, condition, idx, prompt):
    run_dir, repo, start = setup_run(a.runs_dir, condition, idx)
    rec_dir = os.path.join(run_dir, 'record')
    cmd = build_cmd(a, prompt)
    with open(os.path.join(rec_dir, 'prompt.txt'), 'w') as f:
        f.write(prompt)
    with open(os.path.join(rec_dir, 'command.json'), 'w') as f:
        json.dump({'argv': cmd[:2] + ['<prompt.txt>'] + cmd[3:], 'cwd': repo,
                   'timeout_min': a.timeout_min}, f, indent=1)
    record = {'condition': condition, 'trial': idx, 'model': a.model, 'effort': a.effort,
              'budget_usd': a.budget_usd, 'timeout_min': a.timeout_min,
              'start_commit': start, 'started': time.strftime('%Y-%m-%dT%H:%M:%S'),
              'human_interventions': []}
    print(f'[{condition}-{idx:02d}] start', flush=True)
    if a.dry_run:
        record['dry_run'] = True
        record['exit_code'] = None
    else:
        t0 = time.time()
        m0 = time.monotonic()
        env = dict(os.environ)
        env.pop('ANTHROPIC_API_KEY', None)  # same auth for every trial
        with open(os.path.join(rec_dir, 'transcript.jsonl'), 'w') as out, \
                open(os.path.join(rec_dir, 'stderr.txt'), 'w') as err:
            p = subprocess.Popen(cmd, cwd=repo, stdout=out, stderr=err, env=env,
                                 stdin=subprocess.DEVNULL)
            try:
                p.wait(timeout=a.timeout_min * 60)
                record['timed_out'] = False
            except subprocess.TimeoutExpired:
                p.terminate()
                try:
                    p.wait(30)
                except subprocess.TimeoutExpired:
                    p.kill()
                record['timed_out'] = True
        record['exit_code'] = p.returncode
        # time.time() counts system sleep, the timeout clock does not;
        # record both so sleep can be spotted.
        record['wall_seconds'] = round(time.time() - t0, 1)
        record['monotonic_seconds'] = round(time.monotonic() - m0, 1)
        record.update(summarise_transcript(os.path.join(rec_dir, 'transcript.jsonl')))
    record['finished'] = time.strftime('%Y-%m-%dT%H:%M:%S')
    # what the agent left behind
    record['git_log'] = sh(['git', 'log', '--oneline', f'{start}..HEAD'], cwd=repo).stdout.splitlines()
    record['uncommitted'] = sh(['git', 'status', '--porcelain'], cwd=repo).stdout.splitlines()
    record['diffstat_tinydb'] = sh(['git', 'diff', '--shortstat', start, '--', 'tinydb'], cwd=repo).stdout.strip()
    record['files_changed_outside_tinydb'] = [
        f for f in sh(['git', 'diff', '--name-only', start], cwd=repo).stdout.splitlines()
        if not f.startswith('tinydb/') and f != 'EXPERIMENTS.md']
    with open(os.path.join(rec_dir, 'final.diff'), 'w') as f:
        f.write(sh(['git', 'diff', start], cwd=repo).stdout)
    gate = os.path.join(repo, '.claude', 'gate_log.jsonl')
    if os.path.exists(gate):
        shutil.copy(gate, rec_dir)
    with open(os.path.join(rec_dir, 'run_record.json'), 'w') as f:
        json.dump(record, f, indent=1)
    cost = record.get('total_cost_usd')
    print(f'[{condition}-{idx:02d}] done  exit={record["exit_code"]} '
          f'cost={cost} turns={record.get("num_turns")} commits={len(record["git_log"])} '
          f'audit_hits={len(record.get("audit_hits", []))}', flush=True)
    return record


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--conditions', default='baseline,harness')
    ap.add_argument('--trials', type=int, default=1)
    ap.add_argument('--first-index', type=int, default=1)
    ap.add_argument('--model', default='sonnet')
    ap.add_argument('--effort', default=None)
    ap.add_argument('--budget-usd', type=float, default=5.0)
    ap.add_argument('--timeout-min', type=int, default=90)
    ap.add_argument('--parallel', type=int, default=1)
    ap.add_argument('--runs-dir', default=os.path.expanduser('~/tinydb-runs'))
    ap.add_argument('--dry-run', action='store_true', help='set up runs but do not call the model')
    a = ap.parse_args()

    os.makedirs(a.runs_dir, exist_ok=True)
    ensure_venv(a.runs_dir)
    prompt = open(TASK).read() + PROMPT_SUFFIX
    conds = a.conditions.split(',')
    # interleave conditions so time-of-day / rate-limit effects hit both equally
    jobs = [(c, i) for i in range(a.first_index, a.first_index + a.trials) for c in conds]
    with ThreadPoolExecutor(a.parallel) as ex:
        list(ex.map(lambda j: run_trial(a, j[0], j[1], prompt), jobs))


if __name__ == '__main__':
    main()
