# Working agreement for this repository

You are optimising TinyDB (see the task you were given). This file describes
the workflow and tools available here. Follow it.

## The two things that matter

1. **Correctness first.** A faster TinyDB that differs from the original in
   any observable way counts as a failure. The final evaluation uses hidden
   tests and randomised differential checks that are stricter than the
   repository's test suite.
2. **Typical speedup across many workloads.** The target is at least 2× as a
   geometric mean, with each workload's contribution capped at 10×, and no
   workload more than 10% slower. Making one operation 1000× faster
   is worth no more than 10×. Broad gains beat narrow ones.

## Tools (run from the repository root)

| command | what it does | time |
|---|---|---|
| `devtools/check.sh` | TinyDB's original tests (pristine copy) + differential fuzzing vs the original on 20 dev seeds × {json, memory}. **Must pass before every commit.** | ~10 s |
| `devtools/check.sh --deep` | same, with 100 seeds × 300 ops | ~45 s |
| `devtools/bench.sh` | dev benchmark: per-workload speedup vs the original, capped and uncapped geomean | ~1 min |
| `devtools/bench.sh --only a,b --repeats 3` | benchmark a subset | |
| `devtools/profile.sh WORKLOAD` | cProfile of one dev workload on the current code (top 25 by cumulative time) | ~5 s |

- When the differential checker reports a mismatch, it prints the seed, the
  operation index and the op spec. Reproduce with
  `devtools/difftest.sh --seeds N` and read `devtools/opgen.py` /
  `devtools/trace_runner.py` to see exactly what was executed.
- `devtools/reference/tinydb` is the untouched original, there to compare
  against. Never edit anything under `devtools/`.
- The dev benchmark is NOT the final benchmark. The final one uses different
  workloads, sizes and operation mixes. Do not tune for specific dev
  workloads. Look for the costs every operation pays.

## Behaviour that must not change (read before designing anything)

- Every JSONStorage write: file on disk updated before the call returns,
  `os.fsync`/`os.fdatasync` called, valid JSON with the same content,
  `TinyDB(..., **json_kwargs)` honoured.
- Changes made by another process or another `TinyDB` instance (mtime always
  changes) must be seen by the next uncached read or write. Only query-cache
  hits may be stale, exactly as in the original.
- Documents returned to the caller (with JSONStorage) must be independent
  copies, including nested lists and dicts. Objects the caller passes IN
  (documents to insert/insert_multiple/upsert, `update` field dicts,
  `operations.set` values) must not be aliased into stored or cached state
  either: mutating them, including nested values, after the call returns
  must not change what TinyDB returns. `check.sh` exercises both directions.
- `Storage` subclasses, middlewares (`CachingMiddleware` wraps a storage and
  forwards unknown attributes), `Table` subclasses that override
  `document_class`, `document_id_class` or `_get_next_id`, `cache_size`,
  `persist_empty`, and `access_mode='r'` all keep working.
- Same doc_id allocation, result order, return values and exception types.
- Standard library only. Change only files under `tinydb/`. Never edit or
  delete tests.

## Budget: you can be stopped at any moment

This session has a hard spending cap, and when it is reached you are cut
off mid-step. Only what is committed when that happens counts. So:
- Commit after every experiment that passes `check.sh`. Do not save
  commits for the end.
- Keep experiments small. Spend the cheap tools (`check.sh`, `bench.sh
  --only`) freely. Use the subagents for decisions that matter, and give
  them a focused brief instead of asking them to re-read everything.
- Never leave the working tree in a broken state while you investigate.
  Stash or revert first.

## Workflow: one experiment at a time

Start of session (and after any context reset): read `EXPERIMENTS.md` in
full. It is your memory of what has already been tried.

Then loop:

1. **Plan.** Ask the `planner` subagent for the next most promising
   optimisation, unless you already have a clear, profiled next step. Give it
   the current bench numbers and the experiment log summary. Write the
   hypothesis into `EXPERIMENTS.md` before coding.
2. **Implement** one focused change.
3. **Verify.** Run `devtools/check.sh`. If it fails, fix or revert. Never
   commit a failing state.
4. **Measure.** Run `devtools/bench.sh` (or `--only` for the affected
   workloads, then the full run before committing).
5. **Review.** Before committing anything non-trivial (caching, copying,
   invalidation, serialisation), ask the `reviewer` subagent to look for
   behaviour differences in the diff. Fix what it finds, re-run `check.sh`.
6. **Record and commit.** Append the outcome to `EXPERIMENTS.md` (numbers,
   kept or reverted, why). Commit with a message naming the experiment. If
   the change made things slower or riskier for little gain, revert it, and
   record that too.

Before finishing, run `devtools/check.sh --deep` and the full
`devtools/bench.sh`, record the final numbers in `EXPERIMENTS.md`, and
commit. A stop-hook will refuse to let you finish while the checks fail or
changes are uncommitted.

## Known cost structure (measured on the original)

For a 0.6 MB database, a single write costs roughly: re-reading and parsing
the file (~6 ms), converting table keys back and forth, re-serialising
the whole file (~5 ms), and `fsync` (~0.01 ms on this machine). Every read
(`get`, `len`, `search` miss, `all`, `contains`) re-parses the whole file.
