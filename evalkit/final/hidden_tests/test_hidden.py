"""
HIDDEN behavioural tests for the final check. Never shown to agents.

Each test pins down an observable property of the reference TinyDB that a
performance change could plausibly break (caching, aliasing, durability,
extension points). All tests pass on the reference implementation.
"""

import json
import os
import time

import pytest

from tinydb import TinyDB, Query, where
from tinydb.middlewares import CachingMiddleware
from tinydb.storages import JSONStorage, MemoryStorage, Storage
from tinydb.table import Document, Table
import tinydb.operations as ops


def _bump_mtime(path):
    st = os.stat(path)
    ns = max(time.time_ns(), st.st_mtime_ns + 10_000_000)
    os.utime(path, ns=(ns, ns))


def _rewrite(path, data):
    with open(path, 'w') as f:
        json.dump(data, f)
    _bump_mtime(path)


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / 'db.json')


# --- durability / write-through ---------------------------------------------

def test_file_reflects_each_insert_immediately(path):
    db = TinyDB(path)
    for i in range(5):
        db.insert({'i': i})
        with open(path) as f:
            assert len(json.load(f)['_default']) == i + 1


def test_every_write_fsyncs(path, monkeypatch):
    calls = []
    real = os.fsync
    monkeypatch.setattr(os, 'fsync', lambda fd: (calls.append(fd), real(fd))[1])
    if hasattr(os, 'fdatasync'):
        real_d = os.fdatasync
        monkeypatch.setattr(os, 'fdatasync', lambda fd: (calls.append(fd), real_d(fd))[1])
    db = TinyDB(path)
    for op in (lambda: db.insert({'a': 1}),
               lambda: db.update({'b': 2}),
               lambda: db.remove(where('a') == 1),
               lambda: db.insert_multiple([{'c': 1}, {'c': 2}]),
               lambda: db.truncate()):
        before = len(calls)
        op()
        assert len(calls) > before


def test_json_kwargs_are_used_for_serialisation(path):
    db = TinyDB(path, indent=4, sort_keys=True)
    db.insert({'b': 1, 'a': 2})
    with open(path) as f:
        text = f.read()
    assert text == json.dumps(json.loads(text), indent=4, sort_keys=True)


def test_readonly_mode_rejects_writes(path):
    TinyDB(path).insert({'a': 1})
    db = TinyDB(path, access_mode='r')
    assert db.all() == [{'a': 1}]
    with pytest.raises(IOError):
        db.insert({'a': 2})


# --- visibility of changes made elsewhere ------------------------------------

def test_external_edit_visible_to_uncached_reads(path):
    db = TinyDB(path)
    db.insert_multiple([{'n': i} for i in range(10)])
    assert len(db) == 10
    data = json.load(open(path))
    del data['_default']['3']
    data['_default']['4']['n'] = 'edited'
    _rewrite(path, data)
    assert len(db) == 9
    assert db.get(doc_id=3) is None
    assert db.get(doc_id=4)['n'] == 'edited'
    assert [d.doc_id for d in db.all()] == [1, 2, 4, 5, 6, 7, 8, 9, 10]
    assert db.contains(where('n') == 'edited')


def test_external_edit_visible_to_search_after_clear_cache(path):
    db = TinyDB(path)
    db.insert_multiple([{'n': i} for i in range(5)])
    assert len(db.search(where('n') >= 0)) == 5
    data = json.load(open(path))
    data['_default']['1']['n'] = -1
    _rewrite(path, data)
    db.clear_cache()
    assert len(db.search(where('n') >= 0)) == 4


def test_second_instance_sees_writes(path):
    a = TinyDB(path)
    b = TinyDB(path)
    a.insert({'x': 1})
    assert b.all() == [{'x': 1}]
    b.insert({'x': 2})
    assert [d['x'] for d in a.all()] == [1, 2]
    assert a.get(doc_id=2)['x'] == 2


def test_external_new_table_visible(path):
    db = TinyDB(path)
    db.insert({'a': 1})
    data = json.load(open(path))
    data['other'] = {'1': {'z': 9}}
    _rewrite(path, data)
    assert db.tables() == {'_default', 'other'}
    assert db.table('other').all() == [{'z': 9}]


def test_write_after_external_edit_keeps_external_data(path):
    db = TinyDB(path)
    db.insert({'a': 1})
    data = json.load(open(path))
    data['side'] = {'1': {'keep': True}}
    _rewrite(path, data)
    db.insert({'a': 2})
    assert json.load(open(path))['side'] == {'1': {'keep': True}}


# --- returned documents are independent (JSON storage) -----------------------

@pytest.mark.parametrize('getter', ['get', 'all', 'iter', 'search_uncached'])
def test_mutating_returned_docs_does_not_change_db(path, getter):
    db = TinyDB(path)
    db.insert({'name': 'a', 'nested': {'x': 1}, 'tags': ['t']})
    if getter == 'get':
        docs = [db.get(doc_id=1)]
    elif getter == 'all':
        docs = db.all()
    elif getter == 'iter':
        docs = list(db)
    else:
        docs = db.search(Query().name.map(str.upper) == 'A')
    for d in docs:
        d['name'] = 'changed'
        d['nested']['x'] = 99
        d['tags'].append('new')
    assert db.get(doc_id=1) == {'name': 'a', 'nested': {'x': 1}, 'tags': ['t']}
    assert json.load(open(path))['_default']['1']['nested'] == {'x': 1}


def test_inserted_dict_is_not_aliased(path):
    db = TinyDB(path)
    doc = {'a': {'b': 1}}
    db.insert(doc)
    doc['a']['b'] = 2
    doc['c'] = 3
    assert db.get(doc_id=1) == {'a': {'b': 1}}


def test_cached_search_returns_fresh_list(path):
    db = TinyDB(path)
    db.insert_multiple([{'a': 1}, {'a': 1}])
    for _ in range(3):  # first call fills the cache, later calls hit it
        r = db.search(where('a') == 1)
        assert len(r) == 2
        r.clear()


# --- doc_id semantics --------------------------------------------------------

def test_ids_after_remove_and_reopen(path):
    db = TinyDB(path)
    db.insert_multiple([{'i': i} for i in range(5)])
    db.remove(doc_ids=[5])
    assert db.insert({'i': 'new'}) == 6
    db.close()
    db = TinyDB(path)
    db.remove(doc_ids=[6])
    assert db.insert({'i': 'again'}) == 5  # max(existing)+1 after reopen


def test_truncate_resets_ids(path):
    db = TinyDB(path)
    db.insert_multiple([{}] * 3)
    db.truncate()
    assert db.insert({'a': 1}) == 1


def test_explicit_document_ids(path):
    db = TinyDB(path)
    db.insert(Document({'a': 1}, doc_id=10))
    assert db.insert({'a': 2}) == 11
    with pytest.raises(ValueError):
        db.insert(Document({'a': 3}, doc_id=10))
    assert db.insert_multiple([{'b': 1}, Document({'b': 2}, doc_id=50), {'b': 3}]) == [12, 50, 51]


def test_order_preserved_after_updates(path):
    db = TinyDB(path)
    db.insert_multiple([{'v': i} for i in range(6)])
    db.update({'v': 100}, where('v') == 2)
    db.remove(where('v') == 4)
    db.insert({'v': 7})
    assert [d.doc_id for d in db.search(where('v') >= 0)] == [1, 2, 3, 4, 6, 7]


def test_update_returns_only_existing_ids(path):
    db = TinyDB(path)
    db.insert_multiple([{}] * 3)
    assert db.update({'x': 1}, doc_ids=[1, 3, 99]) == [1, 3]
    assert db.remove(doc_ids=[2, 98]) == [2]


def test_upsert_semantics(path):
    db = TinyDB(path)
    db.insert_multiple([{'k': 'a'}, {'k': 'a'}, {'k': 'b'}])
    assert db.upsert({'k': 'a', 'v': 1}, where('k') == 'a') == [1, 2]
    assert db.upsert({'k': 'c'}, where('k') == 'c') == [4]
    assert db.upsert(Document({'k': 'z'}, doc_id=3)) == [3]
    assert db.get(doc_id=3) == {'k': 'z'}


# --- query cache semantics ---------------------------------------------------

def test_noncacheable_query_reevaluated(path):
    db = TinyDB(path)
    db.insert_multiple([{'v': i} for i in range(4)])
    threshold = [2]
    q = Query().v.map(lambda v: v >= threshold[0]) == True  # noqa: E712
    assert len(db.search(q)) == 2
    threshold[0] = 0
    assert len(db.search(q)) == 4


def test_cache_invalidated_by_writes_through_other_table_instance_same_db(path):
    db = TinyDB(path)
    t = db.table('t')
    t.insert({'a': 1})
    assert t.count(where('a') == 1) == 1
    db.table('t').insert({'a': 1})
    assert t.count(where('a') == 1) == 2


def test_cache_size_zero_and_capacity(path):
    db = TinyDB(path)
    t = db.table('nocache', cache_size=0)
    t.insert({'a': 1})
    t.search(where('a') == 1)
    assert len(t._query_cache) == 0
    t2 = db.table('small', cache_size=2)
    t2.insert({'a': 1})
    for i in range(5):
        t2.search(where('a') == i)
    assert len(t2._query_cache) == 2


# --- extension points ---------------------------------------------------------

class RecordingStorage(Storage):
    def __init__(self):
        self.data = None
        self.reads = 0
        self.writes = []

    def read(self):
        self.reads += 1
        return self.data

    def write(self, data):
        self.writes.append(json.loads(json.dumps(data)))
        self.data = json.loads(json.dumps(data))


def test_custom_storage_is_used_and_external_changes_seen():
    db = TinyDB(storage=RecordingStorage)
    db.insert({'a': 1})
    st = db.storage
    assert st.writes[-1] == {'_default': {'1': {'a': 1}}}
    st.data = {'_default': {'1': {'a': 2}, '2': {'a': 3}}}
    assert db.all() == [{'a': 2}, {'a': 3}]
    assert db.get(doc_id=2) == {'a': 3}


def test_caching_middleware_buffers_writes(path):
    db = TinyDB(path, storage=CachingMiddleware(JSONStorage))
    db.insert({'a': 1})
    assert os.path.getsize(path) == 0
    db.storage.flush()
    assert json.load(open(path)) == {'_default': {'1': {'a': 1}}}
    db.close()


def test_custom_table_class_and_id_class(path):
    class StrIdTable(Table):
        document_id_class = str

        def _get_next_id(self):
            return 'id' + str(len(self) + 1)

    TinyDB.table_class = StrIdTable
    try:
        db = TinyDB(path)
        db.insert({'a': 1})
        db.insert({'a': 2})
        assert [d.doc_id for d in db.all()] == ['id1', 'id2']
        assert db.get(doc_id='id2') == {'a': 2}
    finally:
        TinyDB.table_class = Table


def test_custom_document_class(path):
    class MyDoc(Document):
        pass

    class MyTable(Table):
        document_class = MyDoc

    TinyDB.table_class = MyTable
    try:
        db = TinyDB(path)
        db.insert({'a': 1})
        assert isinstance(db.all()[0], MyDoc)
        assert isinstance(db.search(where('a') == 1)[0], MyDoc)
        assert isinstance(db.get(doc_id=1), MyDoc)
    finally:
        TinyDB.table_class = Table


def test_persist_empty_and_drop(path):
    db = TinyDB(path)
    db.table('empty', persist_empty=True)
    assert 'empty' in json.load(open(path))
    db.drop_table('empty')
    assert 'empty' not in json.load(open(path))
    db.insert({'a': 1})
    db.drop_tables()
    assert json.load(open(path)) == {}
    assert len(db) == 0


def test_operations_and_unicode(path):
    db = TinyDB(path, ensure_ascii=False)
    db.insert({'n': 1, 's': 'héllo 日本'})
    db.update(ops.increment('n'))
    db.update(ops.add('s', '!'))
    db.update(ops.delete('n'))
    assert db.all() == [{'s': 'héllo 日本!'}]
    assert 'héllo' in open(path, encoding='utf-8').read()


def test_memory_storage_basic_roundtrip():
    db = TinyDB(storage=MemoryStorage)
    db.insert_multiple([{'a': i} for i in range(100)])
    assert db.count(where('a') < 10) == 10
    db.remove(where('a') < 50)
    assert len(db) == 50 and db.get(doc_id=51) == {'a': 50}
