"""UI Manager and event integration."""

from pyguara.common.types import Rect, Vector2
from pyguara.events.dispatcher import EventDispatcher
from pyguara.events.input import MouseWheelEvent, TextInputEvent
from pyguara.graphics.protocols import UIRenderer
from pyguara.input import keys
from pyguara.input.events import (
    GamepadAxisEvent,
    GamepadButtonEvent,
    OnMouseEvent,
    OnRawKeyEvent,
)
from pyguara.input.types import GamepadAxis, GamepadButton
from pyguara.log import get_logger
from pyguara.ui.base import (
    KeyboardEditable,
    Scrollable,
    TextInsertable,
    UIElement,
)
from pyguara.ui.types import UIEventType, UILayer

logger = get_logger(__name__)

# Ahead of a game's own handlers, so they can see what the UI used.
_PRIORITY = 100

# What a pad's buttons are on a keyboard.
_PAD_KEYS = {
    GamepadButton.A: keys.RETURN,
    GamepadButton.DPAD_UP: keys.UP,
    GamepadButton.DPAD_DOWN: keys.DOWN,
    GamepadButton.DPAD_LEFT: keys.LEFT,
    GamepadButton.DPAD_RIGHT: keys.RIGHT,
}
_STICK_KEYS = {
    GamepadAxis.LEFT_STICK_X: (keys.LEFT, keys.RIGHT),
    GamepadAxis.LEFT_STICK_Y: (keys.UP, keys.DOWN),
}
_DIRECTIONS = {
    keys.UP: (0, -1),
    keys.DOWN: (0, 1),
    keys.LEFT: (-1, 0),
    keys.RIGHT: (1, 0),
}

# How far a stick is pushed to move the focus, and let go to move it again.
_STICK_ON, _STICK_OFF = 0.6, 0.4

# Seconds an arrow is held before the focus moves on by itself, and between moves.
_REPEAT_AFTER, _REPEAT_EVERY = 0.4, 0.12


class UIManager:
    """Manages the UI Scene Graph and routes engine events."""

    def __init__(self, dispatcher: EventDispatcher) -> None:
        """Initialize the UI manager and subscribe to input events."""
        # Roots by layer, each layer keeping the order things were added.
        # A flat list could not say "the HUD is under the pause menu" -- it
        # could only say "the HUD was added first", which stops being true
        # the moment a scene rebuilds it.
        self._layers: dict[int, list[UIElement]] = {}
        self._dispatcher = dispatcher
        self._focused_element: UIElement | None = None

        # Space the roots lay themselves out in. Seeded by Application via
        # set_screen_size(); a resize refreshes it. Layout is skipped while
        # this is degenerate (nothing has told us the screen size yet).
        self._screen_rect = Rect(0, 0, 0, 0)
        self._layout_dirty = True
        self._warned_no_screen = False

        # Where the cursor last was. `MouseWheelEvent` carries a delta and
        # no position -- SDL does not put one on a wheel event -- so the
        # only way to know which viewport the wheel belongs to is to
        # remember where the mouse is.
        self._cursor = Vector2.zero()

        # The arrow being held, by whatever holds it, and when it repeats.
        self._held_arrow: tuple[object, int] | None = None
        self._repeat_in = 0.0
        self._sticks: dict[tuple[int, GamepadAxis], int] = {}

        # Subscribe to Engine Input Events
        first = self._dispatcher.subscribe
        first(OnMouseEvent, self._on_mouse_event, priority=_PRIORITY)
        first(OnRawKeyEvent, self._on_key_event, priority=_PRIORITY)
        first(GamepadButtonEvent, self._on_gamepad_button, priority=_PRIORITY)
        first(GamepadAxisEvent, self._on_gamepad_axis, priority=_PRIORITY)
        self._dispatcher.subscribe(TextInputEvent, self._on_text_input)
        self._dispatcher.subscribe(MouseWheelEvent, self._on_wheel_event)

    def add_element(self, element: UIElement, layer: int = UILayer.CONTENT) -> None:
        """Add a root-level UI element to `layer`.

        Args:
            element: The root to add.
            layer: Which band it belongs to. Higher draws later and is hit
                first. `UILayer` names the four the engine expects.
        """
        self._layers.setdefault(int(layer), []).append(element)
        element._manager = self
        self._layout_dirty = True

    def remove_element(self, element: UIElement) -> bool:
        """Remove a root element, whichever layer it is in.

        Args:
            element: The root to remove.

        Returns:
            True if it was there.
        """
        for roots in self._layers.values():
            if element in roots:
                roots.remove(element)
                element._manager = None
                if self._focused_element is element:
                    self.set_focus(None)
                self._layout_dirty = True
                return True
        return False

    def clear(self, layer: int | None = None) -> None:
        """Drop every root element, or every root in one layer.

        Scene teardown is what this is for. Before it existed, every demo in
        the repository reached into the manager's private list to do the
        same thing.

        Args:
            layer: The layer to empty, or None for all of them.
        """
        if layer is None:
            targets = list(self._layers.values())
        else:
            targets = [self._layers.get(int(layer), [])]

        for roots in targets:
            for element in roots:
                element._manager = None
            roots.clear()

        if self._focused_element is not None and not any(
            self._focused_element in roots
            or self._is_descendant(root, self._focused_element)
            for roots in self._layers.values()
            for root in roots
        ):
            self.set_focus(None)
        self._layout_dirty = True

    def elements(self, layer: int | None = None) -> list[UIElement]:
        """Return the root elements, back to front.

        Args:
            layer: Restrict to one layer, or None for all of them.

        Returns:
            A snapshot list -- mutate the manager, not this.
        """
        if layer is not None:
            return list(self._layers.get(int(layer), []))
        return [element for _, element in self._ordered_roots()]

    def _ordered_roots(self) -> list[tuple[int, UIElement]]:
        """Every root as `(layer, element)`, back to front."""
        return [
            (layer, element)
            for layer in sorted(self._layers)
            for element in self._layers[layer]
        ]

    @staticmethod
    def _is_descendant(root: UIElement, element: UIElement) -> bool:
        """Whether `element` sits anywhere under `root`."""
        if root is element:
            return True
        return any(UIManager._is_descendant(child, element) for child in root.children)

    def set_screen_size(self, width: int, height: int) -> None:
        """Tell the UI the size of the surface its roots lay out against.

        `Application` calls it at startup and on every resize. It is the
        size the game renders at, which a letterbox makes smaller than the
        window's.
        """
        new_rect = Rect(0, 0, width, height)
        if new_rect == self._screen_rect:
            return
        self._screen_rect = new_rect
        self._layout_dirty = True

    def invalidate_layout(self) -> None:
        """Force a layout pass on the next render.

        Call after mutating something a layout depends on but the manager
        cannot see -- a label's text, an element's `visible` flag, a
        container's child list.
        """
        self._layout_dirty = True

    def update(self, dt: float) -> None:
        """Update all managed UI elements."""
        for _, element in self._ordered_roots():
            element.update(dt)
        if self._held_arrow is None:
            return
        self._repeat_in -= dt
        if self._repeat_in <= 0.0:
            self._repeat_in = _REPEAT_EVERY
            self._press(self._held_arrow[1])

    def render(self, renderer: UIRenderer) -> None:
        """Draw the entire UI stack using the abstract renderer."""
        if self._layout_dirty:
            self._run_layout(renderer)
            self._layout_dirty = False

        for _, element in self._ordered_roots():
            if element.visible:
                element.render(renderer)

    def _run_layout(self, renderer: UIRenderer) -> None:
        """Lay every root out against the current screen rect."""
        if self._screen_rect.width <= 0 or self._screen_rect.height <= 0:
            has_constraints = any(
                self._subtree_has_constraints(el) for _, el in self._ordered_roots()
            )
            if has_constraints and not self._warned_no_screen:
                logger.warning(
                    "UI layout skipped: screen size unknown. Call "
                    "UIManager.set_screen_size() before adding constrained "
                    "elements."
                )
                self._warned_no_screen = True
            return

        for _, element in self._ordered_roots():
            element.layout(self._screen_rect, renderer)

    @staticmethod
    def _subtree_has_constraints(element: UIElement) -> bool:
        """Report whether `element` or any descendant carries constraints."""
        if element.constraints is not None:
            return True
        return any(
            UIManager._subtree_has_constraints(child) for child in element.children
        )

    def set_focus(self, element: UIElement | None, *, visible: bool = False) -> None:
        """Set the focused element.

        Args:
            element: Element to focus, or None to clear focus.
            visible: Whether a component should paint a focus ring for it.
                False for a mouse click or a screen pre-focusing its first
                button on build -- neither is the keyboard asking to see
                where it is. Keyboard traversal (`_step_focus`) and the
                Enter/Space activation path are the only callers that pass
                `True`.
        """
        if self._focused_element is element:
            # Still update visibility: pressing Tab when only one
            # focusable element exists re-selects the same element, and
            # the ring has to appear even though nothing else changed.
            if element is not None:
                element.set_focused(True, visible=visible)
            return

        # Notify old element of focus lost
        if self._focused_element:
            self._focused_element.set_focused(False)
            self._focused_element.handle_event(UIEventType.FOCUS_LOST, Vector2(0, 0), 0)

        self._focused_element = element

        # Notify new element of focus gained
        if self._focused_element:
            self._focused_element.set_focused(True, visible=visible)
            self._focused_element.handle_event(
                UIEventType.FOCUS_GAINED, Vector2(0, 0), 0
            )

    @property
    def focused_element(self) -> UIElement | None:
        """Get the currently focused element."""
        return self._focused_element

    def _on_mouse_event(self, event: OnMouseEvent) -> None:
        """Handle engine mouse events and route them to UI elements."""
        # Map Engine Event -> UI Event Type
        if event.is_motion:
            event_type = UIEventType.MOUSE_MOVE
        elif event.is_down:
            event_type = UIEventType.MOUSE_DOWN
        else:
            event_type = UIEventType.MOUSE_UP

        # Convert tuple pos to Vector2
        pos = Vector2(event.position[0], event.position[1])
        self._cursor = pos

        # On click, track focus changes
        clicked_element: UIElement | None = None

        # Front-to-back across every layer, so an overlay takes the click
        # before the HUD underneath it does. Motion is not stopped at the
        # first root that takes it -- see `UIElement.handle_event`: every
        # root has to hear where the cursor is, or the one it just left
        # keeps a stale hover.
        for _, element in reversed(self._ordered_roots()):
            consumed_here = element.handle_event(event_type, pos, event.button)
            if consumed_here and event_type == UIEventType.MOUSE_MOVE:
                continue
            if consumed_here:
                if event_type == UIEventType.MOUSE_DOWN:
                    # `element` is only the root the event bubbled up
                    # through -- a click on a button inside a BoxContainer
                    # root would otherwise focus the container. `hit_test`
                    # finds the actual leaf under the cursor; walking up
                    # from it finds the nearest thing Tab can reach, which
                    # is a decorative label's button, panel or container,
                    # not the label itself.
                    clicked_element = self._nearest_focusable(element.hit_test(pos))
                break

        # Update focus on mouse down. No ring: a mouse click is not the
        # keyboard asking to see where focus is.
        if event_type == UIEventType.MOUSE_DOWN:
            self.set_focus(clicked_element)
            if self._takes_click(pos):
                event.consumed = True

    def _takes_click(self, position: Vector2) -> bool:
        """Whether something at `position` keeps a click from the game behind."""
        for _, root in reversed(self._ordered_roots()):
            if not root.enabled or not self._root_contains(root, position):
                continue
            element: UIElement | None = root.hit_test(position)
            while element is not None:
                if (
                    element.blocks_pointer
                    or element.focusable
                    or element.on_click is not None
                ):
                    return True
                element = element.parent
        return False

    def _on_wheel_event(self, event: MouseWheelEvent) -> None:
        """Route a wheel delta to the nearest scrollable under the cursor.

        Hit-test, then walk *up*: the wheel over a button inside a list
        scrolls the list, which is what every UI toolkit does and what a
        player expects. A `Scrollable` that returns False -- already at its
        end -- does not stop the walk, so the page behind a list that
        cannot scroll still does.

        Routed by cursor position rather than by focus. A wheel follows the
        pointer, and a focused text field across the screen is not what the
        player is pointing at.
        """
        if event.x == 0 and event.y == 0:
            return

        for _, root in reversed(self._ordered_roots()):
            if not self._root_contains(root, self._cursor):
                continue
            element: UIElement | None = root.hit_test(self._cursor)
            while element is not None:
                if isinstance(element, Scrollable) and element.scroll_by(
                    event.x, event.y
                ):
                    return
                element = element.parent
            # The top-most root under the cursor had nothing scrollable;
            # a root further down is behind it, not under the pointer in
            # any sense the player would recognise.
            return

    @staticmethod
    def _root_contains(root: UIElement, position: Vector2) -> bool:
        """Report whether a point is inside a root's own rect.

        Args:
            root: The root element.
            position: Screen position.

        Returns:
            True if the point is inside.
        """
        return (
            root.visible
            and root.rect.x <= position.x <= root.rect.x + root.rect.width
            and root.rect.y <= position.y <= root.rect.y + root.rect.height
        )

    @staticmethod
    def _nearest_focusable(element: UIElement) -> UIElement | None:
        """`element` if it is a stop on the Tab ring, else None.

        `hit_test()` finds the deepest thing under the cursor, which can be
        a decorative label or an un-focusable panel background rather than
        the button it happens to sit next to -- a click that lands on
        neither should not silently focus something the user did not
        click. It should not focus the *container* either, which is what
        happened before `hit_test()` existed: the root the click bubbled
        up through is not what was actually hit.

        Args:
            element: The element actually under the cursor.

        Returns:
            `element` if focusable, else None.
        """
        return element if element.focusable else None

    def focus_ring(self) -> list[UIElement]:
        """Every focusable element, in traversal order.

        Order is a depth-first walk of the element tree, in the order roots
        were added and children were parented. A hidden or disabled element is
        skipped along with its whole subtree.

        Rebuilt on each call, not cached. The HUD's band is left out: see
        `UILayer.HUD`.

        Returns:
            The focusable elements of the topmost layer that has any.
        """

        def walk(element: UIElement, ring: list[UIElement]) -> None:
            if not element.visible or not element.enabled:
                return
            if element.focusable:
                ring.append(element)
            for child in element.children:
                walk(child, ring)

        # Only the topmost layer that has anything focusable. That is what
        # makes a modal modal: while an options panel is up, Tab cycles the
        # options and cannot wander into the HUD frozen behind it.
        for layer in sorted(self._layers, reverse=True):
            if UILayer.HUD <= layer < UILayer.OVERLAY:
                continue
            ring: list[UIElement] = []
            for root in self._layers[layer]:
                walk(root, ring)
            if ring:
                return ring
        return []

    def focus_next(self) -> UIElement | None:
        """Move focus to the next focusable element, wrapping at the end.

        Returns:
            The newly focused element, or None if nothing is focusable.
        """
        return self._step_focus(1)

    def focus_previous(self) -> UIElement | None:
        """Move focus to the previous focusable element, wrapping at the start.

        Returns:
            The newly focused element, or None if nothing is focusable.
        """
        return self._step_focus(-1)

    def _step_focus(self, step: int) -> UIElement | None:
        """Move focus `step` places along the ring, wrapping.

        Focus that is currently on nothing -- or on an element that has
        since been hidden, disabled or removed -- enters the ring at its
        start when stepping forward and at its end when stepping back,
        rather than being stuck.
        """
        ring = self.focus_ring()
        if not ring:
            self.set_focus(None)
            return None

        if self._focused_element in ring:
            index = ring.index(self._focused_element) + step
        else:
            index = 0 if step > 0 else -1

        target = ring[index % len(ring)]
        self.set_focus(target, visible=True)
        return target

    def _on_text_input(self, event: TextInputEvent) -> None:
        """Route composed text to the focused widget, if it takes any.

        Separate from `_on_key_event` because the two carry different
        things: a key code is a *physical* key, while this is the character
        the platform decided that keypress means after layout, modifiers
        and IME composition. A text field needs the latter -- deriving it
        from key codes made capital letters impossible, since SDL reports
        `SDLK_a` whether or not shift is held.

        Args:
            event: The composed-text event.
        """
        # Widened to `object` first: narrowing `UIElement` through a
        # Protocol leaves mypy with an empty intersection, so it calls the
        # body unreachable. The same dodge as `editor/attach.py`.
        focused: object = self._focused_element
        if isinstance(focused, TextInsertable):
            focused.insert_text(event.text)

    def focus_towards(self, dx: int, dy: int) -> UIElement | None:
        """Move focus to the nearest focusable element in a direction.

        An element is straight ahead if any of it is, however wide it is and
        wherever its middle lies. Of those equally near, the one whose middle
        is most in line wins.

        Past the last one it wraps to the far side. With nothing focused, or
        where there is nothing that way, up and down step along the ring.

        Args:
            dx: -1 for left, 1 for right, otherwise 0.
            dy: -1 for up, 1 for down, otherwise 0.

        Returns:
            The focused element, or None if nothing is focusable.
        """
        ring = self.focus_ring()
        focused = self._focused_element
        if focused is None or focused not in ring:
            return self._step_focus(1 if dx + dy > 0 else -1)

        def centre(element: UIElement) -> tuple[float, float]:
            rect = element.rect
            return rect.x + rect.width / 2, rect.y + rect.height / 2

        def gap(element: UIElement) -> float:
            mine, other = focused.rect, element.rect
            if dx:
                below = other.y - (mine.y + mine.height)
                return max(0, below, mine.y - (other.y + other.height))
            right = other.x - (mine.x + mine.width)
            return max(0, right, mine.x - (other.x + other.width))

        x, y = centre(focused)
        ahead: list[tuple[float, float, int, UIElement]] = []
        behind: list[tuple[float, float, int, UIElement]] = []
        for order, element in enumerate(ring):
            if element is focused:
                continue
            ex, ey = centre(element)
            along = (ex - x) * dx + (ey - y) * dy
            across = abs((ex - x) * dy) + abs((ey - y) * dx)
            if along > 0:
                ahead.append((along + 2 * gap(element), across, order, element))
            elif along < 0:
                behind.append((2 * gap(element) + along, across, order, element))
        found = min(ahead or behind, default=None, key=lambda entry: entry[:3])
        if found is None:
            return self._step_focus(1 if dx + dy > 0 else -1)
        self.set_focus(found[3], visible=True)
        return found[3]

    def _on_key_event(self, event: OnRawKeyEvent) -> None:
        """Offer a key to the focused element, then to focus traversal."""
        code = event.key_code
        if not event.is_down:
            self._let_go("keyboard", code)
            if self._focused_element is not None:
                self._focused_element.handle_event(
                    UIEventType.KEY_UP, Vector2(0, 0), code
                )
            return
        if self._press(code, frozenset(event.modifiers)):
            event.consumed = True
            self._hold("keyboard", code)

    def _on_gamepad_button(self, event: GamepadButtonEvent) -> None:
        """Let a pad's cross and A drive the menu that is open."""
        code = _PAD_KEYS.get(event.button)
        if code is None:
            return
        pad = ("pad", event.controller_id)
        if not event.is_pressed:
            self._let_go(pad, code)
        elif self._press(code):
            event.consumed = True
            self._hold(pad, code)

    def _on_gamepad_axis(self, event: GamepadAxisEvent) -> None:
        """Let a pad's left stick move the focus, as its cross does."""
        directions = _STICK_KEYS.get(event.axis)
        if directions is None:
            return
        stick = (event.controller_id, event.axis)
        before = self._sticks.get(stick, 0)
        now = before
        if abs(event.value) >= _STICK_ON:
            now = 1 if event.value > 0 else -1
        elif abs(event.value) <= _STICK_OFF:
            now = 0
        if now == before:
            return
        self._sticks[stick] = now
        if before:
            self._let_go(stick, directions[before > 0])
        if now and self._press(directions[now > 0]):
            self._hold(stick, directions[now > 0])

    def _hold(self, by: object, code: int) -> None:
        """Start repeating an arrow; any other key is pressed once."""
        if code in _DIRECTIONS:
            self._held_arrow = (by, code)
            self._repeat_in = _REPEAT_AFTER

    def _let_go(self, by: object, code: int) -> None:
        """Stop repeating an arrow, if this is what was holding it."""
        if self._held_arrow == (by, code):
            self._held_arrow = None

    def _press(self, code: int, modifiers: frozenset[int] = frozenset()) -> bool:
        """Do what a key does here, and say whether it did anything.

        The focused element sees the key first, and Tab or an arrow only
        moves focus if it did not use it. That is what lets a text input use
        its arrow keys for the caret while the same keys still traverse a
        row of buttons.
        """
        # Widened to `object` first for the same reason `_on_text_input`
        # does it: narrowing `UIElement` through a Protocol leaves mypy
        # with an empty intersection and it calls the body unreachable.
        focused: object = self._focused_element
        if isinstance(focused, KeyboardEditable):
            if focused.handle_key(code, modifiers):
                return True
        elif self._focused_element is not None and self._focused_element.handle_event(
            UIEventType.KEY_DOWN, Vector2(0, 0), code
        ):
            return True
        if isinstance(focused, TextInsertable) and 32 <= code < 127:
            # A letter being typed: it arrives as text, and is not a shortcut.
            return True

        if code in (keys.RETURN, keys.SPACE):
            return self._activate_focused()
        if code == keys.TAB:
            shifted = bool(modifiers & {keys.L_SHIFT, keys.R_SHIFT})
            moved = self.focus_previous() if shifted else self.focus_next()
            return moved is not None
        if code in _DIRECTIONS:
            return self.focus_towards(*_DIRECTIONS[code]) is not None
        return False

    def _activate_focused(self) -> bool:
        """Activate the focused element, and say whether there was one to.

        This is what Enter and Space do on a focused button.

        Gated by `focus_ring()` membership, not just `enabled` and `visible`,
        so an element still holding focus under a layer that opened over it
        does not fire.
        """
        element = self._focused_element
        if element is None or not element.enabled or not element.visible:
            return False
        if element not in self.focus_ring():
            return False
        element.activate()
        return True
