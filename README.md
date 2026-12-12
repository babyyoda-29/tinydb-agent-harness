# Does a harness help a coding agent make TinyDB faster without breaking it?

CSCI 5922 end-of-semester extra credit. Report: [`report/report.pdf`](report/report.pdf) (7 pages).

**Question.** With the same model (Claude Code, `--model sonnet`), prompt, starting commit
(TinyDB `edff96a`) and $5 allowance per run, does adding a harness raise the rate of
*checked* successes on "make TinyDB ≥2× faster with identical behaviour"?

**Answer (4 valid runs per condition).** Harness 2/4 passed and 4/4 were correct; baseline
0/4 passed and 3/4 were correct. Not statistically significant (Fisher exact p = 0.43).

## Layout

| Path | What it is |
|---|---|
| `original/` | Pristine TinyDB clone at `edff96a`: the reference implementation and upstream tests |
| `tinydb/` | A second identical clone, used to sanity-check the evaluation kit (scores about 1.0×) |
| `evalkit/` | Evaluation kit. `tools/` holds the development fuzzer, differential tester, bench and dev workloads. **`final/` and `final_check.py` are the reserved check**, never present in an agent's workspace. `validation/` holds the mutants and the oracle used to validate the check. |
| `harness/` | `template/` is what condition B gets (`CLAUDE.md`, `EXPERIMENTS.md`, `.claude/agents`, `.claude/settings.json`, `devtools/`). `install_harness.py` copies it into a clone. |
| `orchestrator/` | `run_matrix.py` runs trials, `score_runs.py` runs the reserved check on them |
| `runs/main/<run>/` | Every main-study run. `record/` holds the prompt, command, full transcript, run record, `final.diff`, `final_check.json` and gate log. `candidate/tinydb/` is the code that was scored. Harness runs also have `EXPERIMENTS.md`. |
| `runs/main/results.csv`, `*.log`, `FREEZE_main.txt` | Score table, orchestrator and scoring logs, and SHA-256 manifest of the frozen kit and harness |
| `runs/pilot/` | The two pilot runs, which happened before the post-pilot fixes |
| `report/` | `build_report.py` regenerates `report.html` from `runs/main`; `report.pdf` is the submission |

Run names: `baseline-NN` = condition A, `harness-NN` = condition B. `baseline-04` and
`harness-03` were lost when the laptop slept and are excluded. `baseline-05` and
`harness-05` replaced them.

**License.** `runs/*/candidate/tinydb/` contains modified copies of TinyDB
(© 2013 Markus Siemens, MIT license; see [`runs/TINYDB_LICENSE`](runs/TINYDB_LICENSE)).
`original/` and `tinydb/` are git submodules pointing at upstream TinyDB.

## Check a saved result (no model access needed)

Requirements: macOS or Linux, and Python 3.10+.

```bash
python3 -m venv evalkit/.venv && evalkit/.venv/bin/pip install pytest pyyaml
```

Score the passing harness run (about 3 minutes; add `--quick` for about 1 minute):

```bash
evalkit/.venv/bin/python evalkit/final_check.py --candidate runs/main/harness-01/candidate --out /tmp/h01.json
```

The last line prints `VERDICT {... "correct": true, ... "success": true}`. The geomean comes out near 2.3×, and the exact value varies by machine.
Swap in `runs/main/baseline-03/candidate` to see a fast but incorrect run fail its correctness stages.

Check that the kit and harness are unchanged since the main study was frozen:

```bash
shasum -a 256 -c runs/main/FREEZE_main.txt
```

Rebuild every table and figure in the report from the saved records:

```bash
python3 report/build_report.py
```

## Rerun trials (needs Claude Code logged in)

```bash
python3 orchestrator/run_matrix.py --conditions baseline,harness --trials 1 --first-index 9 --model sonnet --budget-usd 5 --timeout-min 90 --runs-dir ~/tinydb-runs-repro
```

```bash
evalkit/.venv/bin/python orchestrator/score_runs.py --runs-dir ~/tinydb-runs-repro
```

Each trial uses a fresh clone with its `origin` remote removed, and runs under `--setting-sources project --strict-mcp-config`.
Keep the machine awake and on AC power (`caffeinate -i` on macOS); sleep broke two of our runs.

## AI assistance

The code in this repository and the report draft were written with Claude (Opus 5.5) in the Claude Code desktop app.
The author chose the codebase, objective, budget and model, approved each phase, and checked the results.
See report §9.
