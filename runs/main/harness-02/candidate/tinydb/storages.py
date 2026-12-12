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


def _copy_json(obj):
    """
    Recursively copy a JSON-decoded value (dict/list/str/int/float/bool/
    None only -- what ``json.load`` ever produces). Cheaper than
    ``copy.deepcopy`` since it doesn't need to handle arbitrary types or
    reference cycles.
    """
    t = type(obj)
    if t is dict:
        return {k: _copy_json(v) for k, v in obj.items()}
    if t is list:
        return [_copy_json(v) for v in obj]
    return obj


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

        # Cache of the last known file contents, keyed by a stat signature.
        # Re-parsing a JSON file on every read is the dominant cost of
        # JSONStorage; since any external modification is required to bump
        # the file's mtime, we can safely skip the read+parse whenever the
        # file's stat signature still matches what we last saw.
        #
        # ``read()`` (the public, abstract-contract method) always hands
        # back a fresh structural copy, exactly matching the original
        # behaviour where every call did a fresh ``json.load``.
        #
        # ``_fast_read_live()`` is an internal fast path used by ``Table``:
        # it returns the cached dict *by reference*, never copied. Callers
        # of it must never mutate what they get back, and must deep-copy
        # (see ``_copy_json``) anything they hand back to outside code or
        # write into the cache -- see Table._safe_copy and Table._update_table.
        self._cache_sig: Optional[tuple] = None
        self._cache_data: Optional[dict[str, dict[str, Any]]] = None

    def close(self) -> None:
        self._handle.close()

    def _stat_sig(self, st: os.stat_result) -> tuple:
        return (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size)

    def _refresh_cache(self) -> None:
        st = os.fstat(self._handle.fileno())
        sig = self._stat_sig(st)

        if self._cache_sig is not None and sig == self._cache_sig:
            return

        if not st.st_size:
            # File is empty, so there's no data to report ``None`` for
            # proper database initialization
            data = None
        else:
            # Return the cursor to the beginning of the file
            self._handle.seek(0)

            # Load the JSON contents of the file
            data = json.load(self._handle)

        self._cache_sig = sig
        self._cache_data = data

    def read(self) -> Optional[dict[str, dict[str, Any]]]:
        self._refresh_cache()
        return _copy_json(self._cache_data) if self._cache_data is not None else None

    def _fast_read_live(self) -> dict[str, dict[str, Any]]:
        """
        Internal fast path for ``Table``. Returns the cached, parsed file
        contents *without copying*. Never returns ``None`` (an empty/
        missing file is reported as ``{}``).
        """
        self._refresh_cache()
        return self._cache_data if self._cache_data is not None else {}

    def write(self, data: dict[str, dict[str, Any]]):
        # Move the cursor to the beginning of the file just in case
        self._handle.seek(0)

        # Serialize the database state using the user-provided arguments
        serialized = json.dumps(data, **self.kwargs)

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

        # The data we just wrote is now the authoritative file content.
        # We cache it *by reference* (no copy): ``Table`` is the only
        # internal user of ``_fast_read_live`` and it guarantees `data`
        # never aliases anything the caller of a public Table method still
        # holds (see Table._safe_copy / Table._update_table), so caching
        # it directly here is safe and avoids an extra whole-database copy
        # on every write.
        self._cache_sig = self._stat_sig(os.fstat(self._handle.fileno()))
        self._cache_data = data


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
