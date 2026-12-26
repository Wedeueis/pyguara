"""Host ticks on the wire, where they are 32 bits and come round again.

A game at 60 ticks a second passes the end of 32 bits after 828 days. A
tick is sent without its upper bits, and read back as the one nearest to a
tick the reader already knows.
"""

from __future__ import annotations

_WIRE = 1 << 32
_HALF = _WIRE >> 1


def to_wire(tick: int) -> int:
    """Return a tick's lower 32 bits."""
    return tick % _WIRE


def from_wire(wire: int, near: int | None) -> int:
    """Return the tick nearest to `near` whose lower 32 bits are `wire`.

    Never one before zero, where no game has a tick.

    Args:
        wire: What arrived.
        near: A tick known already, or None to take `wire` as it is.
    """
    if near is None:
        return wire
    tick = near + (wire - near + _HALF) % _WIRE - _HALF
    return tick if tick >= 0 else tick + _WIRE
