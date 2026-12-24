"""Thousands of simple things with rules of your own, as arrays.

A `Table` holds one kind of thing, a dataclass a row, as NumPy columns
beside the ECS. A `TableView` component has the scene draw it, `near` finds
what touches what, and `promote` turns one row into an entity.

See `docs/guides/moving-many.md` for when to use one instead of entities or
a `Swarm`.
"""

from pyguara.columnar.near import Points, near
from pyguara.columnar.promotion import adopt, promote
from pyguara.columnar.table import Table
from pyguara.columnar.view import (
    TableView,
    atlas_frames,
    remember_positions,
    submit_table,
)

__all__ = [
    "Points",
    "Table",
    "TableView",
    "adopt",
    "atlas_frames",
    "near",
    "promote",
    "remember_positions",
    "submit_table",
]
