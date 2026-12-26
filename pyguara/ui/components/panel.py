"""Container background component."""

from pyguara.common.types import Color, Vector2
from pyguara.graphics.protocols import UIRenderer
from pyguara.ui.components.widget import Widget


class Panel(Widget):
    """A colored rectangle container."""

    blocks_pointer = True

    def __init__(
        self,
        position: Vector2,
        size: Vector2,
        color: Color | None = None,
        border_width: int = 1,
    ) -> None:
        """Initialize the panel."""
        super().__init__(position, size)
        self._color = color
        self.border_width = border_width

    def render(self, renderer: UIRenderer) -> None:
        """Render the panel, then the children on top of it."""
        self.render_face(renderer)
        for child in self.children:
            if child.visible:
                child.render(renderer)

    def render_face(self, renderer: UIRenderer) -> None:
        """Draw the panel's own background and border, without the children.

        Args:
            renderer: The UI renderer to draw through.
        """
        # A panel is a card sitting on the canvas, not the canvas itself --
        # `surface_card` is what separates it from the background behind it.
        bg_color = self._color or self.theme.colors.surface_card
        # A card lifts off the canvas, so it is one of the two stock
        # widgets that casts a shadow; the inset ones (text field, progress
        # track, checkbox box) are recessed and must not.
        self.draw_shadow(renderer)
        radius = self.theme.borders.radius
        renderer.draw_rect(self.rect, bg_color, width=0, border_radius=radius)

        renderer.draw_rect(
            self.rect,
            self.theme.colors.edge,
            width=self.border_width,
            border_radius=radius,
        )
