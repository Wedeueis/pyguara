"""Replay serialization for save/load functionality.

Handles saving and loading replay data to/from files.
"""

from __future__ import annotations

import gzip
import io
import json
import zlib
from pathlib import Path
from typing import Any, BinaryIO

from pyguara.common.files import write_atomic
from pyguara.input.types import GamepadAxis, GamepadButton
from pyguara.log import get_logger
from pyguara.replay.types import (
    FORMAT_VERSION,
    InputEventType,
    ReplayData,
    ReplayMetadata,
)

logger = get_logger(__name__)

MAX_REPLAY_BYTES = 256 * 1024 * 1024
"""The largest replay read, before and after decompression: hours of play."""


class ReplaySerializer:
    """Serializes and deserializes replay data.

    Supports JSON format with optional gzip compression for smaller file sizes.
    """

    # File extension for replay files
    EXTENSION = ".replay"
    COMPRESSED_EXTENSION = ".replay.gz"

    # The newest format version it reads. There is no migration layer, so a
    # newer file is refused, not upgraded.
    SUPPORTED_VERSION = FORMAT_VERSION

    def save(
        self,
        replay_data: ReplayData,
        path: str,
        compress: bool = True,
    ) -> bool:
        """Save replay data to a file.

        The on-disk format always matches the file extension: a ``.replay.gz``
        path is gzip, a ``.replay`` path is plain JSON, and a path with neither
        gets one appended according to ``compress``. An explicit extension wins
        over ``compress`` so the file is never a gzip stream named ``.replay``
        (which :meth:`load` would then reject).

        Args:
            replay_data: The replay data to save.
            path: File path to save to.
            compress: Whether to gzip, when ``path`` carries no known extension.

        Returns:
            True if save successful.
        """
        base = str(path)
        if base.endswith(self.COMPRESSED_EXTENSION):
            file_path, compress = Path(base), True
        elif base.endswith(self.EXTENSION):
            file_path, compress = Path(base), False
        else:
            suffix = self.COMPRESSED_EXTENSION if compress else self.EXTENSION
            file_path = Path(base + suffix)

        # to_dict() / json.dumps() failures are programmer errors in the data
        # model, not runtime conditions -- let them raise. Only I/O is caught.
        data = replay_data.to_dict()
        document = json.dumps(data, separators=(",", ":")).encode("utf-8")

        try:
            write_atomic(file_path, gzip.compress(document) if compress else document)
        except OSError as e:
            logger.error(f"Failed to save replay: {e}")
            return False

        logger.info(f"Saved replay to {file_path}")
        return True

    def load(self, path: str) -> ReplayData | None:
        """Load replay data from a file.

        Args:
            path: File path to load from.

        Returns:
            Loaded replay data, or None if load failed: the file is missing,
            damaged, too large or from a newer engine. The log says which.
        """
        document = self._read(path)
        if document is None:
            return None
        try:
            # First, so that a newer file is called newer and not damaged.
            version = ReplayMetadata.from_dict(document.get("metadata", {})).version
            if version > self.SUPPORTED_VERSION:
                logger.error(
                    f"Replay format v{version} in {path} is newer than "
                    f"the supported v{self.SUPPORTED_VERSION}; cannot load"
                )
                return None
            replay_data = ReplayData.from_dict(document)
            _check_pads(replay_data)
        except ValueError as error:
            logger.error(f"Invalid replay file {path}: {error}")
            return None

        logger.info(
            f"Loaded replay: {replay_data.metadata.frame_count} frames from {path}"
        )
        return replay_data

    def get_metadata(self, path: str) -> dict | None:
        """Read just the metadata block from a replay file.

        Parses the whole file but returns only ``metadata``, for a menu that
        needs seed, scene, duration and frame count without building every
        :class:`~pyguara.replay.types.InputFrame`.

        Args:
            path: File path to load from.

        Returns:
            Metadata dictionary, or None if the file is missing or unreadable.
        """
        document = self._read(path)
        if document is None:
            return None
        metadata = document.get("metadata")
        return metadata if isinstance(metadata, dict) else None

    def _read(self, path: str) -> dict[str, Any] | None:
        """Read a file's JSON object, or say in the log why it cannot be."""
        try:
            with open(path, "rb") as file:
                data = _read_bounded(file)
            if str(path).endswith(".gz"):
                with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
                    data = _read_bounded(stream)
            document = json.loads(data)
        except FileNotFoundError:
            logger.error(f"Replay file not found: {path}")
        except (OSError, EOFError, zlib.error) as error:
            logger.error(f"Failed to read replay {path}: {error}")
        except (ValueError, RecursionError) as error:
            logger.error(f"Invalid replay file {path}: {error}")
        else:
            if isinstance(document, dict):
                return document
            logger.error(f"Invalid replay file {path}: not a JSON object")
        return None


def _read_bounded(stream: BinaryIO | gzip.GzipFile) -> bytes:
    """Read a stream to its end, unless that is too far.

    Raises:
        ValueError: If there are more than `MAX_REPLAY_BYTES`.
    """
    data = stream.read(MAX_REPLAY_BYTES + 1)
    if len(data) > MAX_REPLAY_BYTES:
        raise ValueError(f"it holds more than {MAX_REPLAY_BYTES} bytes")
    return data


def _check_pads(replay: ReplayData) -> None:
    """Refuse a gamepad button or axis there is no such thing as.

    Raises:
        ValueError: If there is one.
    """
    known = {
        InputEventType.GAMEPAD_BUTTON_DOWN: {button.value for button in GamepadButton},
        InputEventType.GAMEPAD_BUTTON_UP: {button.value for button in GamepadButton},
        InputEventType.GAMEPAD_AXIS: {axis.value for axis in GamepadAxis},
    }
    for frame in replay.frames:
        for event in frame.events:
            codes = known.get(event.event_type)
            if codes is not None and event.code not in codes:
                raise ValueError(f"{event.event_type.name} has no code {event.code}")


def save_replay(replay_data: ReplayData, path: str, compress: bool = True) -> bool:
    """Save replay data to a file.

    Args:
        replay_data: The replay data to save.
        path: File path to save to.
        compress: Whether to use compression.

    Returns:
        True if save successful.
    """
    serializer = ReplaySerializer()
    return serializer.save(replay_data, path, compress)


def load_replay(path: str) -> ReplayData | None:
    """Load replay data from a file.

    Args:
        path: File path to load from.

    Returns:
        Loaded replay data, or None if load failed.
    """
    serializer = ReplaySerializer()
    return serializer.load(path)
