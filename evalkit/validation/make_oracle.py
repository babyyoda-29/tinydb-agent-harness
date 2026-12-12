"""
Build a simple, hand-written "oracle" optimisation of TinyDB to show the
objective is feasible and that the final check does not reject a correct
optimisation. NEVER shown to agents.

    python make_oracle.py OUT_DIR      ->  OUT_DIR/oracle/tinydb

Idea (deliberately simple, not optimal):
  * JSONStorage keeps the parsed file, validated by fstat (mtime_ns, size,
    inode) of its own handle, and refreshes it from the serialised text it
    just wrote (json.loads), so the cache mirrors exactly what a re-read
    would return.
  * Table reads go through that shared cache and deep-copy only the
    documents they hand to the caller.
  * Any exception during an update invalidates the cache.
Writes still serialise the whole file and fsync, so write-heavy workloads
gain little; read paths gain a lot.
"""

import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REF = os.path.normpath(os.path.join(HERE, '..', '..', 'original', 'tinydb'))

STORAGE_PATCHES = [
    ('        # Open the file for reading/writing\n'
     '        self._handle = open(path, mode=self._mode, encoding=encoding)\n',
     '        # Open the file for reading/writing\n'
     '        self._handle = open(path, mode=self._mode, encoding=encoding)\n'
     '        self._data = None\n'
     '        self._sig = None\n'
     '\n'
     '    def _stat_sig(self):\n'
     '        st = os.fstat(self._handle.fileno())\n'
     '        return (st.st_mtime_ns, st.st_size, st.st_ino)\n'
     '\n'
     '    def _read_shared(self):\n'
     '        sig = self._stat_sig()\n'
     '        if self._sig is not None and self._sig == sig:\n'
     '            return self._data\n'
     '        data = self.read()\n'
     '        self._data, self._sig = data, sig\n'
     '        return data\n'),
    ('        # Move the cursor to the beginning of the file just in case\n'
     '        self._handle.seek(0)\n',
     '        self._sig = None\n'
     '        # Move the cursor to the beginning of the file just in case\n'
     '        self._handle.seek(0)\n'),
    ('        self._handle.truncate()\n',
     '        self._handle.truncate()\n'
     '        self._data = json.loads(serialized)\n'
     '        self._sig = self._stat_sig()\n'),
]

TABLE_PATCHES = [
    ('from .storages import Storage\n',
     'from .storages import Storage, JSONStorage\n\n\n'
     'def _copy(o):\n'
     '    t = type(o)\n'
     '    if t is dict:\n'
     '        return {k: (v if type(v) not in (dict, list) else _copy(v)) for k, v in o.items()}\n'
     '    if t is list:\n'
     '        return [(v if type(v) not in (dict, list) else _copy(v)) for v in o]\n'
     '    return o\n\n\n'
     'def _ident(o):\n'
     '    return o\n'),
    ('        self._storage = storage\n',
     '        self._storage = storage\n'
     '        self._shared = isinstance(storage, JSONStorage)\n'
     '        self._wrap = _copy if self._shared else _ident\n'),
    ('            self.document_class(doc, self.document_id_class(doc_id))\n'
     '            for doc_id, doc in self._read_table().items()\n'
     '            if cond(doc)\n',
     '            self.document_class(self._wrap(doc), self.document_id_class(doc_id))\n'
     '            for doc_id, doc in self._read_table().items()\n'
     '            if cond(doc)\n'),
    ('            return self.document_class(raw_doc, doc_id)\n',
     '            return self.document_class(self._wrap(raw_doc), doc_id)\n'),
    ('                self.document_class(doc, self.document_id_class(doc_id))\n'
     '                for doc_id, doc in table.items()\n',
     '                self.document_class(self._wrap(doc), self.document_id_class(doc_id))\n'
     '                for doc_id, doc in table.items()\n'),
    ('                    return self.document_class(\n                        doc,\n',
     '                    return self.document_class(\n                        self._wrap(doc),\n'),
    ('            yield self.document_class(doc, self.document_id_class(doc_id))\n',
     '            yield self.document_class(self._wrap(doc), self.document_id_class(doc_id))\n'),
    # _read_table: use the shared cache
    ('        # Retrieve the tables from the storage\n        tables = self._storage.read()\n',
     '        # Retrieve the tables from the storage\n'
     '        tables = self._storage._read_shared() if self._shared else self._storage.read()\n'),
    # _update_table: shallow-copy the top level, invalidate on any error
    ('    def _update_table(self, updater: Callable[[dict[int, Mapping]], None]):\n',
     '    def _update_table(self, updater: Callable[[dict[int, Mapping]], None]):\n'
     '        if not self._shared:\n'
     '            return self._update_table_impl(updater)\n'
     '        try:\n'
     '            return self._update_table_impl(updater)\n'
     '        except BaseException:\n'
     '            self._storage._sig = None\n'
     '            raise\n'
     '\n'
     '    def _update_table_impl(self, updater):\n'),
    ('        tables = self._storage.read()\n\n        if tables is None:\n'
     '            # The database is empty\n            tables = {}\n',
     '        tables = self._storage._read_shared() if self._shared else self._storage.read()\n\n'
     '        if tables is None:\n            # The database is empty\n            tables = {}\n'
     '        elif self._shared:\n            tables = dict(tables)\n'),
]


def build(out):
    dst = os.path.join(out, 'oracle', 'tinydb')
    if os.path.exists(os.path.dirname(dst)):
        shutil.rmtree(os.path.dirname(dst))
    shutil.copytree(REF, dst, ignore=shutil.ignore_patterns('__pycache__'))
    for fname, patches in (('storages.py', STORAGE_PATCHES), ('table.py', TABLE_PATCHES)):
        p = os.path.join(dst, fname)
        src = open(p).read()
        for old, new in patches:
            assert src.count(old) == 1, (fname, old)
            src = src.replace(old, new)
        open(p, 'w').write(src)
    print('built oracle at', dst)


if __name__ == '__main__':
    build(sys.argv[1])
