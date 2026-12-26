"""Turning component field values into JSON, and back.

What `pyguara.common.codec` does for a scene file, so a value Studio reports
looks like the value there.

A value that cannot be encoded (a texture, a material, a live
callback) comes back as `{"__unencodable__": "<repr>"}`, not `null`,
which would read as an empty field.
"""

from __future__ import annotations

from typing import Any

from pyguara.common import codec
from pyguara.common.types import Color, Vector2
from pyguara.scene.serializer import resource_reference

UNENCODABLE_KEY = "__unencodable__"
"""Marks a value that has no JSON form, holding its `repr`.

Distinct from `null`, which means the field genuinely holds None.
"""


def encode(value: Any) -> Any:
    """Return a JSON-serializable form of `value`.

    Args:
        value: Any component field value.

    Returns:
        The encoded value. Anything without a JSON form comes back as
        `{"__unencodable__": "<repr>"}` rather than None.
    """
    return codec.encode(value, resource_reference, _marked)


def _marked(value: Any) -> dict[str, str]:
    return {UNENCODABLE_KEY: repr(value)}


def is_encodable(value: Any) -> bool:
    """Whether `encode` can represent `value` in JSON.

    Args:
        value: The value to test.

    Returns:
        True when encoding it loses nothing an editor or agent needs.
    """
    encoded = encode(value)
    return not (isinstance(encoded, dict) and UNENCODABLE_KEY in encoded)


def decode(value: Any, target_type: Any = None) -> Any:
    """Turn an encoded value back into the Python value a field wants.

    Args:
        value: An encoded value, as `encode` produces.
        target_type: The field's declared type, when known. Without it,
            `{"x":..,"y":..}` and `{"r":..,"g":..}` are still recognised by
            shape, which is what makes an agent's JSON work without it
            having to name types.

    Returns:
        The decoded value.

    Raises:
        ValueError: If the value cannot be decoded into `target_type`, or is
            a marker being written back. The message says what would be
            taken, because the caller is often an agent that can correct
            itself from it.
    """
    if isinstance(value, dict) and UNENCODABLE_KEY in value:
        raise ValueError(
            f"{value[UNENCODABLE_KEY]} has no JSON form and cannot be set "
            f"this way. It is reported for reading only."
        )
    if target_type is None:
        target_type = _type_by_shape(value)
    return codec.decode(value, target_type)


def _type_by_shape(value: Any) -> Any:
    """Return the value type an object's keys say it is, or `Any`."""
    if isinstance(value, dict):
        if set(value) == {"x", "y"}:
            return Vector2
        if {"r", "g", "b"} <= set(value) <= {"r", "g", "b", "a"}:
            return Color
    return Any


def type_name(value: Any) -> str:
    """Return a readable type name for an encoded field's value.

    Args:
        value: The live (unencoded) value.

    Returns:
        The type's name, or "None" for a null value -- a field holding
        None has no useful runtime type, and saying "NoneType" to an agent
        suggests one.
    """
    if value is None:
        return "None"
    return type(value).__name__
