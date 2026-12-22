"""`UIRenderer` on wgpu.

The UI is drawn into the same native frame as the world, after it, as
instanced quads. A label costs one quad.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pyguara.common.types import Color, Rect, Vector2
from pyguara.graphics.backends.clipping import ClipStack
from pyguara.graphics.backends.wgpu.frame import CIRCLE_SHRINK, GpuFrame, line_quad
from pyguara.graphics.backends.wgpu.polygon import polygon_mesh
from pyguara.log import get_logger
from pyguara.resources.font import Font

logger = get_logger(__name__)


@dataclass(frozen=True)
class _View:
    """Where the game's pixels land on the screen."""

    area: Rect
    scale_x: float
    scale_y: float

    def rect(self, rect: Rect) -> Rect:
        """Place a rectangle, each edge on a whole pixel, so neighbours touch."""
        left, top = self.point(rect.x, rect.y)
        right, bottom = self.point(rect.x + rect.width, rect.y + rect.height)
        return Rect(left, top, right - left, bottom - top)

    def point(self, x: float, y: float) -> tuple[int, int]:
        """Place a point on the nearest whole pixel."""
        return (
            round(self.area.x + x * self.scale_x),
            round(self.area.y + y * self.scale_y),
        )

    def length(self, value: float) -> int:
        """Scale a thickness, a radius or a font size; what was there stays."""
        if value <= 0:
            return 0
        return max(1, round(value * min(self.scale_x, self.scale_y)))


class WgpuUIRenderer:
    """Concrete `UIRenderer` drawing through the native wgpu frame."""

    def __init__(self, frame: GpuFrame) -> None:
        """Draw into a frame.

        Args:
            frame: The frame shared with the window and the world renderer.
        """
        self._frame = frame
        self._gpu = frame.gpu
        self._clips = ClipStack()
        self._warned_about_clips = False
        self._view: _View | None = None

    def set_view(self, size: tuple[int, int], area: Rect | None) -> None:
        """Draw a UI laid out in `size` pixels into `area` of the screen.

        Everything is drawn at the screen's own resolution, text included,
        and nothing outside the area. Sizes are still measured in the UI's
        own pixels, so its layout does not depend on the window's.

        Args:
            size: The width and height the UI is laid out in.
            area: Where it goes, or None to draw it as it is.
        """
        if area is None:
            self._view = None
        else:
            self._view = _View(area, area.width / size[0], area.height / size[1])
        self._apply_clip(self._clips.current)

    def draw_rect(
        self, rect: Rect, color: Color, width: int = 0, border_radius: int = 0
    ) -> None:
        """Draw a filled or outlined rectangle, optionally with round corners."""
        if color.a == 0 or rect.width <= 0 or rect.height <= 0:
            return
        if (view := self._view) is not None:
            rect = view.rect(rect)
            width, border_radius = view.length(width), view.length(border_radius)
        if border_radius > 0:
            self._gpu.rounded_rect(
                rect.x, rect.y, rect.width, rect.height, border_radius, width,
                color.r, color.g, color.b, color.a,
            )  # fmt: skip
        elif width > 0:
            self._gpu.rect_outline(
                rect.x, rect.y, rect.width, rect.height, width,
                color.r, color.g, color.b, color.a,
            )  # fmt: skip
        else:
            self._gpu.rect(
                rect.x, rect.y, rect.width, rect.height,
                color.r, color.g, color.b, color.a,
            )  # fmt: skip

    def draw_circle(
        self, center: Vector2, radius: float, color: Color, width: int = 0
    ) -> None:
        """Draw a filled or outlined circle."""
        if (view := self._view) is not None:
            center = Vector2(*view.point(center.x, center.y))
            radius, width = view.length(radius), view.length(width)
        whole = int(radius)
        if color.a == 0 or whole <= 0:
            return
        self._gpu.circle(
            int(center.x), int(center.y),
            whole - CIRCLE_SHRINK,
            whole - width - CIRCLE_SHRINK if 0 < width < whole else 0,
            color.r, color.g, color.b, color.a,
        )  # fmt: skip

    def draw_line(
        self, start: Vector2, end: Vector2, color: Color, width: int = 1
    ) -> None:
        """Draw a line."""
        if color.a == 0 or width <= 0:
            return
        if (view := self._view) is not None:
            start = Vector2(*view.point(start.x, start.y))
            end = Vector2(*view.point(end.x, end.y))
            width = view.length(width)
        from_x, from_y, to_x, to_y, thickness = line_quad(
            start.x, start.y, end.x, end.y, width
        )
        self._gpu.line(
            from_x, from_y, to_x, to_y, thickness,
            color.r, color.g, color.b, color.a,
        )  # fmt: skip

    def draw_polygon(
        self, points: list[tuple[int, int]], color: Color, width: int = 0
    ) -> None:
        """Draw a filled or outlined polygon, as triangles on the GPU.

        Triangulated (or, outlined, turned into a ring) by `polygon.py` and
        queued as one native `mesh` step, clipped like everything else the
        UI draws. Its edges sit a pixel or so from pygame's; see there.
        """
        if color.a == 0 or len(points) < 3:
            return
        if (view := self._view) is not None:
            points = [view.point(x, y) for x, y in points]
            width = view.length(width)
        vertices, indices, count = polygon_mesh(
            points, width, (color.r, color.g, color.b, color.a)
        )
        if count == 0:
            return
        gpu = self._gpu
        width_px, height_px = gpu.current_size
        clip = self._on_screen(self._clips.current)
        x, y, w, h = (
            (0, 0, width_px, height_px)
            if clip is None
            else (int(clip.x), int(clip.y), int(clip.width), int(clip.height))
        )
        gpu.mesh(
            gpu.current_target,
            vertices,
            indices,
            [(0, self._frame.white(), x, y, w, h, 0, count)],
            (0.0, 0.0, float(width_px), float(height_px)),
        )

    def draw_text(
        self,
        text: str,
        position: Vector2,
        color: Color,
        size: int = 16,
        *,
        bold: bool = False,
        italic: bool = False,
        font: Font | None = None,
    ) -> None:
        """Draw a text string, in `font` or the default face."""
        if not text or color.a == 0:
            return
        x, y = int(position.x), int(position.y)
        if (view := self._view) is not None:
            x, y = view.point(x, y)
            size = view.length(size)
        run = self._frame.text(text, size, bold, italic, font)
        if run is None:
            return
        texture, width, height = run
        self._gpu.quad(
            texture,
            x + width / 2, y + height / 2,
            width / 2, height / 2,
            0, 0, width, height, 0.0,
            color.r, color.g, color.b, color.a,
        )  # fmt: skip

    def draw_texture(
        self,
        texture: Any,
        rect: Rect,
        color: Color | None = None,
        source_rect: Rect | None = None,
    ) -> None:
        """Draw an image, or the `source_rect` region of it, scaled into `rect`."""
        if rect.width <= 0 or rect.height <= 0:
            return
        image = self._frame.image(texture)
        if image is None:
            return
        uploaded, width, height = image
        whole = Rect(0, 0, width, height)
        region = whole if source_rect is None else source_rect.clip(whole)
        if region.width <= 0 or region.height <= 0:
            return
        if self._view is not None:
            rect = self._view.rect(rect)
        red, green, blue = (color.r, color.g, color.b) if color else (255, 255, 255)
        self._gpu.quad(
            uploaded,
            rect.x + rect.width / 2, rect.y + rect.height / 2,
            rect.width / 2, rect.height / 2,
            region.x, region.y, region.width, region.height, 0.0,
            red, green, blue, 255,
        )  # fmt: skip

    def get_text_size(
        self,
        text: str,
        size: int,
        *,
        bold: bool = False,
        italic: bool = False,
        font: Font | None = None,
    ) -> tuple[int, int]:
        """Calculate the width and height of a string."""
        width, height = self._frame.font(size, bold, italic, font).size(text)
        return (int(width), int(height))

    def get_line_height(self, size: int, *, font: Font | None = None) -> int:
        """Return the font's own line advance, leading included."""
        return int(self._frame.font(size, face=font).line_height)

    def push_clip(self, rect: Rect) -> None:
        """Restrict drawing to `rect`, intersected with any active clip."""
        self._apply_clip(self._clips.push(rect))

    def pop_clip(self) -> None:
        """Undo the most recent `push_clip()`."""
        self._apply_clip(self._clips.pop())

    def _on_screen(self, clip: Rect | None) -> Rect | None:
        """Where a clip region is on the screen, never past the view's area."""
        if self._view is None:
            return clip
        if clip is None:
            return self._view.area
        return self._view.rect(clip).clip(self._view.area)

    def _apply_clip(self, clip: Rect | None) -> None:
        rect = self._on_screen(clip)
        if rect is None:
            self._gpu.clear_scissor()
        else:
            self._gpu.set_scissor(rect.x, rect.y, rect.width, rect.height)

    def resize(self, width: int, height: int) -> None:
        """Nothing to store: the UI draws into the world's own target."""

    def present(self) -> None:
        """Finish the UI pass, dropping any clip a widget failed to pop."""
        if self._clips.depth:
            if not self._warned_about_clips:
                self._warned_about_clips = True
                logger.warning(
                    f"{self._clips.depth} UI clip region(s) were pushed and never "
                    f"popped. The clip is reset at the end of each frame; pair "
                    f"every push_clip() with a pop_clip(). Reported once."
                )
            self._apply_clip(self._clips.clear())
