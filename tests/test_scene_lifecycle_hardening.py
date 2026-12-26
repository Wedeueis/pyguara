"""Scene lifecycle when a frame is long, a hook fails or a fade is cut short."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import pytest

from pyguara.application.bootstrap import create_headless_application
from pyguara.common.components import Transform
from pyguara.common.types import Vector2
from pyguara.ecs.component import BaseComponent
from pyguara.events.dispatcher import EventDispatcher
from pyguara.prefabs.registry import ComponentRegistry
from pyguara.resources.types import Resource
from pyguara.scene.base import Scene, SceneNotReadyError
from pyguara.scene.manager import SceneManager
from pyguara.scene.serializer import SceneSerializer
from pyguara.scene.transitions import FadeTransition, TransitionConfig
from pyguara.systems.manager import SystemManager


class Told(Scene):
    """Writes down what it is told, in the list it shares with the others."""

    def __init__(self, name: str, log: list[str]) -> None:
        super().__init__(name, EventDispatcher())
        self.log = log

    def on_enter(self) -> None:
        self.log.append(f"enter {self.name}")

    def on_exit(self) -> None:
        self.log.append(f"exit {self.name}")


@pytest.fixture
def log() -> list[str]:
    return []


@pytest.fixture
def manager(log: list[str]) -> SceneManager:
    made = SceneManager()
    for name in ("a", "b", "c"):
        made.register(Told(name, log))
    made.switch_to("a")
    return made


def _fade(duration: float = 1.0, two_phase: bool = True) -> FadeTransition:
    return FadeTransition(TransitionConfig(duration=duration, two_phase=two_phase))


class TestLongFrames:
    @pytest.mark.parametrize("duration", [1.0, 0.0])
    @pytest.mark.parametrize("two_phase", [True, False])
    def test_a_fade_done_in_one_frame_still_changes_the_scene(
        self, manager: SceneManager, log: list[str], duration: float, two_phase: bool
    ) -> None:
        manager.switch_to("b", _fade(duration, two_phase))
        manager.update(5.0)

        assert log == ["enter a", "exit a", "enter b"]
        assert manager.current_scene is manager.scenes[1]
        assert not manager.is_transitioning()

    def test_a_scene_entered_by_one_cannot_switch_until_it_is_over(
        self, manager: SceneManager, log: list[str]
    ) -> None:
        """Let through, it would exit the scene that had just exited."""
        scene = manager.scenes[1]
        entered = scene.on_enter
        scene.on_enter = lambda: (entered(), manager.switch_to("c"))  # type: ignore[method-assign]

        manager.switch_to("b", _fade())
        manager.update(5.0)

        assert log == ["enter a", "exit a", "enter b"]
        assert manager.current_scene is scene


class TestCleanupDuringATransition:
    @pytest.mark.parametrize("elapsed", [0.1, 0.6])
    def test_each_entered_scene_exits_once_and_no_other(
        self, manager: SceneManager, log: list[str], elapsed: float
    ) -> None:
        manager.push_scene("b")
        manager.switch_to("c", _fade())
        manager.update(elapsed)

        manager.cleanup()

        entered = [line[6:] for line in log if line.startswith("enter")]
        exited = [line[5:] for line in log if line.startswith("exit")]
        assert sorted(entered) == sorted(exited)
        assert len(entered) == (2 if elapsed < 0.5 else 3)

    def test_nothing_of_the_transition_is_left(
        self, manager: SceneManager, log: list[str]
    ) -> None:
        manager.switch_to("b", _fade())
        manager.cleanup()
        before = list(log)

        assert not manager.is_transitioning()
        manager.update(5.0)
        assert log == before
        manager.switch_to("c")
        assert log[-1] == "enter c"


def test_a_scene_cannot_be_on_the_stack_twice(
    manager: SceneManager, log: list[str]
) -> None:
    manager.push_scene("b")

    for name in ("a", "b"):
        with pytest.raises(ValueError, match="already on the scene stack"):
            manager.push_scene(name)
    assert log == ["enter a", "enter b"]


class TestFailingHooks:
    def test_an_exit_that_fails_still_tears_the_scene_down(self) -> None:
        app = create_headless_application()
        manager = app.container.get(SceneManager)
        dispatcher = app.container.get(EventDispatcher)
        scene, following = Scene("one"), Scene("two")
        manager.register(scene)
        manager.register(following)
        manager.switch_to("one")
        done: list[str] = []

        class Fails:
            def update(self, dt: float) -> None: ...

            def cleanup(self) -> None:
                done.append("fails")
                raise RuntimeError("system")

        class Cleans:
            def update(self, dt: float) -> None: ...

            def cleanup(self) -> None:
                done.append("cleans")

        scene.system_manager.register(Fails())
        scene.system_manager.register(Cleans())
        scene.on_teardown(lambda: done.append("teardown"))
        dispatcher.subscribe(Told, lambda _: done.append("heard"), owner=scene)

        def on_exit() -> None:
            raise RuntimeError("exit")

        scene.on_exit = on_exit  # type: ignore[method-assign]
        scope = scene.scope

        manager.switch_to("two")

        assert done == ["teardown", "fails", "cleans"]
        assert scope is not None and scope.disposed
        assert dispatcher.clear_subscribers(owner=scene) in (0, None)
        assert manager.current_scene is following
        app.shutdown()

    def test_a_system_that_fails_to_clean_up_does_not_stop_the_rest(self) -> None:
        cleaned: list[int] = []

        class Broken:
            def update(self, dt: float) -> None: ...

            def cleanup(self) -> None:
                cleaned.append(len(cleaned))
                raise RuntimeError

        systems = SystemManager()
        for _ in range(2):
            systems.register(type("One", (Broken,), {})())
        systems.initialize()

        systems.cleanup()

        assert cleaned == [0, 1]
        assert systems.system_count == 0


def test_wiring_a_scene_twice_changes_nothing() -> None:
    app = create_headless_application()
    scene = Scene("one")
    app.container.get(SceneManager).register(scene)
    camera, scope = scene.camera, scene.scope
    count = scene.system_manager.system_count

    scene.resolve_dependencies(app.container)

    assert scene.system_manager.system_count == count
    assert scene.camera is camera and scene.scope is scope
    other = create_headless_application()
    with pytest.raises(RuntimeError, match="another container"):
        scene.resolve_dependencies(other.container)
    other.shutdown()
    app.shutdown()


class Picture(Resource):
    """A resource that is only a path."""

    @property
    def native_handle(self) -> Any:
        return None


@dataclass(slots=True)
class Path_(BaseComponent):
    """Points, pictures and free-form data."""

    points: list[Vector2] = field(default_factory=list)
    frames: list[Picture] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)
    speed: float = 1.0


class Stored:
    """A persistence manager that hands back what it is given."""

    data: Any = None

    def save_data(self, key: str, data: Any) -> bool:
        self.data = data
        return True

    def load_data(self, key: str) -> Any:
        return self.data


@pytest.fixture
def stored() -> Stored:
    return Stored()


@pytest.fixture
def serializer(stored: Stored) -> Iterator[SceneSerializer]:
    registry = ComponentRegistry()
    registry.register(Path_)
    registry.register(Transform)
    yield SceneSerializer(stored, registry, lambda path: Picture(path))  # type: ignore[arg-type]


@pytest.fixture
def scene() -> Scene:
    made = Scene("s", EventDispatcher())
    made.entity_manager.create_entity("old")
    return made


class TestSceneFiles:
    def test_nested_values_come_back_as_what_they_were(
        self, scene: Scene, serializer: SceneSerializer
    ) -> None:
        """A list of vectors, one of pictures, and a dict that merely has an x
        and a y in it."""
        entity = scene.entity_manager.create_entity("path")
        entity.add_component(
            Path_(
                points=[Vector2(1, 2), Vector2(3, 4)],
                frames=[Picture("a.png"), Picture("b.png")],
                data={"x": 1, "y": 2, "name": "gate"},
            )
        )
        serializer.save_scene(scene, "s")
        assert serializer.load_scene(scene, "s")

        loaded = scene.entity_manager.get_entity("path")
        assert loaded is not None
        path = loaded.get_component(Path_)
        assert path.points == [Vector2(1, 2), Vector2(3, 4)]
        assert [frame.path for frame in path.frames] == ["a.png", "b.png"]
        assert path.data == {"x": 1, "y": 2, "name": "gate"}

    @pytest.mark.parametrize(
        "data",
        [
            ["not", "a", "scene"],
            {"entities": {"id": "a"}},
            {"entities": ["a"]},
            {"entities": [{"id": 7}]},
            {"entities": [{"id": "a"}, {"id": "a"}]},
            {"entities": [{"id": "a", "tags": "enemy"}]},
            {"entities": [{"id": "a", "components": {"Path_": [1]}}]},
        ],
    )
    def test_a_file_that_makes_no_sense_leaves_the_world_alone(
        self, scene: Scene, serializer: SceneSerializer, stored: Stored, data: Any
    ) -> None:
        stored.data = data

        assert not serializer.load_scene(scene, "s")
        assert scene.entity_manager.get_entity("old") is not None

    def test_what_cannot_be_built_is_skipped_and_said(
        self,
        scene: Scene,
        serializer: SceneSerializer,
        stored: Stored,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        stored.data = {
            "entities": [
                {
                    "id": "bad",
                    "components": {"Path_": {"points": [{"x": "left", "y": 0}]}},
                },
                {"id": "renamed", "components": {"Path_": {"velocity": 3, "speed": 2}}},
            ]
        }

        assert serializer.load_scene(scene, "s")

        bad = scene.entity_manager.get_entity("bad")
        renamed = scene.entity_manager.get_entity("renamed")
        assert bad is not None and not bad.has_component(Path_)
        assert renamed is not None and renamed.get_component(Path_).speed == 2
        said = caplog.text
        assert "Entity 'bad': component 'Path_' is skipped" in said
        assert "no field(s) ['velocity']" in said


@pytest.mark.parametrize("name", ["camera", "render_system", "prefab_factory"])
def test_what_a_scene_draws_with_says_when_it_is_there(name: str) -> None:
    scene = Scene("early")

    assert not scene.has_camera
    with pytest.raises(SceneNotReadyError, match=r"'early'.*on_enter"):
        getattr(scene, name)
