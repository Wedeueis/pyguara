"""Wave Function Collapse: constraint-propagation grid generation.

States are caller-defined hashable values (a tile kind, a biome id)
and adjacency is the `AdjacencyRule`s the caller supplies.

The next cell to collapse is chosen through a heap; `_attempt` carries
the invariant that makes the heap sound. The selection order decides
which draw from `rng` lands where, so changing it changes the grid a
seed produces. That is a breaking change for every world already
generated.
"""

from __future__ import annotations

import heapq
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TypeVar

from pyguara.common.grid import Cell, neighbors4
from pyguara.common.random import RandomStream, weighted_choice

# Shared by `generate_wfc()` and `_attempt()`. `AdjacencyRule[S]`
# declares its own `S`: PEP 695 type parameters are scoped per class or
# function, so one used from several scopes stays a TypeVar.
S = TypeVar("S")


class WfcContradictionError(RuntimeError):
    """Every attempt narrowed some cell to zero possible states."""


@dataclass(frozen=True)
class AdjacencyRule[S]:
    """One allowed neighbor pairing.

    Attributes:
        from_state: The state occupying a cell.
        to_state: A state allowed in the neighbor reached by `direction`.
        direction: The offset from the `from_state` cell to that neighbor,
            e.g. `(1, 0)` for "to the east". Directions are not implied
            reciprocal -- a symmetric constraint needs its own rule for
            each direction.
    """

    from_state: S
    to_state: S
    direction: Cell


class _Contradiction(Exception):
    """Internal signal: a cell was narrowed to zero possible states."""


def generate_wfc(
    width: int,
    height: int,
    states: Sequence[S],
    rules: Sequence[AdjacencyRule[S]],
    rng: RandomStream,
    weights: Mapping[S, float] | None = None,
    pinned: Mapping[Cell, S] | None = None,
    neighbor_fn: Callable[[Cell], Sequence[Cell]] = neighbors4,
    max_attempts: int = 20,
) -> dict[Cell, S]:
    """Generate a `width` x `height` grid by Wave Function Collapse.

    Repeatedly collapses the lowest-entropy remaining cell, ties in random
    order, to one of its possible states (weighted, via `weights`), then
    propagates that choice through `rules` to narrow every cell it bears on,
    however far. A rule set
    that paints a cell into zero possible states (a contradiction) restarts
    the whole grid and tries again, up to `max_attempts` -- still
    deterministic overall, since every attempt draws from the same `rng`
    in sequence.

    Args:
        width: Grid width, in cells.
        height: Grid height, in cells.
        states: Every state a cell may end up in. Must be non-empty.
        rules: Adjacency constraints, each holding whichever of its two
            cells is decided first. A `(state, direction)` pair with no
            matching rule leaves that neighbor unconstrained in that
            direction.
        rng: Seeded stream driving every collapse choice.
        weights: Relative odds per state when a cell has several
            possibilities left. Defaults to uniform. A state missing from
            this mapping gets weight 1.0.
        pinned: Cells forced to a specific state before generation starts,
            e.g. a fixed entrance tile. Every key must be in bounds and
            every value must be one of `states`.
        neighbor_fn: Adjacency topology -- `pyguara.common.grid.neighbors4`
            (the default) or `neighbors8` for diagonal adjacency too.
        max_attempts: Retries allowed after a contradiction before giving
            up.

    Returns:
        Every in-bounds cell's final state.

    Raises:
        ValueError: `states` is empty, or `pinned` names an out-of-bounds
            cell or a state not in `states`.
        WfcContradictionError: Every attempt hit a contradiction.
    """
    if not states:
        raise ValueError("generate_wfc: states must not be empty")

    states = list(dict.fromkeys(states))
    cells = [(x, y) for x in range(width) for y in range(height)]
    in_bounds = set(cells)
    pinned = pinned or {}
    state_set = set(states)
    for cell, state in pinned.items():
        if cell not in in_bounds:
            raise ValueError(f"generate_wfc: pinned cell {cell} is out of bounds")
        if state not in state_set:
            raise ValueError(f"generate_wfc: pinned state {state!r} not in states")

    index_of = {state: index for index, state in enumerate(states)}
    allowed: dict[tuple[int, Cell], int] = {}
    for rule in rules:
        if rule.from_state not in index_of:
            continue
        # One whose target is not a state still constrains: nothing meets it.
        met_by = 1 << index_of[rule.to_state] if rule.to_state in index_of else 0
        key = (index_of[rule.from_state], rule.direction)
        allowed[key] = allowed.get(key, 0) | met_by
    neighbors = {
        cell: [
            (neighbor, (neighbor[0] - cell[0], neighbor[1] - cell[1]))
            for neighbor in neighbor_fn(cell)
            if neighbor in in_bounds
        ]
        for cell in cells
    }
    odds = [1.0 if weights is None else weights.get(state, 1.0) for state in states]

    for _ in range(max_attempts):
        try:
            decided = _attempt(
                cells=cells,
                state_count=len(states),
                neighbors=neighbors,
                allowed=allowed,
                rng=rng,
                weights=odds,
                pinned={cell: index_of[state] for cell, state in pinned.items()},
            )
            return {cell: states[index] for cell, index in decided.items()}
        except _Contradiction:
            continue

    raise WfcContradictionError(
        f"generate_wfc: no consistent grid found in {max_attempts} attempts"
    )


class _Compatibility:
    """What each set of states leaves possible beside it.

    A set is an int with a bit per state. Two states may be neighbours if
    neither one's rules refuse the other, so the answer is the same from
    either side.
    """

    def __init__(self, state_count: int, allowed: Mapping[tuple[int, Cell], int]):
        self._count = state_count
        self._everything = (1 << state_count) - 1
        self._allowed = allowed
        self._known: dict[tuple[int, Cell], int] = {}

    def beside(self, possible: int, direction: Cell) -> int:
        """Return every state some member of `possible` can have there."""
        key = (possible, direction)
        found = self._known.get(key)
        if found is None:
            found = 0
            for state in range(self._count):
                if possible >> state & 1:
                    found |= self._beside_one(state, direction)
            self._known[key] = found
        return found

    def _beside_one(self, state: int, direction: Cell) -> int:
        back = (-direction[0], -direction[1])
        found = self._allowed.get((state, direction), self._everything)
        for other in range(self._count):
            if not self._allowed.get((other, back), self._everything) >> state & 1:
                found &= ~(1 << other)
        return found


def _attempt(
    cells: list[Cell],
    state_count: int,
    neighbors: Mapping[Cell, Sequence[tuple[Cell, Cell]]],
    allowed: Mapping[tuple[int, Cell], int],
    rng: RandomStream,
    weights: Sequence[float],
    pinned: Mapping[Cell, int],
) -> dict[Cell, int]:
    """Fill the grid once, or raise `_Contradiction`.

    Args:
        cells: Every cell.
        state_count: How many states there are. They are numbered from 0.
        neighbors: Each cell's neighbours in bounds, with the way to each.
        allowed: The states a state's rules allow each way, as bits.
        rng: Drawn from for the order of ties, and for each choice.
        weights: Each state's odds.
        pinned: Cells decided beforehand.

    Returns:
        The state in each cell.
    """
    possible = dict.fromkeys(cells, (1 << state_count) - 1)
    compatibility = _Compatibility(state_count, allowed)

    # Which of several cells of equal entropy goes first. Drawn, because any
    # fixed order shows in the grid as a direction it grew in.
    turns = list(range(len(cells)))
    rng.shuffle(turns)
    turn = dict(zip(cells, turns, strict=True))

    # Undecided cells ordered by `(entropy, turn)`, lazily invalidated:
    # narrowing a cell pushes a fresh entry rather than rewriting the old
    # one, and an entry is live only while its recorded entropy still matches
    # its cell. That is sound because possibilities only ever shrink, so a
    # superseded entry is always *larger* than the live one and sorts behind
    # it, and no cell ever has two live entries at once.
    #
    # **Only undecided cells are ever pushed.** If a cell narrowed straight to
    # a single state could hold an entry, that entry would still match its
    # cell and be collapsed again -- drawing from `rng` for a choice of one.
    #
    # `turn` is unique per cell, so the `Cell` in the tuple is never compared.
    frontier = [(state_count, turn[cell], cell) for cell in cells if state_count > 1]
    heapq.heapify(frontier)

    def propagate(changed: list[Cell]) -> None:
        """Narrow each neighbour to what a narrowed cell still leaves it.

        From every narrowed cell, not only a decided one: two states left in
        one cell may already rule a third out of the next.

        Raises:
            _Contradiction: If a cell is left nothing.
        """
        while changed:
            cell = changed.pop()
            here = possible[cell]
            for neighbor, direction in neighbors[cell]:
                before = possible[neighbor]
                after = before & compatibility.beside(here, direction)
                if after == before:
                    continue
                if not after:
                    raise _Contradiction
                possible[neighbor] = after
                entropy = after.bit_count()
                if entropy > 1:
                    heapq.heappush(frontier, (entropy, turn[neighbor], neighbor))
                changed.append(neighbor)

    for cell, state in pinned.items():
        possible[cell] = 1 << state
    # Everything first: what a pin or the grid's shape rules out is known
    # before anything is drawn.
    propagate(list(cells))

    while frontier:
        entropy, _, target = heapq.heappop(frontier)
        remaining = possible[target]
        if remaining.bit_count() != entropy:
            # Narrowed or decided since this entry was pushed, so it is
            # not the cell to collapse now. The cell's own live entry is
            # further down the heap, or it needs no entry at all.
            continue
        choices = [
            (state, weights[state])
            for state in range(state_count)
            if remaining >> state & 1
        ]
        possible[target] = 1 << weighted_choice(rng, choices)
        propagate([target])

    return {cell: states.bit_length() - 1 for cell, states in possible.items()}
