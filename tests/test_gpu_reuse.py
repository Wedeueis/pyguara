"""What the wgpu frame keeps from one frame to the next, and shares within one."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np
import pytest

from pyguara.common.types import Color, Rect, Vector2
from pyguara.graphics.backends.wgpu.frame import GpuFrame
from pyguara.graphics.backends.wgpu.ui_renderer import WgpuUIRenderer
from pyguara.graphics.pipeline.device import (
    Attribute,
    FullscreenShader,
    InstancedShader,
    Pixels,
    SpriteShader,
    Uniform,
    WgpuDevice,
)

WHITE = Color(255, 255, 255)
WIDTH, HEIGHT = 256, 64
Make = Callable[[int, int], Any]


@pytest.fixture
def frame(wgpu_frame: Make) -> GpuFrame:
    made: GpuFrame = wgpu_frame(WIDTH, HEIGHT)
    made.gpu.clear(0, 0, 0, 255)
    return made


def _shot(frame: GpuFrame) -> np.ndarray:
    gpu = frame.gpu
    gpu.end_frame()
    frame.after_frame()
    shot = np.frombuffer(bytes(gpu.read_pixels()), np.uint8)
    return shot.reshape(gpu.height, gpu.width, 4)[..., :3].astype(int)


# -- text ------------------------------------------------------------------


@pytest.mark.parametrize("text", ["Hello, world", "AVATAR To.", "fjord Ágil Ç|_"])
@pytest.mark.parametrize("italic", [False, True])
def test_a_string_is_drawn_as_its_font_renders_it(
    frame: GpuFrame, text: str, italic: bool
) -> None:
    pixels, width, height = frame.font(24, italic=italic).render(text)
    coverage = np.frombuffer(pixels, np.uint8).reshape(height, width, 4)[..., 3]

    frame.text(text, 7, 5, WHITE, 24, italic=italic)
    shot = _shot(frame)

    drawn = shot[5 : 5 + height, 7 : 7 + width]
    more = drawn[..., 0] - coverage
    # Where two glyphs share the pixel of an edge, both show: a little lighter
    # than `render`, which keeps the stronger.
    assert more.min() >= -1 and more.max() < 48
    assert (more > 1).mean() < 0.01
    drawn[:] = 0
    assert shot.max() == 0


def test_text_that_changes_every_frame_makes_no_textures(frame: GpuFrame) -> None:
    frame.text("0123456789", 0, 0, WHITE, 20)
    _shot(frame)
    held = frame.gpu.texture_count

    for tick in range(50):
        frame.text(str(tick * 7919), 0, 0, WHITE, 20)
        _shot(frame)

    assert frame.gpu.texture_count == held


def test_shapes_and_text_in_turn_are_one_draw(frame: GpuFrame) -> None:
    ui = WgpuUIRenderer(frame)
    for row in range(3):
        ui.draw_rect(Rect(0, row * 20, 60, 18), Color(0, 0, 90))
        ui.draw_text("Row", Vector2(2, row * 20), WHITE, 16)
        ui.draw_circle(Vector2(100, row * 20 + 9), 6, Color(200, 0, 0))
        ui.draw_line(Vector2(120, row * 20), Vector2(150, row * 20 + 15), WHITE, 2)

    assert frame.gpu.pending_runs == 1
    shot = _shot(frame)
    for row in range(3):
        assert tuple(shot[row * 20 + 9, 55]) == (0, 0, 90)
        assert tuple(shot[row * 20 + 9, 100]) == (200, 0, 0)
        assert shot[row * 20 : row * 20 + 16, 120:151, 0].sum() > 20 * 255
        assert shot[row * 20 : row * 20 + 18, 2:40, 0].max() == 255


def test_a_glyph_larger_than_a_page_is_drawn(wgpu_frame: Make) -> None:
    frame = wgpu_frame(1400, 1600)
    frame.gpu.clear(0, 0, 0, 255)
    frame.text("M", 0, 0, WHITE, 1600)
    assert (_shot(frame) == 255).mean() > 0.2


def test_more_glyphs_than_pages_are_kept_for_still_draw(frame: GpuFrame) -> None:
    for _ in range(3):
        for index in range(12):
            frame.text(chr(ord("A") + index), 0, 0, Color(0, 0, 0, 0), 20)
            frame.text(chr(ord("A") + index), 0, -400, WHITE, 900)
        frame.text("after", 0, 0, WHITE, 20)
        assert _shot(frame).max() == 255
        assert frame.gpu.texture_count < 20


# -- textures --------------------------------------------------------------


def test_a_page_of_glyphs_is_no_texture_to_write_to(frame: GpuFrame) -> None:
    page = frame.gpu.create_texture(4, 4) + 1
    frame.text("a", 0, 0, WHITE, 20)
    with pytest.raises(KeyError):
        frame.gpu.update_texture(page, 1, 1, bytes(4))


def test_shapes_outlive_a_texture_freed_from_their_run(frame: GpuFrame) -> None:
    texture = frame.gpu.create_texture(8, 8, b"\xff\x00\x00\xff" * 64)
    frame.gpu.rect(0, 0, 8, 8, 0, 255, 0, 255)
    frame.gpu.quad(texture, 20, 4, 4, 4, 0, 0, 8, 8, 0, 255, 255, 255, 255)
    frame.gpu.rect(32, 0, 8, 8, 0, 0, 255, 255)
    assert frame.gpu.pending_runs == 1

    frame.gpu.destroy_texture(texture)

    shot = _shot(frame)
    assert [tuple(shot[4, x]) for x in (4, 20, 36)] == [
        (0, 255, 0),
        (0, 0, 0),
        (0, 0, 255),
    ]


def test_part_of_a_texture_is_written(frame: GpuFrame) -> None:
    gpu = frame.gpu
    texture = gpu.create_texture(4, 4)
    gpu.write_texture(texture, 2, 1, 2, 1, b"\xff\xff\xff\xff" * 2)
    gpu.quad(texture, 2, 2, 2, 2, 0, 0, 4, 4, 0, 255, 255, 255, 255)
    shot = _shot(frame)[:4, :4, 0]
    assert shot.tolist() == [[0] * 4, [0, 0, 255, 255], [0] * 4, [0] * 4]

    with pytest.raises(ValueError, match="not inside a 4x4"):
        gpu.write_texture(texture, 3, 0, 2, 1, bytes(8))
    with pytest.raises(ValueError, match="is 8 bytes, got 4"):
        gpu.write_texture(texture, 0, 0, 2, 1, bytes(4))
    with pytest.raises(KeyError):
        gpu.write_texture(0, 0, 0, 1, 1, bytes(4))


ROWS = InstancedShader(
    "rows",
    attributes=(Attribute("left"),),
    images=("row",),
    wgsl="""
struct Varying { @builtin(position) position: vec4<f32> };
@vertex
fn vertex(@builtin(vertex_index) index: u32, instance: Instance) -> Varying {
    let corner = quad_corner(index) + vec2<f32>(0.5, 0.5);
    var out: Varying;
    out.position = vec4<f32>(instance.left + corner.x, corner.y * 2.0 - 1.0, 0.0, 1.0);
    return out;
}
@fragment
fn fragment(in: Varying) -> @location(0) vec4<f32> {
    return textureLoad(row, vec2<i32>(0, 0), 0);
}
""",
)


def test_two_draws_in_a_frame_keep_their_own_image(frame: GpuFrame) -> None:
    device = WgpuDevice(frame)
    target = device.create_target("both", WIDTH, HEIGHT, samples=0, dtype="f1")
    colors = [b"\xff\x00\x00\xff", b"\x00\xff\x00\xff"]
    counts = []
    for _ in range(3):
        for left, color in zip((-1.0, 0.0), colors, strict=True):
            row = np.array([left], "<f4").tobytes()
            images = {"row": Pixels(1, 3, color * 3)}
            device.draw_instanced(ROWS, row, 1, {}, target, images=images)
        frame.gpu.end_frame()
        frame.after_frame()
        counts.append(frame.gpu.texture_count)

    shot = np.frombuffer(target.read_rgba(), np.uint8).reshape(HEIGHT, WIDTH, 4)
    assert bytes(shot[5, 5]) == colors[0]
    assert bytes(shot[5, WIDTH - 5]) == colors[1]
    assert counts[0] == counts[2], "a texture is made every frame"

    for _ in range(2):
        frame.gpu.end_frame()
        frame.after_frame()
    assert frame.gpu.texture_count == counts[0] - 2


# -- uniforms and bind groups ----------------------------------------------

SOLID = SpriteShader(
    "solid",
    uniforms=(Uniform("green"),),
    wgsl="fn material(sprite: Sprite) -> vec4<f32> "
    "{ return vec4<f32>(0.0, params.green, 0.0, 1.0); }",
)


def test_each_use_of_a_material_keeps_its_uniforms(frame: GpuFrame) -> None:
    gpu = frame.gpu
    material = gpu.create_material(SOLID.wgsl_source(), SOLID.uniform_bytes, False)
    sprite = gpu.create_texture(4, 4, b"\xff" * 64)

    def draw(x: int, green: float) -> None:
        gpu.set_material(material, SOLID.pack({"green": green}))
        gpu.quad(sprite, x + 2, 2, 2, 2, 0, 0, 4, 4, 0, 255, 255, 255, 255)
        gpu.clear_material()

    draw(0, 0.2)
    draw(4, 0.2)
    assert gpu.pending_runs == 1, "nothing changed between the two"
    draw(8, 1.0)
    draw(12, 0.2)
    assert gpu.pending_runs == 3
    assert _shot(frame)[2, [2, 6, 10, 14], 1].tolist() == [51, 51, 255, 51]


def test_two_materials_with_the_same_uniforms_stay_two_materials(
    frame: GpuFrame,
) -> None:
    gpu = frame.gpu
    sprite = gpu.create_texture(4, 4, b"\xff" * 64)
    red, blue = (
        SpriteShader(
            name,
            wgsl="fn material(sprite: Sprite) -> vec4<f32> "
            f"{{ return vec4<f32>({colour}, 1.0); }}",
        )
        for name, colour in (("red", "1.0, 0.0, 0.0"), ("blue", "0.0, 0.0, 1.0"))
    )
    for x, shader in ((0, red), (4, blue)):
        gpu.set_material(gpu.create_material(shader.wgsl_source(), 0, False), b"")
        gpu.quad(sprite, x + 2, 2, 2, 2, 0, 0, 4, 4, 0, 255, 255, 255, 255)
    gpu.clear_material()

    assert _shot(frame)[2, [2, 6]].tolist() == [[255, 0, 0], [0, 0, 255]]


FILL = FullscreenShader(
    "fill",
    inputs=("before",),
    uniforms=(Uniform("amount"),),
    wgsl="@fragment fn fragment(in: Varying) -> @location(0) vec4<f32> "
    "{ return textureSample(before, input_sampler, in.uv) + params.amount; }",
)


def test_passes_share_a_buffer_and_keep_their_bind_groups(frame: GpuFrame) -> None:
    """More uniforms than the buffer first holds, and the groups follow it."""
    device = WgpuDevice(frame)
    one, other = (
        device.create_target(name, 8, 8, samples=0, dtype="f2") for name in "ab"
    )

    def chain(passes: int) -> float:
        device.clear(one, (0, 0, 0, 1))
        held = [one, other]
        for index in range(passes):
            read, write = held[index % 2], held[(index + 1) % 2]
            device.run(FILL, {"before": read}, {"amount": index % 5}, write)
        frame.gpu.end_frame()
        raw = frame.gpu.read_pixels(held[passes % 2].target)
        return float(np.frombuffer(raw, "<f2")[0])

    assert chain(4) == 6.0
    kept = frame.gpu.bind_group_count
    assert chain(4) == 6.0
    assert frame.gpu.bind_group_count == kept
    assert chain(100) == 200.0
    assert chain(4) == 6.0
    assert frame.gpu.bind_group_count == kept

    other.resize(16, 16)
    assert frame.gpu.bind_group_count < kept, "a freed target is still held"
    assert chain(4) == 6.0


def test_two_polygons_in_a_frame_are_where_each_was_drawn(frame: GpuFrame) -> None:
    ui = WgpuUIRenderer(frame)
    ui.draw_polygon([(0, 0), (20, 0), (20, 20), (0, 20)], Color(255, 0, 0))
    ui.draw_polygon([(100, 30), (140, 30), (120, 60)], Color(0, 255, 0))

    shot = _shot(frame)

    assert tuple(shot[10, 10]) == (255, 0, 0)
    assert tuple(shot[35, 120]) == (0, 255, 0)
    assert tuple(shot[10, 60]) == (0, 0, 0)
