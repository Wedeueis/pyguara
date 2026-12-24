"""A cache of what was made from objects, for as long as each object lives."""

from __future__ import annotations

import weakref
from collections.abc import Callable, Hashable


class OwnedCache[Value]:
    """What was made from an object on the CPU, kept while that object lives.

    Keyed by the object itself, not by its value: two images with the same
    pixels are two uploads.
    """

    def __init__(self, drop: Callable[[Value], None]) -> None:
        """Start empty.

        Args:
            drop: Called with each value once its owner is gone, or at
                `clear`. The garbage collector may be what calls it, on any
                thread, so it must only take note of the value.
        """
        self._drop = drop
        self._entries: dict[
            tuple[int, Hashable], tuple[weakref.ref[object], Value]
        ] = {}

    def __len__(self) -> int:
        """How many values are held."""
        return len(self._entries)

    def get(
        self, owner: object, make: Callable[[], Value], variant: Hashable = None
    ) -> Value:
        """Return what `make` made for `owner`, calling it the first time.

        Args:
            owner: The object it is made from.
            make: Makes it.
            variant: Tells apart several values made from one object.
        """
        key = (id(owner), variant)
        found = self._entries.get(key)
        if found is not None and found[0]() is owner:
            return found[1]
        if found is not None:
            # Its owner is gone and another object has the id already.
            del self._entries[key]
            self._drop(found[1])
        value = make()
        # Weakly, or the cache and what its `drop` reaches would be a cycle,
        # and a graphics device would wait for the collector to be freed.
        this = weakref.ref(self)

        def forget(gone: weakref.ref[object]) -> None:
            cache = this()
            if cache is None:
                return
            # An id is reused once its object is collected, so by now the
            # entry may be another object's.
            entry = cache._entries.get(key)
            if entry is not None and entry[0] is gone:
                del cache._entries[key]
                cache._drop(value)

        self._entries[key] = (weakref.ref(owner, forget), value)
        return value

    def clear(self) -> None:
        """Drop every value, as if each owner were gone."""
        entries, self._entries = self._entries, {}
        for _, value in entries.values():
            self._drop(value)
