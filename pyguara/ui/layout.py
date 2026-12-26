"""Layout containers."""

from pyguara.common.types import Rect, Vector2
from pyguara.graphics.protocols import UIRenderer
from pyguara.ui.base import NOWHERE, UIElement
from pyguara.ui.constraints import Margin
from pyguara.ui.types import LayoutAlignment, LayoutDirection, UIEventType


class BoxContainer(UIElement):
    """Stacks children linearly with alignment support."""

    def __init__(
        self,
        position: Vector2,
        size: Vector2,
        direction: LayoutDirection = LayoutDirection.VERTICAL,
        alignment: LayoutAlignment = LayoutAlignment.START,
        spacing: int = 5,
    ) -> None:
        """Initialize the layout container."""
        super().__init__(position, size)
        self.direction = direction
        self.alignment = alignment
        self.spacing = spacing

    def render(self, renderer: UIRenderer) -> None:
        """Render children."""
        # Containers usually don't render themselves, just children
        # But we could draw a debug background here if needed
        for child in self.children:
            if child.visible:
                child.render(renderer)

    def layout(self, available_rect: Rect, renderer: UIRenderer) -> None:
        """Stack the children inside the padding, by direction and alignment.

        A child's `constraints` decide its size (as shares of this
        container's content), its margin and its offset. Where it goes is the
        container's to say, so its `anchor` is not used.

        Args:
            available_rect: The rectangle this container may occupy.
            renderer: Passed to each visible child's `measure()` before its
                size is read, so text-sized children stack correctly.

        Raises:
            ValueError: If a child's constraints keep the aspect ratio of an
                element that has no width or no height.
        """
        self.measure(renderer)
        self.constrain(available_rect)

        visible_children = [c for c in self.children if c.visible]
        if not visible_children:
            return

        content = self.get_content_rect()
        is_vertical = self.direction == LayoutDirection.VERTICAL

        # 1. Size the children, then sum the space they need on the main axis.
        total_size = self.spacing * (len(visible_children) - 1)
        for child in visible_children:
            margin = _margin_of(child)
            stretch = self.alignment == LayoutAlignment.STRETCH and _stretches(child)
            width = content.width - margin.horizontal_total
            if stretch and is_vertical:
                # Before it is measured: a paragraph is as tall as this makes it.
                child.rect.width = width
            _size_child(child, content, renderer)
            if stretch and is_vertical:
                child.rect.width = width
            elif stretch:
                child.rect.height = content.height - margin.vertical_total
            total_size += (
                child.rect.height + margin.vertical_total
                if is_vertical
                else child.rect.width + margin.horizontal_total
            )

        # 2. Distribute free space on the main axis per alignment.
        container_main = content.height if is_vertical else content.width
        cursor = content.y if is_vertical else content.x
        if self.alignment == LayoutAlignment.CENTER:
            cursor += (container_main - total_size) // 2
        elif self.alignment == LayoutAlignment.END:
            cursor += container_main - total_size

        # 3. Position the children, each laying out its own subtree against
        #    the slot it was just given. A stretched one leaves nothing free.
        for child in visible_children:
            margin = _margin_of(child)
            width, height = child.rect.width, child.rect.height
            if is_vertical:
                free = content.width - width - margin.horizontal_total
                x = content.x + margin.left + free // 2
                y = cursor + margin.top
                cursor += height + margin.vertical_total + self.spacing
            else:
                free = content.height - height - margin.vertical_total
                x = cursor + margin.left
                y = content.y + margin.top + free // 2
                cursor += width + margin.horizontal_total + self.spacing
            if child.constraints is not None:
                x += int(child.constraints.offset.x)
                y += int(child.constraints.offset.y)
            child.place(Rect(x, y, width, height), renderer)


class GridContainer(UIElement):
    """Lays children out in a fixed number of columns, row by row.

    What `BoxContainer` cannot do: an inventory, an ability bar, a crafting
    grid. Children flow left to right and wrap, so adding one never
    requires rewriting the layout.

    Column width is uniform -- the content width split `columns` ways, minus
    spacing -- because that is what a slot grid means. Row height is the
    tallest child in that row, or `row_height` when the grid wants square
    cells regardless of content.
    """

    def __init__(
        self,
        position: Vector2,
        size: Vector2,
        columns: int,
        spacing: int = 5,
        row_height: int | None = None,
        alignment: LayoutAlignment = LayoutAlignment.STRETCH,
    ) -> None:
        """Initialise the grid.

        Args:
            position: Top-left corner.
            size: The grid's own size.
            columns: How many cells per row. At least 1.
            spacing: Gap between cells, both horizontally and vertically --
                one value, like `BoxContainer.spacing`, because a grid with
                different gaps on each axis does not read as a grid.
            row_height: Fixed height for every row, for square slots. None
                sizes each row to its tallest child.
            alignment: `STRETCH` (the default) fills each cell, which is
                what a slot grid wants. Anything else keeps every child's
                measured size and centres it in its cell.

        Raises:
            ValueError: If `columns` is below 1. A zero would divide by
                zero computing the column width, and a negative would
                produce rows that never advance.
        """
        super().__init__(position, size)
        if columns < 1:
            raise ValueError(f"GridContainer needs at least 1 column, got {columns}.")
        self.columns = columns
        self.spacing = spacing
        self.row_height = row_height
        self.alignment = alignment

    def render(self, renderer: UIRenderer) -> None:
        """Render the visible children.

        Args:
            renderer: The UI renderer.
        """
        for child in self.children:
            if child.visible:
                child.render(renderer)

    def layout(self, available_rect: Rect, renderer: UIRenderer) -> None:
        """Place each visible child in its cell, wrapping every `columns`.

        A child's `constraints` decide its size, as shares of the cell, and
        its margin, unless the grid stretches it to fill the cell.

        Args:
            available_rect: The rectangle this grid may occupy.
            renderer: Passed to each child's `measure()` before its size is
                read, so a text-sized child reports its real height and the
                row it is in is tall enough for it.

        Raises:
            ValueError: If a child's constraints keep the aspect ratio of an
                element that has no width or no height.
        """
        self.measure(renderer)
        self.constrain(available_rect)

        visible_children = [child for child in self.children if child.visible]
        if not visible_children:
            return

        content = self.get_content_rect()
        total_spacing = self.spacing * (self.columns - 1)
        column_width = max(0, (content.width - total_spacing) // self.columns)

        slot = Rect(0, 0, column_width, self.row_height or content.height)
        for child in visible_children:
            _size_child(child, slot, renderer)

        stretch = self.alignment == LayoutAlignment.STRETCH
        row_top = content.y

        for row_start in range(0, len(visible_children), self.columns):
            row = visible_children[row_start : row_start + self.columns]
            height = (
                self.row_height
                if self.row_height is not None
                else max(
                    child.rect.height + _margin_of(child).vertical_total
                    for child in row
                )
            )

            for column, child in enumerate(row):
                margin = _margin_of(child)
                cell = Rect(
                    content.x + column * (column_width + self.spacing) + margin.left,
                    row_top + margin.top,
                    column_width - margin.horizontal_total,
                    height - margin.vertical_total,
                )
                if not (stretch and _stretches(child)):
                    cell = Rect(
                        cell.x + (cell.width - child.rect.width) // 2,
                        cell.y + (cell.height - child.rect.height) // 2,
                        child.rect.width,
                        child.rect.height,
                    )
                # Placing it lays its subtree out against the cell, the same
                # as BoxContainer does.
                child.place(cell, renderer)

            row_top += height + self.spacing

    def content_height(self) -> int:
        """Total height the laid-out rows occupy, ignoring this grid's own.

        The grid's `rect.height` is the window it was given, not the extent
        of what is in it.

        Returns:
            Height in pixels, 0 when nothing is visible.
        """
        visible_children = [child for child in self.children if child.visible]
        if not visible_children:
            return 0
        top = min(child.rect.y for child in visible_children)
        bottom = max(child.rect.y + child.rect.height for child in visible_children)
        return bottom - top


class ScrollContainer(UIElement):
    """A viewport that clips its contents and scrolls them.

    Children are laid out at their full extent, shifted by the scroll
    offset, and clipped to this element's rect.

    They are shifted during layout, not during render, so each child's
    `rect` is where it is drawn and hit-testing agrees with the pixels. What
    is scrolled out of the viewport cannot be hovered or clicked.

    Implements `base.Scrollable`, so `UIManager` routes the wheel here
    when the cursor is anywhere inside.
    """

    def __init__(
        self,
        position: Vector2,
        size: Vector2,
        scroll_speed: float = 30.0,
        horizontal: bool = False,
    ) -> None:
        """Initialise the viewport.

        Args:
            position: Top-left corner.
            size: The viewport's size -- the window, not the content.
            scroll_speed: Pixels per wheel notch.
            horizontal: Scroll sideways instead of vertically. A viewport
                scrolls one axis: two axes at once needs two scrollbars and
                a drag affordance, which is a different widget.
        """
        super().__init__(position, size)
        self.scroll_speed = scroll_speed
        self.horizontal = horizontal
        self._offset = 0.0
        self._content_extent = 0
        # A press one of the children took, and has not been let go of.
        self._child_held = False

    @property
    def offset(self) -> float:
        """How far the contents are scrolled, in pixels. Never negative."""
        return self._offset

    @offset.setter
    def offset(self, value: float) -> None:
        """Scroll to an absolute position, clamped to the scrollable range.

        Args:
            value: The new offset in pixels.
        """
        clamped = max(0.0, min(float(value), float(self.max_offset)))
        if clamped != self._offset:
            self._offset = clamped
            self.invalidate_layout()

    @property
    def max_offset(self) -> int:
        """The furthest this viewport can scroll.

        Zero when the contents fit, which is what makes `scroll_by()`
        return False and hand the wheel back to whatever is underneath.
        """
        content = self.get_content_rect()
        window = content.width if self.horizontal else content.height
        return max(0, self._content_extent - window)

    @property
    def content_extent(self) -> int:
        """The size of the contents along the scrolling axis, as last laid out."""
        return self._content_extent

    def scroll_by(self, dx: float, dy: float) -> bool:
        """Scroll by a wheel delta.

        Wheel `y` is positive *away* from the user, which is a request to
        move the content down and therefore the offset up -- hence the
        negation. Getting this backwards is the single most noticeable bug
        a scroll view can have.

        Args:
            dx: Horizontal notches.
            dy: Vertical notches.

        Returns:
            True if the offset moved. False when already at an end, so the
            manager keeps walking up and the page behind a list that cannot
            scroll still does.
        """
        notches = dx if self.horizontal else dy
        if notches == 0:
            return False

        before = self._offset
        self.offset = self._offset - notches * self.scroll_speed
        return self._offset != before

    def shows_children_at(self, position: Vector2) -> bool:
        """Whether `position` is inside the viewport, which clips the rest."""
        return self.contains(position)

    def handle_event(
        self, event_type: UIEventType, position: Vector2, button: int = 0
    ) -> bool:
        """Route an event to the children that can be seen under the pointer."""
        if event_type is UIEventType.MOUSE_DOWN:
            target = self.click_target(position)
            self._child_held = target is not None and target is not self
        taken = super().handle_event(event_type, position, button)
        if event_type is UIEventType.MOUSE_UP:
            self._child_held = False
        return taken

    def _pointer_for_children(
        self, event_type: UIEventType, position: Vector2
    ) -> Vector2:
        """Return `position`, or `NOWHERE` outside the viewport.

        A child being dragged still follows the pointer out of it.
        """
        dragging = self._child_held and event_type is UIEventType.MOUSE_MOVE
        if dragging or self.shows_children_at(position):
            return position
        return NOWHERE

    def scroll_to_end(self) -> None:
        """Scroll fully to the bottom (or right).

        What a message log wants after appending: the newest line is the
        one worth seeing.
        """
        self.offset = self.max_offset

    def render(self, renderer: UIRenderer) -> None:
        """Draw the children, clipped to this viewport.

        The clip is popped in a `finally`: a child that raises mid-draw
        would otherwise leave the clip set and silently truncate the rest
        of the frame, which looks like a rendering bug a long way from its
        cause.

        Args:
            renderer: The UI renderer.
        """
        renderer.push_clip(self.rect)
        try:
            for child in self.children:
                if child.visible:
                    child.render(renderer)
        finally:
            renderer.pop_clip()

    def layout(self, available_rect: Rect, renderer: UIRenderer) -> None:
        """Stack the children along the scroll axis, then shift by the offset.

        The viewport places its own children from the content origin every
        time, as `BoxContainer` does, so repeated layouts cannot drift.

        Children stack with no spacing and stretch across the cross axis. Put
        a `BoxContainer` or `GridContainer` inside for spacing or columns: a
        child takes the room its contents reach, however small its own rect.

        Args:
            available_rect: The rectangle this viewport may occupy.
            renderer: Passed through to the children.

        Raises:
            ValueError: If a child's constraints keep the aspect ratio of an
                element that has no width or no height.
        """
        self.measure(renderer)
        self.constrain(available_rect)

        content = self.get_content_rect()
        visible_children = [child for child in self.children if child.visible]
        if not visible_children:
            self._content_extent = 0
            self._offset = 0.0
            return

        axis_origin = content.x if self.horizontal else content.y
        cursor = axis_origin
        for child in visible_children:
            margin = _margin_of(child)
            stretch = _stretches(child)
            across = content.width - margin.horizontal_total
            if stretch and not self.horizontal:
                # Before it is measured: a paragraph is as tall as this makes it.
                child.rect.width = across
            _size_child(child, content, renderer)
            width, height = child.rect.width, child.rect.height
            if self.horizontal:
                height = content.height - margin.vertical_total if stretch else height
                slot = Rect(cursor + margin.left, content.y + margin.top, width, height)
            else:
                width = across if stretch else width
                slot = Rect(content.x + margin.left, cursor + margin.top, width, height)
            child.place(slot, renderer)
            after = margin.right if self.horizontal else margin.bottom
            cursor = max(cursor, _far_edge(child, self.horizontal) + after)

        self._content_extent = max(0, cursor - axis_origin)

        # Re-clamp: the contents may have shrunk since the last frame -- a
        # filtered inventory, a cleared log -- leaving the offset past an
        # end that no longer exists, and a blank viewport the user cannot
        # scroll back from.
        self._offset = max(0.0, min(self._offset, float(self.max_offset)))

        if self._offset:
            shift = -int(self._offset)
            for child in visible_children:
                _translate_subtree(
                    child,
                    shift if self.horizontal else 0,
                    0 if self.horizontal else shift,
                )


def _size_child(child: UIElement, content: Rect, renderer: UIRenderer) -> None:
    """Give a child the size it wants inside a container's content rect."""
    child.measure(renderer)
    child.constrain(content)


def _margin_of(child: UIElement) -> Margin:
    """Return the margin a container leaves around a child."""
    return Margin() if child.constraints is None else child.constraints.margin


def _stretches(child: UIElement) -> bool:
    """Whether a container may stretch a child: not one that keeps its shape."""
    return child.constraints is None or not child.constraints.keep_aspect_ratio


def _far_edge(element: UIElement, horizontal: bool) -> int:
    """Return the last pixel an element or its contents reach, on one axis.

    A viewport ends where it is clipped, however much is inside.
    """
    rect, padding = element.rect, element.padding
    edge = rect.x + rect.width if horizontal else rect.y + rect.height
    if isinstance(element, ScrollContainer):
        return edge
    inset = 0
    if padding is not None:
        inset = padding.right if horizontal else padding.bottom
    for child in element.children:
        if child.visible:
            edge = max(edge, _far_edge(child, horizontal) + inset)
    return edge


def _translate_subtree(element: UIElement, dx: int, dy: int) -> None:
    """Move an element and every descendant by a pixel offset.

    The whole subtree moves, so a button inside a container inside a
    scroll view is hit-tested where it is drawn.

    Args:
        element: The subtree root.
        dx: Horizontal pixels.
        dy: Vertical pixels.
    """
    element.rect.x += dx
    element.rect.y += dy
    for child in element.children:
        _translate_subtree(child, dx, dy)
