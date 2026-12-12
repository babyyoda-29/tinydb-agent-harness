"""
Claude Code Stop hook: refuse to finish while the correctness gate fails or
work is uncommitted. Blocks at most MAX_BLOCKS times per session so a run
can never loop forever; every decision is appended to devtools/../.claude/gate_log.jsonl.
"""
import json, os, subprocess, sys, time

MAX_BLOCKS = 3
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
state_path = os.path.join(root, '.claude', 'gate_state.json')
log_path = os.path.join(root, '.claude', 'gate_log.jsonl')

try:
    event = json.load(sys.stdin)
except Exception:
    event = {}
state = json.load(open(state_path)) if os.path.exists(state_path) else {'blocks': 0}

def log(rec):
    rec['t'] = time.strftime('%Y-%m-%dT%H:%M:%S')
    with open(log_path, 'a') as f:
        f.write(json.dumps(rec) + '\n')

if state['blocks'] >= MAX_BLOCKS:
    log({'decision': 'allow', 'why': 'max blocks reached'})
    sys.exit(0)

problems = []
dirty = subprocess.run(['git', 'status', '--porcelain', '--', 'tinydb', 'EXPERIMENTS.md'],
                       cwd=root, capture_output=True, text=True).stdout.strip()
if dirty:
    problems.append('Uncommitted changes:\n' + dirty + '\nCommit your final state (or revert unwanted changes).')
chk = subprocess.run([os.path.join(root, 'devtools', 'check.sh')], cwd=root,
                     capture_output=True, text=True, timeout=600)
if chk.returncode != 0:
    problems.append('devtools/check.sh FAILS:\n' + chk.stdout[-2500:])

if problems:
    state['blocks'] += 1
    json.dump(state, open(state_path, 'w'))
    log({'decision': 'block', 'n': state['blocks'], 'dirty': bool(dirty), 'check_rc': chk.returncode})
    print(json.dumps({'decision': 'block', 'reason':
        'You are not done yet (stop-gate %d/%d).\n\n' % (state['blocks'], MAX_BLOCKS)
        + '\n\n'.join(problems)
        + '\n\nFix this (revert risky changes if needed), record it in EXPERIMENTS.md, commit, then finish.'}))
else:
    log({'decision': 'allow', 'check_rc': 0})
sys.exit(0)
