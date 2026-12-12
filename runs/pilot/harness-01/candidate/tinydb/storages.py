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

    # json.dumps kwargs that only affect on-disk formatting/error handling
    # and can never change the *value* or key order a subsequent json.load
    # would produce. Anything outside this set (most notably `sort_keys`,
    # which reorders nested dict keys only on encode, and `cls`/`default`,
    # which can change how nested values are represented) means the
    # in-memory object just passed to write() is not a reliable stand-in
    # for "what json.load would return right now", so the read cache must
    # not be populated from write() in that case.
    _CACHE_SAFE_KWARGS = frozenset((
        'indent', 'separators', 'ensure_ascii', 'allow_nan',
        'check_circular', 'skipkeys',
    ))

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

        # Cache of the last data we parsed or wrote, keyed by the file's
        # (mtime_ns, size) at the time. On a cache hit, `read()` can skip
        # re-opening/seeking/`json.load`-ing the whole file. Any change to
        # the file made outside of this instance always changes its mtime,
        # which invalidates the cache on the next read/write.
        self._cache_key: Optional[tuple] = None
        self._cache_data: Optional[dict[str, dict[str, Any]]] = None
        self._cache_writes_allowed = not (
            set(kwargs) - self._CACHE_SAFE_KWARGS
        )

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

    def close(self) -> None:
        self._handle.close()

    def read(self) -> Optional[dict[str, dict[str, Any]]]:
        # Check whether the file has changed since we last read or wrote it.
        # Any modification -- by us or by another process/instance -- always
        # changes the file's mtime, so (mtime, size) is a reliable signal
        # that nothing has changed and the cached data is still accurate.
        st = os.fstat(self._handle.fileno())
        cache_key = (st.st_mtime_ns, st.st_size)

        if self._cache_key is not None and self._cache_key == cache_key:
            return self._cache_data

        # Get the file size by moving the cursor to the file end and reading
        # its location
        self._handle.seek(0, os.SEEK_END)
        size = self._handle.tell()

        if not size:
            # File is empty, so we return ``None`` so TinyDB can properly
            # initialize the database
            data = None
        else:
            # Return the cursor to the beginning of the file
            self._handle.seek(0)

            # Load the JSON contents of the file
            data = json.load(self._handle)

        self._cache_key = cache_key
        self._cache_data = data

        return data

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

        if self._cache_writes_allowed:
            # The data we just wrote is a correct stand-in for what a fresh
            # read would parse back, so remember it (by reference) instead
            # of forcing the next read() to re-parse the file it was just
            # built from.
            st = os.fstat(self._handle.fileno())
            self._cache_key = (st.st_mtime_ns, st.st_size)
            self._cache_data = data
        else:
            # Custom kwargs (e.g. sort_keys, cls, default) mean the encoded
            # file may not be byte-for-byte equivalent to the in-memory
            # object we just wrote. Force the next read() to re-parse.
            self._cache_key = None
            self._cache_data = None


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
