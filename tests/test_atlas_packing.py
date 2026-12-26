"""The atlas packers place every rectangle on a page, overlapping none."""

from __future__ import annotations

import json
import random
from pathlib import Path

import pytest
from click.testing import CliRunner
from PIL import Image

from pyguara.cli.atlas_generator import AtlasGenerator, SpriteDetails, atlas
from pyguara.cli.packing import (
    PACKERS,
    Packer,
    shelf_pack,
    skyline_pack,
    skyline_pack_turning,
)
from pyguara.common.types import Vector2
from pyguara.graphics.backends.wgpu.textures import ImageTexture
from pyguara.resources.exceptions import InvalidMetadataError
from pyguara.resources.loaders.atlas_loader import AtlasLoader


def _mixed(seed: int, count: int) -> list[tuple[int, int]]:
    rng = random.Random(seed)
    return [(rng.randint(4, 100), rng.randint(4, 100)) for _ in range(count)]


def _check(sizes: list[tuple[int, int]], placements: list, page: int) -> None:
    assert len(placements) == len(sizes)
    rects: dict[int, list[tuple[int, int, int, int]]] = {}
    for (width, height), (index, x, y) in zip(sizes, placements, strict=True):
        assert 0 <= x <= page - width
        assert 0 <= y <= page - height
        for ox, oy, ow, oh in rects.get(index, []):
            overlap = x < ox + ow and ox < x + width and y < oy + oh and oy < y + height
            assert not overlap, f"{(x, y, width, height)} overlaps {(ox, oy, ow, oh)}"
        rects.setdefault(index, []).append((x, y, width, height))
    assert sorted(rects) == list(range(len(rects))), "no page left empty"


@pytest.mark.parametrize("packer", list(PACKERS.values()))
@pytest.mark.parametrize("seed", range(5))
def test_every_rectangle_lands_on_a_page_without_overlap(
    packer: Packer, seed: int
) -> None:
    sizes = sorted(_mixed(seed, 300), key=lambda s: (-s[1], -s[0]))
    _check(sizes, packer(sizes, 256, 256), 256)


@pytest.mark.parametrize("packer", list(PACKERS.values()))
def test_a_rectangle_the_size_of_the_page_fills_one(packer: Packer) -> None:
    assert packer([(64, 64), (64, 64)], 64, 64) == [(0, 0, 0), (1, 0, 0)]


def test_skyline_refuses_a_rectangle_larger_than_a_page() -> None:
    with pytest.raises(ValueError, match="cannot fit"):
        skyline_pack([(65, 10)], 64, 64)


def test_skyline_fills_a_gap_shelves_leave() -> None:
    # A tall sprite then short ones: a shelf as tall as the first wastes the
    # space above the short ones; the skyline stacks them in it.
    sizes = [(32, 64), (32, 32), (32, 32), (32, 32), (32, 32)]
    assert max(p for p, _, _ in shelf_pack(sizes, 96, 64)) == 1
    assert max(p for p, _, _ in skyline_pack(sizes, 96, 64)) == 0


def test_skyline_needs_no_more_pages_than_shelves_on_mixed_sizes() -> None:
    for seed in range(5):
        sizes = sorted(_mixed(seed, 400), key=lambda s: (-s[1], -s[0]))
        shelf = max(p for p, _, _ in shelf_pack(sizes, 256, 256))
        skyline = max(p for p, _, _ in skyline_pack(sizes, 256, 256))
        assert skyline <= shelf


@pytest.mark.parametrize("packer", list(PACKERS))
def test_the_generator_packs_with_either(packer: str) -> None:
    images = [
        (f"s{i}", Image.new("RGBA", size, (255, 0, 0, 255)))
        for i, size in enumerate(_mixed(1, 60))
    ]
    pages, metadata = AtlasGenerator(256, padding=1, packer=packer).pack_pages(images)
    for name, image in images:
        region = metadata["regions"][name]
        page = pages[region["page"]]
        box = (
            region["x"],
            region["y"],
            region["x"] + region["width"],
            region["y"] + region["height"],
        )
        assert page.crop(box).tobytes() == image.tobytes(), name


def test_an_unknown_packer_is_refused() -> None:
    with pytest.raises(ValueError, match="packer must be one of"):
        AtlasGenerator(packer="maxrects")


def _longest_first(sizes: list[tuple[int, int]]) -> list[tuple[int, int]]:
    return sorted(sizes, key=lambda s: (-max(s), -min(s)))


@pytest.mark.parametrize("seed", range(5))
def test_turned_rectangles_land_on_a_page_without_overlap(seed: int) -> None:
    sizes = _longest_first(_mixed(seed, 300))
    placed = skyline_pack_turning(sizes, [True] * 300, 256, 256)
    lying = [
        (h, w) if turned else (w, h)
        for (w, h), (_, turned) in zip(sizes, placed, strict=True)
    ]
    _check(lying, [placement for placement, _ in placed], 256)
    assert 30 < sum(turned for _, turned in placed) < 270


def test_only_what_may_turn_does() -> None:
    placed = skyline_pack_turning([(10, 60), (10, 60)], [False, True], 90, 64)
    assert placed == [((0, 0, 0), False), ((0, 10, 0), True)]
    assert skyline_pack_turning([(10, 60)], [True], 64, 32) == [((0, 0, 0), True)]
    with pytest.raises(ValueError, match="cannot fit"):
        skyline_pack_turning([(10, 60)], [False], 64, 32)


def test_turning_needs_fewer_pages() -> None:
    sizes = _mixed(3, 900)
    upright = skyline_pack(sorted(sizes, key=lambda s: (-s[1], -s[0])), 256, 256)
    turning = skyline_pack_turning(_longest_first(sizes), [True] * 900, 256, 256)
    assert max(p[0] for p, _ in turning) < max(p for p, _, _ in upright)


def _noise(size: tuple[int, int], seed: int) -> Image.Image:
    return Image.frombytes(
        "RGBA", size, random.Random(seed).randbytes(4 * size[0] * size[1])
    )


def test_a_turned_sprite_is_on_its_page_a_quarter_clockwise() -> None:
    images = [(f"s{i}", _noise(size, i)) for i, size in enumerate(_mixed(1, 60))]
    generator = AtlasGenerator(256, padding=2, extrude=1, rotate=True)
    details = {"s0": SpriteDetails(nine_slice=(1, 1, 1, 1))}
    pages, metadata = generator.pack_pages(images, details)
    regions = metadata["regions"]
    assert "rotated" not in regions["s0"], "a nine-slice stays the right way up"
    turned = [name for name, region in regions.items() if region.get("rotated")]
    assert 5 < len(turned) < 55
    for name, image in images:
        region = regions[name]
        x, y, width, height = (region[k] for k in ("x", "y", "width", "height"))
        page = pages[region["page"]]
        found = page.crop((x, y, x + width, y + height))
        if name in turned:
            # The source's top row is the right column, read downwards.
            assert found.getpixel((width - 1, 0)) == image.getpixel((0, 0))
            assert page.getpixel((x + width, y)) == image.getpixel((0, 0)), "extruded"
            found = found.transpose(Image.Transpose.ROTATE_90)
        assert found.tobytes() == image.tobytes(), name
        assert tuple(region["original_size"]) == image.size


def test_a_sprite_that_fits_only_on_its_side_is_packed() -> None:
    images = [("spear", _noise((6, 60), 1))]
    with pytest.raises(ValueError, match="too small"):
        AtlasGenerator(64, atlas_height=32).pack_pages(images)
    _, metadata = AtlasGenerator(64, atlas_height=32, rotate=True).pack_pages(images)
    assert metadata["regions"]["spear"]["rotated"] is True


def test_shelves_do_not_rotate() -> None:
    with pytest.raises(ValueError, match="only the skyline"):
        AtlasGenerator(packer="shelf", rotate=True)


def test_the_command_writes_rotated_regions_and_the_loader_reads_them(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "sprites"
    folder.mkdir()
    for index, size in enumerate(_mixed(4, 20)):
        _noise(size, index).save(folder / f"s{index}.png")
    page, regions = tmp_path / "a.png", tmp_path / "a.json"
    args = ["-i", str(folder), "-o", str(page), "-m", str(regions), "--rotate"]
    result = CliRunner().invoke(atlas, args)
    assert result.exit_code == 0, result.output
    sheet = Image.open(page)
    loaded = AtlasLoader(lambda path: ImageTexture(path, bytes(4), 1, 1)).load(
        str(page), str(regions)
    )
    assert any(region.rotated for region in loaded.regions.values())
    for index, size in enumerate(_mixed(4, 20)):
        region = loaded.regions[f"s{index}"]
        assert region.size == size
        assert not region.trimmed
        assert region.center_offset == Vector2(0, 0)
        assert region.rect.right <= sheet.width


@pytest.mark.parametrize(
    ("fields", "match"),
    [
        ({"rotated": 1}, "true or false"),
        ({"rotated": True, "nine_slice": [1, 1, 1, 1]}, "cannot be rotated"),
    ],
)
def test_the_loader_refuses_a_rotation_that_cannot_be(
    tmp_path: Path, fields: dict[str, object], match: str
) -> None:
    region = {"x": 0, "y": 0, "width": 4, "height": 8, "original_size": [8, 4]}
    path = tmp_path / "a.json"
    path.write_text(json.dumps({"regions": {"a": {**region, **fields}}}))
    with pytest.raises(InvalidMetadataError, match=match):
        AtlasLoader(lambda _: ImageTexture("a", bytes(4), 1, 1)).load(
            "a.png", str(path)
        )
