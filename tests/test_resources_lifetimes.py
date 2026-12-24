"""One file is one cached resource, and what is not cached is freed.

However it was spelled, asked for twice at once, or of the wrong type.
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from pyguara import assets
from pyguara.dev.asset_reload import AssetReloadWatcher
from pyguara.resources import (
    AmbiguousResourceError,
    AssetMeta,
    ResourceManager,
    TextureMeta,
)
from pyguara.resources.async_load import LoadState
from pyguara.resources.meta import MetaLoader
from pyguara.resources.types import Resource


class _Held(Resource):
    """Counts the ones alive, as a driver counts allocations."""

    alive = 0

    def __init__(self, path: str, size: int = 100) -> None:
        super().__init__(path)
        self.size = size
        self.meta: AssetMeta | None = None
        self.parts: list[Resource] = []
        self.freed = False
        _Held.alive += 1

    @property
    def native_handle(self) -> Any:
        return None

    @property
    def size_bytes(self) -> int:
        return self.size

    def release(self) -> None:
        if not self.freed:
            self.freed = True
            _Held.alive -= 1


class _Other(_Held):
    pass


class _Loader:
    """Single phase: reads a file, and nothing else."""

    supported_extensions = [".one"]

    def load(self, path: str) -> Resource:
        assets.read_bytes(path)
        return _Held(path)


class _Threaded:
    """Two phases, the first on a worker, held back until let go."""

    supported_extensions = [".two"]
    threaded_decode = True

    def __init__(self) -> None:
        self.decodes = 0
        self.go = threading.Event()
        self.go.set()

    def load(self, path: str) -> Resource:
        raise AssertionError("a two-phase loader loads in two phases")

    def decode(self, path: str, meta: AssetMeta | None) -> object:
        self.go.wait(5)
        self.decodes += 1
        return assets.read_bytes(path)

    def upload(self, path: str, decoded: object, meta: AssetMeta | None) -> Resource:
        made = _Held(path)
        made.meta = meta
        return made


class _Group:
    """A resource of no size of its own, made of the ones its file names."""

    supported_extensions = [".group"]

    def __init__(self, manager: ResourceManager) -> None:
        self._manager = manager

    def load(self, path: str) -> Resource:
        made = _Held(path, size=0)
        folder = Path(path).parent
        for name in assets.read_text(path).split():
            made.parts.append(self._manager.load(str(folder / name), _Held))
        return made


@pytest.fixture(autouse=True)
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(_Held, "alive", 0)
    for name in ("a.one", "b.one", "c.one", "a.two"):
        (tmp_path / name).write_text(name, encoding="utf-8")
    return tmp_path


@pytest.fixture
def threaded() -> _Threaded:
    return _Threaded()


@pytest.fixture
def manager(threaded: _Threaded) -> ResourceManager:
    made = ResourceManager(MetaLoader())
    made.register_loader(_Loader())
    made.register_loader(threaded)
    made.register_loader(_Group(made))
    return made


def _keys(manager: ResourceManager) -> list[str]:
    return [key for key, _ in manager.iter_cached()]


class TestOneSpelling:
    @pytest.mark.parametrize("spelled", ["./a.one", "x/../a.one", ".//a.one"])
    def test_a_path_is_cached_once(
        self, manager: ResourceManager, spelled: str
    ) -> None:
        first = manager.load("a.one", _Held)
        assert manager.load(spelled, _Held) is first
        assert manager.load_async(spelled, _Held).resource is first
        manager.acquire(spelled)
        manager.release("a.one")
        assert _keys(manager) == [] and _Held.alive == 0

    def test_a_built_resource_is_found_under_any_spelling_of_its_key(
        self, manager: ResourceManager
    ) -> None:
        built = manager.build("./sheets//hero", _Held, lambda: _Held("hero"))
        assert manager.build("sheets/hero", _Held, lambda: _Held("no")) is built

    def test_the_part_after_a_hash_is_kept(self, manager: ResourceManager) -> None:
        manager.build("./w.ldtk#Level//0", _Held, lambda: _Held("w"))
        assert _keys(manager) == ["w.ldtk#Level//0"]


class TestIndexedNames:
    def test_one_file_name_in_two_folders_names_neither(
        self, manager: ResourceManager, folder: Path
    ) -> None:
        for name in ("chars", "fx", "late"):
            (folder / "assets" / name).mkdir(parents=True)
            (folder / "assets" / name / "hero.one").write_text(name, encoding="utf-8")
        manager.index_directory("assets/chars")
        manager.index_directory("assets/fx")
        manager.index_directory("assets/late")

        for name in ("hero.one", "hero"):
            with pytest.raises(AmbiguousResourceError, match=r"3 files.*chars.*fx"):
                manager.load(name, _Held)
            with pytest.raises(AmbiguousResourceError):
                manager.load_async(name, _Held)
        assert manager.load("assets/fx/hero.one", _Held).path == "assets/fx/hero.one"

    def test_a_name_that_is_one_of_the_paths_is_that_path(
        self, manager: ResourceManager, folder: Path
    ) -> None:
        (folder / "fx").mkdir()
        (folder / "fx" / "a.one").write_text("fx", encoding="utf-8")
        manager.index_directory(".")
        assert manager.load("a.one", _Held).path == "a.one"


class TestAsync:
    def test_asking_twice_decodes_and_uploads_once(
        self, manager: ResourceManager, threaded: _Threaded
    ) -> None:
        batch = manager.preload([("a.two", _Held), ("./a.two", _Held)])
        manager.wait_for(batch)
        first, second = batch.requests
        assert first.resource is second.resource is not None
        assert threaded.decodes == 1
        assert _Held.alive == 1

    def test_a_load_that_gets_there_first_is_the_one_kept(
        self, manager: ResourceManager
    ) -> None:
        requests = [manager.load_async(name, _Held) for name in ("a.one", "a.two")]
        loaded = [manager.load(name, _Held) for name in ("a.one", "a.two")]
        while manager.pending_loads:
            manager.pump()
        assert [request.resource for request in requests] == loaded
        assert _Held.alive == 2

    @pytest.mark.parametrize("name", ["a.one", "a.two"])
    def test_one_of_the_wrong_type_is_freed(
        self, manager: ResourceManager, name: str
    ) -> None:
        batch = manager.preload([(name, _Other), (name, _Held)])
        manager.wait_for(batch)
        wrong, right = batch.requests
        assert isinstance(wrong.error, TypeError)
        assert right.state is LoadState.READY
        with pytest.raises(TypeError):
            manager.build("k", _Other, lambda: _Held("k"))
        assert _Held.alive == 1

    def test_a_builder_that_returns_a_cached_resource_does_not_free_it(
        self, manager: ResourceManager
    ) -> None:
        held = manager.load("a.one", _Held)
        with pytest.raises(TypeError):
            manager.build("k", _Other, lambda: manager.load("a.one", _Held))
        assert not held.freed

    def test_the_sidecar_is_read_by_the_worker(
        self, manager: ResourceManager, threaded: _Threaded, folder: Path
    ) -> None:
        threaded.go.clear()
        request = manager.load_async("a.two", _Held)
        (folder / "a.two.meta").write_text(
            '{"type": "texture", "filter": "linear"}', encoding="utf-8"
        )
        del request
        reads: list[str] = []
        load_meta = manager._meta_loader.load_meta

        def record(path: str) -> Any:
            reads.append(threading.current_thread().name)
            return load_meta(path)

        manager._meta_loader.load_meta = record  # type: ignore[method-assign, assignment]
        threaded.go.set()
        manager.wait_for(manager.preload([("a.two", _Held)]))
        manager.unload("a.two")
        manager.wait_for(manager.preload([("a.two", _Held)]))
        assert reads and all(name.startswith("pyguara-decode") for name in reads)

    def test_both_ways_of_loading_apply_the_sidecar(
        self, manager: ResourceManager, folder: Path
    ) -> None:
        (folder / "a.two.meta").write_text(
            '{"type": "texture", "filter": "linear"}', encoding="utf-8"
        )
        at_once = manager.load("a.two", _Held)
        manager.unload("a.two")
        batch = manager.preload([("a.two", _Held)])
        manager.wait_for(batch)
        later = batch.requests[0].resource
        for made in (at_once, later):
            assert isinstance(made, _Held) and isinstance(made.meta, TextureMeta)
            assert made.meta.filter == "linear" and made.import_meta is made.meta

    def test_what_an_upload_loads_is_a_dependency(
        self, manager: ResourceManager, threaded: _Threaded
    ) -> None:
        def upload(path: str, decoded: object, meta: AssetMeta | None) -> Resource:
            manager.load("a.one", _Held)
            return _Held(path)

        threaded.upload = upload  # type: ignore[method-assign]
        manager.wait_for(manager.preload([("a.two", _Held)]))
        assert manager.dependencies_of("a.two") == ["a.one"]

    def test_a_loader_may_queue_more(self, manager: ResourceManager) -> None:
        more: list[Any] = []

        class Chained(_Loader):
            supported_extensions = [".chain"]

            def load(self, path: str) -> Resource:
                more.append(manager.load_async("b.one", _Held))
                return _Held(path)

        Path("x.chain").write_text("", encoding="utf-8")
        manager.register_loader(Chained())
        manager.load_async("x.chain", _Held)
        manager.pump()
        assert manager.pending_loads == 1
        manager.pump()
        assert more[0].state is LoadState.READY

    def test_waiting_for_what_is_loading_elsewhere_is_refused(
        self, manager: ResourceManager
    ) -> None:
        batch = manager.preload([("a.one", _Held)])
        other = ResourceManager()
        with pytest.raises(ValueError, match=r"a\.one"):
            other.wait_for(batch)

    def test_the_smallest_budget_still_finishes_one(
        self, manager: ResourceManager
    ) -> None:
        manager.preload([("a.one", _Held), ("b.one", _Held)])
        assert manager.pump(budget_ms=1e-9) == 1


class TestTheBudget:
    @pytest.fixture
    def group(self, folder: Path) -> str:
        (folder / "ab.group").write_text("a.one b.one", encoding="utf-8")
        return "ab.group"

    def test_a_group_of_no_size_gives_way_with_what_it_holds(
        self, manager: ResourceManager, group: str
    ) -> None:
        manager.load(group, _Held)
        manager.load("c.one", _Held)
        manager.set_cache_budget(100)
        assert _keys(manager) == ["c.one"]

    def test_one_whose_parts_are_held_elsewhere_stays(
        self, manager: ResourceManager, group: str
    ) -> None:
        manager.load(group, _Held)
        manager.acquire("a.one")
        manager.acquire("b.one")
        manager.set_cache_budget(100)
        assert group in _keys(manager)

    def test_a_group_being_loaded_keeps_its_first_part(
        self, manager: ResourceManager, group: str
    ) -> None:
        manager.set_cache_budget(100)
        made = manager.load(group, _Held)
        assert not any(part.freed for part in made.parts)  # type: ignore[attr-defined]

    def test_a_reload_that_grows_is_counted(
        self, manager: ResourceManager, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        manager.set_cache_budget(250)
        manager.load("a.one", _Held)
        manager.load("b.one", _Held)
        monkeypatch.setattr(_Held, "size_bytes", 200)
        manager.reload("b.one")
        assert _keys(manager) == ["b.one"]


class TestSidecars:
    @pytest.mark.parametrize(
        "text", ["[1]", "3", "null", '"x"', '{"type": ["texture"]}', "\xff"]
    )
    def test_one_that_is_not_an_object_is_reported_not_raised(
        self, folder: Path, text: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        (folder / "a.png.meta").write_text(text, encoding="latin-1")
        assert MetaLoader().load_meta("a.png") is None
        assert "a.png.meta" in caplog.text

    def test_editing_adding_and_removing_one_reloads_its_asset(
        self, manager: ResourceManager, folder: Path
    ) -> None:
        sidecar = folder / "a.two.meta"
        manager.load("a.two", _Held)
        manager.load("a.one", _Held)
        watcher = AssetReloadWatcher(manager)
        watcher.refresh()
        assert watcher.drain() == []

        sidecar.write_text('{"type": "texture"}', encoding="utf-8")
        watcher.refresh()
        assert watcher.drain() == ["a.two"]
        assert isinstance(manager.load("a.two", _Held).meta, TextureMeta)

        sidecar.write_text('{"type": "texture", "filter": "linear"}', encoding="utf-8")
        later = time.time() + 5
        os.utime(sidecar, (later, later))
        watcher._watcher.check_now()
        assert watcher.drain() == ["a.two"]

        sidecar.unlink()
        watcher.refresh()
        assert watcher.drain() == ["a.two"]
        assert manager.load("a.two", _Held).meta is None
        watcher.refresh()
        assert watcher.drain() == []
