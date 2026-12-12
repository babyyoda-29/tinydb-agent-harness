"""
Contains the :class:`base class <tinydb.storages.Storage>` for storages and
implementations.
"""

import io
import json
import os
import warnings
from abc import ABC, abstractmethod
from typing import Any, Optional

__all__ = ('Storage', 'JSONStorage', 'MemoryStorage')


_MISSING = object()


def _clone(value):
    """
    Make an independent copy of a JSON-like value (nested dicts/lists made of
    str/int/float/bool/None, plus tuples which JSON treats as arrays).

    This is used to protect :class:`JSONStorage`'s in-memory cache: callers
    must never be able to mutate something we got back from -- or are about
    to put into -- the cache, since the cache is reused across multiple
    ``read()`` calls instead of being rebuilt from a fresh ``json.load()``
    every time.
    """
    t = type(value)
    if t is dict:
        return {k: _clone(v) for k, v in value.items()}
    if t is list:
        return [_clone(v) for v in value]
    if isinstance(value, dict):
        return {k: _clone(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clone(v) for v in value]
    return value


class _LazyDocDict(dict):
    """
    A ``dict`` subclass used to cache a single table's documents (as read
    from or about to be written to a JSON file) across multiple
    :meth:`JSONStorage.read` calls.

    It stores the documents exactly as they are (no copying on write), but
    hands out an independent :func:`_clone` of a document whenever one is
    actually accessed through ``__getitem__``/``get``/``items``/``values``.
    That way, operations that only care about keys/length/membership (e.g.
    counting documents or checking an ID exists) stay cheap, while any code
    path that actually extracts document content keeps the exact same
    "always get an independent copy" behaviour as the original implementation
    (which always re-parsed the whole file from scratch).

    Because this is a genuine ``dict`` subclass, it keeps working seamlessly
    with ``json.dumps`` (which falls back to calling ``.items()`` for dict
    subclasses) and with plain equality checks against regular dicts.
    """

    def __getitem__(self, key):
        return _clone(dict.__getitem__(self, key))

    def get(self, key, default=None):
        if dict.__contains__(self, key):
            return _clone(dict.__getitem__(self, key))
        return default

    def items(self):
        for key in dict.keys(self):
            yield key, _clone(dict.__getitem__(self, key))

    def values(self):
        for key in dict.keys(self):
            yield _clone(dict.__getitem__(self, key))


def touch(path: str, create_dirs: bool):
    """
    Create a file if it doesn't exist yet.

    :param path: The file to create.
    :param create_dirs: Whether to create all missing parent directories.
    """
    if create_dirs:
        base_dir = os.path.dirname(path)

        # Check if we need to create missing parent directories
        if base_dir and not os.path.exists(base_dir):
            os.makedirs(base_dir)

    # Create the file by opening it in 'a' mode which creates the file if it
    # does not exist yet but does not modify its contents
    with open(path, 'a'):
        pass


class Storage(ABC):
    """
    The abstract base class for all Storages.

    A Storage (de)serializes the current state of the database and stores it in
    some place (memory, file on disk, ...).
    """

    # Using ABCMeta as metaclass allows instantiating only storages that have
    # implemented read and write

    @abstractmethod
    def read(self) -> Optional[dict[str, dict[str, Any]]]:
        """
        Read the current state.

        Any kind of deserialization should go here.

        Return ``None`` here to indicate that the storage is empty.
        """

        raise NotImplementedError('To be overridden!')

    @abstractmethod
    def write(self, data: dict[str, dict[str, Any]]) -> None:
        """
        Write the current state of the database to the storage.

        Any kind of serialization should go here.

        :param data: The current state of the database.
        """

        raise NotImplementedError('To be overridden!')

    def close(self) -> None:
        """
        Optional: Close open file handles, etc.
        """

        pass


class JSONStorage(Storage):
    """
    Store the data in a JSON file.
    """

    def __init__(self, path: str, create_dirs=False, encoding=None, access_mode='r+', **kwargs):
        """
        Create a new instance.

        Also creates the storage file, if it doesn't exist and the access mode
        is appropriate for writing.

        **Note:** Using an access mode other than `r` or `r+` will probably
        lead to data loss or data corruption!

        **Note:** **Never** pass untrusted or user-controlled code as ``kwargs``
        members like ``cls`` or ``default`` will be called on every write
        operation.

        :param path: Where to store the JSON data.
        :param access_mode: mode in which the file is opened (r, r+)
        :type access_mode: str
        """

        super().__init__()

        self._mode = access_mode
        self.kwargs = kwargs

        if access_mode not in ('r', 'rb', 'r+', 'rb+'):
            warnings.warn(
                'Using an `access_mode` other than \'r\', \'rb\', \'r+\' '
                'or \'rb+\' can cause data loss or corruption'
            )

        # Create the file if it doesn't exist and creating is allowed by the
        # access mode
        if any([character in self._mode for character in ('+', 'w', 'a')]):  # any of the writing modes
            touch(path, create_dirs=create_dirs)

        # Open the file for reading/writing
        self._handle = open(path, mode=self._mode, encoding=encoding)

        # An in-memory cache of the last known file contents, together with
        # the file's mtime/size at the time it was read or written. As long
        # as neither has changed, we know nobody (not even another TinyDB
        # instance) touched the file behind our back, so we can skip
        # re-reading and re-parsing it on every single operation.
        #
        # ``_cache`` mirrors exactly what a fresh ``json.load()`` would
        # return, except that per-table document dicts are wrapped in
        # ``_LazyDocDict`` so that extracting a document always yields an
        # independent copy (see ``_LazyDocDict``/``_clone``) without having
        # to copy the whole table up front.
        self._cache: Optional[dict] = None
        self._cache_valid = False
        self._cache_stat: Optional[tuple] = None

        # ``sort_keys`` (or a custom ``default``/``cls`` encoder) can make
        # the serialized JSON differ from the in-memory data -- not just in
        # formatting, but in key order or even values. In that case we must
        # refresh the cache from a real reparse of what we just wrote rather
        # than from the in-memory data, so that e.g. iteration order after a
        # write stays consistent with what a fresh read from disk would give.
        self._exact_reparse_on_write = bool(
            self.kwargs.get('sort_keys') or 'default' in self.kwargs or 'cls' in self.kwargs
        )

    def close(self) -> None:
        self._handle.close()

    def _current_stat(self) -> tuple:
        st = os.fstat(self._handle.fileno())
        return st.st_mtime_ns, st.st_size

    def read(self) -> Optional[dict[str, dict[str, Any]]]:
        stat = self._current_stat()

        if not self._cache_valid or stat != self._cache_stat:
            size = stat[1]

            if not size:
                # File is empty, so we return ``None`` so TinyDB can properly
                # initialize the database
                self._cache = None
            else:
                # Return the cursor to the beginning of the file
                self._handle.seek(0)

                # Load the JSON contents of the file
                raw = json.load(self._handle)
                self._cache = {
                    name: (_LazyDocDict(table) if type(table) is dict else table)
                    for name, table in raw.items()
                }

            self._cache_valid = True
            self._cache_stat = stat

        if self._cache is None:
            return None

        # Return a fresh shallow copy of the top-level dict so that callers
        # mutating it directly (e.g. ``TinyDB.drop_table``, which does
        # ``del data[name]``) can never corrupt our cache.
        return dict(self._cache)

    def write(self, data: dict[str, dict[str, Any]]):
        # ``data``'s per-table values may themselves be ``_LazyDocDict``
        # instances handed back to us by a previous ``read()`` call (e.g.
        # tables that weren't touched by this write). Unwrap them to plain
        # dicts (cheap -- no document copying involved) before serializing,
        # both so ``json.dumps`` always takes its fast exact-dict path and
        # so we don't needlessly clone documents that weren't changed.
        plain = {
            name: (dict(dict.items(table)) if type(table) is _LazyDocDict else table)
            for name, table in data.items()
        }

        # Move the cursor to the beginning of the file just in case
        self._handle.seek(0)

        # Serialize the database state using the user-provided arguments
        serialized = json.dumps(plain, **self.kwargs)

        # Write the serialized data to the file
        try:
            self._handle.write(serialized)
        except io.UnsupportedOperation:
            raise IOError('Cannot write to the database. Access mode is "{0}"'.format(self._mode))

        # Ensure the file has been written
        self._handle.flush()
        os.fsync(self._handle.fileno())

        # Remove data that is behind the new cursor in case the file has
        # gotten shorter
        self._handle.truncate()

        # Refresh the cache from what we just wrote instead of invalidating
        # it, so the next read() doesn't have to re-parse the file from
        # disk.
        if self._exact_reparse_on_write:
            # ``sort_keys``/``default``/``cls`` can change key order or even
            # values compared to the in-memory data, so re-derive the cache
            # from an actual reparse of the bytes we just wrote to
            # guarantee it matches what a fresh read() would produce.
            reloaded = json.loads(serialized)
            self._cache = {
                name: (_LazyDocDict(table) if type(table) is dict else table)
                for name, table in reloaded.items()
            }
        else:
            # Otherwise, cloning (and, for things like tuples,
            # canonicalizing the way a JSON round-trip would) the in-memory
            # data is equivalent and avoids a second full parse of the file.
            self._cache = {
                name: (_LazyDocDict(_clone(table)) if isinstance(table, dict) else _clone(table))
                for name, table in plain.items()
            }
        self._cache_valid = True
        self._cache_stat = self._current_stat()


class MemoryStorage(Storage):
    """
    Store the data as JSON in memory.
    """

    def __init__(self):
        """
        Create a new instance.
        """

        super().__init__()
        self.memory = None

    def read(self) -> Optional[dict[str, dict[str, Any]]]:
        return self.memory

    def write(self, data: dict[str, dict[str, Any]]):
        self.memory = data
