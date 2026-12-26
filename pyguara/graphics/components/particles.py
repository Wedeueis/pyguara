"""Textured particles for transient effects: smoke, fire, debris.

`ParticleSystem` is a fixed-capacity pool that favours count over
per-particle sorting. The pool is held in Rust as arrays and has no
Python implementation; the random draws of an emission stay in Python,
on the engine's seeded stream.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from pyguara.common.random import RandomStream
from pyguara.common.types import Rect, Vector2
from pyguara.graphics.components.camera import Camera2D
from pyguara.graphics.pipeline.viewport import Viewport
from pyguara.graphics.protocols import IRenderer, RowBatchRenderer
from pyguara.graphics.types import RenderBatch, RowBatch
from pyguara.native import require_extension
from pyguara.resources.types import Texture

if TYPE_CHECKING:
    from pyguara.pyguara_core_rs import NativeParticlePool

_Rgba = tuple[int, int, int, int]


@dataclass(frozen=True, slots=True)
class Particle:
    """One particle for `ParticleSystem.spawn`, with values of its own.

    Attributes:
        position: Where it starts, in world space.
        velocity: How fast it moves, in units a second.
        life: How long it lasts, in seconds, once it has appeared.
        delay: Seconds before it appears.
        acceleration: What is added to its velocity each second.
        drag: The share of its velocity it loses in a second, 0 to 1. The
            same at any frame rate.
        rotation: Its angle at first, in degrees clockwise.
        angular_velocity: How far it turns in a second, in degrees.
        scale: Its size at first.
        scale_end: Its size when it disappears, or None to keep `scale`.
        color_start: Its tint at first.
        color_end: Its tint when it disappears, or None to keep `color_start`.
        fade_in: The share of its life it takes to appear, 0 to 1.
        fade_out: The share of its life it takes to disappear.
        source_rect: The part of the texture it shows, in pixels, or None for
            all of it.
    """

    position: Vector2
    velocity: Vector2 = field(default_factory=Vector2.zero)
    life: float = 1.0
    delay: float = 0.0
    acceleration: Vector2 = field(default_factory=Vector2.zero)
    drag: float = 0.0
    rotation: float = 0.0
    angular_velocity: float = 0.0
    scale: Vector2 = field(default_factory=Vector2.one)
    scale_end: Vector2 | None = None
    color_start: _Rgba = (255, 255, 255, 255)
    color_end: _Rgba | None = None
    fade_in: float = 0.0
    fade_out: float = 0.0
    source_rect: Rect | None = None


class ParticleSystem:
    """Manager for all particle effects in the game.

    Acts as a self-contained mini-engine that handles the lifecycle (Update)
    and batching (Render) of thousands of small entities.
    """

    def __init__(
        self,
        capacity: int = 1000,
        rng: RandomStream | None = None,
        additive: bool = False,
    ) -> None:
        """Initialize the particle pool.

        Args:
            capacity (int): Maximum number of concurrent particles.
                            Higher numbers use more RAM but allow denser effects.
            rng (RandomStream | None): Random stream driving per-particle
                spread/speed/rotation. Defaults to a fresh, unseeded stream.
            additive (bool): Add to what is drawn already instead of covering
                it, for fire, sparks and magic.

        Raises:
            RuntimeError: If the native extension cannot be imported.
        """
        self.additive = additive
        self._capacity = capacity
        self._rng = rng if rng is not None else RandomStream()
        self._native: NativeParticlePool = require_extension(
            "ParticleSystem"
        ).NativeParticlePool(capacity)
        # Textures cannot live in a float column, so the native pool holds
        # an index into this list and the mapping stays here. The same goes
        # for source rects.
        self._forget_textures()

    @property
    def live_count(self) -> int:
        """How many particles are currently alive."""
        return int(self._native.live_count())

    def _texture_slot(self, texture: Texture) -> int:
        """Return this texture's index, registering it on first use.

        Keyed on identity rather than equality: a `Texture` is a handle to a
        GPU allocation, and two handles to the same image are still two
        bindings.
        """
        key = id(texture)
        slot = self._texture_ids.get(key)
        if slot is None:
            slot = len(self._textures)
            self._texture_ids[key] = slot
            self._textures.append(texture)
        return slot

    def _rect_slot(self, rect: Rect | None) -> int:
        """Return this source rect's index, where 0 is the whole texture."""
        if rect is None:
            return 0
        key = (rect.x, rect.y, rect.width, rect.height)
        slot = self._rect_ids.get(key)
        if slot is None:
            slot = len(self._rects)
            self._rect_ids[key] = slot
            self._rects.append(key)
        return slot

    def clear(self) -> None:
        """Remove every particle, and let go of the textures they used."""
        self._native.clear()
        self._forget_textures()

    def _forget_textures(self) -> None:
        self._textures: list[Texture] = []
        self._texture_ids: dict[int, int] = {}
        self._rects: list[tuple[int, int, int, int] | None] = [None]
        self._rect_ids: dict[tuple[int, int, int, int], int] = {}

    def emit(
        self,
        texture: Texture,
        position: Vector2,
        count: int = 1,
        speed: float = 100.0,
        spread: float = 360.0,
        life: float | tuple[float, float] = 1.0,
        acceleration: Vector2 = Vector2.zero(),
        damping: float = 1.0,
        angular_velocity: float = 0.0,
        scale: Vector2 = Vector2.one(),
        scale_velocity: Vector2 = Vector2.zero(),
        color_start: tuple[int, int, int, int] | None = None,
        color_end: tuple[int, int, int, int] | None = None,
        *,
        direction: float | None = None,
        aligned: bool = False,
        delay: float | tuple[float, float] = 0.0,
        fade_in: float = 0.0,
        fade_out: float = 0.0,
        source_rect: Rect | Sequence[Rect] | None = None,
    ) -> None:
        """Spawn new particles with optional physics and visual effects.

        Where a pair is taken, each particle draws its own value between the
        two. For particles that differ in other ways, see `spawn`.

        Args:
            texture (Texture): The image to use.
            position (Vector2): The emission origin in World Space.
            count (int): How many particles to spawn at once.
            speed (float): Initial speed magnitude.
            spread (float): Angle spread in degrees (360 = circle, 0 = laser).
            life: Duration in seconds before disappearing, or a pair.
            acceleration (Vector2): Constant acceleration (e.g., Vector2(0, 200) for gravity).
            damping (float): Speed kept over each sixtieth of a second, at any
                frame rate (1.0 = all of it, 0.98 = slight air resistance).
            angular_velocity (float): Rotation speed in degrees per second.
            scale (Vector2): Initial scale.
            scale_velocity (Vector2): Scale change per second.
            color_start (Optional[tuple]): Initial RGBA color (r, g, b, a).
            color_end (Optional[tuple]): Final RGBA color for fade effect.
            direction: The middle of the spread, in degrees: 0 is right, 90 is
                down, -90 is up. None starts the spread at right instead, and
                turns clockwise from there.
            aligned: Point each particle the way it sets off, rather than any
                way.
            delay: Seconds before they appear, or a pair.
            fade_in: The share of their life they take to appear, 0 to 1.
            fade_out: The share of their life they take to disappear.
            source_rect: The part of `texture` to show, in pixels, or several
                for each particle to pick from. None is all of it.

        Raises:
            ValueError: If `damping` is negative or not finite.
        """
        # The random draws stay in Python: an emission takes at least three
        # per particle from the engine's seeded stream, and a replay restores
        # that seed. Only as many particles as will fit are drawn for, so
        # an emission that overflows leaves the stream where a smaller one
        # would have. An option that is not used draws nothing.
        spawnable = min(count, self._capacity - int(self._native.live_count()))
        rects = [source_rect] if isinstance(source_rect, Rect) else source_rect
        slots = [self._rect_slot(rect) for rect in rects] if rects else []
        first = 0.0 if direction is None else direction - spread / 2

        # Columns of plain numbers, not a tuple for each particle: a tuple is
        # one more object for the garbage collector to look at.
        velocity_x: list[float] = []
        velocity_y: list[float] = []
        rotations: list[float] = []
        lives: list[float] = []
        delays: list[float] = []
        shown: list[int] = []
        for _ in range(spawnable):
            angle = first + self._rng.uniform(0, spread)
            heading = Vector2.right().rotate_degrees(angle)
            velocity = heading * self._rng.uniform(speed * 0.5, speed * 1.5)
            velocity_x.append(velocity.x)
            velocity_y.append(velocity.y)
            rotation = self._rng.uniform(0, 360)
            rotations.append(angle if aligned else rotation)
            if isinstance(life, tuple):
                lives.append(self._rng.uniform(*life))
            if isinstance(delay, tuple):
                delays.append(self._rng.uniform(*delay))
            if slots:
                shown.append(slots[0] if len(slots) == 1 else self._rng.choice(slots))

        tint = None
        if color_start is not None and color_end is not None:
            tint = (color_start, color_end)
        # Zeroes stand where each particle has its own value.
        shared = (
            position.x,
            position.y,
            0.0,
            0.0,
            acceleration.x,
            acceleration.y,
            damping,
            0.0,
            0.0 if isinstance(life, tuple) else life,
            0.0 if isinstance(delay, tuple) else delay,
            0.0,
            angular_velocity,
            scale.x,
            scale.y,
            scale_velocity.x,
            scale_velocity.y,
            fade_in,
            fade_out,
        )
        self._native.emit(
            self._texture_slot(texture),
            shared,
            velocity_x,
            velocity_y,
            rotations,
            lives,
            delays,
            shown,
            tint,
        )

    def spawn(self, texture: Texture, particles: Iterable[Particle]) -> int:
        """Spawn particles that each have values of their own.

        Nothing is random here: the caller lays the particles out. When the
        pool is full, the rest are dropped.

        Args:
            texture: The image they share. Each may show a part of it.
            particles: The particles, those behind first.

        Returns:
            How many were spawned.

        Raises:
            ValueError: If a `drag` is not from 0 to 1.
        """
        rows: list[tuple[float, ...]] = []
        shown: list[int] = []
        tints: list[tuple[_Rgba, _Rgba]] = []
        for one in particles:
            growth = (0.0, 0.0)
            if one.scale_end is not None and one.life > 0:
                growth = (
                    (one.scale_end.x - one.scale.x) / one.life,
                    (one.scale_end.y - one.scale.y) / one.life,
                )
            rows.append(
                (
                    one.position.x,
                    one.position.y,
                    one.velocity.x,
                    one.velocity.y,
                    one.acceleration.x,
                    one.acceleration.y,
                    1.0,
                    one.drag,
                    one.life,
                    one.delay,
                    one.rotation,
                    one.angular_velocity,
                    one.scale.x,
                    one.scale.y,
                    *growth,
                    one.fade_in,
                    one.fade_out,
                )
            )
            shown.append(self._rect_slot(one.source_rect))
            tints.append((one.color_start, one.color_end or one.color_start))
        return int(self._native.spawn(self._texture_slot(texture), rows, shown, tints))

    def emit_preset(
        self,
        preset_name: str,
        texture: Texture,
        position: Vector2,
    ) -> None:
        """Emit particles using a pre-configured preset.

        Args:
            preset_name (str): Name of the preset ("fire", "smoke", "explosion", etc.).
            texture (Texture): The particle texture to use.
            position (Vector2): Emission position in world space.

        Raises:
            KeyError: If preset_name doesn't exist.

        Example:
            particle_system.emit_preset("fire", fire_texture, player_pos)
        """
        if preset_name not in PARTICLE_PRESETS:
            available = ", ".join(PARTICLE_PRESETS.keys())
            raise KeyError(f"Preset '{preset_name}' not found. Available: {available}")

        config = PARTICLE_PRESETS[preset_name]

        self.emit(
            texture=texture,
            position=position,
            count=config.count,
            speed=config.speed,
            spread=config.spread,
            life=config.life,
            acceleration=config.acceleration,
            damping=config.damping,
            angular_velocity=config.angular_velocity,
            scale=config.scale,
            scale_velocity=config.scale_velocity,
            color_start=config.color_start,
            color_end=config.color_end,
            direction=config.direction,
            aligned=config.aligned,
            delay=config.delay,
            fade_in=config.fade_in,
            fade_out=config.fade_out,
        )

    def update(self, dt: float) -> None:
        """Advance the simulation with physics and visual effects.

        Updates positions, applies physics (acceleration, damping),
        visual effects (rotation, scale), and color animation.

        Args:
            dt (float): Delta time in seconds.
        """
        self._native.update(dt)

    def render(
        self, backend: IRenderer, camera: Camera2D, viewport: Viewport | None = None
    ) -> None:
        """Draw all active particles, one batch per texture.

        Each is centred on its position, at its own rotation and scale. They
        are placed, tinted and grouped in Rust, and a `RowBatchRenderer` is
        handed them without a Python value for each.
        """
        if viewport is None:
            viewport = Viewport(0, 0, backend.width, backend.height)

        placed = self._place(
            camera.zoom,
            camera.screen_offset(viewport),
            camera.rotation,
            (viewport.centerx, viewport.centery),
        )
        takes_rows = isinstance(backend, RowBatchRenderer)
        for batch in placed:
            if takes_rows:
                backend.render_rows(batch)  # type: ignore[attr-defined]
            else:
                backend.render_batch(batch.as_render_batch(camera.zoom))

    def batches(self, zoom: float, offset: Vector2) -> list[RenderBatch]:
        """Return what `render` would draw, one `RenderBatch` per texture.

        For a game that draws them between other things, or places its world
        on the screen by other means than a camera.

        Args:
            zoom: How many pixels one world unit takes.
            offset: The pixel the world's origin is at.
        """
        return [batch.as_render_batch(zoom) for batch in self._place(zoom, offset)]

    def _place(
        self,
        zoom: float,
        offset: Vector2,
        rotation: float = 0.0,
        pivot: tuple[float, float] = (0.0, 0.0),
    ) -> list[RowBatch]:
        """Place, tint and group the particles, one `RowBatch` per texture."""
        placed = self._native.place(
            (zoom, offset.x, offset.y, rotation, *pivot), self._rects
        )
        return [
            RowBatch(self._textures[slot], placed, run, self.additive)
            for run, (slot, _) in enumerate(placed.runs())
        ]


# ===== Particle Emitter Presets =====


@dataclass
class ParticleEmitterConfig:
    """Configuration preset for particle effects.

    Stores all parameters needed to emit a specific particle effect style.
    """

    count: int = 10
    speed: float = 100.0
    spread: float = 360.0
    life: float | tuple[float, float] = 1.0
    acceleration: Vector2 = field(default_factory=Vector2.zero)
    damping: float = 1.0
    angular_velocity: float = 0.0
    scale: Vector2 = field(default_factory=Vector2.one)
    scale_velocity: Vector2 = field(default_factory=Vector2.zero)
    color_start: tuple[int, int, int, int] | None = None
    color_end: tuple[int, int, int, int] | None = None
    direction: float | None = None
    aligned: bool = False
    delay: float | tuple[float, float] = 0.0
    fade_in: float = 0.0
    fade_out: float = 0.0


# Pre-configured particle presets
PARTICLE_PRESETS: dict[str, ParticleEmitterConfig] = {
    "fire": ParticleEmitterConfig(
        count=20,
        speed=50.0,
        spread=45.0,  # Upward cone
        direction=-90.0,
        life=0.8,
        acceleration=Vector2(0, -100),  # Float upward
        damping=0.95,  # Slight air resistance
        angular_velocity=180.0,  # Spin moderately
        scale=Vector2(0.5, 0.5),
        scale_velocity=Vector2(0.3, 0.3),  # Grow over time
        color_start=(255, 200, 50, 255),  # Bright yellow-orange
        color_end=(255, 50, 0, 0),  # Fade to transparent red
    ),
    "smoke": ParticleEmitterConfig(
        count=15,
        speed=30.0,
        spread=90.0,  # Wide spread
        direction=-90.0,
        life=2.0,
        acceleration=Vector2(0, -20),  # Slow float upward
        damping=0.98,  # Strong air resistance
        angular_velocity=45.0,  # Slow spin
        scale=Vector2(0.3, 0.3),
        scale_velocity=Vector2(0.5, 0.5),  # Expand significantly
        color_start=(100, 100, 100, 200),  # Gray, semi-transparent
        color_end=(50, 50, 50, 0),  # Fade to transparent
    ),
    "explosion": ParticleEmitterConfig(
        count=50,
        speed=300.0,
        spread=360.0,  # Full circle
        life=0.5,
        acceleration=Vector2(0, 200),  # Strong gravity
        damping=0.92,  # Rapid slowdown
        angular_velocity=720.0,  # Fast spin
        scale=Vector2(0.8, 0.8),
        scale_velocity=Vector2(-1.0, -1.0),  # Shrink over time
        color_start=(255, 255, 150, 255),  # Bright white-yellow
        color_end=(255, 100, 0, 0),  # Fade to orange
    ),
    "sparks": ParticleEmitterConfig(
        count=30,
        speed=200.0,
        spread=180.0,  # Upward hemisphere
        direction=-90.0,
        life=0.6,
        acceleration=Vector2(0, 400),  # Strong gravity
        damping=0.96,
        angular_velocity=360.0,
        scale=Vector2(0.2, 0.2),
        scale_velocity=Vector2(-0.2, -0.2),  # Shrink
        color_start=(255, 255, 200, 255),  # Bright yellow
        color_end=(255, 150, 0, 0),  # Fade to orange
    ),
    "rain": ParticleEmitterConfig(
        count=100,
        speed=400.0,
        spread=10.0,  # Narrow, downward
        direction=90.0,
        life=1.5,
        acceleration=Vector2(0, 200),  # Gravity
        damping=1.0,  # No air resistance
        angular_velocity=0.0,  # No rotation
        scale=Vector2(0.1, 0.4),  # Elongated
        scale_velocity=Vector2(0, 0),  # No size change
        color_start=(100, 150, 255, 150),  # Blue, semi-transparent
        color_end=(100, 150, 255, 50),  # Fade slightly
    ),
}
