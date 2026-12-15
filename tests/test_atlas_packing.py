"""The atlas packers place every rectangle on a page, overlapping none."""

from __future__ import annotations

import random

import pytest
from PIL import Image

from pyguara.cli.atlas_generator import AtlasGenerator
from pyguara.cli.packing import PACKERS, Packer, shelf_pack, skyline_pack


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
