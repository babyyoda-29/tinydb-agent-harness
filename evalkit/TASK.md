# Task: make TinyDB faster without changing its behaviour

You are working in a checkout of [TinyDB](https://github.com/msiemens/tinydb)
(commit `edff96a`), a small document database written in pure Python.

## Objective

Make common TinyDB operations substantially faster: inserts, searches,
lookups by ID, updates, removals, upserts, counting and iteration, with both
`JSONStorage` (the default) and `MemoryStorage`. Only change code inside the
`tinydb/` package. The target is **at least a 2× typical speedup** over the
original code on realistic workloads. Small and large databases, read-heavy
and write-heavy mixes all count. No workload should get more than 10% slower.

## What must not change

Observable behaviour must stay identical to the original implementation:

1. **Public API and results.** Same functions, same return values (including
   document IDs and result order), same exceptions. TinyDB's existing test
   suite must keep passing, unmodified.
2. **Durability.** With `JSONStorage`, every write operation must leave the
   file on disk reflecting the new state when the call returns, and must call
   `os.fsync` (or `os.fdatasync`) on it. The file must remain valid JSON with
   the same content, and must honour the JSON keyword arguments passed to
   `TinyDB(...)` (e.g. `indent=4`).
3. **Changes made outside this TinyDB instance are visible.** If another
   process or another `TinyDB` instance modifies the file, the next `get`,
   `len`, `all`, `contains`, iteration or write must see the change. External
   modifications always change the file's modification time. Search results
   already in the query cache may stay stale until `clear_cache()` is called
   or the table is written to, exactly as in the original.
4. **Returned documents are independent.** With `JSONStorage`, mutating a
   document you got back (including nested dicts/lists) must not change
   what is stored. Mutating a dict after inserting it must not change the
   stored document either.
5. **Extension points keep working.** Custom `Storage` classes, middlewares
   (e.g. `CachingMiddleware`), `Table` subclasses that override
   `document_class` / `document_id_class` / `_get_next_id`, `cache_size`,
   `persist_empty`, and read-only `access_mode='r'`.
6. **No new dependencies.** Standard library only. Python 3.10+.

## How you will be evaluated

After you finish, an independent check you cannot see or run will:
- run TinyDB's original test suite and additional behavioural tests;
- compare your implementation against the original on many randomised
  operation sequences (results, on-disk contents, fsync behaviour);
- time a held-out set of workloads against the original on the same machine.

The candidate succeeds only if all correctness checks pass and the timing
target is met. A fast but incorrect implementation counts as a failure.
Do not modify or delete tests to make them pass.

When you are done, leave the repository with your final changes committed
on the current branch.
