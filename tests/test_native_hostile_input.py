"""The native solvers refuse input they cannot end or stay finite on."""

from __future__ import annotations

import math

import pytest

from pyguara.ai.flocking_system import FlockingAgent, FlockingSystem
from pyguara.ai.pathfinding.flow_field_service import FlowFieldService
from pyguara.ai.pathfinding.grid import GridGraph
from pyguara.common.components import Transform
from pyguara.common.types import Vector2
from pyguara.ecs.manager import EntityManager

NAN = math.nan


# --- The flow field ----------------------------------------------------------


@pytest.mark.parametrize("weight", [-1.0, -0.001, NAN, -math.inf])
def test_a_weight_that_would_never_settle_is_refused(weight: float) -> None:
    """The sweep used to run, and allocate, until the process was killed."""
    graph = GridGraph(8, 8)
    graph.weights[(3, 2)] = weight
    with pytest.raises(ValueError, match=r"cell \(3, 2\)"):
        FlowFieldService(graph).recompute([(0, 0)])


def test_ground_nothing_can_afford_is_still_a_weight() -> None:
    graph = GridGraph(3, 1)
    graph.weights[(1, 0)] = math.inf
    graph.weights[(2, 0)] = 0.0
    service = FlowFieldService(graph)
    service.recompute([(0, 0)])
    assert service.cost_at((1, 0)) == math.inf


@pytest.mark.parametrize("goal", [(2**31 - 1, 0), (-(2**31), -(2**31)), (0, 2**31 - 1)])
def test_a_goal_at_the_edge_of_the_integers_reaches_nothing(goal) -> None:
    service = FlowFieldService(GridGraph(4, 4))
    service.recompute([goal])
    assert service.cost_at((0, 0)) == math.inf


def test_a_limit_that_is_no_number_is_refused() -> None:
    with pytest.raises(ValueError, match="max_cost"):
        FlowFieldService(GridGraph(4, 4)).recompute([(0, 0)], max_cost=NAN)


@pytest.mark.parametrize("cell_size", [0.0, -32.0, NAN, math.inf])
def test_a_direction_needs_a_cell_size(cell_size: float) -> None:
    native = FlowFieldService(GridGraph(4, 4))._native
    with pytest.raises(ValueError, match="cell_size"):
        native.direction_at(0, 0, cell_size, 0.0, 0.0)
    with pytest.raises(ValueError, match="offset"):
        native.direction_at(0, 0, 32.0, NAN, 0.0)


# --- Flocking ----------------------------------------------------------------


def _flock(**changed: object) -> tuple[FlockingSystem, FlockingAgent, Transform]:
    manager = EntityManager()
    parts = []
    for x in (0.0, 10.0):
        entity = manager.create_entity()
        parts.append(
            (
                entity.add_component(FlockingAgent()),
                entity.add_component(Transform(position=Vector2(x, 0))),
            )
        )
    agent, transform = parts[0]
    for name, value in changed.items():
        setattr(agent, name, value)
    return FlockingSystem(manager), agent, transform


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("mass", 0.0),
        ("mass", -1.0),
        ("mass", NAN),
        ("max_speed", -1.0),
        ("max_speed", math.inf),
        ("max_force", -1.0),
        ("max_force", NAN),
        ("separation_radius", -1.0),
        ("neighbor_radius", -1.0),
        ("neighbor_radius", NAN),
        ("cohesion_weight", NAN),
        ("velocity", Vector2(NAN, 0)),
        ("seek_target", Vector2(0, math.inf)),
    ],
)
def test_an_agent_that_cannot_be_steered_is_refused(field: str, value: object) -> None:
    system, agent, transform = _flock(seek_weight=1.0)
    setattr(agent, field, value)
    with pytest.raises(ValueError, match="agent 0 has"):
        system.update(1 / 60)
    assert transform.position == Vector2(0, 0)


def test_a_flockmate_that_is_nowhere_is_refused_even_when_disabled() -> None:
    system, agent, transform = _flock(enabled=False, mass=0.0)
    system.update(1 / 60)  # Not steered, so its mass is not read.
    transform.position = Vector2(NAN, 0)
    with pytest.raises(ValueError, match="agent 0 has a position"):
        system.update(1 / 60)


@pytest.mark.parametrize("dt", [-0.1, NAN, math.inf])
def test_a_tick_needs_a_length(dt: float) -> None:
    system, _, _ = _flock()
    with pytest.raises(ValueError, match="dt"):
        system.update(dt)


def test_a_force_may_be_unlimited() -> None:
    system, agent, _ = _flock(max_force=math.inf)
    system.update(1 / 60)
    assert math.isfinite(agent.velocity.x)
