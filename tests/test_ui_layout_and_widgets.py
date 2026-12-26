"""Containers that honour padding and constraints, and widgets that match
what they draw."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest

from pyguara.common.types import Rect, Vector2
from pyguara.graphics.backends.headless_renderer import HeadlessUIRenderer
from pyguara.graphics.protocols import UIRenderer
from pyguara.ui.base import UIElement
from pyguara.ui.components.checkbox import Checkbox
from pyguara.ui.components.navbar import NavBar
from pyguara.ui.components.panel import Panel
from pyguara.ui.components.rich_label import RichLabel
from pyguara.ui.components.slider import Slider
from pyguara.ui.components.text_input import TextInput
from pyguara.ui.constraints import LayoutConstraints, Margin, Padding
from pyguara.ui.design_system import BevelPanel
from pyguara.ui.layout import BoxContainer, GridContainer, ScrollContainer
from pyguara.ui.types import LayoutAlignment, LayoutDirection, UIEventType

pytestmark = pytest.mark.unit

SCREEN = Rect(0, 0, 800, 600)


class Block(UIElement):
    """A plain element of a given size."""

    def __init__(self, width: int = 20, height: int = 20, **constraints: Any) -> None:
        super().__init__(Vector2(0, 0), Vector2(width, height))
        if constraints:
            self.constraints = LayoutConstraints(**constraints)

    def render(self, renderer: UIRenderer) -> None:
        renderer.draw_rect(self.rect, MagicMock(name="block"))


def _lay_out(container: UIElement, *children: UIElement, times: int = 1) -> None:
    for child in children:
        container.add_child(child)
    for _ in range(times):
        container.layout(SCREEN, HeadlessUIRenderer())


# -- boxes --


@pytest.mark.parametrize(
    ("alignment", "y"),
    [
        (LayoutAlignment.START, 10),
        (LayoutAlignment.CENTER, 45),
        (LayoutAlignment.END, 80),
    ],
)
def test_a_box_keeps_its_children_inside_its_padding(
    alignment: LayoutAlignment, y: int
) -> None:
    box = BoxContainer(Vector2(0, 0), Vector2(100, 120), alignment=alignment)
    box.padding = Padding(top=10, bottom=20, left=30, right=10)
    child = Block()
    _lay_out(box, child)
    assert child.rect == Rect(50, y, 20, 20)


def test_a_stretched_child_fills_the_padded_width() -> None:
    box = BoxContainer(
        Vector2(0, 0), Vector2(100, 100), alignment=LayoutAlignment.STRETCH
    )
    box.padding = Padding.all(10)
    child = Block(margin=Margin(left=5, right=5))
    _lay_out(box, child)
    assert child.rect == Rect(15, 10, 70, 20)


@pytest.mark.parametrize("nested", [False, True])
def test_a_child_is_sized_by_its_constraints_however_often_it_is_laid_out(
    nested: bool,
) -> None:
    box = BoxContainer(
        Vector2(0, 0),
        Vector2(200, 100),
        direction=LayoutDirection.HORIZONTAL,
        spacing=0,
    )
    first = Block(width_percent=0.5, height_percent=1.0)
    second = Block(margin=Margin(left=10), offset=Vector2(0, 3))
    if nested:
        first.add_child(Block())
    _lay_out(box, first, second, times=3)
    assert first.rect == Rect(0, 0, 100, 100)
    assert second.rect == Rect(110, 43, 20, 20)


# -- keep_aspect_ratio --


@pytest.mark.parametrize(
    ("constraints", "size"),
    [
        ({"width_percent": 0.5}, (400, 200)),
        ({"height_percent": 0.5}, (600, 300)),
        ({"width_percent": 1.0, "height_percent": 0.5}, (600, 300)),
        ({"min_size": Vector2(300, 100)}, (300, 150)),
        ({"max_size": Vector2(100, 10)}, (20, 10)),
        ({}, (200, 100)),
    ],
)
def test_an_element_keeps_its_shape(
    constraints: dict[str, Any], size: tuple[int, int]
) -> None:
    element = Block(200, 100, keep_aspect_ratio=True, **constraints)
    element.layout(SCREEN, HeadlessUIRenderer())
    assert (element.rect.width, element.rect.height) == size


def test_a_shape_survives_the_screen_being_tiny() -> None:
    element = Block(200, 90, keep_aspect_ratio=True, width_percent=1.0)
    for width in (7, 3, 1, 640, 400):
        element.layout(Rect(0, 0, width, 600), HeadlessUIRenderer())
    assert (element.rect.width, element.rect.height) == (400, 180)


def test_an_element_with_no_shape_to_keep_is_refused() -> None:
    element = Block(200, 0, keep_aspect_ratio=True, width_percent=1.0)
    with pytest.raises(ValueError, match="keep_aspect_ratio"):
        element.layout(SCREEN, HeadlessUIRenderer())


def test_a_container_does_not_stretch_what_keeps_its_shape() -> None:
    grid = GridContainer(Vector2(0, 0), Vector2(200, 100), columns=2, spacing=0)
    grid.row_height = 100
    picture = Block(50, 25, keep_aspect_ratio=True, width_percent=1.0)
    _lay_out(grid, picture, times=2)
    assert picture.rect == Rect(0, 25, 100, 50)


# -- viewports --


def test_a_viewport_scrolls_to_the_end_of_a_grid_smaller_than_its_rows() -> None:
    scroll = ScrollContainer(Vector2(0, 0), Vector2(100, 100))
    grid = GridContainer(
        Vector2(0, 0), Vector2(100, 40), columns=2, spacing=0, row_height=50
    )
    for _ in range(8):
        grid.add_child(Block())
    _lay_out(scroll, grid)
    assert scroll.content_extent == grid.content_height() == 200
    assert scroll.max_offset == 100


def test_a_viewport_inside_a_viewport_counts_for_what_it_shows() -> None:
    outer = ScrollContainer(Vector2(0, 0), Vector2(100, 100))
    inner = ScrollContainer(Vector2(0, 0), Vector2(100, 60))
    inner.add_child(Block(height=500))
    _lay_out(outer, inner)
    assert outer.content_extent == 60


def test_padding_does_not_hide_the_last_line() -> None:
    scroll = ScrollContainer(Vector2(0, 0), Vector2(100, 100))
    scroll.padding = Padding.all(10)
    _lay_out(scroll, Block(height=100))
    assert scroll.max_offset == 20


@pytest.mark.parametrize("nested", [False, True])
def test_a_viewport_emptied_and_filled_again_starts_at_the_top(nested: bool) -> None:
    scroll = ScrollContainer(Vector2(0, 0), Vector2(100, 100))
    root: UIElement = scroll
    if nested:
        root = BoxContainer(Vector2(0, 0), Vector2(100, 100))
        root.add_child(scroll)
    scroll.add_child(Block(height=500))
    _lay_out(root)
    scroll.scroll_to_end()

    scroll.children.clear()
    _lay_out(root)

    assert scroll.offset == 0
    scroll.add_child(Block(height=500))
    _lay_out(root)
    assert scroll.children[0].rect.y == 0


# -- sliders --


def test_a_slider_with_a_readout_puts_its_handle_under_the_pointer() -> None:
    slider = Slider(Vector2(0, 0), width=200, show_value=True)
    renderer = MagicMock(spec=UIRenderer)
    renderer.get_text_size.return_value = (42, 16)
    slider.layout(SCREEN, renderer)
    assert slider.track_width == 150

    slider.handle_event(UIEventType.MOUSE_DOWN, Vector2(75, 10), 1)
    slider.render(renderer)
    assert slider.value == pytest.approx(0.5)
    assert renderer.draw_circle.call_args.args[0].x == 75

    slider.handle_event(UIEventType.MOUSE_MOVE, Vector2(150, 10))
    assert slider.value == 1.0


def test_a_slider_steps_from_its_least_value() -> None:
    slider = Slider(Vector2(0, 0), width=100, min_val=1, max_val=10, step=2)
    seen = []
    for x in range(0, 101, 5):
        slider.handle_event(UIEventType.MOUSE_DOWN, Vector2(x, 10), 1)
        seen.append(slider.value)
    # 10 is the end of the track, and four and a half steps along.
    assert set(seen) <= {1, 3, 5, 7, 9, 10}
    assert {1, 3, 5, 7, 9} <= set(seen)


# -- text --


def test_replacing_a_selection_is_one_change() -> None:
    field = TextInput(Vector2(0, 0))
    field.active = True
    field.insert_text("hello")
    field.select_all()
    seen: list[tuple[str, int, str]] = []
    field.on_change = lambda text: seen.append(
        (text, field.cursor, field.selected_text)
    )

    field.insert_text("bye")

    assert seen == [("bye", 3, "")]


def test_a_full_field_still_takes_the_place_of_a_selection() -> None:
    field = TextInput(Vector2(0, 0))
    field.max_length = 5
    field.active = True
    field.insert_text("hello")
    assert not field.insert_text("!")
    field.select_all()
    assert field.insert_text("goodbye")
    assert field.text == "goodb"


def test_a_rich_label_that_changes_asks_for_a_layout() -> None:
    label = RichLabel("one")
    label._manager = MagicMock()
    label.text = "one"
    label._manager.invalidate_layout.assert_not_called()
    label.text = "[b]two[/b]"
    label._manager.invalidate_layout.assert_called_once_with()


# -- painting --


def test_a_navbar_paints_as_much_as_it_covers() -> None:
    bar = NavBar(100)
    bar.constraints = LayoutConstraints(width_percent=1.0)
    bar.layout(SCREEN, HeadlessUIRenderer())
    renderer = MagicMock(spec=UIRenderer)
    bar.render(renderer)
    assert renderer.draw_rect.call_args_list[0].args[0] == Rect(0, 0, 800, 50)


@pytest.mark.parametrize("panel_type", [Panel, BevelPanel])
def test_a_panel_paints_its_children_last(panel_type: type[Panel]) -> None:
    panel = panel_type(Vector2(0, 0), Vector2(100, 100))
    child = Block(100, 100)
    child.render = MagicMock()  # type: ignore[method-assign]
    panel.add_child(child)
    renderer = MagicMock(spec=UIRenderer)
    drawn_before: list[int] = []
    child.render.side_effect = lambda r: drawn_before.append(len(r.mock_calls))

    panel.render(renderer)

    drawing = [call for call in renderer.mock_calls if call[0].startswith("draw")]
    assert len(drawing) > 0
    assert drawn_before == [len(renderer.mock_calls)]


# -- checkboxes --


@pytest.mark.parametrize("by", ["mouse", "keyboard"])
def test_a_checkbox_is_flipped_before_its_click_is_told(by: str) -> None:
    box = Checkbox("sound", Vector2(0, 0))
    seen: list[tuple[str, bool]] = []
    box.on_change = lambda checked: seen.append(("change", checked))
    box.on_click = lambda _: seen.append(("click", box.checked))

    if by == "mouse":
        box.handle_event(UIEventType.MOUSE_DOWN, Vector2(5, 5), 1)
        box.handle_event(UIEventType.MOUSE_UP, Vector2(5, 5), 1)
    else:
        box.activate()

    assert seen == [("change", True), ("click", True)]
