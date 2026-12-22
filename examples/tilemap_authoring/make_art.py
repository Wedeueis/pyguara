"""Draw the cave's tileset and its explorer, and write them as PNG files.

    uv run python -m examples.tilemap_authoring.make_art

Five tiles of 32 pixels side by side, in the order the map numbers them. The
last is the spawn marker: visible in Tiled, and hidden by the scene.
"""

from __future__ import annotations

import random
from pathlib import Path

from examples.correicao.make_art import CLEAR, Image, Pixel, blank, put, write_png

ASSETS = Path(__file__).resolve().parent / "assets"
SIZE = 32

STONE: Pixel = (72, 64, 78, 255)
SOIL: Pixel = (120, 82, 54, 255)
GRASS: Pixel = (118, 148, 68, 255)
EMBER: Pixel = (176, 72, 58, 255)
MARKER: Pixel = (240, 226, 180, 255)


def _shade(color: Pixel, by: int) -> Pixel:
    r, g, b, a = color
    return (
        max(0, min(255, r + by)),
        max(0, min(255, g + by)),
        max(0, min(255, b + by)),
        a,
    )


def tileset() -> Image:
    """Return stone, soil, grass, embers and the marker, in a row."""
    speckle = random.Random(7)
    image = blank(SIZE * 5, SIZE)
    for y in range(SIZE):
        for x in range(SIZE):
            grain = speckle.choice((-8, -4, 0, 0, 0, 4))
            put(image, x, y, _shade(STONE, grain))
            put(image, SIZE + x, y, _shade(SOIL, grain))
            put(image, 2 * SIZE + x, y, _shade(GRASS if y < 9 else SOIL, grain))
            glow = 40 if (x + y * 3) % 11 < 2 else grain
            put(image, 3 * SIZE + x, y, _shade(EMBER, glow))
            on_cross = 12 <= x < 20 or 12 <= y < 20
            put(image, 4 * SIZE + x, y, MARKER if on_cross else CLEAR)
    return image


def explorer() -> Image:
    """Return the 24 pixel body that falls into the cave."""
    image = blank(24, 24)
    for y in range(24):
        for x in range(24):
            edge = x in (0, 23) or y in (0, 23)
            put(image, x, y, (150, 126, 84, 255) if edge else MARKER)
    for x in (7, 16):
        for y in range(7, 12):
            put(image, x, y, (40, 32, 40, 255))
    return image


if __name__ == "__main__":
    write_png(ASSETS / "cerrado_tiles.png", tileset())
    write_png(ASSETS / "explorer.png", explorer())
