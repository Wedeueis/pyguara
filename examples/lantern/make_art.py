"""Draw the crypt's tiles, its pictures and its map, and write them as files.

    uv run python -m examples.lantern.make_art

The map is an ordinary Tiled file: open it, edit it, save it. Running this
again puts back the one below.
"""

from __future__ import annotations

import random
from pathlib import Path

from examples.correicao.make_art import CLEAR, Image, Pixel, blank, put, write_png

ASSETS = Path(__file__).resolve().parent / "assets"
SIZE = 32

PLAN = [
    "##############################",
    "#........#.........#.........#",
    "#..@.....#.........#....c....#",
    "#........#....##.............#",
    "#.............##...#.........#",
    "#........#.........#....##...#",
    "###..#####....t....#....##...#",
    "#........#.........#.........#",
    "#....c...###..######.....t...#",
    "#........#.........####..#####",
    "#..t.....#....c....#.........#",
    "#..................#.........#",
    "#........#..#...#..#....#....#",
    "#........#..............#..c.#",
    "#....#...#..#...#..#.........#",
    "#........#.........#....t....#",
    "#..c.....#....t....#.........#",
    "##############################",
]

FLOOR: Pixel = (86, 82, 98, 255)
WALL: Pixel = (150, 134, 128, 255)
MORTAR: Pixel = (104, 92, 92, 255)


def _shade(color: Pixel, by: int) -> Pixel:
    r, g, b, a = color
    return max(0, r + by), max(0, g + by), max(0, b + by), a


def tiles() -> Image:
    """Return the floor and the wall, side by side."""
    speckle = random.Random(4)
    image = blank(SIZE * 2, SIZE)
    for y in range(SIZE):
        for x in range(SIZE):
            grain = speckle.choice((-6, -3, 0, 0, 3))
            joint = x in (0, SIZE - 1) or y in (0, SIZE - 1)
            put(image, x, y, _shade(FLOOR, grain - (14 if joint else 0)))
            shift = SIZE // 2 if (y // 8) % 2 else 0
            brick = y % 8 != 0 and (x + shift) % SIZE != 0
            put(image, SIZE + x, y, _shade(WALL if brick else MORTAR, grain))
    return image


def disc(size: int, inner: Pixel, rim: Pixel) -> Image:
    """Return a filled circle with a rim two pixels wide."""
    image = blank(size, size)
    middle = (size - 1) / 2
    for y in range(size):
        for x in range(size):
            away = ((x - middle) ** 2 + (y - middle) ** 2) ** 0.5
            inside = inner if away < size / 2 - 2 else rim
            put(image, x, y, inside if away < size / 2 else CLEAR)
    return image


def tiled_map() -> str:
    """Return the plan as a Tiled map: a tile layer and an object layer."""
    width, height = len(PLAN[0]), len(PLAN)
    rows = [",".join("2" if c == "#" else "1" for c in row) for row in PLAN]
    kinds = {"@": "start", "t": "torch", "c": "coin"}
    objects = []
    for y, row in enumerate(PLAN):
        for x, mark in enumerate(row):
            if mark in kinds:
                objects.append(
                    f'  <object id="{len(objects) + 1}" type="{kinds[mark]}" '
                    f'x="{x * SIZE + SIZE // 2}" y="{y * SIZE + SIZE // 2}">'
                    f"<point/></object>"
                )
    return "\n".join(
        [
            '<?xml version="1.0" encoding="UTF-8"?>',
            '<map version="1.10" tiledversion="1.10.2" orientation="orthogonal" '
            f'renderorder="right-down" width="{width}" height="{height}" '
            f'tilewidth="{SIZE}" tileheight="{SIZE}" infinite="0" '
            f'nextlayerid="3" nextobjectid="{len(objects) + 1}">',
            f' <tileset firstgid="1" name="crypt" tilewidth="{SIZE}" '
            f'tileheight="{SIZE}" tilecount="2" columns="2">',
            f'  <image source="tiles.png" width="{SIZE * 2}" height="{SIZE}"/>',
            '  <tile id="1"><properties>'
            '<property name="solid" type="bool" value="true"/>'
            "</properties></tile>",
            " </tileset>",
            f' <layer id="1" name="crypt" width="{width}" height="{height}">',
            '  <data encoding="csv">',
            ",\n".join(rows),
            "  </data>",
            " </layer>",
            ' <objectgroup id="2" name="things">',
            *objects,
            " </objectgroup>",
            "</map>",
            "",
        ]
    )


if __name__ == "__main__":
    write_png(ASSETS / "tiles.png", tiles())
    write_png(ASSETS / "keeper.png", disc(20, (240, 214, 170, 255), (96, 66, 60, 255)))
    write_png(ASSETS / "coin.png", disc(12, (255, 220, 96, 255), (190, 130, 30, 255)))
    write_png(ASSETS / "torch.png", disc(8, (255, 236, 190, 255), (230, 120, 40, 255)))
    (ASSETS / "crypt.tmx").write_text(tiled_map(), encoding="utf-8")
