# Physics System

PyGuara simulates physics with **Rapier**, in the native extension, behind
the `IPhysicsEngine` protocol. A game that ran on pymunk, before 0.8, should
read [Coming from pymunk](#coming-from-pymunk).

A scene asks for physics in `on_enter()`, and everything with a `RigidBody` in
it is simulated from then on, joints and trigger volumes included:

```python
def on_enter(self) -> None:
    self.use_physics(gravity=Vector2(0, 900))   # pixels per second squared, y down

    crate = self.entity_manager.create_entity()
    crate.add_component(Transform(position=Vector2(400, 100)))
    crate.add_component(RigidBody())
    crate.add_component(Collider.box(32, 32))
```

Without `gravity` it takes the configuration's `physics.gravity_x` and
`gravity_y`, which are 0. Each scene has a world of its own, `physics_engine`,
which ends with the scene.

## Components

### RigidBody
Represents a physical object the physics engine simulates.
- **Dynamic**: Affected by forces and gravity.
- **Static**: Immovable (walls, ground).
- **Kinematic**: Moved by code but affects dynamic bodies (platforms).

`velocity` and `angular_velocity` read and set how it moves, from the moment it
is created. `linear_damping` and `angular_damping` slow it down as drag would,
`gravity_scale` changes how much gravity pulls on it, and `fixed_rotation` keeps
it upright.

A **player character is the exception** — it should carry a `CharacterBody`,
not a `RigidBody`. See [Platformer characters](#platformer-characters-charactermover-not-rigidbody)
below.

### Collider
Defines the collision shape and properties.
- **Shapes**: `Collider.box(width, height)`, `circle(radius)`,
  `capsule(width, height)`, `polygon(points)` and `segment(points)`, in world
  pixels. Any other field goes by keyword.
- **Properties**: Friction, Restitution (bounciness), Density.
- **Layers**: `CollisionLayer(category, mask, group)` says what it collides
  with. Two shapes meet when each one's mask accepts the other's category, and
  members of one non-zero group never do.
- **One-way**: `one_way=True` makes a platform that is solid only from
  `one_way_normal`, which is up by default.
- **Trigger**: `is_sensor=True` makes it a non-solid trigger volume.

An entity has one `Collider`. `ExtraColliders` adds shapes to the same body, for
one that no single shape fits.

## PhysicsSystem

The `PhysicsSystem` synchronizes the ECS `Transform` component with the physics engine's bodies.
- **Pre-Step**: Moves the bodies whose `Transform` your code changed.
- **Step**: Advances simulation (`dt`).
- **Post-Step**: Updates the `Transform` of the bodies that moved.

A `Transform` you write to is therefore followed, for a body of any type: a
dynamic one is moved there and keeps its velocity. A `RigidBody` or a `Collider`
already in use is not watched: after changing a field of one, call
`entity_manager.notify_component_changed(entity.id, Collider)`.

A force from `apply_force` lasts for the whole of the next step, whatever the
number of substeps, and then is gone: apply it each tick to keep pushing.
A size that is not above zero, or a number that is not finite, raises
`ValueError` where it is given.

### Substepping

`physics.substeps` (default **4**) splits each tick into that many solver
steps. What they buy is joints. A chain of 20 pinned links with a
weight 50 times a link's on the end stretches 0.3% at four substeps, 30% at
two, and comes apart at one. Stacking does not change: a column of 20
boxes sinks 12 px at any count. Four cost 2.7x one while bodies move and
1.4x once they sleep; `docs/guides/performance.md` has the table. A game
with many moving bodies and no joints can set `physics.substeps` to 1 or 2.

### Fast bodies

Static walls stop a fast body whatever the substeps: with **one**, an 8px box
stops at a 10px wall at 20,000 px/s (333px a step), and a 1px box at a 1px
wall. Only a circle of 1 or 2px fired into a wall as thin, at 20,000 px/s, came
out just past it.

*Moving* bodies are another matter: two of them can pass through each other
between two steps. `RigidBody(continuous=True)` prevents it for the body that
has it, at some cost, so give it to bullets and not to everything. A shot that
hits at once needs no body at all: use `raycast`.

### The engine

`physics.backend` names the engine, and `rapier` is the only one.
Bootstrap logs it with the substep count (`physics: rapier, 4 substeps`).
It covers bodies, circle and box colliders, materials, collision layers
and groups, sensors, collision events, forces and impulses, every query,
every joint type, one-way platforms and the native swept mover
(`sweep_box`, `step_bodies`).

A game that builds a physics world of its own -- a room's walls kept
apart from the main world, say -- should make it with
`pyguara.physics.create_physics_engine(config.physics)`, so it is
configured as the main one is.

Refused rather than ignored: a `max_force` on any joint but a motor, which
Rapier can cap only on a motor. It raises `NotImplementedError`.

### Coming from pymunk

pymunk was the engine until 0.8. `physics.backend = "pymunk"`, in a config
file or as `PYGUARA_PHYSICS_BACKEND`, now stops the game at startup with
`RetiredBackendError`. `PymunkEngine` is gone; `RapierEngine` or
`create_physics_engine` replaces it. Chipmunk's two tunings,
`physics.penetration_recovery` and `physics.sleep_time_threshold`, are gone
with it, and a config file that still sets them loads with a warning naming
each key. The `pymunk` package is no longer a dependency: `Vector2` is the
engine's own, in the native extension.

What a game notices:

- **Collision events are reported after each solver step**, not during
  it. A pair whose `on_collision_begin` returns False is resolved for one
  solver step before it stops being; Chipmunk stopped at once.
- **A ray is a line**, where Chipmunk's had a radius of one pixel.
- **Results differ**: Rapier settles a stack differently, so a replay or a
  golden frame with rigid bodies in it changed with the switch.
- With a collision system attached, which every game started through
  `create_application` has, Rapier steps a pile of falling boxes in about a
  fifth of pymunk's time, and its swept mover keeps its speed with moving
  bodies in the world; see [performance](../guides/performance.md).

## Collision Handling

Collisions generate events via the `CollisionSystem`, which `bootstrap.py`
wires to the physics engine. Subscribe on the `EventDispatcher`:

*   **`OnCollisionBegin` / `OnCollisionPersist` / `OnCollisionEnd`**: two
    solid (non-sensor) colliders touching.
*   **`OnTriggerEnter` / `OnTriggerStay` / `OnTriggerExit`**: something
    overlapping a sensor collider.

```python
def on_enter(self) -> None:
    self.event_dispatcher.subscribe(OnCollisionBegin, self.on_collision)

def on_collision(self, event: OnCollisionBegin) -> None:
    print(f"Entities {event.entity_a} and {event.entity_b} collided!")
```

The engine reports a contact pair in its own order and tells
`CollisionSystem` which side owns the sensor; the trigger events always come
out with `trigger_entity` set to the sensor's entity and `other_entity` the
body that entered it, regardless of that order.

Each pair of colliders is reported at most once a tick, with the impulse it
exchanged over the whole of it. A pair that meets and parts within one tick
begins and ends in it. Two sensors that overlap give an event for each, and
`OnTriggerEnter` and `OnTriggerExit` count an entity once however many
colliders it has: it leaves when the last of them does. A solid entity with
several colliders does begin and end once for each; ask
`CollisionSystem.is_colliding(a, b)` whether any still touch.

## Spatial queries

Collision *events* tell you what is touching what. To ask the world a
question directly — what did the player click, who is in the blast radius,
does this space fit — use the read-only queries on `IPhysicsEngine`
(`raycast`, `raycast_all`, `point_query`, `overlap_box`, `overlap_box_all`,
`overlap_circle`, `region_query`). They are documented on their own page:
[Spatial Queries](queries.md).

## Trigger volumes

A `TriggerVolume` component is the high-level way to use a sensor: it keeps a
live `entities_inside` set, supports tag filtering and one-shot
deactivation, and dispatches `OnVolumeEnter` and `OnVolumeExit`. Switched on
(`active = True`) with something already inside, it is entered then.

`Scene.use_physics()` runs `TriggerSystem`, which does all of it. It sees
physics bodies and also characters moved by `CharacterMover`, which have a
`Collider` and no `RigidBody`. It gives the volume's entity the pieces it
needs to enter the simulation:

*   a sensor `Collider` matching the volume's shape, and
*   a static `RigidBody`, if the entity has none -- `PhysicsSystem` only
    registers shapes for entities that have a body. Add your own KINEMATIC
    `RigidBody` instead if the trigger has to move with a platform.

```python
zone = entity_manager.create_entity()
zone.add_component(Transform(position=Vector2(400, 300)))
zone.add_component(TriggerVolume.box(100, 100, tags={"player"}))
# ...later, any frame:
if zone.get_component(TriggerVolume).contains_entity(player.id):
    ...
```

## Joints

`Joint` connects two entities' `RigidBody` bodies. The component is pure
data; `JointSystem`, which `Scene.use_physics()` runs, turns it into a real
constraint.

| Type | What it holds |
| --- | --- |
| `PIN` | The anchors at the distance they were joined at |
| `DISTANCE` | The anchors between `min_distance` and `max_distance` |
| `SPRING` | The anchors near `min_distance`, by `stiffness` and `damping` |
| `SLIDER` | The target on a line along `axis`, between the two distances, not turning |
| `GEAR` | The target turning `ratio` times as far as this body |
| `MOTOR` | The target spinning at `motor_speed` relative to this body |

`GEAR` and `MOTOR` join rotations only, so pin a wheel to its axle as well.
An entity carries one `Joint`: put the second on the other body, or on an
entity of its own.

```python
from pyguara.physics.joints import create_pin_joint

bob.add_component(create_pin_joint(target_entity_id=anchor.id))
```

`JointSystem` builds the constraint in the tick both entities have a
`RigidBody`, before it is stepped, and destroys it when either entity is
removed or the `Joint` component is taken off its entity. After changing a
field of a joint in use, call
`entity_manager.notify_component_changed(entity.id, Joint)` and it is built
again. Factory helpers: `create_pin_joint`, `create_distance_joint`,
`create_spring_joint`, `create_slider_joint`, `create_gear_joint`,
`create_motor_joint`, plus `create_rope_chain` for a segmented rope.

## Platformer characters: CharacterMover, not RigidBody

A platformer character is the one thing that should **not** be a `RigidBody`.
Assigning it velocity and letting the solver resolve overlap after the fact
is what produces sinking, seam catching, wall creep and tunnelling — a
character pressed into geometry is briefly inside it until the solver pushes
it back out.

Instead, give it a `CharacterBody` (velocity, ground state, knockback) and a
`Collider` used only for its dimensions — no shape is registered with the
physics engine at all. `PlatformerSystem` sweeps it every tick with
`CharacterMover`, which advances one whole pixel at a time and stops flush
the instant a step would overlap something, so penetration cannot occur by
construction.

The same model extends to what the character touches:

- **`MovingSolid`** + **`SolidSystem`** carry or push any `CharacterBody`
  a moving platform touches (riding on top, or shoved from the side).
- **`Pushable`**, added to a `MovingSolid`, lets a character shove it —
  a crate, say — instead of just stopping at it.
- **`apply_knockback()`** overrides a character's velocity for a short,
  decaying window, for hits and explosions.

`RigidBody` is still the right choice for everything else — crates before
they're pushed, ragdolls, projectiles, the level's static geometry. See
[Character Movement](character-movement.md) for how it works and the order the
systems run in.
