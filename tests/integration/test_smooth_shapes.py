"""Circles and lines with clean edges, where they were asked for."""

from __future__ import annotations

import math
from collections.abc import Callable

import numpy as np
import pytest

from pyguara.common.types import Color, Vector2
from pyguara.graphics.backends.wgpu import GpuFrame, WgpuRenderer
from pyguara.graphics.types import ShapeBatch, ShapeKind

SIZE = 64
WHITE = Color(255, 255, 255)
Draw = Callable[[WgpuRenderer], None]


@pytest.fixture
def cover(wgpu_frame):  # type: ignore[no-untyped-def]
    """Draw something white on black and return how covered each pixel is."""

    def draw(call: Draw, smooth: bool = True) -> np.ndarray:
        frame: GpuFrame = wgpu_frame(SIZE, SIZE)
        frame.gpu.smooth_shapes = smooth
        renderer = WgpuRenderer(frame)
        renderer.clear(Color(0, 0, 0))
        call(renderer)
        frame.gpu.end_frame()
        pixels = np.frombuffer(bytes(frame.gpu.read_pixels()), np.uint8)
        return pixels.reshape(SIZE, SIZE, 4)[..., 0] / 255

    return draw


def test_a_circle_covers_its_area_where_it_is(cover) -> None:  # type: ignore[no-untyped-def]
    shot = cover(lambda r: r.draw_circle(Vector2(30.25, 20.75), 7.5, WHITE))
    assert shot.sum() == pytest.approx(math.pi * 7.5**2, rel=0.01)
    ys, xs = np.mgrid[0:SIZE, 0:SIZE] + 0.5
    assert (shot * xs).sum() / shot.sum() == pytest.approx(30.25, abs=0.05)
    assert (shot * ys).sum() / shot.sum() == pytest.approx(20.75, abs=0.05)
    assert ((shot > 0.05) & (shot < 0.95)).any()


def test_a_ring_and_a_slanted_line_cover_theirs(cover) -> None:  # type: ignore[no-untyped-def]
    ring = cover(lambda r: r.draw_circle(Vector2(32, 32), 12, WHITE, width=3))
    assert ring.sum() == pytest.approx(math.pi * (12**2 - 9**2), rel=0.02)
    assert ring[32, 32] == 0

    line = cover(lambda r: r.draw_line(Vector2(10, 10), Vector2(50, 33), WHITE, 3))
    assert line.sum() == pytest.approx(math.hypot(40, 23) * 3, rel=0.03)


def test_a_batch_draws_what_the_calls_do(cover) -> None:  # type: ignore[no-untyped-def]
    one = cover(lambda r: r.draw_circle(Vector2(20.5, 20.25), 6.5, WHITE))
    many = cover(lambda r: r.draw_circles([(20.5, 20.25, 6.5, 0, 255, 255, 255, 255)]))
    assert np.array_equal(one, many)

    one = cover(lambda r: r.draw_line(Vector2(5.5, 9), Vector2(40, 30.5), WHITE, 2))
    many = cover(lambda r: r.draw_lines([(5.5, 9, 40, 30.5, 2, 255, 255, 255, 255)]))
    assert np.array_equal(one, many)


def test_a_shape_batch_has_smooth_edges_too(cover) -> None:  # type: ignore[no-untyped-def]
    batch = ShapeBatch(ShapeKind.CIRCLE, [(32, 32, 10, 10, 0, 1, 1, 1, 1, 0, 1)])
    shot = cover(lambda r: r.render_shapes(batch))
    assert shot.sum() == pytest.approx(math.pi * 100, rel=0.02)
    assert ((shot > 0.05) & (shot < 0.95)).any()


def test_off_every_pixel_is_in_or_out(cover) -> None:  # type: ignore[no-untyped-def]
    shot = cover(lambda r: r.draw_circle(Vector2(30.25, 20.75), 7.5, WHITE), False)
    assert set(np.unique(shot)) == {0.0, 1.0}


def test_the_setting_reaches_the_renderer() -> None:
    from pyguara.config.types import WindowConfig
    from pyguara.graphics.backends.wgpu.window import WgpuWindow

    window = WgpuWindow()
    window.open(WindowConfig(screen_width=8, screen_height=8, smooth_shapes=True))
    assert window.frame.gpu.smooth_shapes
