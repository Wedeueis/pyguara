"""Core Persistence Manager."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from enum import Enum
from importlib.metadata import PackageNotFoundError, version
from typing import Any

from pyguara.log import get_logger
from pyguara.persistence.migration import MigrationError, MigrationManager
from pyguara.persistence.serializer import Serializer
from pyguara.persistence.types import (
    DEFAULT_MAX_SAVE_BYTES,
    BackupCapableStorage,
    ExistenceCheckingStorage,
    HeaderReadableStorage,
    SaveMetadata,
    SaveTooLargeError,
    SerializationFormat,
    StorageBackend,
)

logger = get_logger(__name__)

_HEADER_SEP = b"\n"


class UnsupportedSaveFormatError(Exception):
    """A save's container format is newer than this build understands.

    Kept distinct from the corruption path on purpose. A save like this is
    not damaged -- it is valid and was written by a later build, which is
    what a player sees after downgrading. Treating it as corrupt would
    quarantine a perfectly good save and promote an older backup over it,
    so recovery is deliberately *not* attempted for this one.
    """


class LoadStatus(Enum):
    """What became of a load, for a game to tell its player."""

    LOADED = "loaded"
    RECOVERED = "recovered"
    """The save was unreadable; its previous version was loaded instead."""
    MISSING = "missing"
    CORRUPT = "corrupt"
    TOO_NEW = "too_new"
    """Written by a later version of the game. Left untouched."""
    NOT_MIGRATED = "not_migrated"
    """Older than this version can upgrade, or its upgrade failed. Untouched."""
    TOO_LARGE = "too_large"
    """Larger than the limit, as a file or decompressed. Left untouched."""


@dataclass(frozen=True)
class LoadResult:
    """What `PersistenceManager.load` found.

    Attributes:
        status: What happened.
        data: The object, or None when there is none to give.
        message: Why there is none, for a log or a bug report.
    """

    status: LoadStatus
    data: Any = None
    message: str = ""

    @property
    def ok(self) -> bool:
        """Whether `data` is a save, first-hand or recovered."""
        return self.status in (LoadStatus.LOADED, LoadStatus.RECOVERED)


CONTAINER_FORMAT_VERSION = 1
"""Version of the blob framing: one JSON header line, newline, payload.

Distinct from a save's `save_version` (the game's schema) and from
`version` (the engine build). The framing changed once already with no
field to detect it by, which is the hole this closes while it is still v1 --
a reader that cannot recognise the container must refuse it rather than
misread the payload inside.
"""

try:
    _ENGINE_VERSION = version("pyguara")
except PackageNotFoundError:  # pragma: no cover - only when run uninstalled
    _ENGINE_VERSION = "0.0.0"


class PersistenceManager:
    """Coordinator for the data persistence subsystem.

    Orchestrates serialization, integrity checking and storage, acting as
    the facade the rest of the engine uses to save and load data.

    A save is written as a single blob: a one-line JSON metadata header,
    a newline, then the serialized (and optionally compressed) payload.
    The storage backend only has to make that one blob durable, so there is
    no window in which metadata and payload can disagree.

    Attributes:
        storage: The backend blob store.
        serializer: The serialization handler.
        migration_manager: Optional manager for schema migrations.
    """

    def __init__(
        self,
        storage_backend: StorageBackend,
        migration_manager: MigrationManager | None = None,
        *,
        max_payload_bytes: int = DEFAULT_MAX_SAVE_BYTES,
    ):
        """Initialize the persistence manager.

        Args:
            storage_backend: The concrete blob store to persist to.
            migration_manager: Optional manager for handling schema
                migrations on load.
            max_payload_bytes: The largest payload saved or loaded, counted
                before compression, so a small file cannot fill memory.

        Raises:
            ValueError: If `max_payload_bytes` is not positive.
        """
        if max_payload_bytes <= 0:
            raise ValueError(
                f"max_payload_bytes must be positive, got {max_payload_bytes}"
            )
        self.max_payload_bytes = max_payload_bytes
        self.storage = storage_backend
        self.serializer = Serializer(default_format=SerializationFormat.JSON)
        self.migration_manager = migration_manager

    def save_data(
        self,
        key: str,
        data: Any,
        save_version: int | None = None,
        compress: bool = False,
        fmt: SerializationFormat = SerializationFormat.JSON,
    ) -> bool:
        """Save an object to storage.

        Serializes the object, records integrity and schema metadata, and
        writes the result as one atomic blob.

        Args:
            key: Unique identifier for this save data (e.g. "player_save_1").
            data: The object to save.
            save_version: The schema version of the data, for migrations.
                Defaults to the migration manager's current one, or 1.
            compress: If True, gzip the serialized payload before writing.
            fmt: Serialization format. JSON (the default) stays
                human-readable; MSGPACK is more compact.

        Returns:
            True if the blob was written, False if serialization or the
            storage write failed, or the payload is over `max_payload_bytes`.
        """
        if save_version is None:
            migrations = self.migration_manager
            save_version = 1 if migrations is None else migrations.current_version
        try:
            payload = self.serializer.serialize(data, format_type=fmt)
            self._check_size(key, payload)
            if compress:
                payload = gzip.compress(payload)

            metadata = SaveMetadata(
                version=_ENGINE_VERSION,
                timestamp=datetime.now(timezone.utc),  # noqa: UP017 (mypy py3.10)
                data_type=type(data).__name__,
                checksum=hashlib.sha256(payload).hexdigest(),
                save_version=save_version,
                format=fmt.value,
                compressed=compress,
                format_version=CONTAINER_FORMAT_VERSION,
            )
            blob = self._frame(metadata, payload)
        except Exception as e:
            logger.error(f"Failed to serialize data '{key}': {e}", exc_info=True)
            return False

        if not self.storage.save(key, blob):
            logger.error(f"Storage backend rejected write for '{key}'")
            return False

        logger.info(f"Successfully saved data '{key}'")
        return True

    def load_data(self, key: str, verify_integrity: bool = True) -> Any | None:
        """Load an object from storage, or None when there is none to load.

        `load` says why there is none, which a player deserves to know before
        a new game overwrites the slot.

        Args:
            key: Unique identifier for the save data.
            verify_integrity: If True, validate the payload's checksum
                before deserializing.

        Returns:
            The deserialized object, or None.
        """
        return self.load(key, verify_integrity).data

    def load(self, key: str, verify_integrity: bool = True) -> LoadResult:
        """Load an object from storage, and say how it went.

        Only damaged bytes are replaced by the save's previous version. A
        save this build is too old for, or cannot upgrade, is a good save:
        it stays where it is.

        Args:
            key: Unique identifier for the save data.
            verify_integrity: If True, validate the payload's checksum
                before deserializing.

        Returns:
            The status, with the object when there is one.
        """
        try:
            blob = self.storage.load(key)
            if blob is None:
                logger.info(f"No data found for key '{key}'")
                return LoadResult(LoadStatus.MISSING, message=f"no save named '{key}'")
            data, save_version = self._decode(key, blob, verify_integrity)
        except SaveTooLargeError as e:
            logger.error(f"Refusing to load '{key}': {e}")
            return LoadResult(LoadStatus.TOO_LARGE, message=str(e))
        except UnsupportedSaveFormatError as e:
            logger.error(f"Refusing to load '{key}': {e}")
            return LoadResult(LoadStatus.TOO_NEW, message=str(e))
        except Exception as primary_error:
            logger.error(f"Failed to load data '{key}': {primary_error}")
            return self._recover_from_backup(key, verify_integrity, str(primary_error))
        return self._upgrade(key, data, save_version, LoadStatus.LOADED)

    def _upgrade(
        self, key: str, data: Any, save_version: int, status: LoadStatus
    ) -> LoadResult:
        """Bring decoded data to the current schema version.

        Args:
            key: Unique identifier, for the messages.
            data: What the save held.
            save_version: The schema version it was written with.
            status: What to report when it can be used.

        Returns:
            The data, or why it cannot be used.
        """
        migrations = self.migration_manager
        if migrations is None or save_version == migrations.current_version:
            return LoadResult(status, data)
        if save_version > migrations.current_version:
            message = (
                f"save '{key}' has schema version {save_version}, but this build "
                f"knows up to {migrations.current_version}"
            )
            logger.error(f"Refusing to load: {message}")
            return LoadResult(LoadStatus.TOO_NEW, message=message)
        try:
            return LoadResult(status, migrations.migrate(data, save_version))
        except (MigrationError, ValueError) as e:
            logger.error(f"Could not upgrade save '{key}': {e}")
            return LoadResult(LoadStatus.NOT_MIGRATED, message=str(e))

    def _recover_from_backup(
        self, key: str, verify_integrity: bool, reason: str
    ) -> LoadResult:
        """Try the previous value of `key` after the primary failed to decode.

        The atomic write already rules out a torn file, so a primary that
        will not decode means something worse: bit-rot, a half-finished
        migration, a disk that lied. For a permadeath roguelike that is the
        difference between a lost run and a recovered one.

        Once the backup is decoded and upgraded, the corrupt primary is
        quarantined and the backup promoted in its place, so the *next* load
        does not have to repeat this. A backup that cannot be used moves
        nothing: another build may still read what is there.

        Args:
            key: Unique identifier for the data.
            verify_integrity: Passed through to the decode.
            reason: Why the primary did not decode.

        Returns:
            The recovered object, CORRUPT if there is no backup that decodes,
            or why the one that does cannot be upgraded.
        """
        lost = LoadResult(LoadStatus.CORRUPT, message=reason)
        if not isinstance(self.storage, BackupCapableStorage):
            return lost

        try:
            backup = self.storage.load_backup(key)
            if backup is None:
                logger.error(f"No backup available for '{key}'; data is unrecoverable")
                return lost
            data, save_version = self._decode(key, backup, verify_integrity)
        except Exception as backup_error:
            logger.error(f"Backup for '{key}' is also unusable: {backup_error}")
            return lost

        result = self._upgrade(key, data, save_version, LoadStatus.RECOVERED)
        if not result.ok:
            return result

        logger.warning(
            f"Recovered '{key}' from its backup; the primary save was unreadable"
        )
        self.storage.quarantine(key)
        if not self.storage.save(key, backup):
            # The caller still gets its data; only the self-heal failed.
            logger.error(f"Could not promote the backup of '{key}' to primary")
        return result

    def _decode(self, key: str, blob: bytes, verify_integrity: bool) -> tuple[Any, int]:
        """Turn one blob back into the object it was framed from.

        Raises rather than returning None so the caller can tell "this blob
        is bad" from "this blob held None", which is what makes falling
        back to a backup possible at all.

        Args:
            key: Unique identifier, for log messages.
            blob: The framed bytes.
            verify_integrity: Validate the payload checksum.

        Returns:
            The deserialized object and the schema version it was saved with.

        Raises:
            ValueError: If the header is missing or the checksum disagrees.
            Exception: Whatever decompression or deserialization raises.
            UnsupportedSaveFormatError: If the save's container format is newer
                than this build understands.
            SaveTooLargeError: If the payload is over `max_payload_bytes`.
        """
        meta_dict, payload = self._unframe(blob)

        # Checked before anything is decoded: a container this build does
        # not understand cannot be read safely, and guessing would mean
        # handing back a half-understood object. Saves predating the field
        # read as 1.
        container = self._header_version(meta_dict, "format_version")
        if container > CONTAINER_FORMAT_VERSION:
            raise UnsupportedSaveFormatError(
                f"Save '{key}' uses container format v{container}, but this "
                f"build understands up to v{CONTAINER_FORMAT_VERSION}"
            )

        if verify_integrity:
            self._verify_checksum(key, meta_dict.get("checksum"), payload)

        # Resolved before decompression so a save cannot name an encoding
        # this build refuses and still have its payload touched.
        fmt = self._resolve_format(key, meta_dict.get("format", "json"))

        save_version = self._header_version(meta_dict, "save_version")
        if self._header_compressed(meta_dict):
            payload = self._decompress(key, payload)
        else:
            self._check_size(key, payload)

        return self.serializer.deserialize(payload, format_type=fmt), save_version

    def _check_size(self, key: str, payload: bytes) -> None:
        """Refuse an uncompressed payload over the limit.

        Raises:
            SaveTooLargeError: If it is.
        """
        if len(payload) > self.max_payload_bytes:
            raise SaveTooLargeError(
                f"Save '{key}' holds more than {self.max_payload_bytes} bytes"
            )

    def _decompress(self, key: str, payload: bytes) -> bytes:
        """Gunzip `payload`, reading no further than one byte past the limit."""
        with gzip.GzipFile(fileobj=io.BytesIO(payload)) as stream:
            data = stream.read(self.max_payload_bytes + 1)
        self._check_size(key, data)
        return data

    @staticmethod
    def _header_version(header: dict[str, Any], field: str) -> int:
        """Read a version from a header, which is 1 when absent.

        Raises:
            ValueError: If it is not a whole number from 1.
        """
        value = header.get(field, 1)
        if type(value) is not int or value < 1:
            raise ValueError(f"The header's {field} is {value!r}, not a version")
        return value

    @staticmethod
    def _header_compressed(header: dict[str, Any]) -> bool:
        """Read whether a header calls its payload compressed.

        Raises:
            ValueError: If it is not a boolean.
        """
        value = header.get("compressed", False)
        if not isinstance(value, bool):
            raise ValueError(f"The header's compressed is {value!r}, not a boolean")
        return value

    def list_saves(self) -> list[str]:
        """Return every key currently in storage.

        Returns:
            The keys, in whatever order the backend reports them.
        """
        return self.storage.list_keys()

    def exists(self, key: str) -> bool:
        """Whether a save exists under `key`.

        Args:
            key: Unique identifier for the save data.

        Returns:
            True if the backend holds a value for it.
        """
        if isinstance(self.storage, ExistenceCheckingStorage):
            return self.storage.exists(key)
        return key in self.storage.list_keys()

    def delete(self, key: str) -> bool:
        """Delete the save stored under `key`.

        Here so callers stop reaching through `.storage` for it, which left
        the manager's facade half-complete and tied game code to the
        backend's own interface.

        Args:
            key: Unique identifier for the save data.

        Returns:
            True if something was removed, False if it was already absent.
        """
        return self.storage.delete(key)

    def read_metadata(self, key: str) -> SaveMetadata | None:
        """Return a save's metadata without deserializing its payload.

        What a load-game screen needs: slot timestamps and schema versions
        for a list of saves, at the cost of one short read each rather than
        a full decode each. Uses the backend's `load_header()` when it has
        one and falls back to reading the whole blob when it does not.

        The payload is never touched, so this answers for a save whose
        *data* is corrupt as long as the header survived.

        Args:
            key: Unique identifier for the save data.

        Returns:
            The metadata, or None if the key is absent or its header is
            unreadable.
        """
        header: bytes | None
        if isinstance(self.storage, HeaderReadableStorage):
            header = self.storage.load_header(key)
        else:
            blob = self.storage.load(key)
            header = None if blob is None else blob.partition(_HEADER_SEP)[0]

        if not header:
            return None

        try:
            raw = json.loads(header.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            logger.error(f"Unreadable metadata header for '{key}': {e}")
            return None

        return self._metadata_from(key, raw)

    @classmethod
    def _metadata_from(cls, key: str, raw: dict[str, Any]) -> SaveMetadata | None:
        """Rebuild `SaveMetadata` from a decoded header.

        Only known fields are read, so a header written by a newer build
        with extra fields still loads instead of raising `TypeError` on an
        unexpected keyword.

        Args:
            key: Unique identifier, for log messages.
            raw: The decoded header mapping.

        Returns:
            The metadata, or None if a required field is missing or a field
            holds what it cannot.
        """
        try:
            return SaveMetadata(
                version=str(raw["version"]),
                timestamp=datetime.fromisoformat(raw["timestamp"]),
                data_type=str(raw["data_type"]),
                checksum=raw.get("checksum"),
                save_version=cls._header_version(raw, "save_version"),
                format=str(raw.get("format", "json")),
                compressed=cls._header_compressed(raw),
                format_version=cls._header_version(raw, "format_version"),
            )
        except (KeyError, TypeError, ValueError) as e:
            logger.error(f"Malformed metadata header for '{key}': {e}")
            return None

    @staticmethod
    def _frame(metadata: SaveMetadata, payload: bytes) -> bytes:
        """Combine metadata and payload into one blob.

        Args:
            metadata: The save metadata.
            payload: The serialized (and optionally compressed) payload.

        Returns:
            ``<header json><newline><payload bytes>``.
        """
        meta_dict = asdict(metadata)
        meta_dict["timestamp"] = metadata.timestamp.isoformat()
        header = json.dumps(meta_dict, separators=(",", ":")).encode("utf-8")
        return header + _HEADER_SEP + payload

    @staticmethod
    def _verify_checksum(key: str, stored: str | None, payload: bytes) -> None:
        """Check the payload against the digest recorded in its header.

        The digest length picks the algorithm: 64 characters is SHA-256,
        which is what this build writes, and 32 is MD5, which older saves
        carry.

        This detects corruption, not tampering: the digest sits in the same
        header as the payload.

        Args:
            key: Unique identifier, for the message.
            stored: The digest recorded in the header, if any.
            payload: The payload bytes exactly as read from storage.

        Raises:
            ValueError: If the digest is missing, an unrecognised length,
                or disagrees with the payload.
        """
        if not stored:
            raise ValueError(f"Save '{key}' carries no checksum to verify")

        algorithms = {64: "sha256", 32: "md5"}
        name = algorithms.get(len(stored))
        if name is None:
            raise ValueError(
                f"Save '{key}' has a {len(stored)}-character checksum, which "
                f"matches no digest this build knows (SHA-256 or MD5)"
            )

        calculated = hashlib.new(name, payload).hexdigest()
        if stored != calculated:
            raise ValueError(
                f"Integrity check failed for '{key}': {name} {calculated} "
                f"does not match the recorded {stored}"
            )

    @staticmethod
    def _resolve_format(key: str, name: str) -> SerializationFormat:
        """Resolve the header's format name against what this build decodes.

        A save file names its own encoding, which means the name is input
        from the file rather than from the caller. Every member of
        `SerializationFormat` decodes to inert data, so matching one is
        enough -- but an unknown name gets a message that says so, rather
        than the bare `ValueError` the enum would raise. `"binary"`, the
        pickle format this engine used to support, lands here.

        Args:
            key: Unique identifier, for the message.
            name: The ``format`` value read from the header.

        Returns:
            The matching format.

        Raises:
            ValueError: If no format matches the name.
        """
        try:
            return SerializationFormat(name)
        except ValueError:
            supported = ", ".join(sorted(f.value for f in SerializationFormat))
            raise ValueError(
                f"Save '{key}' is encoded as '{name}', which this build does "
                f"not decode. Supported formats: {supported}."
            ) from None

    @staticmethod
    def _unframe(blob: bytes) -> tuple[dict[str, Any], bytes]:
        """Split a blob back into its metadata dict and payload bytes.

        Args:
            blob: A blob produced by :meth:`_frame`.

        Returns:
            ``(metadata_dict, payload_bytes)``.

        Raises:
            ValueError: If the blob has no header separator.
        """
        header, sep, payload = blob.partition(_HEADER_SEP)
        if not sep:
            raise ValueError("Save blob is missing its metadata header")
        return json.loads(header.decode("utf-8")), payload
