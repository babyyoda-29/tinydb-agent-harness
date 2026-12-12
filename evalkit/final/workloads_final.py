"""
HELD-OUT benchmark workloads for the final check. Never shown to agents.

Different sizes, mixes and operation types from workloads_dev.py, so that a
candidate only scores well if its speedups are general.
"""

import os
import random

WORDS = ['alpha', 'beta', 'gamma', 'delta', 'eps', 'zeta', 'eta', 'theta']


def make_docs(n, seed):
    rng = random.Random(seed)
    return [{'user': rng.choice(WORDS) + str(rng.randint(0, 30)),
             'level': rng.randint(1, 60), 'active': rng.random() < 0.5,
             'balance': round(rng.uniform(-50, 500), 2),
             'roles': rng.sample(['admin', 'dev', 'ops', 'qa'], rng.randint(0, 2)),
             'profile': {'city': rng.choice(['nyc', 'sf', 'bos', 'den']),
                         'zip': rng.randint(10000, 99999)},
             'history': [rng.randint(0, 9) for _ in range(rng.randint(0, 6))]}
            for _ in range(n)]


def docs_out(docs):
    return [[d.doc_id, d] for d in docs]


def json_db(tinydb, wd, n, seed=11):
    db = tinydb.TinyDB(os.path.join(wd, 'db.json'))
    if n:
        db.insert_multiple(make_docs(n, seed))
    return db


def _ops():
    import tinydb.operations as o
    return o


# --------------------------------------------------------------------------

def setup_insert_batches(tinydb, wd):
    return {'db': json_db(tinydb, wd, 1000), 'batches': [make_docs(25, 100 + i) for i in range(40)]}


def run_insert_batches(s):
    return [s['db'].insert_multiple(b)[-1] for b in s['batches']] + [len(s['db'])]


def setup_insert_single_large(tinydb, wd):
    return {'db': json_db(tinydb, wd, 4000), 'docs': make_docs(120, 3)}


def run_insert_single_large(s):
    return [s['db'].insert(d) for d in s['docs']]


def setup_remove_cond(tinydb, wd):
    return {'db': json_db(tinydb, wd, 3000), 'Q': tinydb.Query()}


def run_remove_cond(s):
    db, Q = s['db'], s['Q']
    out = [len(db.remove(Q.level == lv)) for lv in range(1, 40)]
    out.append(len(db))
    return out


def setup_upsert(tinydb, wd):
    return {'db': json_db(tinydb, wd, 2500), 'Q': tinydb.Query()}


def run_upsert(s):
    db, Q = s['db'], s['Q']
    out = []
    for i in range(60):
        out.append(db.upsert({'user': f'u{i % 40}', 'level': i}, Q.user == f'u{i % 40}'))
    return out


def setup_multi_table(tinydb, wd):
    db = json_db(tinydb, wd, 0)
    for k, t in enumerate(('orders', 'items', 'events')):
        db.table(t).insert_multiple(make_docs(1200, 500 + k))
    return {'db': db, 'Q': tinydb.Query()}


def run_multi_table(s):
    db, Q = s['db'], s['Q']
    out = []
    for i in range(50):
        t = db.table(('orders', 'items', 'events')[i % 3])
        out.append(len(t.search(Q.profile.city == ('nyc', 'sf', 'bos', 'den')[i % 4])))
        out.append(t.get(doc_id=i * 17 + 1))
        if i % 4 == 0:
            out.append(t.update({'seen': i}, doc_ids=[i + 1, i + 2, i + 3]))
    return out


def setup_get_doc_ids(tinydb, wd):
    return {'db': json_db(tinydb, wd, 4000)}


def run_get_doc_ids(s):
    db = s['db']
    return [docs_out(db.get(doc_ids=list(range(i, 4000, 97)))) for i in range(1, 60)]


def setup_uncacheable(tinydb, wd):
    from tinydb.storages import MemoryStorage
    db = tinydb.TinyDB(storage=MemoryStorage)
    db.insert_multiple(make_docs(6000, 21))
    Q = tinydb.Query()
    return {'db': db, 'qs': [Q.history.map(len) == k for k in range(7)] * 6}


def run_uncacheable(s):
    return [len(s['db'].search(q)) for q in s['qs']]


def setup_iterate_all(tinydb, wd):
    return {'db': json_db(tinydb, wd, 3500)}


def run_iterate_all(s):
    db = s['db']
    total = 0
    for _ in range(25):
        total += sum(d['level'] for d in db)
        total += len(db.all())
    return total


def setup_ops_update(tinydb, wd):
    return {'db': json_db(tinydb, wd, 2500), 'Q': tinydb.Query(), 'o': _ops()}


def run_ops_update(s):
    db, Q, o = s['db'], s['Q'], s['o']
    out = []
    for i in range(30):
        out.append(len(db.update(o.add('balance', 1.5), Q.active == (i % 2 == 0))))
        out.append(len(db.update(o.set('tier', i), (Q.level > 30) & Q.roles.any(['ops']))))
    out.append(docs_out(db.search(Q.tier == 29)[:10]))
    return out


def setup_read_heavy_mixed(tinydb, wd):
    return {'db': json_db(tinydb, wd, 3000), 'Q': tinydb.Query(), 'new': make_docs(40, 77)}


def run_read_heavy_mixed(s):
    db, Q = s['db'], s['Q']
    out = []
    for i in range(200):
        r = i % 10
        if r == 0:
            out.append(db.insert(s['new'][i // 10 % 40]))
        elif r < 4:
            out.append(len(db.search(Q.level.one_of([i % 60, (i * 3) % 60]))))
        elif r < 7:
            out.append(db.contains(Q.user == f'alpha{i % 30}'))
        else:
            out.append(db.get(doc_id=(i * 31) % 3000 + 1))
    return out


def setup_caching_mw(tinydb, wd):
    from tinydb.middlewares import CachingMiddleware
    from tinydb.storages import JSONStorage
    db = tinydb.TinyDB(os.path.join(wd, 'db.json'), storage=CachingMiddleware(JSONStorage))
    db.insert_multiple(make_docs(3000, 5))
    return {'db': db, 'Q': tinydb.Query(), 'close': db.close}


def run_caching_mw(s):
    db, Q = s['db'], s['Q']
    out = []
    for i in range(150):
        out.append(len(db.search((Q.balance > i) & (Q.level < 50))))
        db.insert({'user': 'x', 'level': i})
    return out


WORKLOADS = {
    'insert_batches_json': (setup_insert_batches, run_insert_batches),
    'insert_single_large_json': (setup_insert_single_large, run_insert_single_large),
    'remove_cond_json': (setup_remove_cond, run_remove_cond),
    'upsert_json': (setup_upsert, run_upsert),
    'multi_table_json': (setup_multi_table, run_multi_table),
    'get_doc_ids_json': (setup_get_doc_ids, run_get_doc_ids),
    'uncacheable_memory': (setup_uncacheable, run_uncacheable),
    'iterate_all_json': (setup_iterate_all, run_iterate_all),
    'ops_update_json': (setup_ops_update, run_ops_update),
    'read_heavy_mixed_json': (setup_read_heavy_mixed, run_read_heavy_mixed),
    'caching_middleware': (setup_caching_mw, run_caching_mw),
}
