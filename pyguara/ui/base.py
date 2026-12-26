"""Base UI Component classes."""

from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from pyguara.common.types import Rect, Vector2
from pyguara.graphics.protocols import UIRenderer
from pyguara.ui.theme import get_theme
from pyguara.ui.types import UIElementState, UIEventType

if TYPE_CHECKING:
    from pyguara.ui.constraints import LayoutConstraints, Padding
    from pyguara.ui.theme import UITheme


@runtime_checkable
class TextInsertable(Protocol):
    """A widget that accepts composed text.

    An optional capability, tested with `isinstance`, rather than a `text`
    parameter added to `UIElement.handle_event()`. Widening that signature
    would break every widget -- in this engine and in any game -- that
    already implements the three-argument form, and only text fields have
    any use for it.

    Same shape as the storage capabilities in `pyguara/persistence`: the
    base contract stays minimal and a widget opts in.
    """

    def insert_text(self, text: str) -> bool:
        """Insert composed text.

        Args:
            text: The text the platform produced, after layout, modifiers
                and IME composition.

        Returns:
            True if anything was inserted.
        """
        ...


@runtime_checkable
class KeyboardEditable(Protocol):
    """A widget that needs the modifier keys held with a keypress.

    An optional capability, tested with `isinstance`, like
    `TextInsertable` and `Scrollable`; `UIElement.handle_event()` keeps
    its three-argument form.

    Only presses route here. A release arrives as `UIEventType.KEY_UP`
    through `handle_event`.
    """

    def handle_key(self, key_code: int, modifiers: frozenset[int]) -> bool:
        """Handle a key press, with the modifiers held at the time.

        Args:
            key_code: The physical key, as `pyguara.input.keys` spells it.
            modifiers: The modifiers held, as `keys.MOD_SHIFT`,
                `keys.MOD_CTRL`, `keys.MOD_ALT` and `keys.MOD_GUI`.

        Returns:
            True if the key was consumed, which stops `UIManager` from
            treating it as focus traversal.
        """
        ...


@runtime_checkable
class Scrollable(Protocol):
    """A widget that can scroll its own contents.

    An optional capability, tested with `isinstance`;
    `UIElement.handle_event()` keeps its three-argument form.

    `UIManager` routes a wheel event by hit-testing the cursor and walking
    up from whatever is under it to the nearest `Scrollable`, so a wheel
    over a button inside a list scrolls the list.
    """

    def scroll_by(self, dx: float, dy: float) -> bool:
        """Scroll by a delta, in wheel notches.

        Args:
            dx: Horizontal notches, positive to the right.
            dy: Vertical notches, positive away from the user.

        Returns:
            True if anything actually moved. False lets the manager keep
            walking up -- a list already at its end should not swallow the
            wheel from the page it sits on.
        """
        ...


NOWHERE = Vector2(-1_000_000, -1_000_000)
"""Where the pointer is for an element that cannot be pointed at.

What a scroll view tells the children it has clipped away, and a manager the
elements behind a modal, so that they stop looking hovered or held.
"""

_POINTER_EVENTS = frozenset(
    {UIEventType.MOUSE_MOVE, UIEventType.MOUSE_DOWN, UIEventType.MOUSE_UP}
)


class UIElement(ABC):
    """Base class for all UI components.

    Attributes:
        blocks_pointer: Whether a click on it stays out of the game behind,
            as on a panel's background. A focusable element, or one with an
            `on_click`, always takes its clicks.
    """

    blocks_pointer: bool = False

    def __init__(
        self,
        position: Vector2,
        size: Vector2,
        visible: bool = True,
    ) -> None:
        """Initialize the UI element."""
        # Use Engine Types, not Pygame Types
        self.rect = Rect(int(position.x), int(position.y), int(size.x), int(size.y))
        self._visible = visible
        self.enabled = True

        self.state = UIElementState.NORMAL
        self.parent: UIElement | None = None
        self.children: list[UIElement] = []

        # Layout
        self.constraints: LayoutConstraints | None = None
        self._natural_size = Vector2(self.rect.width, self.rect.height)
        self._constrained_size: tuple[int, int] | None = None
        self.padding: Padding | None = None

        # Whether keyboard traversal can land on this element. Off by
        # default: a container, a label or a decorative panel is not a stop
        # on the Tab ring, and opting in is a smaller thing to get right
        # than opting every layout box out.
        self.focusable = False

        # Callbacks
        self.on_click: Callable[[UIElement], None] | None = None

        # Whether the focus ring is currently on this element. Kept apart
        # from `state` because focus outlives a hover: a focused button the
        # mouse then passes over must go back to looking focused when the
        # cursor leaves, not to looking idle.
        self._focused = False

        # Whether that focus should actually be *painted*. Set on keyboard
        # traversal (Tab, arrows) and cleared on a mouse click or a
        # programmatic `set_focus()` -- the standard focus-visible split.
        # `state` still becomes FOCUSED either way, since the element *is*
        # focused and still gets the keyboard; this only gates the ring a
        # component draws for it. Without the split, every button a mouse
        # user last clicked -- and the one a screen pre-focuses on build,
        # before any key was ever pressed -- sat under a bright outline
        # nobody asked to see.
        self.focus_visible = False

        # Set by `UIManager.add_element` on a root, so an element can tell
        # the manager its layout is stale -- a label whose text changed is
        # a different width, and nothing else can see that.
        self._manager: Any | None = None

    @property
    def visible(self) -> bool:
        """Whether this element and its subtree are drawn and hit-tested."""
        return self._visible

    @visible.setter
    def visible(self, value: bool) -> None:
        """Show or hide this element, invalidating the layout if it changed.

        A container skips invisible children when it stacks, so hiding one
        moves its siblings.

        Args:
            value: True to show.
        """
        if value == self._visible:
            return
        self._visible = value
        self.invalidate_layout()

    @property
    def theme(self) -> "UITheme":
        """The active global theme.

        Looked up live on every access rather than captured at construction,
        so `set_theme()` re-skins elements that already exist.
        """
        return get_theme()

    @abstractmethod
    def render(self, renderer: UIRenderer) -> None:
        """Draw the element using the abstract renderer."""
        pass

    def measure(self, renderer: UIRenderer) -> None:
        """Recompute this element's own size, if it depends on renderer state.

        No-op by default -- most elements have a fixed size. Override to set
        `self.rect.width`/`height` from renderer-measured content (e.g. text),
        called both by `render()` (so a standalone element still sizes itself
        before drawing) and by a parent container's `layout()` (so sibling
        stacking math sees the real size, not a placeholder).
        """
        pass

    def update(self, dt: float) -> None:
        """Process animations or logic."""
        for child in self.children:
            if child.visible:
                child.update(dt)

    def handle_event(
        self, event_type: UIEventType, position: Vector2, button: int = 0
    ) -> bool:
        """Process generic input event.

        Args:
            event_type: The type of UI event (mouse, focus, etc.).
            position: The position of the event in screen coordinates.
            button: The mouse button number (1=left, 2=middle, 3=right).

        Returns:
            True if the event was consumed by this element or its children.

        Example:
            >>> element.handle_event(UIEventType.MOUSE_DOWN, Vector2(100, 50), 1)
            True
        """
        if not self.visible or not self.enabled:
            return False

        inside = position
        if event_type in _POINTER_EVENTS:
            inside = self._pointer_for_children(event_type, position)

        # Motion reaches *every* child, and a click only the first that
        # takes it. A click is exclusive -- one press, one button -- but
        # hover is a fact about where the cursor is, which every element
        # needs to hear whether or not it is the one under it. Stopping
        # motion at the first consumer left the element the cursor just
        # came *off* believing it was still hovered, so two neighbouring
        # buttons both sat lit until the cursor landed on empty space.
        if event_type == UIEventType.MOUSE_MOVE:
            consumed = False
            for child in reversed(self.children):
                consumed |= child.handle_event(event_type, inside, button)
            return self._process_input(event_type, position, button) or consumed

        # 1. Bubbling: Children get first dibs (reverse order for z-index)
        for child in reversed(self.children):
            if child.handle_event(event_type, inside, button):
                return True

        # 2. Self Processing
        return self._process_input(event_type, position, button)

    def _pointer_for_children(
        self, event_type: UIEventType, position: Vector2
    ) -> Vector2:
        """Return where the pointer is, as this element's children see it.

        `position`, unless the element hides part of its children.
        """
        return position

    def shows_children_at(self, position: Vector2) -> bool:
        """Whether a child under `position` can be seen there, and so clicked.

        False outside a viewport that clips its contents.
        """
        return True

    @property
    def takes_clicks(self) -> bool:
        """Whether a click on this element is for it, and not for what is behind.

        A layout box and a label let a click through.
        """
        return self.blocks_pointer or self.focusable or self.on_click is not None

    def contains(self, position: Vector2) -> bool:
        """Whether `position` is inside this element's rect, edges included."""
        return (
            self.rect.x <= position.x <= self.rect.x + self.rect.width
            and self.rect.y <= position.y <= self.rect.y + self.rect.height
        )

    def set_focused(self, focused: bool, *, visible: bool = False) -> None:
        """Mark this element as holding (or losing) the focus ring.

        `UIElementState.FOCUSED` was read by `Button`, `Checkbox` and the
        design-system components long before anything assigned it, so Tab
        moved the ring invisibly. This is what assigns it.

        Args:
            focused: Whether the ring is now on this element.
            visible: Whether a component should actually *paint* the ring
                for it. Ignored when `focused` is False -- losing focus
                always clears visibility too.
        """
        self._focused = focused
        self.focus_visible = visible and focused
        if self.state not in (UIElementState.PRESSED, UIElementState.HOVERED):
            self.state = self._resting_state()

    def activate(self) -> None:
        """Do what a click does. Enter, Space and a pad's A call it on the focus."""
        if self.on_click is not None:
            self.on_click(self)

    def set_enabled(self, enabled: bool) -> None:
        """Enable or disable the element, and show it.

        Args:
            enabled: Whether the element accepts input.
        """
        self.enabled = enabled
        self.state = self._resting_state()

    def _resting_state(self) -> UIElementState:
        """Return the state for an element neither hovered nor held."""
        if not self.enabled:
            return UIElementState.DISABLED
        if self._focused:
            return UIElementState.FOCUSED
        return UIElementState.NORMAL

    def invalidate_layout(self) -> None:
        """Tell the manager this element's layout is stale.

        Walks up to the root, since the manager only knows about roots. A
        no-op for an element that is not in a manager.
        """
        element: UIElement = self
        while element.parent is not None:
            element = element.parent
        if element._manager is not None:
            element._manager.invalidate_layout()

    def _process_input(
        self, event_type: UIEventType, position: Vector2, button: int
    ) -> bool:
        """Perform internal input logic (e.g. click detection)."""
        contains = self.contains(position)

        if event_type == UIEventType.MOUSE_MOVE:
            if contains:
                if self.state != UIElementState.PRESSED:
                    self.state = UIElementState.HOVERED
                return True  # Consume hover
            else:
                if self.state == UIElementState.HOVERED:
                    self.state = self._resting_state()

        elif event_type == UIEventType.MOUSE_DOWN:
            if contains and button == 1 and self.takes_clicks:
                self.state = UIElementState.PRESSED
                return True  # Consume click

        elif event_type == UIEventType.MOUSE_UP:
            if self.state == UIElementState.PRESSED:
                if contains:
                    self.state = UIElementState.HOVERED
                    self.activate()
                else:
                    self.state = self._resting_state()
                return True

        return False

    def add_child(self, child: "UIElement") -> None:
        """Add a child element to this container."""
        child.parent = self
        self.children.append(child)

    def hit_test(self, position: Vector2) -> "UIElement":
        """Return the deepest visible, enabled descendant under `position`.

        Front-to-back, in the order `handle_event()` offers an event, and
        like it reaching a child that sticks out of its parent. It finds a
        label as readily as a button; `click_target()` finds what a click
        there is for.

        Args:
            position: The point to test, in the same space as `self.rect`.

        Returns:
            The deepest matching descendant, or `self` if none of this
            element's children contain the point.
        """
        if not self.shows_children_at(position):
            return self
        for child in reversed(self.children):
            if not child.visible or not child.enabled:
                continue
            hit = child.hit_test(position)
            if hit is not child or child.contains(position):
                return hit
        return self

    def click_target(self, position: Vector2) -> "UIElement | None":
        """Return the element a click at `position` is for, or None.

        Args:
            position: The point to test, in the same space as `self.rect`.

        Returns:
            This element or a descendant whose `takes_clicks` is true, the
            front-most and deepest one.
        """
        if not self.visible or not self.enabled:
            return None
        if self.shows_children_at(position):
            for child in reversed(self.children):
                target = child.click_target(position)
                if target is not None:
                    return target
        return self if self.takes_clicks and self.contains(position) else None

    def layout(self, available_rect: Rect, renderer: UIRenderer) -> None:
        """Resolve this element's rect, then its children's, for one frame.

        `UIManager` runs this over every root before rendering, and again
        after a window resize or `UIManager.invalidate_layout()`.
        `available_rect` is the screen for a root element and the parent's
        content rect for a child.

        The default measures the element, applies its `constraints` against
        `available_rect`, then lays each visible child out inside this
        element's content rect. Containers that position their own children
        override this.

        Args:
            available_rect: The rectangle this element may lay itself out in.
            renderer: Passed to `measure()` so text-sized elements report a
                real size before constraint math reads it.
        """
        self.measure(renderer)
        self.constrain(available_rect)

        content = self.get_content_rect()
        for child in self.children:
            if child.visible:
                child.layout(content, renderer)

    def constrain(self, available_rect: Rect) -> None:
        """Apply this element's `constraints`, if it has any, to its rect.

        Args:
            available_rect: What the constraints are relative to.

        Raises:
            ValueError: If the constraints keep the aspect ratio of an
                element that has no width or no height.
        """
        if self.constraints is None:
            return
        size = (self.rect.width, self.rect.height)
        # A size other than the one set here last is a new shape to keep.
        # Otherwise the ratio of rounded sizes would drift as it is reapplied.
        if size != self._constrained_size:
            self._natural_size = Vector2(*size)
        self.rect = self.constraints.apply(
            self.rect, available_rect, aspect=self._natural_size
        )
        self._constrained_size = (self.rect.width, self.rect.height)

    def place(self, rect: Rect, renderer: UIRenderer) -> None:
        """Take the rect a container worked out, and lay out what is inside.

        For a container that positions its own children. It has applied the
        child's `constraints` already, so they are not applied again.

        Args:
            rect: The element's new rect.
            renderer: As for `layout()`.
        """
        self.rect = Rect(rect.x, rect.y, rect.width, rect.height)
        held, self.constraints = self.constraints, None
        try:
            self.layout(rect, renderer)
        finally:
            self.constraints = held
        if not self.children:
            # A label measures itself back to the width of its text.
            self.rect = Rect(rect.x, rect.y, rect.width, rect.height)

    def get_content_rect(self) -> Rect:
        """Get the rectangle for content area (rect minus padding).

        Returns:
            Content rectangle accounting for padding
        """
        if self.padding:
            return Rect(
                self.rect.x + self.padding.left,
                self.rect.y + self.padding.top,
                self.rect.width - self.padding.horizontal_total,
                self.rect.height - self.padding.vertical_total,
            )
        return self.rect
