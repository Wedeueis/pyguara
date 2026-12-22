"""Boolean toggle component."""

from collections.abc import Callable

from pyguara.common.types import Rect, Vector2
from pyguara.graphics.protocols import UIRenderer
from pyguara.ui.components.widget import Widget
from pyguara.ui.types import UIElementState, UIEventType, text_style


class Checkbox(Widget):
    """Clickable toggle box."""

    def __init__(self, label: str, position: Vector2, checked: bool = False) -> None:
        """Initialize the checkbox."""
        super().__init__(position, Vector2(20, 20))  # Fixed box size
        self.focusable = True
        self.label = label
        self.checked = checked
        self.box_size = 20
        self.label_spacing = 5

        # Fired only on a real toggle, so a settings screen can react
        # instead of comparing `checked` against a remembered copy.
        self.on_change: Callable[[bool], None] | None = None

    def set_checked(self, checked: bool) -> None:
        """Set the state, firing `on_change` if it moved.

        Args:
            checked: The new state.
        """
        if checked == self.checked:
            return
        self.checked = checked
        if self.on_change is not None:
            self.on_change(checked)

    def toggle(self) -> None:
        """Flip the state, firing `on_change`."""
        self.set_checked(not self.checked)

    def measure(self, renderer: UIRenderer) -> None:
        """Recompute total width (box + label) from the label's text size."""
        text_w, _ = renderer.get_text_size(
            self.label, 16, **text_style(self.theme.fonts)
        )
        self.rect.width = self.box_size + self.label_spacing + text_w

    def render(self, renderer: UIRenderer) -> None:
        """Render the checkbox and label."""
        self.measure(renderer)

        # 1. Draw Box
        box_rect = Rect(self.rect.x, self.rect.y, self.box_size, self.box_size)
        colors = self.theme.colors
        bg_color = colors.surface_inset

        if self.state == UIElementState.HOVERED:
            # Towards the raised surface rather than by a flat +20 per
            # channel, which washed out on a light theme and did nothing
            # on a dark one near white.
            bg_color = bg_color.lerp(colors.surface_raised, 0.6)

        radius = self.theme.borders.radius
        renderer.draw_rect(box_rect, bg_color, border_radius=radius)
        focused_and_visible = (
            self.state == UIElementState.FOCUSED and self.focus_visible
        )
        renderer.draw_rect(
            box_rect,
            colors.focus_ring if focused_and_visible else colors.edge,
            width=1,
            border_radius=radius,
        )

        # 2. Draw Check (Inner Box)
        if self.checked:
            inner_size = 10
            offset = (self.box_size - inner_size) // 2
            check_rect = Rect(
                self.rect.x + offset, self.rect.y + offset, inner_size, inner_size
            )
            renderer.draw_rect(check_rect, self.theme.colors.action_secondary)

        # 3. Draw Label text
        text_pos = Vector2(
            self.rect.x + self.box_size + self.label_spacing, self.rect.y
        )
        renderer.draw_text(
            self.label,
            text_pos,
            self.theme.colors.text_body,
            16,
            **text_style(self.theme.fonts),
        )

    def activate(self) -> None:
        """Flip the box, as a click does."""
        self.toggle()
        super().activate()

    def _process_input(
        self, event_type: UIEventType, position: Vector2, button: int
    ) -> bool:
        # Standard input processing + toggle logic
        consumed = super()._process_input(event_type, position, button)
        if (
            event_type == UIEventType.MOUSE_UP
            and self.state == UIElementState.HOVERED
            and consumed
        ):
            self.toggle()
        return consumed
