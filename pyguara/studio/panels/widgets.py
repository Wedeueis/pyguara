"""The widget for one value, shared by the panels that edit fields.

A widget is chosen from the value: a checkbox, a number field, a text
field, a pair of numbers for a vector, a colour picker, or a list of an
enum's members. Anything else is shown and not editable.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from typing import Any

from imgui_bundle import imgui

from pyguara.common.types import Color, Vector2

MIN_DRAG_SPEED = 0.01
"""How far a small number moves per pixel dragged. Ctrl+click types one."""

DRAG_SPEED_RATIO = 0.005
"""How far a larger one moves per pixel, as a share of its size."""


@dataclass(frozen=True)
class ValueEdit:
    """A value the person changed this frame.

    Attributes:
        value: The new value.
        coalesce: Whether it goes on a drag already in progress, and so
            belongs to the history entry the drag started.
    """

    value: Any
    coalesce: bool = False


class ValueEditor:
    """Draws values, and knows which changes are one drag."""

    def __init__(self) -> None:
        """Start with no drag in progress."""
        self._dragging: str | None = None

    def draw(self, key: str, label: str, value: Any, *, real: bool = False) -> Any:
        """Draw the widget for `value`.

        Dispatch is on `type(value)` exactly for the numbers, because `bool`
        is a subclass of `int` and would be drawn as one.

        Args:
            key: What is being edited, unique to the panel, to tell one drag
                from the next.
            label: The widget's label.
            value: The current value.
            real: The field holds a real number, whatever it holds now.

        Returns:
            A `ValueEdit`, or None when nothing changed.
        """
        if type(value) is bool:
            changed, checked = imgui.checkbox(label, value)
            return ValueEdit(checked) if changed else None

        if type(value) is float or (real and type(value) is int):
            changed, number = imgui.drag_float(
                label, float(value), _drag_speed(value), 0.0, 0.0, "%.4f"
            )
            return self._drag(key, changed, number)

        if type(value) is int:
            changed, count = imgui.input_int(label, value)
            return ValueEdit(count) if changed else None

        if type(value) is str:
            # Committed on Enter: a half-typed name is not a value.
            changed, text = imgui.input_text(
                label, value, imgui.InputTextFlags_.enter_returns_true.value
            )
            return ValueEdit(text) if changed else None

        if isinstance(value, enum.Enum):
            members = list(type(value))
            changed, index = imgui.combo(
                label, members.index(value), [member.name for member in members]
            )
            return ValueEdit(members[index]) if changed else None

        if isinstance(value, Vector2):
            changed, pair = imgui.drag_float2(
                label,
                [value.x, value.y],
                _drag_speed(max(abs(value.x), abs(value.y))),
                0.0,
                0.0,
                "%.4f",
            )
            return self._drag(key, changed, Vector2(pair[0], pair[1]))

        if isinstance(value, Color):
            changed, channels = imgui.color_edit4(
                label,
                [value.r / 255.0, value.g / 255.0, value.b / 255.0, value.a / 255.0],
            )
            colour = Color(*(int(round(channel * 255)) for channel in channels))
            return self._drag(key, changed, colour)

        imgui.text_disabled(f"{label}: {value!r}")
        return None

    def _drag(self, key: str, changed: bool, value: Any) -> ValueEdit | None:
        """Turn a dragged widget's answer into an edit.

        The first change after the widget is grabbed starts a history entry,
        and the ones after it join that entry.
        """
        if imgui.is_item_activated() and self._dragging == key:
            self._dragging = None
        if not changed:
            return None
        coalesce = self._dragging == key
        self._dragging = key
        return ValueEdit(value, coalesce=coalesce)


def _drag_speed(value: float) -> float:
    """Return how far a number of this size moves per pixel dragged."""
    return max(MIN_DRAG_SPEED, abs(value) * DRAG_SPEED_RATIO)
