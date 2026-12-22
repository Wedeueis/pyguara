"""`IRenderer` on wgpu: the world renderer.

Every call pushes one primitive into the native frame; nothing is drawn until
the window presents. It matches the pygame renderer pixel for pixel where that
is possible. pygame names a pixel by its top-left corner and the GPU rasterises
through pixel centres, so a circle at pygame's `(x, y)` is drawn about
`(x + 0.5, y + 0.5)`. With `display.smooth_shapes`, circles and lines are drawn
exactly where asked, with soft edges, and do not match.
"""

from __future__ import annotations

import math
from typing import Any

from pyguara.common.types import Color, Rect, Vector2
from pyguara.graphics.backends.wgpu.frame import GpuFrame
from pyguara.graphics.types import RenderBatch, RowBatch, ShapeBatch
from pyguara.log import get_logger
from pyguara.resources.font import Font
from pyguara.resources.types import Texture

logger = get_logger(__name__)


def _smooth(texture: object) -> bool:
    """Whether a texture's meta asked for bilinear filtering.

    `ImageTexture.smooth` (or `PygameTexture.smooth`), set by the loader
    from `TextureMeta.filter`. Anything else -- a bare surface, a texture
    from a factory -- draws nearest, as pygame scales.
    """
    return getattr(texture, "smooth", False) is True


def _turns(batch: RenderBatch) -> list[float] | None:
    """Each sprite's rotation in degrees, the camera's included, or None."""
    if not batch.turn:
        return batch.rotations if batch.transforms_enabled else None
    if not batch.transforms_enabled:
        return [batch.turn] * len(batch.destinations)
    return [
        batch.turn + (batch.rotations[i] if i < len(batch.rotations) else 0.0)
        for i in range(len(batch.destinations))
    ]


def _settle(center: float, drawn: float) -> float:
    """Nudge a centre whose image's edges fall exactly between two pixels.

    An odd-sized image centred on a whole pixel is such a one, and which
    texel its pixels show would be decided by rounding error. `settle` in
    `rust/src/gpu.rs` is the same.
    """
    edge = center - abs(drawn) / 2
    if abs(edge - math.floor(edge) - 0.5) < 1e-3:
        return center + 1 / 64
    return center


class WgpuRenderer:
    """Renderer backend that draws through the native wgpu frame."""

    def __init__(self, frame: GpuFrame) -> None:
        """Draw into a frame.

        Args:
            frame: The frame shared with the window and the UI renderer.
        """
        self._frame = frame
        self._gpu = frame.gpu
        # The size the world is drawn at. Not the window's: with
        # `keep_aspect` the game renders at its configured size and the
        # graph scales that into the window, whose size the graph gives the
        # main target (`GraphicsDevice.resize_screen`).
        self._size = (int(frame.gpu.width), int(frame.gpu.height))
        self._warned_material = False
        self._shapes: int | None = None
        # Compiled materials, by the identity of their `SpriteShader`; the
        # shader is held too, so its id cannot be reused while cached.
        self._materials: dict[int, tuple[object, int]] = {}

    @property
    def width(self) -> int:
        """Get the width the world is rendered at."""
        return self._size[0]

    @property
    def height(self) -> int:
        """Get the height the world is rendered at."""
        return self._size[1]

    def begin_frame(self) -> None:
        """Prepare for a new frame. Nothing to do: the window owns the frame."""

    def end_frame(self) -> None:
        """Finish a frame. Nothing to do: the window presents it."""

    def clear(self, color: Color) -> None:
        """Clear the target, or the current viewport, with a colour."""
        self._gpu.clear(color.r, color.g, color.b, 255)

    def set_viewport(self, viewport: Rect) -> None:
        """Restrict drawing to a region."""
        self._gpu.set_scissor(
            int(viewport.x), int(viewport.y), int(viewport.width), int(viewport.height)
        )

    def reset_viewport(self) -> None:
        """Draw to the whole target again."""
        self._gpu.clear_scissor()

    def draw_rect(self, rect: Rect, color: Color, width: int = 0) -> None:
        """Draw a rectangle primitive, filled or outlined."""
        if color.a == 0:
            return
        if width > 0:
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
        """Draw a circle primitive, filled or as a ring."""
        self._frame.circle(center.x, center.y, radius, width, color)

    def draw_line(
        self, start: Vector2, end: Vector2, color: Color, width: int = 1
    ) -> None:
        """Draw a line primitive."""
        self._frame.line((start.x, start.y), (end.x, end.y), width, color)

    def draw_rects(self, rows: Any) -> None:
        """Draw one rectangle per row, as `draw_rect` would, in one call.

        See `pyguara.graphics.primitives` for the columns.
        """
        from pyguara.graphics.primitives import RECT_COLUMNS, as_rows

        self._gpu.rects(as_rows(rows, RECT_COLUMNS).tobytes())

    def draw_circles(self, rows: Any) -> None:
        """Draw one circle per row, as `draw_circle` would, in one call.

        See `pyguara.graphics.primitives` for the columns.
        """
        from pyguara.graphics.primitives import CIRCLE_COLUMNS, as_rows

        self._gpu.circles(as_rows(rows, CIRCLE_COLUMNS).tobytes())

    def draw_lines(self, rows: Any) -> None:
        """Draw one line per row, as `draw_line` would, in one call.

        See `pyguara.graphics.primitives` for the columns.
        """
        from pyguara.graphics.primitives import LINE_COLUMNS, as_rows

        self._gpu.lines(as_rows(rows, LINE_COLUMNS).tobytes())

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
        if not text or color.a == 0:
            return
        run = self._frame.text(text, size, face=font)
        if run is None:
            return
        texture, width, height = run
        self._gpu.quad(
            texture,
            int(position.x) + width / 2, int(position.y) + height / 2,
            width / 2, height / 2,
            0, 0, width, height, 0.0,
            color.r, color.g, color.b, color.a,
        )  # fmt: skip

    def draw_texture(
        self,
        texture: Texture,
        destination: Vector2,
        rotation: float = 0.0,
        scale: Vector2 = Vector2(1, 1),
    ) -> None:
        """Draw a single texture, centred on `destination`.

        Honours `rotation` in degrees and `scale`, and treats a negative
        scale on either axis as a flip, as `IRenderer.draw_texture` says.
        """
        image = self._frame.image(texture, _smooth(texture))
        if image is None:
            return
        uploaded, width, height = image
        # Rounded to whole pixels and never below one, as the pygame
        # backend scales, so a sprite is the same size on both.
        half_width = max(1, round(width * abs(scale.x))) / 2
        half_height = max(1, round(height * abs(scale.y))) / 2
        self._gpu.quad(
            uploaded,
            int(destination.x), int(destination.y),
            -half_width if scale.x < 0 else half_width,
            -half_height if scale.y < 0 else half_height,
            0, 0, width, height, rotation,
            255, 255, 255, 255,
        )  # fmt: skip

    def render_batch(self, batch: RenderBatch) -> None:
        """Draw many instances of one texture, in one native call.

        Places sprites as the pygame backend does: a destination is the
        centre of the sprite's image when `batch.centered`, and otherwise the
        top-left corner of its box, which bounds it after turning. A centred
        sprite is drawn at its exact size and place, not on whole pixels.
        The per-sprite arithmetic is
        `NativeGpu.sprites`; `sprites_one_by_one` below is the same thing
        a sprite at a time, kept as the reference it is tested against.
        """
        image = self._frame.image(batch.texture, _smooth(batch.texture))
        if image is None:
            return
        material = self._use_material(batch)
        transforms = batch.transforms_enabled
        self._gpu.sprites(
            image[0],
            batch.destinations,
            [
                None if r is None else (r.x, r.y, r.width, r.height)
                for r in batch.source_rects
            ]
            if batch.source_rects_enabled
            else None,
            _turns(batch),
            batch.scales if transforms else None,
            batch.colors if batch.colors_enabled else None,
            batch.centered,
            batch.zoom,
            batch.additive,
        )
        if material:
            self._gpu.clear_material()

    def render_rows(self, batch: RowBatch) -> None:
        """Draw a table's rows of one texture, in one native call.

        The same sprites as `render_batch` of `batch.as_render_batch()`.
        """
        image = self._frame.image(batch.texture, _smooth(batch.texture))
        if image is None:
            return
        material = self._use_material(batch)
        self._gpu.table_rows(batch.rows, batch.run, image[0], batch.additive)
        if material:
            self._gpu.clear_material()

    def _use_material(self, batch: RenderBatch | RowBatch) -> bool:
        """Set the batch's material for the sprites about to be pushed.

        Returns:
            Whether one was set, so the caller clears it afterwards.

        Raises:
            ValueError: If the material's shader samples a texture and the
                material has none.
        """
        material = batch.material
        if material is None:
            return False
        shader = material.shader
        found = self._materials.get(id(shader))
        if found is None:
            effect = self._gpu.create_material(
                shader.wgsl_source(), shader.uniform_bytes, shader.texture
            )
            found = (shader, effect)
            self._materials[id(shader)] = found
        texture = None
        if shader.texture:
            image = self._frame.image(material.texture, _smooth(material.texture))
            if image is None:
                raise ValueError(
                    f"material '{shader.name}' samples a texture, and has none"
                )
            texture = image[0]
        self._gpu.set_material(found[1], shader.pack(material.uniforms), texture)
        return True

    def render_shapes(self, batch: ShapeBatch) -> None:
        """Draw many primitives of one kind in one instanced call.

        The rows are `shape.vert`'s instance layout already, so they go to
        the GPU as they are. Drawn in order with everything pushed around
        them, into whatever target is current. See `shapes.py` for whose
        conventions these follow, and why.
        """
        import numpy as np

        from pyguara.graphics.backends.wgpu.shapes import SHAPES
        from pyguara.graphics.pipeline.passes.light_pass import projection

        if not batch.instances:
            return
        if self._shapes is None:
            self._shapes = self._gpu.create_effect(
                SHAPES.wgsl_source(), 0, SHAPES.uniform_bytes, list(SHAPES.floats)
            )
        rows = np.asarray(batch.instances, dtype="<f4")
        width, height = self._gpu.current_size
        self._gpu.instanced(
            self._shapes,
            self._gpu.current_target,
            rows.tobytes(),
            len(rows),
            SHAPES.pack(
                {
                    "u_projection": projection(width, height),
                    "u_smooth": 1.0 if self._gpu.smooth_shapes else 0.0,
                }
            ),
            2,  # alpha, as every shape is blended
        )

    def resize(self, width: int, height: int) -> None:
        """Adopt the size the world is rendered at.

        The world draws into the render graph's buffer, which the graph
        sizes; the main target is the window, which the graph sizes too
        (`GraphicsDevice.resize_screen`). Resizing it here to the render
        size shrank the window's own target whenever the two differed --
        a letterboxed window -- and the editor, drawn over the whole window,
        was cut to the game's frame.

        Args:
            width: The new width in pixels.
            height: The new height in pixels.
        """
        # Minimising reports zero, and a renderer believing it would divide
        # by it.
        if width <= 0 or height <= 0:
            return
        self._size = (width, height)

    def present(self) -> None:
        """Present the frame. Nothing to do: the window presents it."""


def sprites_one_by_one(frame: GpuFrame, batch: RenderBatch) -> None:
    """`WgpuRenderer.render_batch`, one `quad` call per sprite.

    The reference the native path is held to; nothing in the engine draws
    with it.

    Args:
        frame: The frame to draw into.
        batch: The sprites. `additive` is not supported.
    """
    image = frame.image(batch.texture)
    if image is None:
        return
    texture, full_width, full_height = image
    regions = batch.source_rects if batch.source_rects_enabled else ()
    turns = _turns(batch) or ()
    scales = batch.scales if batch.transforms_enabled else ()
    colors = batch.colors if batch.colors_enabled else ()

    for index, (x, y) in enumerate(batch.destinations):
        region = regions[index] if regions else None
        if region is None:
            source_x, source_y = 0, 0
            width, height = full_width, full_height
        else:
            source_x, source_y = int(region.x), int(region.y)
            width, height = int(region.width), int(region.height)
        turn = turns[index] if index < len(turns) else 0.0
        scale_x, scale_y = scales[index] if index < len(scales) else (1.0, 1.0)
        drawn_width = width * scale_x * batch.zoom
        drawn_height = height * scale_y * batch.zoom
        if not batch.centered:
            drawn_width = float(int(drawn_width))
            drawn_height = float(int(drawn_height))
            box_width, box_height = abs(drawn_width), abs(drawn_height)
            if turn != 0.0:
                radians = math.radians(turn)
                cos, sin = abs(math.cos(radians)), abs(math.sin(radians))
                # pygame turns first and scales the turned box; the box that
                # bounds the result is what the destination anchors. Its size
                # ignores the sign: a negative scale flips the image inside
                # the box, not the box.
                box_width = (width * cos + height * sin) * (abs(drawn_width) / width)
                box_height = (width * sin + height * cos) * (abs(drawn_height) / height)
            x, y = x + box_width / 2, y + box_height / 2
        elif turn == 0.0:
            x, y = _settle(x, drawn_width), _settle(y, drawn_height)
        color = colors[index] if index < len(colors) else (255, 255, 255, 255)
        frame.gpu.quad(
            texture, x, y, drawn_width / 2, drawn_height / 2,
            source_x, source_y, width, height, turn, *color,
        )  # fmt: skip
