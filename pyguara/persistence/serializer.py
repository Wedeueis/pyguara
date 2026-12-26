"""Serialization logic for converting objects to storage formats."""

import dataclasses
import json
from enum import Enum
from typing import Any

import msgpack

from pyguara.common.types import Color, Rect, Vector2
from pyguara.persistence.types import SerializationFormat

_HASHABLE_TAGS = frozenset({"Vector2", "Color", "frozenset"})
"""The tagged values that can be members of a set once decoded."""

# --- Pre-processing for JSON ---


def prepare_for_json(o: Any) -> Any:
    """Recursively convert game objects into what JSON can hold.

    Engine value types, sets and dataclasses become dicts tagged with their
    type. An enum member becomes its value, and a tuple a list: both read
    back as that, as JSON has always written them.

    Args:
        o: The object to convert.

    Raises:
        TypeError: If a set holds something that could not go back into one,
            such as a dataclass.
    """
    # 1. Engine Types
    if isinstance(o, Vector2):
        return {"__type__": "Vector2", "x": o.x, "y": o.y}

    if isinstance(o, Color):
        return {"__type__": "Color", "r": o.r, "g": o.g, "b": o.b, "a": o.a}

    if isinstance(o, Rect):
        return {"__type__": "Rect", "x": o.x, "y": o.y, "w": o.width, "h": o.height}

    # 2. Dataclasses (Components)
    if dataclasses.is_dataclass(o) and not isinstance(o, type):
        data = {}
        # Manually iterate fields to avoid deepcopy issues in asdict
        for field in dataclasses.fields(o):
            value = getattr(o, field.name)
            data[field.name] = prepare_for_json(value)

        if hasattr(o, "__class__"):
            data["__type__"] = o.__class__.__name__
        return data

    # 3. Containers
    if isinstance(o, (list, tuple)):
        return [prepare_for_json(i) for i in o]

    if isinstance(o, dict):
        return {
            k.value if isinstance(k, Enum) else k: prepare_for_json(v)
            for k, v in o.items()
        }

    if isinstance(o, (set, frozenset)):
        items = [prepare_for_json(i) for i in o]
        for item in items:
            _require_set_member(item)
        # A set has no order of its own, and one that changed per process
        # would make every save of the same state a different file.
        items.sort(key=lambda item: json.dumps(item, sort_keys=True))
        return {"__type__": type(o).__name__, "items": items}

    if isinstance(o, Enum):
        return prepare_for_json(o.value)

    # 4. Primitives
    return o


def _require_set_member(item: Any) -> None:
    """Refuse a converted set member that would come back unhashable.

    Raises:
        TypeError: If it, or a part of it, would.
    """
    if isinstance(item, list):
        for part in item:
            _require_set_member(part)
    elif isinstance(item, dict) and item.get("__type__") not in _HASHABLE_TAGS:
        raise TypeError(
            f"A set can be saved with numbers, strings, enums, tuples and engine "
            f"value types in it, not {item.get('__type__', 'a dict')!r}"
        )


def _as_set_member(item: Any) -> Any:
    """Turn a list back into the tuple it was inside a set."""
    return tuple(map(_as_set_member, item)) if isinstance(item, list) else item


# --- Custom Decoders ---


def game_object_hook(dct: dict[str, Any]) -> Any:
    """Rebuild engine value types from their JSON representation.

    Passed to `json.loads` as its `object_hook`.

    Args:
        dct: One decoded JSON object.

    Returns:
        A `Vector2`, `Color`, `Rect`, set or frozenset when the dict carries
        a matching `__type__` tag, otherwise the dict unchanged.
    """
    if "__type__" in dct:
        t = dct["__type__"]

        if t == "Vector2":
            return Vector2(dct["x"], dct["y"])
        if t == "Color":
            return Color(dct["r"], dct["g"], dct["b"], dct.get("a", 255))
        if t == "Rect":
            return Rect(dct["x"], dct["y"], dct["w"], dct["h"])
        if t == "set":
            return {_as_set_member(item) for item in dct["items"]}
        if t == "frozenset":
            return frozenset(_as_set_member(item) for item in dct["items"])

        # Dataclass reconstruction happens here if we have a registry.
        # For now, we leave it as a dict with metadata, letting the loader
        # instantiate the specific Component class.

    return dct


class Serializer:
    """Serialises game data to JSON or MessagePack, and back.

    There is deliberately no pickle format. A save file names its own
    encoding in its header, so supporting pickle meant a file could ask
    to be unpickled -- and `pickle.loads` on bytes the engine did not
    write executes whatever those bytes say. The checksum was no
    obstacle, travelling in the same attacker-written header. JSON and
    MessagePack both decode to inert data.
    """

    def __init__(self, default_format: SerializationFormat = SerializationFormat.JSON):
        """Initialise the serialiser.

        Args:
            default_format: Format used when a call does not name one.
        """
        self.default_format = default_format

    def serialize(
        self, data: Any, format_type: SerializationFormat | None = None
    ) -> bytes:
        """Encode data to bytes.

        Args:
            data: The object graph to encode.
            format_type: Format to use. Defaults to the instance default.

        Returns:
            The encoded bytes.

        Raises:
            ValueError: If the format is not supported.
        """
        fmt = format_type or self.default_format

        if fmt == SerializationFormat.JSON:
            # Pre-process the data tree
            clean_data = prepare_for_json(data)
            return json.dumps(clean_data, indent=2).encode("utf-8")

        elif fmt == SerializationFormat.MSGPACK:
            # prepare_for_json reduces engine value types to tagged dicts,
            # which msgpack packs natively; game_object_hook rebuilds them.
            return bytes(msgpack.packb(prepare_for_json(data), use_bin_type=True))

        raise ValueError(f"Unsupported serialization format: {fmt}")

    def deserialize(
        self, data: bytes, format_type: SerializationFormat | None = None
    ) -> Any:
        """Decode bytes produced by `serialize`.

        Args:
            data: The encoded bytes.
            format_type: Format to use. Defaults to the instance default.

        Returns:
            The decoded object graph.

        Raises:
            ValueError: If the format is not supported.
        """
        fmt = format_type or self.default_format

        if fmt == SerializationFormat.JSON:
            return json.loads(data.decode("utf-8"), object_hook=game_object_hook)

        elif fmt == SerializationFormat.MSGPACK:
            return msgpack.unpackb(
                data, object_hook=game_object_hook, raw=False, strict_map_key=False
            )

        raise ValueError(f"Unsupported serialization format: {fmt}")
