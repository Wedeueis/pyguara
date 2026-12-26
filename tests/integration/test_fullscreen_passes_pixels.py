"""What the fullscreen passes leave on the screen, read back in floats."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import numpy as np
import pytest

from pyguara.common.types import Color
from pyguara.graphics.lighting.passes import ensure_light_passes
from pyguara.graphics.pipeline.buffers import HDR_DTYPE
from pyguara.graphics.pipeline.device import FullscreenShader, WgpuDevice
from pyguara.graphics.pipeline.framebuffer import Framebuffer, FramebufferManager
from pyguara.graphics.pipeline.graph import RenderGraph
from pyguara.graphics.pipeline.passes.composite_pass import CompositePass
from pyguara.graphics.pipeline.passes.final_pass import FinalPass
from pyguara.graphics.pipeline.passes.post_process_pass import PostProcessPass
from pyguara.graphics.vfx.effects.bloom import BloomEffect
from pyguara.graphics.vfx.effects.heat_haze import HeatHazeEffect
from pyguara.graphics.vfx.effects.storm import StormEffect
from pyguara.graphics.vfx.effects.vignette import VignetteEffect
from pyguara.graphics.vfx.post_process import PostProcessEffect, PostProcessStack

pytestmark = pytest.mark.integration

SIZE = 32

# Bright on the left edge alone, dark elsewhere.
LEFT_EDGE = FullscreenShader(
    "left_edge",
    wgsl="@fragment fn fragment(in: Varying) -> @location(0) vec4<f32> "
    f"{{ return vec4<f32>(vec3<f32>(step(in.uv.x, 2.0 / {SIZE}.0) * 4.0), 1.0); }}",
)
ONE_COLUMN = FullscreenShader(
    "one_column",
    wgsl="@fragment fn fragment(in: Varying) -> @location(0) vec4<f32> "
    f"{{ let lit = select(0.0, 1.25, floor(in.uv.x * {SIZE}.0) == 10.0); "
    "return vec4<f32>(vec3<f32>(lit), 1.0); }",
)
LEFT_TO_RIGHT = FullscreenShader(
    "left_to_right",
    wgsl="@fragment fn fragment(in: Varying) -> @location(0) vec4<f32> "
    "{ return vec4<f32>(vec3<f32>(in.uv.x), 1.0); }",
)


class _Buffers:
    """Two HDR buffers on a frame, and the graph they belong to."""

    def __init__(self, make_frame: Any) -> None:
        self.frame = make_frame(SIZE, SIZE)
        self.device = WgpuDevice(self.frame)
        self.graph = RenderGraph(self.device, SIZE, SIZE)
        self.manager: FramebufferManager = self.graph.fbo_manager
        for name in ("source", "target", "bright"):
            self.manager.declare(name, dtype=HDR_DTYPE)
        self.source = self.manager.get_or_create("source")
        self.target = self.manager.get_or_create("target")

    def read(self, buffer: Framebuffer) -> np.ndarray:
        self.frame.gpu.end_frame()
        target: Any = buffer
        raw = self.frame.gpu.read_pixels(target.target)
        dtype = "<f2" if buffer.dtype == "f2" else np.uint8
        shape = (buffer.height, buffer.width, 4)
        return np.frombuffer(raw, dtype).reshape(shape).astype(float)

    def screen(self) -> np.ndarray:
        self.frame.gpu.end_frame()
        raw = bytes(self.frame.gpu.read_pixels())
        return np.frombuffer(raw, np.uint8).reshape(SIZE, SIZE, 4)


@pytest.fixture
def buffers(wgpu_frame: Any) -> Iterator[_Buffers]:
    made = _Buffers(wgpu_frame)
    yield made
    made.manager.release_all()


def _bloom(buffers: _Buffers, **options: Any) -> BloomEffect:
    return BloomEffect(buffers.manager, **options)


EFFECTS: dict[str, Callable[[_Buffers], PostProcessEffect]] = {
    "bloom": lambda buffers: _bloom(buffers, threshold=0.9),
    "heat haze": lambda _: HeatHazeEffect(haze=0.0, dust=0.0),
    "storm": lambda _: StormEffect(),
    "vignette": lambda _: VignetteEffect(intensity=0.0),
}


@pytest.mark.parametrize("name", EFFECTS)
def test_an_effect_leaves_nothing_of_the_last_frame(
    buffers: _Buffers, name: str
) -> None:
    """A translucent picture over a white one, which its output still held."""
    buffers.source.clear_rgba((0.2, 0.2, 0.2, 0.25))
    buffers.target.clear_rgba((1.0, 1.0, 1.0, 1.0))

    EFFECTS[name](buffers).apply(buffers.device, buffers.source, buffers.target)

    pixels = buffers.read(buffers.target)
    assert pixels[..., :3] == pytest.approx(0.2, abs=0.01)


def test_the_final_pass_shows_a_translucent_picture_as_it_is(
    buffers: _Buffers,
) -> None:
    world = buffers.manager.get_or_create("world")
    world.clear_rgba((0.2, 0.4, 0.6, 0.25))
    buffers.graph.add_pass(FinalPass())
    buffers.frame.gpu.clear(255, 255, 255, 255)

    buffers.graph.execute()

    assert buffers.screen()[4, 4].tolist() == [51, 102, 153, 255]


def test_a_composite_without_a_light_map_is_the_world(buffers: _Buffers) -> None:
    world = buffers.manager.get_or_create("world")
    world.clear_rgba((0.5, 0.25, 0.75, 1.0))

    CompositePass().execute(buffers.graph)

    lit = buffers.read(buffers.manager.get_or_create("composite"))
    assert lit[4, 4] == pytest.approx([0.5, 0.25, 0.75, 1.0], abs=0.01)


@pytest.mark.parametrize("value", [0.0, 0.5])
def test_a_threshold_of_zero_makes_everything_glow(
    buffers: _Buffers, value: float
) -> None:
    buffers.source.clear_rgba((value, value, value, 1.0))

    _bloom(buffers, threshold=0.0).apply(buffers.device, buffers.source, buffers.target)

    pixels = buffers.read(buffers.target)[..., 0]
    assert np.isfinite(pixels).all()
    assert (pixels > value).all() if value else (pixels == 0.0).all()


def test_bloom_comes_in_without_a_step(buffers: _Buffers) -> None:
    """Just past the threshold there is next to nothing, and later all of it."""
    buffers.device.run(LEFT_TO_RIGHT, {}, {}, buffers.source)
    bloom = _bloom(buffers, threshold=0.5, blur_passes=0)

    bloom.apply(buffers.device, buffers.source, buffers.target)

    glow = buffers.read(buffers.manager.get_or_create("_bloom_bright"))[0, :, 0]
    half = SIZE // 2
    assert len(glow) == half
    assert glow[: half // 2].max() == 0.0
    assert 0.0 < glow[half // 2] < 0.05
    assert glow[-1] == pytest.approx((half - 0.5) / half, abs=0.01)


def test_a_line_a_pixel_wide_glows_as_much_as_its_light(buffers: _Buffers) -> None:
    """Half the size, each of the four pixels in one is judged by itself."""
    buffers.device.run(ONE_COLUMN, {}, {}, buffers.source)

    _bloom(buffers, threshold=0.8, blur_passes=0).apply(
        buffers.device, buffers.source, buffers.target
    )

    glow = buffers.read(buffers.manager.get_or_create("_bloom_bright"))[..., 0]
    assert glow[:, 5] == pytest.approx(1.25 / 2, abs=0.01)
    assert np.delete(glow, 5, axis=1).max() == 0.0


def test_bloom_does_not_come_in_from_the_other_side(buffers: _Buffers) -> None:
    buffers.device.run(LEFT_EDGE, {}, {}, buffers.source)

    _bloom(buffers, threshold=0.5).apply(buffers.device, buffers.source, buffers.target)

    pixels = buffers.read(buffers.target)[..., 0]
    assert pixels[:, 4].min() > 0.01
    assert pixels[:, -6:].max() == 0.0


def test_lighting_reaches_a_post_process_pass_already_there(
    buffers: _Buffers,
) -> None:
    post = PostProcessPass(PostProcessStack(buffers.manager), input_fbo_name="world")
    buffers.graph.add_pass(post)
    buffers.graph.add_pass(FinalPass(post.output_fbo_name))

    light = ensure_light_passes(buffers.graph)

    assert light is not None
    assert post.input_fbo_name == "composite"
    buffers.manager.get_or_create("world").clear(Color(200, 200, 200))
    buffers.graph.execute()
    assert buffers.screen()[4, 4, 0] == 200
    buffers.device.clear(buffers.manager.get_or_create("lightmap"), (0.5, 0.5, 0.5, 1))
    light.enabled = False
    buffers.graph.execute()
    assert buffers.screen()[4, 4, 0] == 100
