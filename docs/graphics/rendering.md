# Rendering Pipeline

`pyguara.graphics` draws a scene through protocols, so the same game runs on the
GPU renderer (wgpu) and on the software one (pygame).

A scene draws itself: every entity with a `Transform` and a `Sprite` is shown,
through the scene's camera, with nothing to override. This page is about what
happens then, and about lights, effects, cameras and widgets. Levels have
[a page of their own](tilemaps.md).

## Render Graph Architecture

The engine uses a multi-pass render graph for compositing:

```
World Pass → Light Pass → Composite Pass → Post-Process Pass → Final Pass → UI
```

### Render Passes

| Pass | Description |
|------|-------------|
| **WorldPass** | Renders sprites/geometry to a world framebuffer |
| **LightPass** | Renders dynamic lights with additive blending to a light map |
| **CompositePass** | Multiplies world × lightmap for the final lit scene |
| **PostProcessPass** | Applies screen-space effects (bloom, vignette) |
| **FinalPass** | Blits the composed result to the screen |

A game starts with the first and the last. `Scene.use_lighting()` adds the light
and composite passes, and a game that wants [effects](#post-processing) adds the
post-process pass.

### Framebuffer Management

The `FramebufferManager` handles FBO lifecycle:
- Automatic creation on first request
- Resize handling when window dimensions change. A buffer asked for with a
  `width` or `height` of its own keeps it; a minimised window, which reports a
  size of zero, resizes nothing
- Proper cleanup on shutdown

## Core Pipeline

The rendering process within each pass follows these stages:

1.  **Submission**: Entities submit `Renderable` items to the `RenderSystem`.
    The base `Scene.render` submits every visible `Sprite`, skipping one
    wholly outside the camera's view; see [Culling](#culling).
2.  **Queueing**: Items are stored in a `RenderQueue`.
3.  **Sorting**: The queue is sorted by **layer, sort group, depth, material**
    — in that order, then by texture. See [Depth ordering](#depth-ordering).
4.  **Batching**: The `Batcher` groups compatible draw calls (same texture and material) into `RenderBatch` objects.
5.  **Execution**: The backend (e.g., `WgpuRenderer`) executes the batches.

## Culling

`Scene.render` skips a sprite whose box cannot reach the camera's view, so
an off-screen sprite costs a bounds check instead of a submission, a sort
and a batch. A sprite's box starts at its position; for a turned sprite it
is the box bounding the turned image, which is never wider than the scaled
image's diagonal, so the diagonal is the bound used for any turn.

The check reads the sprite, not its material. A scene whose materials draw
beyond a sprite's own box sets `self.cull_sprites = False`. A game drawing
by hand, rather than through `Scene.render`, culls for itself:
`camera.get_view_bounds()` is the view in world coordinates.

## Ready-made batches

`RenderSystem.submit_batches(source, layer, z_index=0.0, sort_group=0)`
queues batches that something else builds, such as a `Swarm` drawing its
agents. During `flush`, `source(camera, viewport)` returns them in screen
coordinates. They are drawn after every sprite sorting at or before
`(layer, sort_group, z_index)`, and before the rest, so they stack among
sprites as a sprite at that place would. Sources last one frame, like
submitted sprites.

A `TableView` is drawn this way too, from the rows of a columnar table. Its
batches are `RowBatch`es: rows placed natively, which a renderer with
`render_rows` draws without a Python value for each. Any other renderer is given
the same sprites as a `RenderBatch`. See
[Moving Many Things](../guides/moving-many.md#a-table).

## Depth ordering

Most significant first:

| Key | What it is for |
| --- | --- |
| `layer` | The coarse band: background, world, entities, effects, UI, debug |
| `sort_group` | A cluster that must sort as one unit within its layer |
| depth | `z_index`, or world Y when `y_sort` is on |
| material | Groups by shader **among things already at equal depth** |
| texture, then blending | Groups by texture among things alike in all of the above, in the order each texture was first submitted |

### Y-sort

```python
sprite.y_sort = True
sprite.sort_offset = 16.0      # half the sprite's height
```

The 2.5D rule: objects lower on the screen cover objects higher up, so a
character walking down past a tree ends up in front of it with nobody
maintaining a number. Anything that moves wants this; a hand-set `z_index`
cannot track it.

`sort_offset` exists because an object's depth is its **contact point with the
ground**, not its centre. Without it a tall tree whose centre sits above a
short character's centre draws behind the character even while the character
stands in front of its trunk.

Depth comes from the position the sprite is **submitted at** — for an entity
that is its `Transform` plus the sprite's own offset — not from
`sprite.position` alone.

### Sorting groups

```python
hero_sprite.sort_group = 1
sword_sprite.sort_group = 1
```

A character and the sword they are holding must stay together relative to the
scenery however their own depths compare. Both carry the group and sort as one
unit; within the group they still sort by depth against each other.

### Why material sorts last

Compared before depth, it would draw two overlapping sprites with different
materials in material order, and y-sorting could not work in a scene with more
than one material.

Depth is a correctness constraint and batching is an optimisation, so depth
wins. Material and texture break ties at equal depth, which is where the
batching actually comes from: a tilemap row, a crowd of identical particles.

So give two sprites that overlap different depths, or different sort groups,
if one has to be in front: at equal depth, submitting it later is not enough.

## Isometric grids

`pyguara.graphics.isometric.IsometricGrid` converts between a square grid with
height and world positions. It is arithmetic only: drawing stays with the caller.

```python
from pyguara.graphics.isometric import IsometricGrid

grid = IsometricGrid(tile_width=64, tile_height=32, step_height=12)
feet = grid.to_world(3, 5, height=2)          # centre of the tile's top
cell = grid.pick(camera.screen_to_world(mouse), height_of, max_height=8)
```

- **`depth(x, y)`** orders the drawing. Draw each column, then whatever stands on
  it, in ascending depth, and near things cover far ones.
- **`pick`** finds the column under a point, taking height into account: a tall
  column in front wins over the tile it hides.
- **`covering`** lists the columns that hide a tile, to fade them when a unit is
  standing behind.

`height_of(cell)` returns a cell's height, or `None` where there is no ground.

## Material System

A material gives a sprite its own shader. Write it as a `SpriteShader`: one
WGSL function, which runs on the wgpu backend.

```python
from pyguara.graphics.materials import Material, SpriteShader, Uniform

HIT_FLASH = SpriteShader(
    "hit_flash",
    uniforms=(Uniform("amount"), Uniform("flash", "vec3")),
    wgsl="""
fn material(sprite: Sprite) -> vec4<f32> {
    let texel = textureSample(sprite_texture, sprite_sampler, sprite.uv);
    let lit = mix(texel.rgb, params.flash, params.amount);
    return vec4<f32>(lit, texel.a) * sprite.color;
}
""",
)

sprite.material = Material(HIT_FLASH, uniforms={"amount": 0.0, "flash": (1, 1, 1)})
sprite.material.set_uniform("amount", 0.8)   # on a hit, then fade it back
```

What `material` sees:

| Name | What it is |
| --- | --- |
| `sprite.uv` | Texture coordinate, atlas region and flips applied |
| `sprite.color` | The per-sprite tint, 0-1. A plain sprite is `texel * color` |
| `sprite_texture`, `sprite_sampler` | The sprite's own texture |
| `params.<name>` | Each uniform, laid out as WGSL requires; `pack` does it |
| `material_texture`, `material_sampler` | `Material.texture`, when `texture=True`: a mask, a ramp, noise |

The vertex stage is the engine's, so a material sprite is placed, sized,
turned, flipped and batched exactly like any other, and draws in order with
everything around it. Make one `SpriteShader` per kind of material, at module
level: a renderer compiles each once, keyed on the object. A material that
does not compile, or lacks a uniform's value, raises with the reason.

A material's `id` sorts the queue and breaks batches. Sprites without one sort
together as material `0` and draw through the built-in sprite shader. On the
Pygame backend materials are ignored.

## 2D Lighting

`Scene.use_lighting()`, called in `on_enter()`, lights a scene. Then add light
components:

```python
from pyguara.graphics.lighting import LightSource, AmbientLight

# Point light
entity.add_component(LightSource(
    color=Color(255, 200, 100),
    radius=150.0,
    intensity=1.2,
    falloff=2.0  # Quadratic falloff
))

# Global ambient
ambient_entity.add_component(AmbientLight(
    color=Color(30, 30, 50),
    intensity=0.3
))
```

The light pass renders all lights additively, then the composite pass multiplies world × lightmap.

### Shadows

A `LightOccluder` blocks light:

```python
# A map's walls, or anything with a collider: the colliders are the shape.
level.add_component(LightOccluder())

# A shape of its own, around the entity's position.
pillar.add_component(LightOccluder(points=[
    Vector2(-8, -8), Vector2(8, -8), Vector2(8, 8), Vector2(-8, 8),
]))
```

- `reach` is how far light goes into the occluder, 8 by default, so the side
  of a wall that faces a lamp is lit. 0 leaves the whole of it dark.
- `closed=False` makes `points` a wall with no thickness.
- `LightSource.shadow_softness` is how wide the light is: 0 gives a hard edge.
- `LightSource.shadows = False` makes one light go through everything. A
  `DIRECTIONAL` light, which has no position, always does.
- A light inside an occluder is not blocked by it, so a lamp can be on the
  thing that casts the shadow.

Occluders are followed as they move, turn and scale. After changing a field,
or a collider one follows, call `entity_manager.notify_component_changed()`.

### Light types

`LightType` picks the shape the light shader cuts:

| Type | Shape |
|------|-------|
| `POINT` | Radial gradient from the centre, shaped by `falloff`. The default. |
| `DIRECTIONAL` | Parallel rays — the whole screen is lit evenly, wherever the entity is. `radius` and `falloff` are not read. |
| `SPOT` | A `POINT` masked to a cone of `spot_angle` degrees (the **full** opening, so 60 reaches 30 either side) pointed along `spot_direction`. |

```python
entity.add_component(LightSource(
    light_type=LightType.SPOT,
    radius=240.0,
    spot_angle=50.0,      # full cone opening, degrees
    spot_direction=90.0,  # clockwise from screen +x, so this points down
))
```

**Angles run clockwise from screen +x**, because screen Y points down —
the same convention `IRenderer.draw_line` uses. The cosine of the
half-angle is computed once per frame on the CPU and handed to the shader,
which compares dot products rather than calling `cos` per fragment.

### Flicker

Any light can gutter:

```python
entity.add_component(LightSource(
    color=Color(255, 170, 90),
    flicker_enabled=True,
    flicker_speed=9.0,      # Hz
    flicker_intensity=0.25, # bound, not a scale: stays within ±25% of intensity
))
```

`flicker_intensity` is a **bound**, not a scale — a light set to vary by 25%
never drops below 75% of its configured intensity, and never below zero
whatever the value. Two lights with the same settings do not flicker in
lockstep: the starting phase is derived from the entity id, and from a
checksum of it rather than `hash()`, so a light with a name of its own,
`create_entity("torch-1")`, flickers the same on every run. An entity created
without an id gets a random one.

Flicker resolves **on the CPU**, in `LightingSystem.update(dt)`, folded into
the intensity the shader receives. That system already walks every light and
already has `dt`, so this needs no time uniform and no extra instance
attribute, and it can be tested without a GPU.

### Day/night cycle

`AmbientCycle` drives an `AmbientLight` around a loop of keyframes, which is the
mechanism under a day/night cycle. What the times of day are *called*, and
whether a loop is a day at all, stays with the game:

```python
from pyguara.graphics.lighting import (
    AmbientCycle,
    AmbientCycleSystem,
    LightKeyframe,
)

ambient_entity.add_component(AmbientLight())
ambient_entity.add_component(AmbientCycle(
    keyframes=[
        LightKeyframe(0.00, Color(12, 14, 34), 0.18),   # midnight
        LightKeyframe(0.25, Color(255, 174, 110), 0.65),  # dawn
        LightKeyframe(0.50, Color(255, 250, 235), 1.00),  # noon
        LightKeyframe(0.75, Color(120, 90, 140), 0.45),   # dusk
    ],
    duration=240.0,  # real seconds for one full loop
))

# In on_enter(). It writes the AmbientLight, so it goes before the lighting.
self.system_manager.register(AmbientCycleSystem(self.entity_manager), Phase.PRE)
```

The loop is a **ring**: the last keyframe interpolates back round to the first
through 1.0/0.0, so there is no need for a keyframe at both ends. Phases are
wrapped, not clamped — `sample_cycle(keyframes, 1.25)` samples 0.25.

`AmbientCycle` requires an `AmbientLight` on the same entity, and is opt-in per
entity. The `LightingSystem` re-reads `AmbientLight` from the ECS every tick,
whatever wrote it.

**A cycle owns the `AmbientLight` on its entity**, overwriting colour and
intensity on every tick it plays. A transient flash — lightning, an explosion
lighting the sky — is therefore either a `LightSource` (arguably what lightning
is) or a `playing = False` for its duration. It is not a second writer setting
`intensity` between ticks; that value does not survive the next one.

`sample_cycle(keyframes, phase)` is a plain function over plain data, so a game
tinting its fog, its particles or its UI by the same phase calls it directly
rather than reaching into the system.

## Post-Processing

Screen-space effects are chained in a `PostProcessStack`, which a
`PostProcessPass` runs. The passes are added to the container's `RenderGraph`
before the first frame, on the wgpu backend:

```python
from pyguara.graphics.pipeline import RenderGraph
from pyguara.graphics.pipeline.passes import FinalPass, PostProcessPass
from pyguara.graphics.vfx import BloomEffect, PostProcessStack, VignetteEffect


def add_effects(container: DIContainer) -> None:
    graph = container.get(RenderGraph)
    stack = PostProcessStack(graph.fbo_manager)
    stack.add_effect(BloomEffect(graph.fbo_manager, threshold=0.8, intensity=0.5))
    stack.add_effect(VignetteEffect(radius=0.7, softness=0.4))

    graph.remove_pass("final")
    graph.add_pass(PostProcessPass(stack, input_fbo_name="world"))
    graph.add_pass(FinalPass(input_fbo_name="post_processed"))


pyguara.run(CaveScene, setup=add_effects)
```

Each pass reads the buffer the one before it wrote. In a game with lights, add
`CompositePass()` first and have the effects read `"composite"`, as
`examples/mourisco_ressonancia/bootstrap.py` does.

Effects can be enabled/disabled at runtime via `effect.enabled = False`.

Order matters, and is the caller's to choose. Bloom generally runs first, so it
bleeds the scene's own hot colours rather than whatever a later effect drew over
them; a vignette generally runs last, because it is a lens rather than a light.

Shipped effects:

| Effect | What it does |
| --- | --- |
| `BloomEffect` | Bleeds a halo out of anything past a brightness threshold: faint just past it, full from 1.5 times it. Worked out at half the screen's width and height. |
| `HeatHazeEffect` | Refracts the frame with rising hot air, with dust drifting through it. `gust()` kicks up a cloud that settles on its own. |
| `StormEffect` | Procedural rain, sheet lightning and forked bolts. |
| `VignetteEffect` | Darkens the edges of the frame. |

Each of these owns only how the effect *looks*. What the weather or the heat is
*doing* stays with the caller — which is what lets a game tie a strike, a camera
shake and a thunderclap to the same frame.

### Particles

`ParticleSystem` is a bounded pool of textured particles, moved and packed in
Rust. `emit` starts many alike, scattered by its random stream:

```python
particles.emit(
    sheet,
    position,
    count=20,
    direction=-90.0,          # upwards; 0 is right, 90 is down
    spread=40.0,
    life=(0.5, 1.2),          # each draws its own
    delay=(0.0, 0.3),
    fade_out=0.4,             # over the last 40% of its life
    source_rect=[ember, ash], # each picks one
)
```

`spawn` starts particles the game has laid out itself, as `Particle` values:
a ring, a trail, sparks drawn to a point. Nothing about them is random.

```python
particles.spawn(sheet, [Particle(at, velocity, drag=0.6) for at, velocity in ring])
```

`render` draws them through a camera. `batches(zoom, offset)` returns the
batches instead, for a game that draws them between other things.

### Feedback primitives

The small things a game reaches for when something is hit. Each is made by a
scene, the same way `ParticleSystem` is, and updated and rendered by it:

- **`Sparks`** — a bounded pool of coloured shape particles (`draw_circle` /
  `draw_line`). `ParticleSystem` is the right tool when particles *are*
  sprites; these are not. The two are separate because a spark has no texture
  to bind and none worth authoring: the shape path batches each shape type into
  one instanced draw call from a colour per primitive, with no texture in
  sight.
- **`Shaker`** — several overlapping `CameraShake` impulses summed into one
  pixel offset, so a second impact adds to the first rather than cutting it
  short. The result is a plain offset: a world-space scene adds it to the camera
  position, a screen-space one adds it to what it draws.
- **`FloatingText`** — a pool of short texts in the world that drift and fade,
  such as damage numbers.
- **`ScreenFlash`** — one colour over the whole picture, fading out.

`Sparks` and `Shaker` are in `pyguara.graphics.vfx`, the other two in
`pyguara.graphics.components`.

## Components

### Camera2D
Handles Coordinate Transformation (World Space <-> Screen Space). Supports Zoom
and Panning. There is one world-to-screen transform (`screen_offset`);
`world_to_screen` / `screen_to_world` / `get_view_bounds` are conveniences
built on it and take an optional `viewport` (defaulting to the camera's
constructed size).

`Scene.camera` is advanced once a frame, after the scene's `update()`, and
follows the size of the picture. A camera you make yourself needs
`camera.update(dt)` each frame, and `set_viewport_size()`.

```python
self.camera.set_bounds(tilemap.bounds)
self.camera.follow(player.get_component(Transform))   # once, in on_enter()
self.camera.shake(magnitude=8.0, duration=0.3)
```

Following a `Transform` keeps the camera on the place it is drawn. A camera set
each frame from `transform.position` moves at the tick rate instead, and the
player shakes against the world on a fast display.

`position` is where the camera is; `view_position` is where it *looks* this
frame, which is `position` plus the current shake. Every transform is expressed
against `view_position`, so a shake moves the picture without moving the
camera. Its `frequency` is how many times a second the view is thrown a new way.

A `smooth_time`, of a follow or of framing, is how long the camera takes to
close about two thirds of its distance, at any frame rate.

#### Zoom

`camera.zoom` is the scale: 2.0 shows things twice as large. Setting it jumps;
`zoom_to` moves there over time, with an easing of `linear`, `smooth`,
`ease_in` or `ease_out`:

```python
camera.zoom_to(1.5, duration=0.4, easing="smooth")
```

A zoom that is not positive raises `ValueError`.

#### Framing

```python
camera.set_bounds(Rect(0, 0, level_w, level_h))   # never show past the wall
```

Clamped against `position`, every `update()`. A room **smaller** than the view
centres on the room rather than picking an edge, which is the only choice that
does not show more wall on one side than the other. The clamp is sized from the
camera's fallback viewport, so a split-screen camera must declare its real size
with `set_viewport_size()`.

A shake at the wall still reads as a shake: suppressing it would turn an
explosion next to one into a stutter, which is more visually wrong than a few
pixels of overscan.

```python
camera.frame_targets([p1.position, p2.position], padding=120.0,
                     min_zoom=0.5, max_zoom=2.0, smooth_time=0.15)
```

The co-op camera. Call it each frame; it centres the targets' bounding box and
picks the zoom that fits, between `min_zoom` and `max_zoom`. `min_zoom` is how
far out the camera is willing to go before it lets someone off screen;
`max_zoom` stops a single target (a zero-size box) zooming to infinity.
`adjust_zoom=False` centres without touching zoom.

Framing and `follow()` are **mutually exclusive** — both decide `position`, so
starting one cancels the other. `stop_framing()` ends framing in place.

#### Lookahead

```python
camera.follow(player.get_component(Transform), CameraFollowConstraints(
    deadzone=Rect(-50, -50, 100, 100), smooth_time=0.15, lookahead=0.3,
))
```

Leads the target by `lookahead` seconds of its own velocity, so the view shows
more of what the player is about to hit than of what they have already passed.
The camera **measures that velocity itself**, from how far the followed point
moved since the last frame. It is smoothed
with the follow's own `smooth_time`, because a raw per-frame delta is noisy
enough to visibly jitter the view.

### Smooth shapes

`draw_circle`, `draw_line` and rounded corners fall on whole pixels, as pixel
art wants. For clean edges at the exact place asked for:

```python
def configure(config):
    config.display.smooth_shapes = True
```

It covers the world, the UI and shape batches, on the wgpu renderer.
Rectangles and polygons are drawn as before.

### Viewport
Defines the drawable region on the screen. Used for:
- Split-screen multiplayer.
- Minimaps.
- Aspect ratio enforcement (Letterboxing).

`RenderSystem.flush(camera, viewport)` draws the scene into one, and afterwards
drawing goes to the whole target again.

### Geometry
Procedural shapes (`Box`, `Circle`) that lazy-generate their textures. This allows them to be batched alongside standard sprites.

## Many primitives in one call

A game drawing hundreds of rectangles, circles or lines a frame can hand
each kind over as one array, one row per primitive:

```python
import numpy
from pyguara.graphics import primitives

rows = numpy.zeros((len(enemies), 9), dtype=numpy.float32)
rows[:, 0:2] = positions        # x, y
rows[:, 2:4] = (8, 8)           # width, height
rows[:, 4:8] = (220, 40, 40, 255)
primitives.draw_rects(renderer, rows)
```

| Function | Row |
| --- | --- |
| `draw_rects` | `x, y, width, height, red, green, blue, alpha, outline` |
| `draw_circles` | `x, y, radius, outline, red, green, blue, alpha` |
| `draw_lines` | `start_x, start_y, end_x, end_y, width, red, green, blue, alpha` |

Each row draws exactly what the matching `draw_rect`, `draw_circle` or
`draw_line` call would, truncation to whole pixels included, and rows draw
in order. On wgpu the whole array crosses to the GPU frame in one call; a
renderer without the `PrimitiveArrayRenderer` capability, pygame's, gets
one call per row. Any array-like works, but building it with numpy is
what keeps the frame free of a Python loop. At 4000 rectangles that is
about 9x less time handing them over; see
[performance](../guides/performance.md).

## Backends

The engine uses the `IRenderer` protocol, allowing for different implementations:

- **WgpuRenderer** (Recommended): GPU-accelerated through wgpu (Vulkan, Metal, DirectX 12). Supports all advanced features (lighting, post-processing, materials). `display.backend: moderngl` was retired and raises `RetiredBackendError` at startup.
- **PygameBackend**: CPU-based `pygame-ce` rendering. Uses stub implementations for advanced features (renders fully lit, no post-processing). Needs the `pygame` extra: `pip install 'pyguara[pygame]'`.
- **HeadlessBackend**: Discards draw calls. Useful for CI/CD and server-side simulation.

### When the GPU fails

An error the GPU reports is raised as a `RuntimeError` by the call that caused
it, or by `Window.present()` at the end of the frame at the latest; the next
frame starts empty. A device that is **lost** -- unplugged, or reset by its
driver -- raises on every frame from then on, and `NativeGpu.lost` says why. If
the window itself cannot be drawn to, the engine logs an error saying it stays
blank and renders offscreen.

### Graceful Degradation

When using Pygame backend, advanced graphics features gracefully degrade:

| Feature | wgpu | Pygame |
|---------|------|--------|
| Sprite rendering | Native, one call a batch | Software blitting |
| Per-sprite tint | Per-instance colour | `BLEND_RGBA_MULT` per sprite |
| Lighting | Dynamic light maps, shadows | Fully lit |
| Post-processing | Bloom, vignette, etc. | Pass-through (no effects) |
| Materials | `SpriteShader` (WGSL) | Default only |

Game code using these features runs unchanged on Pygame - stubs accept the API calls but skip the GPU operations.

### Text and fallback fonts

Both renderers draw text in the bundled Liberation Sans, which covers
Latin, Greek and Cyrillic. For other scripts -- Chinese, Japanese, Korean --
a game ships the faces it needs and sets them as fallbacks:

```python
from pyguara.graphics import fonts

fonts.set_fallback_fonts([
    "assets/fonts/NotoSansJP-Regular.otf",   # first: the player's language
    "assets/fonts/NotoSansSC-Regular.otf",
    "assets/fonts/NotoSansKR-Regular.otf",
])
```

- **A character Liberation Sans lacks is drawn from the first fallback
  that has it.** Characters it has never use a fallback, so Latin text
  looks the same with or without them.
- **Put the face for the player's language first.** Chinese and Japanese
  share Han characters but draw some of them differently, so `直` from the
  Chinese face looks wrong to a Japanese reader. Set the list again when
  the language changes; both renderers draw their glyphs again.
- **Line height stays Liberation Sans's**, so a label does not grow
  because it holds a CJK character. Noto Sans CJK fits inside it.
- **Single-face `.ttf` or `.otf` files only**, not `.ttc` collections: the
  pygame renderer opens the first face in a file. Noto publishes per-region files
  (`NotoSansSC`, `NotoSansJP`, `NotoSansKR`) under the SIL Open Font
  License.
- **Read once, through `pyguara.assets`**, when they are set, so the faces
  can ship in a pack.

---

# UI System

The UI system (`pyguara.ui`) is a tree of widgets that keep their own state and are
drawn over the game. `scene.ui_manager.add_element(widget)` shows one. See
[UI Builder](../systems/ui-builder.md) for writing a screen in few lines, and
[UI Design System](../systems/ui-design-system.md) for how it looks.

## Architecture
- **UIManager**: Routes input events (`OnMouseEvent`) to widgets, and runs a
  layout pass over every root before rendering -- applying `LayoutConstraints`
  and container stacking -- re-run on window resize or `invalidate_layout()`.
- **UIElement**: Base class for all widgets (`Button`, `Panel`, `Label`).
- **Layouts**: `LayoutConstraints` position/size an element against its parent
  (anchor, margin, percentage); `BoxContainer` stacks children
  vertically/horizontally with alignment, `GridContainer` wraps them into N
  columns, and `ScrollContainer` clips and scrolls contents larger than their
  window.
- **Theme**: a global `UITheme` (`get_theme()`/`set_theme()`) controls colors
  and spacing; elements read it live, so a swap re-skins existing widgets.

## Keyboard focus

`UIManager` keeps a focus ring, so a menu is reachable without a mouse:

| Key | Moves |
|---|---|
| `Tab` / `Down` / `Right` | Focus forward, wrapping at the end |
| `Shift+Tab` / `Up` / `Left` | Focus back, wrapping at the start |

```python
element.focusable = True          # Button/Checkbox/Slider/TextInput: already True
manager.focus_next()              # or focus_previous()
manager.focus_ring()              # every focusable element, in order
```

**Order is the element tree, depth-first**, in the order roots were added and
children were parented — the order a reader's eye takes through a declared
layout, with no geometry involved. A hidden or disabled element is skipped
along with its whole subtree, so a collapsed panel's contents aren't reachable
by Tab just because they still exist.

**Traversal is the fallback, not the first move.** The focused element sees the
key first and Tab or an arrow only moves focus if it didn't consume it — which
is what lets a text input keep its arrow keys for the caret while the same keys
traverse a row of buttons.

`focusable` is off by default: a container, a label or a decorative panel is
not a stop on the ring, and opting in is a smaller thing to get right than
opting every layout box out.

## Grids

```python
grid = GridContainer(Vector2(20, 20), Vector2(300, 300), columns=5,
                     spacing=4, row_height=48)
```

Children flow left to right and wrap, so adding one never means rewriting the
layout. Column width is uniform — the content width split `columns` ways minus
spacing — because that is what a slot grid means. Row height is the tallest
child in that row, or `row_height` for square cells regardless of content.

`STRETCH` (the default) fills each cell, which is what an inventory or an
ability bar wants; any other alignment keeps each child's measured size and
centres it in its cell. A container placed in a cell lays out against that
cell.

## Scrolling and clipping

```python
log = ScrollContainer(Vector2(20, 20), Vector2(300, 200), scroll_speed=30.0)
log.add_child(message_list)
log.scroll_to_end()
```

`UIRenderer` has a clip stack for this:

```python
renderer.push_clip(rect)    # intersects with any active clip
renderer.pop_clip()
```

**Nesting intersects rather than replaces.** That is the only behaviour that
lets a scroll container live inside another one — an inventory inside a
scrolling sidebar must not draw outside the sidebar just because its own
viewport is larger. An empty intersection clips everything away, which is
correct: none of the inner element is on screen.

Pair every push with a pop, in a `finally` if the widget can raise. A leaked
clip is dropped at `present()` with a one-time warning, so one unbalanced push
truncates a single frame rather than every frame after it.

### What the viewport does

- **It places its own children**, like `BoxContainer` does, stacking them along
  the scroll axis and stretching them across it. That is what makes the layout
  idempotent: an element without constraints keeps its own `rect`, so a
  viewport that merely translated what it found would translate it *again* next
  frame and walk the contents off screen. Put a `BoxContainer` or
  `GridContainer` inside for spacing or columns.
- **It shifts children during layout, not during render.** Translating at draw
  time leaves every `rect` unscrolled, so a click lands on whatever used to be
  under the cursor — the fifth inventory slot selecting the second. Moving the
  rects means the click, the hover and the pixels all agree.
- **The offset re-clamps every layout.** A filtered inventory or a cleared log
  leaves the offset past an end that no longer exists, and a blank viewport the
  player cannot scroll back from.

### Wheel routing

`ScrollContainer` implements the `Scrollable` capability protocol, tested with
`isinstance` — the same shape as `TextInsertable`, and for the same reason:
only a viewport has any use for a scroll delta, and widening
`handle_event()` would break every widget that implements the three-argument
form.

`UIManager` hit-tests the cursor and walks **up** from whatever is under it to
the nearest `Scrollable`, so the wheel over a button inside a list still
scrolls the list. A `Scrollable` already at its end returns `False` and the
walk continues, so the page behind a list that cannot scroll still does.
Routing follows the pointer, not focus: a focused text field across the screen
is not what the player is pointing at.

## Layout invalidation

The manager re-runs layout when it is dirty. Three things mark it dirty on
their own:

```python
label.set_text("10")        # a label sizes itself from its content
element.visible = False     # siblings after it move up
container.add_child(widget)
```

`UIManager.invalidate_layout()` is for anything the manager cannot see.

## Integration
The UI is rendered via the `UIRenderer` protocol, allowing it to sit on top of the main game render pass.

## Measured ceiling

The render path has been benchmarked; the figures live in
[Measured Limits](../guides/performance.md). Two results are worth knowing
before optimising anything here:

- **At scale the bottleneck is the CPU, not the GPU**: building a sprite's
  command and batching it, in Python, costs more than drawing it. About 2,500
  entities that move, turn and are drawn fit in a 60 Hz frame.
- **Past that, use a [table](../guides/moving-many.md#a-table)**, whose rows are
  placed natively: 30,000 fit in the same frame.
