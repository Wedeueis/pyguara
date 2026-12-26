"""What the solver reports, what stops a mover, and what a system waits for."""

from __future__ import annotations

import math
from typing import Any

import pytest

from pyguara.common.components import Transform
from pyguara.common.spatial import SpatialHash
from pyguara.common.types import Vector2
from pyguara.ecs.entity import Entity
from pyguara.ecs.manager import EntityManager
from pyguara.events.dispatcher import EventDispatcher
from pyguara.kits.topdown_movement.body import TopDownBody
from pyguara.kits.topdown_movement.system import TopDownSystem
from pyguara.physics.backends.rapier_impl import RapierEngine
from pyguara.physics.bounds import character_bounds, collider_bounds, collider_outline
from pyguara.physics.character_mover import CharacterMover
from pyguara.physics.collision_system import CollisionSystem
from pyguara.physics.components import (
    CharacterBody,
    Collider,
    ExtraColliders,
    MovingSolid,
    RigidBody,
)
from pyguara.physics.events import (
    OnCollisionBegin,
    OnCollisionEnd,
    OnCollisionPersist,
    OnTriggerEnter,
    OnTriggerExit,
    OnTriggerStay,
    OnVolumeEnter,
)
from pyguara.physics.joint_system import JointSystem
from pyguara.physics.joints import Joint, create_motor_joint, create_pin_joint
from pyguara.physics.physics_system import PhysicsSystem
from pyguara.physics.solid_mover import SolidMover
from pyguara.physics.solid_system import SolidSystem
from pyguara.physics.trigger_system import TriggerSystem
from pyguara.physics.trigger_volume import TriggerVolume
from pyguara.physics.types import (
    BodyType,
    CollisionLayer,
    PhysicsMaterial,
    ShapeType,
)

DT = 1.0 / 60.0
HALF = Vector2(10, 10)
GHOST = CollisionLayer(category=2, mask=2)


class World:
    """A world of entities, wired as `Scene.use_physics()` wires one."""

    def __init__(self, gravity: float = 0.0) -> None:
        self.entities = EntityManager()
        self.dispatcher = EventDispatcher()
        self.engine = RapierEngine()
        self.collisions = CollisionSystem(self.dispatcher)
        self.engine.set_collision_system(self.collisions)
        self.physics = PhysicsSystem(
            self.engine, self.entities, self.dispatcher, Vector2(0, gravity)
        )
        self.joints = JointSystem(
            self.engine, self.entities, self.dispatcher, self.physics
        )
        self.triggers = TriggerSystem(
            self.entities, self.dispatcher, self.engine, self.physics
        )
        self.mover = CharacterMover(self.engine)
        self.seen: list[Any] = []

    def record(self, *kinds: type[Any]) -> None:
        for kind in kinds:
            self.dispatcher.subscribe(kind, self.seen.append)

    def names(self) -> list[str]:
        return [type(event).__name__ for event in self.seen]

    def body(
        self, at: Vector2, size: Any, kind: BodyType = BodyType.STATIC, **collider: Any
    ) -> Entity:
        entity = self.entities.create_entity()
        entity.add_component(Transform(position=at))
        entity.add_component(RigidBody(body_type=kind))
        entity.add_component(Collider(dimensions=list(size), **collider))
        return entity

    def tick(self, count: int = 1) -> None:
        for _ in range(count):
            self.triggers.update(DT)
            self.joints.update(DT)
            self.physics.update(DT)

    def move(
        self, start: Vector2, by: Vector2, step_height: int = 0, layer: Any = None
    ) -> Any:
        """Move a 20x20 character, natively and by the mover's loop alike."""
        self.physics.sync_kinematic_transforms()
        native = self.mover.move(start, HALF, by, step_height=step_height, layer=layer)
        looped = CharacterMover(self.engine)
        looped._sweep = None
        assert (
            looped.move(start, HALF, by, step_height=step_height, layer=layer) == native
        )
        return native


@pytest.fixture
def world() -> World:
    return World()


# --- what a step reports -------------------------------------------------------


def test_a_contact_is_reported_once_a_tick() -> None:
    """Not once for each of the four substeps."""
    world = World(gravity=900.0)
    world.record(OnCollisionBegin, OnCollisionPersist, OnCollisionEnd)
    world.body(Vector2(0, 50), (200, 20))
    world.body(Vector2(0, 29.9), (20, 20), BodyType.DYNAMIC)
    for count in range(1, 6):
        world.tick()
        assert len(world.seen) == count
    assert world.names() == ["OnCollisionBegin"] + ["OnCollisionPersist"] * 4


def test_the_impulse_reported_is_the_whole_ticks() -> None:
    """A box at rest is held up by its weight times the tick."""
    world = World(gravity=900.0)
    world.record(OnCollisionPersist)
    world.body(Vector2(0, 50), (200, 20))
    world.body(Vector2(0, 30), (20, 20), BodyType.DYNAMIC)
    world.tick(20)
    assert world.seen[-1].impulse == pytest.approx(400 * 900 * DT, rel=0.05)


def test_a_bounce_within_a_tick_begins_and_ends(world: World) -> None:
    from pyguara.physics.types import PhysicsMaterial

    rubber = PhysicsMaterial(friction=0.0, restitution=1.0)
    world.record(OnCollisionBegin, OnCollisionPersist, OnCollisionEnd)
    world.body(Vector2(0, 100), (400, 20), material=rubber)
    ball = world.body(Vector2(0, 0), (20, 20), BodyType.DYNAMIC, material=rubber)
    ball.get_component(RigidBody).velocity = Vector2(0, 6000)
    world.tick(4)
    assert ball.get_component(RigidBody).velocity.y < 0
    assert world.names() == ["OnCollisionBegin", "OnCollisionEnd"]


def test_two_sensors_each_hear_of_the_other(world: World) -> None:
    world.record(OnTriggerEnter)
    first = world.body(Vector2(0, 0), (40, 40), is_sensor=True)
    second = world.body(Vector2(10, 0), (40, 40), BodyType.KINEMATIC, is_sensor=True)
    world.tick()
    assert {(e.trigger_entity, e.other_entity) for e in world.seen} == {
        (first.id, second.id),
        (second.id, first.id),
    }


def test_something_of_two_shapes_leaves_when_the_last_of_them_does(
    world: World,
) -> None:
    world.record(OnTriggerEnter, OnTriggerExit, OnTriggerStay)
    zone = world.body(Vector2(0, 0), (100, 100), is_sensor=True)
    walker = world.body(Vector2(0, 0), (20, 20), BodyType.KINEMATIC)
    walker.add_component(
        ExtraColliders([Collider(dimensions=[20, 20], offset=Vector2(60, 0))])
    )
    world.tick(2)
    assert world.names() == ["OnTriggerEnter", "OnTriggerStay"]
    world.seen.clear()

    walker.get_component(Transform).position = Vector2(40, 0)
    world.tick(2)
    assert "OnTriggerExit" not in world.names()
    assert world.collisions.is_in_trigger(zone.id, walker.id)
    assert not world.collisions.is_in_trigger(walker.id, zone.id)

    walker.get_component(Transform).position = Vector2(400, 0)
    world.tick(2)
    assert world.names().count("OnTriggerExit") == 1
    assert world.collisions.get_active_trigger_count() == 0


def test_two_that_touch_by_one_shape_still_are_colliding() -> None:
    system = CollisionSystem(EventDispatcher())
    for _ in range(2):
        system.on_collision_begin("a", "b", Vector2(0, 0), Vector2(0, 1), 1.0, None)
    system.on_collision_end("a", "b", None)
    assert system.is_colliding("b", "a")
    system.on_collision_end("a", "b", None)
    assert not system.is_colliding("a", "b")
    system.on_collision_end("a", "b", None)
    assert system.get_active_collision_count() == 0


# --- what stops a mover ---------------------------------------------------------


def test_a_mover_goes_up_through_a_one_way_platform_and_lands_on_it(
    world: World,
) -> None:
    world.body(Vector2(0, 0), (200, 10), one_way=True)
    risen = world.move(Vector2(0, 40), Vector2(0, -80))
    assert risen.position == Vector2(0, -40)
    assert not risen.hit_y
    # Started inside it, too: a fall out of it is not stopped half way.
    assert not world.move(Vector2(0, 2), Vector2(0, 30)).hit_y
    landed = world.move(Vector2(0, -40), Vector2(0, 80))
    assert landed.position == Vector2(0, -15)
    assert landed.grounded


def test_a_mover_walks_through_a_one_way_platform_from_the_side(world: World) -> None:
    world.body(Vector2(0, 60), (400, 20))
    world.body(Vector2(0, 40), (40, 6), one_way=True)
    for step_height in (0, 1):
        walked = world.move(Vector2(-60, 40), Vector2(120, 0), step_height)
        assert walked.position == Vector2(60, 40)
        assert not walked.hit_x


def test_a_mover_climbs_and_descends_a_one_way_slope(world: World) -> None:
    ramp = [Vector2(-100, 50), Vector2(100, -50)]
    world.body(
        Vector2(0, 0), (), shape_type=ShapeType.SEGMENT, points=ramp, one_way=True
    )
    ground = world.move(Vector2(-50, -30), Vector2(0, 100))
    assert ground.grounded
    up = world.move(ground.position, Vector2(80, 0), step_height=1)
    assert up.position.y == pytest.approx(ground.position.y - 40, abs=2)
    down = world.move(up.position, Vector2(-80, 0), step_height=1)
    assert down.position.y == pytest.approx(ground.position.y, abs=2)


def test_probing_does_not_find_a_one_way_platform_from_inside(world: World) -> None:
    platform = world.body(Vector2(0, 0), (200, 10), one_way=True)
    world.physics.sync_kinematic_transforms()
    down = Vector2(0, 1)
    assert world.mover.probe(Vector2(0, -15), HALF, down) == platform.id
    assert world.mover.probe(Vector2(0, -8), HALF, down) is None
    assert world.mover.probe(Vector2(0, 15), HALF, Vector2(0, -1)) is None


@pytest.mark.parametrize(
    "wall, walker",
    [
        (CollisionLayer(), CollisionLayer(category=2, mask=2)),
        (CollisionLayer(category=1, mask=1), CollisionLayer(category=2)),
        (CollisionLayer(group=3), CollisionLayer(group=3)),
    ],
)
def test_a_mover_passes_what_its_layer_does_not_collide_with(
    world: World, wall: CollisionLayer, walker: CollisionLayer
) -> None:
    """Either of the two may refuse, as between two bodies."""
    world.body(Vector2(50, 0), (20, 100), layer=wall)
    assert world.move(Vector2(0, 0), Vector2(100, 0), layer=walker).position.x == 100
    stopped = world.move(Vector2(0, 0), Vector2(100, 0), layer=CollisionLayer())
    assert stopped.position.x == 30
    assert world.move(Vector2(0, 0), Vector2(100, 0)).position.x == 30


@pytest.mark.parametrize("batched", [True, False])
def test_a_top_down_body_goes_by_its_colliders_layer(
    world: World, batched: bool
) -> None:
    world.body(Vector2(50, 0), (20, 100))
    system = TopDownSystem(world.entities, world.engine, SpatialHash[str]())
    if not batched:
        system._step_bodies = None
    walkers = []
    for layer in (GHOST, CollisionLayer()):
        walker = world.entities.create_entity()
        walker.add_component(Transform(position=Vector2(0, 0)))
        walker.add_component(Collider(dimensions=[20, 20], layer=layer))
        walker.add_component(TopDownBody(velocity=Vector2(600, 0)))
        walkers.append(walker)
    world.physics.sync_kinematic_transforms()
    for _ in range(10):
        system.update(DT)
    ghost, solid = (w.get_component(Transform).position.x for w in walkers)
    assert (ghost, solid) == (100, 30)


def test_a_parented_character_is_where_it_is_drawn(world: World) -> None:
    """Its own position is within its parent, not in the world."""
    from pyguara.common.components import set_parent

    world.body(Vector2(150, 0), (20, 100))
    walker = world.entities.create_entity()
    transform = walker.add_component(Transform(position=Vector2(0, 0)))
    walker.add_component(Collider(dimensions=[20, 20]))
    walker.add_component(TopDownBody(velocity=Vector2(600, 0)))
    set_parent(transform, Transform(position=Vector2(100, 0)), False)
    world.physics.sync_kinematic_transforms()
    system = TopDownSystem(world.entities, world.engine, SpatialHash[str]())
    for _ in range(10):
        system.update(DT)
    assert transform.world_position.x == 130


# --- the box around a collider ---------------------------------------------------


@pytest.mark.parametrize(
    "collider",
    [
        Collider(dimensions=[60, 20], offset=Vector2(10, 4)),
        Collider(shape_type=ShapeType.CAPSULE, dimensions=[20, 80]),
        Collider(shape_type=ShapeType.CIRCLE, dimensions=[12], offset=Vector2(9, 0)),
        Collider(
            shape_type=ShapeType.POLYGON,
            points=[Vector2(-30, 10), Vector2(40, 10), Vector2(0, -25)],
            offset=Vector2(3, 5),
        ),
    ],
    ids=["box", "capsule", "circle", "polygon"],
)
@pytest.mark.parametrize("turned", [0.0, 0.4, -2.0])
def test_the_box_holds_the_outline_and_no_more(
    collider: Collider, turned: float
) -> None:
    transform = Transform(position=Vector2(100, -40), rotation=turned)
    centre, half = collider_bounds(transform, collider, Vector2(0, 0))
    outline = collider_outline(transform, collider)
    for low, high, middle, extent in (
        (min(p.x for p in outline), max(p.x for p in outline), centre.x, half.x),
        (min(p.y for p in outline), max(p.y for p in outline), centre.y, half.y),
    ):
        # The outline of a round shape is made of short straight steps.
        assert middle - extent == pytest.approx(low, abs=0.8)
        assert middle + extent == pytest.approx(high, abs=0.8)


def test_a_characters_box_does_not_turn() -> None:
    collider = Collider(dimensions=[20, 60], offset=Vector2(0, -30))
    leaning = Transform(position=Vector2(5, 5), rotation=1.0)
    centre, half = character_bounds(leaning, collider, Vector2(0, 0))
    assert (centre, half) == (Vector2(5, -25), Vector2(10, 30))


# --- solids that move ------------------------------------------------------------


def _actor(world: World, at: Vector2, layer: Any = None) -> Transform:
    entity = world.entities.create_entity()
    transform = entity.add_component(Transform(position=at))
    entity.add_component(CharacterBody())
    entity.add_component(Collider(dimensions=[20, 20], layer=layer or CollisionLayer()))
    return transform


def _platform(world: World, **collider: Any) -> Entity:
    platform = world.body(Vector2(0, 0), (100, 10), BodyType.KINEMATIC, **collider)
    platform.add_component(MovingSolid())
    return platform


def test_a_moving_one_way_platform_leaves_who_is_under_it(world: World) -> None:
    platform = _platform(world, one_way=True)
    under, rider = _actor(world, Vector2(0, 17)), _actor(world, Vector2(0, -15))
    mover = SolidMover(world.entities, world.engine)
    delta = Vector2(0, 6)
    platform.get_component(Transform).position += delta
    world.physics.sync_kinematic_transforms()
    mover.move_solid(platform, delta)
    assert under.position == Vector2(0, 17)
    assert rider.position == Vector2(0, -9)


def test_a_platform_does_not_carry_who_it_does_not_touch(world: World) -> None:
    platform = _platform(world)
    ghost = _actor(world, Vector2(0, -15), GHOST)
    platform.get_component(Transform).position += Vector2(8, 0)
    world.physics.sync_kinematic_transforms()
    SolidMover(world.entities, world.engine).move_solid(platform, Vector2(8, 0))
    assert ghost.position == Vector2(0, -15)


def test_a_solid_that_starts_far_away_does_not_throw_its_rider(world: World) -> None:
    """Its first tick is not a move there from the origin."""
    platform = _platform(world)
    transform = platform.get_component(Transform)
    transform.position = Vector2(500, 0)
    transform.previous_position = Vector2(0, 0)
    transform.interpolate = False
    rider = _actor(world, Vector2(500, -15))
    system = SolidSystem(world.entities, SolidMover(world.entities, world.engine))
    system.update(DT)
    assert rider.position == Vector2(500, -15)
    transform.position = Vector2(503, 0)
    system.update(DT)
    assert rider.position == Vector2(503, -15)


# --- systems that need each other --------------------------------------------------


def test_a_joint_holds_from_the_first_step() -> None:
    """The rod is the length of the gap the game left, before either fell."""
    world = World(gravity=900.0)
    hook = world.body(Vector2(0, 0), (4, 4))
    weight = world.body(Vector2(0, 50), (20, 20), BodyType.DYNAMIC)
    hook.add_component(create_pin_joint(weight.id))
    world.tick(60)
    assert weight.get_component(Transform).position.y == pytest.approx(50, abs=0.5)


def test_a_joint_edited_in_place_is_built_again(world: World) -> None:
    base = world.body(Vector2(0, 0), (4, 4))
    wheel = world.body(Vector2(60, 0), (20, 20), BodyType.DYNAMIC)
    joint = base.add_component(create_motor_joint(wheel.id, 4.0))
    world.tick(30)
    spin = wheel.get_component(RigidBody)
    assert spin.angular_velocity == pytest.approx(4.0, rel=0.02)
    joint.motor_speed = -2.0
    world.entities.notify_component_changed(base.id, Joint)
    world.tick(30)
    assert spin.angular_velocity == pytest.approx(-2.0, rel=0.02)


def test_a_volume_finds_who_is_in_it_on_its_first_tick(world: World) -> None:
    world.record(OnVolumeEnter)
    volume = world.entities.create_entity()
    volume.add_component(Transform(position=Vector2(0, 0)))
    volume.add_component(TriggerVolume(dimensions=[50, 50]))
    _actor(world, Vector2(10, 0))
    world.tick()
    assert len(world.seen) == 1


def test_a_trigger_system_that_is_done_listens_no_more(world: World) -> None:
    world.triggers.cleanup()
    volume = world.entities.create_entity()
    volume.add_component(TriggerVolume(dimensions=[50, 50]))
    world.record(OnVolumeEnter)
    world.dispatcher.dispatch(OnTriggerEnter(volume.id, "someone"))
    assert world.seen == []


def test_a_disabled_entity_is_parked_once(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every later tick used to look for it again."""
    parked = world.body(Vector2(0, 0), (10, 10))
    world.body(Vector2(50, 0), (10, 10))
    world.tick()
    world.entities.set_entity_enabled(parked.id, False)
    looks: list[int] = []
    look = world.physics._park_missing
    monkeypatch.setattr(
        world.physics, "_park_missing", lambda: (looks.append(1), look())
    )
    world.tick(5)
    assert len(looks) == 1
    world.entities.set_entity_enabled(parked.id, True)
    world.tick()
    assert world.engine.overlap_box(Vector2(0, 0), HALF) == parked.id
    world.entities.set_entity_enabled(parked.id, False)
    world.tick(3)
    world.entities.remove_entity(parked.id)
    world.tick(3)
    assert len(looks) == 2


# --- numbers that would never leave the world ---------------------------------------


@pytest.mark.parametrize("bad", [math.nan, math.inf])
def test_the_world_refuses_what_is_not_a_number(world: World, bad: float) -> None:
    entity = world.body(Vector2(0, 0), (10, 10), BodyType.DYNAMIC)
    world.tick()
    body: Any = entity.get_component(RigidBody)._body_handle
    for write in (
        lambda: setattr(body, "position", Vector2(bad, 0)),
        lambda: setattr(body, "velocity", Vector2(0, bad)),
        lambda: setattr(body, "rotation", bad),
        lambda: setattr(body, "angular_velocity", bad),
        lambda: body.apply_force(Vector2(bad, 0)),
        lambda: body.apply_impulse(Vector2(0, bad)),
    ):
        with pytest.raises(ValueError, match="finite"):
            write()
    world.tick()
    assert body.position == Vector2(0, 0)


@pytest.mark.parametrize("size", [(0, 10), (10, -4), (math.nan, 5)])
def test_a_box_without_a_size_is_refused(world: World, size: Any) -> None:
    world.body(Vector2(0, 0), size)
    with pytest.raises(ValueError, match="must be above 0"):
        world.tick()


def test_a_body_that_cannot_move_is_drawn_where_it_is(world: World) -> None:
    wall = world.body(Vector2(0, 0), (10, 10))
    crate = world.body(Vector2(50, 0), (10, 10), BodyType.DYNAMIC)
    world.tick()
    assert not wall.get_component(Transform).interpolate
    assert crate.get_component(Transform).interpolate

    wall.get_component(RigidBody).body_type = BodyType.KINEMATIC
    world.entities.notify_component_changed(wall.id, RigidBody)
    transform = wall.get_component(Transform)
    transform.previous_position = Vector2(-900, 0)
    world.tick()
    assert transform.interpolate
    assert transform.previous_position == transform.position


def test_the_nearest_hit_is_the_first_of_all_of_them() -> None:
    import random

    engine, chance = RapierEngine(), random.Random(6)
    engine.initialize(Vector2(0, 0))
    for index in range(60):
        at = Vector2(chance.uniform(0, 400), chance.uniform(0, 400))
        body = engine.create_body(f"body{index}", BodyType.STATIC, at)
        layer = CollisionLayer(category=1 << (index % 3))
        for offset in (Vector2(0, 0), Vector2(15, 0)):
            engine.add_shape(
                body, ShapeType.BOX, [20.0, 20.0], offset, PhysicsMaterial(), layer,
                is_sensor=index % 7 == 0,
            )  # fmt: skip
    hits = 0
    for _ in range(300):
        start = Vector2(chance.uniform(0, 400), chance.uniform(0, 400))
        end = Vector2(chance.uniform(0, 400), chance.uniform(0, 400))
        mask = chance.choice([1, 2, 5, 0xFFFFFFFF])
        every = engine.raycast_all(start, end, mask)
        ignored = every[0].entity_id if every and chance.random() < 0.5 else None
        every = engine.raycast_all(start, end, mask, ignored)

        nearest = engine.raycast(start, end, mask, ignored)

        if not every:
            assert nearest is None
            continue
        hits += 1
        assert nearest is not None
        assert nearest.distance == pytest.approx(every[0].distance, abs=1e-9)
        tied = [hit for hit in every if hit.distance - every[0].distance < 1e-9]
        assert nearest.entity_id in [hit.entity_id for hit in tied]
        if len(tied) == 1:
            assert nearest.normal == every[0].normal
    assert hits > 100
    assert engine.raycast(Vector2(1, 1), Vector2(1, 1)) is None
