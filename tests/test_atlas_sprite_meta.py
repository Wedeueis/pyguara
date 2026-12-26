"""Pivots, nine-slices and spritesheet frames go from `.meta` sidecars to the atlas."""

from __future__ import annotations

import json
from pathlib import Path

import pygame
import pytest
from click.testing import CliRunner
from PIL import Image

from pyguara.cli.atlas_generator import AtlasGenerator, atlas
from pyguara.graphics.ninepatch import NinePatchMetrics
from pyguara.resources.atlas import Atlas
from pyguara.resources.exceptions import InvalidMetadataError
from pyguara.resources.manager import ResourceManager


@pytest.fixture(scope="module", autouse=True)
def _display():
    pygame.init()
    pygame.display.set_mode((1, 1))
    yield
    pygame.quit()


def _image(path: Path, size: tuple[int, int], border: int = 0) -> None:
    """An opaque block, inside a transparent border `border` pixels wide."""
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGBA", size, (0, 0, 0, 0))
    for x in range(border, size[0] - border):
        for y in range(border, size[1] - border):
            image.putpixel((x, y), (x * 9 % 256, y * 5 % 256, 90, 255))
    image.save(path)


def _sidecar(path: Path, **fields: object) -> None:
    path.with_name(path.name + ".meta").write_text(json.dumps(fields))


def _build(root: Path, *extra: str) -> tuple[dict, Path, Path]:
    out, meta = root.parent / "out" / "atlas.png", root.parent / "out" / "atlas.json"
    args = ["-i", str(root), "-o", str(out), "-m", str(meta), "-s", "256", *extra]
    result = CliRunner().invoke(atlas, args)
    assert result.exit_code == 0, result.output
    return json.loads(meta.read_text()), out, meta


def _load(out: Path, meta: Path) -> Atlas:
    from pyguara.graphics.backends.pygame.loaders import PygameImageLoader

    manager = ResourceManager()
    manager.register_loader(PygameImageLoader())
    return manager.load_atlas(str(out), str(meta))


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return tmp_path / "sprites"


def test_a_pivot_and_nine_slice_reach_the_region(root: Path) -> None:
    _image(root / "hero.png", (16, 24))
    _sidecar(root / "hero.png", pivot=[8, 22])
    _image(root / "ui" / "panel.png", (32, 32))
    _sidecar(root / "ui" / "panel.png", nine_slice=[4, 6, 4, 6], filter="linear")
    _image(root / "plain.png", (8, 8))

    metadata, out, meta = _build(root)
    assert metadata["regions"]["hero"]["pivot"] == [8.0, 22.0]
    assert metadata["regions"]["ui/panel"]["nine_slice"] == [4, 6, 4, 6]
    assert "pivot" not in metadata["regions"]["plain"]
    assert "sequences" not in metadata

    loaded = _load(out, meta)
    assert loaded.regions["hero"].pivot == (8.0, 22.0)
    assert loaded.regions["ui/panel"].nine_patch == NinePatchMetrics(4, 4, 6, 6)
    assert loaded.regions["plain"].pivot is None
    assert loaded.regions["plain"].nine_patch is None


def test_a_nine_slice_sprite_is_not_trimmed(root: Path) -> None:
    _image(root / "panel.png", (32, 32), border=3)
    _sidecar(root / "panel.png", nine_slice=[8, 8, 8, 8])
    _image(root / "gem.png", (32, 32), border=3)

    regions = _build(root, "--trim")[0]["regions"]
    assert (regions["panel"]["width"], regions["panel"]["offset"]) == (32, [0, 0])
    assert (regions["gem"]["width"], regions["gem"]["offset"]) == (26, [3, 3])


def test_a_spritesheet_becomes_frames_and_a_sequence(root: Path) -> None:
    sheet = Image.new("RGBA", (2 * 10 + 1 * 2 + 2, 2 * 12 + 2 + 2), (0, 0, 0, 0))
    for index in range(4):
        col, row = index % 2, index // 2
        left, top = 1 + col * 12, 1 + row * 14
        sheet.paste(Image.new("RGBA", (10, 12), (40 * index, 0, 0, 255)), (left, top))
    path = root / "goblin" / "walk.png"
    path.parent.mkdir(parents=True)
    sheet.save(path)
    _sidecar(
        path,
        type="spritesheet",
        frame_width=10,
        frame_height=12,
        margin=1,
        spacing=2,
        frame_count=3,
        pivot=[5, 11],
    )

    metadata, out, meta = _build(root)
    names = ["goblin/walk/0", "goblin/walk/1", "goblin/walk/2"]
    assert metadata["sequences"] == {"goblin/walk": names}
    assert sorted(metadata["regions"]) == names
    assert all(metadata["regions"][n]["pivot"] == [5.0, 11.0] for n in names)

    pages = [Image.open(out)]
    for index, name in enumerate(names):
        region = metadata["regions"][name]
        box = (region["x"], region["y"], region["x"] + 10, region["y"] + 12)
        assert pages[0].crop(box).getpixel((0, 0)) == (40 * index, 0, 0, 255)

    loaded = _load(out, meta)
    assert [r.name for r in loaded.frames("goblin/walk")] == names
    with pytest.raises(KeyError, match="no frame sequence"):
        loaded.frames("goblin/run")


@pytest.mark.parametrize(
    ("sidecar", "match"),
    [
        ("{not json", "not valid JSON"),
        (json.dumps({"pviot": [1, 2]}), "unknown field"),
        (json.dumps({"type": "audio"}), "type must be one of"),
        (json.dumps({"pivot": [1]}), "pivot must be"),
        (json.dumps({"pivot": [1, float("nan")]}), "pivot must be"),
        (json.dumps({"nine_slice": [1, 2, 3]}), "nine_slice must be"),
        (json.dumps({"nine_slice": [10, 0, 10, 0]}), "does not fit"),
        (json.dumps({"type": "spritesheet", "frame_width": 0}), "above 0"),
        (json.dumps({"type": "spritesheet", "frame_width": 99}), "no 99x32 frame"),
        (
            json.dumps(
                {
                    "type": "spritesheet",
                    "frame_width": 8,
                    "frame_height": 8,
                    "frame_count": 5,
                }
            ),
            "more than the 4 frames",
        ),
    ],
)
def test_a_bad_sidecar_is_refused_naming_the_file(
    root: Path, sidecar: str, match: str
) -> None:
    _image(root / "hero.png", (16, 16))
    (root / "hero.png.meta").write_text(sidecar)
    with pytest.raises(ValueError, match=match) as raised:
        AtlasGenerator().load_sprites(root)
    assert "hero.png" in str(raised.value)


def test_load_images_still_returns_name_image_pairs(root: Path) -> None:
    _image(root / "hero.png", (16, 16))
    _sidecar(root / "hero.png", pivot=[8, 8])
    assert [name for name, _ in AtlasGenerator().load_images(root)] == ["hero"]


@pytest.mark.parametrize(
    ("change", "match"),
    [
        ({"pivot": [1, "x"]}, "invalid data"),
        ({"nine_slice": [1, 2, 3, -1]}, "invalid data"),
    ],
)
def test_the_loader_refuses_bad_region_details(
    root: Path, change: dict, match: str
) -> None:
    _image(root / "hero.png", (16, 16))
    metadata, out, meta = _build(root)
    metadata["regions"]["hero"].update(change)
    meta.write_text(json.dumps(metadata))
    with pytest.raises(InvalidMetadataError, match=match):
        _load(out, meta)


def test_the_loader_refuses_a_sequence_naming_a_missing_region(root: Path) -> None:
    _image(root / "hero.png", (16, 16))
    metadata, out, meta = _build(root)
    metadata["sequences"] = {"hero_walk": ["hero", "hero/9"]}
    meta.write_text(json.dumps(metadata))
    with pytest.raises(InvalidMetadataError, match="hero/9"):
        _load(out, meta)
