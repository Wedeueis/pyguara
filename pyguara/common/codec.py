"""Values to JSON and back, by the type a field declares.

Scene files, prefabs, the configuration and the editor's operations all
read and write the values of dataclasses. This is the one place that says
what each looks like: a `Vector2` is `{"x": 1, "y": 2}` or `[1, 2]`, an enum
is its value or its member's name.
"""

from __future__ import annotations

import copy
import dataclasses
import math
import sys
import types
import typing
from collections.abc import Callable
from enum import Enum
from typing import (
    Any,
    Literal,
    NamedTuple,
    NewType,
    Union,
    get_args,
    get_origin,
    get_type_hints,
)
from weakref import WeakKeyDictionary

from pyguara.common.modifiers import ModifiableValue
from pyguara.common.types import Color, Rect, Vector2

_SCALARS = (bool, int, float, str)


def encode(
    value: Any,
    special: Callable[[Any], Any] | None = None,
    unknown: Callable[[Any], Any] | None = None,
) -> Any:
    """Return the JSON form of a value.

    A tuple becomes a list and a set a sorted one, the keys of a dictionary
    become strings, and a dataclass an object of its public fields, less
    those its constructor does not take. A `ModifiableValue` is its base:
    the modifiers belong to whatever put them there.

    Args:
        value: What to encode.
        special: Asked about each value first. It returns `NotImplemented`
            for one it leaves to this function.
        unknown: Gives the form of a value that has none. Without it, such a
            value is returned as it is.

    Returns:
        The JSON form.
    """
    # `type() in` and not `isinstance`, so an `IntEnum` goes to the enums.
    if value is None or type(value) in _SCALARS:
        return value
    if special is not None:
        handled = special(value)
        if handled is not NotImplemented:
            return handled

    def inner(item: Any) -> Any:
        return encode(item, special, unknown)

    if isinstance(value, Vector2):
        return {"x": float(value.x), "y": float(value.y)}
    if isinstance(value, Enum):
        return inner(value.value)
    if isinstance(value, ModifiableValue):
        return value.base
    if isinstance(value, (list, tuple)):
        return [inner(item) for item in value]
    if isinstance(value, (set, frozenset)):
        # Sorted, so that the same value always writes the same file.
        return sorted((inner(item) for item in value), key=repr)
    if isinstance(value, dict):
        return {
            key.name if isinstance(key, Enum) else str(key): inner(item)
            for key, item in value.items()
        }
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {
            field.name: inner(getattr(value, field.name))
            for field in dataclasses.fields(value)
            if field.init and not field.name.startswith("_")
        }
    # A NumPy number, for one, is a subclass of Python's.
    for scalar in _SCALARS:
        if isinstance(value, scalar):
            return scalar(value)
    return value if unknown is None else unknown(value)


class FieldTypes(NamedTuple):
    """What is needed to build a dataclass from data.

    Attributes:
        hints: The type of each field, by name.
        assignable: The fields that data may name.
        unresolved: The fields whose annotation does not resolve, and why.
    """

    hints: dict[str, Any]
    assignable: frozenset[str]
    unresolved: dict[str, str]


class ValueCodec:
    """Turns decoded JSON into the values a dataclass's fields declare.

    Strict, it refuses a number, a string or a container that is not what
    was declared. Otherwise it takes such a value as it is, as Python does
    when code assigns it. Either way an engine value type, an enum or a
    dataclass that cannot be made from the data raises.

    What it returns shares nothing with the data, except a resource.
    """

    def __init__(self, *, strict: bool = True) -> None:
        """Create a codec that knows the engine's value types.

        Args:
            strict: Whether a plain value of another type is refused.
        """
        self._strict = strict
        self._parent: ValueCodec | None = None
        self._converters = dict(_BUILT_IN)
        # Weak, so that a class replaced by a hot reload can go.
        self._fields: WeakKeyDictionary[type, FieldTypes] = WeakKeyDictionary()
        # Decides which member of a union a value is meant for.
        self._strictly = self
        if not strict:
            self._strictly = ValueCodec()
            self._strictly._converters.clear()
            self._strictly._parent = self

    def child(self) -> ValueCodec:
        """Return a codec that also knows what this one does, now or later.

        What is registered on it stays with it.
        """
        made = ValueCodec(strict=self._strict)
        made._parent = self
        made._converters.clear()
        made._strictly._parent = made
        return made

    def clear(self) -> None:
        """Forget what was registered here.

        What a `child()` has from the codec it was made from stays.
        """
        self._converters = {} if self._parent is not None else dict(_BUILT_IN)
        self._fields.clear()

    def _converter(self, kind: Any) -> Callable[[Any], Any] | None:
        """Return how a type is made, if there is a way of its own."""
        found = self._converters.get(kind)
        if found is None and self._parent is not None:
            return self._parent._converter(kind)
        return found

    def register(self, kind: type, converter: Callable[[Any], Any]) -> None:
        """Say how a type is made from data, in place of the usual way.

        Args:
            kind: The type a field declares.
            converter: Makes one from the data, or raises `ValueError`. It
                is given a copy, which it may keep or change.
        """
        self._converters[kind] = lambda value: converter(copied(value))

    def decode(self, value: Any, declared: Any) -> Any:
        """Turn a value into the type a field declares.

        Args:
            value: Decoded JSON, or a value already of that type.
            declared: The field's resolved annotation.

        Returns:
            The value as that type. One whose annotation says nothing that
            can be checked, such as `Any`, comes back as it is.

        Raises:
            ValueError: If it cannot be one.
        """
        # What most fields are comes first: spawning goes through here.
        if value is not None:
            converter = self._converter(declared)
            if converter is not None:
                return converter(value)
            if type(value) is declared and declared in _SCALARS:
                return value
        if isinstance(declared, NewType):
            return self.decode(value, declared.__supertype__)
        origin = get_origin(declared)
        if origin in (Union, types.UnionType):
            return self._decode_union(value, declared)
        kind = origin or declared
        if value is None and origin is not Literal:
            if (
                self._strict
                and isinstance(kind, type)
                and kind not in (Any, type(None))
            ):
                raise ValueError(_expected(_described(declared), value))
            return None
        if origin is Literal:
            allowed = get_args(declared)
            if self._strict and value not in allowed:
                either = " or ".join(map(repr, allowed))
                raise ValueError(_expected(either, value))
            return value
        if kind in (list, tuple, set, frozenset, dict):
            return self._decode_container(value, declared, kind)
        if not isinstance(declared, type) or declared is Any:
            return copied(value)
        if issubclass(declared, Enum):
            return _to_enum(value, declared)
        if declared in _SCALARS:
            return self._decode_scalar(value, declared)
        if dataclasses.is_dataclass(declared) and not isinstance(value, declared):
            if isinstance(value, dict):
                return self.build(declared, value)
            if self._strict:
                raise ValueError(
                    _expected(f"an object with {declared.__name__}'s fields", value)
                )
        elif self._strict and not _uncheckable(declared):
            if not isinstance(value, declared):
                raise ValueError(_expected(_described(declared), value))
        return copied(value)

    def build(self, cls: type, data: dict[str, Any]) -> Any:
        """Make a dataclass from an object of its fields.

        A field left out keeps its default.

        Args:
            cls: The dataclass.
            data: Its fields' values, by name.

        Returns:
            The instance.

        Raises:
            ValueError: If the data names a field there is none of, or a
                value cannot be what its field declares.
            TypeError: If a field without a default is left out.
        """
        hints, assignable, unresolved = self.fields_of(cls)
        # A name that matches no field is an authoring mistake: a typo, a
        # renamed field, the wrong class. Dropping it would hide that until
        # the value was missing.
        unknown = set(data) - assignable
        if unknown:
            raise ValueError(
                f"{cls.__name__} has no field(s) {sorted(unknown)}; "
                f"valid fields: {sorted(assignable)}"
            )
        made: dict[str, Any] = {}
        for name, value in data.items():
            if name in unresolved:
                raise ValueError(
                    f"{cls.__name__}.{name} cannot be set from data: its type "
                    f"annotation does not resolve ({unresolved[name]})"
                )
            try:
                made[name] = self.decode(value, hints[name])
            except ValueError as error:
                raise ValueError(f"{cls.__name__}.{name}: {error}") from error
        return cls(**made)

    def fields_of(self, cls: type) -> FieldTypes:
        """Return a dataclass's field types, worked out once.

        Resolving them evaluates every annotation, which costs far more than
        building an instance.
        """
        known = self._fields.get(cls)
        if known is None:
            hints, unresolved = _resolve_hints(cls)
            assignable = frozenset(
                f.name
                for f in dataclasses.fields(cls)
                if f.init and not f.name.startswith("_")
            )
            known = FieldTypes(hints, assignable, unresolved)
            self._fields[cls] = known
        return known

    def _decode_union(self, value: Any, declared: Any) -> Any:
        """Decode as the first member that takes the value.

        Raises:
            ValueError: If none does.
        """
        members = [m for m in get_args(declared) if m is not type(None)]
        if value is None and len(members) < len(get_args(declared)):
            return None
        if len(members) == 1:
            return self.decode(value, members[0])
        # One it already is, before one it could be made into: `"7"` for an
        # `int | str` is a string.
        for member in members:
            if isinstance(member, type) and type(value) is member:
                return copied(value)
        strict, self._strict = self._strict, True
        try:
            for member in members:
                try:
                    return self.decode(value, member)
                except ValueError:
                    continue
        finally:
            self._strict = strict
        if self._strict:
            raise ValueError(_expected(_described(declared), value))
        return copied(value)

    def _decode_scalar(self, value: Any, declared: type) -> Any:
        """Decode a bool, a number or a string.

        Raises:
            ValueError: If it is another type, and this codec is strict.
        """
        # A bool is an int to Python, and neither is meant where the other is.
        if isinstance(value, bool) or declared in (bool, str):
            if isinstance(value, declared) and (declared is bool) is isinstance(
                value, bool
            ):
                return value
        elif isinstance(value, (int, float)):
            if declared is float:
                return float(value)
            if isinstance(value, int):
                return value
            # JSON has one kind of number, so 3 may arrive as 3.0.
            if value.is_integer():
                return int(value)
        if self._strict:
            raise ValueError(_expected(_described(declared), value))
        return copied(value)

    def _decode_container(self, value: Any, declared: Any, kind: Any) -> Any:
        """Decode a container and what it holds.

        Raises:
            ValueError: If an item cannot be what is declared; or, when this
                codec is strict, if the value is no such container.
        """
        inside = get_args(declared)
        if kind is dict:
            if isinstance(value, dict):
                if not inside:
                    return copied(value)
                return {
                    self._decode_key(key, inside[0]): self.decode(item, inside[1])
                    for key, item in value.items()
                }
        elif isinstance(value, (list, tuple, set, frozenset)):
            if not inside:
                return kind(copied(value))
            if kind is not tuple:
                return kind(self.decode(item, inside[0]) for item in value)
            if inside[-1] is Ellipsis:
                return tuple(self.decode(item, inside[0]) for item in value)
            if len(inside) == len(value):
                return tuple(map(self.decode, value, inside))
        if self._strict:
            raise ValueError(_expected(_described(declared), value))
        return copied(value)

    def _decode_key(self, key: Any, declared: Any) -> Any:
        """Decode a dictionary's key, which JSON writes as a string.

        Raises:
            ValueError: If it cannot be what is declared.
        """
        if declared in (int, float) and isinstance(key, str):
            try:
                return declared(key)
            except ValueError:
                pass
        return self.decode(key, declared)


def decode(value: Any, declared: Any) -> Any:
    """Turn a value into the type a field declares, refusing any other.

    `ValueCodec.decode()`, for the engine's own value types.

    Args:
        value: Decoded JSON, or a value already of that type.
        declared: The field's resolved annotation.

    Returns:
        The value as that type.

    Raises:
        ValueError: If it cannot be one.
    """
    return _STRICT.decode(value, declared)


def copied(value: Any) -> Any:
    """Return a value nothing else holds. A resource is shared."""
    if value is None or isinstance(value, (str, int, float)):
        return value
    return copy.deepcopy(value)


def type_names(declared: Any) -> str:
    """Name an annotation's types for a message, None left out."""
    if get_origin(declared) not in (Union, types.UnionType):
        return getattr(declared, "__name__", str(declared))
    return " or ".join(
        type_names(member) for member in get_args(declared) if member is not type(None)
    )


def _described(declared: Any) -> str:
    """Say in words what a value of an annotation is."""
    words = {
        bool: "true or false",
        int: "an integer",
        float: "a number",
        str: "a string",
    }
    return words.get(declared) or type_names(declared)


def _expected(what: str, value: Any) -> str:
    return f"expected {what}, got {value!r}"


def _uncheckable(declared: type) -> bool:
    """Whether `isinstance` says nothing of a type: a Protocol, a TypedDict."""
    return (
        declared is object
        or typing.is_typeddict(declared)
        or getattr(declared, "_is_protocol", False)
    )


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _to_vector2(value: Any) -> Vector2:
    """Make a `Vector2` from `{"x": .., "y": ..}` or `[x, y]`.

    Raises:
        ValueError: If the data is neither, or a coordinate is no number.
    """
    if isinstance(value, Vector2):
        return value
    x: Any = None
    y: Any = None
    if isinstance(value, dict) and set(value) == {"x", "y"}:
        x, y = value["x"], value["y"]
    elif isinstance(value, (list, tuple)) and len(value) == 2:
        x, y = value
    if not (_is_number(x) and _is_number(y)):
        raise ValueError(_expected('a Vector2 as {"x": .., "y": ..} or [x, y]', value))
    return Vector2(x, y)


def _to_color(value: Any) -> Color:
    """Make a `Color` from an object, 3 or 4 channels, or hex.

    Raises:
        ValueError: If the data is none of those, or a channel is no number.
    """
    if isinstance(value, Color):
        return value
    channels: list[Any] = []
    if isinstance(value, str):
        try:
            return Color.from_hex(value)
        except ValueError:
            pass
    elif isinstance(value, dict):
        if {"r", "g", "b"} <= set(value) <= {"r", "g", "b", "a"}:
            channels = [value[name] for name in "rgba" if name in value]
    elif isinstance(value, (list, tuple)) and len(value) in (3, 4):
        channels = list(value)
    if not channels or not all(map(_is_number, channels)):
        raise ValueError(
            _expected(
                'a Color as {"r", "g", "b"[, "a"]}, [r, g, b(, a)] or "#rrggbb"', value
            )
        )
    return Color(*channels)


def _to_rect(value: Any) -> Rect:
    """Make a `Rect` from an object or `[x, y, width, height]`.

    Raises:
        ValueError: If the data is neither, or a value is not a finite number.
    """
    if isinstance(value, Rect):
        return copy.copy(value)
    names = ("x", "y", "width", "height")
    numbers: list[Any] = []
    if isinstance(value, dict) and set(value) == set(names):
        numbers = [value[name] for name in names]
    elif isinstance(value, (list, tuple)) and len(value) == 4:
        numbers = list(value)
    if not numbers or not all(_is_number(n) and math.isfinite(n) for n in numbers):
        raise ValueError(
            _expected(
                'a Rect as {"x", "y", "width", "height"} or [x, y, width, height]',
                value,
            )
        )
    return Rect(*numbers)


def _to_modifiable(value: Any) -> ModifiableValue:
    """Make a `ModifiableValue` with this base, and no modifiers yet.

    Raises:
        ValueError: If the data is no number.
    """
    if isinstance(value, ModifiableValue):
        return copy.deepcopy(value)
    if not _is_number(value):
        raise ValueError(_expected("a number", value))
    return ModifiableValue(float(value))


def _to_enum(value: Any, enum_type: type[Enum]) -> Enum:
    """Resolve an enum from its member's name, in any case, or its value.

    Raises:
        ValueError: If neither matches, naming every member.
    """
    if isinstance(value, enum_type):
        return value
    if isinstance(value, str) and value in enum_type.__members__:
        return enum_type[value]
    # Asked before the names are compared, so that an enum which refuses a
    # retired value by name is heard.
    try:
        found = enum_type(tuple(value) if isinstance(value, list) else value)
    except ValueError:
        pass
    else:
        # `True` is 1 to Python, and so would be the member that 1 is.
        if isinstance(found.value, bool) is isinstance(value, bool):
            return found
    if isinstance(value, str):
        wanted = value.strip().lower()
        for member in enum_type:
            if wanted in (member.name.lower(), str(member.value).lower()):
                return member
    valid = ", ".join(enum_type.__members__)
    raise ValueError(
        f"{value!r} is not a valid {enum_type.__name__} (expected one of: {valid})"
    )


def _resolve_hints(cls: type) -> tuple[dict[str, Any], dict[str, str]]:
    """Resolve a dataclass's field types, field by field if need be.

    An annotation naming a type imported only for type checking cannot be
    resolved at run time. Only that field is left out: its name maps, in
    the second result, to why it did not resolve.
    """
    fields = dataclasses.fields(cls)
    try:
        hints = get_type_hints(cls)
    except (NameError, TypeError):
        pass
    else:
        return {f.name: hints.get(f.name, f.type) for f in fields}, {}
    resolved: dict[str, Any] = {}
    unresolved: dict[str, str] = {}
    for f in fields:
        owner = next(
            k for k in cls.__mro__ if f.name in getattr(k, "__annotations__", {})
        )
        annotation = owner.__annotations__[f.name]
        if not isinstance(annotation, str):
            resolved[f.name] = annotation
            continue
        namespace = vars(sys.modules[owner.__module__])
        try:
            # What `get_type_hints` does for the whole class, one field at a
            # time, on annotations from the engine's or the game's own code.
            resolved[f.name] = eval(annotation, namespace, dict(vars(owner)))  # noqa: S307
        except (NameError, TypeError) as error:
            unresolved[f.name] = str(error)
    return resolved, unresolved


_BUILT_IN: dict[Any, Callable[[Any], Any]] = {
    Vector2: _to_vector2,
    Color: _to_color,
    Rect: _to_rect,
    ModifiableValue: _to_modifiable,
}

_STRICT = ValueCodec()
