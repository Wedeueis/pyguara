"""A load that finds nothing says why, and a good save is never set aside."""

from __future__ import annotations

from pathlib import Path

import pytest

from pyguara.application.bootstrap import create_headless_application
from pyguara.persistence import (
    FileStorageBackend,
    LoadStatus,
    Migration,
    MigrationManager,
    PersistenceManager,
    QuickSaver,
    get_global_registry,
    register_migration,
)


def _manager(folder: Path, version: int = 1, migrate=None) -> PersistenceManager:
    migrations = MigrationManager(version)
    if migrate is not None:
        migrations.register(Migration(version - 1, version, migrate))
    return PersistenceManager(FileStorageBackend(str(folder)), migrations)


def _damage(folder: Path) -> None:
    for path in folder.rglob("slot*"):
        if path.is_file():
            path.write_bytes(path.read_bytes()[:-4] + b"\0\0\0\0")


def _files(folder: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def test_a_save_carries_the_current_version_without_being_told(tmp_path: Path) -> None:
    """Saved at version 3, it is not run through the upgrade to 3 again."""
    saver = _manager(tmp_path, 3, lambda data: {"gold": data["coins"]})
    saver.save_data("slot", {"gold": 5})

    assert saver.load_data("slot") == {"gold": 5}


def test_a_quick_save_carries_it_too(tmp_path: Path) -> None:
    manager = _manager(tmp_path, 3)
    quick = QuickSaver(manager)
    quick.request("slot", {"gold": 5})
    assert quick.close(5)

    metadata = manager.read_metadata("slot")
    assert metadata is not None
    assert metadata.save_version == 3


def test_an_empty_slot_is_missing(tmp_path: Path) -> None:
    result = _manager(tmp_path).load("slot")

    assert result.status is LoadStatus.MISSING
    assert not result.ok


def test_a_damaged_save_with_no_older_one_is_corrupt(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    manager.save_data("slot", {"gold": 5})
    _damage(tmp_path)
    result = manager.load("slot")

    assert (result.status, result.data) == (LoadStatus.CORRUPT, None)
    assert "Integrity" in result.message


def test_a_damaged_save_is_recovered_and_says_so(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    manager.save_data("slot", {"gold": 5})
    manager.save_data("slot", {"gold": 6})
    primary = max(
        (
            p
            for p in tmp_path.rglob("*")
            if p.is_file()
            and b'"gold": 6' in p.read_bytes().replace(b'"gold":6', b'"gold": 6')
        ),
        key=lambda p: p.stat().st_mtime_ns,
    )
    primary.write_bytes(primary.read_bytes()[:-4])
    result = manager.load("slot")

    assert result.status is LoadStatus.RECOVERED
    assert result.ok
    assert result.data == {"gold": 5}


@pytest.mark.parametrize("saved_twice", [False, True])
def test_a_save_from_a_later_version_is_left_alone(
    tmp_path: Path, saved_twice: bool
) -> None:
    later = _manager(tmp_path, 4)
    later.save_data("slot", {"souls": 1})
    if saved_twice:
        later.save_data("slot", {"souls": 2})
    before = _files(tmp_path)
    result = _manager(tmp_path, 3).load("slot")

    assert result.status is LoadStatus.TOO_NEW
    assert "4" in result.message
    assert _files(tmp_path) == before


def test_a_failing_upgrade_does_not_cost_the_save(tmp_path: Path) -> None:
    old = _manager(tmp_path, 1)
    old.save_data("slot", {"coins": 1})
    old.save_data("slot", {"coins": 2})
    before = _files(tmp_path)

    broken = _manager(tmp_path, 2, lambda data: {"gold": data["cions"]})
    assert broken.load("slot").status is LoadStatus.NOT_MIGRATED
    assert _files(tmp_path) == before

    fixed = _manager(tmp_path, 2, lambda data: {"gold": data["coins"]})
    assert fixed.load("slot").data == {"gold": 2}


def test_a_registered_migration_sets_the_games_version() -> None:
    register_migration(1, 2)(lambda data: data)
    try:
        app = create_headless_application()
        assert app.container.get(MigrationManager).current_version == 2
        app.shutdown()
    finally:
        get_global_registry().clear()
