"""The wgpu frame under misuse: errors that raise, state that ends, no leaks."""

from __future__ import annotations

import gc
import signal
from collections.abc import Callable
from typing import Any

import pytest

from pyguara import native
from pyguara.common.types import Color, Rect
from pyguara.graphics.backends.wgpu.frame import FONT_CACHE_LIMIT, GpuFrame
from pyguara.graphics.backends.wgpu.renderer import WgpuRenderer
from pyguara.graphics.backends.wgpu.textures import ImageTexture
from pyguara.graphics.backends.wgpu.window import WgpuWindow, translate
from pyguara.graphics.owned_cache import OwnedCache
from pyguara.graphics.pipeline.device import (
    FullscreenShader,
    SpriteShader,
    WgpuDevice,
)
from pyguara.graphics.pipeline.passes.final_pass import BLIT
from pyguara.input import keys
from tests.conftest import REQUIRE_GPU

RED, GREEN, BLUE = (255, 0, 0, 255), (0, 255, 0, 255), (0, 0, 255, 255)
WHITE = b"\xff\xff\xff\xff"

TINT = """
fn material(sprite: Sprite) -> vec4<f32> {
    return vec4<f32>(0.0, 1.0, 0.0, 1.0);
}
"""


@pytest.fixture
def frame() -> GpuFrame:
    try:
        return GpuFrame(16, 16)
    except RuntimeError as error:
        if REQUIRE_GPU:
            pytest.fail(f"PYGUARA_REQUIRE_GPU is set and no adapter opened: {error}")
        pytest.skip(f"no graphics adapter for wgpu: {error}")


def _pixel(frame: GpuFrame, x: int, y: int, target: int = 0) -> tuple[int, ...]:
    """Draw what is queued and return one pixel."""
    frame.gpu.end_frame()
    pixels = bytes(frame.gpu.read_pixels(target))
    at = (y * 16 + x) * 4
    return tuple(pixels[at : at + 4])


def _fill(frame: GpuFrame, color: tuple[int, int, int, int]) -> None:
    frame.gpu.rect(0, 0, 16, 16, *color)


# -- errors ----------------------------------------------------------------


def test_a_gpu_error_raises_and_the_next_frame_is_drawn(frame: GpuFrame) -> None:
    solid = """
    @fragment
    fn fragment(in: Varying) -> @location(0) vec4<f32> {
        return vec4<f32>(1.0);
    }
    """
    shader = FullscreenShader("solid", inputs=(), wgsl=solid)
    # More uniforms than a GPU binds at once: only its own validation says so.
    size = 1 << 17
    effect = frame.gpu.create_effect(shader.wgsl_source(), 0, size)
    with pytest.raises(RuntimeError, match="the GPU reported"):
        frame.gpu.fullscreen(effect, 0, [], bytes(size), 0, None, None)
    with pytest.raises(RuntimeError, match="the GPU reported"):
        frame.gpu.end_frame()

    _fill(frame, GREEN)
    assert _pixel(frame, 8, 8) == GREEN
    assert frame.gpu.lost is None


@pytest.mark.parametrize(
    ("viewport", "inside"),
    [((4, -8, 16, 16), (8, 12)), ((-8, 4, 16, 16), (2, 2)), ((8, 8, 64, 64), (12, 2))],
)
def test_a_viewport_may_hang_over_the_edge(
    frame: GpuFrame, viewport: tuple[int, int, int, int], inside: tuple[int, int]
) -> None:
    device = WgpuDevice(frame)
    source = device.create_target("source", 16, 16, samples=0, dtype="f1")
    source.clear(Color(*RED))
    device.run(BLIT, {"u_texture": source}, {}, None, viewport=viewport)

    assert _pixel(frame, *inside) == RED


def test_a_viewport_no_gpu_takes_is_refused(frame: GpuFrame) -> None:
    device = WgpuDevice(frame)
    source = device.create_target("source", 16, 16, samples=0, dtype="f1")
    with pytest.raises(ValueError, match="viewport"):
        device.run(BLIT, {"u_texture": source}, {}, None, viewport=(0, 0, 10**7, 4))


def test_a_target_resized_under_a_scissor_is_still_drawn(frame: GpuFrame) -> None:
    device = WgpuDevice(frame)
    buffer = device.create_target("small", 64, 64, samples=0, dtype="f1")
    buffer.bind()
    frame.gpu.set_scissor(0, 0, 64, 64)
    frame.gpu.rect(0, 0, 64, 64, *RED)
    buffer.resize(16, 16)

    assert _pixel(frame, 8, 8, buffer.target) == RED  # type: ignore[attr-defined]


def test_an_empty_mesh_and_a_display_with_no_size_draw_nothing(
    frame: GpuFrame,
) -> None:
    triangle = b"\0" * 60
    command = (0, 3, 0, 0, 0, 0, 16, 16)
    indices = b"\0" * 12
    before = frame.gpu.pending_steps
    frame.gpu.mesh(0, b"", indices, [command], (0, 0, 16, 16))
    frame.gpu.mesh(0, triangle, indices, [command], (0, 0, 0, 0))

    assert frame.gpu.pending_steps == before
    frame.gpu.end_frame()


def test_an_atlas_region_with_no_size_draws_nothing(frame: GpuFrame) -> None:
    image = frame.gpu.create_texture(1, 1, WHITE)
    frame.gpu.sprites(image, [(8.0, 8.0)], [(0, 0, 0, 0)], [45.0], centered=False)

    assert frame.gpu.pending == 0


# -- state -----------------------------------------------------------------


def test_a_clear_in_a_scissor_replaces_what_is_there(frame: GpuFrame) -> None:
    renderer = WgpuRenderer(frame)
    _fill(frame, RED)
    renderer.set_viewport(Rect(0, 0, 8, 16))
    renderer.clear(Color(0, 0, 255, 0))

    assert _pixel(frame, 2, 2) == (0, 0, 255, 0)


def test_a_clear_is_not_drawn_with_the_sprites_material(frame: GpuFrame) -> None:
    material = frame.gpu.create_material(
        SpriteShader("tint", wgsl=TINT).wgsl_source(), 0, False
    )
    frame.gpu.set_material(material, b"", None)
    frame.gpu.set_scissor(0, 0, 8, 16)
    frame.gpu.clear(*BLUE)

    assert _pixel(frame, 2, 2) == BLUE


def test_a_resize_forgets_the_material_being_drawn_with(frame: GpuFrame) -> None:
    material = frame.gpu.create_material(
        SpriteShader("tint", wgsl=TINT).wgsl_source(), 0, False
    )
    frame.gpu.set_material(material, b"", None)
    frame.gpu.resize(32, 32)
    frame.gpu.resize(16, 16)
    _fill(frame, BLUE)

    assert _pixel(frame, 2, 2) == BLUE


def test_clearing_a_buffer_leaves_the_viewport_alone(frame: GpuFrame) -> None:
    buffer = WgpuDevice(frame).create_target("b", 16, 16, samples=0, dtype="f1")
    frame.gpu.set_scissor(0, 0, 8, 16)
    buffer.clear(Color(*RED))
    _fill(frame, GREEN)

    assert _pixel(frame, 12, 8)[:3] != GREEN[:3]
    assert _pixel(frame, 2, 2, buffer.target) == RED  # type: ignore[attr-defined]


# -- leaks -----------------------------------------------------------------


def test_a_device_frees_its_effects_and_compiles_them_again(frame: GpuFrame) -> None:
    device = WgpuDevice(frame)
    source = device.create_target("source", 16, 16, samples=0, dtype="f1")
    before = frame.gpu.effect_count
    device.run(BLIT, {"u_texture": source}, {}, None)
    assert frame.gpu.effect_count == before + 1

    device.release()
    frame.gpu.end_frame()
    frame.after_frame()
    assert frame.gpu.effect_count == before

    device.run(BLIT, {"u_texture": source}, {}, None)
    assert frame.gpu.effect_count == before + 1


def test_an_effect_goes_with_its_shader(frame: GpuFrame) -> None:
    device = WgpuDevice(frame)
    source = device.create_target("source", 16, 16, samples=0, dtype="f1")
    for _ in range(3):
        shader = FullscreenShader("one", inputs=BLIT.inputs, wgsl=BLIT.wgsl)
        device.run(shader, {"u_texture": source}, {}, None)
        del shader
        gc.collect()
        frame.gpu.end_frame()
        frame.after_frame()

    assert frame.gpu.effect_count == 0


def test_a_material_can_be_freed(frame: GpuFrame) -> None:
    source = SpriteShader("tint", wgsl=TINT).wgsl_source()
    material = frame.gpu.create_material(source, 0, False)
    assert frame.gpu.material_count == 1
    frame.gpu.destroy_material(material)
    frame.gpu.destroy_material(material)

    assert frame.gpu.material_count == 0


def test_a_buffer_nobody_released_is_freed(frame: GpuFrame) -> None:
    before = frame.gpu.target_count
    buffer = WgpuDevice(frame).create_target("b", 16, 16, samples=0, dtype="f1")
    assert frame.gpu.target_count == before + 1
    del buffer
    gc.collect()
    frame.after_frame()

    assert frame.gpu.target_count == before


def test_fonts_are_let_go_as_more_are_asked_for(frame: GpuFrame) -> None:
    first = frame.font(1)
    for size in range(2, FONT_CACHE_LIMIT + 10):
        frame.font(size)

    assert len(frame._fonts) == FONT_CACHE_LIMIT
    assert frame.font(1) is not first


def test_a_frame_that_drew_an_image_is_freed_without_the_collector() -> None:
    device_class = native.require_extension("this test").NativeGpu
    image = ImageTexture("white", WHITE, 1, 1)
    gc.collect()
    gc.disable()
    try:
        try:
            frame = GpuFrame(8, 8)
        except RuntimeError as error:
            pytest.skip(f"no graphics adapter for wgpu: {error}")
        before = device_class.live_devices()
        frame.image(image)
        del frame
        assert device_class.live_devices() == before - 1
    finally:
        gc.enable()


class _Owner:
    """Something with an identity and nothing else."""


def test_a_value_is_dropped_with_its_owner_and_only_then() -> None:
    dropped: list[str] = []
    cache: OwnedCache[str] = OwnedCache(dropped.append)
    one, other = _Owner(), _Owner()
    assert cache.get(one, lambda: "one") == "one"
    assert cache.get(one, lambda: "again") == "one"
    assert cache.get(one, lambda: "smooth", variant=True) == "smooth"
    cache.get(other, lambda: "other")

    del one
    gc.collect()
    assert sorted(dropped) == ["one", "smooth"]
    assert len(cache) == 1

    cache.clear()
    assert dropped[-1] == "other"


def test_an_id_used_again_does_not_evict_its_new_owner() -> None:
    dropped: list[str] = []
    cache: OwnedCache[str] = OwnedCache(dropped.append)
    old, new = _Owner(), _Owner()
    cache.get(old, lambda: "old")
    # What an id reused before the old entry was forgotten leaves behind.
    ((key, entry),) = cache._entries.items()
    cache._entries = {(id(new), None): entry}

    assert cache.get(new, lambda: "new") == "new"
    assert dropped == ["old"]
    del old, entry, key
    gc.collect()
    assert cache.get(new, lambda: "newer") == "new"


# -- the window ------------------------------------------------------------


def test_the_command_key_is_a_modifier() -> None:
    event: Any = translate(("key_down", keys.C, keys.MOD_GUI | keys.MOD_SHIFT))

    assert event.modifiers == {keys.MOD_GUI, keys.MOD_SHIFT}


def test_a_surface_that_will_not_go_does_not_keep_the_window() -> None:
    class Gpu:
        def detach_window(self) -> None:
            raise RuntimeError("the graphics device was lost")

    class Frame:
        gpu = Gpu()

    class Native:
        closed = False

        def close(self) -> None:
            self.closed = True

    before = signal.getsignal(signal.SIGTERM)
    window, held = WgpuWindow(), Native()
    window.frame, window._window = Frame(), held  # type: ignore[assignment]
    restored: Callable[..., None] = lambda *_: None  # noqa: E731
    window._previous_sigterm = restored
    try:
        with pytest.raises(RuntimeError, match="lost"):
            window.close()
        assert held.closed
        assert signal.getsignal(signal.SIGTERM) is restored
        assert window.frame is None and not window.has_window
        window.close()
    finally:
        signal.signal(signal.SIGTERM, before)


def test_a_window_that_cannot_be_drawn_to_says_it_stays_blank(
    frame: GpuFrame, caplog: pytest.LogCaptureFixture
) -> None:
    GpuFrame(8, 8, ("no such system", 1, 1))

    assert "blank" in caplog.text
    assert "copying" not in caplog.text
