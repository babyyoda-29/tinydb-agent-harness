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

## Session status (stopped here, budget-limited)

Current state after E1 (reverted) / E2 (kept) / E3 (kept): `devtools/check.sh
--deep` passes (228 upstream tests + 200/200 differential sequences), tree is
committed, dev bench capped geomean 1.29x / uncapped 1.46x (still short of
the 2x target). Slowest-moved workloads are still dominated by JSON
dumps/load per CLAUDE.md's cost model (insert_single_json 1.09x,
search/get/count workloads 0.99x-1.04x); memory_insert is the outlier at
34.5x (capped to 10x) because it has no I/O to hide the O(n) Python-level
`_update_table` overhead behind.

Next most promising direction per E3's closing lesson: apply the same
"operate on the raw string-keyed table directly instead of
`_update_table`'s generic str<->document_id_class round trip" idea to
`update`/`remove` when given `doc_ids` (a handful of known keys, not a
full-table scan) -- mirroring insert's fix but MUST remember the
atomicity lesson from E3's review (build the new state in a private dict
copy, never mutate the object `storage.read()` returns in place, only
publish+write after the whole operation validates). `update`/`remove`
with a `cond` (full scan, every doc's type matters for the query) is a
worse candidate since it already needs to touch most/all keys.
Re-ask the `planner` subagent with this context before starting that
experiment, rather than assuming it's safe to copy E3's pattern verbatim --
update/remove's atomicity contract (doc_ids silently skipped if missing,
but existing ones updated atomically) is subtly different from insert's.

## Experiments

## E1: JSONStorage mtime-keyed parse cache + deep copy      status: reverted
Hypothesis: Every op re-reads+re-parses the whole file (~6ms) and every
write re-serialises it (~5ms), per CLAUDE.md's cost note. Cache the parsed
dict in JSONStorage keyed by (st_mtime_ns, st_size) from fstat, so repeated
read()s on an unchanged file skip the disk read + json.load. To preserve
the "documents returned to caller are independent copies, including nested
values" guarantee (verified experimentally: original JSONStorage has full
independence both for inserted docs and returned docs, because every
read() re-parses from text and every write() immediately serialises to
text with no retained Python references -- confirmed this guarantee does
NOT hold for MemoryStorage or for CachingMiddleware-wrapped JSONStorage,
which already alias nested mutations in the pristine original; must not
"fix" that), every read() returned a fresh recursive deep copy
(_deep_copy, dict/list fast-path + copy.deepcopy fallback for custom
json_kwargs hook output) of the cached tree, and every write() refreshed
the cache via `json.loads(serialized)` (re-parsed from the string just
written, never aliased to the caller's `data` object).
Change: tinydb/storages.py JSONStorage.read/write + module-level
_deep_copy helper. (not kept, no commit)
check.sh: pass (both normal and --deep). Manual checks also confirmed:
external-mtime-change still observed on next read, insert/get aliasing
still blocked exactly like original for direct JSONStorage.
bench (capped geomean / uncapped / slowest workload): 1.00x/1.00x baseline
-> 0.86x/0.86x, with insert_single_json at 0.65x and update_cond_json at
0.68x being the worst.
Reviewer findings: not sent to reviewer -- bench numbers alone killed it.
Lesson: a whole-table recursive deep copy in pure Python is slower than
letting the C-implemented json scanner re-parse equivalent text -- the
"parsing is the expensive part" framing in CLAUDE.md doesn't mean "so
avoid parsing at any cost"; a naive Python-level substitute for the C
json codec is not automatically a win. Also, writing is far more common
per workload than exact-repeat reads of an unchanged file in the dev
workloads (most reads are immediately followed by a write via
_update_table, or are once-only), so the write-side had to pay a mandatory
extra json.loads just to refresh the cache even when nothing ever reads
it again before the next write -- that's pure added cost with no payoff.
Any future caching attempt here needs to (a) make cache population lazy
(only pay the parse/copy cost when an actual *read* needs it, never
unconditionally on every write), and (b) avoid copying documents that are
scanned but don't match a query/get, i.e. copy only what's actually
handed to the caller, not the whole table. A whole-table eager copy on
every call is the wrong granularity.

## E2: drop redundant lambda wrapper in Query._generate_test   status: kept (commit pending)
Hypothesis: `_generate_test` builds a `runner(value)` closure and then
wraps it in `QueryInstance(lambda value: runner(value), ...)` -- a
pure pass-through wrapper that adds one extra Python call frame to every
single condition evaluation (`==`, `<`, `exists`, `matches`, `test`,
`any`/`all`, and every nested call inside `&`/`|`/`~`). Planner subagent
profiled update_cond_json and search_distinct_json and confirmed this
wrapper shows up as real, non-trivial cumulative time next to the JSON
parse cost. Passing `runner` directly to `QueryInstance` instead of the
lambda is behaviour-identical: same args, same return value, same
exceptions (KeyError/TypeError still caught inside `runner`; anything
else from the user's `test` callable still propagates the same way).
Touches zero document data, no I/O, no doc_id/order/exception-type
changes, no interaction with Storage/middleware/document_class extension
points.
Change: tinydb/queries.py Query._generate_test -- `QueryInstance(lambda
value: runner(value), ...)` -> `QueryInstance(runner, ...)`.
check.sh: pass (normal, not yet re-run --deep after this specific diff in
isolation but will be covered by the final full --deep pass).
bench (capped geomean / uncapped / slowest workload): 1.00x/1.00x ->
1.01x/1.01x. Every workload at 0.99x-1.02x (noise-level), nothing
regressed beyond the 10% slower guard. Small but genuine, broad,
zero-risk win since every Query-based workload benefits a little and
nothing is tuned to a specific dev query shape.
Reviewer findings: not sent (mechanical, no copying/caching/invalidation
involved -- outside the reviewer's stated scope in CLAUDE.md).
Lesson: contrasts directly with E1 -- cheap, safe wins are often in
"delete one layer of pure-Python indirection on a hot path" rather than
"add a clever cache". Keep looking for more of these (e.g. the
int<->str doc_id key round-trip over the whole table on every write in
Table._update_table) before attempting anything storage-level again.

## E3: insert/insert_multiple bypass _update_table's O(n) key round-trip   status: kept
Hypothesis: `_update_table` (used by insert/insert_multiple via a
generic `updater` callback) rebuilds the *entire* table dict converting
every key str->document_id_class, runs the updater, then converts every
key back document_id_class->str, even though insert only ever adds ONE
(or a batch of) new key(s) and never needs to touch existing keys'
types. This is O(n) wasted work per insert on a table that may have
thousands of existing docs. `Table._get_next_id` already establishes
that applying `document_id_class` directly to a raw *string* key (no
intermediate round trip) is the correct, already-used pattern elsewhere
in the codebase, so insert/insert_multiple can operate directly on the
raw string-keyed dict from storage, using `str(doc_id)` for the
existence check and as the dict key, skipping `_update_table` entirely.
Change: tinydb/table.py `Table.insert` and `Table.insert_multiple`
rewritten to call `self._storage.read()`/`self._storage.write()`
directly instead of going through `_update_table`.
Bug found by reviewer subagent and fixed before commit: the first draft
mutated the dict returned by `self._storage.read()` *in place* before
all documents in a batch were validated. For `JSONStorage` this is
invisible (read() always returns a disposable freshly-parsed dict), but
for `MemoryStorage` (and `CachingMiddleware` wrapping it) `read()`
returns the live stored object, so a mid-batch `ValueError` (duplicate
id, non-Mapping document) left a partial batch committed instead of
leaving storage untouched like the original's all-or-nothing behaviour.
Fixed by having `insert_multiple` build the new table in a private
`dict(tables.get(self.name, {}))` copy, only publishing it via
`tables[self.name] = raw_table` + `self._storage.write(tables)` after
the whole loop succeeds -- mirrors `_update_table`'s own
build-then-publish structure. `insert` (single doc) was checked and
doesn't need this: the only mutation before its duplicate check is
`tables.setdefault(self.name, {})`, and that only *inserts* an empty
dict (for a brand-new table name) in the case where the duplicate check
can never subsequently fire (an empty table can't contain the new key).
Verified: `devtools/check.sh --deep` (100 seeds x 300 ops) passes;
reviewer's exact repro (insert_multiple with a duplicate id partway
through a MemoryStorage batch) now leaves `db.all()` unchanged, matching
original; a custom `document_id_class`/custom `_get_next_id`/custom
`Table` subclass scenario gives byte-identical output against
`devtools/reference/tinydb` (the pristine import, verified directly,
not just via the fuzzer which doesn't happen to exercise custom id
classes).
check.sh: pass (normal + --deep, after the atomicity fix).
bench (capped geomean / uncapped / slowest workload): 1.01x/1.01x ->
1.29x/1.46x. memory_insert: 54.0ms -> 1.6ms (34.5x, capped to 10x in the
capped geomean). insert_single_json 1.09x, mixed_rw_json 1.04x,
search_memory 1.04x (insert_multiple is used in its setup), everything
else 0.99x-1.02x (noise), nothing regressed past the 10% guard.
Reviewer findings: one CONFIRMED bug (atomicity violation on
MemoryStorage for insert_multiple), fixed as described above and
re-verified; no other issues found (key-string equivalence, table-shape
on missing/None read(), _next_id reset semantics all confirmed
unchanged).
Lesson: generic update machinery built for arbitrary cond/transform
updates is overkill for pure appends -- insert doesn't need to touch
existing keys' types at all. This is the biggest win so far and
specifically shows up hardest on MemoryStorage (no I/O to hide the O(n)
Python-level overhead behind) and least on JSONStorage single inserts
(still dominated by json dumps/load, matching E1's lesson about where
the real cost floor is for JSON-backed workloads). Any future
"operate on the raw string-keyed table directly instead of
_update_table's generic round trip" change (e.g. for update/remove by
doc_ids where only a few keys change) must remember the atomicity
lesson: never mutate the object `storage.read()` hands back until the
entire operation has validated successfully, since some storages
(MemoryStorage, CachingMiddleware) return live references, not
disposable copies.
