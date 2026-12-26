"""What the wgpu window, world renderer and UI renderer share.

All three draw into one `NativeGpu` frame, in the order they are
called, so they hold one `GpuFrame` between them: the native device,
and the two caches that turn CPU-side pixels into GPU textures.

Text is rasterised in Rust (`NativeFont`) once per glyph, in white, packed
with the others into a texture and tinted by the instance colour when drawn.

Nothing is freed in the middle of a frame. An eviction queues the
texture id, and `after_frame` frees it once the frame is rendered.
"""

from __future__ import annotations

import math
import sys
from collections import OrderedDict
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from pyguara import native
from pyguara.graphics import fonts
from pyguara.graphics.backends.wgpu.textures import ImageTexture
from pyguara.graphics.owned_cache import OwnedCache
from pyguara.log import get_logger

if TYPE_CHECKING:
    from pyguara.common.types import Color
    from pyguara.pyguara_core_rs import NativeGpu
    from pyguara.resources.font import Font

logger = get_logger(__name__)

# How many fonts stay open: each size, style and face is one. An interface
# scaled to its window asks for a new size at every step of a resize.
FONT_CACHE_LIMIT = 64

# How many strings' sizes are remembered before they are all forgotten.
TEXT_SIZES_KEPT = 4096

FontKey = tuple[int, bool, bool, "Font | None"]
"""Size, bold, italic."""

ImageRun = tuple[int, int, int]
"""Texture id, width and height of one uploaded image."""

_warned_unusable: set[str] = set()


def _owner(texture: object) -> object | None:
    """Return the object whose pixels `texture` names, or None.

    An `ImageTexture` is its own; a pygame surface, or a texture wrapping
    one, is the surface -- recognised only if a game already imported
    pygame.
    """
    if isinstance(texture, ImageTexture):
        return texture
    # Read first: a texture that cannot be drawn alone raises here, saying so,
    # whether or not pygame is about.
    handle: object = getattr(texture, "native_handle", None)
    pygame = sys.modules.get("pygame")
    if pygame is None:
        return None
    surface_type: type = pygame.Surface
    if isinstance(texture, surface_type):
        return texture
    if isinstance(handle, surface_type):
        return handle
    return None


def _pixels(owner: object) -> tuple[bytes, int, int]:
    """Read RGBA bytes and a size from what `_owner` returned."""
    if isinstance(owner, ImageTexture):
        return owner.pixels, owner.width, owner.height
    pygame = sys.modules["pygame"]
    width, height = owner.get_size()  # type: ignore[attr-defined]
    return pygame.image.tobytes(owner, "RGBA"), width, height


def _warn_unusable(texture: object) -> None:
    kind = type(texture).__name__
    if kind not in _warned_unusable:
        _warned_unusable.add(kind)
        logger.warning(
            "The wgpu renderer cannot draw a %s: it needs an ImageTexture, or "
            "a pygame.Surface a game made itself. Drawing nothing.",
            kind,
        )


# pygame draws a circle of radius r inside a 2r-pixel box whose centre is
# the *corner* of the pixel it was given, and its edge sits a little inside
# the true radius. Measured over r = 1 to 40 against `pygame.draw.circle`:
# 492 differing pixels in total with this shrink, 1104 with none, and
# 2456 when centred on the pixel's centre instead.
CIRCLE_SHRINK = 0.25


def line_quad(
    start_x: float, start_y: float, end_x: float, end_y: float, width: int
) -> tuple[float, float, float, float, float]:
    """Turn a pygame-style line into the quad that covers the same pixels.

    pygame does not draw a thick line as a rotated rectangle. It draws a
    one-pixel line and repeats it `width` times along the *minor* axis --
    up and down for a mostly horizontal line, side to side for a steep
    one. So its thickness is measured along an axis, not across the line;
    an even width sits half a pixel towards positive on that axis; and
    both end pixels are drawn.

    Args:
        start_x: Start, x. Truncated to a pixel as pygame truncates it.
        start_y: Start, y.
        end_x: End, x.
        end_y: End, y.
        width: Thickness in pixels, at least 1.

    Returns:
        `(from_x, from_y, to_x, to_y, thickness)` for `NativeGpu.line`.
    """
    from_x, from_y = int(start_x) + 0.5, int(start_y) + 0.5
    to_x, to_y = int(end_x) + 0.5, int(end_y) + 0.5
    along_x, along_y = to_x - from_x, to_y - from_y
    length = math.hypot(along_x, along_y)
    if length == 0.0:
        # A single point: `width` pixels along y, as a flat line stacks.
        shift = 0.5 if width % 2 == 0 else 0.0
        return (from_x - 0.5, from_y + shift, to_x + 0.5, to_y + shift, float(width))
    major = max(abs(along_x), abs(along_y))
    # Half a pixel past each end, measured along the major axis.
    reach = 0.5 * length / major
    reach_x, reach_y = along_x / length * reach, along_y / length * reach
    shift_x = shift_y = 0.0
    if width % 2 == 0:
        if abs(along_x) >= abs(along_y):
            shift_y = 0.5
        else:
            shift_x = 0.5
    return (
        from_x - reach_x + shift_x,
        from_y - reach_y + shift_y,
        to_x + reach_x + shift_x,
        to_y + reach_y + shift_y,
        # Axis-measured thickness, seen across the line.
        width * major / length,
    )


class GpuFrame:
    """The native device plus the texture caches drawn through it.

    Attributes:
        gpu: The `NativeGpu`.
    """

    def __init__(
        self,
        width: int,
        height: int,
        window: tuple[str, int, int] | None = None,
        vsync: bool = True,
        smooth_shapes: bool = False,
    ) -> None:
        """Open a device with an offscreen target, and a window's if given.

        Args:
            width: Target width in pixels.
            height: Target height in pixels.
            window: `(kind, window, display)` naming a native window to
                present to -- see `NativeGpu.for_window`. None renders
                offscreen only. If the window cannot be drawn to, this
                logs why and carries on offscreen, and the window stays
                blank: `gpu.has_surface` says which happened.
            vsync: Wait for the display's refresh when presenting.
            smooth_shapes: Draw circles, lines and rounded corners with
                smooth edges, at the exact place asked for.

        Raises:
            RuntimeError: If the extension cannot be imported or no
                graphics adapter can be opened at all.
        """
        extension = native.require_extension("The wgpu rendering backend")
        self._extension = extension
        gpu: NativeGpu | None = None
        if window is not None:
            try:
                gpu = extension.NativeGpu.for_window(*window, width, height, vsync)
            except (RuntimeError, ValueError) as error:
                logger.error(
                    f"wgpu could not draw to the {window[0]} window "
                    f"({error}); rendering offscreen, so the window will "
                    f"stay blank."
                )
        if gpu is None:
            gpu = extension.NativeGpu(width, height)
        assert gpu is not None
        self.gpu: NativeGpu = gpu
        self.gpu.smooth_shapes = smooth_shapes
        how = "to the window" if self.gpu.has_surface else "offscreen"
        logger.info(f"wgpu renderer on {self.gpu.adapter}, drawing {how}")
        self._fonts: OrderedDict[FontKey, Any] = OrderedDict()
        self._sizes: dict[
            tuple[str, int, bool, bool, Font | None], tuple[int, int]
        ] = {}
        # Never replaced: the caches below hold the list, not this frame, for
        # a cycle would leave the device open until the collector runs.
        doomed: list[tuple[Callable[[int], None], int]] = []
        self._doomed = doomed
        self._images: OwnedCache[ImageRun] = OwnedCache(
            lambda run: doomed.append((gpu.destroy_texture, run[0]))
        )
        self._font_generation = fonts.fallback_generation()
        self._white: int | None = None
        # Textures for what is uploaded every frame, by size.
        self._scratch_free: dict[tuple[int, int], list[int]] = {}
        self._scratch_used: list[tuple[tuple[int, int], int]] = []

    # -- primitives ---------------------------------------------------------

    def circle(
        self, x: float, y: float, radius: float, width: float, color: Color
    ) -> None:
        """Draw a circle, or a ring `width` pixels wide when it is above zero.

        On whole pixels, as pygame draws it, unless shapes are smooth.
        """
        shrink = 0.0
        if not self.gpu.smooth_shapes:
            x, y, radius, shrink = int(x), int(y), int(radius), CIRCLE_SHRINK
        if color.a == 0 or radius <= 0:
            return
        self.gpu.circle(
            x, y,
            radius - shrink,
            radius - width - shrink if 0 < width < radius else 0,
            color.r, color.g, color.b, color.a,
        )  # fmt: skip

    def line(
        self,
        start: tuple[float, float],
        end: tuple[float, float],
        width: int,
        color: Color,
    ) -> None:
        """Draw a line, through the pixels pygame would unless shapes are smooth."""
        if color.a == 0 or width <= 0:
            return
        quad = (*start, *end, float(width))
        if not self.gpu.smooth_shapes:
            quad = line_quad(*start, *end, width)
        self.gpu.line(*quad, color.r, color.g, color.b, color.a)

    # -- fonts and text ----------------------------------------------------

    def font(
        self,
        size: int,
        bold: bool = False,
        italic: bool = False,
        face: Font | None = None,
    ) -> Any:
        """Return the `NativeFont` for a size, style and face, made once.

        A game's `Font`, or the engine's default face
        (`pyguara.graphics.fonts`), hinted and rasterised in Rust; see
        `rust/src/text.rs` for how it follows FreeType and SDL_ttf.

        Raises:
            ValueError: If `face` is given with `bold` or `italic`.
        """
        self._follow_fallbacks()
        key = (size, bold, italic, face)
        font = self._fonts.get(key)
        if font is None:
            if face is None:
                font = self._extension.NativeFont(max(1, size), bold, italic)
            else:
                from pyguara.resources.font import check_style

                check_style(face, bold, italic)
                font = self._extension.NativeFont.from_bytes(face.data, max(1, size))
            faces = fonts.native_fallback_faces()
            if faces:
                font.set_fallbacks(faces)
            self._fonts[key] = font
            if len(self._fonts) > FONT_CACHE_LIMIT:
                self._fonts.popitem(last=False)
        else:
            self._fonts.move_to_end(key)
        return font

    def _follow_fallbacks(self) -> None:
        """Drop every font when the fallback faces change.

        A glyph rasterised before a fallback was set is a missing-glyph box;
        a new font draws it again.
        """
        generation = fonts.fallback_generation()
        if generation == self._font_generation:
            return
        self._font_generation = generation
        self._fonts.clear()
        self._sizes.clear()

    def text_size(
        self,
        text: str,
        size: int,
        bold: bool = False,
        italic: bool = False,
        face: Font | None = None,
    ) -> tuple[int, int]:
        """Return the size `text` would draw a string at, in pixels.

        Remembered, because a widget asks for the same strings every frame.
        """
        self._follow_fallbacks()
        key = (text, size, bold, italic, face)
        found = self._sizes.get(key)
        if found is None:
            if len(self._sizes) >= TEXT_SIZES_KEPT:
                self._sizes.clear()
            width, height = self.font(size, bold, italic, face).size(text)
            found = self._sizes[key] = (int(width), int(height))
        return found

    def text(
        self,
        text: str,
        x: int,
        y: int,
        color: Color,
        size: int,
        bold: bool = False,
        italic: bool = False,
        face: Font | None = None,
    ) -> None:
        """Draw a string with its top-left corner at `(x, y)`.

        Args:
            text: What to draw.
            x: Left edge, in pixels.
            y: Top edge, in pixels.
            color: Its colour.
            size: Font size.
            bold: Bold style.
            italic: Italic style.
            face: A game's font, or None for the default face.
        """
        if not text or color.a == 0:
            return
        font = self.font(size, bold, italic, face)
        self.gpu.text(font, text, x, y, color.r, color.g, color.b, color.a)

    # -- images ------------------------------------------------------------

    def image(self, texture: object, smooth: bool = False) -> ImageRun | None:
        """Return the GPU texture for an image, uploading it on first use.

        The upload happens once per image object and filter. Pixels changed
        *after* the first draw are not seen: this is for images, which do
        not change, not for scratch buffers.

        Takes an `ImageTexture` -- what this backend's loader and factory
        make -- or, for a game that made one itself, a `pygame.Surface` or
        a texture wrapping one. A surface is only recognised if pygame is
        already imported; this never imports it.

        Args:
            texture: The image.
            smooth: Sample bilinearly when scaled or turned, rather than
                texel for texel. A texture's meta says which.

        Returns:
            `(texture id, width, height)`, or None for something that is
            not an image, which is logged once per type.
        """
        owner = _owner(texture)
        if owner is None:
            _warn_unusable(texture)
            return None

        def upload() -> ImageRun:
            pixels, width, height = _pixels(owner)
            return (
                self.gpu.create_texture(width, height, pixels, smooth),
                width,
                height,
            )

        return self._images.get(owner, upload, smooth)

    def white(self) -> int:
        """Return a 1x1 opaque white texture: what solid triangles sample."""
        if self._white is None:
            self._white = int(self.gpu.create_texture(1, 1, b"\xff\xff\xff\xff"))
        return self._white

    def scratch(self, pixels: bytes, width: int, height: int) -> int:
        """Upload RGBA rows for this frame only, into a texture kept for them.

        For what is made anew every frame, such as the shadow map. The texture
        may be taller than asked for; the rows are its first ones. Every call
        in a frame gets another texture, so each keeps what it was given.

        Args:
            pixels: RGBA bytes, top row first.
            width: Width in pixels.
            height: Height in pixels.

        Returns:
            A texture id, good until the frame is drawn.
        """
        tall = 1
        while tall < height:
            tall *= 2
        free = self._scratch_free.get((width, tall))
        texture = free.pop() if free else self.gpu.create_texture(width, tall)
        self._scratch_used.append(((width, tall), texture))
        self.gpu.write_texture(texture, 0, 0, width, height, pixels)
        return texture

    # -- frame boundary ----------------------------------------------------

    def free_later(self, destroy: Callable[[int], None], native_id: int) -> None:
        """Free something once the frame being built is drawn.

        Safe from any thread, and from the garbage collector.

        Args:
            destroy: The `NativeGpu` method that frees it.
            native_id: Its id.
        """
        self._doomed.append((destroy, native_id))

    def after_frame(self) -> None:
        """Free what was evicted while the last frame was being built."""
        # What this frame did not ask for goes, so the most lights there ever
        # were do not hold their memory for good.
        for unused in self._scratch_free.values():
            self._doomed += [(self.gpu.destroy_texture, texture) for texture in unused]
        self._scratch_free = {}
        for size, texture in self._scratch_used:
            self._scratch_free.setdefault(size, []).append(texture)
        self._scratch_used.clear()
        # One at a time: a collection while these are freed may add more.
        while self._doomed:
            destroy, native_id = self._doomed.pop()
            destroy(native_id)
