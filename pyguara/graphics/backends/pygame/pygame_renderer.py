"""Pygame implementation of the Rendering Protocol."""

import math

import pygame

from pyguara.common.types import Color, Rect, Vector2
from pyguara.graphics.backends.pygame.conversions import (
    to_pygame_color,
    to_pygame_rect,
)
from pyguara.graphics.backends.pygame.fallback_font import FallbackFont
from pyguara.graphics.backends.surface_blending import (
    RGBA,
    blit_blended_circle,
    blit_blended_line,
    blit_blended_rect,
    render_text,
)
from pyguara.graphics.types import RenderBatch
from pyguara.resources.font import Font
from pyguara.resources.types import Texture


def _rgba(color: Color) -> RGBA:
    return (color.r, color.g, color.b, color.a)


def _to_area(region: Rect | None, whole: pygame.Rect) -> pygame.Rect:
    """Convert a batch's source rect to the `area` pygame blitting wants.

    Args:
        region: The sub-rectangle of the texture, or None for all of it.
        whole: The rect covering the entire surface, used for None. Passed
            in rather than derived here so a batch computes it once instead
            of once per sprite.

    Returns:
        A pygame rect. One tuple shape reaches `blits()` either way, which
        is what keeps a mixed batch on the fast path.
    """
    if region is None:
        return whole
    return pygame.Rect(
        int(region.x), int(region.y), int(region.width), int(region.height)
    )


def _round(value: float) -> int:
    """Round half up, as the GPU decides which pixels an edge covers."""
    return math.floor(value + 0.5)


class PygameBackend:
    """Renderer backend that uses the Pygame library."""

    def __init__(self, window_surface: pygame.Surface):
        """Initialize the backend with a target surface."""
        self._screen = window_surface
        self._font_cache: dict[tuple[int, Font | None], FallbackFont] = {}
        if not pygame.font.get_init():
            pygame.font.init()

    @property
    def width(self) -> int:
        """Get the width of the render target."""
        return int(self._screen.get_width())

    @property
    def height(self) -> int:
        """Get the height of the render target."""
        return int(self._screen.get_height())

    def begin_frame(self) -> None:
        """Prepare the backend for a new frame."""
        pass

    def end_frame(self) -> None:
        """Finalize the frame rendering."""
        pass

    def clear(self, color: Color) -> None:
        """Clear the entire screen with a color."""
        self._screen.fill(to_pygame_color(color))

    def set_viewport(self, viewport: Rect) -> None:
        """Set the clipping region."""
        self._screen.set_clip(to_pygame_rect(viewport))

    def reset_viewport(self) -> None:
        """Reset the clip to None, allowing drawing on the entire window surface again."""
        self._screen.set_clip(None)

    def draw_texture(
        self,
        texture: Texture,
        destination: Vector2,
        rotation: float = 0.0,
        scale: Vector2 = Vector2(1, 1),
    ) -> None:
        """Draw a single texture immediately, centred on `destination`.

        Honours `rotation` and `scale`, and treats a negative scale on either
        axis as a flip, as `IRenderer.draw_texture` requires. Scaling and
        rotation are nearest-neighbour (`pygame.transform.scale` and
        `.rotate`), as in `render_batch`. An untransformed draw is a plain
        blit.
        """
        surf = texture.native_handle
        flip_x, flip_y = scale.x < 0, scale.y < 0
        if flip_x or flip_y:
            surf = pygame.transform.flip(surf, flip_x, flip_y)
        factor_x, factor_y = abs(scale.x), abs(scale.y)

        if factor_x != 1.0 or factor_y != 1.0:
            surf = pygame.transform.scale(
                surf,
                (
                    max(1, round(surf.get_width() * factor_x)),
                    max(1, round(surf.get_height() * factor_y)),
                ),
            )
        if rotation:
            # Negated, as in `render_batch`: pygame turns counter-clockwise
            # for a positive angle, and the GL backend's rotation matrix
            # turns clockwise in the same y-down screen space.
            surf = pygame.transform.rotate(surf, -rotation)

        # Centred, not top-left. A rotation about a corner is almost never
        # what a caller means, and the GL path already centres -- see its
        # own `draw_text`, which shifts by half the glyph run to undo it.
        self._screen.blit(
            surf, surf.get_rect(center=(int(destination.x), int(destination.y)))
        )

    def render_batch(self, batch: RenderBatch) -> None:
        """Optimized method to draw many instances of the same texture.

        Supports two modes:
        - Fast path: No transforms or tint, uses pygame.Surface.blits for
          C-level performance
        - Per-instance path: Rotation/scale and/or tint enabled, each
          sprite is transformed/tinted individually

        A batch that is centred, or that the camera scales or turns, is
        placed by `_render_centered`.
        """
        if batch.centered or batch.additive or batch.zoom != 1.0 or batch.turn:
            self._render_centered(batch)
            return
        texture = batch.texture.native_handle
        regions = batch.source_rects if batch.source_rects_enabled else ()

        if not batch.transforms_enabled and not batch.colors_enabled:
            # FAST PATH: Simple blits without transforms or tint.
            # `blits` takes an optional area rect per entry, so an atlas
            # stays on this path instead of falling back to per-sprite
            # work -- which is the whole reason for packing one.
            if regions:
                whole = texture.get_rect()
                self._screen.blits(
                    (
                        (texture, dest, _to_area(regions[i], whole))
                        for i, dest in enumerate(batch.destinations)
                    ),
                    doreturn=0,
                )
            else:
                self._screen.blits(
                    ((texture, dest) for dest in batch.destinations), doreturn=0
                )
            return

        for i, dest in enumerate(batch.destinations):
            surf = texture
            region = regions[i] if regions else None
            if region is not None:
                # Rotation, scaling and tinting all operate on a whole
                # surface, so the region has to become one before any of
                # them run. Only on this path: the fast path above blits
                # the area straight out of the sheet.
                surf = surf.subsurface(_to_area(region, surf.get_rect()))

            if batch.transforms_enabled:
                scale_x, scale_y = (
                    batch.scales[i] if i < len(batch.scales) else (1.0, 1.0)
                )
                # A negative scale is a flip, done before the turn, as in
                # `draw_texture`: a mirrored sprite then turns the way its
                # rotation says.
                if scale_x < 0 or scale_y < 0:
                    surf = pygame.transform.flip(surf, scale_x < 0, scale_y < 0)

                # Before the turn too: scaled after it, unevenly, an image
                # is sheared.
                if abs(scale_x) != 1.0 or abs(scale_y) != 1.0:
                    new_width = int(surf.get_width() * abs(scale_x))
                    new_height = int(surf.get_height() * abs(scale_y))
                    surf = pygame.transform.scale(surf, (new_width, new_height))

                if i < len(batch.rotations) and batch.rotations[i] != 0.0:
                    surf = pygame.transform.rotate(surf, -batch.rotations[i])

            if batch.colors_enabled and i < len(batch.colors):
                rgba = batch.colors[i]
                if rgba != (255, 255, 255, 255):
                    # Copy first: `surf` may still be the cached original
                    # texture surface here (no transform ran above), and
                    # `.fill()` mutates in place -- tinting it directly
                    # would permanently discolor every future draw of this
                    # texture. Uses the full RGBA tuple, not RGB-only like
                    # ui_renderer.py's tint: a sprite/particle tint's alpha
                    # (e.g. a particle fading to alpha=0) is meant to fade
                    # the sprite out, where the UI helper's tint never did.
                    tinted = surf.copy()
                    tinted.fill(rgba, special_flags=pygame.BLEND_RGBA_MULT)
                    surf = tinted

            # Draw the transformed/tinted sprite. `area` is already
            # resolved into `surf` above, so this is a plain blit.
            self._screen.blit(surf, dest)

    def _render_centered(self, batch: RenderBatch) -> None:
        """Draw a batch by the centre of each sprite, on whole pixels."""
        texture = batch.texture.native_handle
        regions = batch.source_rects if batch.source_rects_enabled else ()
        scales = batch.scales if batch.transforms_enabled else ()
        turns = batch.rotations if batch.transforms_enabled else ()
        colors = batch.colors if batch.colors_enabled else ()
        flags = pygame.BLEND_RGB_ADD if batch.additive else 0

        for i, (x, y) in enumerate(batch.destinations):
            region = regions[i] if regions else None
            surf = texture
            if region is not None:
                surf = surf.subsurface(_to_area(region, surf.get_rect()))
            scale_x, scale_y = scales[i] if i < len(scales) else (1.0, 1.0)
            turn = batch.turn + (turns[i] if i < len(turns) else 0.0)
            width = surf.get_width() * abs(scale_x) * batch.zoom
            height = surf.get_height() * abs(scale_y) * batch.zoom
            if not batch.centered:
                width, height = float(int(width)), float(int(height))
                cos = abs(math.cos(math.radians(turn)))
                sin = abs(math.sin(math.radians(turn)))
                x += (width * cos + height * sin) / 2
                y += (width * sin + height * cos) / 2
            # Both edges rounded, so sprites that touch in the world touch
            # on the screen at any zoom.
            left, top = _round(x - width / 2), _round(y - height / 2)
            size = (_round(x + width / 2) - left, _round(y + height / 2) - top)
            if size[0] <= 0 or size[1] <= 0:
                continue
            if scale_x < 0 or scale_y < 0:
                surf = pygame.transform.flip(surf, scale_x < 0, scale_y < 0)
            if size != surf.get_size():
                surf = pygame.transform.scale(surf, size)
            if turn:
                surf = pygame.transform.rotate(surf, -turn)
                left = _round(x - surf.get_width() / 2)
                top = _round(y - surf.get_height() / 2)
            rgba = colors[i] if i < len(colors) else (255, 255, 255, 255)
            if rgba != (255, 255, 255, 255):
                surf = surf.copy()
                surf.fill(rgba, special_flags=pygame.BLEND_RGBA_MULT)
            if batch.additive:
                surf = surf.convert_alpha().premul_alpha()
            self._screen.blit(surf, (left, top), special_flags=flags)

    def draw_rect(self, rect: Rect, color: Color, width: int = 0) -> None:
        """Draw a rectangle primitive, blending a translucent colour.

        `pygame.draw` replaces the pixels it touches, alpha and all, so a
        translucent colour drawn straight onto the opaque display lands
        solid: a 30% red hurt flash painted the whole screen red. One below
        full alpha is drawn through `surface_blending`, which composites,
        exactly as the UI renderer does.
        """
        if color.a == 0:
            return
        if color.a < 255:
            blit_blended_rect(
                self._screen, to_pygame_rect(rect), _rgba(color), width, 0
            )
            return
        pygame.draw.rect(
            self._screen, to_pygame_color(color), to_pygame_rect(rect), width
        )

    def draw_circle(
        self, center: Vector2, radius: float, color: Color, width: int = 0
    ) -> None:
        """Draw a circle primitive, blending a translucent colour."""
        if color.a == 0:
            return
        if color.a < 255:
            blit_blended_circle(
                self._screen,
                (int(center.x), int(center.y)),
                int(radius),
                _rgba(color),
                width,
            )
            return
        pygame.draw.circle(
            self._screen,
            to_pygame_color(color),
            (int(center.x), int(center.y)),
            int(radius),
            width,
        )

    def draw_line(
        self, start: Vector2, end: Vector2, color: Color, width: int = 1
    ) -> None:
        """Draw a line primitive, blending a translucent colour."""
        if color.a == 0:
            return
        if color.a < 255:
            blit_blended_line(
                self._screen,
                (int(start.x), int(start.y)),
                (int(end.x), int(end.y)),
                _rgba(color),
                width,
            )
            return
        pygame.draw.line(
            self._screen,
            to_pygame_color(color),
            (start.x, start.y),
            (end.x, end.y),
            width,
        )

    def _get_font(self, size: int, font: Font | None) -> FallbackFont:
        """Retrieve or create a font of the given size and face."""
        key = (size, font)
        if key not in self._font_cache:
            # The game's face or the engine's bundled one, so text matches
            # the wgpu renderer and every platform, with the engine's
            # fallback faces for what it lacks; see `pyguara.graphics.fonts`.
            self._font_cache[key] = FallbackFont(size, face=font)
        return self._font_cache[key]

    def draw_text(
        self,
        text: str,
        position: Vector2,
        color: Color,
        size: int = 16,
        *,
        font: Font | None = None,
    ) -> None:
        """Draw a text string, in screen space (see `IRenderer.draw_text`)."""
        if not text:
            return
        if color.a == 0:
            return
        surf = render_text(self._get_font(size, font), text, _rgba(color))
        self._screen.blit(surf, (int(position.x), int(position.y)))

    def resize(self, width: int, height: int) -> None:
        """No-op: this renderer's size *is* its surface's size.

        `width` and `height` read straight off the display surface, so
        there is nothing here to keep in step. A backend that replaces its
        surface on resize hands the renderer the new one; until then the
        old surface is still the one being drawn to, and recording a size
        that disagreed with it would be worse than recording nothing.

        Args:
            width: The new width in pixels.
            height: The new height in pixels.
        """

    def present(self) -> None:
        """Swap display buffers."""
        pygame.display.flip()
