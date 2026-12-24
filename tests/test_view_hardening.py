"""Cameras, buffers and viewports: what a frame's view is made of."""

from __future__ import annotations

import math
from typing import Any

import pytest

from pyguara.common.random import RandomStream
from pyguara.common.types import Color, Rect, Vector2
from pyguara.graphics.components.camera import (
    Camera2D,
    CameraFollowConstraints,
    CameraShake,
)
from pyguara.graphics.pipeline.framebuffer import FramebufferManager
from pyguara.graphics.pipeline.graph import RenderGraph
from pyguara.graphics.pipeline.render_system import RenderSystem
from pyguara.graphics.pipeline.viewport import Viewport
from pyguara.graphics.types import RenderBatch
from tests.recording_device import RecordingDevice

LOOSE = CameraFollowConstraints(deadzone=Rect(0, 0, 0, 0), smooth_time=0.2)


def _walk(camera: Camera2D, overridden: bool) -> list[tuple[float, float, float]]:
    """Follow, frame, zoom and clamp, and return the game's own view after each."""
    if overridden:
        camera.take_view(Vector2(5000, 5000), zoom=3.0)
    seen = []

    def step() -> None:
        for _ in range(5):
            camera.update(1 / 60)
        seen.append((camera._position.x, camera._position.y, camera._zoom))

    camera.follow(Vector2(300, 200), LOOSE)
    step()
    camera.frame_targets([Vector2(0, 0), Vector2(900, 400)], smooth_time=0.1)
    step()
    camera.stop_framing()
    camera.zoom_to(2.0, duration=1.0)
    step()
    camera.set_bounds(Rect(0, 0, 1000, 800))
    step()
    return seen


def test_an_editors_view_does_not_leak_into_the_games_camera() -> None:
    assert _walk(Camera2D(400, 300), True) == _walk(Camera2D(400, 300), False)


@pytest.mark.parametrize("rate", [30, 144])
def test_following_covers_the_same_ground_at_any_frame_rate(rate: int) -> None:
    def after_half_a_second(rate: int) -> float:
        camera = Camera2D(400, 300)
        camera.follow(Vector2(1000, 0), LOOSE)
        for _ in range(rate // 2):
            camera.update(1 / rate)
        return camera.position.x

    assert after_half_a_second(rate) == pytest.approx(after_half_a_second(60))


def _turns(frequency: float) -> int:
    """How many times a shake's view changes direction along x in a second."""
    shake = CameraShake(
        duration=10.0, magnitude=10.0, frequency=frequency, rng=RandomStream(seed=3)
    )
    xs = [shake.update(1 / 600).x for _ in range(600)]
    steps = [b - a for a, b in zip(xs, xs[1:], strict=False)]
    return sum(1 for a, b in zip(steps, steps[1:], strict=False) if a * b < 0)


def test_a_shake_is_as_quick_as_its_frequency() -> None:
    assert _turns(5.0) <= 6
    assert _turns(40.0) > 15


def test_a_shake_stays_within_its_magnitude() -> None:
    shake = CameraShake(duration=1.0, magnitude=10.0, rng=RandomStream(seed=1))

    offsets = [shake.update(1 / 60).magnitude for _ in range(59)]
    assert 0 < max(offsets) <= 10.0


@pytest.mark.parametrize("frequency", [0.0, -1.0, math.nan, math.inf])
def test_a_shake_with_no_frequency_is_refused(frequency: float) -> None:
    with pytest.raises(ValueError, match="frequency"):
        Camera2D(100, 100).shake(5.0, 1.0, frequency)


def test_a_minimised_window_keeps_its_buffers() -> None:
    manager = FramebufferManager(RecordingDevice(), 800, 600)
    world: Any = manager.get_or_create("world")
    manager.resize_all(0, 0)

    assert (manager.width, manager.height) == (800, 600)
    world.resize.assert_not_called()


def test_a_minimised_window_does_not_resize_the_graph() -> None:
    device = RecordingDevice()
    graph = RenderGraph(device, 800, 600)
    graph.resize(800, 600, window=(1000, 700))
    graph.resize(800, 600, window=(0, 0))

    assert graph.window_size == (1000, 700)


def test_a_buffer_asked_for_at_a_size_keeps_it() -> None:
    manager = FramebufferManager(RecordingDevice(), 800, 600)
    minimap: Any = manager.get_or_create("minimap", 128, 64)
    strip: Any = manager.get_or_create("strip", height=8)
    world: Any = manager.get_or_create("world")
    manager.resize_all(1024, 768)

    minimap.resize.assert_called_once_with(128, 64)
    strip.resize.assert_called_once_with(1024, 8)
    world.resize.assert_called_once_with(1024, 768)


def test_drawing_after_a_scene_is_not_cut_to_its_viewport() -> None:
    class Backend:
        width, height = 100, 100
        clip: Rect | None = None

        def set_viewport(self, viewport: Rect) -> None:
            self.clip = viewport

        def reset_viewport(self) -> None:
            self.clip = None

        def begin_frame(self) -> None: ...
        def end_frame(self) -> None: ...

    backend = Backend()
    RenderSystem(backend).flush(  # type: ignore[arg-type]
        Camera2D(100, 100), Viewport(0, 0, 50, 100)
    )

    assert backend.clip is None


def test_a_stretched_sprite_is_turned_and_not_sheared() -> None:
    pygame = pytest.importorskip("pygame")
    from pyguara.graphics.backends.pygame.pygame_renderer import PygameBackend
    from pyguara.graphics.backends.pygame.types import PygameTexture

    screen = pygame.Surface((80, 80), pygame.SRCALPHA)
    image = pygame.Surface((8, 8), pygame.SRCALPHA)
    image.fill((255, 255, 255, 255))
    batch = RenderBatch(
        texture=PygameTexture("white", image),
        destinations=[(10.0, 10.0)],
        rotations=[90.0],
        scales=[(4.0, 1.0)],
        transforms_enabled=True,
        centered=False,
    )
    PygameBackend(screen).clear(Color(0, 0, 0, 0))
    PygameBackend(screen).render_batch(batch)

    # Four times as wide, then stood on its end.
    assert screen.get_bounding_rect().size == (8, 32)
