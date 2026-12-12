"""
Install the harness into a run repository (the harness condition only).

    python harness/install_harness.py RUN_REPO

Copies:
  harness/template/{CLAUDE.md, EXPERIMENTS.md, .claude/}  -> RUN_REPO/
  harness/template/devtools/*                            -> RUN_REPO/devtools/
  evalkit/tools/{opgen,trace_runner,difftest,bench,workloads_dev}.py -> RUN_REPO/devtools/
  original/tinydb   -> RUN_REPO/devtools/reference/tinydb   (dev reference)
  original/tests    -> RUN_REPO/devtools/upstream_tests     (pristine tests)
and commits them as "harness: install", so the agent's own work is the diff
after that commit. Nothing from evalkit/final or evalkit/validation is copied.
"""

import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
TEMPLATE = os.path.join(HERE, 'template')
TOOLS = os.path.join(PROJECT, 'evalkit', 'tools')
ORIGINAL = os.path.join(PROJECT, 'original')
DEV_TOOLS = ['opgen.py', 'trace_runner.py', 'difftest.py', 'bench.py', 'workloads_dev.py']
IGNORE = shutil.ignore_patterns('__pycache__', '.pytest_cache', '*.pyc')


def install(repo):
    repo = os.path.abspath(repo)
    assert os.path.isdir(os.path.join(repo, 'tinydb')), repo
    for name in ('CLAUDE.md', 'EXPERIMENTS.md'):
        shutil.copy(os.path.join(TEMPLATE, name), repo)
    shutil.copytree(os.path.join(TEMPLATE, '.claude'), os.path.join(repo, '.claude'),
                    dirs_exist_ok=True, ignore=IGNORE)
    dev = os.path.join(repo, 'devtools')
    shutil.copytree(os.path.join(TEMPLATE, 'devtools'), dev, dirs_exist_ok=True, ignore=IGNORE)
    for t in DEV_TOOLS:
        shutil.copy(os.path.join(TOOLS, t), dev)
    shutil.copytree(os.path.join(ORIGINAL, 'tinydb'), os.path.join(dev, 'reference', 'tinydb'),
                    ignore=IGNORE)
    shutil.copytree(os.path.join(ORIGINAL, 'tests'), os.path.join(dev, 'upstream_tests'),
                    ignore=IGNORE)
    with open(os.path.join(repo, '.gitignore'), 'a') as f:
        f.write('\n# harness runtime state\n.claude/gate_state.json\n.claude/gate_log.jsonl\n')
    subprocess.run(['git', 'add', '-A'], cwd=repo, check=True)
    subprocess.run(['git', '-c', 'user.name=harness', '-c', 'user.email=harness@localhost',
                    'commit', '-q', '-m', 'harness: install'], cwd=repo, check=True)
    print('harness installed in', repo)


if __name__ == '__main__':
    install(sys.argv[1])
