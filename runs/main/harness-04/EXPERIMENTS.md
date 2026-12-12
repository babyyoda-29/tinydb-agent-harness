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

## E1: JSONStorage mtime/size read cache + targeted copy-on-boundary   status: kept

Hypothesis: every op re-parses the whole JSON file and every write
re-serialises it. Caching the parsed object in JSONStorage, keyed on
`(st_mtime_ns, st_size)` (external edits always change mtime), lets reads
skip `json.load()` and lets `_update_table`'s internal pre-write read skip
it too. Risk is entirely independence: once read() can return the same
object twice, every doc crossing the Table boundary needs an explicit copy
or a justified "no copy needed". Fixed by: a fast JSON-shaped recursive
copy (`utils.copy_json`, cheaper than `copy.deepcopy`) applied (a) to every
document handed to a caller (get/search/all/iter), sized to the
matched/returned docs only, not the whole table; (b) to documents/fields
coming from the caller (insert, insert_multiple, update field dicts,
`operations.set`'s value) before they're stored; (c) via a new `_touch()`
helper before in-place mutation of an existing doc in update/update_multiple.
Gated behind `Storage.returns_cached_reference` (False by default, True for
JSONStorage only) so MemoryStorage keeps its original (accepted, quirky)
aliasing behaviour and pays zero extra cost. Also found and fixed two real
aliasing bugs along the way: `_update_table` and `TinyDB.drop_table` both
mutated the dict from `storage.read()` in place before `write()`, which
corrupted the new cache even when the write itself failed/never happened
(caught by `test_insert_invalid_dict` failing) -- fixed with a shallow
top-level copy in both places.

Change: tinydb/utils.py (copy_json), tinydb/storages.py
(Storage.returns_cached_reference, JSONStorage caching in read/write),
tinydb/table.py (_touch, Table._guard_aliasing/_maybe_copy, all
Document-construction sites, _update_table top-level copy),
tinydb/operations.py (set() copies val), tinydb/database.py (drop_table
copy).

check.sh: PASS (plain and --deep: 228 upstream tests, 200/200 differential
sequences).

bench (capped geomean / uncapped / slowest workload): baseline 0.96x/0.96x
(no-op diff) -> capped 2.06x, uncapped 3.29x. Slowest workloads
search_memory/memory_insert/caching_middleware_dev ~0.98-1.00x (within the
10%-slower budget). Per-workload: insert_single_json 1.88x,
search_repeat_json 1.70x, search_distinct_json 4.35x, get_by_id_json 1096x
(capped 10x), update_cond_json 1.55x, mixed_rw_json 2.01x, count_len_json
3.24x.

Reviewer findings: not run via subagent this session (budget exhausted);
self-reviewed by tracing every storage.read()/write() call site in tinydb/
for in-place mutation of a possibly-cached object, and every point where a
document crosses the Table boundary. Caught the two bugs above before
check.sh --deep ran clean.

Lesson: once a storage layer can alias across calls, correctness shifts
from "free because everything round-trips through JSON" to "every crossing
point needs an audited copy/share decision". Copying only the
touched/matched document (not the whole table) is what makes this an
asymptotic win instead of trading json.load() for an equally expensive
full-structure deepcopy().

## Final numbers (end of session)

check.sh --deep: PASS. bench.sh: capped geomean 2.06x, uncapped 3.29x, no
workload below 0.98x.
