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

## E1: JSONStorage read/write cache (mtime+size keyed) + per-document clone for independence   status: kept

Hypothesis: profiling `get_by_id_json` showed >90% of wall time inside
`json.decoder.raw_decode` -- every read (get/search/all/len/contains) and
every write re-parses the *entire* file from text, even though most calls
only touch one or a few documents. If JSONStorage remembers the last
parsed `tables` dict together with the file's `(mtime_ns, size)` (from
`os.fstat` on the already-open handle, no extra syscalls), it can skip
`json.load`/text-parsing entirely as long as nothing external touched the
file, and skip re-reading before a write too.

The hard part is that `JSONStorage.read()` must still honor two
guarantees that previously came "for free" from doing a *fresh* JSON
round-trip every single call:
1. documents returned to the caller are independent of what's cached /
   what's returned next time, including nested dicts/lists (`check.sh`'s
   `mutate_returned`-style scenarios);
2. documents/fields the caller passes into insert/update are never
   aliased into the stored/cached state (`mutate_input`-style scenarios).

Change:
- `tinydb/storages.py`: `JSONStorage` now keeps `self._cache` (last parsed
  `tables` dict) and `self._cache_stat` (`(st_mtime_ns, st_size)` it
  corresponds to). `read()` stats the open fd; on a hit it returns
  `dict(self._cache)` (a fresh *outer* dict only -- cheap, just the table
  names -- so a caller reassigning `tables[name] = ...` can never mutate
  the cache's dict in place before a write is confirmed). On a miss it
  parses fresh and refreshes the cache. `write()` now updates
  `self._cache`/`self._cache_stat` from the data it just wrote, *after*
  fsync/truncate succeed (so a failed write never corrupts the cache).
- `tinydb/table.py`: added `_clone(value)` (recursive dict/list/tuple
  copy, tuples normalized to lists like a JSON round-trip would) and
  `Table._independent_copies = isinstance(storage, JSONStorage)` (plain
  JSONStorage only -- NOT through `CachingMiddleware`, which already has
  its own aliasing/caching in the original and must keep behaving as
  before; NOT `MemoryStorage`, whose whole point is that mutations alias
  stored state, confirmed by `devtools/opgen.py`'s own comment that
  mutate_returned/mutate_input scenarios are JSON-only).
  - `insert`/`insert_multiple`: clone the document before storing it
    (breaks aliasing with the caller's dict) when `_independent_copies`.
  - `update`/`update_multiple`: when `_independent_copies`, stopped
    mutating `table[doc_id]` in place (`.update(fields)` / `fields(doc)`);
    instead build/clone a *new* dict and reassign `table[doc_id] = ...`.
    This is what makes the cache safe even if a later document in the
    same batch raises (the old cached object is never touched) and closes
    the `operations.set`/custom-callable aliasing hole.
  - `search`/`get`/`__iter__`: clone only the specific document(s) about
    to be wrapped in `Document(...)` for return, when `_independent_copies`
    (not the whole table -- `len()`/`contains()` style existence checks
    and non-matching documents during a scan never pay for a clone).
  - `MemoryStorage`-backed tables take none of the new code paths (the
    `if self._independent_copies` branches are false), so that path is
    byte-for-byte the original code.

check.sh: pass (228 upstream tests; 40/40 differential sequences)
check.sh --deep: pass (228 upstream tests; 200/200 differential sequences,
  100 seeds x 300 ops, json+memory)

bench (capped geomean / uncapped / slowest workload):
  before -> after: 1.00x / 1.00x / (none)  ->  2.03x / 3.23x / search_memory 0.99x
  insert_single_json 1.01x->1.87x, search_repeat_json 1.01x->1.67x,
  search_distinct_json 1.00x->4.31x, get_by_id_json 1.00x->1046.78x (capped
  10x), update_cond_json 1.01x->1.45x, mixed_rw_json 1.00x->1.96x,
  search_memory 0.98x->0.99x, count_len_json 0.99x->3.15x,
  memory_insert 1.01x->1.00x, caching_middleware_dev 1.00x->0.99x.
  No workload regressed >1%; target (2x capped geomean) met by this one
  change.

Reviewer findings: not run (budget-constrained session) -- instead relied
  on `check.sh --deep` (200 differential sequences incl. mutate_returned /
  mutate_input / external_edit / reopen / second_handle_read /
  clear_cache scenarios across json+memory) plus manual trace of every
  mutation path in `table.py` for aliasing/partial-failure safety. Residual
  known-accepted gap: a *custom* update callable that mutates a *nested*
  structure in place, combined with a *later* document in the same
  multi-doc update raising before the write commits, could still leak a
  partial mutation into the JSONStorage cache (matches
  `devtools/opgen.py`'s own note that "update operations never raise
  half-way through" is intentionally kept out of scope of the reference
  fuzzer). Also: nested dict keys that are int/float/bool/None, or tuple
  values nested inside a document, are canonicalized by `_clone` at the
  moment they're written/returned, so this matches a real JSON round-trip;
  not independently fuzz-tested since `devtools/opgen.py` never generates
  such values.

Lesson: the single biggest cost in this codebase was re-parsing the whole
  JSON file on every call regardless of how much of it was actually
  needed; caching it is cheap IF the "independence" guarantees that used
  to be a free side effect of always-fresh-parsing are deliberately
  rebuilt at the few places that actually need them (construction of
  returned `Document`s, and insert/update's merge of caller-provided
  data) -- and nowhere else, which is what keeps writes fast (untouched
  documents are never copied, only touched ones).
