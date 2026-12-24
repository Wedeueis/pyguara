"""Move a character by sweeping it and stopping flush against what it hits.

The mover steps the character a whole pixel at a time and stops it the
moment the next step would overlap a solid, so it never penetrates geometry
and a fast one cannot tunnel. A float `remainder` accumulates the motion
that has not yet added up to a pixel. A one-way shape stops it only by its
solid face, and a `layer` says what it collides with. The box does not turn;
given a `step_height` it walks up and down slopes and steps. See
`docs/physics/character-movement.md`.
"""

from __future__ import annotations

from dataclasses import dataclass

from pyguara.common.types import Vector2
from pyguara.physics.protocols import IPhysicsEngine
from pyguara.physics.types import CollisionLayer

# The probe box is shrunk by this much on each side before every overlap
# query. Without it, a character resting exactly flush against a surface
# would read as overlapping it -- an overlap query may count an exact
# touch as an overlap -- and the very next whole-pixel step in the same
# direction would report blocked a pixel early. SKIN is applied only to the
# query box, never to the position a character actually occupies, so it
# does not change where anything ends up settling; it only keeps a resting
# contact from poisoning the next step's query. Unity calls the same
# allowance skin width. It is well under a pixel.
SKIN = 0.05


@dataclass(frozen=True)
class MoveResult:
    """What a move ran into.

    Attributes:
        position: Where the character ended up. Always whole pixels.
        remainder: Sub-pixel motion not yet spent, to be passed back into
            the next call so it accumulates rather than being discarded.
        hit_x: True if horizontal motion was stopped by something.
        hit_y: True if vertical motion was stopped by something.
        blocking_x: Entity that stopped horizontal motion, or None.
        blocking_y: Entity that stopped vertical motion, or None.
        grounded: True if this call's downward motion was stopped -- the
            character landed or is resting against something below it.
            False on a tick where nothing moved it downward at all (e.g.
            already resting, with velocity clamped to zero), even though
            it may still be on the ground; continuous "is grounded" state
            is `probe()`'s job, not this field's.
    """

    position: Vector2
    remainder: Vector2
    hit_x: bool
    hit_y: bool
    blocking_x: int | str | None
    blocking_y: int | str | None
    grounded: bool


class CharacterMover:
    """Sweeps a character's box through the world one whole pixel at a time.

    Axes are resolved separately, which is what produces sliding: a character
    walking into a wall keeps its vertical motion, and one landing while
    running keeps its horizontal motion.
    """

    def __init__(self, engine: IPhysicsEngine) -> None:
        """Store the engine used for overlap queries.

        Args:
            engine: Physics engine providing `overlap_box`.
        """
        self._engine = engine
        # An engine that can run the whole swept move itself says so by
        # having `sweep_box`. Optional, and it may decline any single move
        # by returning None, so the loop below is always the reference.
        self._sweep = getattr(engine, "sweep_box", None)

    def move(
        self,
        position: Vector2,
        half_extents: Vector2,
        delta: Vector2,
        remainder: Vector2 = Vector2(0.0, 0.0),
        entity_id: int | str | None = None,
        step_height: int = 0,
        layer: CollisionLayer | None = None,
    ) -> MoveResult:
        """Move as far along `delta` as the world allows.

        Args:
            position: Current centre of the character's box, whole pixels.
            half_extents: Half width and half height of that box.
            delta: Desired movement this tick, in pixels -- typically
                `velocity * dt`, and rarely a whole number.
            remainder: Sub-pixel motion carried over from the previous call.
                Pass `MoveResult.remainder` back in every tick; the zero
                default is only for a character's first move.
            entity_id: The character, excluded from overlap tests so it does
                not detect its own collider.
            step_height: How many pixels to rise or drop, for each pixel
                walked, to stay on the ground. 1 is a slope of 45 degrees, 2
                of 63, and a kerb no taller is stepped onto. For a character
                that is standing: one in the air passes 0.
            layer: What the character is and collides with, normally its
                `Collider.layer`. None is stopped by every solid.

        Returns:
            The final position, the leftover remainder, and what stopped it.
        """
        if step_height > 0 and delta.x != 0.0:
            return self._walk(
                position, half_extents, delta, remainder, entity_id, step_height, layer
            )
        if self._sweep is not None:
            swept = self._sweep(
                position,
                Vector2(
                    max(half_extents.x - SKIN, 0.01), max(half_extents.y - SKIN, 0.01)
                ),
                delta,
                remainder,
                entity_id,
                layer,
            )
            # A tuple and nothing else: None is the engine declining, and
            # an engine that merely *appears* to have `sweep_box` -- a test
            # double answers to any name -- returns something that is not
            # an answer at all.
            if type(swept) is tuple:
                x, y, rem_x, rem_y, block_x, block_y = swept
                return MoveResult(
                    position=Vector2(x, y),
                    remainder=Vector2(rem_x, rem_y),
                    hit_x=block_x is not None,
                    hit_y=block_y is not None,
                    blocking_x=block_x,
                    blocking_y=block_y,
                    grounded=block_y is not None and delta.y > 0,
                )

        x, rem_x, _, block_x = self._move_axis(
            position.x,
            half_extents,
            delta.x,
            remainder.x,
            position,
            horizontal=True,
            entity_id=entity_id,
            layer=layer,
        )
        return self._fall(
            Vector2(x, position.y),
            half_extents,
            delta.y,
            Vector2(rem_x, remainder.y),
            entity_id,
            block_x,
            layer,
        )

    def _fall(
        self,
        position: Vector2,
        half_extents: Vector2,
        distance: float,
        remainder: Vector2,
        entity_id: int | str | None,
        block_x: int | str | None,
        layer: CollisionLayer | None,
    ) -> MoveResult:
        """Move along y, and put the result together."""
        y, rem_y, hit_y, block_y = self._move_axis(
            position.y,
            half_extents,
            distance,
            remainder.y,
            position,
            horizontal=False,
            entity_id=entity_id,
            layer=layer,
        )
        return MoveResult(
            position=Vector2(position.x, y),
            remainder=Vector2(remainder.x, rem_y),
            hit_x=block_x is not None,
            hit_y=hit_y,
            blocking_x=block_x,
            blocking_y=block_y,
            grounded=hit_y and distance > 0,
        )

    def _walk(
        self,
        position: Vector2,
        half_extents: Vector2,
        delta: Vector2,
        remainder: Vector2,
        entity_id: int | str | None,
        step_height: int,
        layer: CollisionLayer | None,
    ) -> MoveResult:
        """Move along x keeping to the ground, then along y."""
        x, y = position.x, position.y
        rem_x = remainder.x + delta.x
        amount = round(rem_x)
        rem_x -= amount
        step = 1 if amount > 0 else -1
        blocking: int | str | None = None

        def blocker(at_x: float, at_y: float, moving: Vector2) -> int | str | None:
            centre = Vector2(at_x, at_y)
            return self._overlaps(centre, half_extents, moving, entity_id, layer)

        # Down as well as along: a one-way slope is ground to walk up.
        climbing, along, down = Vector2(step, 1), Vector2(step, 0), Vector2(0, 1)

        for _ in range(abs(amount)):
            ahead = x + step
            if blocker(ahead, y, climbing) is not None:
                for rise in range(1, step_height + 1):
                    if blocker(ahead, y - rise, climbing) is None:
                        x, y = ahead, y - rise
                        break
                else:
                    # Too high to climb, which a one-way shape is walked past.
                    blocking = blocker(ahead, y, along)
                    if blocking is not None:
                        rem_x = 0.0
                        break
                    x = ahead
                continue
            x = ahead
            # Down only where there is ground to meet: past an edge it falls.
            for drop in range(step_height + 1):
                if blocker(x, y + drop + 1, down) is not None:
                    y += drop
                    break
        return self._fall(
            Vector2(x, y),
            half_extents,
            delta.y,
            Vector2(rem_x, remainder.y),
            entity_id,
            blocking,
            layer,
        )

    def slide(
        self,
        position: Vector2,
        half_extents: Vector2,
        lost: Vector2,
        entity_id: int | str | None = None,
        layer: CollisionLayer | None = None,
    ) -> tuple[Vector2, Vector2]:
        """Spend motion a diagonal wall stopped, along the wall.

        For a character with no ground, after a `move()` that was blocked. A
        wall square to the motion takes it all, as before. A wall up to 63
        degrees from the motion takes the part that points into it. A corner
        overlapped by no more than two pixels is slipped round.

        Args:
            position: Where the character is, from `MoveResult.position`.
            half_extents: Half width and half height of its box.
            lost: The motion `move()` did not make on each axis that was
                blocked, and 0 on one that was not.
            entity_id: The character, excluded from the tests.
            layer: Its layer, as for `move()`.

        Returns:
            Where it ended up, and the motion still unspent on the axis of the
            larger `lost`: the other is 0.
        """
        horizontal = abs(lost.x) >= abs(lost.y)
        step = 1 if (lost.x if horizontal else lost.y) > 0 else -1
        ahead = abs(lost.x if horizontal else lost.y)
        across = lost.y if horizontal else lost.x
        x, y = position.x, position.y

        def free(forward: int, aside: int) -> bool:
            by = Vector2(forward, aside) if horizontal else Vector2(aside, forward)
            centre = Vector2(x + by.x, y + by.y)
            found = self._overlaps(centre, half_extents, by, entity_id, layer)
            return found is None

        side = 1 if across > 0 else -1
        while True:
            aside = 0
            if not free(step, 0):
                # Two pixels aside first: where that is blocked, so is one.
                if not free(step, 2 * side):
                    side = -side
                    if not free(step, 2 * side):
                        ahead = 0.0
                        break
                aside = side if free(step, side) else 2 * side
            # How far along the wall the motion reaches, times the length of
            # one step along it, against that length squared.
            reach = ahead + aside * across
            if reach < 1 + aside * aside:
                ahead = max(reach, 0.0)
                break
            ahead -= 1
            across -= aside
            x += step if horizontal else aside
            y += aside if horizontal else step
        # Never -0.0, which would not compare equal once written out.
        unspent = step * ahead + 0.0
        return Vector2(x, y), (
            Vector2(unspent, 0.0) if horizontal else Vector2(0.0, unspent)
        )

    def probe(
        self,
        position: Vector2,
        half_extents: Vector2,
        direction: Vector2,
        entity_id: int | str | None = None,
        layer: CollisionLayer | None = None,
    ) -> int | str | None:
        """Report what, if anything, is one pixel away in `direction`.

        A contact check that does not move or depend on velocity -- Celeste's
        `OnGround()` is exactly `CollideCheck(Position + Vector2.UnitY)`, an
        overlap test one pixel below, not a raycast. Ground/wall detection
        built on a raycast has to work around the query's own geometry (a
        swept circle can reach back into the caster); a probe built from the
        same overlap primitive as `move()` can't have that problem, because
        it is the same test a step would make.

        Args:
            position: The character's current centre.
            half_extents: Half width and half height of its box.
            direction: Which side to probe; only each axis's sign matters,
                so `Vector2(0, 1)` probes one pixel below and
                `Vector2(-1, 0)` probes one pixel to the left.
            entity_id: The character, excluded from the test.
            layer: Its layer, as for `move()`.

        Returns:
            The entity id found there, or None if that pixel is clear.
        """
        offset = Vector2(
            1.0 if direction.x > 0 else -1.0 if direction.x < 0 else 0.0,
            1.0 if direction.y > 0 else -1.0 if direction.y < 0 else 0.0,
        )
        centre = Vector2(position.x + offset.x, position.y + offset.y)
        return self._overlaps(centre, half_extents, offset, entity_id, layer)

    def fits(
        self,
        position: Vector2,
        half_extents: Vector2,
        moving: Vector2,
        entity_id: int | str | None = None,
        layer: CollisionLayer | None = None,
    ) -> bool:
        """Report whether a character would be clear of every solid somewhere.

        Args:
            position: The centre its box would have.
            half_extents: Half width and half height of that box.
            moving: Which way it would be moving, for one-way shapes.
            entity_id: The character, excluded from the test.
            layer: Its layer, as for `move()`.

        Returns:
            True if nothing is in the way there. What lies between is not
            looked at: that is `move()`.
        """
        return self._overlaps(position, half_extents, moving, entity_id, layer) is None

    def _move_axis(
        self,
        current: float,
        half_extents: Vector2,
        distance: float,
        remainder: float,
        position: Vector2,
        horizontal: bool,
        entity_id: int | str | None,
        layer: CollisionLayer | None,
    ) -> tuple[float, float, bool, int | str | None]:
        """Advance along one axis by whole pixels, banking the remainder.

        Args:
            current: Starting coordinate on this axis.
            half_extents: Half size of the character's box.
            distance: Signed distance requested on this axis this tick.
            remainder: Unspent sub-pixel motion from previous ticks.
            position: The character's full position, for the axis held
                fixed while this one is swept.
            horizontal: True for x, False for y.
            entity_id: Body to ignore.
            layer: The character's layer, or None.

        Returns:
            The coordinate reached, the new remainder, whether something
            stopped it short, and what that was.
        """
        remainder += distance
        amount = round(remainder)
        remainder -= amount

        if amount == 0:
            return current, remainder, False, None

        step = 1 if amount > 0 else -1
        moving = Vector2(step, 0) if horizontal else Vector2(0, step)
        blocking: int | str | None = None
        while amount != 0:
            candidate = current + step
            centre = (
                Vector2(candidate, position.y)
                if horizontal
                else Vector2(position.x, candidate)
            )
            blocker = self._overlaps(centre, half_extents, moving, entity_id, layer)
            if blocker is not None:
                blocking = blocker
                # Discard the banked remainder for the distance that
                # couldn't be travelled -- otherwise the moment the
                # obstruction clears, the character lurches forward by
                # everything gravity or input piled up while it was stuck.
                remainder = 0.0
                break
            current = candidate
            amount -= step

        return current, remainder, blocking is not None, blocking

    def _overlaps(
        self,
        centre: Vector2,
        half_extents: Vector2,
        moving: Vector2,
        entity_id: int | str | None,
        layer: CollisionLayer | None,
    ) -> int | str | None:
        """Test the character's box where a step of `moving` would put it."""
        probe = Vector2(
            max(half_extents.x - SKIN, 0.01), max(half_extents.y - SKIN, 0.01)
        )
        return self._engine.overlap_box(
            centre, probe, ignore_entity_id=entity_id, layer=layer, moving=moving
        )
