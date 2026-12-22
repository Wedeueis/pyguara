"""Every component the engine registers survives a saved scene and a prefab."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from pyguara.application.bootstrap import create_headless_application
from pyguara.common.components import Transform
from pyguara.common.types import Vector2
from pyguara.events.dispatcher import EventDispatcher
from pyguara.kits.action_combat import Hurtbox
from pyguara.persistence.manager import PersistenceManager
from pyguara.physics.components import CharacterBody, Collider, ExtraColliders
from pyguara.physics.trigger_volume import EntityTags, TriggerVolume
from pyguara.physics.types import CollisionLayer, PhysicsMaterial, ShapeType
from pyguara.prefabs.factory import PrefabFactory
from pyguara.prefabs.registry import ComponentRegistry
from pyguara.prefabs.types import PrefabData
from pyguara.scene.base import Scene
from pyguara.scene.serializer import SceneSerializer


class _Empty(Scene):
    def on_enter(self) -> None:
        """Nothing."""


def _components() -> list[Any]:
    wall = Collider(
        shape_type=ShapeType.POLYGON,
        points=[Vector2(0, 0), Vector2(40, 0), Vector2(0, 30)],
        layer=CollisionLayer(category=2, mask=5),
        material=PhysicsMaterial(friction=0.1),
    )
    return [
        Transform(position=Vector2(3, 4), rotation=0.5),
        wall,
        ExtraColliders([Collider(dimensions=[8.0, 9.0], offset=Vector2(1, 2))]),
        CharacterBody(velocity=Vector2(7, 8)),
        TriggerVolume(dimensions=[5.0, 6.0], tags={"player", "dog"}),
        EntityTags(tags={"b", "a"}),
    ]


def _check(entity: Any) -> None:
    collider = entity.get_component(Collider)
    assert collider.shape_type is ShapeType.POLYGON
    assert collider.points == [Vector2(0, 0), Vector2(40, 0), Vector2(0, 30)]
    assert collider.layer == CollisionLayer(category=2, mask=5)
    assert collider.material == PhysicsMaterial(friction=0.1)
    (extra,) = entity.get_component(ExtraColliders).colliders
    assert isinstance(extra, Collider)
    assert (extra.dimensions, extra.offset) == ([8.0, 9.0], Vector2(1, 2))
    assert entity.get_component(CharacterBody).velocity == Vector2(7, 8)
    volume = entity.get_component(TriggerVolume)
    assert volume.tags == {"player", "dog"} and volume.is_empty()
    assert entity.get_component(EntityTags).tags == {"a", "b"}


@pytest.fixture
def app() -> Any:
    application = create_headless_application()
    registry = application.container.get(ComponentRegistry)
    for kind in (CharacterBody, TriggerVolume, EntityTags, Hurtbox):
        if not registry.has(kind.__name__):
            registry.register(kind)
    yield application
    application.shutdown()


def _scene(app: Any, name: str) -> Scene:
    scene = _Empty(name, app.container.get(EventDispatcher))
    app._scene_manager.register(scene)
    return scene


def test_through_a_saved_scene(app: Any, tmp_path: Path) -> None:
    from pyguara.persistence.storage import FileStorageBackend

    persistence = PersistenceManager(FileStorageBackend(tmp_path))
    registry = app.container.get(ComponentRegistry)
    serializer = SceneSerializer(persistence, registry)
    before, after = _scene(app, "before"), _scene(app, "after")
    entity = before.entity_manager.create_entity("wall")
    for component in _components():
        entity.add_component(component)
    entity.get_component(TriggerVolume).entities_inside.add("someone")

    assert serializer.save_scene(before, "level")
    assert serializer.load_scene(after, "level")
    loaded = after.entity_manager.get_entity("wall")
    assert loaded is not None
    _check(loaded)


def test_through_a_prefab(app: Any) -> None:
    registry = app.container.get(ComponentRegistry)
    serializer = SceneSerializer(app.container.get(PersistenceManager), registry)
    data = {type(c).__name__: serializer._serialize_component(c) for c in _components()}
    prefab = PrefabData(name="wall", components=json.loads(json.dumps(data)))
    scene = _scene(app, "level")

    _check(PrefabFactory(scene.entity_manager, registry).create(prefab))


def test_a_misspelt_component_is_named(app: Any) -> None:
    registry = app.container.get(ComponentRegistry)
    prefab = PrefabData(name="wall", components={"Colider": {}})
    with pytest.raises(ValueError, match="'wall'.*'Colider'; did you mean Collider"):
        PrefabFactory(_scene(app, "x").entity_manager, registry).create(prefab)
