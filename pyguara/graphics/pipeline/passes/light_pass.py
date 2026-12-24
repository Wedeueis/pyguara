"""Light render pass - renders dynamic lights to a light map.

This pass collects all lights in the scene and renders them to
a light framebuffer using additive blending. The result is then
composited with the world in the composite pass.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from pyguara.graphics.components.camera import Camera2D
from pyguara.graphics.lighting.components import LightType
from pyguara.graphics.pipeline.buffers import LIGHT_FBO_NAME  # re-exported
from pyguara.graphics.pipeline.device import (
    Attribute,
    InstancedShader,
    Pixels,
    Uniform,
)
from pyguara.graphics.pipeline.render_pass import BaseRenderPass
from pyguara.graphics.pipeline.viewport import Viewport
from pyguara.native import require_extension

if TYPE_CHECKING:
    from pyguara.graphics.lighting.light_system import LightData, LightingSystem
    from pyguara.graphics.pipeline.graph import RenderGraph

LIGHTS = InstancedShader(
    "lights",
    # pos(2) + radius(1) + color(3) + intensity(1) + falloff(1) + kind(1)
    # + spot_dir(1) + spot_cos_half(1) + shadow(2) = 13 floats a light.
    # shadow is its row in shadow_map, or -1, and how wide the light is.
    attributes=(
        Attribute("pos", "vec2"),
        Attribute("radius"),
        Attribute("color", "vec3"),
        Attribute("intensity"),
        Attribute("falloff"),
        Attribute("kind"),
        Attribute("spot_dir"),
        Attribute("spot_cos_half"),
        Attribute("shadow", "vec2"),
    ),
    uniforms=(Uniform("u_projection", "mat4"),),
    images=("shadow_map",),
    # The projection is the sprites', so a light lands on the same pixels;
    # and the quad's uv is (0, 0) at the corner nearest the screen's top
    # left, so the spot cone's clockwise-from-+x convention holds.
    wgsl="""
struct Varying {
    @builtin(position) position: vec4<f32>,
    @location(0) uv: vec2<f32>,
    @location(1) color: vec3<f32>,
    @location(2) intensity: f32,
    @location(3) falloff: f32,
    // Flat: the type is a discriminant, not a quantity.
    @location(4) @interpolate(flat) kind: f32,
    @location(5) spot_dir: f32,
    @location(6) spot_cos_half: f32,
    @location(7) @interpolate(flat) shadow: vec2<f32>,
    @location(8) @interpolate(flat) radius: f32,
};

@vertex
fn vertex(@builtin(vertex_index) index: u32, light: Instance) -> Varying {
    let corner = quad_corner(index);
    let scaled = corner * light.radius * 2.0;
    var out: Varying;
    out.position = params.u_projection * vec4<f32>(scaled + light.pos, 0.0, 1.0);
    if (light.kind == TYPE_DIRECTIONAL) {
        // Parallel rays come from nowhere in particular: the whole screen.
        out.position = vec4<f32>(corner * 2.0, 0.0, 1.0);
    }
    out.uv = corner + vec2<f32>(0.5, 0.5);
    out.color = light.color;
    out.intensity = light.intensity;
    out.falloff = light.falloff;
    out.kind = light.kind;
    out.spot_dir = light.spot_dir;
    out.spot_cos_half = light.spot_cos_half;
    out.shadow = light.shadow;
    out.radius = light.radius;
    return out;
}

const TYPE_DIRECTIONAL: f32 = 2.0;
const TYPE_SPOT: f32 = 3.0;

const TAU: f32 = 6.283185307;
const SHADOW_TAPS: i32 = 6;

// 1 where the light goes as far as `limit` radii in this column, 0 elsewhere.
fn reaches(at: i32, row: i32, columns: i32, limit: f32) -> f32 {
    // `%` keeps the sign, so a column before the first would stay negative.
    let column = (at % columns + columns) % columns;
    let texel = textureLoad(shadow_map, vec2<i32>(column, row), 0);
    return step(limit, (texel.r * 256.0 + texel.g) * 255.0 / 65535.0);
}

// How much of the light, as wide as `size` pixels, a pixel `dist` radii away
// sees: the row says how far light goes at each angle, and a light with some
// width looks from a little to either side.
fn seen(offset: vec2<f32>, dist: f32, row: i32, size: f32, radius: f32) -> f32 {
    let columns = i32(textureDimensions(shadow_map).x);
    let turn = atan2(offset.y, offset.x) / TAU;
    let spread = size / max(dist * radius, 1.0) / TAU * 0.5;
    // From close by a wide light is all around, and once round is enough.
    let half_width = min(spread * f32(columns), 0.5 * f32(columns));
    let middle = (turn + 1.0) * f32(columns);
    let limit = dist - 0.5 / radius;
    if (half_width <= 0.5) {
        // One column wide: the two it lies across, by how much of each.
        let from_left = middle - 0.5;
        let first = reaches(i32(floor(from_left)), row, columns, limit);
        let second = reaches(i32(floor(from_left)) + 1, row, columns, limit);
        return mix(first, second, fract(from_left));
    }
    var lit = 0.0;
    for (var tap = -SHADOW_TAPS; tap <= SHADOW_TAPS; tap++) {
        let at = middle + half_width * f32(tap) / f32(SHADOW_TAPS);
        lit += reaches(i32(floor(at)), row, columns, limit);
    }
    return lit / f32(2 * SHADOW_TAPS + 1);
}

@fragment
fn fragment(in: Varying) -> @location(0) vec4<f32> {
    let offset = in.uv - vec2<f32>(0.5, 0.5);
    let dist = length(offset) * 2.0;
    var attenuation = 1.0 - pow(clamp(dist, 0.0, 1.0), in.falloff);
    attenuation = max(attenuation, 0.0);
    attenuation = smoothstep(0.0, 1.0, attenuation);
    if (in.kind == TYPE_DIRECTIONAL) {
        attenuation = 1.0;
    } else if (in.kind == TYPE_SPOT) {
        let axis = vec2<f32>(cos(in.spot_dir), sin(in.spot_dir));
        var aligned = 1.0;
        if (dist > 0.0001) {
            aligned = dot(normalize(offset), axis);
        }
        let edge = (1.0 - in.spot_cos_half) * 0.15 + 0.0001;
        attenuation *= smoothstep(in.spot_cos_half - edge, in.spot_cos_half + edge, aligned);
    }
    if (in.shadow.x >= 0.0 && dist < 1.0) {
        attenuation *= seen(offset, dist, i32(in.shadow.x), in.shadow.y, in.radius);
    }
    return vec4<f32>(in.color * (attenuation * in.intensity), 1.0);
}
""",
)
"""A quad per light: radial falloff, a cone, or for a directional one an even
fill of the whole screen."""


SHADOW_COLUMNS = 2048
"""Directions a light looks in: at 650 pixels, one for every two."""

_NO_SHADOWS = Pixels(1, 1, b"\xff\xff\x00\xff")


def projection(width: int, height: int) -> tuple[float, ...]:
    """Return the orthographic projection from screen pixels, y down, to clip space.

    Column by column, as GL and WGSL both store a matrix. The sprite
    renderer's, so a light lands where a sprite at the same point does.
    """
    return (
        2.0 / width, 0.0, 0.0, 0.0,
        0.0, 2.0 / -height, 0.0, 0.0,
        0.0, 0.0, -1.0, 0.0,
        -1.0, 1.0, 0.0, 1.0,
    )  # fmt: skip


def _shows(light: LightData, viewport: Viewport) -> bool:
    """Whether a light is on any pixel of the screen."""
    if light.light_type == LightType.DIRECTIONAL.value:
        return True
    x, y = light.position.x, light.position.y
    away_x = x - min(max(x, 0.0), viewport.width)
    away_y = y - min(max(y, 0.0), viewport.height)
    return away_x * away_x + away_y * away_y < light.radius * light.radius


def _around(lights: list[LightData]) -> tuple[float, float, float, float]:
    """Return the left, top, right and bottom of all these lights reach."""
    return (
        min(light.position.x - light.radius for light in lights),
        min(light.position.y - light.radius for light in lights),
        max(light.position.x + light.radius for light in lights),
        max(light.position.y + light.radius for light in lights),
    )


class LightPass(BaseRenderPass):
    """Renders dynamic lights to a light map framebuffer.

    This pass:
    1. Clears the light FBO to ambient color
    2. Renders each light as a radial gradient quad
    3. Uses additive blending so overlapping lights combine

    `examples/mourisco_ressonancia/pulse_pass.py` copies the shape of this
    pass but is not bound to it: it draws its own rings into the same
    light map, additively.
    """

    INSTANCE_FLOATS = 13

    def __init__(
        self,
        lighting_system: LightingSystem | None = None,
        *,
        enabled: bool = True,
    ) -> None:
        """Initialize the light pass.

        Args:
            lighting_system: Where the lights come from when `set_camera`
                names no other. Without either the frame is fully lit.
            enabled: Whether this pass should execute.
        """
        super().__init__("light", enabled=enabled)
        self._lighting_system = lighting_system
        # Current frame's camera (set before execute)
        self._camera: Camera2D | None = None
        self._viewport: Viewport | None = None
        self._alpha = 1.0
        self._frame_lighting: LightingSystem | None = None

    def set_camera(
        self,
        camera: Camera2D,
        viewport: Viewport | None = None,
        alpha: float = 1.0,
        lighting: LightingSystem | None = None,
    ) -> None:
        """Set the camera and viewport for this frame.

        Args:
            camera: The active camera.
            viewport: Optional viewport.
            alpha: Progress through the current tick, the scene's
                `render_alpha`, so a light stays on the moving body it is on.
            lighting: The scene's lights, for a pass that scenes share.
        """
        self._frame_lighting = lighting
        self._camera = camera
        self._viewport = viewport
        self._alpha = alpha

    def execute(self, graph: RenderGraph) -> None:
        """Execute the light pass.

        Args:
            graph: The RenderGraph providing access to framebuffers.
        """
        if not self._enabled:
            return
        device = graph.device
        light_fbo = graph.fbo_manager.get_or_create(LIGHT_FBO_NAME)
        viewport = self._viewport or Viewport(0, 0, light_fbo.width, light_fbo.height)

        lighting = self._frame_lighting or self._lighting_system
        self._frame_lighting = None
        if lighting is None:
            device.clear(light_fbo, (1.0, 1.0, 1.0, 1.0))
            return
        # Ambient in floats: the light map is HDR, and ambient may exceed 1.
        ambient = lighting.get_ambient_normalized()
        device.clear(light_fbo, (ambient[0], ambient[1], ambient[2], 1.0))
        light_fbo.bind()

        if self._camera is None:
            return
        # World-to-screen offset -- the same definition the batcher and the
        # particle system use, so lit geometry lines up with drawn geometry.
        camera = self._camera
        lights = lighting.collect_lights_screen_space(
            camera.zoom, camera.screen_offset(viewport), self._alpha
        )
        if camera.rotation:
            for light in lights:
                light.position = camera.turn_about(light.position, viewport)
                light.spot_direction -= camera.rotation
        lights = [light for light in lights if _shows(light, viewport)]
        if lights:
            shadow_map, shadows = self._shadows(lighting, lights, camera, viewport)
            rows = np.array(
                [
                    (
                        light.position.x,
                        light.position.y,
                        light.radius,
                        light.color[0],
                        light.color[1],
                        light.color[2],
                        light.intensity,
                        light.falloff,
                        light.light_type,
                        light.spot_direction,
                        light.spot_cos_half_angle,
                        shadow,
                        light.shadow_softness or 0.0,
                    )
                    for light, shadow in zip(lights, shadows, strict=True)
                ],
                dtype="<f4",
            )
            # Overlapping lights accumulate rather than occlude.
            device.draw_instanced(
                LIGHTS,
                rows.tobytes(),
                len(lights),
                {"u_projection": projection(viewport.width, viewport.height)},
                light_fbo,
                blend="add",
                images={"shadow_map": shadow_map},
            )

        # Clear camera for next frame
        self._camera = None
        self._viewport = None

    def _shadows(
        self,
        lighting: LightingSystem,
        lights: list[LightData],
        camera: Camera2D,
        viewport: Viewport,
    ) -> tuple[Pixels, list[int]]:
        """Work out how far each light reaches, and which row says so.

        Returns:
            The map, and for each light its row in it, or -1 when nothing
            blocks it.
        """
        rows = [-1] * len(lights)
        asking = [
            i for i, light in enumerate(lights) if light.shadow_softness is not None
        ]
        occluders = (
            lighting.occluders_on_screen(
                camera, viewport, self._alpha, _around([lights[i] for i in asking])
            )
            if asking
            else None
        )
        if occluders is None:
            return _NO_SHADOWS, rows
        places = np.array(
            [
                (lights[i].position.x, lights[i].position.y, max(lights[i].radius, 1.0))
                for i in asking
            ],
            dtype="<f4",
        )
        light_reach = require_extension("Shadows").light_reach
        pixels, found = light_reach(
            occluders.points.tobytes(),
            occluders.outlines.tobytes(),
            places.tobytes(),
            SHADOW_COLUMNS,
        )
        for index, row in zip(asking, found, strict=True):
            rows[index] = row
        if not pixels:
            return _NO_SHADOWS, rows
        height = len(pixels) // (SHADOW_COLUMNS * 4)
        return Pixels(SHADOW_COLUMNS, height, pixels), rows
