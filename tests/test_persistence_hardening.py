"""Saves survive a disk, a file and a caller that do not behave."""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from enum import Enum, IntEnum
from pathlib import Path
from typing import Any

import pytest

from pyguara.common.types import Color, Vector2
from pyguara.persistence import (
    FileStorageBackend,
    LoadStatus,
    Migration,
    MigrationManager,
    MultiScopePersistence,
    PersistenceManager,
    QuickSaver,
    SaveTooLargeError,
    user_data_path,
)
from pyguara.persistence.serializer import Serializer
from pyguara.persistence.types import SerializationFormat


def _blob(payload: bytes, **header: Any) -> bytes:
    """Frame a payload under a valid checksum and whatever else is asked for."""
    fields = {
        "version": "0.9.0",
        "timestamp": "2026-12-24T00:00:00+00:00",
        "data_type": "dict",
        "checksum": hashlib.sha256(payload).hexdigest(),
        **header,
    }
    return json.dumps(fields).encode() + b"\n" + payload


# --- Writing -----------------------------------------------------------------


def test_a_short_write_is_finished(tmp_path: Path, monkeypatch) -> None:
    """`os.write` may take part of the data; the rest used to be dropped, and
    the stump renamed over a good save."""
    write = os.write
    monkeypatch.setattr(os, "write", lambda fd, data: write(fd, bytes(data[:7])))
    storage = FileStorageBackend(str(tmp_path))

    assert storage.save("slot", b"x" * 1000)
    assert storage.load("slot") == b"x" * 1000


def test_a_disk_that_takes_nothing_fails_the_save_and_keeps_the_old_one(
    tmp_path: Path, monkeypatch
) -> None:
    storage = FileStorageBackend(str(tmp_path))
    storage.save("slot", b"old")
    monkeypatch.setattr(os, "write", lambda fd, data: 0)

    assert not storage.save("slot", b"new")
    assert storage.load("slot") == b"old"


# --- Size --------------------------------------------------------------------


def test_a_gzip_bomb_is_refused_and_left_alone(tmp_path: Path) -> None:
    storage = FileStorageBackend(str(tmp_path))
    manager = PersistenceManager(storage, max_payload_bytes=100_000)
    bomb = _blob(gzip.compress(b" " * 50_000_000), compressed=True)
    storage.save("slot", bomb)

    result = manager.load("slot")

    assert result.status is LoadStatus.TOO_LARGE
    assert not result.ok
    assert storage.load("slot") == bomb


def test_an_oversized_file_is_refused_without_reading_it(tmp_path: Path) -> None:
    FileStorageBackend(str(tmp_path)).save("slot", b"x" * 5000)
    storage = FileStorageBackend(str(tmp_path), max_bytes=1000)

    with pytest.raises(SaveTooLargeError):
        storage.load("slot")
    assert PersistenceManager(storage).load("slot").status is LoadStatus.TOO_LARGE


@pytest.mark.parametrize("compress", [False, True])
def test_a_save_that_could_not_be_loaded_is_not_written(
    tmp_path: Path, compress: bool
) -> None:
    manager = PersistenceManager(
        FileStorageBackend(str(tmp_path)), max_payload_bytes=1000
    )
    assert not manager.save_data("slot", "a" * 2000, compress=compress)
    assert not manager.exists("slot")
    assert manager.save_data("slot", "a" * 500, compress=compress)
    assert manager.load_data("slot") == "a" * 500


def test_the_limits_must_be_positive(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="max_bytes"):
        FileStorageBackend(str(tmp_path), max_bytes=0)
    with pytest.raises(ValueError, match="max_payload_bytes"):
        PersistenceManager(FileStorageBackend(str(tmp_path)), max_payload_bytes=0)


# --- Names -------------------------------------------------------------------

_ESCAPES = ["", ".", "..", "../out", "a/b", "/abs", "a\\b", "C:", "a\0b"]


@pytest.mark.parametrize("name", _ESCAPES)
def test_a_scope_stays_inside_its_base(tmp_path: Path, name: str) -> None:
    with pytest.raises(ValueError, match="scope name"):
        MultiScopePersistence.from_directories(str(tmp_path / "saves"), ["run", name])
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("name", _ESCAPES)
def test_a_user_data_directory_stays_inside_the_user_s(
    tmp_path: Path, monkeypatch, name: str
) -> None:
    monkeypatch.setattr("platformdirs.user_data_dir", lambda *a, **k: str(tmp_path))
    with pytest.raises(ValueError, match="app_name"):
        user_data_path(name)
    if name not in ("", "a/b"):  # No subdir at all, and a nested one.
        with pytest.raises(ValueError, match="subdir"):
            user_data_path("Game", subdir=name)
    assert not list(tmp_path.iterdir())
    assert user_data_path("Game", subdir="saves/run") == str(tmp_path / "saves" / "run")


# --- The header --------------------------------------------------------------


@pytest.mark.parametrize(
    "header",
    [
        {"format_version": 0},
        {"format_version": -3},
        {"format_version": "1"},
        {"format_version": True},
        {"save_version": 0},
        {"save_version": 1.5},
        {"compressed": "false"},
        {"compressed": 0},
    ],
)
def test_a_header_that_makes_no_sense_is_corrupt(tmp_path: Path, header) -> None:
    storage = FileStorageBackend(str(tmp_path))
    storage.save("slot", _blob(b"{}", **header))
    manager = PersistenceManager(storage)

    assert manager.load("slot").status is LoadStatus.CORRUPT
    assert manager.read_metadata("slot") is None


def test_a_backup_that_cannot_be_upgraded_moves_nothing(tmp_path: Path) -> None:
    """The primary used to be set aside and the backup put in its place before
    anyone knew whether the backup was of use."""
    storage = FileStorageBackend(str(tmp_path))
    old = PersistenceManager(storage, MigrationManager(1))
    old.save_data("slot", {"v": 1})
    old.save_data("slot", {"v": 2})
    primary = tmp_path / "slot.save"
    primary.write_bytes(primary.read_bytes()[:-3])
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}

    result = PersistenceManager(storage, MigrationManager(2)).load("slot")

    assert result.status is LoadStatus.NOT_MIGRATED
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before


def test_a_backup_that_can_be_upgraded_is_promoted(tmp_path: Path) -> None:
    storage = FileStorageBackend(str(tmp_path))
    old = PersistenceManager(storage, MigrationManager(1))
    old.save_data("slot", {"v": 1})
    old.save_data("slot", {"v": 2})
    primary = tmp_path / "slot.save"
    primary.write_bytes(primary.read_bytes()[:-3])
    migrations = MigrationManager(2)
    migrations.register(Migration(1, 2, lambda d: {**d, "new": True}))
    manager = PersistenceManager(storage, migrations)

    assert manager.load("slot").status is LoadStatus.RECOVERED
    result = manager.load("slot")
    assert (result.status, result.data) == (LoadStatus.LOADED, {"v": 1, "new": True})


def test_asking_whether_a_save_exists_does_not_list_the_folder(
    tmp_path: Path, monkeypatch
) -> None:
    manager = PersistenceManager(FileStorageBackend(str(tmp_path)))
    manager.save_data("slot", 1)

    def refuse(*args: Any) -> list[str]:
        raise AssertionError("listed the folder")

    monkeypatch.setattr(os, "listdir", refuse)
    assert manager.exists("slot")
    assert not manager.exists("other")


# --- The serializer ----------------------------------------------------------


class _Mood(Enum):
    CALM = "calm"


class _Level(IntEnum):
    HIGH = 3


@dataclass
class _Point:
    at: Vector2


@pytest.mark.parametrize("fmt", list(SerializationFormat))
def test_tuples_sets_and_enums_are_saved(fmt: SerializationFormat) -> None:
    data = {
        "path": (Vector2(1, 2), Color(1, 2, 3)),
        "seen": {(1, 2), (3, (4, 5))},
        "tags": frozenset({"a", "b"}),
        "marks": {Vector2(1, 2)},
        "mood": _Mood.CALM,
        "level": _Level.HIGH,
        "moods": {_Mood.CALM},
        _Mood.CALM: 1,
    }
    serializer = Serializer(fmt)

    loaded = serializer.deserialize(serializer.serialize(data))

    assert loaded == {
        "path": [Vector2(1, 2), Color(1, 2, 3)],
        "seen": {(1, 2), (3, (4, 5))},
        "tags": frozenset({"a", "b"}),
        "marks": {Vector2(1, 2)},
        "mood": "calm",
        "level": 3,
        "moods": {"calm"},
        "calm": 1,
    }


def test_a_set_is_written_in_the_same_order_by_every_process() -> None:
    script = (
        "from pyguara.persistence.serializer import Serializer;"
        "print(Serializer().serialize({c * 3 for c in 'abcdefghij'}))"
    )
    outputs = {
        subprocess.run(
            [sys.executable, "-c", script],
            env={**os.environ, "PYTHONHASHSEED": seed},
            capture_output=True,
            check=True,
        ).stdout
        for seed in ("1", "2")
    }
    assert len(outputs) == 1


@pytest.mark.parametrize("value", [_Point, {"kind": _Point}])
def test_a_class_is_not_taken_for_an_object_of_it(value: Any) -> None:
    with pytest.raises(TypeError):
        Serializer().serialize(value)


def test_a_set_that_could_not_be_read_back_is_refused() -> None:
    @dataclass(frozen=True)
    class Cell:
        x: int

    with pytest.raises(TypeError, match="Cell"):
        Serializer().serialize({Cell(1)})


# --- The quick saver ---------------------------------------------------------


class _FlakyStorage:
    """Refuses writes while `fail` is set, and counts the attempts."""

    def __init__(self) -> None:
        self.data: dict[str, bytes] = {}
        self.fail = False
        self.attempts = 0
        self.gate = threading.Event()
        self.gate.set()

    def save(self, key: str, blob: bytes) -> bool:
        self.gate.wait(5)
        self.attempts += 1
        if self.fail:
            return False
        self.data[key] = blob
        return True

    def load(self, key: str) -> bytes | None:
        return self.data.get(key)

    def delete(self, key: str) -> bool:
        return self.data.pop(key, None) is not None

    def list_keys(self) -> list[str]:
        return list(self.data)


@pytest.mark.parametrize("interval", [-1.0, float("nan"), float("inf")])
def test_an_interval_that_is_no_time_is_refused(interval: float) -> None:
    with pytest.raises(ValueError, match="min_interval"):
        QuickSaver(PersistenceManager(_FlakyStorage()), interval)


def test_a_write_that_keeps_failing_is_not_tried_in_a_loop() -> None:
    """With no interval, a full disk used to hold a core at 100%."""
    storage = _FlakyStorage()
    storage.fail = True
    saver = QuickSaver(PersistenceManager(storage), min_interval=0.0)
    saver.request("slot", 1)
    time.sleep(0.5)
    # At 0, 0.1 and 0.3 seconds; the bound leaves room for a slow machine.
    assert 1 <= storage.attempts <= 4
    saver.close(5)


def test_a_flush_that_fails_keeps_the_value_for_the_next() -> None:
    storage = _FlakyStorage()
    storage.fail = True
    manager = PersistenceManager(storage)
    saver = QuickSaver(manager, min_interval=60.0)
    saver.request("slot", {"level": 7})

    assert saver.flush(5) is False
    storage.fail = False
    assert saver.flush(5) is True
    assert manager.load_data("slot") == {"level": 7}
    assert saver.close(5)


def test_two_flushes_at_once_both_get_what_they_asked_for() -> None:
    """The first to finish used to clear the flag the second was waiting on,
    leaving it to sit out the interval."""
    storage = _FlakyStorage()
    manager = PersistenceManager(storage)
    saver = QuickSaver(manager, min_interval=60.0)
    saver.request("a", 0)
    saver.flush(5)
    storage.gate.clear()
    saver.request("a", 1)
    results: list[bool] = []
    first = threading.Thread(target=lambda: results.append(saver.flush(5)))
    first.start()
    time.sleep(0.05)
    saver.request("b", 2)
    saver.request("a", 3)
    second = threading.Thread(target=lambda: results.append(saver.flush(5)))
    second.start()
    time.sleep(0.05)
    storage.gate.set()
    first.join(6)
    second.join(6)

    assert results == [True, True]
    assert manager.load_data("a") == 3
    assert manager.load_data("b") == 2
    saver.close(5)


def test_closing_reports_a_value_that_was_never_written() -> None:
    storage = _FlakyStorage()
    storage.fail = True
    saver = QuickSaver(PersistenceManager(storage), min_interval=0.0)
    saver.request("slot", 1)
    assert saver.close(5) is False
    assert saver.close(5) is False
