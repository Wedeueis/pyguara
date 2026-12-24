"""Translate SDL (pygame) events into the engine's backend-neutral events.

A pygame window pumps SDL via `pygame.event.get()` and calls this, so
the rest of the engine receives `QuitEvent`, `KeyDownEvent`,
`KeyUpEvent`, `MouseButtonEvent`, `MouseMotionEvent`,
`MouseWheelEvent`, `TextInputEvent` and `WindowResizeEvent`, and never
a raw SDL struct.
"""

from __future__ import annotations

from typing import Any

import pygame

from pyguara.events.input import (
    KeyDownEvent,
    KeyUpEvent,
    MouseButtonEvent,
    MouseMotionEvent,
    MouseWheelEvent,
    TextInputEvent,
)
from pyguara.events.lifecycle import QuitEvent
from pyguara.events.window import WindowFocusEvent, WindowResizeEvent
from pyguara.input import keys

_KMOD = (keys.MOD_SHIFT, keys.MOD_CTRL, keys.MOD_ALT, keys.MOD_GUI)


def _held_modifiers() -> set[int]:
    """Return the modifier masks held now, or empty if SDL video is down."""
    try:
        mods = pygame.key.get_mods()
    except pygame.error:
        return set()
    return {mask for mask in _KMOD if mods & mask}


def translate_event(raw: Any) -> object | None:
    """Map one pygame event to an engine event, or ``None`` to drop it."""
    etype = getattr(raw, "type", None)

    if etype == pygame.QUIT:
        return QuitEvent()

    if etype == pygame.KEYDOWN:
        return KeyDownEvent(key_code=raw.key, modifiers=_held_modifiers())
    if etype == pygame.KEYUP:
        return KeyUpEvent(key_code=raw.key, modifiers=_held_modifiers())

    if etype in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
        return MouseButtonEvent(
            button=raw.button,
            x=raw.pos[0],
            y=raw.pos[1],
            is_down=etype == pygame.MOUSEBUTTONDOWN,
            modifiers=_held_modifiers(),
        )

    if etype == pygame.MOUSEMOTION:
        return MouseMotionEvent(
            x=raw.pos[0],
            y=raw.pos[1],
            rel_x=raw.rel[0],
            rel_y=raw.rel[1],
        )

    if etype == pygame.MOUSEWHEEL:
        # SDL's own scroll deltas, not the legacy button 4/5 encoding:
        # horizontal scroll and sub-step trackpad precision have nowhere
        # to go in a button index.
        return MouseWheelEvent(x=float(raw.x), y=float(raw.y))

    if etype == pygame.TEXTINPUT:
        # The composed character, after layout/modifiers/IME -- which is
        # what a text field needs, and what a key code cannot give it.
        return TextInputEvent(text=raw.text)

    if etype == pygame.VIDEORESIZE:
        return WindowResizeEvent(width=raw.w, height=raw.h)

    # SDL2's own window event, which carries the size as `x`/`y` rather
    # than `w`/`h`. `VIDEORESIZE` above is pygame's compatibility event and
    # does not fire for every path that changes a window's size -- a
    # maximise under some window managers raises only this one, which is
    # how maximising left the engine rendering at the old resolution.
    if etype == pygame.WINDOWSIZECHANGED:
        return WindowResizeEvent(width=raw.x, height=raw.y)

    if etype in (pygame.WINDOWFOCUSGAINED, pygame.WINDOWFOCUSLOST):
        return WindowFocusEvent(focused=etype == pygame.WINDOWFOCUSGAINED)

    return None


def translate_events(raw_events: list[Any]) -> list[object]:
    """Translate a batch of pygame events, dropping the ones with no mapping."""
    out: list[object] = []
    for raw in raw_events:
        engine_event = translate_event(raw)
        if engine_event is not None:
            out.append(engine_event)
    return out
