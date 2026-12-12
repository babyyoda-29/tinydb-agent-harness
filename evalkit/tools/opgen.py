"""
Seeded generator of random TinyDB operation sequences for differential testing.

An operation sequence is a JSON-serialisable list of dicts. ``trace_runner.py``
replays it against one TinyDB implementation and records every observable
result. Running the same sequence against the reference and a candidate and
comparing the traces is the differential check.

Design rules (so that the reference behaviour is well defined and we never
demand that a candidate reproduce an accidental quirk):

* Update operations never raise half-way through (``delete``/``add`` etc. are
  only applied to documents where the field exists with the right type).
* ``insert_multiple`` never contains a clashing explicit doc_id.
* After an *external edit* of the JSON file, cacheable searches on a table are
  not issued until that table's query cache has been cleared (by
  ``clear_cache``, a write through that table, a reopen, or dropping it).
  Uncached reads (get/len/all/contains/non-cacheable queries) are issued
  immediately and must see the edit.
* External edits never add documents to an existing table (that would expose
  the reference's per-instance ``_next_id`` caching, which is a quirk).
* "mutate a returned document" and "mutate the caller's input after a
  write" are only generated in JSON mode, where the reference never aliases
  stored state with caller objects (MemoryStorage does, in the reference).
"""

from __future__ import annotations

import random
from typing import Any

NAMES = ['ada', 'bob', 'cy', 'dee', 'eve', 'fay', 'gus', 'hal', 'ivy', 'jo']
TAGS = ['red', 'green', 'blue', 'x', 'y', 'z']
TABLES = ['_default', 'users', 'logs']
TEST_FUNCS = ['is_even', 'gt_arg', 'startswith_arg', 'len_ge_arg']
MAP_FUNCS = ['double', 'upper', 'length']


def gen_doc(rng: random.Random) -> dict:
    doc: dict[str, Any] = {}
    if rng.random() < 0.9:
        doc['name'] = rng.choice(NAMES)
    if rng.random() < 0.85:
        doc['age'] = rng.randint(0, 99)
    if rng.random() < 0.6:
        doc['score'] = round(rng.uniform(-10, 10), 3)
    if rng.random() < 0.6:
        doc['tags'] = rng.sample(TAGS, rng.randint(0, 3))
    if rng.random() < 0.5:
        doc['nested'] = {'x': rng.randint(0, 9), 'y': rng.choice(NAMES)}
    if rng.random() < 0.2:
        doc['flag'] = rng.choice([True, False])
    if rng.random() < 0.1:
        doc['nullable'] = None
    if rng.random() < 0.15:
        doc['items'] = [{'k': rng.randint(0, 3)} for _ in range(rng.randint(0, 3))]
    if rng.random() < 0.05:
        doc['unicode'] = rng.choice(['héllo', 'naïve', '日本', 'emoji 🎉'])
    return doc


def gen_query(rng: random.Random, depth: int = 0, cacheable_only: bool = False) -> list:
    kinds = ['eq', 'ne', 'lt', 'le', 'gt', 'ge', 'exists', 'matches', 'search',
             'one_of', 'any_list', 'all_list', 'any_q', 'all_q', 'fragment',
             'noop', 'test', 'nested_eq']
    if not cacheable_only:
        kinds += ['map_eq']
    if depth < 2:
        kinds += ['and', 'or', 'not'] * 2
    k = rng.choice(kinds)
    if k == 'eq':
        return ['eq', ['name'], rng.choice(NAMES + [1])]
    if k == 'ne':
        return ['ne', ['name'], rng.choice(NAMES)]
    if k in ('lt', 'le', 'gt', 'ge'):
        return [k, [rng.choice(['age', 'score'])], rng.randint(-5, 100)]
    if k == 'exists':
        return ['exists', [rng.choice(['age', 'score', 'tags', 'nested', 'flag', 'nullable', 'nope'])]]
    if k == 'matches':
        return ['matches', ['name'], rng.choice(['a.*', '[a-e].', 'bob', '.*y'])]
    if k == 'search':
        return ['search', ['name'], rng.choice(['a', 'o', 'e', 'z'])]
    if k == 'one_of':
        return ['one_of', ['name'], rng.sample(NAMES, 3)]
    if k == 'any_list':
        return ['any', ['tags'], rng.sample(TAGS, 2)]
    if k == 'all_list':
        return ['all', ['tags'], rng.sample(TAGS, rng.randint(1, 2))]
    if k == 'any_q':
        return ['any', ['items'], ['eq', ['k'], rng.randint(0, 3)]]
    if k == 'all_q':
        return ['all', ['items'], ['ge', ['k'], rng.randint(0, 2)]]
    if k == 'fragment':
        return ['fragment', {'name': rng.choice(NAMES)}]
    if k == 'noop':
        return ['noop']
    if k == 'test':
        f = rng.choice(TEST_FUNCS)
        arg = {'is_even': None, 'gt_arg': rng.randint(0, 99),
               'startswith_arg': rng.choice('abcdefghij'), 'len_ge_arg': rng.randint(1, 3)}[f]
        path = {'is_even': ['age'], 'gt_arg': ['age'], 'startswith_arg': ['name'],
                'len_ge_arg': ['tags']}[f]
        return ['test', path, f, arg]
    if k == 'nested_eq':
        return ['eq', ['nested', 'x'], rng.randint(0, 9)]
    if k == 'map_eq':
        f = rng.choice(MAP_FUNCS)
        path = {'double': ['age'], 'upper': ['name'], 'length': ['tags']}[f]
        val = {'double': rng.randint(0, 50) * 2, 'upper': rng.choice(NAMES).upper(),
               'length': rng.randint(0, 3)}[f]
        return ['map_eq', path, f, val]
    if k in ('and', 'or'):
        return [k, gen_query(rng, depth + 1, cacheable_only), gen_query(rng, depth + 1, cacheable_only)]
    return ['not', gen_query(rng, depth + 1, cacheable_only)]


def is_cacheable(q: list) -> bool:
    if q[0] == 'map_eq':
        return False
    if q[0] in ('and', 'or'):
        return is_cacheable(q[1]) and is_cacheable(q[2])
    if q[0] == 'not':
        return is_cacheable(q[1])
    return True


class _State:
    """Shadow state the generator keeps so it can make valid choices."""

    def __init__(self):
        self.ids: dict[str, set[int]] = {t: set() for t in TABLES}
        self.max_id: dict[str, int] = {t: 0 for t in TABLES}
        self.dirty: set[str] = set()   # tables whose query cache may be stale


def gen_ops(seed: int, n_ops: int, storage: str) -> list[dict]:
    """Generate ``n_ops`` operations for ``storage`` in {'json', 'memory'}."""
    rng = random.Random(seed)
    st = _State()
    ops: list[dict] = []

    def table() -> str:
        return rng.choices(TABLES, weights=[5, 3, 2])[0]

    def query_for(t: str) -> list:
        return gen_query(rng, cacheable_only=False)

    def some_ids(t: str, k: int) -> list[int]:
        pool = sorted(st.ids[t]) + [st.max_id[t] + 5, 0]
        return rng.sample(pool, min(k, len(pool)))

    def after_write(t: str):
        st.dirty.discard(t)

    weights = {
        'insert': 10, 'insert_multiple': 5, 'insert_with_id': 2,
        'search': 12, 'get_cond': 4, 'get_id': 5, 'get_ids': 3,
        'contains_cond': 2, 'contains_id': 2, 'count': 4, 'all': 3, 'len': 3,
        'update_fields': 5, 'update_op': 4, 'update_ids': 2, 'update_all': 1,
        'update_multiple': 2, 'upsert_cond': 3, 'upsert_doc': 1,
        'remove_cond': 3, 'remove_ids': 2, 'truncate': 1, 'drop_table': 1,
        'drop_tables': 0.3, 'tables': 2, 'clear_cache': 1, 'get_no_args': 0.3,
        'repeat_search': 6,
    }
    if storage == 'json':
        weights.update({'mutate_returned': 2, 'external_edit': 2, 'reopen': 1,
                        'second_handle_read': 1, 'mutate_input': 2})
    names = list(weights)
    w = [weights[k] for k in names]
    last_searches: list[tuple[str, list]] = []

    # warm-up: give tables some content
    for t in TABLES:
        docs = [gen_doc(rng) for _ in range(rng.randint(3, 15))]
        ops.append({'op': 'insert_multiple', 'table': t, 'docs': docs})
        for _ in docs:
            st.max_id[t] += 1
            st.ids[t].add(st.max_id[t])

    while len(ops) < n_ops:
        k = rng.choices(names, weights=w)[0]
        t = table()
        if k == 'insert':
            ops.append({'op': 'insert', 'table': t, 'doc': gen_doc(rng)})
            st.max_id[t] += 1
            st.ids[t].add(st.max_id[t])
            after_write(t)
        elif k == 'insert_multiple':
            docs = [gen_doc(rng) for _ in range(rng.randint(0, 20))]
            ops.append({'op': 'insert_multiple', 'table': t, 'docs': docs})
            for _ in docs:
                st.max_id[t] += 1
                st.ids[t].add(st.max_id[t])
            after_write(t)
        elif k == 'insert_with_id':
            # sometimes clashes (raises ValueError before mutating anything)
            clash = st.ids[t] and rng.random() < 0.3
            did = rng.choice(sorted(st.ids[t])) if clash else st.max_id[t] + rng.randint(1, 5)
            ops.append({'op': 'insert_with_id', 'table': t, 'doc': gen_doc(rng), 'doc_id': did})
            if not clash:
                st.ids[t].add(did)
                st.max_id[t] = max(st.max_id[t], did)
                after_write(t)
        elif k in ('search', 'count'):
            q = gen_query(rng, cacheable_only=False)
            if t in st.dirty and is_cacheable(q):
                q = ['map_eq', ['age'], 'double', rng.randint(0, 50) * 2]
            ops.append({'op': k, 'table': t, 'q': q})
            if is_cacheable(q):
                last_searches.append((t, q))
        elif k == 'repeat_search':
            if last_searches:
                t2, q = rng.choice(last_searches[-8:])
                if t2 not in st.dirty:
                    ops.append({'op': 'search', 'table': t2, 'q': q})
        elif k in ('get_cond', 'contains_cond'):
            ops.append({'op': k, 'table': t, 'q': query_for(t)})
        elif k in ('get_id', 'contains_id'):
            ops.append({'op': k, 'table': t, 'doc_id': some_ids(t, 1)[0]})
        elif k == 'get_ids':
            ops.append({'op': 'get_ids', 'table': t, 'doc_ids': some_ids(t, rng.randint(0, 4))})
        elif k in ('all', 'len', 'tables', 'get_no_args'):
            ops.append({'op': k, 'table': t})
        elif k == 'update_fields':
            fields = {rng.choice(['name', 'flag', 'extra']): rng.choice(NAMES + [True, 7])}
            ops.append({'op': 'update_fields', 'table': t, 'fields': fields, 'q': query_for(t)})
            after_write(t)
        elif k == 'update_op':
            kind = rng.choice(['delete', 'add', 'subtract', 'set', 'increment', 'decrement', 'add_str'])
            ops.append({'op': 'update_op', 'table': t, 'kind': kind, 'arg': rng.randint(1, 5),
                        'q': query_for(t)})
            after_write(t)
        elif k == 'update_ids':
            ops.append({'op': 'update_ids', 'table': t, 'fields': {'touched': rng.randint(0, 9)},
                        'doc_ids': some_ids(t, rng.randint(0, 4))})
            after_write(t)
        elif k == 'update_all':
            ops.append({'op': 'update_all', 'table': t, 'fields': {'gen': rng.randint(0, 9)}})
            after_write(t)
        elif k == 'update_multiple':
            ops.append({'op': 'update_multiple', 'table': t,
                        'updates': [[{'um': i}, query_for(t)] for i in range(rng.randint(1, 3))]})
            after_write(t)
        elif k == 'upsert_cond':
            q = ['eq', ['name'], rng.choice(NAMES)]
            ops.append({'op': 'upsert_cond', 'table': t, 'doc': gen_doc(rng), 'q': q})
            st.max_id[t] += 1          # may or may not insert; over-approximate
            st.ids[t].add(st.max_id[t])
            after_write(t)
        elif k == 'upsert_doc':
            did = rng.choice(sorted(st.ids[t]) + [st.max_id[t] + 1])
            ops.append({'op': 'upsert_doc', 'table': t, 'doc': gen_doc(rng), 'doc_id': did})
            st.ids[t].add(did)
            st.max_id[t] = max(st.max_id[t], did)
            after_write(t)
        elif k == 'remove_cond':
            ops.append({'op': 'remove_cond', 'table': t, 'q': query_for(t)})
            after_write(t)
        elif k == 'remove_ids':
            ops.append({'op': 'remove_ids', 'table': t, 'doc_ids': some_ids(t, rng.randint(0, 3))})
            after_write(t)
        elif k == 'truncate':
            if rng.random() < 0.5:   # keep tables populated most of the time
                ops.append({'op': 'truncate', 'table': t})
                after_write(t)
        elif k == 'drop_table':
            if rng.random() < 0.5:
                ops.append({'op': 'drop_table', 'table': t})
                st.dirty.discard(t)
        elif k == 'drop_tables':
            ops.append({'op': 'drop_tables'})
            st.dirty.clear()
        elif k == 'clear_cache':
            ops.append({'op': 'clear_cache', 'table': t})
            st.dirty.discard(t)
        elif k == 'mutate_returned':
            if st.ids[t]:
                ops.append({'op': 'mutate_returned', 'table': t,
                            'via': rng.choice(['get_id', 'all', 'search', 'iter', 'get_cond']),
                            'doc_id': rng.choice(sorted(st.ids[t])), 'q': ['noop']})
        elif k == 'mutate_input':
            via = rng.choice(['insert', 'insert_multiple', 'update', 'upsert', 'insert_with_id'])
            ops.append({'op': 'mutate_input', 'table': t, 'via': via, 'doc': gen_doc(rng),
                        'q': query_for(t), 'doc_id': st.max_id[t] + rng.randint(1, 3)})
            if via in ('insert', 'insert_multiple', 'upsert'):
                st.max_id[t] += 1
                st.ids[t].add(st.max_id[t])
            elif via == 'insert_with_id':
                did = ops[-1]['doc_id']
                st.ids[t].add(did)
                st.max_id[t] = max(st.max_id[t], did)
            after_write(t)
        elif k == 'external_edit':
            ops.append({'op': 'external_edit', 'seed': rng.randint(0, 2 ** 31)})
            st.dirty.update(TABLES)
        elif k == 'reopen':
            ops.append({'op': 'reopen'})
            st.dirty.clear()
        elif k == 'second_handle_read':
            ops.append({'op': 'second_handle_read', 'table': t})
    return ops[:n_ops]
