"""Tests for the generic A* pathfinding package."""

import itertools
import math
import random
from collections import Counter

import pytest

from pyguara.ai.pathfinding import (
    AStarPathfinder,
    DiagonalDistance,
    EuclideanDistance,
    GridGraph,
    ManhattanDistance,
    OctileDistance,
    path_to_world_coords,
    smooth_path,
    world_to_grid_coords,
)
from pyguara.ai.pathfinding.flow_field import dijkstra_map
from pyguara.common.grid import neighbors4, neighbors8
from pyguara.common.types import Vector2


class TestHeuristicFunctions:
    """Test heuristic distance functions."""

    def test_manhattan_distance(self):
        """Manhattan distance should be sum of absolute differences."""
        h = ManhattanDistance()
        assert h.estimate((0, 0), (3, 4)) == 7
        assert h.estimate((5, 5), (5, 5)) == 0
        assert h.estimate((0, 0), (10, 0)) == 10

    def test_euclidean_distance(self):
        """Straight-line distance, in what a diagonal step costs."""
        h = EuclideanDistance()
        assert h.estimate((0, 0), (3, 4)) == pytest.approx(5.0, rel=0.001)
        assert h.estimate((0, 0), (0, 0)) == 0.0
        assert h.estimate((0, 0), (1, 1)) == pytest.approx(1.414, rel=0.01)

    def test_diagonal_distance(self):
        """Diagonal distance should be max of dx, dy."""
        h = DiagonalDistance()
        assert h.estimate((0, 0), (3, 4)) == 4
        assert h.estimate((0, 0), (5, 3)) == 5
        assert h.estimate((0, 0), (0, 0)) == 0

    def test_octile_distance(self):
        """Octile distance should account for diagonal cost."""
        h = OctileDistance()
        # Straight line
        assert h.estimate((0, 0), (5, 0)) == pytest.approx(5.0)
        # Pure diagonal
        assert h.estimate((0, 0), (5, 5)) == pytest.approx(5 * 1.414, rel=0.01)
        # Mixed
        assert h.estimate((0, 0), (3, 5)) > 0


class TestGridGraph:
    """Test GridGraph functionality."""

    def test_grid_creation(self):
        """GridGraph should initialize with correct dimensions."""
        grid = GridGraph(width=10, height=20)

        assert grid.width == 10
        assert grid.height == 20

    def test_all_cells_passable_initially(self):
        """All cells should be passable by default."""
        grid = GridGraph(width=5, height=5)

        for x in range(5):
            for y in range(5):
                assert grid.is_passable((x, y))

    def test_add_wall(self):
        """Should be able to add walls."""
        grid = GridGraph(width=5, height=5)
        grid.walls.add((2, 3))

        assert not grid.is_passable((2, 3))
        assert grid.is_passable((2, 2))
        assert grid.is_passable((3, 3))

    def test_remove_wall(self):
        """Should be able to remove walls."""
        grid = GridGraph(width=5, height=5)
        grid.walls.add((2, 3))
        grid.walls.discard((2, 3))

        assert grid.is_passable((2, 3))

    def test_out_of_bounds(self):
        """Out of bounds cells should fail in_bounds."""
        grid = GridGraph(width=5, height=5)

        assert not grid.in_bounds((-1, 0))
        assert not grid.in_bounds((0, -1))
        assert not grid.in_bounds((5, 0))
        assert not grid.in_bounds((0, 5))

    def test_get_neighbors_cardinal(self):
        """Should get cardinal neighbors when diagonal disabled."""
        grid = GridGraph(width=5, height=5, allow_diagonal=False)
        neighbors = list(grid.get_neighbors((2, 2)))

        assert len(neighbors) == 4
        assert (2, 1) in neighbors  # North
        assert (3, 2) in neighbors  # East
        assert (2, 3) in neighbors  # South
        assert (1, 2) in neighbors  # West

    def test_get_neighbors_diagonal(self):
        """Should get all 8 neighbors when diagonal enabled."""
        grid = GridGraph(width=5, height=5, allow_diagonal=True)
        neighbors = list(grid.get_neighbors((2, 2)))

        assert len(neighbors) == 8

    def test_get_neighbors_corner(self):
        """Corner cells should have fewer neighbors."""
        grid = GridGraph(width=5, height=5, allow_diagonal=True)
        neighbors = list(grid.get_neighbors((0, 0)))

        assert len(neighbors) == 3  # Only SE, S, E

    def test_get_neighbors_with_walls(self):
        """Walls should block neighbors."""
        grid = GridGraph(width=5, height=5, allow_diagonal=False)
        grid.walls.add((2, 1))  # North
        grid.walls.add((3, 2))  # East

        neighbors = list(grid.get_neighbors((2, 2)))

        assert len(neighbors) == 2
        assert (2, 1) not in neighbors
        assert (3, 2) not in neighbors

    def test_diagonal_corner_cutting_prevention(self):
        """A diagonal move must be refused when either flanking orthogonal
        cell is a wall, even though the diagonal destination itself is
        open -- the standard "no cutting through a solid corner" rule
        (wayfinder ticket 28/32), matching the pre-generic GridMap's
        behavior."""
        grid = GridGraph(width=5, height=5, allow_diagonal=True)
        # Wall directly north of (2, 2); the NE diagonal (3, 1) is open,
        # but the flanking cell (2, 1) is a wall, so NE must be blocked.
        grid.walls.add((2, 1))

        neighbors = list(grid.get_neighbors((2, 2)))

        assert (3, 1) not in neighbors  # NE blocked -- cuts the (2, 1) wall
        assert (3, 2) in neighbors  # E still open
        assert (2, 3) in neighbors  # S still open
        assert (3, 3) in neighbors  # SE still open -- no wall flanks it

    def test_diagonal_corner_cutting_blocked_by_either_flank(self):
        """Either flanking wall alone is enough to block the diagonal, not
        just both simultaneously."""
        grid = GridGraph(width=5, height=5, allow_diagonal=True)
        grid.walls.add((3, 2))  # East flank of the NE diagonal only

        neighbors = list(grid.get_neighbors((2, 2)))

        assert (3, 1) not in neighbors  # NE blocked by the east flank alone
        assert (2, 1) in neighbors  # N still open (not diagonal)

    def test_diagonal_corner_cutting_at_grid_edge(self):
        """An out-of-bounds flanking cell blocks the diagonal too, matching
        the deleted GridMap's is_walkable() semantics exactly (bounds and
        wall-checking were one combined predicate there)."""
        grid = GridGraph(width=5, height=5, allow_diagonal=True)

        # At the top edge (y=0), the north flank of any diagonal is out of
        # grid bounds.
        neighbors = list(grid.get_neighbors((2, 0)))

        assert (3, -1) not in neighbors  # NE: flank (2, -1) out of bounds
        assert (1, -1) not in neighbors  # NW: flank (2, -1) out of bounds
        assert (3, 1) in neighbors  # SE still open -- both flanks in bounds
        assert (1, 1) in neighbors  # SW still open -- both flanks in bounds

    def test_diagonal_open_corner_still_allowed(self):
        """No regression on the common case: a diagonal move through a
        fully open corner (no walls, in bounds) stays allowed."""
        grid = GridGraph(width=5, height=5, allow_diagonal=True)

        neighbors = list(grid.get_neighbors((2, 2)))

        assert len(neighbors) == 8

    def test_cost_orthogonal_vs_diagonal(self):
        """Diagonal movement should cost more than orthogonal."""
        grid = GridGraph(width=5, height=5)

        assert grid.cost((2, 2), (3, 2)) == pytest.approx(1.0)
        assert grid.cost((2, 2), (3, 3)) == pytest.approx(1.414)

    def test_clear_walls(self):
        """Should be able to clear all walls at once."""
        grid = GridGraph(width=5, height=5)
        grid.walls.add((1, 1))
        grid.walls.add((2, 2))
        grid.walls.add((3, 3))

        grid.walls.clear()

        assert grid.is_passable((1, 1))
        assert grid.is_passable((2, 2))
        assert grid.is_passable((3, 3))


class TestAStarPathfinder:
    """Test the generic A* solver against a GridGraph."""

    def test_straight_line_path(self):
        """Should find straight line path when no obstacles."""
        grid = GridGraph(width=10, height=10)
        pathfinder = AStarPathfinder()

        path = pathfinder.find_path(
            grid, start=(0, 0), goal=(5, 0), heuristic=ManhattanDistance()
        )

        assert path is not None
        assert path[0] == (0, 0)
        assert path[-1] == (5, 0)
        assert len(path) == 6  # 0,1,2,3,4,5

    def test_diagonal_path(self):
        """Should find diagonal path when allowed."""
        grid = GridGraph(width=10, height=10, allow_diagonal=True)
        pathfinder = AStarPathfinder()

        path = pathfinder.find_path(
            grid, start=(0, 0), goal=(5, 5), heuristic=EuclideanDistance()
        )

        assert path is not None
        assert path[0] == (0, 0)
        assert path[-1] == (5, 5)
        # Diagonal path should be shorter than cardinal-only
        assert len(path) <= 11

    def test_path_around_obstacle(self):
        """Should find path around obstacles."""
        grid = GridGraph(width=10, height=10)
        # Create wall
        for y in range(1, 9):
            grid.walls.add((5, y))

        pathfinder = AStarPathfinder()
        path = pathfinder.find_path(
            grid, start=(0, 5), goal=(9, 5), heuristic=EuclideanDistance()
        )

        assert path is not None
        assert path[0] == (0, 5)
        assert path[-1] == (9, 5)
        # Path should go around the wall
        assert (5, 5) not in path

    def test_no_path_available(self):
        """Should return None when no path exists."""
        grid = GridGraph(width=10, height=10)
        # Create complete wall
        for y in range(10):
            grid.walls.add((5, y))

        pathfinder = AStarPathfinder()
        path = pathfinder.find_path(
            grid, start=(0, 5), goal=(9, 5), heuristic=EuclideanDistance()
        )

        assert path is None

    def test_start_equals_goal(self):
        """Should return single-point path when start equals goal."""
        grid = GridGraph(width=10, height=10)
        pathfinder = AStarPathfinder()

        path = pathfinder.find_path(
            grid, start=(5, 5), goal=(5, 5), heuristic=EuclideanDistance()
        )

        assert path == [(5, 5)]

    def test_different_heuristics(self):
        """Should work with every heuristic."""
        grid = GridGraph(width=10, height=10)
        pathfinder = AStarPathfinder()

        for heuristic in [
            ManhattanDistance(),
            EuclideanDistance(),
            DiagonalDistance(),
            OctileDistance(),
        ]:
            path = pathfinder.find_path(
                grid, start=(0, 0), goal=(5, 5), heuristic=heuristic
            )
            assert path is not None
            assert path[0] == (0, 0)
            assert path[-1] == (5, 5)

    def test_cardinal_only_movement(self):
        """Should only use cardinal directions when diagonal disabled."""
        grid = GridGraph(width=10, height=10, allow_diagonal=False)
        pathfinder = AStarPathfinder()

        path = pathfinder.find_path(
            grid, start=(0, 0), goal=(2, 2), heuristic=ManhattanDistance()
        )

        assert path is not None
        # Check each step is cardinal (only one coord changes at a time)
        for i in range(len(path) - 1):
            curr = path[i]
            next_pos = path[i + 1]
            dx = abs(next_pos[0] - curr[0])
            dy = abs(next_pos[1] - curr[1])
            assert dx + dy == 1  # Exactly one step in one direction

    def test_complex_maze(self):
        """Should find path through complex maze."""
        grid = GridGraph(width=20, height=20)

        # Create maze-like structure
        for x in range(5, 15):
            grid.walls.add((x, 5))
        for y in range(5, 15):
            grid.walls.add((5, y))
        for x in range(5, 15):
            grid.walls.add((x, 14))
        # Leave openings
        grid.walls.discard((10, 5))
        grid.walls.discard((5, 10))

        pathfinder = AStarPathfinder()
        path = pathfinder.find_path(
            grid, start=(0, 0), goal=(10, 10), heuristic=EuclideanDistance()
        )

        assert path is not None
        assert path[0] == (0, 0)
        assert path[-1] == (10, 10)

    def test_dynamic_obstacle_replanning(self):
        """Should handle dynamic obstacles by replanning."""
        grid = GridGraph(width=10, height=10, allow_diagonal=False)
        pathfinder = AStarPathfinder()

        # Find initial path (straight line)
        path1 = pathfinder.find_path(
            grid, start=(0, 0), goal=(9, 0), heuristic=ManhattanDistance()
        )
        assert path1 is not None
        original_length = len(path1)

        # Add obstacle in the way
        grid.walls.add((5, 0))

        # Replan
        path2 = pathfinder.find_path(
            grid, start=(0, 0), goal=(9, 0), heuristic=ManhattanDistance()
        )
        assert path2 is not None
        assert (5, 0) not in path2
        # New path should be longer (goes around)
        assert len(path2) > original_length


class TestAStarGenericGraph:
    """A* over a graph whose nodes are not order-comparable.

    ``Node`` is bound only to ``Hashable``; before the monotonic tie-breaker
    a priority tie made heapq compare the node objects and raise
    ``TypeError: '<' not supported``. Priority ties are the common case, not
    the exotic one.
    """

    class _Cell:
        """Hashable, equatable, deliberately NOT ordered."""

        def __init__(self, name: str) -> None:
            self.name = name

        def __hash__(self) -> int:
            return hash(self.name)

        def __eq__(self, other: object) -> bool:
            return isinstance(other, type(self)) and other.name == self.name

        def __repr__(self) -> str:
            return f"_Cell({self.name})"

    class _DiamondGraph:
        """A -> B, A -> C, B -> D, C -> D; every edge costs 1."""

        def __init__(self, a, b, c, d) -> None:
            self._adj = {a: [b, c], b: [d], c: [d], d: []}

        def get_neighbors(self, node):
            return iter(self._adj[node])

        def cost(self, from_node, to_node) -> float:
            return 1.0

    class _ZeroHeuristic:
        """Uniform h == 0, so B and C are pushed with an identical priority."""

        def estimate(self, current, goal) -> float:
            return 0.0

    def test_priority_tie_with_unordered_nodes(self):
        """Equal priorities must not force a comparison of the nodes."""
        a, b, c, d = (self._Cell(n) for n in "ABCD")
        graph = self._DiamondGraph(a, b, c, d)

        path = AStarPathfinder().find_path(graph, a, d, self._ZeroHeuristic())

        assert path is not None
        assert path[0] == a
        assert path[-1] == d
        assert len(path) == 3  # A -> (B or C) -> D

    def test_unreachable_goal_returns_none(self):
        """A disconnected goal still returns None, not a crash."""
        a, b, c, d = (self._Cell(n) for n in "ABCD")
        island = self._Cell("Z")
        graph = self._DiamondGraph(a, b, c, d)

        path = AStarPathfinder().find_path(graph, a, island, self._ZeroHeuristic())

        assert path is None


class TestPathSmoothing:
    """Test path smoothing functionality."""

    def test_smooth_straight_path(self):
        """Straight path should remain unchanged."""
        grid = GridGraph(width=10, height=10)
        path = [(0, 0), (1, 0), (2, 0), (3, 0), (4, 0), (5, 0)]

        smoothed = smooth_path(path, grid)

        assert smoothed == [(0, 0), (5, 0)]

    def test_smooth_empty_path(self):
        """Empty path should remain empty."""
        grid = GridGraph(width=10, height=10)
        path = []

        smoothed = smooth_path(path, grid)

        assert smoothed == []

    def test_smooth_single_point(self):
        """Single point path should remain unchanged."""
        grid = GridGraph(width=10, height=10)
        path = [(0, 0)]

        smoothed = smooth_path(path, grid)

        assert smoothed == [(0, 0)]

    def test_smooth_two_points(self):
        """Two point path should remain unchanged."""
        grid = GridGraph(width=10, height=10)
        path = [(0, 0), (5, 5)]

        smoothed = smooth_path(path, grid)

        assert smoothed == [(0, 0), (5, 5)]

    def test_smooth_removes_unnecessary_waypoints(self):
        """Should remove waypoints with clear line of sight."""
        grid = GridGraph(width=10, height=10)
        # L-shaped path that could be diagonal
        path = [(0, 0), (1, 0), (2, 0), (2, 1), (2, 2)]

        smoothed = smooth_path(path, grid)

        # Should skip intermediate points
        assert len(smoothed) < len(path)
        assert smoothed[0] == (0, 0)
        assert smoothed[-1] == (2, 2)

    def test_smooth_respects_walls(self):
        """Should not cut through walls."""
        grid = GridGraph(width=10, height=10)
        grid.walls.add((1, 1))  # Block diagonal

        # Path goes around obstacle
        path = [(0, 0), (1, 0), (2, 0), (2, 1), (2, 2)]

        smoothed = smooth_path(path, grid)

        # Should keep waypoints that can't be skipped
        assert smoothed[0] == (0, 0)
        assert smoothed[-1] == (2, 2)
        # Can't go directly due to wall
        assert (1, 1) not in smoothed


class TestCoordinateConversion:
    """Test coordinate conversion utilities."""

    def test_world_to_grid_basic(self):
        """Should convert world coords to grid coords."""
        cell_size = 32.0
        world_pos = Vector2(64.0, 96.0)

        grid_pos = world_to_grid_coords(world_pos, cell_size)

        assert grid_pos == (2, 3)

    def test_world_to_grid_with_offset(self):
        """Should account for world offset."""
        cell_size = 32.0
        world_pos = Vector2(96.0, 128.0)
        offset = Vector2(32.0, 32.0)

        grid_pos = world_to_grid_coords(world_pos, cell_size, offset)

        assert grid_pos == (2, 3)

    def test_world_to_grid_origin(self):
        """Origin should map to (0, 0)."""
        cell_size = 32.0
        world_pos = Vector2(0.0, 0.0)

        grid_pos = world_to_grid_coords(world_pos, cell_size)

        assert grid_pos == (0, 0)

    def test_world_to_grid_negative_coords_floor_not_truncate(self):
        """A point left of / above the origin floors, it does not truncate.

        ``int()`` rounds toward zero, so ``-10`` would land in cell 0 and
        ``-40`` in cell -1 -- one cell too high, and a sign flip near the
        axis. The cell containing ``-10`` (with cell_size 32) is ``-1``.
        """
        cell_size = 32.0

        assert world_to_grid_coords(Vector2(-1.0, -1.0), cell_size) == (-1, -1)
        assert world_to_grid_coords(Vector2(-10.0, -31.0), cell_size) == (-1, -1)
        assert world_to_grid_coords(Vector2(-32.0, -32.0), cell_size) == (-1, -1)
        assert world_to_grid_coords(Vector2(-33.0, -64.0), cell_size) == (-2, -2)

    def test_world_to_grid_offset_puts_origin_inside_playfield(self):
        """With an offset, local coords go negative -- and must still floor.

        A centered grid (offset at the play area's middle) resolves points in
        the top-left quadrant to negative cells; truncation collapsed that
        whole quadrant onto row/column 0.
        """
        cell_size = 32.0
        offset = Vector2(100.0, 100.0)

        # 10px left of and above the offset origin -> cell (-1, -1).
        assert world_to_grid_coords(Vector2(90.0, 90.0), cell_size, offset) == (-1, -1)
        # On the origin -> (0, 0).
        assert world_to_grid_coords(Vector2(100.0, 100.0), cell_size, offset) == (0, 0)
        # 40px right/below -> (1, 1).
        assert world_to_grid_coords(Vector2(140.0, 140.0), cell_size, offset) == (1, 1)

    def test_round_trip_conversion_negative_cell(self):
        """world -> grid -> world -> grid is stable in the negative quadrant."""
        cell_size = 32.0
        original = Vector2(-70.0, -145.0)

        grid_pos = world_to_grid_coords(original, cell_size)
        world_center = path_to_world_coords([grid_pos], cell_size)[0]

        assert world_to_grid_coords(world_center, cell_size) == grid_pos

    def test_path_to_world_coords_basic(self):
        """Should convert grid path to world coords."""
        path = [(0, 0), (1, 0), (1, 1)]
        cell_size = 32.0

        world_path = path_to_world_coords(path, cell_size)

        assert len(world_path) == 3
        assert world_path[0] == Vector2(16.0, 16.0)  # Center of (0,0)
        assert world_path[1] == Vector2(48.0, 16.0)  # Center of (1,0)
        assert world_path[2] == Vector2(48.0, 48.0)  # Center of (1,1)

    def test_path_to_world_coords_with_offset(self):
        """Should account for world offset."""
        path = [(0, 0), (1, 1)]
        cell_size = 32.0
        offset = Vector2(100.0, 200.0)

        world_path = path_to_world_coords(path, cell_size, offset)

        assert world_path[0] == Vector2(116.0, 216.0)
        assert world_path[1] == Vector2(148.0, 248.0)

    def test_path_to_world_coords_empty(self):
        """Empty path should return empty list."""
        path = []
        cell_size = 32.0

        world_path = path_to_world_coords(path, cell_size)

        assert world_path == []

    def test_round_trip_conversion(self):
        """Converting world -> grid -> world should be consistent."""
        cell_size = 32.0
        original = Vector2(100.0, 150.0)

        # World -> Grid
        grid_pos = world_to_grid_coords(original, cell_size)

        # Grid -> World (center of cell)
        world_path = path_to_world_coords([grid_pos], cell_size)
        result = world_path[0]

        # Should be in same cell
        grid_result = world_to_grid_coords(result, cell_size)
        assert grid_result == grid_pos


class TestPathfindingIntegration:
    """Test complete pathfinding workflows."""

    def test_find_and_smooth_path(self):
        """Should find and smooth path."""
        grid = GridGraph(width=20, height=20)
        pathfinder = AStarPathfinder()

        # Find path
        path = pathfinder.find_path(
            grid, start=(0, 0), goal=(10, 10), heuristic=EuclideanDistance()
        )
        assert path is not None

        # Smooth it
        smoothed = smooth_path(path, grid)
        assert len(smoothed) <= len(path)
        assert smoothed[0] == (0, 0)
        assert smoothed[-1] == (10, 10)

    def test_find_convert_and_smooth(self):
        """Complete workflow: find, convert, smooth."""
        grid = GridGraph(width=20, height=20)
        pathfinder = AStarPathfinder()
        cell_size = 32.0

        # Add some obstacles
        for i in range(5, 15):
            grid.walls.add((10, i))
        grid.walls.discard((10, 10))  # Opening

        # Find path
        path = pathfinder.find_path(
            grid, start=(0, 0), goal=(19, 19), heuristic=EuclideanDistance()
        )
        assert path is not None

        # Smooth
        smoothed = smooth_path(path, grid)

        # Convert to world coords
        world_path = path_to_world_coords(smoothed, cell_size)

        assert len(world_path) > 0
        assert isinstance(world_path[0], Vector2)

    def test_pathfinding_with_moving_agent(self):
        """Simulate agent following path."""
        grid = GridGraph(width=10, height=10)
        pathfinder = AStarPathfinder()

        # Find path
        path = pathfinder.find_path(
            grid, start=(0, 0), goal=(9, 9), heuristic=EuclideanDistance()
        )
        assert path is not None

        # Simulate movement along path
        current_pos = path[0]
        for waypoint in path[1:]:
            # Check distance to next waypoint
            dx = waypoint[0] - current_pos[0]
            dy = waypoint[1] - current_pos[1]
            dist = (dx * dx + dy * dy) ** 0.5

            # Should be reachable in one step
            assert dist <= 1.5  # Allow diagonal

            current_pos = waypoint

        # Should reach goal
        assert current_pos == (9, 9)


class TestGridNeighborsMatchTheirDefinition:
    """`get_neighbors` is inlined for speed; this is what it was inlined from.

    The native flow field replicates its yield order bit-exactly, so the
    comparison is on the ordered list rather than the set, and it includes
    out-of-bounds nodes, where the corner rule's flanks are off the grid.
    """

    @staticmethod
    def _by_definition(grid: GridGraph, node: tuple[int, int]) -> list[tuple[int, int]]:
        x, y = node
        result = []
        for cell in neighbors8(node) if grid.allow_diagonal else neighbors4(node):
            if not (grid.in_bounds(cell) and grid.is_passable(cell)):
                continue
            dx, dy = cell[0] - x, cell[1] - y
            if abs(dx) == 1 and abs(dy) == 1:
                flanks = ((x + dx, y), (x, y + dy))
                if not all(grid.in_bounds(f) and grid.is_passable(f) for f in flanks):
                    continue
            result.append(cell)
        return result

    @pytest.mark.parametrize("allow_diagonal", [True, False])
    @pytest.mark.parametrize("seed", range(8))
    def test_every_node_yields_the_same_ordered_list(
        self, seed: int, allow_diagonal: bool
    ) -> None:
        rng = random.Random(seed)
        width, height = rng.randint(1, 9), rng.randint(1, 9)
        grid = GridGraph(width, height, allow_diagonal=allow_diagonal)
        density = rng.choice((0.0, 0.2, 0.5))
        grid.walls = {
            (x, y)
            for x in range(width)
            for y in range(height)
            if rng.random() < density
        }

        for x in range(-2, width + 2):
            for y in range(-2, height + 2):
                assert list(grid.get_neighbors((x, y))) == self._by_definition(
                    grid, (x, y)
                ), (x, y)


def _walk_cost(graph: GridGraph, path: list[tuple[int, int]]) -> float:
    return sum(graph.cost(a, b) for a, b in itertools.pairwise(path))


def _rough_ground(seed: int, size: int = 14) -> GridGraph:
    rng = random.Random(seed)
    graph = GridGraph(size, size)
    for x in range(size):
        for y in range(size):
            if (x, y) in ((0, 0), (size - 1, size - 1)):
                continue
            if rng.random() < 0.2:
                graph.walls.add((x, y))
            elif rng.random() < 0.3:
                graph.weights[x, y] = rng.choice([1.5, 2.0, 5.0])
    return graph


class TestThePathIsTheShortest:
    @pytest.mark.parametrize("heuristic", [OctileDistance(), EuclideanDistance()])
    def test_it_costs_what_an_exhaustive_search_finds(self, heuristic) -> None:
        compared = 0
        for seed in range(150):
            graph = _rough_ground(seed)
            goal = (graph.width - 1, graph.height - 1)
            costs = dijkstra_map(graph, [(0, 0)])
            path = AStarPathfinder().find_path(graph, (0, 0), goal, heuristic)
            if goal not in costs:
                assert path is None
                continue
            assert path is not None
            compared += 1
            assert _walk_cost(graph, path) == pytest.approx(costs[goal], abs=1e-9)
        assert compared > 50

    @pytest.mark.parametrize("heuristic", [OctileDistance(), EuclideanDistance()])
    def test_the_estimate_never_exceeds_the_cost(self, heuristic) -> None:
        """What makes the path the shortest, over open ground."""
        costs = dijkstra_map(GridGraph(30, 30), [(0, 0)])

        for cell, cost in costs.items():
            assert heuristic.estimate((0, 0), cell) <= cost + 1e-9

    def test_no_cell_is_expanded_twice(self) -> None:
        class Counting(GridGraph):
            expanded: Counter[tuple[int, int]] = Counter()

            def get_neighbors(self, node):
                self.expanded[node] += 1
                return super().get_neighbors(node)

        for seed in range(30):
            rough = _rough_ground(seed)
            graph = Counting(rough.width, rough.height)
            graph.walls, graph.weights = rough.walls, rough.weights
            graph.expanded = Counter()
            AStarPathfinder().find_path(graph, (0, 0), (13, 13), OctileDistance())
            assert max(graph.expanded.values(), default=0) <= 1


class TestSmoothingKeepsOffCorners:
    def test_a_line_past_a_solid_corner_keeps_its_waypoint(self) -> None:
        graph = GridGraph(4, 4)
        graph.walls.add((1, 0))
        path = [(0, 0), (0, 1), (1, 1)]

        assert smooth_path(path, graph) == path

    def test_a_smoothed_path_never_touches_a_wall(self) -> None:
        for seed in range(60):
            graph = _rough_ground(seed)
            graph.weights.clear()
            path = AStarPathfinder().find_path(
                graph, (0, 0), (13, 13), OctileDistance()
            )
            if path is None:
                continue
            for a, b in itertools.pairwise(smooth_path(path, graph)):
                for step in range(201):
                    x = a[0] + (b[0] - a[0]) * step / 200
                    y = a[1] + (b[1] - a[1]) * step / 200
                    # Off the very border, where the line belongs to both.
                    fx, fy = (x + 0.5) % 1.0, (y + 0.5) % 1.0
                    if min(fx, fy, 1 - fx, 1 - fy) > 0.02:
                        cell = (math.floor(x + 0.5), math.floor(y + 0.5))
                        assert graph.is_passable(cell), (seed, a, b, cell)
