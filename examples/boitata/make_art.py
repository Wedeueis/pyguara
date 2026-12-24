"""Draw Boitatá's sprites and write them as PNG files.

uv run python -m examples.boitata.make_art
"""

from __future__ import annotations

import math
from pathlib import Path

from examples.correicao.make_art import Image, Pixel, blank, ellipse, put, write_png

ASSETS = Path(__file__).resolve().parent / "assets"

# Drifting, swaying, hunting, firefly: the order of `Kind`.
_GLOWS: tuple[tuple[int, int, int], ...] = (
    (255, 120, 30),
    (255, 190, 60),
    (255, 60, 70),
    (150, 255, 110),
)


def spark(color: tuple[int, int, int], dim: int) -> Image:
    """A glow with a bright heart, smaller and fainter as `dim` rises."""
    size = 14
    image = blank(size, size)
    reach, strength = 6.5 - 1.3 * dim, 1.0 - 0.27 * dim
    for y in range(size):
        for x in range(size):
            away = math.hypot(x + 0.5 - size / 2, y + 0.5 - size / 2) / reach
            if away >= 1.0:
                continue
            glow = (1.0 - away) ** 2 * strength
            heart = 0.75 if away < 0.3 else 0.0
            red, green, blue = (round(c + (255 - c) * heart) for c in color)
            put(image, x, y, (red, green, blue, round(255 * min(1.0, glow * 1.4))))
    return image


def toad() -> Image:
    """A cane toad from above, wide and warty."""
    skin: Pixel = (118, 104, 66, 255)
    dark: Pixel = (76, 66, 42, 255)
    pale: Pixel = (164, 148, 96, 255)
    image = blank(28, 26)
    for side in (-1, 1):
        ellipse(image, 14 + side * 9, 18, 4.5, 3.5, dark)
        ellipse(image, 14 + side * 9, 8, 3, 2.5, dark)
    ellipse(image, 14, 14, 9, 9.5, skin)
    ellipse(image, 14, 12, 5, 6, pale)
    for x, y in ((9, 17), (18, 18), (12, 20), (16, 14), (11, 13), (18, 11)):
        put(image, x, y, dark)
    for side in (-1, 1):
        ellipse(image, 14 + side * 5, 5.5, 2.6, 2.6, (226, 190, 70, 255))
        ellipse(image, 14 + side * 5, 5.5, 1.1, 1.1, (20, 16, 10, 255))
    return image


def scale() -> Image:
    """One ring of the serpent's body, burning from inside."""
    image = blank(34, 34)
    ellipse(image, 17, 17, 16, 16, (120, 30, 18, 255))
    ellipse(image, 17, 17, 12, 12, (206, 74, 22, 255))
    ellipse(image, 17, 17, 6.5, 6.5, (255, 186, 70, 255))
    return image


def head() -> Image:
    """The serpent's head: two great eyes, which is all people see of it."""
    image = blank(48, 48)
    ellipse(image, 24, 24, 23, 23, (150, 38, 20, 255))
    ellipse(image, 24, 24, 18, 18, (226, 96, 28, 255))
    for side in (-1, 1):
        ellipse(image, 24 + side * 9, 20, 7, 7, (255, 246, 190, 255))
        ellipse(image, 24 + side * 9, 20, 2.4, 5.5, (30, 10, 6, 255))
    return image


def stone() -> Image:
    """A boulder, lit from the upper left."""
    image = blank(46, 44)
    ellipse(image, 23, 23, 22, 20, (34, 38, 54, 255))
    ellipse(image, 21, 20, 18, 15, (52, 58, 78, 255))
    ellipse(image, 17, 15, 9, 6, (72, 80, 104, 255))
    return image


def main() -> None:
    """Write every image."""
    ASSETS.mkdir(exist_ok=True)
    glows = [spark(color, dim) for color in _GLOWS for dim in range(3)]
    for index, image in enumerate(glows):
        write_png(ASSETS / f"spark_{index}.png", image)
    for draw in (toad, scale, head, stone):
        write_png(ASSETS / f"{draw.__name__}.png", draw())


if __name__ == "__main__":
    main()
