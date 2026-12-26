"""Progress indicator."""

from pyguara.common.types import Color, Rect, Vector2
from pyguara.graphics.protocols import UIRenderer
from pyguara.ui.components.widget import Widget


class ProgressBar(Widget):
    """Visualizes progress 0.0 to 1.0."""

    def __init__(
        self,
        position: Vector2,
        size: Vector2 = Vector2(200, 20),
        value: float = 0.5,
        fill_color: Color | None = None,
        bg_color: Color | None = None,
    ) -> None:
        """Initialize the progress bar.

        `fill_color`/`bg_color` default to the active theme, resolved at
        render time so a later `set_theme()` is honoured.
        """
        super().__init__(position, size)
        self.value = max(0.0, min(1.0, value))
        self.fill_color = fill_color
        self.bg_color = bg_color

    def set_value(self, value: float) -> None:
        """Update the progress value (clamped 0.0-1.0)."""
        self.value = max(0.0, min(1.0, value))

    def render(self, renderer: UIRenderer) -> None:
        """Render the progress bar."""
        # The track reads as cut into the surface rather than sitting on it.
        radius = self.theme.borders.radius
        renderer.draw_rect(
            self.rect,
            self.bg_color or self.theme.colors.surface_inset,
            border_radius=radius,
        )

        self._render_fill(renderer, radius)

        # The edge last, so the fill does not cover it.
        renderer.draw_rect(
            self.rect, self.theme.colors.edge_strong, width=1, border_radius=radius
        )

    def _render_fill(self, renderer: UIRenderer, radius: int) -> None:
        """Draw the filled part of the track, in the track's own shape."""
        fill_width = int(self.rect.width * self.value)
        if fill_width <= 0:
            return
        fill = Rect(self.rect.x, self.rect.y, fill_width, self.rect.height)
        color = self.fill_color or self.theme.colors.action_secondary
        if radius <= 0:
            renderer.draw_rect(fill, color)
            return
        # The whole track, cut off where the value is: rounding the fill itself
        # would round its leading edge, and bulge past the track when short.
        renderer.push_clip(fill)
        try:
            renderer.draw_rect(self.rect, color, border_radius=radius)
        finally:
            renderer.pop_clip()
