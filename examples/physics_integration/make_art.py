"""Draw the crate, the ball and the plank, and write them as PNG files.

uv run python -m examples.physics_integration.make_art
"""

from __future__ import annotations

from pathlib import Path

from examples.correicao.make_art import Image, Pixel, blank, ellipse, put, write_png

ASSETS = Path(__file__).resolve().parent / "assets"

WOOD: Pixel = (168, 112, 62, 255)
DARK: Pixel = (104, 66, 36, 255)


def crate() -> Image:
    """Return a 48 pixel crate with a diagonal, so a turn is visible."""
    image = blank(48, 48)
    for y in range(48):
        for x in range(48):
            frame = min(x, y, 47 - x, 47 - y) < 5
            put(image, x, y, DARK if frame or abs(x - y) < 4 else WOOD)
    return image


def ball() -> Image:
    """Return a 40 pixel ball with a mark, so its roll is visible."""
    image = blank(40, 40)
    ellipse(image, 20, 20, 20, 20, (70, 128, 150, 255))
    ellipse(image, 20, 9, 5, 5, (226, 214, 170, 255))
    return image


def plank(width: int) -> Image:
    """Return a plank 20 pixels thick."""
    image = blank(width, 20)
    for y in range(20):
        for x in range(width):
            put(image, x, y, DARK if y < 4 or x % 80 == 0 else (120, 96, 70, 255))
    return image


if __name__ == "__main__":
    write_png(ASSETS / "crate.png", crate())
    write_png(ASSETS / "ball.png", ball())
    write_png(ASSETS / "floor.png", plank(800))
    write_png(ASSETS / "ramp.png", plank(300))
