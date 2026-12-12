"""
Contains the :class:`base class <tinydb.storages.Storage>` for storages and
implementations.
"""

import io
import json
import os
import pickle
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

        # We keep the last text we've read from or written to the file,
        # tagged with a fingerprint of the file state (inode, size, mtime)
        # it corresponds to. As long as the file's fingerprint still
        # matches, nobody else can have changed the file since (the task
        # environment guarantees external modifications always bump the
        # modification time), so ``read()`` can reparse the cached text
        # instead of going back to disk -- this avoids a disk round trip on
        # every Table operation (each of which reads the whole DB at least
        # once), while every call still gets freshly-independent objects
        # exactly like re-reading from disk would (required since e.g.
        # ``Table.update`` mutates returned documents in place).
        #
        # Re-decoding the cached text is still a full JSON parse though. To
        # go faster for *repeated* reads of the same unchanged state (e.g.
        # several ``get``/``search``/``len`` calls between writes), we
        # additionally build a ``pickle`` snapshot -- unpickling it is
        # noticeably cheaper than re-running the JSON decoder. We only
        # build it once we see a *second* read against the same state,
        # so a write-heavy loop (where every read is immediately followed
        # by a write that invalidates the state again) never pays for a
        # snapshot it wouldn't get to reuse.
        self._cache_fingerprint: Optional[tuple] = None
        self._cache_text: Optional[str] = None
        self._cache_blob: Optional[bytes] = None
        self._cache_reads_since_change = 0

    def _fingerprint(self, stat: os.stat_result) -> tuple:
        return (stat.st_ino, stat.st_dev, stat.st_mtime_ns, stat.st_size)

    def close(self) -> None:
        self._handle.close()

    def read(self) -> Optional[dict[str, dict[str, Any]]]:
        # Stat the file to get its current size/mtime/inode. This is a
        # single syscall and lets us both detect an empty file and check
        # whether our cache (if any) is still valid, without having to seek
        # around in or read from the file.
        stat = os.fstat(self._handle.fileno())

        if not stat.st_size:
            # File is empty, so we return ``None`` so TinyDB can properly
            # initialize the database
            return None

        fingerprint = self._fingerprint(stat)

        if fingerprint != self._cache_fingerprint:
            # The file has changed (or this is the first read): read and
            # parse it for real, and start tracking this new state.
            self._handle.seek(0)
            text = self._handle.read()
            data = json.loads(text)

            self._cache_fingerprint = fingerprint
            self._cache_text = text
            self._cache_blob = None
            self._cache_reads_since_change = 1

            return data

        if self._cache_blob is not None:
            # We've already built a snapshot for this exact state (this is
            # at least the third read against it) -- reconstructing from
            # it is cheaper than reparsing the JSON text.
            return pickle.loads(self._cache_blob)

        data = json.loads(self._cache_text)

        self._cache_reads_since_change += 1
        if self._cache_reads_since_change >= 2:
            # This is at least the second read against this unchanged
            # state, so it's worth the upfront cost of building a
            # snapshot: more reads of this same state are likely (e.g.
            # repeated get()/search() calls between writes). If `data`
            # contains something exotic that pickle can't handle (e.g. an
            # object only serializable via a custom `default=` kwarg), we
            # just skip the snapshot -- correctness never depends on it.
            try:
                self._cache_blob = pickle.dumps(data, protocol=pickle.HIGHEST_PROTOCOL)
            except Exception:
                pass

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

        # Update our cache to reflect what we just wrote, so a subsequent
        # ``read()`` call (which is guaranteed to immediately follow in
        # TinyDB's read-modify-write cycle) doesn't need to re-read the file
        # from disk. We don't build the (more expensive) pickle snapshot
        # here: the very next storage call is always a fresh read (see
        # ``Table._update_table``), and if the call after *that* is a
        # write again -- the common case for insert/update/remove loops --
        # we'd have built it for nothing.
        stat = os.fstat(self._handle.fileno())
        self._cache_fingerprint = self._fingerprint(stat)
        self._cache_text = serialized
        self._cache_blob = None
        self._cache_reads_since_change = 0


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
