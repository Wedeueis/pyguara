"""The rules of the night, each an expression over every ember at once."""

from __future__ import annotations

import math

import numpy as np

from examples.boitata.components import Caught, Ember, Kind, Toad
from pyguara.columnar import Table, TableView, adopt, near, promote
from pyguara.common.components import Transform
from pyguara.common.types import Vector2
from pyguara.ecs.entity import Entity
from pyguara.ecs.manager import EntityManager

WORLD = Vector2(3200.0, 1800.0)
STONE_RADIUS = 22.0

TOAD_SPEED = 170.0
TOAD_RADIUS = 11.0
CROAK_PERIOD = 1.6
CROAK_RADIUS = 130.0

SPIT_SPEED = 95.0
LIFE = 12.0
HUNT_TURN = 1.4
SWAY = 160.0
FLY_SPEED = 260.0

TONGUE_REACH = 160.0
TORCH_ORBIT = 46.0
TORCH_REACH = 26.0
TORCH_TIME = 3.0

GLOW_FRAMES = 3
"""Images of an ember, from bright to nearly out. Each kind has as many."""


class ToadSystem:
    """Walks the toad, by the keys or round a loop of its own."""

    def __init__(self, toad: Entity, autopilot: bool) -> None:
        """Take the toad to move.

        Args:
            toad: The entity with a `Toad` and a `Transform`.
            autopilot: Whether it walks by itself until a key is pressed.
        """
        self._toad = toad
        self.autopilot = autopilot
        self._time = 0.0

    def update(self, dt: float) -> None:
        """Move the toad by one tick."""
        toad = self._toad.get_component(Toad)
        place = self._toad.get_component(Transform)
        self._time += dt
        if self.autopilot:
            toad.move = Vector2(math.cos(self._time * 0.5), math.sin(self._time * 0.8))
            toad.wants_tongue = self._time % 5.0 < dt
        moved = place.position + toad.move.clamp_magnitude(1.0) * TOAD_SPEED * dt
        place.position = Vector2(
            min(max(moved.x, 40.0), WORLD.x - 40.0),
            min(max(moved.y, 40.0), WORLD.y - 40.0),
        )
        toad.croaked += dt
        toad.croak -= dt


class SerpentSystem:
    """Winds the boitatá through the world, and has it spit embers."""

    def __init__(
        self,
        segments: list[Entity],
        embers: Table[Ember],
        rng: np.random.Generator,
        target: int,
    ) -> None:
        """Take the serpent's body and the table it fills.

        Args:
            segments: Its entities, head first.
            embers: Where what it spits goes.
            rng: The night's randomness.
            target: How many embers to keep in the air.
        """
        self._segments = segments
        self._embers = embers
        self._rng = rng
        self._target = target
        self._time = 0.0

    def update(self, dt: float) -> None:
        """Move every segment along its path, and spit from each."""
        self._time += dt
        for index, segment in enumerate(self._segments):
            segment.get_component(Transform).position = self.path(index)
        missing = self._target - len(self._embers)
        self.spit(min(missing, math.ceil(2.0 * self._target * dt / LIFE)))

    def path(self, index: int) -> Vector2:
        """Where the segment of this number is now."""
        t = self._time * 0.22 - index * 0.022
        return Vector2(
            WORLD.x * (0.5 + 0.42 * math.sin(2.0 * t + 0.4)),
            WORLD.y * (0.5 + 0.4 * math.sin(3.0 * t)),
        )

    def spit(self, count: int, life: tuple[float, float] = (0.8, 1.0)) -> None:
        """Throw embers out from along the body.

        Args:
            count: How many.
            life: The shortest and the longest each lasts, of `LIFE`.
        """
        if count <= 0:
            return
        rng = self._rng
        body = np.array([tuple(self.path(i)) for i in range(len(self._segments))])
        heading = rng.uniform(0.0, math.tau, count)
        speed = SPIT_SPEED * rng.uniform(0.5, 1.4, count)
        self._embers.spawn(
            count,
            position=body[rng.integers(0, len(body), count)],
            velocity=np.stack([np.cos(heading), np.sin(heading)], axis=1)
            * speed[:, None],
            kind=rng.choice(
                [Kind.DRIFTING, Kind.SWAYING, Kind.HUNTING], count, p=[0.5, 0.3, 0.2]
            ),
            phase=rng.uniform(0.0, math.tau, count),
            life=LIFE * rng.uniform(*life, count),
        )


class EmberSystem:
    """Moves every ember by its kind's rule, and says what each one touches."""

    def __init__(
        self, embers: Table[Ember], toad: Entity, stones: np.ndarray, torches: TorchSet
    ) -> None:
        """Take the table and what is in the embers' way.

        Args:
            embers: Every ember and firefly.
            toad: The entity they burn or feed.
            stones: The centre of each stone, a row each.
            torches: The embers held as entities.
        """
        self._embers = embers
        self._toad = toad
        self._stones = stones
        self._torches = torches

    def update(self, dt: float) -> None:
        """Run one tick of the night."""
        toad = self._toad.get_component(Toad)
        at = self._toad.get_component(Transform).position
        self.move(at, dt)
        self.bounce()
        if toad.croak <= 0.0:
            toad.croak, toad.croaked = CROAK_PERIOD, 0.0
            self.cool(at, CROAK_RADIUS)
        for torch in self._torches.places():
            self.cool(torch, TORCH_REACH)
        self.touch(toad, at)
        self.burn_out(dt)

    def move(self, toad: Vector2, dt: float) -> None:
        """Steer each kind its own way, and move them all."""
        embers = self._embers
        kind, velocity = embers["kind"], embers["velocity"]
        embers["phase"] += 3.0 * dt

        swaying = kind == Kind.SWAYING
        across = velocity[swaying][:, ::-1] * (-1.0, 1.0)
        push = np.cos(embers["phase"][swaying]) * SWAY * dt / SPIT_SPEED
        velocity[swaying] += across * push[:, None]

        hunting = np.flatnonzero(kind == Kind.HUNTING)
        towards = tuple(toad) - embers["position"][hunting]
        away = np.hypot(towards[:, 0], towards[:, 1])
        close = (away > 1.0) & (away < 420.0)
        velocity[hunting[close]] += (
            towards[close] / away[close, None] * SPIT_SPEED * HUNT_TURN * dt
        )

        flies = kind == Kind.FIREFLY
        towards = tuple(toad) - embers["position"][flies]
        away = np.maximum(np.hypot(towards[:, 0], towards[:, 1]), 1.0)
        wobble = embers["phase"][flies]
        velocity[flies] = towards / away[:, None] * FLY_SPEED + np.stack(
            [np.cos(wobble * 2.0) * 90.0, np.sin(wobble * 3.0) * 90.0], axis=1
        )

        embers["position"] += velocity * dt

    def bounce(self) -> None:
        """Turn embers back from the stones they are inside of and entering."""
        embers = self._embers
        hit, stone = near(embers["position"], self._stones, STONE_RADIUS)
        out = embers["position"][hit] - self._stones[stone]
        out /= np.maximum(np.hypot(out[:, 0], out[:, 1]), 1e-6)[:, None]
        inward = np.minimum((embers["velocity"][hit] * out).sum(axis=1), 0.0)
        embers["velocity"][hit] -= 2.0 * inward[:, None] * out

    def cool(self, at: Vector2, radius: float) -> None:
        """Turn the embers around a point into fireflies."""
        embers = self._embers
        cooled, _ = near(embers["position"], at, radius)
        embers["kind"][cooled] = Kind.FIREFLY
        embers["life"][cooled] = LIFE

    def touch(self, toad: Toad, at: Vector2) -> None:
        """Feed the toad with the fireflies on it, and burn it with the rest."""
        embers = self._embers
        met, _ = near(embers["position"], at, TOAD_RADIUS)
        flies = int(np.count_nonzero(embers["kind"][met] == Kind.FIREFLY))
        toad.eaten += flies
        toad.burns += len(met) - flies
        embers.remove(met)

    def burn_out(self, dt: float) -> None:
        """Age every ember, put out the old ones, and dim the rest."""
        embers = self._embers
        embers["life"] -= dt
        x, y = embers["position"].T
        embers.remove(
            (embers["life"] <= 0.0) | (x < 0) | (y < 0) | (x > WORLD.x) | (y > WORLD.y)
        )
        dim = GLOW_FRAMES - 1 - (embers["life"] * GLOW_FRAMES / LIFE).astype(np.int64)
        embers["frame"] = embers["kind"] * GLOW_FRAMES + dim.clip(0, GLOW_FRAMES - 1)


class TorchSet:
    """The ember on the toad's tongue: a row made an entity, and back."""

    def __init__(self, view: TableView, toad: Entity, manager: EntityManager) -> None:
        """Take the view the embers are drawn by, and where entities go.

        Args:
            view: The embers' view.
            toad: Who catches them.
            manager: The scene's entities.
        """
        self._view = view
        self._toad = toad
        self._manager = manager

    def places(self) -> list[Vector2]:
        """Where each caught ember is."""
        return [
            torch.get_component(Transform).position
            for torch in self._manager.get_entities_with(Caught, Transform)
        ]

    def update(self, dt: float) -> None:
        """Catch an ember if the toad wants one, and swing the caught."""
        toad = self._toad.get_component(Toad)
        at = self._toad.get_component(Transform).position
        torches = list(self._manager.get_entities_with(Caught, Transform, Ember))
        if toad.wants_tongue and not torches:
            self.catch(at)
        toad.wants_tongue = False
        for torch in torches:
            caught = torch.get_component(Caught)
            caught.age += dt
            turn = caught.age * 5.0
            out = Vector2(math.cos(turn), math.sin(turn))
            torch.get_component(Transform).position = at + out * TORCH_ORBIT
            if caught.age > TORCH_TIME:
                thrown = torch.get_component(Ember)
                thrown.velocity = Vector2(-out.y, out.x) * SPIT_SPEED * 3.0
                thrown.life = LIFE
                adopt(self._view, self._manager, torch.id)

    def catch(self, at: Vector2) -> None:
        """Take the nearest ember within reach off the table."""
        embers = self._view.table
        reached, _ = near(embers["position"], at, TONGUE_REACH)
        reached = reached[embers["kind"][reached] != Kind.FIREFLY]
        if not len(reached):
            return
        away = embers["position"][reached] - tuple(at)
        nearest = reached[np.argmin((away**2).sum(axis=1))]
        torch = promote(self._view, int(embers.ids[nearest]), self._manager)
        torch.add_component(Caught())
