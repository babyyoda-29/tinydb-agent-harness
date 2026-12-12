"""
Replay an operation sequence (from opgen.py) against ONE TinyDB implementation
and write a JSON trace of every observable outcome.

Run as a subprocess so that the reference and the candidate are imported in
separate interpreters (both packages are called ``tinydb``):

    python trace_runner.py --repo PATH --ops ops.json --storage json \
        --workdir DIR --out trace.json

The trace records, per operation: the normalised return value or the
exception type, the parsed on-disk JSON after every operation (JSON mode), and
how many times os.fsync/os.fdatasync were called during the operation.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time


def _load_tinydb(repo: str):
    repo = os.path.abspath(repo)
    sys.path.insert(0, repo)
    import tinydb  # noqa: E402
    if not os.path.abspath(tinydb.__file__).startswith(repo + os.sep):
        raise SystemExit(f'imported tinydb from {tinydb.__file__}, expected under {repo}')
    return tinydb


# ---- deterministic helper functions referenced by name from op sequences ----

def is_even(v):
    return isinstance(v, int) and v % 2 == 0


def gt_arg(v, a):
    return isinstance(v, (int, float)) and v > a


def startswith_arg(v, a):
    return isinstance(v, str) and v.startswith(a)


def len_ge_arg(v, a):
    return isinstance(v, list) and len(v) >= a


def is_type(v, name):
    if name == 'int':
        return isinstance(v, int) and not isinstance(v, bool)
    if name == 'str':
        return isinstance(v, str)
    return False


TEST_FUNCS = {'is_even': is_even, 'gt_arg': gt_arg, 'startswith_arg': startswith_arg,
              'len_ge_arg': len_ge_arg}


def double(v):
    return v * 2 if isinstance(v, int) else None


def upper(v):
    return v.upper() if isinstance(v, str) else None


def length(v):
    return len(v) if isinstance(v, list) else None


MAP_FUNCS = {'double': double, 'upper': upper, 'length': length}


def _always_true(_v):
    return True


# ---------------------------------------------------------------------------

def build_query(Query, spec):
    k = spec[0]

    def path(p):
        q = Query()
        for part in p:
            q = q[part]
        return q

    if k in ('eq', 'ne', 'lt', 'le', 'gt', 'ge'):
        q = path(spec[1])
        return {'eq': q.__eq__, 'ne': q.__ne__, 'lt': q.__lt__, 'le': q.__le__,
                'gt': q.__gt__, 'ge': q.__ge__}[k](spec[2])
    if k == 'exists':
        return path(spec[1]).exists()
    if k == 'matches':
        return path(spec[1]).matches(spec[2])
    if k == 'search':
        return path(spec[1]).search(spec[2])
    if k == 'one_of':
        return path(spec[1]).one_of(spec[2])
    if k in ('any', 'all'):
        arg = spec[2]
        if arg and isinstance(arg[0], str) and arg[0] in ('eq', 'ge', 'lt', 'gt', 'le', 'ne'):
            arg = build_query(Query, arg)
        return getattr(path(spec[1]), k)(arg)
    if k == 'fragment':
        return Query().fragment(spec[1])
    if k == 'noop':
        return Query().noop()
    if k == 'test':
        f = TEST_FUNCS[spec[2]]
        return path(spec[1]).test(f) if spec[3] is None else path(spec[1]).test(f, spec[3])
    if k == 'map_eq':
        q = Query()
        for part in spec[1]:
            q = q[part]
        return q.map(MAP_FUNCS[spec[2]]) == spec[3]
    if k == 'and':
        return build_query(Query, spec[1]) & build_query(Query, spec[2])
    if k == 'or':
        return build_query(Query, spec[1]) | build_query(Query, spec[2])
    if k == 'not':
        return ~build_query(Query, spec[1])
    raise ValueError(spec)


def norm_doc(d):
    if d is None:
        return None
    return {'id': getattr(d, 'doc_id', None), 'doc': json.loads(json.dumps(dict(d), sort_keys=True))}


def norm_docs(ds):
    return [norm_doc(d) for d in ds]


class FsyncCounter:
    def __init__(self):
        self.n = 0
        self._fsync = os.fsync
        self._fdatasync = getattr(os, 'fdatasync', None)

        def fsync(fd):
            self.n += 1
            return self._fsync(fd)
        os.fsync = fsync
        if self._fdatasync is not None:
            def fdatasync(fd):
                self.n += 1
                return self._fdatasync(fd)
            os.fdatasync = fdatasync


def external_edit(path: str, seed: int):
    """Edit the DB file the way another process would, then bump mtime."""
    rng = random.Random(seed)
    st = os.stat(path)
    with open(path, encoding='utf-8') as f:
        text = f.read()
    data = json.loads(text) if text.strip() else {}
    tables = [t for t in data if data[t]]
    action = rng.choice(['modify', 'delete', 'new_table', 'modify', 'delete'])
    if action == 'modify' and tables:
        t = rng.choice(tables)
        did = rng.choice(list(data[t]))
        data[t][did]['name'] = rng.choice(['EXT', 'ada', 'zed'])
        data[t][did]['age'] = rng.randint(0, 99)
    elif action == 'delete' and tables:
        t = rng.choice(tables)
        del data[t][rng.choice(list(data[t]))]
    else:
        data['ext_' + str(rng.randint(0, 3))] = {'1': {'name': 'ext', 'age': 1}}
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f)
    # Guarantee the modification is visible through mtime (as any real
    # editor/process would produce) even on coarse-grained filesystems.
    new_ns = max(time.time_ns(), st.st_mtime_ns + 10_000_000)
    os.utime(path, ns=(new_ns, new_ns))


def run(tinydb, ops, storage, workdir):
    from tinydb import TinyDB, Query
    from tinydb.storages import MemoryStorage, JSONStorage
    from tinydb.table import Document
    from tinydb import operations as O

    path = os.path.join(workdir, 'db.json')
    if os.path.exists(path):
        os.remove(path)

    def open_db():
        if storage == 'json':
            return TinyDB(path, storage=JSONStorage)
        return TinyDB(storage=MemoryStorage)

    counter = FsyncCounter()
    db = open_db()
    match_all_uncached = Query().map(_always_true) == True  # noqa: E712
    trace = []

    def tbl(op):
        return db.table(op['table'])

    for i, op in enumerate(ops):
        kind = op['op']
        counter.n = 0
        try:
            if kind == 'insert':
                r = tbl(op).insert(op['doc'])
            elif kind == 'insert_multiple':
                r = tbl(op).insert_multiple(op['docs'])
            elif kind == 'insert_with_id':
                r = tbl(op).insert(Document(op['doc'], doc_id=op['doc_id']))
            elif kind == 'search':
                r = norm_docs(tbl(op).search(build_query(Query, op['q'])))
            elif kind == 'count':
                r = tbl(op).count(build_query(Query, op['q']))
            elif kind == 'get_cond':
                r = norm_doc(tbl(op).get(build_query(Query, op['q'])))
            elif kind == 'get_id':
                r = norm_doc(tbl(op).get(doc_id=op['doc_id']))
            elif kind == 'get_ids':
                r = norm_docs(tbl(op).get(doc_ids=op['doc_ids']))
            elif kind == 'contains_cond':
                r = tbl(op).contains(build_query(Query, op['q']))
            elif kind == 'contains_id':
                r = tbl(op).contains(doc_id=op['doc_id'])
            elif kind == 'all':
                r = norm_docs(tbl(op).all())
            elif kind == 'len':
                r = len(tbl(op))
            elif kind == 'tables':
                r = sorted(db.tables())
            elif kind == 'get_no_args':
                r = tbl(op).get()
            elif kind == 'update_fields':
                r = tbl(op).update(op['fields'], build_query(Query, op['q']))
            elif kind == 'update_op':
                k, a = op['kind'], op['arg']
                guard_field, guard_type, fn = {
                    'delete': ('score', None, O.delete('score')),
                    'add': ('age', 'int', O.add('age', a)),
                    'subtract': ('age', 'int', O.subtract('age', a)),
                    'set': ('age', None, O.set('age', a)),
                    'increment': ('age', 'int', O.increment('age')),
                    'decrement': ('age', 'int', O.decrement('age')),
                    'add_str': ('name', 'str', O.add('name', '!')),
                }[k]
                guard = Query()[guard_field].exists()
                if guard_type:
                    guard = guard & Query()[guard_field].test(is_type, guard_type)
                r = tbl(op).update(fn, build_query(Query, op['q']) & guard)
            elif kind == 'update_ids':
                r = tbl(op).update(op['fields'], doc_ids=op['doc_ids'])
            elif kind == 'update_all':
                r = tbl(op).update(op['fields'])
            elif kind == 'update_multiple':
                r = tbl(op).update_multiple([(f, build_query(Query, q)) for f, q in op['updates']])
            elif kind == 'upsert_cond':
                r = tbl(op).upsert(op['doc'], build_query(Query, op['q']))
            elif kind == 'upsert_doc':
                r = tbl(op).upsert(Document(op['doc'], doc_id=op['doc_id']))
            elif kind == 'remove_cond':
                r = tbl(op).remove(build_query(Query, op['q']))
            elif kind == 'remove_ids':
                r = tbl(op).remove(doc_ids=op['doc_ids'])
            elif kind == 'truncate':
                r = tbl(op).truncate()
            elif kind == 'drop_table':
                r = db.drop_table(op['table'])
            elif kind == 'drop_tables':
                r = db.drop_tables()
            elif kind == 'clear_cache':
                r = tbl(op).clear_cache()
            elif kind == 'mutate_returned':
                t = tbl(op)
                via = op['via']
                if via == 'get_id':
                    docs = [t.get(doc_id=op['doc_id'])]
                elif via == 'all':
                    docs = t.all()
                elif via == 'iter':
                    docs = list(iter(t))
                elif via == 'search':
                    docs = t.search(match_all_uncached)
                else:
                    docs = [t.get(match_all_uncached)]
                for d in docs:
                    if d is None:
                        continue
                    d['name'] = 'MUTATED'
                    if isinstance(d.get('nested'), dict):
                        d['nested']['x'] = -1
                    if isinstance(d.get('tags'), list):
                        d['tags'].append('MUTATED')
                r = norm_docs(t.search(match_all_uncached))
            elif kind == 'mutate_input':
                # write a caller-owned object, then mutate it (nested too);
                # stored state must not change
                t = tbl(op)
                doc = dict(op['doc'])
                doc['nested'] = {'x': 1, 'deep': {'v': [1, 2]}}
                doc['tags'] = ['in']
                via = op['via']
                if via == 'insert':
                    ids = [t.insert(doc)]
                elif via == 'insert_multiple':
                    ids = t.insert_multiple([doc])
                elif via == 'insert_with_id':
                    ids = [t.insert(Document(doc, doc_id=op['doc_id']))]
                elif via == 'upsert':
                    ids = t.upsert(doc, Query().name == '__never__')
                else:
                    ids = t.update({'nested': doc['nested'], 'tags': doc['tags']},
                                   build_query(Query, op['q']))
                doc['name'] = 'MUTATED'
                doc['nested']['x'] = -1
                doc['nested']['deep']['v'].append(99)
                doc['tags'].append('MUTATED')
                r = [ids, norm_docs(t.get(doc_ids=list(ids)))]
            elif kind == 'external_edit':
                external_edit(path, op['seed'])
                r = None
            elif kind == 'reopen':
                db.close()
                db = open_db()
                r = None
            elif kind == 'second_handle_read':
                other = TinyDB(path, storage=JSONStorage, access_mode='r')
                try:
                    r = norm_docs(other.table(op['table']).all())
                finally:
                    other.close()
            else:
                raise SystemExit(f'unknown op {kind}')
            entry = {'i': i, 'op': kind, 'result': r}
        except SystemExit:
            raise
        except Exception as e:  # recorded, compared by type
            entry = {'i': i, 'op': kind, 'exc': type(e).__name__}
        entry['fsyncs'] = counter.n
        if storage == 'json':
            with open(path, encoding='utf-8') as f:
                text = f.read()
            entry['disk'] = json.loads(text) if text.strip() else None
        trace.append(entry)
    db.close()
    return trace


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--repo', required=True)
    ap.add_argument('--ops', required=True)
    ap.add_argument('--storage', choices=['json', 'memory'], required=True)
    ap.add_argument('--workdir', required=True)
    ap.add_argument('--out', required=True)
    a = ap.parse_args()
    tinydb = _load_tinydb(a.repo)
    with open(a.ops) as f:
        ops = json.load(f)
    trace = run(tinydb, ops, a.storage, a.workdir)
    with open(a.out, 'w') as f:
        json.dump(trace, f)


if __name__ == '__main__':
    main()
