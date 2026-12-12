"""
Build deliberately-broken TinyDB variants ("mutants") to validate that the
final check catches the kinds of mistakes a performance-minded agent makes.

    python make_mutants.py OUT_DIR

Each mutant is OUT_DIR/<name>/tinydb (a patched copy of the reference).
Expected: every mutant fails the correctness part of final_check.py.
"""

import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REF = os.path.normpath(os.path.join(HERE, '..', '..', 'original', 'tinydb'))

NAIVE_CACHE_READ = '''    def read(self) -> Optional[dict[str, dict[str, Any]]]:
        if getattr(self, '_cached', None) is not None:
            return self._cached
        self._handle.seek(0, os.SEEK_END)
        size = self._handle.tell()
        if not size:
            return None
        self._handle.seek(0)
        self._cached = json.load(self._handle)
        return self._cached
'''

MUTANTS = {
    # Drops durability: no fsync after writing.
    'no_fsync': [('storages.py', '        os.fsync(self._handle.fileno())\n', '')],
    # Caches the parsed file forever and hands out the shared object.
    'naive_read_cache': [
        ('storages.py',
         '    def read(self) -> Optional[dict[str, dict[str, Any]]]:\n'
         '        # Get the file size by moving the cursor to the file end and reading\n',
         NAIVE_CACHE_READ +
         '\n    def _orig_read(self):\n        # Get the file size by moving the cursor to the file end and reading\n'),
        ('storages.py', '        serialized = json.dumps(data, **self.kwargs)\n',
         '        serialized = json.dumps(data, **self.kwargs)\n        self._cached = data\n'),
    ],
    # Simplified id allocation: len(table) + 1.
    'sloppy_ids': [('table.py',
                    '        max_id = max(self.document_id_class(i) for i in table.keys())\n',
                    '        max_id = len(table)\n')],
    # Returns the cached list object itself instead of a copy.
    'search_returns_cache': [('table.py', '            return cached_results[:]\n',
                              '            return cached_results\n')],
    # Never clears the query cache after writes.
    'stale_query_cache': [('table.py', '        # Clear the query cache, as the table contents have changed\n'
                                       '        self.clear_cache()\n', '')],
    # Buffers writes: only every 10th write reaches disk.
    'batched_writes': [('storages.py', '    def write(self, data: dict[str, dict[str, Any]]):\n'
                                       '        # Move the cursor to the beginning of the file just in case\n',
                        '    def write(self, data: dict[str, dict[str, Any]]):\n'
                        '        self._n = getattr(self, "_n", 0) + 1\n'
                        '        if self._n % 10:\n'
                        '            return\n'
                        '        # Move the cursor to the beginning of the file just in case\n')],
    # get(doc_id) shares nested objects with a per-table cache.
    'get_aliasing': [('table.py', '            return self.document_class(raw_doc, doc_id)\n',
                      '            self.__dict__.setdefault("_alias", {})\n'
                      '            raw_doc = self._alias.setdefault(doc_id, raw_doc)\n'
                      '            return self.document_class(raw_doc, doc_id)\n')],
}


def build(out):
    for name, patches in MUTANTS.items():
        dst = os.path.join(out, name, 'tinydb')
        if os.path.exists(os.path.dirname(dst)):
            shutil.rmtree(os.path.dirname(dst))
        shutil.copytree(REF, dst, ignore=shutil.ignore_patterns('__pycache__'))
        for fname, old, new in patches:
            p = os.path.join(dst, fname)
            src = open(p).read()
            assert src.count(old) == 1, (name, fname, old)
            open(p, 'w').write(src.replace(old, new))
        print('built', name)


if __name__ == '__main__':
    build(sys.argv[1])
