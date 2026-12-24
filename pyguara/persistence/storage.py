"""Concrete storage backend implementations."""

from __future__ import annotations

import contextlib
import os
import tempfile
from datetime import UTC, datetime

import platformdirs

from pyguara.log import get_logger
from pyguara.persistence.types import DEFAULT_MAX_SAVE_BYTES, SaveTooLargeError

logger = get_logger(__name__)

_TEMP_PREFIX = ".tmp_"

# `{key}.save.bak` holds the value this key had before the most recent
# write, so a save that is valid-but-unreadable (bit-rot, a bad migration,
# an interrupted disk) is not the end of the run. Deliberately *not* ending
# in `.save`, so `list_keys()` cannot report a backup as a save of its own.
_BACKUP_SUFFIX = ".bak"

# A primary that failed to decode is moved aside under this suffix rather
# than deleted, so it can still be inspected after the fact.
_CORRUPT_SUFFIX = ".corrupt"


def _write_all(fd: int, data: bytes) -> None:
    """Write every byte of `data`; one `os.write` may take only some of them.

    Raises:
        OSError: If a write fails, or takes nothing.
    """
    remaining = memoryview(data)
    while remaining:
        written = os.write(fd, remaining)
        if written <= 0:
            raise OSError(f"The disk took none of the last {len(remaining)} bytes")
        remaining = remaining[written:]


def require_directory_name(name: str, what: str) -> str:
    """Return `name` if it names one directory and nothing outside it.

    Separators of every platform are refused on all of them, so a name that
    works where the game is written works where it is played.

    Args:
        name: The directory's name.
        what: What the name is, for the message.

    Raises:
        ValueError: If it is empty, `.` or `..`, or holds a path separator, a
            colon or a null.
    """
    if not name or name in (".", "..") or any(c in name for c in "/\\:\0"):
        raise ValueError(
            f"{what} must be the non-empty name of one directory, without '..', "
            f"'/', '\\' or ':', got {name!r}"
        )
    return name


def _atomic_write_bytes(path: str, data: bytes) -> None:
    """Atomically write bytes to a file using write-to-temp-then-rename.

    This ensures that the target file is never left in a partial state.
    If a crash occurs during the write, only the temp file is affected;
    the previous contents of ``path`` remain intact until the rename.

    Args:
        path: The target file path.
        data: The bytes to write.

    Raises:
        OSError: If the write or rename fails.
    """
    dir_path = os.path.dirname(path) or "."

    # Create temp file in the same directory to ensure same filesystem
    fd, temp_path = tempfile.mkstemp(dir=dir_path, prefix=_TEMP_PREFIX)
    try:
        _write_all(fd, data)
        os.fsync(fd)  # Ensure data is flushed to disk
        os.close(fd)
        fd = -1  # Mark as closed

        # Atomic rename (on POSIX systems)
        os.replace(temp_path, path)
    except Exception:
        # Clean up temp file on failure
        if fd >= 0:
            os.close(fd)
        if os.path.exists(temp_path):
            os.remove(temp_path)
        raise

    # Flush the rename itself so the swap survives a crash, not just the
    # bytes inside the file. Windows has no `os.O_DIRECTORY` and can't open a
    # directory to sync it, so there the rename is all there is; reading the
    # missing flag raised AttributeError, which the OSError below never caught.
    directory_flag = getattr(os, "O_DIRECTORY", None)
    if directory_flag is None:
        return
    try:
        dir_fd = os.open(dir_path, directory_flag)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        # Directory fsync is a durability nicety; where it is not permitted
        # the rename still stands.
        pass


def user_data_path(
    app_name: str,
    app_author: str | None = None,
    *,
    subdir: str | None = None,
) -> str:
    """Return the per-user data directory a shipped game should write to.

    `~/.local/share/<app>` on Linux, under `%LOCALAPPDATA%` on Windows,
    `~/Library/Application Support/<app>` on macOS. The directory is
    created if absent.

    What `pyguara.run(..., app_name=...)` saves to by itself.

    Args:
        app_name: The game's name, used as the directory name.
        app_author: Vendor name, used only on Windows, where the
            convention nests under it. Defaults to `app_name`.
        subdir: Optional directory beneath the app directory, e.g.
            `"saves"`, to keep saves apart from logs or caches. A relative
            path such as `"saves/run"` nests.

    Returns:
        The absolute path, which exists by the time this returns.

    Raises:
        ValueError: If `app_name`, `app_author` or a part of `subdir` is not
            the name of a single directory.
        OSError: If the directory cannot be created.
    """
    require_directory_name(app_name, "app_name")
    if app_author:
        require_directory_name(app_author, "app_author")

    path = platformdirs.user_data_dir(app_name, app_author, roaming=False)
    if subdir:
        parts = [require_directory_name(p, "subdir") for p in subdir.split("/")]
        path = os.path.join(path, *parts)
    os.makedirs(path, exist_ok=True)
    return path


class FileStorageBackend:
    """Storage backend that saves each key as one file on the local disk.

    Each key maps to a single ``{key}.save`` file under ``base_path``,
    written to a temporary file and renamed, so a crash mid-write never
    corrupts the previous value. Each write keeps the previous value as
    ``{key}.save.bak``, which `PersistenceManager` falls back to when the
    primary will not decode.

    Keys must be filesystem-safe as given: alphanumerics, ``_`` and ``-``.
    Any other key raises ``ValueError``.
    """

    SUFFIX = ".save"

    def __init__(
        self, base_path: str = "saves", *, max_bytes: int = DEFAULT_MAX_SAVE_BYTES
    ) -> None:
        """Initialize the file storage.

        Args:
            base_path: Directory where files will be stored. Created by the
                first save.
            max_bytes: The largest file that is read. A larger one raises
                `SaveTooLargeError` rather than filling memory.

        Raises:
            ValueError: If `max_bytes` is not positive.
        """
        if max_bytes <= 0:
            raise ValueError(f"max_bytes must be positive, got {max_bytes}")
        self.base_path = base_path
        self.max_bytes = max_bytes
        self._sweep_temp_files()

    @classmethod
    def in_user_data_dir(
        cls,
        app_name: str,
        app_author: str | None = None,
        *,
        subdir: str = "saves",
    ) -> FileStorageBackend:
        """Build a backend rooted in the per-user data directory.

        What a shipped game wants instead of the default `"saves"`, which
        is relative to the working directory. See `user_data_path()` for
        why that default is wrong once a game is installed.

        ```python
        storage = FileStorageBackend.in_user_data_dir("Guara & Falcao")
        persistence = PersistenceManager(storage)
        ```

        Args:
            app_name: The game's name, used as the directory name.
            app_author: Vendor name, used only on Windows.
            subdir: Directory beneath the app directory to store saves in.

        Returns:
            A backend rooted at the resolved path.

        Raises:
            ValueError: If a name is not that of a single directory.
            OSError: If the directory cannot be created.
        """
        return cls(base_path=user_data_path(app_name, app_author, subdir=subdir))

    def _sweep_temp_files(self) -> None:
        """Remove orphaned temp files left by a crashed write."""
        try:
            entries = os.listdir(self.base_path)
        except OSError:
            return
        for name in entries:
            if name.startswith(_TEMP_PREFIX):
                with contextlib.suppress(OSError):
                    os.remove(os.path.join(self.base_path, name))

    def _path_for(self, key: str) -> str:
        """Return the file path for a key, validating the key first.

        Args:
            key: The storage key.

        Returns:
            Absolute-or-relative path to the key's ``.save`` file.

        Raises:
            ValueError: If the key is empty or contains characters that are
                not alphanumeric, ``_`` or ``-``.
        """
        if not key:
            raise ValueError("Storage key must be a non-empty string")
        if any(not (c.isalnum() or c in ("_", "-")) for c in key):
            raise ValueError(
                f"Invalid storage key {key!r}: only letters, digits, '_' and "
                f"'-' are allowed (no spaces, dots or path separators)"
            )
        return os.path.join(self.base_path, f"{key}{self.SUFFIX}")

    def save(self, key: str, blob: bytes) -> bool:
        """Write a blob to disk atomically.

        Args:
            key: Unique identifier for the data.
            blob: The bytes to store.

        Returns:
            True if the write succeeded, False on an OS-level failure or when
            the blob is larger than `max_bytes`, which could not be read back.

        Raises:
            ValueError: If the key is not filesystem-safe.
        """
        path = self._path_for(key)
        if len(blob) > self.max_bytes:
            logger.error(
                "Save refused for '%s': %d bytes, and this storage reads %d",
                key,
                len(blob),
                self.max_bytes,
            )
            return False
        self._rotate_backup(path, key)
        try:
            os.makedirs(self.base_path, exist_ok=True)
            _atomic_write_bytes(path, blob)
            logger.debug("Saved '%s' (%d bytes)", key, len(blob))
            return True
        except OSError as e:
            logger.error("Save failed for '%s': %s", key, e, exc_info=True)
            return False

    def _rotate_backup(self, path: str, key: str) -> None:
        """Copy the current value of `key` to its backup slot.

        Copied rather than renamed: a rename would leave no primary at all
        if the write that follows then failed, turning a failed save into a
        missing one. A copy means the worst case is a backup identical to
        the primary.

        A failure here is logged and ignored -- losing the backup is worth
        strictly less than refusing the save.

        Args:
            path: The primary file's path.
            key: The storage key, for logging.
        """
        if not os.path.exists(path):
            return
        try:
            _atomic_write_bytes(path + _BACKUP_SUFFIX, self._read(path, key))
        except (OSError, SaveTooLargeError) as e:
            logger.warning("Could not back up '%s' before overwriting: %s", key, e)

    def load(self, key: str) -> bytes | None:
        """Read the blob stored under a key.

        Args:
            key: Unique identifier for the data.

        Returns:
            The stored bytes, or None if the file is absent or unreadable.

        Raises:
            ValueError: If the key is not filesystem-safe.
            SaveTooLargeError: If the file is larger than `max_bytes`.
        """
        path = self._path_for(key)
        if not os.path.exists(path):
            return None
        try:
            blob = self._read(path, key)
            logger.debug("Loaded '%s' (%d bytes)", key, len(blob))
            return blob
        except OSError as e:
            logger.error("Load failed for '%s': %s", key, e, exc_info=True)
            return None

    def exists(self, key: str) -> bool:
        """Whether a file is stored under a key.

        Args:
            key: Unique identifier for the data.

        Raises:
            ValueError: If the key is not filesystem-safe.
        """
        return os.path.isfile(self._path_for(key))

    def _read(self, path: str, key: str) -> bytes:
        # Reads one byte past the limit instead of asking for the size, which
        # may change between the question and the read.
        with open(path, "rb") as f:
            blob = f.read(self.max_bytes + 1)
        if len(blob) > self.max_bytes:
            raise SaveTooLargeError(
                f"The file of '{key}' is larger than the {self.max_bytes} bytes "
                f"this storage reads"
            )
        return blob

    def delete(self, key: str) -> bool:
        """Delete the file for a key.

        Args:
            key: Unique identifier for the data to delete.

        Returns:
            True if a file was removed, False if it was already absent.

        Raises:
            ValueError: If the key is not filesystem-safe.
        """
        path = self._path_for(key)
        # The backup goes with it. Leaving it behind would let a later
        # `load` recover data the caller asked to be gone.
        with contextlib.suppress(OSError):
            os.remove(path + _BACKUP_SUFFIX)
        try:
            os.remove(path)
        except FileNotFoundError:
            return False
        except OSError as e:
            logger.error("Delete failed for '%s': %s", key, e, exc_info=True)
            return False
        logger.debug("Deleted '%s'", key)
        return True

    def load_backup(self, key: str) -> bytes | None:
        """Return the value this key held before the most recent write.

        Args:
            key: Unique identifier for the data.

        Returns:
            The backed-up bytes, or None if there is no backup.

        Raises:
            ValueError: If the key is not filesystem-safe.
            SaveTooLargeError: If the file is larger than `max_bytes`.
        """
        path = self._path_for(key) + _BACKUP_SUFFIX
        if not os.path.exists(path):
            return None
        try:
            return self._read(path, key)
        except OSError as e:
            logger.error("Backup read failed for '%s': %s", key, e)
            return None

    def quarantine(self, key: str) -> str | None:
        """Move an unreadable primary aside, keeping it for inspection.

        Named with a timestamp so repeated failures do not overwrite each
        other, and with a suffix that `list_keys()` ignores.

        Args:
            key: Unique identifier for the data.

        Returns:
            The path the file was moved to, or None if there was nothing to
            move or the move failed.

        Raises:
            ValueError: If the key is not filesystem-safe.
        """
        path = self._path_for(key)
        if not os.path.exists(path):
            return None
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")
        target = f"{path}{_CORRUPT_SUFFIX}.{stamp}"
        try:
            os.replace(path, target)
        except OSError as e:
            logger.error("Could not quarantine '%s': %s", key, e)
            return None
        logger.warning("Quarantined unreadable save '%s' to %s", key, target)
        return target

    def load_header(self, key: str, max_bytes: int = 64 * 1024) -> bytes | None:
        """Return the blob's first line without reading the whole file.

        What a save menu needs: the metadata header is the first line of
        every blob, so listing twenty slots should not mean deserialising
        twenty payloads.

        Args:
            key: Unique identifier for the data.
            max_bytes: Give up after this many bytes without finding a
                newline, rather than reading a whole corrupt file into
                memory looking for one.

        Returns:
            The bytes before the first newline, or None if the key is
            absent, unreadable, or has no newline within `max_bytes`.

        Raises:
            ValueError: If the key is not filesystem-safe.
        """
        path = self._path_for(key)
        if not os.path.exists(path):
            return None
        try:
            with open(path, "rb") as f:
                chunk = f.read(max_bytes)
        except OSError as e:
            logger.error("Header read failed for '%s': %s", key, e)
            return None
        header, sep, _rest = chunk.partition(b"\n")
        if not sep:
            return None
        return header

    def list_keys(self) -> list[str]:
        """List all keys currently present in storage.

        Returns:
            Key names (files ending in ``.save``, suffix stripped).
        """
        try:
            entries = os.listdir(self.base_path)
        except OSError:
            return []
        return [n[: -len(self.SUFFIX)] for n in entries if n.endswith(self.SUFFIX)]
