"""
Contains the :class:`base class <tinydb.storages.Storage>` for storages and
implementations.
"""

import io
import json
import marshal
import os
import warnings
from abc import ABC, abstractmethod
from typing import Any, Optional

__all__ = ('Storage', 'JSONStorage', 'MemoryStorage')

# Sentinel used by ``JSONStorage`` to tell "nothing read/cached yet" apart
# from "the file was empty" (which is cached as ``None``).
_no_cache = object()

# Sentinel used as the cached payload to represent an empty database (as
# opposed to not having read/written anything yet, see ``_no_cache`` above).
_empty_db = object()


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

        # A small cache of the last data we know to be on disk, keyed by the
        # file's (mtime, size) as observed through this handle. As long as
        # neither of those changed since we last looked, we know nobody
        # (including another process) touched the file in the meantime, so
        # we can reconstruct the data from an in-memory snapshot instead of
        # re-reading and re-parsing the whole file from disk.
        #
        # The snapshot is kept using ``marshal`` (rather than just holding
        # on to the Python object) for two reasons: it is substantially
        # faster to reconstruct independent objects from than JSON text is
        # to parse, and -- being an immutable, fully self-contained blob --
        # it is automatically immune to the caller mutating the data they
        # handed to ``write()`` (or got back from ``read()``) afterwards.
        self._cache: Any = _no_cache
        self._cache_stat: Optional[tuple] = None

    def close(self) -> None:
        self._handle.close()

    def _stat(self) -> tuple:
        st = os.fstat(self._handle.fileno())
        return (st.st_mtime_ns, st.st_size)

    def read(self) -> Optional[dict[str, dict[str, Any]]]:
        stat = self._stat()

        if self._cache is not _no_cache and stat == self._cache_stat:
            # Nothing has changed on disk since we last read/wrote the file
            # (through this handle): reconstruct the data from our snapshot
            # instead of hitting the disk and re-parsing the JSON again.
            cache = self._cache

            if cache is _empty_db:
                return None

            return marshal.loads(cache)

        size = stat[1]

        if not size:
            # File is empty, so we return ``None`` so TinyDB can properly
            # initialize the database
            data = None
            self._cache = _empty_db
        else:
            # Return the cursor to the beginning of the file
            self._handle.seek(0)

            # Load the JSON contents of the file
            data = json.load(self._handle)
            self._cache = marshal.dumps(data)

        self._cache_stat = stat

        # ``data`` was just freshly parsed by ``json.load``, so it's already
        # an object nobody else holds a reference to -- no need to go
        # through ``marshal`` again just to hand it back to the caller.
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

        # Remember what we just wrote so the next ``read()`` doesn't have to
        # hit the disk again. We snapshot it via ``marshal`` rather than
        # keeping a reference to ``data`` itself, since the caller may keep
        # mutating (parts of) ``data`` after this call returns (e.g. the
        # document dict passed to ``insert()``).
        #
        # ``data`` is normally made up of plain dicts/lists/str/int/float/
        # bool/None (exactly what ``marshal`` can handle), but a user-
        # supplied ``default``/``cls`` keyword argument could make
        # ``json.dumps`` above accept values ``marshal`` doesn't understand
        # (e.g. a ``datetime``). In that rare case we simply skip caching --
        # the next ``read()`` will transparently fall back to parsing the
        # file from disk.
        try:
            self._cache = marshal.dumps(data)
            self._cache_stat = self._stat()
        except ValueError:
            self._cache = _no_cache
            self._cache_stat = None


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
