"""What `Sparks` and `ParticleSystem` share: rates, empty pools, and the way out."""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

import numpy as np
import pytest

from pyguara.common.random import RandomStream
from pyguara.common.types import Color, Rect, Vector2
from pyguara.graphics.backends.wgpu import WgpuRenderer
from pyguara.graphics.backends.wgpu.textures import ImageTexture
from pyguara.graphics.components.camera import Camera2D
from pyguara.graphics.components.particles import ParticleSystem
from pyguara.graphics.types import ShapeBatch
from pyguara.graphics.vfx.sparks import Sparks

ORANGE = Color(255, 180, 60)
RED, GREEN = (255, 0, 0, 255), (0, 255, 0, 128)


def _image(name: str = "dot", size: int = 4) -> ImageTexture:
    return ImageTexture(name, b"\xff" * size * size * 4, size, size)


def _sparks(drag: float) -> Sparks:
    pool = Sparks(8, RandomStream(2))
    pool.burst(Vector2(5, 5), ORANGE, count=4, drag=drag, life=9.0)
    return pool


def _particles(damping: float) -> ParticleSystem:
    pool = ParticleSystem(8, RandomStream(2))
    pull = Vector2(30, 200)
    pool.emit(
        _image(), Vector2(5, 5), count=4, damping=damping, life=9.0, acceleration=pull
    )
    return pool


@pytest.mark.parametrize("make", [_sparks, _particles])
@pytest.mark.parametrize("kept", [0.0, 0.85, 0.98, 1.0])
def test_a_burst_flies_as_far_at_any_frame_rate(
    make: Callable[[float], Any], kept: float
) -> None:
    after = []
    for rate in (60, 20, 144, 240):
        pool = make(kept)
        for _ in range(rate):
            pool.update(1.0 / rate)
        after.append([pool._native.slot(index)[:4] for index in range(4)])
    for other in after[1:]:
        assert np.allclose(after[0], other, rtol=1e-3, atol=0.05)


@pytest.mark.parametrize("kept", [-0.1, math.nan, math.inf])
def test_a_share_of_speed_that_is_none_is_refused(kept: float) -> None:
    with pytest.raises(ValueError, match="drag must be finite and 0 or more"):
        _sparks(kept)
    with pytest.raises(ValueError, match="damping must be finite and 0 or more"):
        _particles(kept)


def test_a_pool_of_nothing_holds_nothing(wgpu_frame: Any) -> None:
    renderer = WgpuRenderer(wgpu_frame(32, 32))
    sparks, particles = Sparks(0), ParticleSystem(0)
    sparks.burst(Vector2(5, 5), ORANGE, count=4)
    particles.emit(_image(), Vector2(5, 5), count=4)
    for pool in (sparks, particles):
        pool.update(0.1)
        assert pool.live_count == 0
    sparks.render(renderer)
    particles.render(renderer, Camera2D(32, 32))


def test_sparks_reach_the_screen_as_a_list_of_their_rows_would(
    wgpu_frame: Any,
) -> None:
    shots = []
    for as_lists in (False, True):
        frame = wgpu_frame(64, 64)
        renderer = WgpuRenderer(frame)
        frame.gpu.clear(0, 0, 0, 255)
        if as_lists:
            draw = renderer.render_shapes

            def listed(batch: Any, draw: Any = draw) -> None:
                rows = [list(row) for row in batch.instances]
                draw(ShapeBatch(batch.kind, rows))

            renderer.render_shapes = listed  # type: ignore[method-assign]
        for streak in (False, True):
            pool = Sparks(64, RandomStream(8))
            pool.burst(Vector2(32, 32), ORANGE, count=40, radius=4, streak=streak)
            pool.update(0.1)
            pool.render(renderer, Vector2(1, 2))
        frame.gpu.end_frame()
        shots.append(bytes(frame.gpu.read_pixels()))
    assert shots[0] == shots[1]
    assert len(set(shots[0])) > 20


def test_packed_rows_read_as_a_sequence() -> None:
    circles, lines = _sparks(1.0)._native.pack_rows(0.0, 0.0)
    assert (len(circles), len(lines)) == (4, 0)
    assert not lines
    assert [len(row) for row in circles] == [11] * 4
    for index in (4, -1):
        with pytest.raises(IndexError, match="there are 4"):
            circles[index]


@pytest.mark.parametrize("turn", [0.0, 0.6])
def test_particles_are_the_same_instances_taken_whole_or_as_lists(
    wgpu_frame: Any, turn: float
) -> None:
    pool = ParticleSystem(200, RandomStream(9))
    one, other = _image("one"), _image("other", 7)
    for texture, scale in ((one, 1.0), (other, 0.4), (one, 2.0)):
        pool.emit(
            texture, Vector2(10, 20), count=30, scale=Vector2(scale, 1), life=2,
            scale_velocity=Vector2(-0.9, 0), color_start=RED, color_end=GREEN,
            fade_out=0.8, source_rect=[Rect(0, 0, 2, 4), Rect(1, 1, 3, 2)],
        )  # fmt: skip
    pool.update(0.5)
    camera = Camera2D(64, 64)
    camera.position, camera.zoom, camera.rotation = Vector2(8, 9), 1.7, turn

    class _Lists:
        """The same renderer without `render_rows`."""

        def __init__(self, renderer: WgpuRenderer) -> None:
            self.width, self.height = renderer.width, renderer.height
            self.render_batch = renderer.render_batch

    taken = []
    for wrap in (lambda renderer: renderer, _Lists):
        frame = wgpu_frame(64, 64)
        pool.render(wrap(WgpuRenderer(frame)), camera)
        assert frame.gpu.pending_runs == 2
        taken.append(bytes(frame.gpu.pending_instance_bytes()))
    assert taken[0] == taken[1]
    assert len(taken[0]) > 1000


def test_untinted_particles_are_not_tinted_as_lists() -> None:
    """The software renderer copies an image to tint it."""
    batches: list[Any] = []

    class _Backend:
        width = height = 64
        render_batch = staticmethod(batches.append)

    pool = ParticleSystem(8, RandomStream(1))
    pool.emit(_image(), Vector2(0, 0), count=3)
    pool.render(_Backend(), Camera2D(64, 64))  # type: ignore[arg-type]
    (batch,) = batches
    assert not batch.colors_enabled and batch.colors == []
    assert batch.transforms_enabled and len(batch.rotations) == 3
