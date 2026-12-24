"""What a prefab is once everything it extends is applied.

The one place `extends` is followed and prefab data is merged, for the
factory and for variants alike. Nothing here changes what it is given, and
the result shares with it whatever no layer overrides.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, NoReturn, TypeVar

from pyguara.prefabs.types import PrefabChild, PrefabData

PrefabResolver = Callable[[str], PrefabData | None]
"""Turns a prefab's path or name into its data, or None if there is none."""

_K = TypeVar("_K")
_V = TypeVar("_V")
_T = TypeVar("_T")


class ReadOnlyDict(dict[_K, _V]):
    """A dictionary that refuses to change. A deep copy of it is a plain one."""

    def _refuse(self, *args: Any, **kwargs: Any) -> NoReturn:
        raise TypeError("prefab data in a cache is shared; change a copy.deepcopy()")

    __setitem__ = __delitem__ = _refuse
    clear = pop = popitem = setdefault = update = __ior__ = _refuse

    def __reduce__(self) -> tuple[Any, ...]:
        """Copy and pickle as a plain dictionary."""
        return dict, (), None, None, iter(self.items())


class ReadOnlyList(list[_T]):
    """A list that refuses to change. A deep copy of it is a plain one."""

    def _refuse(self, *args: Any, **kwargs: Any) -> NoReturn:
        raise TypeError("prefab data in a cache is shared; change a copy.deepcopy()")

    __setitem__ = __delitem__ = __iadd__ = __imul__ = _refuse
    append = extend = insert = remove = pop = clear = sort = reverse = _refuse

    def __reduce__(self) -> tuple[Any, ...]:
        """Copy and pickle as a plain list."""
        return list, (), None, iter(self)


def frozen(prefab: PrefabData) -> PrefabData:
    """Return the same prefab, its data read-only all the way down."""
    return PrefabData(
        name=prefab.name,
        version=prefab.version,
        components=read_only(prefab.components),
        children=ReadOnlyList(
            PrefabChild(
                prefab=child.prefab,
                offset=read_only(child.offset),
                name=child.name,
                overrides=read_only(child.overrides),
            )
            for child in prefab.children
        ),
        extends=prefab.extends,
        tags=ReadOnlyList(prefab.tags),
    )


def is_frozen(prefab: PrefabData) -> bool:
    """Whether `frozen` made this, so what is worked out from it stays true."""
    return isinstance(prefab.components, ReadOnlyDict)


def read_only(value: Any) -> Any:
    """Return a copy of nested mappings and lists that refuses to change."""
    if isinstance(value, Mapping):
        return ReadOnlyDict((key, read_only(item)) for key, item in value.items())
    if isinstance(value, list):
        return ReadOnlyList(read_only(item) for item in value)
    return value


def flatten(prefab: PrefabData, resolver: PrefabResolver | None) -> PrefabData:
    """Return a prefab with its `extends` chain applied.

    Component data is merged field by field, the prefab over what it extends.
    Tags are those of both. Children are those of both, the inherited first;
    one with the `name` of an inherited child takes its place.

    Raises:
        ValueError: If the chain has a cycle, or names a prefab that does
            not resolve.
    """
    layers = [prefab]
    chain: list[str] = []
    while (extends := layers[-1].extends) is not None:
        if extends in chain:
            raise ValueError(
                f"Prefab inheritance cycle detected: {' -> '.join([*chain, extends])}"
            )
        chain.append(extends)
        parent = resolver(extends) if resolver is not None else None
        if parent is None:
            why = "did not load" if resolver else "needs a prefab resolver to load"
            raise ValueError(
                f"prefab {layers[-1].name!r} extends {extends!r}, which {why}"
            )
        layers.append(parent)
    if len(layers) == 1:
        return prefab

    components: Mapping[str, Any] = {}
    children: list[PrefabChild] = []
    tags: dict[str, None] = {}
    for layer in reversed(layers):
        components = merge(components, layer.components)
        children = _merge_children(children, layer.children)
        tags.update(dict.fromkeys(layer.tags))
    return PrefabData(
        name=prefab.name,
        version=prefab.version,
        components=dict(components),
        children=children,
        tags=list(tags),
    )


def merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    """Return `base` with `override` on top, mappings merged key by key.

    Anything else replaces what was there. Both are left as they are, and the
    result holds their values, not copies.
    """
    result = dict(base)
    for key, value in override.items():
        below = result.get(key)
        if isinstance(below, Mapping) and isinstance(value, Mapping):
            result[key] = merge(below, value)
        else:
            result[key] = value
    return result


def _merge_children(
    inherited: list[PrefabChild], own: list[PrefabChild]
) -> list[PrefabChild]:
    places = {child.name: at for at, child in enumerate(inherited) if child.name}
    result = list(inherited)
    for child in own:
        at = places.get(child.name) if child.name else None
        if at is None:
            result.append(child)
        else:
            result[at] = child
    return result
