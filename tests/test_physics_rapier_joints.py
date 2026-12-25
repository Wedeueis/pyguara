"""Rapier's joints keep the meaning each joint type has.

The joint types map onto constraints as they did on Chipmunk (`PIN` is a
rod, `DISTANCE` a pair of limits), and what is held here is that
mapping's behaviour, to a pixel or a degree.
"""

from __future__ import annotations

import math
from typing import Any

import pytest

from pyguara.common.types import Vector2
from pyguara.physics.backends.rapier_impl import DEFAULT_SUBSTEPS, RapierEngine
from pyguara.physics.types import (
    BodyType,
    CollisionLayer,
    JointType,
    PhysicsMaterial,
    ShapeType,
)

DT = 1.0 / 60.0
SOLID = PhysicsMaterial(friction=0.5, restitution=0.0, density=1.0)
ORIGIN = Vector2(0, 0)


@pytest.fixture
def engine() -> Any:
    built: Any = RapierEngine()
    built.initialize(Vector2(0, 980))
    yield built
    built.cleanup()


def _box(
    engine: Any,
    entity: str,
    at: Vector2,
    kind: BodyType = BodyType.DYNAMIC,
    **body: Any,
) -> Any:
    handle = engine.create_body(entity, kind, at, **body)
    engine.add_shape(
        handle, ShapeType.BOX, [20, 20], ORIGIN, SOLID, CollisionLayer(), False
    )
    return handle


def _joint(
    engine: Any,
    a: Any,
    b: Any,
    kind: JointType,
    low: float = 0.0,
    high: float = 0.0,
    stiffness: float = 0.0,
    damping: float = 0.0,
    max_force: float = 0.0,
    collide: bool = False,
    **more: Any,
) -> Any:
    return engine.create_joint(
        a,
        b,
        kind,
        ORIGIN,
        ORIGIN,
        low,
        high,
        stiffness,
        damping,
        max_force,
        collide,
        **more,
    )


def _run(engine: Any, seconds: float) -> None:
    for _ in range(round(seconds / DT)):
        engine.update(DT)


def _distance(a: Any, b: Any) -> float:
    return (a.position - b.position).length


def test_a_pin_is_a_rod_at_the_starting_distance(engine: Any) -> None:
    anchor = _box(engine, "anchor", Vector2(0, 0), BodyType.STATIC)
    bob = _box(engine, "bob", Vector2(100, 0))
    _joint(engine, anchor, bob, JointType.PIN)
    _run(engine, 2.0)
    assert _distance(anchor, bob) == pytest.approx(100.0, abs=1.0)
    assert bob.position.y > 20, "it swung down"


def test_distance_limits_hold_the_far_end(engine: Any) -> None:
    anchor = _box(engine, "anchor", Vector2(0, 0), BodyType.STATIC)
    bob = _box(engine, "bob", Vector2(0, 40))
    _joint(engine, anchor, bob, JointType.DISTANCE, 30.0, 120.0)
    _run(engine, 2.0)
    assert _distance(anchor, bob) == pytest.approx(120.0, abs=1.5)


def test_a_slider_keeps_to_its_line_and_its_limits(engine: Any) -> None:
    """Pushed sideways and spun, it goes only down the line it is on."""
    anchor = _box(engine, "anchor", Vector2(0, 0), BodyType.STATIC)
    bob = _box(engine, "bob", Vector2(0, 40))
    _joint(engine, anchor, bob, JointType.SLIDER, 30.0, 80.0, axis=Vector2(0, 2))
    bob.velocity = Vector2(300, 0)
    bob.angular_velocity = 6.0
    _run(engine, 2.0)
    assert bob.position.x == pytest.approx(0.0, abs=0.5)
    assert bob.position.y == pytest.approx(80.0, abs=1.5)
    assert bob.rotation == pytest.approx(0.0, abs=0.02)


def test_a_slider_slides_along_an_axis_of_its_first_body(engine: Any) -> None:
    """The bodies also keep the angle they had when they were joined."""
    rail = _box(engine, "rail", Vector2(0, 0), BodyType.STATIC)
    rail.rotation = math.pi / 6
    car = _box(engine, "car", Vector2(50, 0).rotated(math.pi / 6), gravity_scale=0.0)
    car.rotation = 1.0
    _joint(engine, rail, car, JointType.SLIDER, 0.0, 100.0)
    car.velocity = Vector2(0, 100)
    _run(engine, 3.0)
    along = car.position.rotated(-math.pi / 6)
    assert along.y == pytest.approx(0.0, abs=0.5)
    assert along.x == pytest.approx(100.0, abs=1.5)
    assert car.rotation == pytest.approx(1.0, abs=0.02)


@pytest.mark.parametrize("ratio", [2.0, -0.5])
def test_a_gear_turns_the_second_body_by_its_ratio(engine: Any, ratio: float) -> None:
    """More than once round, so the angles have to be counted, not compared."""
    first = _box(engine, "first", Vector2(0, 0), gravity_scale=0.0)
    second = _box(engine, "second", Vector2(90, 0), gravity_scale=0.0)
    second.rotation = 0.7
    _joint(engine, first, second, JointType.GEAR, ratio=ratio)
    first.angular_velocity = 5.0
    turned = [0.0, 0.0]
    last = [first.rotation, second.rotation]
    for _ in range(180):
        engine.update(DT)
        for i, body in enumerate((first, second)):
            turned[i] += math.remainder(body.rotation - last[i], math.tau)
            last[i] = body.rotation
    assert abs(turned[0]) > math.tau / 4
    assert turned[1] == pytest.approx(ratio * turned[0], abs=0.02)


def test_a_gear_goes_with_either_of_its_bodies(engine: Any) -> None:
    first = _box(engine, "first", Vector2(0, 0), gravity_scale=0.0)
    second = _box(engine, "second", Vector2(90, 0), gravity_scale=0.0)
    _joint(engine, first, second, JointType.GEAR, ratio=2.0)
    engine.destroy_body(second)
    first.angular_velocity = 5.0
    _run(engine, 0.5)
    assert first.angular_velocity == pytest.approx(5.0)


@pytest.mark.parametrize("speed", [6.0, -3.0])
def test_a_motor_spins_its_second_body(engine: Any, speed: float) -> None:
    base = _box(engine, "base", Vector2(0, 0), BodyType.STATIC)
    wheel = _box(engine, "wheel", Vector2(90, 0), gravity_scale=0.0)
    _joint(engine, base, wheel, JointType.MOTOR, motor_speed=speed)
    _run(engine, 0.5)
    assert wheel.angular_velocity == pytest.approx(speed, rel=0.02)


def test_a_motor_has_no_more_torque_than_it_is_given(engine: Any) -> None:
    base = _box(engine, "base", Vector2(0, 0), BodyType.STATIC)
    wheels = []
    for index, torque in enumerate((1000.0, 2000.0)):
        wheel = _box(engine, f"w{index}", Vector2(90, 60 * index), gravity_scale=0.0)
        _joint(
            engine, base, wheel, JointType.MOTOR, max_force=torque, motor_speed=1000.0
        )
        wheels.append(wheel)
    _run(engine, 0.25)
    weak, strong = (wheel.angular_velocity for wheel in wheels)
    assert 0 < weak < 1000.0
    assert strong == pytest.approx(2 * weak, rel=0.02)


def test_equal_distance_limits_are_a_stiff_spring(engine: Any) -> None:
    anchor = _box(engine, "anchor", Vector2(0, 0), BodyType.STATIC)
    bob = _box(engine, "bob", Vector2(0, 50))
    _joint(engine, anchor, bob, JointType.DISTANCE, 50.0, 50.0)
    # Damping 100 on a mass of 400 is underdamped, so it still swings after
    # seconds: the mean length is what settles. 400 mass under 980 gravity
    # on a 10000 spring stretches 39.2.
    samples = []
    for _ in range(600):
        engine.update(DT)
        samples.append(_distance(anchor, bob))
    assert sum(samples) / len(samples) == pytest.approx(89.2, abs=3.0)


def test_a_spring_settles_where_its_force_meets_gravity(engine: Any) -> None:
    anchor = _box(engine, "anchor", Vector2(0, 0), BodyType.STATIC)
    bob = _box(engine, "bob", Vector2(0, 100))
    _joint(
        engine, anchor, bob, JointType.SPRING, 100.0, stiffness=8000.0, damping=600.0
    )
    _run(engine, 4.0)
    # 400 * 980 / 8000 = 49 past the rest length.
    assert _distance(anchor, bob) == pytest.approx(149.0, abs=3.0)


def test_a_gear_turns_the_second_body_with_the_first(engine: Any) -> None:
    engine.initialize(Vector2(0, 0))
    a = _box(engine, "a", Vector2(0, 0))
    b = _box(engine, "b", Vector2(100, 0))
    _joint(engine, a, b, JointType.GEAR)
    a.apply_impulse(Vector2(0, 2000), Vector2(10, 0))
    _run(engine, 0.5)
    assert abs(a.rotation) > math.radians(5.0)
    assert b.rotation == pytest.approx(a.rotation, abs=math.radians(1.0))


def test_a_motor_at_rest_turns_them_together(engine: Any) -> None:
    engine.initialize(Vector2(0, 0))
    a = _box(engine, "a", Vector2(0, 0))
    b = _box(engine, "b", Vector2(100, 0))
    _joint(engine, a, b, JointType.MOTOR)
    a.apply_impulse(Vector2(0, 2000), Vector2(10, 0))
    _run(engine, 0.5)
    assert abs(b.rotation) > math.radians(1.0)
    assert b.rotation == pytest.approx(a.rotation, abs=math.radians(2.0))


@pytest.mark.parametrize("collide", [False, True])
def test_jointed_bodies_collide_only_when_asked(engine: Any, collide: bool) -> None:
    engine.initialize(Vector2(0, 0))
    a = _box(engine, "a", Vector2(0, 0), BodyType.STATIC)
    b = _box(engine, "b", Vector2(5, 0))
    _joint(engine, a, b, JointType.DISTANCE, 0.0, 200.0, collide=collide)
    _run(engine, 0.5)
    pushed_apart = _distance(a, b) > 15.0
    assert pushed_apart is collide


def test_a_destroyed_joint_lets_go(engine: Any) -> None:
    anchor = _box(engine, "anchor", Vector2(0, 0), BodyType.STATIC)
    bob = _box(engine, "bob", Vector2(0, 50))
    joint = _joint(engine, anchor, bob, JointType.PIN)
    _run(engine, 0.5)
    engine.destroy_joint(joint)
    _run(engine, 1.0)
    assert bob.position.y > 200


def test_rapier_refuses_a_force_limit_it_cannot_honour() -> None:
    engine = RapierEngine()
    engine.initialize(Vector2(0, 0))
    a = _box(engine, "a", Vector2(0, 0))
    b = _box(engine, "b", Vector2(50, 0))
    with pytest.raises(NotImplementedError, match="MOTOR"):
        _joint(engine, a, b, JointType.PIN, max_force=100.0)
    _joint(engine, a, b, JointType.MOTOR, max_force=100.0)


def _weighted_chain_stretch(substeps: int) -> float:
    """Hang 20 pinned 10 px links, the last 50 times heavier, for 5 s.

    Returns:
        How much longer the chain is than it was built, as a fraction.
    """
    engine: Any = RapierEngine(substeps)
    engine.initialize(Vector2(0, 900))
    previous = engine.create_body("anchor", BodyType.STATIC, Vector2(0, 0))
    links = []
    for index in range(1, 21):
        heavy = 50.0 if index == 20 else 1.0
        link = engine.create_body(
            f"link{index}", BodyType.DYNAMIC, Vector2(index * 10, 0)
        )
        engine.add_shape(
            link,
            ShapeType.CIRCLE,
            [3.0],
            ORIGIN,
            PhysicsMaterial(density=heavy),
            CollisionLayer(),
            False,
        )
        _joint(engine, previous, link, JointType.PIN)
        links.append((previous, link))
        previous = link
    _run(engine, 5.0)
    length = sum(_distance(a, b) for a, b in links)
    engine.cleanup()
    return length / 200.0 - 1.0


def test_the_default_substeps_hold_a_weighted_chain_together() -> None:
    """What the default substep count is for.

    Stacking and thin walls come out the same at one substep as at four;
    joints do not. Under a 50:1 end weight this chain stretches about 30%
    at two substeps and comes apart at one. If the second assertion fails,
    one substep has become enough and the default is worth measuring again.
    """
    assert abs(_weighted_chain_stretch(DEFAULT_SUBSTEPS)) < 0.05
    assert _weighted_chain_stretch(1) > 1.0
