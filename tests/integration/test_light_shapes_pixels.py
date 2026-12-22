"""Real-GPU pixel readback for the three light shapes.

`LightType.SPOT` and `DIRECTIONAL` are shapes cut in the light shader,
so a CPU test cannot see them: `tests/test_lighting.py` can prove the
cone's cosine is computed and handed over, and no more.

This drives the real `LightPass` against a real `FramebufferManager`
and reads the lightmap back.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pytest

from pyguara.common.components import Transform
from pyguara.common.types import Color, Vector2
from pyguara.ecs.manager import EntityManager
from pyguara.graphics.components.camera import Camera2D
from pyguara.graphics.lighting.components import LightSource, LightType
from pyguara.graphics.lighting.light_system import LightingSystem
from pyguara.graphics.pipeline.device import WgpuDevice
from pyguara.graphics.pipeline.framebuffer import FramebufferManager
from pyguara.graphics.pipeline.passes.light_pass import LIGHT_FBO_NAME, LightPass
from pyguara.graphics.pipeline.viewport import Viewport

pytestmark = pytest.mark.integration

_SIZE = 128
_CENTRE = _SIZE // 2


class _Graph:
    """What `LightPass.execute` reads off a render graph: buffers, and a device."""

    def __init__(self, fbo_manager: FramebufferManager) -> None:
        self.fbo_manager = fbo_manager
        self.device = fbo_manager.device


def render_light(
    wgpu_frame: Any, light: LightSource, *others: LightSource
) -> np.ndarray:
    """Draw one light into the lightmap and return the pixels.

    The light sits at the centre of the frame with the camera centred on
    it, so the readback is in the light's own frame regardless of what the
    world-to-screen transform does.

    Returns:
        An `(H, W, 3)` uint8 image of the lightmap, top row first: the HDR
        buffer clipped to 0-1, as the screen would show it.
    """
    entity_manager = EntityManager()
    entity = entity_manager.create_entity()
    entity.add_component(Transform(position=Vector2(_CENTRE, _CENTRE)))
    entity.add_component(light)
    for other in others:
        extra = entity_manager.create_entity()
        extra.add_component(Transform(position=Vector2(_CENTRE, _CENTRE)))
        extra.add_component(other)

    lighting = LightingSystem(entity_manager)
    lighting.update(0.0)

    frame = wgpu_frame(_SIZE, _SIZE)
    fbo_manager = FramebufferManager(WgpuDevice(frame), _SIZE, _SIZE)
    light_pass = LightPass(lighting)
    camera = Camera2D(_SIZE, _SIZE)
    camera.position = Vector2(_CENTRE, _CENTRE)
    light_pass.set_camera(camera, Viewport(0, 0, _SIZE, _SIZE))

    try:
        light_pass.execute(_Graph(fbo_manager))
        frame.gpu.end_frame()
        fbo = fbo_manager.get_or_create(LIGHT_FBO_NAME)
        raw = np.frombuffer(fbo.read_rgba(), dtype=np.uint8)
        return raw.reshape((_SIZE, _SIZE, 4))[..., :3].copy()
    finally:
        fbo_manager.release_all()


def at_angle(image: np.ndarray, degrees: float, distance: int = 30) -> int:
    """Sample the red channel `distance` px from centre, along `degrees`.

    Angles run clockwise from screen +x, matching the cone convention:
    screen Y points down, so a positive angle moves down the image.
    """
    radians = math.radians(degrees)
    x = int(round(_CENTRE + math.cos(radians) * distance))
    y = int(round(_CENTRE + math.sin(radians) * distance))
    return int(image[y, x, 0])


class TestPointLight:
    def test_a_point_light_is_bright_at_its_centre(self, wgpu_frame: Any) -> None:
        image = render_light(
            wgpu_frame,
            LightSource(color=Color(255, 0, 0), radius=60.0, intensity=1.0),
        )

        assert image[_CENTRE, _CENTRE, 0] > 200

    def test_a_point_light_falls_off_with_distance(self, wgpu_frame: Any) -> None:
        image = render_light(
            wgpu_frame,
            LightSource(color=Color(255, 0, 0), radius=60.0, intensity=1.0),
        )

        assert at_angle(image, 0, 10) > at_angle(image, 0, 40)

    def test_a_point_light_is_the_same_in_every_direction(
        self, wgpu_frame: Any
    ) -> None:
        """The baseline the cone tests are read against."""
        image = render_light(
            wgpu_frame,
            LightSource(color=Color(255, 0, 0), radius=60.0, intensity=1.0),
        )

        # Not exactly equal: the quad spans an even number of pixels, so
        # its true centre falls between two of them and opposite samples
        # sit a half-pixel apart on the gradient.
        samples = [at_angle(image, d) for d in (0, 90, 180, 270)]
        assert max(samples) - min(samples) <= 8


class TestSpotLight:
    """`spot_angle` is the full opening, so 60 degrees reaches 30 either
    side of `spot_direction`."""

    def test_the_cone_lights_along_its_own_axis(self, wgpu_frame: Any) -> None:
        image = render_light(
            wgpu_frame,
            LightSource(
                color=Color(255, 0, 0),
                radius=60.0,
                light_type=LightType.SPOT,
                spot_angle=60.0,
                spot_direction=0.0,
            ),
        )

        assert at_angle(image, 0) > 100

    def test_the_cone_excludes_what_is_outside_it(self, wgpu_frame: Any) -> None:
        """The half that mattered: before this, all three types drew the
        same disc, so a spot light lit everything behind it too."""
        image = render_light(
            wgpu_frame,
            LightSource(
                color=Color(255, 0, 0),
                radius=60.0,
                light_type=LightType.SPOT,
                spot_angle=60.0,
                spot_direction=0.0,
            ),
        )

        assert at_angle(image, 90) < 10
        assert at_angle(image, 180) < 10

    def test_the_cone_points_where_spot_direction_says(self, wgpu_frame: Any) -> None:
        """Rotating the light rotates the lit wedge with it, clockwise --
        a sign error here would light the opposite side of the scene."""
        image = render_light(
            wgpu_frame,
            LightSource(
                color=Color(255, 0, 0),
                radius=60.0,
                light_type=LightType.SPOT,
                spot_angle=60.0,
                spot_direction=90.0,
            ),
        )

        assert at_angle(image, 90) > 100
        assert at_angle(image, 270) < 10

    def test_a_wider_angle_lights_more_of_the_disc(self, wgpu_frame: Any) -> None:
        narrow = render_light(
            wgpu_frame,
            LightSource(
                color=Color(255, 0, 0),
                radius=60.0,
                light_type=LightType.SPOT,
                spot_angle=30.0,
            ),
        )
        wide = render_light(
            wgpu_frame,
            LightSource(
                color=Color(255, 0, 0),
                radius=60.0,
                light_type=LightType.SPOT,
                spot_angle=170.0,
            ),
        )

        assert at_angle(narrow, 45) < at_angle(wide, 45)


class TestDirectionalLight:
    def test_a_directional_light_covers_evenly_rather_than_falling_off(
        self, wgpu_frame: Any
    ) -> None:
        """Parallel rays have no point to fall away from, so the quad is
        lit flat -- `radius` bounds the area instead of shaping it."""
        image = render_light(
            wgpu_frame,
            LightSource(
                color=Color(255, 0, 0),
                radius=60.0,
                intensity=1.0,
                light_type=LightType.DIRECTIONAL,
            ),
        )

        near = at_angle(image, 0, 5)
        far = at_angle(image, 0, 45)
        assert near > 200
        assert abs(near - far) <= 4


class TestTypesDiffer:
    def test_the_three_types_no_longer_render_identically(
        self, wgpu_frame: Any
    ) -> None:
        """The headline defect: `light_type` had zero consumers, so all
        three `LightType`s rendered as the same point disc."""
        images = {
            light_type: render_light(
                wgpu_frame,
                LightSource(
                    color=Color(255, 0, 0),
                    radius=60.0,
                    intensity=1.0,
                    light_type=light_type,
                    spot_angle=60.0,
                ),
            )
            for light_type in LightType
        }

        point = images[LightType.POINT]
        assert not np.array_equal(point, images[LightType.SPOT])
        assert not np.array_equal(point, images[LightType.DIRECTIONAL])


class TestLightsAccumulate:
    """Overlapping lights add up; they do not paint over each other.

    The blend mode is the pass's own choice, shared by every backend, so
    the wgpu-against-ModernGL comparison cannot catch it changing: both
    sides would change together. This is what does.
    """

    def test_two_half_lights_are_one_whole_light(self, wgpu_frame: Any) -> None:
        half = dict(color=Color(255, 0, 0), radius=60.0, intensity=0.5)

        whole = render_light(wgpu_frame, LightSource(**{**half, "intensity": 1.0}))
        pair = render_light(wgpu_frame, LightSource(**half), LightSource(**half))

        assert whole[_CENTRE, _CENTRE, 0] > 200
        assert (
            abs(int(pair[_CENTRE, _CENTRE, 0]) - int(whole[_CENTRE, _CENTRE, 0])) <= 2
        )
        assert abs(at_angle(pair, 0, 20) - at_angle(whole, 0, 20)) <= 2


class TestAMovingLight:
    """The light map lines up with a frame drawn between ticks, or turned."""

    @staticmethod
    def _brightest(wgpu_frame: Any, camera: Camera2D, alpha: float) -> tuple[int, int]:
        entities = EntityManager()
        torch = entities.create_entity()
        place = torch.add_component(
            Transform(position=Vector2(84, 64), interpolate=True)
        )
        place.previous_position = Vector2(64, 64)
        torch.add_component(LightSource(radius=20.0, intensity=1.0))
        lighting = LightingSystem(entities)
        lighting.update(0.0)

        frame = wgpu_frame(_SIZE, _SIZE)
        buffers = FramebufferManager(WgpuDevice(frame), _SIZE, _SIZE)
        light_pass = LightPass(lighting)
        light_pass.set_camera(camera, Viewport(0, 0, _SIZE, _SIZE), alpha)
        try:
            light_pass.execute(_Graph(buffers))
            frame.gpu.end_frame()
            raw = buffers.get_or_create(LIGHT_FBO_NAME).read_rgba()
        finally:
            buffers.release_all()
        red = np.frombuffer(raw, np.uint8).reshape(_SIZE, _SIZE, 4)[..., 0]
        ys, xs = np.nonzero(red > 200)
        return round(float(xs.mean())), round(float(ys.mean()))

    def _camera(self) -> Camera2D:
        camera = Camera2D(_SIZE, _SIZE)
        camera.position = Vector2(_CENTRE, _CENTRE)
        return camera

    def test_it_is_drawn_between_two_ticks(self, wgpu_frame: Any) -> None:
        x, y = self._brightest(wgpu_frame, self._camera(), 0.5)
        assert (x, y) == pytest.approx((74, 64), abs=1)

    def test_it_turns_with_the_camera(self, wgpu_frame: Any) -> None:
        camera = self._camera()
        camera.rotation = math.pi / 2
        x, y = self._brightest(wgpu_frame, camera, 1.0)
        assert (x, y) == pytest.approx((64, 44), abs=1)
