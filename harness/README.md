# Harness (the intervention)

Both conditions use the same agent (Claude Code, headless `claude -p`), the
same model, the same task prompt (`evalkit/TASK.md`), the same repo at
`edff96a`, the same Python venv (pytest, pytest-cov, pyyaml) and the same
turn, time and dollar caps. The **harness condition** adds this overlay,
installed by `install_harness.py` and committed as `harness: install`:

| component | file | role |
|---|---|---|
| Instructions / project memory | `CLAUDE.md` | objective, the behaviour rules in operational form, the one-experiment-at-a-time workflow, the measured cost structure |
| Experiment log | `EXPERIMENTS.md` | memory of attempts the agent keeps across the session and across context compaction |
| Planner subagent | `.claude/agents/planner.md` | read-only; profiles, reads the log, proposes ONE next experiment with its risks |
| Reviewer subagent | `.claude/agents/reviewer.md` | read-only adversarial review of the diff; must demonstrate a behaviour difference with a script |
| Dev feedback tools | `devtools/check.sh`, `difftest.sh`, `bench.sh`, `profile.sh` | pristine upstream tests + differential fuzzing on DEV seeds 0–99; DEV benchmark; cProfile |
| Verification gate | `.claude/settings.json` Stop hook → `devtools/stop_gate.py` | refuses to finish while `check.sh` fails or `tinydb/` is uncommitted; at most 3 blocks, every decision logged to `.claude/gate_log.jsonl` |
| Permissions | `.claude/settings.json` deny rules | no Edit/Write on `devtools/**` or `tests/**` |

The baseline gets none of these. It still has the repository's own test
suite and can write any tools it wants.

## Kept apart from the final check

The harness only ships dev material: seeds 0–99 (the final check uses
100000–100059), `workloads_dev.py` (the final check uses
`evalkit/final/workloads_final.py`), and no hidden tests. The final check
uses its own pristine reference and tests, so nothing an agent edits under
`devtools/` can affect the result.

## Tested (2026-12-09)

On a scratch run repo:
- `check.sh` passes on the original: 228/228 tests, 40/40 sequences, about 3.5 s.
- A broken `_get_next_id` makes it fail: 4 tests fail and 39/40 sequences
  mismatch.
- `stop_gate` allows a finish when clean. When work is dirty or failing it
  blocks 3 times, then allows, logging every decision.
- `profile.sh` and `bench.sh` work.

Not yet verified: that Claude Code invokes the subagents in headless mode.
This is checked during the pilot by searching the transcript for
`planner`/`reviewer` tool calls.

## Changes after the pilot (2026-12-09, before the main study)

The pilot (`~/tinydb-runs/pilot/`, one run per condition, Sonnet, $5) is
calibration only. It is not counted as a trial. These changes were made
afterwards and then frozen (see `~/tinydb-runs/FREEZE_main.txt`):

1. **Fuzzer: new `mutate_input` operation (JSON mode).** It writes a
   caller-owned dict through insert, insert_multiple, insert of an explicit
   Document, upsert or update, mutates it including nested values, and
   reads the documents back.
   - Why: the pilot harness run aliased inserted dicts into its cache. Only
     a hidden test caught it, because the dev fuzzer never exercised it.
   - Scope: this affects the dev check (harness) and the final check's
     randomized comparison for both conditions equally.
2. **Dev workloads `memory_insert` and `caching_middleware_dev`.**
   - Why: the pilot baseline regressed both of these paths, to 0.5×, and
     the dev suite had no coverage of them.
   - These are dev-only and harness-only. The final workloads are unchanged.
3. **`CLAUDE.md`:** a "Budget" section (commit after every verified
   experiment; the run can be cut off at any moment) and an explicit rule
   against aliasing caller inputs.
   - Why: both pilot runs ended on the $5 cap. The stop hook never fires on
     a budget stop.
4. **Orchestrator:** records awake time (monotonic clock) next to wall time.
   Runs and scoring go under `caffeinate`, because the Mac slept during the
   pilot. The final check now records a pytest timeout as a failure
   instead of crashing.
