"""Type definitions for the persistence system."""

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Protocol, runtime_checkable

DEFAULT_MAX_SAVE_BYTES = 256 * 1024 * 1024
"""The largest save handled by default, as a file and once decompressed."""


class SaveTooLargeError(Exception):
    """A save is larger, or decompresses to more, than the limit allows."""


class SerializationFormat(Enum):
    """Supported formats for object serialization."""

    JSON = "json"
    MSGPACK = "msgpack"


@dataclass
class SaveMetadata:
    """Metadata recorded alongside a stored object.

    Serialised into the header of every save blob and re-read on load; the
    load path uses ``format``/``compressed`` to reverse the encoding and
    ``checksum`` to verify integrity.

    Attributes:
        version: The engine version string when the data was saved.
        timestamp: When the data was saved (timezone-aware, UTC).
        data_type: The class name of the stored object.
        checksum: SHA-256 hash of the stored payload bytes, for integrity
            verification. Covers the payload exactly as written to disk
            (after compression, if any). Saves written before this was
            SHA-256 carry a 32-character MD5 digest instead, and are still
            read; the length tells the two apart. Note that a checksum
            detects corruption, not tampering -- it travels in the same
            header as the payload it describes, so a rewritten save can
            carry a matching digest.
        save_version: Integer schema version, for migration tracking.
        format: The ``SerializationFormat`` value the payload is encoded in.
        compressed: Whether the payload bytes are gzip-compressed.
        format_version: Version of the *container* -- the header/payload
            framing itself, as opposed to ``save_version`` (the game's
            schema) or ``version`` (the engine build). A reader that does
            not recognise it cannot safely guess at the payload, so it
            refuses instead. Absent in saves written before the field
            existed, which are read as 1.
    """

    version: str
    timestamp: datetime
    data_type: str
    checksum: str | None = None
    save_version: int = 1
    format: str = "json"
    compressed: bool = False
    format_version: int = 1


@runtime_checkable
class StorageBackend(Protocol):
    """Interface for physical data storage mechanisms.

    A backend is a plain key -> blob store. Framing of metadata into the
    blob is the ``PersistenceManager``'s job, so a backend only has to make
    a single value durable per key rather than keep two files consistent.
    """

    def save(self, key: str, blob: bytes) -> bool:
        """Persist a blob under a key, replacing any existing value.

        Args:
            key: Unique identifier for the data.
            blob: The bytes to store.

        Returns:
            True if the write succeeded, False otherwise.
        """
        ...

    def load(self, key: str) -> bytes | None:
        """Return the blob stored under a key.

        Args:
            key: Unique identifier for the data.

        Returns:
            The stored bytes, or None if the key is absent or unreadable.
        """
        ...

    def delete(self, key: str) -> bool:
        """Delete the value stored under a key.

        Args:
            key: Unique identifier for the data.

        Returns:
            True if a value was removed, False if the key was absent.
        """
        ...

    def list_keys(self) -> list[str]:
        """List all keys currently present in storage."""
        ...


@runtime_checkable
class BackupCapableStorage(Protocol):
    """A storage backend that keeps the previous value of each key.

    Kept separate from `StorageBackend` on purpose. That protocol is the
    contract every backend must meet -- a plain key -> blob store -- and
    widening it would break any backend written against it. This is an
    *optional* capability the manager tests for with `isinstance`, so a
    minimal backend stays valid and simply gets no recovery.
    """

    def load_backup(self, key: str) -> bytes | None:
        """Return the value this key held before the most recent write.

        Args:
            key: Unique identifier for the data.

        Returns:
            The backed-up bytes, or None if there is no backup.
        """
        ...

    def quarantine(self, key: str) -> str | None:
        """Move an unreadable value aside, keeping it for inspection.

        Args:
            key: Unique identifier for the data.

        Returns:
            Where it was moved, or None if there was nothing to move.
        """
        ...


@runtime_checkable
class ExistenceCheckingStorage(Protocol):
    """A backend that can say whether a key exists without listing them all.

    Optional, for the same reason as `BackupCapableStorage`.
    """

    def exists(self, key: str) -> bool:
        """Whether a value is stored under a key.

        Args:
            key: Unique identifier for the data.
        """
        ...


@runtime_checkable
class HeaderReadableStorage(Protocol):
    """A backend that can return a blob's first line on its own.

    Lets a save menu read twenty slots' metadata without loading twenty
    payloads. Optional, for the same reason as `BackupCapableStorage`.
    """

    def load_header(self, key: str, max_bytes: int = ...) -> bytes | None:
        """Return the bytes before the blob's first newline.

        Args:
            key: Unique identifier for the data.
            max_bytes: Give up after this many bytes without a newline.

        Returns:
            The header bytes, or None if unavailable.
        """
        ...
