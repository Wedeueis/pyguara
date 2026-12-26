# Character movement

A character the player controls is moved by **`CharacterMover`**, a swept
collide-and-slide mover, and has no physics body at all.

## Why not a rigid body

A rigid body is moved first and pushed back out of what it entered afterwards.
A character that is given a velocity every tick keeps pressing into the floor
and the walls, so it is always a little inside them, and that is where sinking,
catching on the seams between tiles, creeping along walls and tunnelling come
from. More solver steps make each of them smaller and none of them go away.

`CharacterMover` tests a step before taking it. A character is never inside a
solid, so there is nothing to push it out of.

`RigidBody` is still right for what should tumble, stack and be thrown about.

## The mover

`CharacterMover` (`pyguara/physics/character_mover.py`) follows Celeste's
model. It moves a character one whole pixel at a time, one axis after the other,
and tests every pixel, so it stops flush against what it meets however fast it
goes. What is left of a pixel is kept in `remainder` and added to the next
move: gravity is rarely a whole number of pixels per tick.

```python
result = mover.move(
    position, half_extents, velocity * dt,
    remainder=remainder, entity_id=player.id, layer=collider.layer,
)
result.position, result.remainder       # for the next tick
result.hit_x, result.blocking_x         # stopped by a wall, and by which entity
```

| Method | What it does |
| --- | --- |
| `move(...)` | Moves by `delta`, stopping at solids |
| `slide(...)` | Spends what a blocked move lost along a diagonal wall or round a corner |
| `probe(...)` | What is one pixel away in a direction, without moving: is it on the ground? |
| `fits(...)` | Whether a step into a place would be free |

A box that rests exactly flush counts as touching, and a touch is an overlap to
the engine's queries. `SKIN` (0.05 px) is taken off every box that is asked
about, so that a resting contact does not block the next step. It never changes
where anything settles.

## The components

| Component | On |
| --- | --- |
| `CharacterBody` | The character, in place of a `RigidBody`: its velocity, whether it is on the ground, what it rides, its knockback |
| `Collider` | The character too, for its size and its layer. No shape is made in the engine, so a character cannot detect itself |
| `MovingSolid` | A platform or a door that moves. It also has a KINEMATIC `RigidBody` and a `Collider`, so dynamic bodies collide with it as usual |
| `Pushable` | A `MovingSolid` that a character can shove, such as a crate |

## What moves a character

**Itself.** `PlatformerSystem` and `TopDownSystem` turn a wanted velocity into a
`move()`. See [the kits](#the-kits).

**A moving solid.** `SolidSystem` compares where each `MovingSolid` is with
where it was a tick ago, and `SolidMover` carries what stands on it and pushes
what is in its way. A character with no room to be pushed into is squished:
`CharacterBody.squished` is set and `OnActorSquished` is dispatched. What that
means, damage or death or nothing, is the game's to say.

**A push.** With a `solid_mover`, a `PlatformerSystem` whose character walks into
a `Pushable` shoves it by as much as the character had left to go, and then the
character follows.

**A hit.** `apply_knockback(body, velocity, duration)` replaces the character's
velocity and ignores its input for `duration` seconds, while the velocity decays
and gravity goes on. The decay, like `PlatformerController.acceleration`, is
given per sixtieth of a second and applied for the time each step covers, so
changing the fixed rate does not change how a character feels.

## The order of a tick

Each step reads what the one before it wrote:

1. whatever decides where the solids go, such as a patrol script;
2. `PhysicsSystem.sync_kinematic_transforms()`, so that queries see the solids
   where they are now;
3. `SolidSystem`, which carries and pushes characters;
4. `PlatformerSystem`, which moves each character against that;
5. `PhysicsSystem`, which steps the dynamic bodies.

`GameplayScene.fixed_update()` in `examples/guara_falcao/scenes.py` runs them in
that order. A game without moving solids needs none of it: register the movement
system and call `use_physics()`.

## What stops a character

`CharacterMover`'s `move()`, `slide()` and `probe()` take the character's
`layer`, and are stopped by what a body on that layer would collide with:
each of the two has to accept the other, and members of one non-zero group
never do. The movement kits pass their `Collider.layer`. Without a layer,
every solid stops it.

A one-way collider stops a character only by its solid face
(`one_way_normal`, up by default). One rising through a platform, walking
past its end, or already inside it is not stopped; one that comes down on it
lands. A one-way slope is walked up and down like any other. A
`MovingSolid` that is one-way pushes only out of that face, and one whose
layer does not collide with a character's neither carries nor pushes it.

The box is level however the entity is turned. `character_bounds()` in
`pyguara/physics/bounds.py` gives it, and `collider_bounds()` the box around
a collider turned with its entity.

## Slopes and steps

`CharacterMover.move(..., step_height=n)` lets a standing character rise or
drop up to `n` pixels for each pixel it walks, so it stays on the ground
along a slope and steps onto a low kerb. `PlatformerController.step_height`
is 2: slopes up to 63 degrees. Steeper is a wall, and 0 turns it off.

Build a slope from `Collider.polygon(points)`, or a
sloped tile shape in Tiled. Horizontal speed is the same on a slope as on
the flat.

A top-down character slides along a diagonal wall, slower the more it faces
it, and slips round a corner it only grazes. `CharacterMover.slide()` does
that after a blocked `move()`, for a mover of your own.

## The kits

The mover knows nothing about gravity or genre, and is core. What a genre does
with it is in a [kit](../kits/index.md):

- **`pyguara.kits.platformer_movement`**: `PlatformerController` and
  `PlatformerSystem`, with coyote time, a jump buffer, wall slides and wall
  jumps. Gravity is `(0, 900)` unless it is given another, whatever the
  physics world's is.
- **`pyguara.kits.topdown_movement`**: `TopDownBody` and `TopDownSystem`, in any
  direction, with actors that keep apart from each other.

A character that something else steps, such as a player controller or network
prediction calling `step_body` itself, sets `TopDownBody.moved_elsewhere`.
`TopDownSystem` then leaves its movement alone, so it isn't moved twice, and it
still takes part in separation. Separation moves positions directly, and stops at
the same solids the actor walks into; for a crowd that should flow rather than be
nudged apart, give the actors a separation force instead (`FlockingSystem`'s does
this) and leave `separation_radius` at zero.

Core does not register a kit's components. To use one in a prefab, register it:

```python
from pyguara.kits.platformer_movement import PlatformerController

container.get(ComponentRegistry).register(PlatformerController)
```

## Seeing it

`ColliderDebugRenderer` (`pyguara/graphics/collider_debug.py`) draws the outline
of every collider, and `PlatformerProbeDebugRenderer`, in the platformer kit, the
probes for the ground and the walls. F1 shows both in `guara_falcao`.
