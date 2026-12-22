"""Things with rules of their own: a table's rows, or an entity each.

    uv run python tools/table_probe.py                  # 10,000 of them
    uv run python tools/table_probe.py --things 1000 --ticks 300

The same small game both ways, in a fresh process each on the wgpu renderer:
each thing flies, ages, dies and is replaced, speeds up or swerves by its
kind, bounces off 90 stones and is removed when it meets the player. The
entities are a `Transform`, a `Sprite` and a `Spark` each, found with
`SpatialHash` where the table uses `near`. All of them are on screen, tinted
and turned.

Median milliseconds: `rules` a tick, `draw` from the scene's render call to
the hand-over to the GPU, and `spawn` for making them all.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
os.environ.setdefault("PYGUARA_WINDOW", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np

from pyguara.columnar import Table, TableView, near
from pyguara.common.components import Transform
from pyguara.common.spatial import SpatialHash
from pyguara.common.types import Color, Vector2
from pyguara.ecs.component import BaseComponent
from pyguara.graphics.components.sprite import Sprite

WAYS = ("entities", "table")
WIDTH, HEIGHT = 1280, 720
DT = 1 / 60
STONES, STONE_RADIUS = 90, 22.0
PLAYER, PLAYER_RADIUS = Vector2(640.0, 360.0), 11.0
TINT = Color(255, 180, 90, 230)


@dataclass(slots=True)
class Spark(BaseComponent):
    """What a thing is beside where it is and how it looks."""

    velocity: Vector2
    life: float
    kind: int
    phase: float

    def __post_init__(self) -> None:
        """Initialize base component state."""
        BaseComponent.__init__(self)


@dataclass
class Row:
    """The same thing as a row."""

    position: Vector2
    velocity: Vector2
    life: float
    kind: int
    phase: float
    rotation: float
    color: Color = field(default_factory=lambda: TINT)


def _made(rng: np.random.Generator, count: int) -> dict[str, np.ndarray]:
    heading = rng.uniform(0.0, math.tau, count)
    return {
        "position": rng.uniform((0, 0), (WIDTH, HEIGHT), (count, 2)),
        "velocity": np.stack([np.cos(heading), np.sin(heading)], axis=1) * 90.0,
        "life": rng.uniform(1.0, 12.0, count),
        "kind": rng.integers(0, 3, count),
        "phase": rng.uniform(0.0, math.tau, count),
        "rotation": heading,
    }


class _Entities:
    """An entity each, and a loop over them."""

    def __init__(self, scene: Any, texture: Any, stones: np.ndarray) -> None:
        self.manager = scene.entity_manager
        self.texture = texture
        self.stones = [Vector2(x, y) for x, y in stones.tolist()]
        self.index: SpatialHash[str] = SpatialHash(cell_size=STONE_RADIUS)

    def spawn(self, made: dict[str, np.ndarray]) -> None:
        rows = zip(*(column.tolist() for column in made.values()), strict=True)
        for position, velocity, life, kind, phase, rotation in rows:
            entity = self.manager.create_entity()
            entity.add_component(Transform(Vector2(*position), rotation))
            entity.add_component(Sprite(self.texture, color=TINT))
            entity.add_component(Spark(Vector2(*velocity), life, kind, phase))

    def tick(self) -> int:
        manager, index = self.manager, self.index
        dead = []
        for entity in manager.get_entities_with(Spark, Transform):
            spark = entity.get_component(Spark)
            place = entity.get_component(Transform)
            velocity = spark.velocity
            if spark.kind == 1:
                spark.phase += 3.0 * DT
                push = math.cos(spark.phase) * 1.7 * DT
                velocity = Vector2(
                    velocity.x - velocity.y * push, velocity.y + velocity.x * push
                )
                spark.velocity = velocity
            elif spark.kind == 2:
                velocity = velocity * (1.0 + 0.1 * DT)
                spark.velocity = velocity
            position = place.position + velocity * DT
            place.position = position
            index.insert(entity.id, position)
            spark.life -= DT
            if spark.life <= 0.0 or not (
                0 <= position.x <= WIDTH and 0 <= position.y <= HEIGHT
            ):
                dead.append(entity.id)
        for stone in self.stones:
            for entity_id in index.query_radius(stone, STONE_RADIUS):
                entity = manager.get_entity(entity_id)
                out = entity.get_component(Transform).position - stone
                out = out.normalized()
                spark = entity.get_component(Spark)
                inward = min(spark.velocity.dot(out), 0.0)
                spark.velocity = spark.velocity - out * (2.0 * inward)
        gone = set(dead) | set(index.query_radius(PLAYER, PLAYER_RADIUS))
        for entity_id in gone:
            manager.remove_entity(entity_id)
            index.remove(entity_id)
        manager.flush_pending_removals()
        return len(gone)


class _Rows:
    """A row each, and an expression over them."""

    def __init__(self, scene: Any, texture: Any, stones: np.ndarray) -> None:
        self.table = Table(Row)
        self.stones = stones
        scene.entity_manager.create_entity().add_component(
            TableView(self.table, [texture])
        )

    def spawn(self, made: dict[str, np.ndarray]) -> None:
        self.table.spawn(len(made["life"]), **made)

    def tick(self) -> int:
        table = self.table
        position, velocity, kind = table["position"], table["velocity"], table["kind"]
        swerving = kind == 1
        table["phase"][swerving] += 3.0 * DT
        push = np.cos(table["phase"][swerving]) * 1.7 * DT
        velocity[swerving] += velocity[swerving][:, ::-1] * (-1.0, 1.0) * push[:, None]
        velocity[kind == 2] *= 1.0 + 0.1 * DT
        position += velocity * DT
        table["life"] -= DT
        hit, stone = near(position, self.stones, STONE_RADIUS)
        out = position[hit] - self.stones[stone]
        out /= np.hypot(out[:, 0], out[:, 1])[:, None]
        inward = np.minimum((velocity[hit] * out).sum(axis=1), 0.0)
        velocity[hit] -= 2.0 * inward[:, None] * out
        gone = (table["life"] <= 0.0) | (position < 0.0).any(axis=1)
        gone |= (position > (WIDTH, HEIGHT)).any(axis=1)
        gone[near(position, PLAYER, PLAYER_RADIUS)[0]] = True
        return table.remove(gone)


def probe(way: str, things: int, ticks: int) -> dict[str, float]:
    """Run one way, and return its median costs."""
    from pyguara.application.bootstrap import create_headless_application
    from pyguara.graphics.backends.wgpu import GpuFrame, WgpuRenderer
    from pyguara.graphics.backends.wgpu.textures import ImageTexture
    from pyguara.graphics.pipeline.render_system import RenderSystem
    from pyguara.scene.base import Scene
    from pyguara.scene.manager import SceneManager

    app = create_headless_application()
    scene = Scene("probe")
    manager = app.container.get(SceneManager)
    manager.register(scene)
    manager.switch_to(scene.name)
    frame = GpuFrame(WIDTH, HEIGHT)
    renderer = WgpuRenderer(frame)
    scene.render_system = RenderSystem(renderer)
    assert scene.camera is not None
    scene.camera.set_viewport_size(WIDTH, HEIGHT)
    scene.camera.position = Vector2(WIDTH / 2, HEIGHT / 2)

    rng = np.random.default_rng(7)
    stones = rng.uniform((0, 0), (WIDTH, HEIGHT), (STONES, 2))
    texture = ImageTexture("spark", b"\xff" * 8 * 8 * 4, 8, 8)
    game = (_Entities if way == "entities" else _Rows)(scene, texture, stones)
    made = _made(rng, things)
    start = time.perf_counter()
    game.spawn(made)
    spawn = time.perf_counter() - start

    rules, draw = [], []
    for _ in range(ticks):
        start = time.perf_counter()
        gone = game.tick()
        game.spawn(_made(rng, gone))
        middle = time.perf_counter()
        scene.render(renderer, None)  # type: ignore[arg-type]
        draw.append(time.perf_counter() - middle)
        rules.append(middle - start)
        frame.gpu.end_frame()
        frame.after_frame()
    app.shutdown()
    warm = ticks // 5
    return {
        "rules": statistics.median(rules[warm:]) * 1e3,
        "draw": statistics.median(draw[warm:]) * 1e3,
        "spawn": spawn * 1e3,
    }


def main() -> None:
    """Probe each way in its own process, and print one row per way."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--things", type=int, default=10_000)
    parser.add_argument("--ticks", type=int, default=150)
    parser.add_argument("--one", choices=WAYS, help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.one:
        print(json.dumps(probe(args.one, args.things, args.ticks)))
        return

    print(f"{'way':<10}{'rules':>10}{'draw':>10}{'spawn':>10}")
    for way in WAYS:
        output = subprocess.run(
            [sys.executable, __file__, "--one", way, "--things", str(args.things)]
            + ["--ticks", str(args.ticks)],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        row = json.loads(output.strip().splitlines()[-1])
        print(
            f"{way:<10}{row['rules']:>10.2f}{row['draw']:>10.2f}{row['spawn']:>10.2f}"
        )


if __name__ == "__main__":
    main()
