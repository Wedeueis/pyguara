#!/usr/bin/env python3
"""The admission test for a native port, applied to every candidate.

`docs/adr/0004-the-native-boundary.md` says a subsystem earns a Rust
implementation when

    ceiling = T_py / (T_cross + T_pinned)

is large enough to be worth a second implementation forever, where

    T_py      what the candidate's per-tick work costs in Python now
    T_cross   what getting the data in and the results out costs, per
              tick, measured in Python -- because that is where it is paid
    T_pinned  Python work that cannot move at all: the ECS, the event
              dispatcher, resource handles, caller-supplied callbacks

This prices every candidate the same way, so the next one is evaluated
rather than argued about.

**On the landed rows.** For work that is already built, `T_cross` is
measured directly as what the native path still costs, so `ceiling` and
"achieved" are the same number by construction -- those rows calibrate
the *measurement*, not the formula. The formula was tested the only way
it can be, in advance:

    particles   predicted ~6x porting `update` alone, because `update` was
                84% of the frame; built the boundary out to include the
                render pack instead and got 18-20x.
    sparks      predicted 1.4-1.8x porting `update` alone, because render
                was 55-73%; predicted 13-20x with a batched handoff.
                Achieved 16.6-24.4x.
    flow field  predicted 161x, achieved 56x.

**The flow field is the row that shows what kind of number this is.** It
is a *ceiling*, and for the first time the limit turned out not to be the
boundary: the upload really is 0.5 ms against 83 ms, so the formula was
right that almost nothing is paid at the crossing, but the native sweep
itself costs 1.3 ms and the formula does not model it. Nothing is wrong
with that -- a ceiling that reads 161x says "far above the 5x threshold",
not "expect 161x" -- but a reader comparing a prediction to an outcome
should know that the pools' predictions landed close because their native
work was genuinely negligible beside their handoff, and that is a
property of those candidates rather than of the arithmetic.

    uv run python tools/price_native_boundary.py

Needs the extension for the landed rows (`cargo build --release`); they
are skipped without it and the unbuilt candidates still price.
"""

from __future__ import annotations

import math
import os
import struct
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))

from pyguara.ai.flocking_system import FlockingAgent, FlockingSystem  # noqa: E402
from pyguara.ai.pathfinding.astar import AStarPathfinder  # noqa: E402
from pyguara.ai.pathfinding.flow_field import dijkstra_map, flow_field  # noqa: E402
from pyguara.ai.pathfinding.flow_field_service import (  # noqa: E402
    FlowFieldService,
)
from pyguara.ai.pathfinding.grid import GridGraph, OctileDistance  # noqa: E402
from pyguara.common.components import Transform  # noqa: E402
from pyguara.common.random import RandomStream  # noqa: E402
from pyguara.common.spatial import SpatialHash  # noqa: E402
from pyguara.common.types import Color, Vector2  # noqa: E402
from pyguara.ecs.manager import EntityManager  # noqa: E402
from pyguara.events.dispatcher import EventDispatcher  # noqa: E402
from pyguara.graphics.components.camera import Camera2D  # noqa: E402
from pyguara.graphics.components.particles import ParticleSystem  # noqa: E402
from pyguara.graphics.components.sprite import Sprite  # noqa: E402
from pyguara.graphics.pipeline.batch import Batcher  # noqa: E402
from pyguara.graphics.pipeline.render_system import RenderSystem  # noqa: E402
from pyguara.graphics.pipeline.viewport import Viewport  # noqa: E402
from pyguara.graphics.types import RowBatch, ShapeBatch  # noqa: E402
from pyguara.graphics.vfx.sparks import Sparks  # noqa: E402
from pyguara.kits.action_combat import Health, Hurtbox  # noqa: E402
from pyguara.kits.procgen import AdjacencyRule, generate_wfc  # noqa: E402
from pyguara.kits.projectiles.projectile import Projectile  # noqa: E402
from pyguara.kits.projectiles.system import ProjectileSystem  # noqa: E402
from pyguara.native import native_module  # noqa: E402
from tests.reference.particles import ReferenceParticles  # noqa: E402
from tests.reference.sparks import ReferenceSparks  # noqa: E402
from tests.reference.spatial import ReferenceSpatialHash  # noqa: E402

DT = 1.0 / 60.0
LIFE = 1e6  # outlive the measurement
FRAME_BUDGET_MS = 1000.0 / 60.0


@dataclass(frozen=True)
class Row:
    """One candidate's price."""

    name: str
    python_ms: float
    cross_ms: float
    pinned_ms: float
    note: str

    @property
    def ceiling(self) -> float:
        """How many times faster the whole candidate could get."""
        floor = self.cross_ms + self.pinned_ms
        return self.python_ms / floor if floor > 1e-9 else math.inf


def measure(fn: object, iterations: int = 40) -> float:
    """Fastest of `iterations` runs, in milliseconds.

    Fastest rather than mean: a shared machine's slow runs say something
    about the machine, and every figure here is compared against another
    figure from the same run.
    """
    fn()  # type: ignore[operator]
    best = math.inf
    for _ in range(iterations):
        start = time.perf_counter()
        fn()  # type: ignore[operator]
        best = min(best, time.perf_counter() - start)
    return best * 1000.0


class _FakeTexture:
    """A texture a pool can hold without a GL context.

    A real class rather than a `MagicMock`: the Python particle path
    groups by `p.texture not in batches`, so it hashes the texture once
    per particle, and a mock's `__hash__` goes through its call machinery.
    That inflated an early benchmark to a fictitious 325x.
    """

    @property
    def width(self) -> int:
        """Width in pixels."""
        return 8

    @property
    def height(self) -> int:
        """Height in pixels."""
        return 8

    @property
    def native_handle(self) -> object:
        """Never bound; the pool only stores it."""
        return self


class _Camera:
    """No zoom, no offset, so screen space is world space."""

    zoom = 1.0
    rotation = 0.0

    def screen_offset(self, _viewport: object) -> Vector2:
        """No offset."""
        return Vector2.zero()


class _Sink:
    """Consumes batches, so nothing is measured packing into a void."""

    width = 1280
    height = 720

    def render_batch(self, batch: object) -> None:
        """Walk the batch's destinations."""
        len(batch.destinations)  # type: ignore[attr-defined]

    def draw_circle(
        self, center: Vector2, radius: float, color: Color, width: int = 0
    ) -> None:
        """Count a circle."""
        self._count = getattr(self, "_count", 0) + 1

    def draw_line(
        self, start: Vector2, end: Vector2, color: Color, width: int = 1
    ) -> None:
        """Count a line."""
        self._count = getattr(self, "_count", 0) + 1

    def render_shapes(self, batch: ShapeBatch) -> None:
        """Walk a shape batch."""
        len(batch.instances)

    def render_rows(self, batch: RowBatch) -> None:
        """Discard the rows."""


def price_particles(live: int) -> Row | None:
    """Landed. Calibration row: predicted ceiling against achieved speedup."""
    if native_module() is None:
        return None

    sink, camera = _Sink(), _Camera()
    pools = {}
    for accelerate in (False, True):
        # `ParticleSystem` is Rust only; its Python side is the test reference.
        pool = (ParticleSystem if accelerate else ReferenceParticles)(
            live, RandomStream(7)
        )
        pool.emit(
            _FakeTexture(),  # type: ignore[arg-type]
            Vector2.zero(),
            count=live,
            speed=100.0,
            life=LIFE,
        )
        pools[accelerate] = pool

    python_ms = measure(lambda: pools[False].update(DT)) + measure(
        lambda: pools[False].render(sink, camera)  # type: ignore[arg-type]
    )
    # The native path's whole remaining cost *is* its boundary: `update` is
    # native, and so is all of a renderer's work on the rows it hands over.
    cross_ms = measure(lambda: pools[True].update(DT)) + measure(
        lambda: pools[True].render(sink, camera)  # type: ignore[arg-type]
    )
    return Row(
        f"particles, {live} live",
        python_ms,
        cross_ms,
        0.0,
        f"LANDED, achieved {python_ms / cross_ms:.1f}x",
    )


def price_sparks(live: int, streak: bool) -> Row | None:
    """Landed. The row that justified `ShapeBatch`."""
    if native_module() is None:
        return None

    sink = _Sink()
    pools = {}
    for accelerate in (False, True):
        # `Sparks` is Rust only; its Python side is the test reference.
        pool = (Sparks if accelerate else ReferenceSparks)(live, RandomStream(7))
        pool.burst(
            Vector2.zero(),
            Color(255, 180, 60),
            count=live,
            life=LIFE,
            streak=streak,
        )
        pools[accelerate] = pool

    python_ms = measure(lambda: pools[False].update(DT)) + measure(
        lambda: pools[False].render(sink)  # type: ignore[arg-type]
    )
    cross_ms = measure(lambda: pools[True].update(DT)) + measure(
        lambda: pools[True].render(sink)  # type: ignore[arg-type]
    )
    kind = "streaks" if streak else "dots"
    return Row(
        f"sparks, {live} {kind}",
        python_ms,
        cross_ms,
        0.0,
        f"LANDED, achieved {python_ms / cross_ms:.1f}x",
    )


def price_projectiles(live: int) -> Row:
    """Declined. The hit check is pinned and the pool is not opaque.

    Re-priced once `SpatialHash` grew a native store, because the old
    version of this row counted the whole hit check as pinned and named
    "the spatial query" as part of it. The broad-phase is no longer
    pinned -- but the ECS lookups and component checks that follow it
    are, and they are the bulk. Measured end to end, an accelerated index
    moves `ProjectileSystem.update` 2.82 ms -> 2.12 ms at 1000 live, or
    1.33x, which does not come close to rescuing the decline. Pinned here
    to the Python index in `tests.reference.spatial` so the row prices the
    same thing it always did, and the figure above is reported in
    `docs/guides/performance.md` instead.
    """
    manager = EntityManager()
    dispatcher = EventDispatcher()
    index: Any = ReferenceSpatialHash[str]()
    for i in range(200):
        entity = manager.create_entity(f"target_{i}")
        entity.add_component(Hurtbox(team="enemy"))
        entity.add_component(Health(current=100.0, max_health=100.0))
        # Far from the projectiles: the frame being priced is the common
        # one, flying rather than landing.
        index.insert(entity.id, Vector2(5000.0 + i * 40.0, 5000.0))

    system = ProjectileSystem(manager, dispatcher, index, capacity=live)
    texture = _FakeTexture()
    for i in range(live):
        system.spawn(
            texture,  # type: ignore[arg-type]
            Vector2(float(i), 0.0),
            Vector2(10.0, 5.0),
            life=LIFE,
            team="player",
            damage=5.0,
        )

    def integrate_only() -> None:
        """`update` minus the hit check, to price them apart."""
        for projectile in system._pool:
            if not projectile.active:
                continue
            projectile.life -= DT
            projectile.position = projectile.position + projectile.velocity * DT

    sink, camera = _Sink(), _Camera()
    full = measure(lambda: system.update(DT))
    integrate = measure(integrate_only)
    render = measure(lambda: system.render(sink, camera))  # type: ignore[arg-type]
    # The ECS lookups, the component checks and `apply_damage`. The
    # broad-phase inside this is no longer pinned -- a native index does
    # it -- but it is a small part of the whole: see the docstring.
    pinned = full - integrate

    # Not opaque: `get_active()` is public and `examples/protocolo_bandeira`
    # reads `.position`/`.velocity` off it every frame, so a native pool
    # has to rebuild the `Vector2`s it removed.
    mirrors = [Projectile(active=True) for _ in range(live)]
    packed = [(float(i), float(i) * 2.0) for i in range(live)]

    def sync_back() -> None:
        for mirror, (x, y) in zip(mirrors, packed, strict=True):
            mirror.position = Vector2(x, y)

    # A native pool would also pack for render, which the particle pool
    # measures at ~0.10 ms per 1000 elements. Borrowed rather than guessed:
    # it is the same `Vec<(f32, f32)>`-into-Python-lists crossing.
    native_render_pack_ms = 0.10

    return Row(
        f"projectiles, {live} live",
        integrate + pinned + render,
        measure(sync_back) + native_render_pack_ms,
        pinned,
        "DECLINED, not opaque",
    )


def price_flocking(agents: int) -> Row:
    """Landed, and the row that priced worst of the three gameplay ports.

    It passes the threshold despite not being opaque -- every agent is an
    ECS entity, so positions and velocities cross every tick -- purely on
    the density of the per-agent work. That is also why it prices at 19x
    where the flow field prices at 161x, and why what it *achieves* is
    lower again: the crossing is 63% of a native tick here, against
    almost nothing there.
    """
    from tests.performance.conftest import build_flock, uniform_spread_for

    manager, system = build_flock(
        agents, spread=uniform_spread_for(agents), accelerate=False
    )
    system.update(DT)

    entities = list(manager.get_entities_with_cached(FlockingAgent, Transform))
    flock = [entity.get_component(FlockingAgent) for entity in entities]
    transforms = [entity.get_component(Transform) for entity in entities]

    def upload() -> list[float]:
        """Positions, velocities and every per-agent parameter."""
        out: list[float] = []
        for transform, agent in zip(transforms, flock, strict=True):
            position, velocity = transform.position, agent.velocity
            out += [position.x, position.y, velocity.x, velocity.y]
            out += [
                agent.neighbor_radius,
                agent.separation_radius,
                agent.cohesion_weight,
                agent.alignment_weight,
                agent.separation_weight,
                agent.max_speed,
                agent.max_force,
                agent.mass,
                agent.seek_weight,
                1.0 if agent.enabled else 0.0,
            ]
            target = agent.seek_target
            out += [1.0, target.x, target.y] if target else [0.0, 0.0, 0.0]
        return out

    packed = [0.5] * (agents * 4)

    def download() -> None:
        """Back into the ECS components everything else reads."""
        for slot, (transform, agent) in enumerate(zip(transforms, flock, strict=True)):
            base = slot * 4
            transform.position = Vector2(packed[base], packed[base + 1])
            agent.velocity = Vector2(packed[base + 2], packed[base + 3])

    python_ms = measure(lambda: system.update(DT), iterations=12)
    native = FlockingSystem(manager)
    if native_module() is None:
        return Row(
            f"flocking, {agents} agents",
            python_ms,
            measure(upload, iterations=12) + measure(download, iterations=12),
            0.0,
            "every agent would cross every tick (extension not built)",
        )

    # The whole landed tick, not the handoff alone: for this candidate the
    # two are nearly the same thing, which is the finding.
    cross_ms = measure(lambda: native.update(DT), iterations=12)
    return Row(
        f"flocking, {agents} agents",
        python_ms,
        cross_ms,
        0.0,
        f"LANDED, achieved {python_ms / cross_ms:.1f}x",
    )


def price_flow_field(side: int) -> Row:
    """Landed, and the largest margin in the engine.

    `T_cross` is what the native path still costs per genuine recompute,
    which for this candidate is the wall-mask upload plus the sweep
    itself -- there is no download at all, because the field stays native
    and is queried through `vector_at`. That is the opacity ADR 0004's
    Decision 3 describes, and it is why this row prices so much better
    than flocking's, which has to hand every agent back every tick.
    """
    graph = GridGraph(side, side, allow_diagonal=True)
    goals = [(side // 2, side // 2)]
    for y in range(side):
        for x in range(side):
            if (x * 7 + y * 13) % 8 == 0 and (x, y) != goals[0]:
                graph.walls.add((x, y))

    cost_map = dijkstra_map(graph, goals)
    python_ms = measure(lambda: dijkstra_map(graph, goals), iterations=5) + measure(
        lambda: flow_field(graph, cost_map), iterations=5
    )

    if native_module() is None:

        def upload() -> tuple[list[int], list[float]]:
            """The grid, flattened. Changes rarely, so this is a ceiling."""
            blocked = [0] * (side * side)
            for x, y in graph.walls:
                blocked[y * side + x] = 1
            weights = [
                graph.weights.get((x, y), 1.0) for y in range(side) for x in range(side)
            ]
            return blocked, weights

        return Row(
            f"flow field, {side}x{side}",
            python_ms,
            measure(upload, iterations=5),
            0.0,
            "the field would stay native and be queried (extension not built)",
        )

    # A fresh service per round, so the upload is paid rather than skipped:
    # the guard would otherwise answer the second ask from cache and this
    # would price a cache hit.
    cross_ms = measure(lambda: FlowFieldService(graph).recompute(goals), iterations=5)
    return Row(
        f"flow field, {side}x{side}",
        python_ms,
        cross_ms,
        0.0,
        f"LANDED, achieved {python_ms / cross_ms:.1f}x",
    )


def price_spatial_index(count: int) -> Row | None:
    """Landed, and the row that is a shared primitive rather than a system.

    Every other row prices a subsystem, so `T_py` is a tick of it and the
    ceiling is what a game would feel. This one prices the *index* five
    subsystems share, which makes the number mean something narrower: it
    is what the index costs, not what any consumer saves. The consumers
    save between 1.33x and 4.2x, because in each of them the broad-phase
    was only ever a fraction of the tick -- `docs/guides/performance.md`
    has the table, and the gap between 9x here and 1.33x there is the
    most useful thing this row records.

    `T_cross` is the Python list of keys each query hands back, which is
    the term ADR 0004 originally declined this port on. Measured, it is
    4-6% of the Python broad-phase it replaces, and it stays that fraction
    as density rises, because both sides scale with the candidate count
    and Python's per-candidate cost is about twenty times the crossing's.
    """
    if native_module() is None:
        return None

    spread = math.sqrt(count) * 64.0
    keys = [f"entity-{index:08d}" for index in range(count)]
    points = [
        Vector2((index * spread / count) % spread, (index * 7.3) % spread)
        for index in range(count)
    ]

    def tick(accelerate: bool) -> None:
        # `SpatialHash` is Rust only; its Python side is the test reference.
        index: Any = (SpatialHash if accelerate else ReferenceSpatialHash)[str]()
        for key, point in zip(keys, points, strict=True):
            index.insert(key, point)
        for point in points:
            index.query_radius(point, 80.0)

    python_ms = measure(lambda: tick(False), iterations=8)
    native_ms = measure(lambda: tick(True), iterations=8)

    return Row(
        f"spatial index, {count} keys",
        python_ms,
        native_ms,
        0.0,
        f"LANDED, achieved {python_ms / native_ms:.1f}x",
    )


def price_render_batcher(sprites: int) -> Row | None:
    """Item 4, Marco 2's buffer handoff, priced after Decision 6.

    The whole CPU-side frame, because a native batcher replaces all three
    of its Python stages at once: `RenderSystem.submit` building a command
    per renderable, `RenderQueue.sort` and `Batcher.create_batches`.
    Pricing the batcher alone would be the error Decision 7 names. (There
    was a fourth, ModernGL's `pack_sprite_instances`; on wgpu the placement
    is already native, `NativeGpu.sprites`, and ModernGL is retired.)

    **`T_pinned` is the attribute reads**, and nothing else moves them.
    Each command's data lives on a Python object -- a `Sprite`, or an
    entity's `Transform` -- and a native command buffer still has to read
    `position`, `rotation`, `scale`, `color`, `layer` and `sort_group` off
    it in Python before it can push anything. Measured directly, by
    running the same loop and building a tuple instead of crossing.

    **`T_cross` is one crossing per sprite**, and that is the *cheap*
    shape. Passing the whole frame in one call instead needs Python to
    materialise a list per column first, measured at 6.36 ms against the
    1.47 ms the single call saves -- so the "one crossing per system per
    frame" rule RFC-0003 states as a design law is, here, the more
    expensive of the two.

    It is priced from `NativeSpatialHash.insert`, the only per-element
    crossing the engine ships: three arguments into the same SoA shape a
    command buffer would use, plus a CPython dict store a push would not
    do. Measured at 0.092 us a call, against 0.114 us for a throwaway
    eleven-argument probe push -- so this term is **good to about 25%,
    and low**, which puts the real ceiling nearer 7.4x than the 8.8x
    printed here.

    The bracket worth knowing is the other end: `NativeParticlePool.emit`
    takes *seventeen* arguments and costs 0.405 us a call. That is not
    what argument count does -- three of them are Python lists, and
    extracting each into a `Vec<f32>` is an allocation. Scalars are
    nearly free to cross; containers are not, which is the same finding
    as the paragraph above arrived at from the other direction.

    Returns None without the extension, since the crossing term needs it.
    """
    native = native_module()
    if native is None:
        return None

    texture = _FakeTexture()
    pool = [
        Sprite(
            texture=texture,  # type: ignore[arg-type]
            position=Vector2(index * 0.5, index * 0.5),
            rotation=index * 1.0,
            scale=Vector2(1.0 + index * 0.001, 1.0),
            color=Color(255, index % 256, 128, 255),
        )
        for index in range(sprites)
    ]
    system = RenderSystem(_Sink())  # type: ignore[arg-type]
    camera = Camera2D(1280, 720)
    viewport = Viewport.create_fullscreen(1280, 720)
    batcher = Batcher()

    def submit_all() -> None:
        system._queue.clear()
        for sprite in pool:
            system.submit(sprite)

    submit_all()
    commands = list(system._queue.commands)

    def sort_only() -> None:
        system._queue._commands = list(commands)
        system._queue.sort()

    sort_only()
    sorted_commands = list(system._queue.commands)

    def batch_only() -> None:
        batcher.create_batches(sorted_commands, camera, viewport)

    python_ms = measure(submit_all) + measure(sort_only) + measure(batch_only)

    # Pinned: reading the fields off each Python object, which happens in
    # either language.
    def read_only() -> None:
        for sprite in pool:
            position = sprite.position
            scale = sprite.scale
            colour = sprite.color
            # Bound to a dummy rather than left as an expression
            # statement: the work is the attribute reads, and a tuple of
            # them is the cheapest way to force every one.
            _ = (
                position.x,
                position.y,
                sprite.rotation,
                scale.x,
                scale.y,
                colour.r,
                colour.g,
                colour.b,
                colour.a,
                sprite.layer,
                sprite.sort_group,
            )

    pinned_ms = measure(read_only)

    # Crossing: one push per sprite. Priced from the index's `insert`,
    # with its own Python-side loop subtracted so only the call remains.
    index = native.NativeSpatialHash(64.0)
    keys = list(range(sprites))
    points = [(float(i), float(i) * 1.5) for i in range(sprites)]

    def insert_all() -> None:
        for key, point in zip(keys, points, strict=True):
            index.insert(key, point, 0xFFFFFFFF)

    def insert_loop_only() -> None:
        for key, point in zip(keys, points, strict=True):
            _ = (key, point)

    cross_ms = measure(insert_all) - measure(insert_loop_only)

    return Row(
        f"render batcher, {sprites} sprites",
        python_ms,
        cross_ms,
        pinned_ms,
        "DEFERRED; ceiling is an upper bound",
    )


# ---- per-call candidates --------------------------------------------
#
# Every row above prices a per-tick subsystem, which is what the ratio
# rule was written for: `T_py` is a tick, and the ceiling says how much
# of a frame a port gives back. The two below are not ticks. A* is paid
# per query and WFC once per generated level, so their ceilings are real
# but answer a different question -- and for both of them the quantity
# matters more than the ratio. ADR 0004's threshold is a judgement about
# maintaining a second implementation forever, and a large multiple of a
# small one-off is not worth one.


def price_wfc(side: int) -> Row:
    """Measured at last, and the candidate Decision 6 dissolved.

    RFC-0003 listed procgen beside pathfinding as its best-value claim,
    and ADR 0004 recorded that nobody had measured it. Measured, a 64x64
    generation was **3.5 seconds**, of which 95% was choosing the next
    cell to collapse by listing every undecided cell and sorting it --
    once per collapse, so quadratic in the cell count. With an entropy
    heap the same grid is 27 ms.

    So this row prices what is left, and what is left is the algorithm
    rather than the overhead. `T_pinned` is the one part a port cannot
    remove: `generate_wfc` returns `dict[Cell, S]`, so every cell becomes
    a Python dict entry under a tuple key whatever language filled it in.
    """
    states = ["water", "sand", "grass", "rock"]
    adjacent = {
        "water": ["water", "sand"],
        "sand": ["water", "sand", "grass"],
        "grass": ["sand", "grass", "rock"],
        "rock": ["grass", "rock"],
    }
    dirs = ((1, 0), (-1, 0), (0, 1), (0, -1))
    rules = [
        AdjacencyRule(from_state=a, to_state=b, direction=d)
        for a, allowed in adjacent.items()
        for b in allowed
        for d in dirs
    ]

    python_ms = measure(
        lambda: generate_wfc(side, side, states, rules, RandomStream(5)), iterations=5
    )

    index = {state: n for n, state in enumerate(states)}
    cells = [(x, y) for x in range(side) for y in range(side)]

    def marshal() -> list[int]:
        """What crosses: the rules in, a flat state index per cell out."""
        return [
            n
            for rule in rules
            for n in (
                index[rule.from_state],
                index[rule.to_state],
                rule.direction[0],
                rule.direction[1],
            )
        ]

    collapsed = [0] * (side * side)

    def rebuild() -> dict[tuple[int, int], str]:
        """The promised return type, which no port can hand back cheaper."""
        return {cell: states[collapsed[cell[1] * side + cell[0]]] for cell in cells}

    return Row(
        f"wfc, {side}x{side}",
        python_ms,
        measure(marshal, iterations=5),
        measure(rebuild, iterations=5),
        "per generated level, not per tick -- see ADR 0004 Track R item 1",
    )


def price_astar(side: int) -> Row:
    """Per query, and the case it is expensive in is already served.

    `T_py` is one corner-to-corner query on a scattered-wall grid, the
    worst a grid of this size affords. `T_cross` assumes the flow field's
    shape -- the grid lives natively and only the endpoints and the
    resulting path cross -- which is the cheapest boundary available and
    therefore the most favourable ceiling this candidate can be given.

    What the number does not say is that a native A* could only serve
    `GridGraph`. `AStarPathfinder` solves any `Graph[Node]`, and its
    inner loop is three Python callbacks per neighbour: `get_neighbors`
    is 55% of a query and `cost` another 19%. Those are the port, and
    they are exactly what cannot cross for a caller-supplied graph.
    """
    rng = RandomStream(7)
    graph = GridGraph(side, side, allow_diagonal=True)
    for y in range(side):
        for x in range(side):
            if rng.random() < 0.12:
                graph.walls.add((x, y))
    graph.walls.discard((0, 0))
    graph.walls.discard((side - 1, side - 1))

    solver, heuristic = AStarPathfinder(), OctileDistance()
    goal = (side - 1, side - 1)
    python_ms = measure(
        lambda: solver.find_path(graph, (0, 0), goal, heuristic), iterations=5
    )

    path = solver.find_path(graph, (0, 0), goal, heuristic) or []
    flat = [coordinate for cell in path for coordinate in cell]

    def marshal() -> list[tuple[int, int]]:
        """Endpoints in, the path back out as cells."""
        return [(flat[n], flat[n + 1]) for n in range(0, len(flat), 2)]

    return Row(
        f"a*, {side}x{side} corner to corner",
        python_ms,
        measure(marshal, iterations=5),
        0.0,
        f"per query ({len(path)} cells); the horde case belongs to the flow field",
    )


def price_snapshot_encode(count: int) -> Row:
    """Encoding a network snapshot, with its component reads pinned.

    Sits on the plan's Rust/Python line (`network_multiplayer.md`). The reads
    cannot move: they are ECS access. Only the packing can, and it would have
    to be handed the columns those reads produced.
    """
    manager = EntityManager()
    rng = RandomStream(count)
    for _ in range(count):
        entity = manager.create_entity()
        entity.add_component(
            Transform(position=Vector2(rng.uniform(0, 900), rng.uniform(0, 900)))
        )
        entity.add_component(FlockingAgent())
        entity.add_component(Health(current=30, max_health=30))
    record = struct.Struct("<HhhhhH")
    buffer = bytearray(record.size * count)

    def read() -> list[tuple[int, float, float, float, float, int]]:
        columns = []
        for index, entity in enumerate(
            manager.get_entities_with(Transform, FlockingAgent, Health)
        ):
            position = entity.get_component(Transform).position
            velocity = entity.get_component(FlockingAgent).velocity
            columns.append(
                (
                    index,
                    position.x,
                    position.y,
                    velocity.x,
                    velocity.y,
                    entity.get_component(Health).current,
                )
            )
        return columns

    columns = read()

    def pack() -> None:
        offset = 0
        for nid, x, y, vx, vy, hp in columns:
            record.pack_into(
                buffer,
                offset,
                nid,
                int(x * 4) & 0x7FFF,
                int(y * 4) & 0x7FFF,
                int(vx * 8),
                int(vy * 8),
                int(hp),
            )
            offset += record.size

    def marshal() -> None:
        np.array(columns, dtype=np.float64).tobytes()

    read_ms = measure(read)
    return Row(
        f"snapshot_encode ({count})",
        read_ms + measure(pack),
        measure(marshal),
        read_ms,
        "stays Python: the read is half of it and cannot move",
    )


def main() -> int:
    """Price every candidate and print the table.

    Returns:
        0 always; this reports rather than asserts.
    """
    rows: list[Row | None] = [
        price_particles(1000),
        price_sparks(1000, streak=False),
        price_sparks(1000, streak=True),
        price_flow_field(96),
        price_flocking(1000),
        price_projectiles(1000),
        price_spatial_index(1000),
        price_render_batcher(20000),
        price_snapshot_encode(500),
    ]

    header = (
        f"{'candidate':26} {'T_py':>9} {'T_cross':>9} {'T_pinned':>9} "
        f"{'ceiling':>9}  note"
    )
    print(header)
    print("-" * (len(header) + 12))
    for row in rows:
        if row is None:
            continue
        print(
            f"{row.name:26} {row.python_ms:8.3f}m {row.cross_ms:8.3f}m "
            f"{row.pinned_ms:8.3f}m {row.ceiling:8.1f}x  {row.note}"
        )

    print(f"\nT_py as a share of a {FRAME_BUDGET_MS:.1f} ms frame, for scale:")
    for row in rows:
        if row is None:
            continue
        print(f"  {row.name:26} {row.python_ms / FRAME_BUDGET_MS:6.0%}")

    print(
        "\nPer-call candidates. These are NOT per-tick, so the ceiling answers"
        "\n'how much faster could this call be' and not 'how much of a frame"
        "\nwould a port give back'. Read each note before quoting a number."
    )
    print(header)
    print("-" * (len(header) + 12))
    for row in (price_wfc(64), price_astar(96)):
        print(
            f"{row.name:26} {row.python_ms:8.3f}m {row.cross_ms:8.3f}m "
            f"{row.pinned_ms:8.3f}m {row.ceiling:8.1f}x  {row.note}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
