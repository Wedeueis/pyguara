"""A table: thousands of simple things as NumPy columns, not as entities."""

from __future__ import annotations

import dataclasses
import difflib
import enum
import typing
from collections.abc import Mapping
from dataclasses import MISSING, dataclass
from typing import Any

import numpy as np
from numpy.typing import ArrayLike, NDArray

from pyguara.common.types import Color, Vector2

PREVIOUS = "previous_position"
"""The field a scene copies `position` into before each fixed step."""

_FIRST_CAPACITY = 64


@dataclass(frozen=True, slots=True)
class _Field:
    """How one dataclass field is stored."""

    name: str
    kind: type
    dtype: np.dtype[Any]
    width: int
    default: Any
    """What a row not given this field takes, or `MISSING`."""

    def shape(self, rows: int) -> tuple[int, ...]:
        return (rows,) if self.width == 1 else (rows, self.width)


# `bool` and enums before `int`, which both are.
_STORED: tuple[tuple[type, str, int], ...] = (
    (bool, "?", 1),
    (enum.IntEnum, "i8", 1),
    (int, "i8", 1),
    (float, "f8", 1),
    (Vector2, "f8", 2),
    (Color, "u1", 4),
)


def _fields_of(row_type: type) -> dict[str, _Field]:
    if not (isinstance(row_type, type) and dataclasses.is_dataclass(row_type)):
        raise TypeError(f"a table's rows are declared by a dataclass, not {row_type!r}")
    hints = typing.get_type_hints(row_type)
    fields: dict[str, _Field] = {}
    for declared in dataclasses.fields(row_type):
        kind = hints[declared.name]
        stored = next(
            (
                (dtype, width)
                for base, dtype, width in _STORED
                if kind is base
                or (base is enum.IntEnum and isinstance(kind, type))
                and issubclass(kind, base)
            ),
            None,
        )
        if stored is None or not declared.init:
            raise TypeError(
                f"{row_type.__name__}.{declared.name} cannot be a column. A "
                f"column is a float, int, bool, IntEnum, Vector2 or Color that "
                f"the constructor takes. Keep anything else in a dict by the "
                f"row's id, or make the thing an entity."
            )
        default = declared.default
        if declared.default_factory is not MISSING:
            default = declared.default_factory()
        fields[declared.name] = _Field(
            declared.name, kind, np.dtype(stored[0]), stored[1], default
        )
    if not fields:
        raise TypeError(f"{row_type.__name__} has no fields to store")
    previous = fields.get(PREVIOUS)
    if previous is not None and (
        previous.kind is not Vector2 or "position" not in fields
    ):
        raise TypeError(
            f"{row_type.__name__}.{PREVIOUS} must be a Vector2 beside a `position`"
        )
    return fields


def _saved_array(name: str, value: Any, dtype: np.dtype[Any]) -> NDArray[Any]:
    """Return a copy of what a save has for a column, as the column's type.

    Raises:
        ValueError: If that would change a value: 1.5 to a whole number, 256
            to a byte, or text to a number.
    """
    given = np.array(value)
    kinds = "biuf"[: "biuf".index(dtype.kind) + 1]
    fits = not given.size or given.dtype.kind in kinds
    made = given.astype(dtype) if fits else given
    # A float is rounded to what the column holds, and that is no mistake.
    if not fits or (dtype.kind != "f" and not np.array_equal(made, given)):
        raise ValueError(f"{name} holds {dtype} in a table; that is not {given.dtype}")
    return made


class Table[T]:
    """Rows of one dataclass, each field a NumPy array.

    `table["position"]` is every row's position at once, so a rule is an
    expression over all of them rather than a loop. A `float`, `int`, `bool`
    or `IntEnum` field is an array of one value a row; a `Vector2` is two
    columns wide, a `Color` four. Rows keep the order they were added in.

    An array covers the rows there were when it was read. Adding or removing
    makes the arrays read before it read-only, and later ones reuse their
    memory: read them again.

    Example:
        ```python
        embers = Table(Ember)
        embers.spawn(500, position=mouth, velocity=directions * 90.0)
        embers["position"] += embers["velocity"] * dt
        embers["life"] -= dt
        embers.remove(embers["life"] <= 0.0)
        ```
    """

    def __init__(self, row_type: type[T]) -> None:
        """Create an empty table.

        Args:
            row_type: A dataclass whose fields are each a `float`, `int`,
                `bool`, `IntEnum`, `Vector2` or `Color`.

        Raises:
            TypeError: If it is not a dataclass, has no fields, or has one
                that cannot be a column.
        """
        self._row_type = row_type
        self._fields = _fields_of(row_type)
        self._count = 0
        self._next_id = 1
        self._ids: NDArray[np.int64] = np.empty(0, np.int64)
        self._columns: dict[str, NDArray[Any]] = {
            name: np.empty(field.shape(0), field.dtype)
            for name, field in self._fields.items()
        }
        # Where the rows that stay are gathered when some are removed. The two
        # take turns, so removing allocates nothing and room is kept.
        self._spare: dict[str, NDArray[Any]] = {}
        self._spare_ids: NDArray[np.int64] = np.empty(0, np.int64)
        # The arrays handed out since rows were last added or removed.
        self._views: dict[str, NDArray[Any]] = {}

    @property
    def row_type(self) -> type[T]:
        """The dataclass that declares a row."""
        return self._row_type

    @property
    def fields(self) -> tuple[str, ...]:
        """The names of the columns, in declaration order."""
        return tuple(self._fields)

    def kind(self, name: str) -> type:
        """Return the type a field is declared as.

        Raises:
            KeyError: If there is no such field.
        """
        return self._field(name).kind

    def __len__(self) -> int:
        """How many rows there are."""
        return self._count

    def __repr__(self) -> str:
        """Name the row type and count the rows."""
        return f"Table({self._row_type.__name__}, {self._count} rows)"

    def __bool__(self) -> bool:
        """A table is true whether or not it has rows."""
        return True

    def __getstate__(self) -> dict[str, Any]:
        """Copy the rows, and neither spare room nor the arrays handed out."""
        return {
            **self.__dict__,
            "_columns": {
                name: column[: self._count] for name, column in self._columns.items()
            },
            "_ids": self._ids[: self._count],
            "_spare": {},
            "_spare_ids": np.empty(0, np.int64),
            "_views": {},
        }

    def __contains__(self, name: object) -> bool:
        """Whether there is a column of this name."""
        return name in self._fields

    def __getitem__(self, name: str) -> NDArray[Any]:
        """Return a column as an array to read and write in place.

        Raises:
            KeyError: If there is no such column.
        """
        view = self._views.get(name)
        if view is None:
            self._field(name)
            view = self._views[name] = self._columns[name][: self._count]
        return view

    def __setitem__(self, name: str, value: Any) -> None:
        """Write a whole column: an array of the rows, or one value for all.

        Raises:
            KeyError: If there is no such column.
            TypeError: If the value would lose something, as a float in an
                `int` column does.
            ValueError: If it does not fit the column's shape.
        """
        view = self[name]
        if value is not view:
            self._fill(self._fields[name], view, value)

    @property
    def ids(self) -> NDArray[np.int64]:
        """Each row's id, rising. Read-only."""
        view = self._ids[: self._count]
        view.flags.writeable = False
        return view

    def add(self, row: T) -> int:
        """Append one row, copied from an instance, and return its id.

        The id names the row until it is removed, and never another.
        """
        values = {name: getattr(row, name) for name in self._fields}
        return int(self.spawn(1, **values)[0])

    def spawn(
        self, count: int, /, **columns: ArrayLike | Vector2 | Color
    ) -> NDArray[np.int64]:
        """Append rows and return their ids, as an array.

        Each argument is one column: an array with a value for each new row,
        or a single value for all of them. A field left out takes its default,
        and `previous_position` the position.

        Args:
            count: How many rows to add.
            **columns: Values by field name.

        Raises:
            TypeError: For a name that is not a field, or a field left out
                that has no default. Nothing is added.
            ValueError: If a value does not fit `count` rows. Nothing is
                added.
        """
        if count < 0:
            raise ValueError(f"cannot add {count} rows")
        for name in columns:
            if name not in self._fields:
                raise TypeError(self._unknown(name))
        first, last = self._count, self._count + count
        self._reserve(last)
        for name, field in self._fields.items():
            value = columns.get(name, MISSING)
            if value is MISSING and name == PREVIOUS:
                value = columns.get("position", MISSING)
            if value is MISSING:
                value = field.default
            if value is MISSING:
                raise TypeError(
                    f"{self._row_type.__name__}.{name} has no default, so "
                    f"every new row needs one"
                )
            self._fill(field, self._columns[name][first:last], value)
        ids = np.arange(self._next_id, self._next_id + count, dtype=np.int64)
        self._ids[first:last] = ids
        self._next_id += count
        self._retire()
        self._count = last
        return ids

    def remove(self, which: ArrayLike) -> int:
        """Remove rows, keeping the others in order, and return how many went.

        Args:
            which: A mask with a bool for each row, or row numbers, in any
                order and repeated or not. For ids, see `rows()`.

        Raises:
            IndexError: If a row does not exist, or a mask is not as long as
                the table.
        """
        chosen = np.asarray(which)
        if chosen.dtype == bool:
            if chosen.shape != (self._count,):
                raise IndexError(
                    f"a mask of shape {chosen.shape} for {self._count} rows"
                )
            keep = ~chosen
        else:
            keep = np.ones(self._count, dtype=bool)
            if chosen.size:
                keep[chosen] = False
        kept = np.flatnonzero(keep)
        gone = self._count - len(kept)
        if gone:
            if len(self._spare_ids) != len(self._ids):
                self._spare = {
                    name: np.empty_like(column)
                    for name, column in self._columns.items()
                }
                self._spare_ids = np.empty_like(self._ids)
            self._retire()
            self._count = len(kept)
            # `take` by row number is several times faster than the mask, and
            # with `clip`, which nothing here needs, writes straight to `out`.
            for name, column in self._columns.items():
                spare = self._spare[name]
                column.take(kept, axis=0, out=spare[: self._count], mode="clip")
                self._columns[name], self._spare[name] = spare, column
            self._ids.take(kept, out=self._spare_ids[: self._count], mode="clip")
            self._ids, self._spare_ids = self._spare_ids, self._ids
        return gone

    def clear(self) -> None:
        """Remove every row."""
        self.remove(np.ones(self._count, dtype=bool))

    def alive(self, ids: ArrayLike) -> NDArray[np.bool_]:
        """Whether each id still names a row."""
        wanted = np.atleast_1d(np.asarray(ids, dtype=np.int64))
        if not self._count:
            return np.zeros(wanted.shape, dtype=bool)
        at = np.searchsorted(self.ids, wanted)
        found: NDArray[np.bool_] = self.ids[np.minimum(at, self._count - 1)] == wanted
        return found

    def rows(self, ids: ArrayLike) -> NDArray[np.intp]:
        """Return the row numbers that ids are at now, in the order given.

        Raises:
            KeyError: If one of the rows was removed. Ask `alive()` first.
        """
        wanted = np.atleast_1d(np.asarray(ids, dtype=np.int64))
        alive = self.alive(wanted)
        if not alive.all():
            raise KeyError(f"no row has the id {int(wanted[~alive][0])}")
        return np.searchsorted(self.ids, wanted)

    def row(self, row_id: int) -> int:
        """Return the row number an id is at now.

        Raises:
            KeyError: If the row was removed.
        """
        return int(self.rows(row_id)[0])

    def get(self, row_id: int) -> T:
        """Return a row as a new instance. Changing it changes no column.

        Raises:
            KeyError: If the row was removed.
        """
        at = self.row(row_id)
        values: dict[str, Any] = {}
        for name, field in self._fields.items():
            held = self._columns[name][at].tolist()
            if field.width == 1:
                values[name] = held if field.kind is bool else field.kind(held)
            else:
                values[name] = field.kind(*held)
        return self._row_type(**values)

    def pop(self, row_id: int) -> T:
        """Remove a row and return it as an instance.

        Raises:
            KeyError: If the row was removed already.
        """
        row = self.get(row_id)
        self.remove([self.row(row_id)])
        return row

    def to_dict(self) -> dict[str, Any]:
        """Return the rows as plain lists, to save. Ids are kept."""
        return {
            "next_id": self._next_id,
            "ids": self.ids.tolist(),
            "columns": {name: self[name].tolist() for name in self._fields},
        }

    def restore(self, data: Mapping[str, Any]) -> None:
        """Replace every row with those `to_dict()` returned.

        A field added since the save takes its default, and one that is gone
        is left out.

        Raises:
            ValueError: If the data is not such a dict, or a column does not
                fit its rows. The table is left as it was.
            TypeError: If a field that has no default is missing.
        """
        try:
            ids = _saved_array("ids", data["ids"], np.dtype(np.int64)).reshape(-1)
            next_id = int(data["next_id"])
            columns = {
                name: value
                for name, value in data["columns"].items()
                if name in self._fields
            }
        except (KeyError, TypeError, AttributeError, OverflowError) as error:
            raise ValueError(f"not a saved table: {error!r}") from error
        if next_id < 1 or (
            ids.size
            and (ids[0] < 1 or ids[-1] >= next_id or bool(np.any(np.diff(ids) <= 0)))
        ):
            raise ValueError(
                "a saved table's ids must rise from 1, and stay below `next_id`"
            )
        try:
            arrays = {
                name: _saved_array(name, value, self._fields[name].dtype).reshape(
                    self._fields[name].shape(ids.size)
                )
                for name, value in columns.items()
            }
        except (TypeError, OverflowError) as error:
            raise ValueError(f"a saved column holds other values: {error}") from error
        filled = Table(self._row_type)
        filled.spawn(ids.size, **arrays)
        self._retire()
        filled._ids[: ids.size] = ids
        self._columns, self._ids = filled._columns, filled._ids
        self._count, self._next_id = ids.size, next_id

    def _field(self, name: str) -> _Field:
        field = self._fields.get(name)
        if field is None:
            raise KeyError(self._unknown(name))
        return field

    def _unknown(self, name: str) -> str:
        close = difflib.get_close_matches(name, self._fields, n=1)
        hint = f"; did you mean {close[0]!r}?" if close else ""
        return f"{self._row_type.__name__} has no field {name!r}{hint}"

    def _fill(self, field: _Field, into: NDArray[Any], value: Any) -> None:
        """Write one value, or one for each row, into part of a column.

        Raises:
            ValueError: If a colour channel is outside 0 to 255.
        """
        given = np.asarray(value)
        if field.dtype == np.uint8 and given.dtype.kind == "i" and given.size:
            if given.min() < 0 or given.max() > 255:
                raise ValueError(f"{field.name} holds colour channels, 0 to 255")
            given = given.astype(np.uint8)
        np.copyto(into, given, casting="same_kind")

    def _reserve(self, rows: int) -> None:
        """Make room for `rows` in all, at least doubling when it grows."""
        if rows <= len(self._ids):
            return
        capacity = max(rows, 2 * len(self._ids), _FIRST_CAPACITY)
        for name, field in self._fields.items():
            grown = np.empty(field.shape(capacity), field.dtype)
            grown[: self._count] = self._columns[name][: self._count]
            self._columns[name] = grown
        ids = np.empty(capacity, np.int64)
        ids[: self._count] = self._ids[: self._count]
        self._ids = ids
        self._retire()

    def _retire(self) -> None:
        """Make the arrays handed out so far read-only."""
        for view in self._views.values():
            view.flags.writeable = False
        self._views.clear()
