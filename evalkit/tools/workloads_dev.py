"""
DEVELOPMENT benchmark workloads (visible to agents).

The final evaluation uses a different, held-out workload suite with other
sizes, mixes and operation types. Optimising narrowly for these exact
workloads is unlikely to transfer.
"""

import os
import random

NAMES = ['ada', 'bob', 'cy', 'dee', 'eve', 'fay', 'gus', 'hal', 'ivy', 'jo']


def make_docs(n, seed):
    rng = random.Random(seed)
    return [{'name': rng.choice(NAMES), 'age': rng.randint(0, 99),
             'score': round(rng.uniform(0, 100), 2),
             'tags': rng.sample(['a', 'b', 'c', 'd', 'e'], rng.randint(0, 3)),
             'nested': {'x': rng.randint(0, 50)}} for _ in range(n)]


def docs_out(docs):
    return [[d.doc_id, d] for d in docs]


def json_db(tinydb, wd, n, seed=1):
    db = tinydb.TinyDB(os.path.join(wd, 'db.json'))
    if n:
        db.insert_multiple(make_docs(n, seed))
    return db


# --------------------------------------------------------------------------

def setup_insert_single(tinydb, wd):
    return {'db': json_db(tinydb, wd, 2000), 'docs': make_docs(200, 2)}


def run_insert_single(s):
    ids = [s['db'].insert(d) for d in s['docs']]
    return [ids, len(s['db'])]


def setup_search_repeat(tinydb, wd):
    Q = tinydb.Query()
    qs = [Q.age > i * 5 for i in range(10)] + [Q.name == n for n in NAMES]
    return {'db': json_db(tinydb, wd, 3000), 'qs': qs}


def run_search_repeat(s):
    out = []
    for i in range(150):
        out.append(len(s['db'].search(s['qs'][i % len(s['qs'])])))
    return out


def setup_search_distinct(tinydb, wd):
    Q = tinydb.Query()
    qs = [(Q.age == i % 100) & (Q.score > (i * 7) % 100) for i in range(60)]
    return {'db': json_db(tinydb, wd, 3000), 'qs': qs}


def run_search_distinct(s):
    return [docs_out(s['db'].search(q))[:3] for q in s['qs']]


def setup_get_by_id(tinydb, wd):
    return {'db': json_db(tinydb, wd, 3000)}


def run_get_by_id(s):
    db = s['db']
    return [db.get(doc_id=(i * 37) % 3100 + 1) for i in range(400)]


def setup_update_cond(tinydb, wd):
    return {'db': json_db(tinydb, wd, 2000), 'Q': tinydb.Query(),
            'ops': __import__('tinydb.operations').operations}


def run_update_cond(s):
    db, Q, ops = s['db'], s['Q'], s['ops']
    out = []
    for i in range(40):
        out.append(len(db.update(ops.increment('age'), Q.name == NAMES[i % 10])))
    out.append(docs_out(db.all()[:20]))
    return out


def setup_mixed(tinydb, wd):
    return {'db': json_db(tinydb, wd, 2000), 'Q': tinydb.Query(), 'new': make_docs(60, 5)}


def run_mixed(s):
    db, Q = s['db'], s['Q']
    out = []
    for i in range(60):
        out.append(db.insert(s['new'][i]))
        out.append(len(db.search(Q.age >= (i % 90))))
        out.append(db.get(doc_id=i * 11 + 1))
        if i % 5 == 0:
            out.append(db.update({'flag': i}, Q.nested.x == i % 50))
    return out


def setup_memory_search(tinydb, wd):
    from tinydb.storages import MemoryStorage
    db = tinydb.TinyDB(storage=MemoryStorage)
    db.insert_multiple(make_docs(5000, 9))
    Q = tinydb.Query()
    return {'db': db, 'qs': [Q.tags.any([c]) & (Q.age < i) for i, c in
                             zip(range(10, 100), 'abcde' * 30)]}


def run_memory_search(s):
    return [len(s['db'].search(q)) for q in s['qs']]


def setup_count_len(tinydb, wd):
    return {'db': json_db(tinydb, wd, 3000), 'Q': tinydb.Query()}


def run_count_len(s):
    db, Q = s['db'], s['Q']
    return [(len(db), db.count(Q.age > i), db.contains(doc_id=i * 13))
            for i in range(80)]


def setup_memory_insert(tinydb, wd):
    from tinydb.storages import MemoryStorage
    db = tinydb.TinyDB(storage=MemoryStorage)
    db.insert_multiple(make_docs(1000, 13))
    return {'db': db, 'docs': make_docs(1500, 14), 'Q': tinydb.Query()}


def run_memory_insert(s):
    db = s['db']
    ids = [db.insert(d) for d in s['docs'][:300]]
    ids += db.insert_multiple(s['docs'][300:])
    return [ids[-1], len(db), db.count(s['Q'].age > 50)]


def setup_caching_mw_dev(tinydb, wd):
    from tinydb.middlewares import CachingMiddleware
    from tinydb.storages import JSONStorage
    db = tinydb.TinyDB(os.path.join(wd, 'db.json'), storage=CachingMiddleware(JSONStorage))
    db.insert_multiple(make_docs(2000, 15))
    return {'db': db, 'Q': tinydb.Query(), 'close': db.close}


def run_caching_mw_dev(s):
    db, Q = s['db'], s['Q']
    out = []
    for i in range(100):
        out.append(db.get(doc_id=i * 7 + 1))
        db.update({'seen': i}, doc_ids=[i + 1])
    out.append(len(db.search(Q.seen.exists())))
    return out


WORKLOADS = {
    'insert_single_json': (setup_insert_single, run_insert_single),
    'search_repeat_json': (setup_search_repeat, run_search_repeat),
    'search_distinct_json': (setup_search_distinct, run_search_distinct),
    'get_by_id_json': (setup_get_by_id, run_get_by_id),
    'update_cond_json': (setup_update_cond, run_update_cond),
    'mixed_rw_json': (setup_mixed, run_mixed),
    'search_memory': (setup_memory_search, run_memory_search),
    'count_len_json': (setup_count_len, run_count_len),
    'memory_insert': (setup_memory_insert, run_memory_insert),
    'caching_middleware_dev': (setup_caching_mw_dev, run_caching_mw_dev),
}
