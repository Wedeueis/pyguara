import math

import pytest

from pyguara.common.types import Vector2
from pyguara.graphics.components.camera import Camera2D
from pyguara.graphics.pipeline.batch import Batcher
from pyguara.graphics.pipeline.queue import RenderQueue
from pyguara.graphics.pipeline.viewport import Viewport
from pyguara.graphics.types import RenderCommand


# Mocks
class MockTexture:
    def __init__(self, name):
        self.name = name


def test_queue_sorting():
    queue = RenderQueue()

    t = MockTexture("t")
    # Add unsorted
    queue.push(RenderCommand(t, Vector2(0, 0), layer=10, z_index=5))
    queue.push(RenderCommand(t, Vector2(0, 0), layer=0, z_index=0))
    queue.push(RenderCommand(t, Vector2(0, 0), layer=10, z_index=1))

    queue.sort()

    cmds = queue.commands
    # Layer 0 first
    assert cmds[0].layer == 0
    # Layer 10, Z 1
    assert cmds[1].z_index == 1
    # Layer 10, Z 5
    assert cmds[2].z_index == 5


def test_batcher_logic():
    batcher = Batcher()
    camera = Camera2D(800, 600)
    viewport = Viewport(0, 0, 800, 600)

    t1 = MockTexture("t1")
    t2 = MockTexture("t2")

    cmds = [
        RenderCommand(t1, Vector2(0, 0), 0, 0),
        RenderCommand(t1, Vector2(10, 10), 0, 0),
        RenderCommand(t2, Vector2(20, 20), 0, 0),  # Break batch
        RenderCommand(t1, Vector2(30, 30), 0, 0),  # New batch
    ]

    batches = batcher.create_batches(cmds, camera, viewport)

    assert len(batches) == 3
    assert batches[0].texture == t1
    assert len(batches[0].destinations) == 2

    assert batches[1].texture == t2
    assert len(batches[1].destinations) == 1

    assert batches[2].texture == t1
    assert len(batches[2].destinations) == 1


def test_camera_world_to_screen():
    cam = Camera2D(800, 600)  # Center is 400, 300
    cam.position = Vector2(0, 0)  # Camera at world origin

    # Point at world origin should be at screen center
    screen_pos = cam.world_to_screen(Vector2(0, 0))
    assert screen_pos == Vector2(400, 300)

    # Point at (100, 0) -> (500, 300)
    screen_pos = cam.world_to_screen(Vector2(100, 0))
    assert screen_pos == Vector2(500, 300)

    # Zoom
    cam.zoom = 2.0
    screen_pos = cam.world_to_screen(Vector2(100, 0))
    # Relative 100 * 2 = 200. Center 400. Result 600.
    assert screen_pos.x == 600


def test_world_to_screen_matches_the_batcher_transform():
    """One definition: `world_to_screen` is exactly what the batcher applies.

    The batcher does `screen = world * zoom + camera.screen_offset(viewport)`
    (batch.py). If `world_to_screen` computes anything else, hit-testing
    against `screen_to_world` silently disagrees with what is drawn -- issue
    #23. This pins them together for a fullscreen *and* an offset viewport.
    """
    camera = Camera2D(800, 600)
    camera.position = Vector2(120, -40)
    camera.zoom = 1.5

    for viewport in (
        Viewport(0, 0, 800, 600),  # fullscreen
        Viewport(100, 50, 600, 400),  # letterboxed / split-screen
    ):
        offset = camera.screen_offset(viewport)
        for point in (Vector2(0, 0), Vector2(250, 90), Vector2(-30, 400)):
            expected = point * camera.zoom + offset
            assert camera.world_to_screen(point, viewport) == expected


def test_world_to_screen_round_trips_with_an_explicit_viewport():
    camera = Camera2D(800, 600)
    camera.position = Vector2(50, 50)
    camera.zoom = 2.0
    viewport = Viewport(100, 50, 600, 400)

    point = Vector2(123, 456)
    restored = camera.screen_to_world(camera.world_to_screen(point, viewport), viewport)

    assert abs(restored.x - point.x) < 1e-6
    assert abs(restored.y - point.y) < 1e-6


def test_a_turned_camera_turns_the_world_the_other_way():
    camera = Camera2D(800, 600)
    camera.position = Vector2(100, 100)
    camera.rotation = math.pi / 2

    # A quarter turn clockwise: what was to the right is now above.
    on_screen = camera.world_to_screen(Vector2(150, 100))
    assert (on_screen.x, on_screen.y) == pytest.approx((400, 250))
    back = camera.screen_to_world(on_screen)
    assert (back.x, back.y) == pytest.approx((150, 100))


def test_a_turned_cameras_view_bounds_hold_every_corner():
    camera = Camera2D(800, 600)
    camera.rotation = 0.7
    view = camera.get_view_bounds()
    for corner in ((0, 0), (800, 0), (0, 600), (800, 600)):
        point = camera.screen_to_world(Vector2(*corner))
        assert view.x - 1 <= point.x <= view.x + view.width + 1
        assert view.y - 1 <= point.y <= view.y + view.height + 1


def test_get_view_bounds_honours_an_explicit_viewport():
    camera = Camera2D(800, 600)
    camera.position = Vector2(0, 0)
    camera.zoom = 2.0

    bounds = camera.get_view_bounds(Viewport(0, 0, 400, 200))

    # 400x200 viewport at zoom 2 sees 200x100 world units, centred on (0, 0).
    assert (bounds.width, bounds.height) == (200, 100)
    assert (bounds.centerx, bounds.centery) == (0, 0)


def test_viewport_aspect_ratio():
    # 100x100 window, target 2.0 (should be 100x50)
    vp = Viewport.create_best_fit(100, 100, 2.0)

    assert vp.width == 100
    assert vp.height == 50
    assert vp.y == 25  # Centered vertically (offset)

    # 100x100 window, target 0.5 (should be 50x100)
    vp = Viewport.create_best_fit(100, 100, 0.5)
    assert vp.width == 50
    assert vp.height == 100
    assert vp.x == 25  # Centered horizontally
