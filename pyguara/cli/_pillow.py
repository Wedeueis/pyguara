"""Pillow, imported by the commands that draw and not by the others."""

from __future__ import annotations

from types import ModuleType

import click


def pillow_image() -> ModuleType:
    """Return `PIL.Image`.

    Raises:
        click.ClickException: If Pillow cannot be imported. The commands that
            do not need it go on working.
    """
    try:
        from PIL import Image
    except ImportError as error:
        raise click.ClickException(
            f"This command needs Pillow, which could not be imported ({error}). "
            f"Install it with: pip install Pillow"
        ) from error
    return Image
