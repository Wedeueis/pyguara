"""Read one field of a decoded JSON object, or say what is wrong with it.

For data from a file or another machine: each reader raises `ValueError`
naming the field, rather than letting a wrong value through.
"""

import math
from typing import Any


def read_number(data: dict[str, Any], key: str, default: float) -> float:
    """Read a finite number.

    Raises:
        ValueError: If it is anything else.
    """
    value = data.get(key, default)
    try:
        if type(value) in (int, float) and math.isfinite(value):
            return float(value)
    except OverflowError:
        pass
    raise ValueError(f"{key} must be a finite number, got {value!r:.40}")


def read_duration(data: dict[str, Any], key: str, default: float) -> float:
    """Read a number of seconds, 0 or more.

    Raises:
        ValueError: If it is anything else.
    """
    value = read_number(data, key, default)
    if value < 0:
        raise ValueError(f"{key} cannot be negative, got {value!r}")
    return value


def read_whole(data: dict[str, Any], key: str, default: int | None = None) -> int:
    """Read a whole number.

    Raises:
        ValueError: If it is anything else, or absent without a default.
    """
    value = data.get(key, default)
    if type(value) is not int:
        raise ValueError(f"{key} must be a whole number, got {value!r}")
    return value


def read_text(data: dict[str, Any], key: str, default: str | None = None) -> str:
    """Read a string.

    Raises:
        ValueError: If it is anything else, or absent without a default.
    """
    value = data.get(key, default)
    if not isinstance(value, str):
        raise ValueError(f"{key} must be a string, got {value!r}")
    return value


def read_pair(data: dict[str, Any], key: str) -> tuple[float, float] | None:
    """Read two finite numbers, or None when absent.

    Raises:
        ValueError: If it is anything else.
    """
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError(f"{key} must be two numbers, got {value!r}")
    x, y = value
    return read_number({key: x}, key, 0.0), read_number({key: y}, key, 0.0)


def read_list(data: dict[str, Any], key: str) -> list[Any]:
    """Read a list, empty when absent.

    Raises:
        ValueError: If it is anything else.
    """
    value = data.get(key, [])
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"{key} must be a list, got {type(value).__name__}")
    return list(value)


def read_mapping(value: Any, what: str) -> dict[str, Any]:
    """Return `value` if it is a dictionary.

    Raises:
        ValueError: If it is not.
    """
    if not isinstance(value, dict):
        raise ValueError(f"{what} must be an object, got {type(value).__name__}")
    return value
