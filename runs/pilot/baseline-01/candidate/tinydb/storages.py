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

        # Cache of the last data we know to be on disk, together with the
        # (mtime, size) of the file at the time that data became current.
        # This lets us skip re-parsing the JSON file (the dominant cost of
        # ``read()``) when nothing has changed since we last read or wrote
        # it. Any external modification is guaranteed to change the file's
        # mtime, so comparing against it is sufficient to detect staleness.
        self._cache_data: Optional[dict[str, dict[str, Any]]] = None
        self._cache_stat: Optional[tuple[int, int]] = None

    def close(self) -> None:
        self._handle.close()

    def _current_stat(self) -> tuple[int, int]:
        stat = os.fstat(self._handle.fileno())
        return stat.st_mtime_ns, stat.st_size

    def read(self) -> Optional[dict[str, dict[str, Any]]]:
        stat = self._current_stat()

        if self._cache_stat == stat:
            # The file hasn't changed since we last read or wrote it, so we
            # can skip touching the disk and re-parsing the JSON text
            # entirely and just hand back what we already have. Callers
            # that expose this data to the outside world are responsible
            # for copying what they hand out (see ``Table``).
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

        # Re-stat: reading takes time, and we want the cache to be keyed by
        # the state of the file that actually produced ``data``.
        self._cache_data = data
        self._cache_stat = self._current_stat()

        return data

    def write(self, data: dict[str, dict[str, Any]]):
        # Invalidate the cache up front: if anything below fails partway
        # through, we must not let a later read() be served from a cache
        # that may have been mutated in place (by the caller building
        # ``data`` out of what a previous ``read()`` call returned) without
        # the write actually having completed. Forcing the next read() back
        # to disk is the safe fallback.
        self._cache_stat = None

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

        # Cache the data we just wrote so a subsequent read() can skip
        # re-parsing it entirely.
        self._cache_data = data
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
