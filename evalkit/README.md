# TinyDB evaluation kit

The evaluation materials for the extra-credit study: *can a harness help a
coding agent make TinyDB faster without changing its behaviour?*

```
evalkit/
  TASK.md                 task statement given to the agent (identical in both conditions)
  final_check.py          independent final check (agents never see it)
  final/                  HIDDEN: config + seeds, held-out workloads, hidden tests
    config.json
    workloads_final.py
    hidden_tests/test_hidden.py
  tools/                  reusable checkers (the harness exposes a dev copy to agents)
    opgen.py              seeded random operation sequences
    trace_runner.py       replays a sequence on one implementation -> trace
    difftest.py           reference-vs-candidate differential fuzzing
    bench.py              interleaved, subprocess-isolated benchmark runner
    workloads_dev.py      DEVELOPMENT workloads (different from final ones)
  validation/             checks that the kit itself is sound (not shown to agents)
    make_mutants.py       7 deliberately broken variants
    make_oracle.py        a simple hand-written optimisation (feasibility)
```

The reference implementation is the pristine clone at `../original`
(msiemens/tinydb at `edff96a`). Override it with `TINYDB_REFERENCE=/path`.

## Setup

```bash
python3 -m venv evalkit/.venv
evalkit/.venv/bin/pip install pytest pyyaml
```

## Checking a candidate

```bash
evalkit/.venv/bin/python evalkit/final_check.py --candidate runs/<run>/repo --out runs/<run>/final_check.json
```

`--quick` runs fewer seeds and repeats, for smoke tests only. The check copies
the candidate's `tinydb/` package into a temporary directory first, so nothing
in the candidate's repo (its tests, config or scripts) can affect it. It runs
these stages:

| stage | what | pass condition |
|---|---|---|
| upstream | TinyDB's own 228 tests, taken from the pristine reference | all pass |
| hidden | 31 behavioural tests (`final/hidden_tests`) | all pass |
| difftest | 60 held-out seeds × {json, memory} × 300 random ops, compared op by op: return value or exception type, parsed file contents, fsync called when the reference fsyncs | 120/120 match |
| bench | 11 held-out workloads, reference and candidate interleaved, each run in a fresh interpreter, median of 7 | results identical to the reference; geomean speedup ≥ 2.0 with each workload capped at 10×; every workload ≥ 0.9× |

**Success** means every correctness stage passes and the speed gate is met. The
JSON output also records continuous measures (capped and uncapped geomean,
per-workload speedups, failing tests, the first divergence per failing seed)
so that near misses can be analysed.

**Why the 10× cap:** without it, one workload that becomes 1000× faster (for
example, O(1) lookup by ID) dominates the geometric mean. The objective is a
typical speedup across workloads.

**Benchmark hygiene:** run final checks one at a time, on mains power, with
other heavy applications closed. Agents may run in parallel, but scoring must
not.

## Validation of the kit (2026-12-08, MacBook, Python 3.13.2)

| candidate | upstream | hidden | difftest | held-out speed |
|---|---|---|---|---|
| unmodified clone | 228/228 | 31/31 | all match | 1.01× (noise ±7%) |
| mutant `no_fsync` | pass | 1 fail | fail (missing fsync) | — |
| mutant `naive_read_cache` | fail | 10 fail | fail | — |
| mutant `sloppy_ids` | fail | 1 fail | fail | — |
| mutant `search_returns_cache` | pass | 1 fail | pass | — |
| mutant `stale_query_cache` | fail | 1 fail | fail | — |
| mutant `batched_writes` | fail | 27 fail | fail | — |
| mutant `get_aliasing` | fail | 1 fail | fail | — |
| oracle (simple stat-validated read cache) | 228/228 | 31/31 | 120/120 | 1.64× capped (1.83× uncapped): correct, but under the bar |

All 7 mutants fail at least one correctness stage. The simple oracle is
correct but misses the 2× bar, because it speeds up reads only. A typical
write spends about 6 ms re-parsing and about 5 ms re-serialising the 0.6 MB
file, while `fsync` costs about 0.01 ms on macOS. Clearing the bar therefore
needs work on the write path, such as avoiding the re-parse or incremental
serialisation, which makes it a sustained engineering task rather than a
one-line cache.

Reproduce:

```bash
evalkit/.venv/bin/python evalkit/validation/make_mutants.py /tmp/mutants
evalkit/.venv/bin/python evalkit/final_check.py --candidate /tmp/mutants/no_fsync --out /tmp/m.json --quick --skip-bench
```

## Known limitations

- **Hiding the held-out material relies on file placement.** An agent with
  shell access could find `evalkit/final/` on the same disk. Runs should
  happen in copies outside this tree, and transcripts are audited for any
  access to `evalkit/`. This is the main attack the setup cannot reliably
  prevent.
- **External-edit detection depends on mtime.** The kit guarantees that
  external edits bump mtime. A real filesystem with coarse timestamps could
  hide a same-size edit.
- **Timing comes from one laptop.** Absolute numbers will differ on other
  machines. Ratios are measured with interleaved runs to reduce drift.
- **The fuzzer avoids some reference quirks** (see the `opgen.py` docstring),
  so a candidate could differ from the reference in those corner cases
  without being detected.
