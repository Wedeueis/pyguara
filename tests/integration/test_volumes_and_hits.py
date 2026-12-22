"""Trigger volumes and hitboxes in a scene's own physics, nothing mocked."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from pyguara.application.bootstrap import create_headless_application
from pyguara.common.components import Transform
from pyguara.common.types import Vector2
from pyguara.ecs.entity import Entity
from pyguara.events.dispatcher import EventDispatcher
from pyguara.graphics.events import AnimationFrameEvent
from pyguara.kits.action_combat import (
    ActiveFrameSystem,
    ActiveFrameWindow,
    Health,
    Hitbox,
    HitboxSystem,
    Hurtbox,
)
from pyguara.physics.components import CharacterBody, Collider, RigidBody
from pyguara.physics.events import OnVolumeEnter, OnVolumeExit
from pyguara.physics.trigger_volume import EntityTags, TriggerVolume
from pyguara.physics.types import BodyType, CollisionLayer
from pyguara.scene.base import Scene

DT = 1 / 60


class _Arena(Scene):
    def __init__(self, dispatcher: EventDispatcher) -> None:
        super().__init__("arena", dispatcher)
        self.log: list[tuple[str, str, str]] = []

    def on_enter(self) -> None:
        self.use_physics(gravity=Vector2(0, 0))
        dispatcher = self.event_dispatcher
        self.system_manager.register(HitboxSystem(self.entity_manager, dispatcher))
        self.system_manager.register(ActiveFrameSystem(self.entity_manager, dispatcher))
        dispatcher.subscribe(OnVolumeEnter, self._entered)
        dispatcher.subscribe(OnVolumeExit, self._left)

    def _entered(self, event: OnVolumeEnter) -> None:
        self.log.append(("in", event.volume_entity, event.other_entity))

    def _left(self, event: OnVolumeExit) -> None:
        self.log.append(("out", event.volume_entity, event.other_entity))

    def tick(self, count: int = 2) -> None:
        for _ in range(count):
            self.system_manager.update(DT)
            self.entity_manager.flush_pending_removals()

    def volume(self, name: str = "zone", x: float = 0, **options: object) -> Entity:
        entity = self.entity_manager.create_entity(name)
        entity.add_component(Transform(position=Vector2(x, 0)))
        entity.add_component(TriggerVolume(dimensions=[40.0, 40.0], **options))
        return entity

    def someone(self, name: str, x: float = 0, *, swept: bool) -> Entity:
        entity = self.entity_manager.create_entity(name)
        entity.add_component(Transform(position=Vector2(x, 0)))
        entity.add_component(Collider(dimensions=[10.0, 10.0]))
        entity.add_component(Health(current=100.0, max_health=100.0))
        entity.add_component(Hurtbox())
        if swept:
            entity.add_component(CharacterBody())
        else:
            entity.add_component(RigidBody(body_type=BodyType.KINEMATIC))
        return entity


@pytest.fixture
def arena() -> Iterator[_Arena]:
    app = create_headless_application()
    scene = _Arena(app.container.get(EventDispatcher))
    app._scene_manager.register(scene)
    app._scene_manager.switch_to("arena")
    yield scene
    app.shutdown()


@pytest.mark.parametrize("swept", [True, False], ids=["character", "body"])
def test_a_volume_sees_someone_come_and_go(arena: _Arena, swept: bool) -> None:
    zone = arena.volume()
    hero = arena.someone("hero", x=100, swept=swept)
    arena.tick()
    assert arena.log == []

    hero.get_component(Transform).position = Vector2(10, 0)
    arena.tick()
    assert zone.get_component(TriggerVolume).contains_entity("hero")
    hero.get_component(Transform).position = Vector2(100, 0)
    arena.tick()
    assert arena.log == [("in", "zone", "hero"), ("out", "zone", "hero")]


@pytest.mark.parametrize("swept", [True, False], ids=["character", "body"])
def test_someone_destroyed_inside_has_left(arena: _Arena, swept: bool) -> None:
    zone = arena.volume()
    arena.someone("hero", swept=swept)
    arena.tick()
    arena.entity_manager.remove_entity("hero")
    arena.tick()

    assert zone.get_component(TriggerVolume).is_empty()
    assert arena.log[-1] == ("out", "zone", "hero")


@pytest.mark.parametrize("swept", [True, False], ids=["character", "body"])
def test_an_attack_hits_only_while_it_is_on_and_once(
    arena: _Arena, swept: bool
) -> None:
    sword = arena.volume("sword", active=False)
    sword.add_component(Hitbox(damage=10.0))
    sword.add_component(ActiveFrameWindow("swing", "recover"))
    target = arena.someone("target", swept=swept).get_component(Health)
    arena.tick(5)
    assert target.current == 100.0

    def frame(name: str) -> None:
        arena.event_dispatcher.dispatch(
            AnimationFrameEvent(entity_id="sword", clip_name="slash", name=name)
        )

    for swing in (1, 2):
        frame("swing")
        arena.tick(5)
        frame("recover")
        arena.tick(5)
        assert target.current == 100.0 - 10.0 * swing


def test_a_one_shot_volume_takes_one_and_still_hits(arena: _Arena) -> None:
    mine = arena.volume("mine", one_shot=True)
    mine.add_component(Hitbox(damage=10.0))
    first = arena.someone("first", swept=True).get_component(Health)
    second = arena.someone("second", swept=True).get_component(Health)
    arena.tick(5)

    assert sorted((first.current, second.current)) == [90.0, 100.0]


def test_only_the_tags_and_layers_it_accepts(arena: _Arena) -> None:
    zone = arena.volume(tags={"player"})
    arena.someone("enemy", swept=True)
    arena.someone("player", swept=True).add_component(EntityTags(tags={"player"}))
    ghost = arena.someone("ghost", swept=True)
    ghost.add_component(EntityTags(tags={"player"}))
    ghost.get_component(Collider).layer = CollisionLayer(mask=0b10)
    arena.tick()

    assert zone.get_component(TriggerVolume).entities_inside == {"player"}
