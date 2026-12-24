"""Writing a file so that a crash never leaves half of one."""

from __future__ import annotations

import os
import tempfile

TEMP_PREFIX = ".tmp_"
"""What the name of a file still being written starts with."""


def write_atomic(path: str | os.PathLike[str], data: bytes) -> None:
    """Replace a file's contents with `data`, wholly or not at all.

    The bytes go to a file beside it, which then takes its name. Whatever
    fails, `path` keeps its previous contents until that moment.

    Args:
        path: The file, in a folder that exists.
        data: Its new contents.

    Raises:
        OSError: If the write or the rename fails.
    """
    folder = os.path.dirname(path) or "."

    # In the same folder, so that the rename stays on one file system.
    fd, partial = tempfile.mkstemp(dir=folder, prefix=TEMP_PREFIX)
    try:
        _write_all(fd, data)
        os.fsync(fd)
        os.close(fd)
        fd = -1
        os.replace(partial, path)
    except Exception:
        if fd >= 0:
            os.close(fd)
        if os.path.exists(partial):
            os.remove(partial)
        raise
    _sync_folder(folder)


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


def _sync_folder(folder: str) -> None:
    """Flush a rename in `folder`, where the platform can.

    Windows cannot open a folder to sync it, so there the rename is all
    there is.
    """
    flag = getattr(os, "O_DIRECTORY", None)
    if flag is None:
        return
    try:
        fd = os.open(folder, flag)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        # Not permitted everywhere, and the rename stands without it.
        pass
