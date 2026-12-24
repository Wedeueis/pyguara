"""A texture made from bytes can ask to be sampled smoothly."""

from __future__ import annotations

from typing import Any

import pytest

from pyguara.graphics.backends.headless_renderer import HeadlessTextureFactory
from pyguara.graphics.backends.pygame.types import PygameTextureFactory
from pyguara.graphics.backends.wgpu.textures import ImageTextureFactory


@pytest.mark.parametrize(
    "factory", [HeadlessTextureFactory(), PygameTextureFactory(), ImageTextureFactory()]
)
def test_smooth_travels_on_the_texture(factory: Any) -> None:
    pixels = bytes(2 * 2 * 4)
    assert factory.create_from_bytes("a", pixels, 2, 2, smooth=True).smooth is True
    assert factory.create_from_bytes("b", pixels, 2, 2).smooth is False
