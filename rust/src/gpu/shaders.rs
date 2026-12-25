//! WGSL the renderer compiles: quads, materials, meshes, and the copy to a
//! window.

/// The quad pipeline's vertex stage, shared by the default fragment and
/// by every material: a material sprite is placed exactly as any other.
pub(super) const QUAD_VERTEX: &str = r"
struct Globals { size: vec2<f32>, pad: vec2<f32> };
@group(0) @binding(0) var<uniform> globals: Globals;

struct Instance {
    @location(0) center: vec2<f32>,
    @location(1) half: vec2<f32>,
    @location(2) turn: vec2<f32>,
    @location(3) uv_low: vec2<f32>,
    @location(4) uv_high: vec2<f32>,
    @location(5) color: vec4<f32>,
    @location(6) params: vec4<f32>,
};

struct Varying {
    @builtin(position) position: vec4<f32>,
    @location(0) uv: vec2<f32>,
    @location(1) color: vec4<f32>,
    @location(2) local: vec2<f32>,
    @location(3) params: vec4<f32>,
    @location(4) half: vec2<f32>,
};

@vertex
fn vertex(@builtin(vertex_index) index: u32, instance: Instance) -> Varying {
    var corners = array<vec2<f32>, 6>(
        vec2<f32>(-1.0, -1.0), vec2<f32>(1.0, -1.0), vec2<f32>(1.0, 1.0),
        vec2<f32>(-1.0, -1.0), vec2<f32>(1.0, 1.0), vec2<f32>(-1.0, 1.0),
    );
    let corner = corners[index];
    let local = corner * instance.half;
    let turned = vec2<f32>(
        local.x * instance.turn.x - local.y * instance.turn.y,
        local.x * instance.turn.y + local.y * instance.turn.x,
    );
    let world = instance.center + turned;
    var out: Varying;
    out.position = vec4<f32>(
        world.x / globals.size.x * 2.0 - 1.0,
        1.0 - world.y / globals.size.y * 2.0,
        0.0,
        1.0,
    );
    out.uv = mix(instance.uv_low, instance.uv_high, corner * 0.5 + vec2<f32>(0.5, 0.5));
    out.color = instance.color;
    out.local = local;
    out.params = instance.params;
    out.half = instance.half;
    return out;
}

";

/// The sprite's own texture, as the default fragment names it.
pub(super) const QUAD_IMAGE: &str = r"
@group(1) @binding(0) var image: texture_2d<f32>;
@group(1) @binding(1) var image_sampler: sampler;
";

/// The default fragment: shapes, text and plain sprites.
pub(super) const QUAD_FRAGMENT: &str = r"
@fragment
fn fragment(in: Varying) -> @location(0) vec4<f32> {
    if (in.params.x < -0.5) {
        return in.color;
    }
    if (in.params.x > 2.5) {
        // The same box with its edge spread over a pixel. The quad is a
        // pixel larger on each side, for the outer half of that edge.
        let reach = abs(in.local) - in.half + vec2<f32>(in.params.y + 1.0);
        let distance = length(max(reach, vec2<f32>(0.0, 0.0)))
            + min(max(reach.x, reach.y), 0.0) - in.params.y;
        var cover = clamp(0.5 - distance, 0.0, 1.0);
        if (in.params.z > 0.0) {
            cover *= clamp(0.5 + distance + in.params.z, 0.0, 1.0);
        }
        return vec4<f32>(in.color.rgb, in.color.a * cover);
    }
    if (in.params.x > 1.5) {
        // A rounded box, as a signed distance: negative inside. `y` is
        // the corner radius, `z` an outline's thickness or zero to fill.
        let reach = abs(in.local) - in.half + vec2<f32>(in.params.y, in.params.y);
        let distance = length(max(reach, vec2<f32>(0.0, 0.0)))
            + min(max(reach.x, reach.y), 0.0) - in.params.y;
        if (distance > 0.0 || (in.params.z > 0.0 && distance < -in.params.z)) {
            discard;
        }
        return in.color;
    }
    if (in.params.x > 0.5) {
        // A circle: keep what lies between the inner and outer radius.
        let distance = length(in.local);
        if (distance > in.params.y || distance < in.params.z) {
            discard;
        }
        return in.color;
    }
    // At a named level, for which level to read cannot be worked out inside a
    // branch; the images have one.
    return in.color * textureSampleLevel(image, image_sampler, in.uv, 0.0);
}
";

/// What a material's module adds between the vertex stage and the
/// author's `material` function: the sprite texture under the names the
/// author uses, and what a sprite hands the function.
pub(super) const MATERIAL_PRELUDE: &str = r"
@group(1) @binding(0) var sprite_texture: texture_2d<f32>;
@group(1) @binding(1) var sprite_sampler: sampler;

struct Sprite {
    // Where in the sprite's texture this fragment is, atlas region and
    // flips applied: sample `sprite_texture` here for the plain sprite.
    uv: vec2<f32>,
    // The per-sprite tint, 0-1 RGBA. The plain sprite is texel * color.
    color: vec4<f32>,
};
";

/// Calls the author's `material` with the fragment's sprite.
pub(super) const MATERIAL_FRAGMENT: &str = r"
@fragment
fn fragment(in: Varying) -> @location(0) vec4<f32> {
    var sprite: Sprite;
    sprite.uv = in.uv;
    sprite.color = in.color;
    return material(sprite);
}
";

/// Dear ImGui's draw lists: its own vertex layout -- position, uv and a
/// packed RGBA8 colour -- mapped from its display rectangle, top-left
/// origin, to clip space. Straight alpha, as ImGui's colours are.
pub(super) const MESH_SHADER: &str = r"
struct Display { origin: vec2<f32>, size: vec2<f32> };
@group(0) @binding(0) var<uniform> display: Display;
@group(1) @binding(0) var image: texture_2d<f32>;
@group(1) @binding(1) var image_sampler: sampler;

struct Vertex {
    @location(0) pos: vec2<f32>,
    @location(1) uv: vec2<f32>,
    @location(2) color: vec4<f32>,
};

struct Varying {
    @builtin(position) position: vec4<f32>,
    @location(0) uv: vec2<f32>,
    @location(1) color: vec4<f32>,
};

@vertex
fn vertex(v: Vertex) -> Varying {
    let n = (v.pos - display.origin) / display.size;
    var out: Varying;
    out.position = vec4<f32>(n.x * 2.0 - 1.0, 1.0 - n.y * 2.0, 0.0, 1.0);
    out.uv = v.uv;
    out.color = v.color;
    return out;
}

@fragment
fn fragment(in: Varying) -> @location(0) vec4<f32> {
    return in.color * textureSample(image, image_sampler, in.uv);
}
";

/// Copies the offscreen target onto the window: one triangle that covers
/// the screen, sampling the frame.
pub(super) const PRESENT_SHADER: &str = r"
@group(0) @binding(0) var frame: texture_2d<f32>;
@group(0) @binding(1) var frame_sampler: sampler;

struct Varying {
    @builtin(position) position: vec4<f32>,
    @location(0) uv: vec2<f32>,
};

@vertex
fn vertex(@builtin(vertex_index) index: u32) -> Varying {
    let corner = vec2<f32>(f32((index << 1u) & 2u), f32(index & 2u));
    var out: Varying;
    out.position = vec4<f32>(corner * 2.0 - vec2<f32>(1.0, 1.0), 0.0, 1.0);
    out.uv = vec2<f32>(corner.x, 1.0 - corner.y);
    return out;
}

@fragment
fn fragment(in: Varying) -> @location(0) vec4<f32> {
    return textureSample(frame, frame_sampler, in.uv);
}
";
