"""Graph-based layout generation: scattered points connected into a graph.

An alternative to `bsp.py`'s space partitioning. Points and edges
carry no "room" or "node type" vocabulary. `scatter_points()` is a
plain uniform scatter; `poisson.py` scatters with a minimum spacing.
"""

from __future__ import annotations

from collections.abc import Sequence

from pyguara.common.random import RandomStream
from pyguara.common.types import Rect, Vector2

Edge = tuple[int, int]


def scatter_points(bounds: Rect, count: int, rng: RandomStream) -> list[Vector2]:
    """Return `count` points uniformly distributed within `bounds`.

    No minimum-spacing guarantee -- points may land arbitrarily close
    together, even coincide. A spacing constraint belongs to
    `constraint-placement`, not this function.
    """
    return [
        Vector2(
            rng.uniform(bounds.left, bounds.right),
            rng.uniform(bounds.top, bounds.bottom),
        )
        for _ in range(count)
    ]


def build_graph(
    points: Sequence[Vector2],
    rng: RandomStream,
    extra_edge_chance: float = 0.15,
    extra_edge_max_distance: float | None = None,
) -> list[Edge]:
    """Connect `points` into a graph: a spanning tree plus a few loop edges.

    First builds a minimum spanning tree by Euclidean distance (Prim's
    algorithm, quadratic in the points), guaranteeing every point is reachable from every other --
    the shape a roguelike level graph, RTS influence graph, or TD path
    network all need. Then rolls each remaining pair independently at
    `extra_edge_chance` to add loops, optionally restricted to pairs
    within `extra_edge_max_distance` so loops stay local instead of
    cutting across the whole map.

    Args:
        points: Node positions. Order fixes each point's index (0-based)
            -- edges reference points by that index.
        rng: Seeded stream driving the loop-edge rolls. The spanning tree
            itself is deterministic given `points`' order alone.
        extra_edge_chance: Probability of keeping each non-tree pair as an
            extra edge. 0.0 returns a pure spanning tree (the fewest
            possible edges that stay connected); higher values add loops.
        extra_edge_max_distance: Only pairs at or under this distance are
            candidates for an extra edge. `None` (the default) considers
            every pair.

    Returns:
        Edges as `(i, j)` index pairs into `points`, `i < j`, spanning
        tree edges first, then any extra edges sorted by distance. Empty
        if `points` has fewer than 2 entries.
    """
    n = len(points)
    if n < 2:
        return []

    # Each point still outside the tree, with its shortest edge to a point
    # inside. Equal lengths go to the lower tree point, then the lower outside.
    nearest = {j: (points[0].distance_to(points[j]), 0) for j in range(1, n)}
    tree_edges: list[Edge] = []
    while nearest:
        _, i, j = min((*link, j) for j, link in nearest.items())
        del nearest[j]
        tree_edges.append((min(i, j), max(i, j)))
        for other, link in nearest.items():
            nearest[other] = min(link, (points[j].distance_to(points[other]), j))

    tree_edge_set = set(tree_edges)
    candidates: list[tuple[float, Edge]] = []
    for i in range(n):
        for j in range(i + 1, n):
            edge = (i, j)
            if edge in tree_edge_set:
                continue
            distance = points[i].distance_to(points[j])
            if (
                extra_edge_max_distance is not None
                and distance > extra_edge_max_distance
            ):
                continue
            candidates.append((distance, edge))
    candidates.sort(key=lambda pair: (pair[0], pair[1]))

    extra_edges = [edge for _, edge in candidates if rng.random() < extra_edge_chance]

    return tree_edges + extra_edges
