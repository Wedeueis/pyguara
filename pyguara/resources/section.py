"""Reading a game's data files strictly.

`DataSection` reads one JSON object field by field. A mistake in the file
raises `DataError`, naming the file and the field, and a field nothing
read is a mistake too, so a misspelled one cannot quietly do nothing.
"""

from __future__ import annotations

import difflib
import json
import math
import re
from collections.abc import Collection, Iterator
from os import PathLike, fspath
from types import TracebackType
from typing import Any, Self

from pyguara import assets
from pyguara.common.types import Color

_HEX = re.compile(r"#[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?")


class DataError(ValueError):
    """Something in a data file is wrong. The message says what and where."""


class DataSection:
    """One object of a data file, read in a `with`.

    Leaving the `with` raises `DataError` for any field nothing read, in it
    or in a section inside it. One with a `with` of its own is checked as that
    ends. The sections inside are of the same class, so a game can add readers
    for its own kinds of value in a subclass.

    Example:
        with DataSection.open("data/sword.json") as section:
            sword = Sword(
                power=section.whole("power", 1),
                kind=section.text("kind", {"blade", "blunt"}),
            )
    """

    def __init__(self, raw: Any, source: str, where: str = "") -> None:
        """Wrap a parsed object.

        Args:
            raw: What the file held here.
            source: The file, for messages.
            where: The path to this object inside the file, for messages.

        Raises:
            DataError: If it is not an object.
        """
        self._source = source
        self._where = where
        if not isinstance(raw, dict):
            raise self.error("", "must be an object")
        self._raw: dict[str, Any] = raw
        self._seen: set[str] = set()
        # The sections inside that were asked for, by where they are.
        self._inside: dict[str, Self] = {}
        self._entered = False

    @classmethod
    def open(cls, path: str | PathLike[str], source: str = "") -> Self:
        """Read a JSON file, from the folder or the pack it shipped in.

        Args:
            path: The file.
            source: What to call it in messages, or `""` for its path.

        Returns:
            Its top-level object.

        Raises:
            DataError: If it cannot be read, or does not hold a JSON object.
        """
        source = source or fspath(path)
        try:
            raw = json.loads(assets.read_text(path))
        except FileNotFoundError as error:
            raise DataError(f"{source}: can't be read: there's no such file") from error
        except OSError as error:
            raise DataError(f"{source}: can't be read: {error.strerror}") from error
        except UnicodeDecodeError as error:
            raise DataError(f"{source}: isn't UTF-8 text") from error
        except json.JSONDecodeError as error:
            raise DataError(
                f"{source}: isn't valid JSON, line {error.lineno}: {error.msg}"
            ) from error
        return cls(raw, source)

    def error(self, key: str, problem: str) -> DataError:
        """Return an error that names this file and one of its fields.

        Args:
            key: The field, or `""` for the whole section.
            problem: What is wrong, to follow the field's name.
        """
        path = self._path(key) if key else self._where
        return DataError(f"{self._source}: {path or 'top level'} {problem}")

    def _path(self, key: str) -> str:
        return f"{self._where}.{key}" if self._where else key

    def __enter__(self) -> Self:
        """Start reading."""
        self._entered = True
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Reject any field nothing read, which is most likely a misspelling."""
        if exc_type is None:
            self._check_all_read()

    def _check_all_read(self) -> None:
        for key in sorted(self._raw.keys() - self._seen):
            close = difflib.get_close_matches(key, self._seen, n=1)
            hint = f"; did you mean {close[0]!r}?" if close else ""
            raise self.error(key, f"isn't a known field{hint}")
        for section in self._inside.values():
            if not section._entered:
                section._check_all_read()

    # Fields

    def raw(self, key: str) -> Any:
        """Return a field as it was written, and count it as read.

        Raises:
            DataError: If it is missing.
        """
        self._seen.add(key)
        if key not in self._raw:
            raise self.error(key, "is missing")
        return self._raw[key]

    def has(self, key: str) -> bool:
        """Return whether an optional field is there."""
        self._seen.add(key)
        return key in self._raw

    def fields(self, allowed: Collection[str] | None = None) -> tuple[str, ...]:
        """Return the names of the fields, in order, without reading them.

        For a section whose field names are the content's own.

        Args:
            allowed: What the names may be, or None for anything.

        Raises:
            DataError: If a name is not allowed.
        """
        return tuple(self._text(key, key, allowed) for key in self._raw)

    # One value

    def number(
        self, key: str, minimum: float = -math.inf, maximum: float = math.inf
    ) -> float:
        """Read a number from `minimum` to `maximum`.

        Raises:
            DataError: If it is missing, not a number, or out of range.
        """
        return float(self._number(self.raw(key), key, minimum, maximum))

    def fraction(self, key: str) -> float:
        """Read a number from 0 to 1. See `number`."""
        return self.number(key, 0.0, 1.0)

    def whole(
        self, key: str, minimum: float = -math.inf, maximum: float = math.inf
    ) -> int:
        """Read a whole number from `minimum` to `maximum`.

        Raises:
            DataError: If it is missing, not whole, or out of range.
        """
        value = self._number(self.raw(key), key, minimum, maximum)
        if value != int(value):
            raise self.error(key, f"must be a whole number, not {value}")
        return int(value)

    def flag(self, key: str) -> bool:
        """Read true or false.

        Raises:
            DataError: If it is missing or anything else.
        """
        value = self.raw(key)
        if not isinstance(value, bool):
            raise self.error(key, f"must be true or false, not {value!r}")
        return value

    def text(self, key: str, allowed: Collection[str] | None = None) -> str:
        """Read a string.

        Args:
            key: The field.
            allowed: What it may be, or None for anything.

        Raises:
            DataError: If it is missing, not a string, or not allowed.
        """
        return self._text(self.raw(key), key, allowed)

    def color(self, key: str) -> Color:
        """Read a colour, written `#RRGGBB` or `#RRGGBBAA`.

        Raises:
            DataError: If it is missing or anything else.
        """
        return self._color(self.text(key), key)

    # Lists

    def numbers(
        self,
        key: str,
        minimum: float = -math.inf,
        maximum: float = math.inf,
        count: int | None = None,
    ) -> tuple[float, ...]:
        """Read a list of numbers. See `number`.

        Args:
            key: The field.
            minimum: The least each may be.
            maximum: The most each may be.
            count: How many there must be, or None for any number.

        Raises:
            DataError: If it is missing, not such a list, or an item is wrong.
        """
        items = self._list(key)
        if count is not None and len(items) != count:
            raise self.error(key, f"must be a list of {count} numbers")
        return tuple(
            float(self._number(item, f"{key}[{index}]", minimum, maximum))
            for index, item in enumerate(items)
        )

    def texts(
        self, key: str, allowed: Collection[str] | None = None
    ) -> tuple[str, ...]:
        """Read a list of strings, with none repeated. See `text`.

        Raises:
            DataError: If it is missing, not a list, or an item is wrong.
        """
        items = tuple(
            self._text(item, f"{key}[{index}]", allowed)
            for index, item in enumerate(self._list(key))
        )
        if len(set(items)) != len(items):
            raise self.error(key, "says the same thing twice")
        return items

    def colors(self, key: str) -> tuple[Color, ...]:
        """Read a list of colours, with at least one. See `color`.

        Raises:
            DataError: If it is missing, empty, or an item is wrong.
        """
        found = tuple(
            self._color(self._text(item, f"{key}[{index}]", None), f"{key}[{index}]")
            for index, item in enumerate(self._list(key))
        )
        if not found:
            raise self.error(key, "needs at least one colour")
        return found

    # Objects

    def section(self, key: str) -> Self:
        """Read a nested object. Asked for again, it is the same section.

        Raises:
            DataError: If it is missing or not an object.
        """
        return self._section(self.raw(key), key)

    def optional_section(self, key: str) -> Self | None:
        """Read a nested object, or return None if the field is not there."""
        return self.section(key) if self.has(key) else None

    def sections(self, key: str) -> Iterator[Self]:
        """Go over a list of objects.

        Raises:
            DataError: If it is missing, not a list, or an item is not an
                object.
        """
        for index, item in enumerate(self._list(key)):
            yield self._section(item, f"{key}[{index}]")

    def named_sections(
        self, allowed: Collection[str] | None = None
    ) -> Iterator[tuple[str, Self]]:
        """Go over the objects of a section whose field names are the content's.

        Args:
            allowed: What the names may be, or None for anything.

        Raises:
            DataError: If a name is not allowed, or a value is not an object.
        """
        for key in self.fields(allowed):
            yield key, self.section(key)

    # Checks

    def _section(self, raw: Any, key: str) -> Self:
        found = self._inside.get(key)
        if found is None:
            found = type(self)(raw, self._source, self._path(key))
            self._inside[key] = found
        return found

    def _list(self, key: str) -> list[Any]:
        value = self.raw(key)
        if not isinstance(value, list):
            raise self.error(key, "must be a list")
        return value

    def _number(self, value: Any, key: str, minimum: float, maximum: float) -> float:
        if (
            isinstance(value, bool)
            or not isinstance(value, int | float)
            or not math.isfinite(value)
        ):
            raise self.error(key, f"must be a number, not {value!r}")
        if value < minimum:
            raise self.error(key, f"must be at least {minimum}, not {value}")
        if value > maximum:
            raise self.error(key, f"must be at most {maximum}, not {value}")
        number: float = value
        return number

    def _text(self, value: Any, key: str, allowed: Collection[str] | None) -> str:
        if not isinstance(value, str):
            raise self.error(key, f"must be text, not {value!r}")
        if allowed is not None and value not in allowed:
            close = difflib.get_close_matches(value, list(allowed), n=1)
            hint = f"; did you mean {close[0]!r}?" if close else ""
            choices = ", ".join(sorted(allowed)) or "nothing yet"
            raise self.error(key, f"is {value!r}, but can only be: {choices}{hint}")
        return value

    def _color(self, text: str, key: str) -> Color:
        if not _HEX.fullmatch(text):
            raise self.error(key, f"must be a colour like #RRGGBB, not {text!r}")
        return Color(*bytes.fromhex(text[1:]))
