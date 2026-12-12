# Experiment log

Append-only memory of optimisation attempts. Read it fully at the start of a
session. One entry per experiment; record failures as carefully as successes.

Template:

```
## E<n>: <short name>        status: planned | kept | reverted
Hypothesis: what cost it removes and why behaviour is unchanged
Change: files/functions touched (commit hash if kept)
check.sh: pass/fail (+ first mismatch if any)
bench (capped geomean / uncapped / slowest workload): before -> after
Reviewer findings: ...
Lesson: ...
```

## Baseline (original code)

dev bench: 1.00x by definition. Run `devtools/bench.sh` once to see absolute times.

## Experiments

## E1: JSONStorage read caching keyed by file stat signature   status: planned
Hypothesis: every read (get/len/search/contains/all) and every write's
internal pre-read re-parses the whole JSON file from text (~6ms for 0.6MB
per CLAUDE.md). External modifications are guaranteed to bump mtime (per
task spec, and devtools/trace_runner.py's external_edit bumps mtime
explicitly), so JSONStorage can cache the last parsed object keyed by
(st_dev, st_ino, st_mtime_ns, st_size) and skip re-parsing when the
signature is unchanged. To preserve the "every read returns independent,
freshly-allocated objects" behaviour (so in-place mutation by Table/callers
never corrupts the cache), read() always hands back a structural copy
(_copy_json, cheaper than copy.deepcopy since JSON values are only
dict/list/str/int/float/bool/None) rather than the cached object itself.
write() caches the exact object it just wrote (it's privately owned by the
caller and not touched again after the call), avoiding a reparse on the
very next read after a write.
Change: tinydb/storages.py JSONStorage.read/write, module-level _copy_json.
check.sh: pending
bench: pending
Lesson: pending
