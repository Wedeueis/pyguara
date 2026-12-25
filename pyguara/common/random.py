"""A serializable random-number stream.

`RandomStream` wraps `random.Random` so gameplay code holds an
explicit source of randomness that can be seeded and snapshotted,
unlike the global `random` module.

`restore_state()` accepts state that has been through JSON, where the
tuples `random.Random.getstate()` returns come back as lists.
"""

from __future__ import annotations

import math
import random
from collections.abc import MutableSequence, Sequence
from typing import Any, TypeVar

# Used by `RandomStream.choice()`, a method on a non-generic class, so it
# stays a TypeVar. `weighted_choice[T]` declares its own: a PEP 695
# parameter is scoped to the one function or class that declares it.
T = TypeVar("T")


def _retuple(value: Any) -> Any:
    """Recursively convert lists back to tuples (undoes a JSON round trip)."""
    if isinstance(value, list):
        return tuple(_retuple(item) for item in value)
    return value


class RandomStream:
    """A single, independently seedable source of randomness."""

    __slots__ = ("_rng",)

    def __init__(self, seed: int | None = None) -> None:
        """Create a stream, optionally seeded for a reproducible sequence."""
        self._rng = random.Random(seed)

    def reseed(self, seed: int) -> None:
        """Start again as a new stream of this seed, for whoever holds this one."""
        self._rng.seed(seed)

    def random(self) -> float:
        """Return a float in [0.0, 1.0)."""
        return self._rng.random()

    def uniform(self, a: float, b: float) -> float:
        """Return a float N such that a <= N <= b."""
        return self._rng.uniform(a, b)

    def randint(self, a: int, b: int) -> int:
        """Return an integer N such that a <= N <= b."""
        return self._rng.randint(a, b)

    def choice(self, seq: Sequence[T]) -> T:
        """Return a random element from a non-empty sequence."""
        return self._rng.choice(seq)

    def shuffle(self, seq: MutableSequence[Any]) -> None:
        """Shuffle a mutable sequence in place."""
        self._rng.shuffle(seq)

    def get_state(self) -> tuple[Any, ...]:
        """Return the stream's full internal state, for `restore_state()`."""
        return self._rng.getstate()

    def restore_state(self, state: Sequence[Any]) -> None:
        """Restore state previously returned by `get_state()`.

        Accepts state that has been through a JSON round trip (lists in
        place of tuples) as well as the raw tuple `get_state()` returns.
        """
        self._rng.setstate(_retuple(state))


def weighted_choice[T](rng: RandomStream, choices: Sequence[tuple[T, float]]) -> T:
    """Pick one item from `choices`, weighted by each entry's own weight.

    Originated in `kits/loot` (drop tables); moved here once `kits/procgen`
    needed the same primitive for Wave Function Collapse's per-cell state
    pick -- a generic RNG utility, not a loot-specific one.

    Args:
        rng: Seeded stream driving the roll.
        choices: `(item, weight)` pairs. Weights need not sum to 1 -- each
            item's odds are its own weight over the total. A weight of 0
            is never picked.

    Returns:
        One item from `choices`.

    Raises:
        ValueError: If `choices` is empty, a weight is negative or not
            finite, or none is above 0.
    """
    if not choices:
        raise ValueError("weighted_choice: choices must not be empty")

    for item, weight in choices:
        if not (math.isfinite(weight) and weight >= 0):
            raise ValueError(
                f"weighted_choice: the weight of {item!r} must be a finite "
                f"number, 0 or more, got {weight}"
            )
    total = sum(weight for _, weight in choices)
    if not (math.isfinite(total) and total > 0):
        raise ValueError("weighted_choice: total weight must be positive")

    roll = rng.uniform(0, total)
    cumulative = 0.0
    picked = choices[0][0]
    for item, weight in choices:
        if weight == 0:
            continue
        picked = item
        cumulative += weight
        if roll < cumulative:
            break
    # The last one that can be picked, when rounding puts the roll past it.
    return picked
