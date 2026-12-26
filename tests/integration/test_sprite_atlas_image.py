"""A `Sprite` showing an image of an atlas is drawn as the image alone would be.

Every picture is drawn twice through `RenderSystem`, once from the packed page
and once from the unpacked file, and the two frames are compared.
"""

from __future__ import annotations

import os
from functools import cache
from pathlib import Path
from typing import Any

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import numpy as np
import pygame
import pytest
from PIL import Image

from pyguara.application.bootstrap import create_headless_application
from pyguara.cli.atlas_generator import AtlasGenerator
from pyguara.common.components import Transform
from pyguara.common.types import Color, Rect, Vector2
from pyguara.ecs.manager import EntityManager
from pyguara.graphics.backends.pygame.pygame_renderer import PygameBackend
from pyguara.graphics.backends.pygame.types import PygameTexture
from pyguara.graphics.backends.pygame.ui_renderer import PygameUIRenderer
from pyguara.graphics.components.animation import (
    AnimationClip,
    Animator,
    add_clip,
    advance_animator,
    play_clip,
)
from pyguara.graphics.components.camera import Camera2D
from pyguara.graphics.components.sprite import Sprite
from pyguara.graphics.pipeline.render_system import RenderSystem
from pyguara.graphics.types import RenderBatch
from pyguara.resources.atlas import Atlas, AtlasRegion, AtlasTexture
from pyguara.resources.manager import ResourceManager
from pyguara.scene.serializer import SceneSerializer

pytestmark = pytest.mark.integration

SIZE = 96
IMAGE = (20, 14)
KEPT = (3, 2, 14, 9)
"""The opaque part of the source image: left, top, right, bottom."""


def _source() -> pygame.Surface:
    """An image with a transparent border, wider on two sides, and no symmetry."""
    surface = pygame.Surface(IMAGE, pygame.SRCALPHA)
    left, top, right, bottom = KEPT
    surface.fill((40, 90, 250, 255), (left, top, right - left, bottom - top))
    surface.fill((250, 60, 40, 255), (left, top, 3, 2))
    surface.fill((60, 240, 90, 255), (right - 2, top, 2, bottom - top))
    return surface


@pytest.fixture(scope="module")
def images() -> dict[str, Any]:
    """The source image alone, and on a page: whole, trimmed, and both on their side."""
    pygame.init()
    if pygame.display.get_surface() is None:
        pygame.display.set_mode((64, 64))
    source = _source()
    page = pygame.Surface((64, 96), pygame.SRCALPHA)
    page.fill((255, 0, 255, 255))
    left, top, right, bottom = KEPT
    kept = (right - left, bottom - top)
    page.fill((0, 0, 0, 0), (5, 7, *IMAGE))
    page.blit(source, (5, 7))
    page.fill((0, 0, 0, 0), (40, 30, *kept))
    page.blit(source, (40, 30), (left, top, *kept))
    whole = AtlasRegion("whole", Rect(5, 7, *IMAGE), IMAGE)
    trimmed = AtlasRegion("trimmed", Rect(40, 30, *kept), IMAGE, (left, top))
    # A quarter clockwise, which pygame counts as negative.
    side = pygame.transform.rotate(source, -90)
    page.fill((0, 0, 0, 0), (5, 66, *side.get_size()))
    page.blit(side, (5, 66))
    kept_side = pygame.transform.rotate(source.subsurface((left, top, *kept)), -90)
    page.fill((0, 0, 0, 0), (40, 70, *kept_side.get_size()))
    page.blit(kept_side, (40, 70))
    regions = {
        "whole": whole,
        "trimmed": trimmed,
        "turned": AtlasRegion(
            "turned", Rect(5, 66, IMAGE[1], IMAGE[0]), IMAGE, rotated=True
        ),
        "trimmed, turned": AtlasRegion(
            "trimmed, turned",
            Rect(40, 70, kept[1], kept[0]),
            IMAGE,
            (left, top),
            rotated=True,
        ),
    }
    atlas = Atlas(PygameTexture("page", page), regions, path="a.json")
    return {
        "alone": PygameTexture("alone", source),
        **{name: atlas.image(name) for name in regions},
    }


def _pygame_frame(sprites: list[Sprite], camera: Camera2D) -> bytes:
    screen = pygame.Surface((SIZE, SIZE))
    system = RenderSystem(PygameBackend(screen))
    for sprite in sprites:
        system.submit(sprite)
    system.flush(camera)
    return pygame.image.tobytes(screen, "RGBA")


@cache
def _gpu_frame() -> Any:
    """One GPU frame for every test, since opening a device is slow."""
    from pyguara.graphics.backends import wgpu as backend
    from tests.conftest import REQUIRE_GPU

    try:
        return backend.GpuFrame(SIZE, SIZE)
    except RuntimeError as error:
        if REQUIRE_GPU:
            pytest.fail(f"PYGUARA_REQUIRE_GPU is set and no adapter opened: {error}")
        pytest.skip(f"no graphics adapter for wgpu: {error}")


def _wgpu_frame(sprites: list[Sprite], camera: Camera2D) -> bytes:
    from pyguara.graphics.backends import wgpu as backend

    frame = _gpu_frame()
    frame.gpu.clear(0, 0, 0, 255)
    system = RenderSystem(backend.WgpuRenderer(frame))
    for sprite in sprites:
        system.submit(sprite)
    system.flush(camera)
    frame.gpu.end_frame()
    frame.after_frame()
    pixels: bytes = frame.gpu.read_pixels()
    return pixels


def _camera(zoom: float = 1.0) -> Camera2D:
    camera = Camera2D(SIZE, SIZE)
    camera.position = Vector2(SIZE / 2, SIZE / 2)
    camera.zoom = zoom
    return camera


def _off(one: bytes, other: bytes) -> int:
    """How many pixels differ by more than 2/255 in any channel."""
    a, b = (np.frombuffer(f, np.uint8).reshape(-1, 4).astype(int) for f in (one, other))
    return int((np.abs(a - b).max(axis=1) > 2).sum())


PACKED = ("whole", "trimmed", "turned", "trimmed, turned")

LOOKS: dict[str, dict[str, Any]] = {
    "plain": {},
    "flipped": {"flip_x": True},
    "flipped both ways": {"flip_x": True, "flip_y": True},
    "scaled": {"scale": Vector2(2, 3)},
    "mirrored by its scale": {"scale": Vector2(-2, 1)},
    "by its feet": {"anchor": Vector2(0.5, 1.0), "flip_x": True},
    "quarter turn": {"rotation": 90.0, "scale": Vector2(2, 2)},
    "quarter turn, flipped, by a corner": {
        "rotation": 270.0,
        "flip_x": True,
        "anchor": Vector2(0, 0),
    },
    "tinted": {"color": Color(200, 100, 255, 120)},
}


@pytest.mark.parametrize("image", PACKED)
@pytest.mark.parametrize("draw", [_pygame_frame, _wgpu_frame])
@pytest.mark.parametrize("look", LOOKS)
def test_it_is_drawn_as_the_unpacked_image(
    images: dict[str, Any], look: str, draw: Any, image: str
) -> None:
    fields = {"position": Vector2(48, 44), **LOOKS[look]}
    alone = draw([Sprite(texture=images["alone"], **fields)], _camera())
    packed = draw([Sprite(texture=images[image], **fields)], _camera())
    assert _off(alone, bytes([0, 0, 0, 255]) * (SIZE * SIZE)) > 60
    assert _off(alone, packed) == 0


@pytest.mark.parametrize("image", PACKED)
def test_any_turn_and_zoom_agree_on_the_gpu(images: dict[str, Any], image: str) -> None:
    for turn in (17.0, 133.0, 301.0):
        fields = {
            "position": Vector2(48, 44),
            "rotation": turn,
            "flip_y": True,
            "anchor": Vector2(0.2, 0.9),
        }
        alone = _wgpu_frame([Sprite(texture=images["alone"], **fields)], _camera(1.7))
        packed = _wgpu_frame([Sprite(texture=images[image], **fields)], _camera(1.7))
        # A texel whose edge runs through a pixel's centre may round either way.
        assert _off(alone, packed) <= 4


def test_one_on_its_side_turns_with_the_camera(images: dict[str, Any]) -> None:
    camera = _camera(1.5)
    camera.rotation = 0.6
    fields = {"position": Vector2(50, 40), "scale": Vector2(2, 1), "flip_x": True}
    alone = _wgpu_frame([Sprite(texture=images["alone"], **fields)], camera)
    packed = _wgpu_frame([Sprite(texture=images["trimmed, turned"], **fields)], camera)
    assert _off(alone, packed) <= 4


def test_images_of_one_page_are_one_batch(images: dict[str, Any]) -> None:
    drawn: list[RenderBatch] = []

    class _Backend:
        width = height = SIZE

        def set_viewport(self, viewport: Any) -> None: ...
        def reset_viewport(self) -> None: ...
        def begin_frame(self) -> None: ...
        def end_frame(self) -> None: ...
        def render_batch(self, batch: RenderBatch) -> None:
            drawn.append(batch)

    system = RenderSystem(_Backend())  # type: ignore[arg-type]
    for name in ("whole", "trimmed", "whole"):
        system.submit(Sprite(texture=images[name]))
    system.flush(_camera())
    (batch,) = drawn
    assert batch.texture is images["whole"].sheet
    assert batch.source_rects == [
        images[name].region.rect for name in ("whole", "trimmed", "whole")
    ]


def test_drawing_one_outside_a_sprite_is_an_error(images: dict[str, Any]) -> None:
    from pyguara.graphics.backends.wgpu.frame import _owner

    renderer = PygameUIRenderer(pygame.Surface((8, 8)))
    with pytest.raises(TypeError, match="only a Sprite"):
        renderer.draw_texture(images["whole"], Rect(0, 0, 8, 8))
    with pytest.raises(TypeError, match="only a Sprite"):
        _owner(images["whole"])


def test_a_pivot_becomes_an_anchor() -> None:
    region = AtlasRegion("a", Rect(0, 0, 4, 4), (8, 16), (2, 2), pivot=(2.0, 16.0))
    sheet = PygameTexture("page", pygame.Surface((8, 16)))
    assert AtlasTexture(sheet, region).anchor == Vector2(0.25, 1.0)


@pytest.fixture
def packed(tmp_path: Path) -> tuple[str, str]:
    """A trimmed atlas of a hero and a two-frame walk, as `pyguara atlas` packs it."""
    folder = tmp_path / "sprites"
    folder.mkdir()
    hero = Image.new("RGBA", (16, 16))
    hero.paste((255, 0, 0, 255), (4, 6, 9, 16))
    hero.save(folder / "hero.png")
    walk = Image.new("RGBA", (16, 8), (0, 255, 0, 255))
    walk.save(folder / "walk.png")
    (folder / "walk.png.meta").write_text(
        '{"type": "spritesheet", "frame_width": 8, "frame_height": 8}'
    )
    page, regions = tmp_path / "atlas.png", tmp_path / "atlas.json"
    AtlasGenerator(64, trim=True).generate(folder, page, regions)
    return str(page), str(regions)


def test_an_animation_plays_an_atlas_sequence(packed: tuple[str, str]) -> None:
    app = create_headless_application()
    atlas = app.container.get(ResourceManager).load_atlas(*packed)
    sprite = Sprite(texture=atlas.image("hero"))
    assert sprite.texture.size == (16, 16)
    animator = Animator(sprite)
    add_clip(animator, AnimationClip("walk", atlas.images("walk"), 10.0))
    play_clip(animator, "walk")
    advance_animator(animator, 0.11)
    assert isinstance(sprite.texture, AtlasTexture)
    assert sprite.texture.region.name == "walk/1"
    with pytest.raises(KeyError, match="images"):
        atlas.image("walk")
    app.shutdown()


def test_a_saved_scene_finds_the_image_by_name(packed: tuple[str, str]) -> None:
    app = create_headless_application()
    atlas = app.container.get(ResourceManager).load_atlas(*packed)
    resolve = app.container.get(SceneSerializer)._texture_resolver
    assert resolve is not None
    image = atlas.image("hero")
    found = resolve(image.path)
    assert isinstance(found, AtlasTexture)
    assert (found.sheet, found.region) == (image.sheet, image.region)
    assert resolve(f"{atlas.path}#nobody") is None
    app.shutdown()


@pytest.mark.parametrize("lost", ["{atlas}#hero", "no/such/file.png"])
def test_a_scene_naming_what_is_not_there_drops_only_the_sprite(
    packed: tuple[str, str], lost: str
) -> None:
    app = create_headless_application()
    resolve = app.container.get(SceneSerializer)._texture_resolver
    assert resolve is not None
    assert resolve(lost.format(atlas=packed[1])) is None
    app.shutdown()


def test_an_entity_showing_one_has_the_size_of_the_source(
    images: dict[str, Any],
) -> None:
    entity = EntityManager().create_entity()
    entity.add_component(Transform(position=Vector2(1, 2)))
    entity.add_component(Sprite(texture=images["trimmed"]))
    assert entity.get_component(Sprite).texture.size == IMAGE
