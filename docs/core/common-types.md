# Core Types

`pyguara.common` holds the primitives every other subsystem shares: `Vector2`,
`Color`, `Rect`, and the `Transform` component.

## Axis convention

**Y increases downwards.** This matches SDL, pygame, and the engine's own
defaults — `PhysicsConfig.gravity_y` is *positive* for a platformer.

Everything follows from that: "up" is negative Y.

```python
Vector2.up()     # (0, -1)
Vector2.down()   # (0,  1)
Vector2.left()   # (-1, 0)
Vector2.right()  # (1,  0)

Transform().up   # (0, -1), rotated by the transform's world rotation
```

## Vector2

An immutable 2D vector, implemented in the native extension. Every operation
returns a new `Vector2`; nothing mutates in place. Its components are always
floats: `Vector2(3, 4).x` is `3.0`.

It behaves as the `(x, y)` tuple it equals: it unpacks, indexes, has a length
of 2, compares equal to `(x, y)` and hashes the same, so it can look up a dict
keyed by plain tuples. It is not a `tuple` subclass, so `isinstance(v, tuple)`
is False. Anywhere a coordinate is accepted, a tuple, a two-item list or any
object with `x` and `y` works too.

```python
v = Vector2(3, 4)
v.magnitude        # 5.0
v.sqr_magnitude    # 25.0 -- no square root, use it to compare distances
v.normalize()      # (0.6, 0.8); a zero vector normalises to zero, not an error
v.distance_to(other)
v.lerp(target, 0.5)
v.to_tuple(), v.to_int_tuple()
```

### Angles

Two rotation methods, named so the unit is unmissable:

```python
v.rotated(math.pi / 2)      # radians
v.rotate_degrees(90)        # degrees
```

There is no plain `rotate()` on a vector: a name one letter away from
`rotated()` could not say which unit it took.

`Vector2(0, 0)` is **falsy**, as the tuple it equals would not be.
Use `if v is not None`, never `if v`, when a zero vector is a legitimate value.

## Color

An immutable RGBA colour, one byte per channel, with no backend dependency. It
hashes, so it can be a dictionary key, and changing one means building another:

```python
faded = color.with_alpha(128)
color.lighten(0.2), color.darken(0.2)
```

Channels are coerced to `int` and **clamped to 0–255** on construction, so
arithmetic that overshoots saturates instead of handing a backend an
unrepresentable value:

```python
Color(300, -5, 128)          # Color(255, 0, 128)
Color.from_hsv(0, 5, 5)      # Color(255, 0, 0), not garbage
Color(0, 0, 0).lerp(Color.WHITE, 0.5)
```

```python
Color.from_hex("#FF00AA")    # also "0xFF00AA" and "#FF00AAFF"
color.to_hex()               # "#FF00AA"; to_hex(include_alpha=True) adds the pair
color.normalized             # (r, g, b, a) as floats in 0.0-1.0, for shaders
color.to_hsv()               # (hue 0-360, saturation 0-1, value 0-1)
```

Named constants live on `Color` itself — `Color.WHITE`, `Color.BLACK`,
`Color.RED`, `Color.TRANSPARENT`, and so on. `pyguara.common.palette` re-exports
them as `BasicColors` and adds `DebugColors` for debug drawing; it holds no
independent definitions, so the two spellings cannot drift apart.

## Rect

An axis-aligned rectangle in integer pixel coordinates. Mutable, matching
`pygame.Rect`, because the UI layout engine assigns to `rect.x` in place.
Coordinates are truncated to `int` on construction, so building one straight
from `Vector2` components works without an explicit cast.

```python
r = Rect(10, 20, 30, 40)
r.left, r.top, r.right, r.bottom
r.centerx, r.centery, r.center_vec, r.position, r.size

r.contains_point(Vector2(15, 25))   # right/bottom edges exclusive
r.colliderect(other)                # touching edges do not overlap
r.contains(other)                   # edges inclusive
r.inflate(4, 4)                     # grows around the same centre
```

## Transform

Position, rotation and scale, with optional parenting. Angles are **radians**
everywhere except `rotation_degrees`.

`Transform` is a data-only component, so its behaviour is free functions
beside it in `pyguara.common.components` — the same split
`StatBlock`/`get_stat` and `Health`/`apply_damage` use. Properties
(`position`, `rotation`, every `world_*`) stay on the component.

```python
from pyguara.common.components import Transform, look_at, rotate, translate

t = Transform(position=Vector2(100, 50), rotation=math.pi / 2)
t.position, t.rotation, t.rotation_degrees, t.scale
translate(t, Vector2(5, 0))
rotate(t, math.pi)          # radians
look_at(t, Vector2(0, 0))   # points `forward` at a world position
```

### Drawing between two ticks

A `Transform` with `interpolate=True` is drawn between its last two fixed steps,
so it moves smoothly at any display rate. Physics sets it on every body that can
move. Use `teleport()` for a jump that is not motion, or the entity is drawn
streaking across everything in between:

```python
teleport(transform, spawn_point)
```

`render_position(transform, alpha)` gives the place to draw at for a manual
draw; pass the scene's `render_alpha`.

### Hierarchy

A parented transform stores values *local* to its parent; the `world_*`
properties resolve the chain.

```python
set_parent(child, parent)                            # keeps world position
set_parent(child, parent, keep_world_transform=False)  # keeps local values
set_parent(child, None)                              # detach
```

World values are cached and rebuilt lazily: a setter marks the subtree dirty,
and the next `world_*` read recomputes only what it needs. This is transparent
— move a parent and every descendant's world position follows.

Cycles are rejected:

```python
set_parent(t, t)                     # ValueError
set_parent(a, b); set_parent(b, a)   # ValueError
```

A cycle has no world transform, so without this guard every later `world_*`
read recursed until the stack ran out. `is_ancestor_of(t, other)` exposes the
same check.

### Coordinate conversion

```python
local_to_world(t, Vector2(1, 0))
world_to_local(t, Vector2(110, 55))
distance_to(t, other_transform)      # world space
```

A zero world scale is not invertible; `world_to_local` returns the origin
rather than raising mid-frame.

### Why the behaviour is beside Transform, not in a system

None of this is per-frame work over a query. They are independent operations a
caller invokes at a moment of its choosing, and a system would only have to
expose each of them as a method again.

The lazy `world_*` cache is on the component, since its property setters are
what invalidate it.

## Randomness

Draw random numbers from a `RandomService` stream, not from Python's `random`
module. The streams come from one seed, so a run can be repeated exactly,
which is what a [replay](../systems/replay.md) needs.

```python
from pyguara.random import RandomService

rng = self.container.get(RandomService).stream("loot")
if rng.random() < 0.2:
    drop = rng.choice(["coin", "potion"])
```

- **A stream is named by what it is for.** Each draws its own sequence, so an
  extra draw for a particle never moves what the loot gives.
- **The seed** is `debug.rng_seed` in the [configuration](configuration.md).
  Left at `None`, every run has a new one, which `root_seed` reports.
- **A stream has** `random()`, `uniform(a, b)`, `randint(a, b)`, `choice(seq)`
  and `shuffle(seq)`.
- **`get_state()` and `restore_state()`** put the service in a save file and
  back, and the state can go through JSON.

## Rules of thumb

1. Y is down. "Up" is negative Y, in `Vector2` and `Transform` alike.
2. Never test a `Vector2` for truthiness — `Vector2(0, 0)` is falsy.
3. Radians everywhere, except `rotate_degrees()` and `rotation_degrees`.
4. Let `Color` clamp; do not pre-clamp channels at call sites.
5. Define colours once, on `Color`. `BasicColors` re-exports, never redefines.
