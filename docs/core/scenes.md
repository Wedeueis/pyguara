# Scenes

A scene is one self-contained slice of the game: a level, a menu, a cutscene.
`SceneManager` decides which scenes are live, which receive updates, and which
get drawn.

## A scene owns its world

Each `Scene` has its **own** `EntityManager` and `SystemManager`. There is no
global one. A pause menu pushed over a level therefore cannot see or disturb
the level's entities.

`resolve_dependencies()` builds the rest — camera, render system, prefab
factory, and the six engine systems (Tilemap, Tween, Steering, AI, AudioSource,
Animation) — before `on_enter()` ever runs. A scene that does without some of
them lists the ones it wants in its `default_systems`.

```python
class Level(Scene):
    def on_enter(self) -> None:
        player = self.entity_manager.create_entity()
        player.add_component(Transform(position=Vector2(100, 100)))

    def update(self, dt: float) -> None:
        ...                      # display rate: animation, camera

    def fixed_update(self, fixed_dt: float) -> None:
        ...                      # fixed rate: physics, AI
```

Every one of these is optional. The default `render()` draws the scene's
sprites, maps and lights.

## Switching on physics, light and maps

A scene has what it asks for, in `on_enter()`:

| Call | The scene then has |
| --- | --- |
| `self.use_physics(gravity)` | a physics world of its own, stepped after its systems, with joints and triggers. `self.physics_engine` queries it |
| `self.use_lighting(ambient)` | lights and shadows. Without it the scene is fully lit |
| `self.load(path)` | a texture, or another asset by its class, freed when the scene ends |

[Maps](../graphics/tilemaps.md) need no call: add a `TilemapView` to draw one, a `TileCollision` to make
it solid and a `LightOccluder` to give it shadows. The scene's `camera` updates
itself: `self.camera.follow(player.get_component(Transform))`.
`examples/lantern/scenes.py` is a small game that uses all of it.

A `TableView` draws thousands of simple things at once, from the columns of a
`Table`; see [Moving Many Things](../guides/moving-many.md#a-table).

Two scenes that each use physics share nothing, so a battle pushed over a map
does not move the map's bodies.

## Reaching the engine's services

A scene reads the four services nearly every scene needs through typed
properties:

| Property | Service | For |
| --- | --- | --- |
| `self.scene_manager` | `SceneManager` | switching, pushing and popping scenes |
| `self.ui_manager` | `UIManager` | building and clearing the HUD and overlays |
| `self.input_manager` | `InputManager` | actions, bindings and input contexts |
| `self.application` | `Application` | step hooks, time scale, quitting |

`self.camera`, `self.render_system` and `self.prefab_factory` are the scene's
own. `self.event_dispatcher` is the application's dispatcher, supplied with
the container. `self.tr(key)` translates a text (see
[Localisation](../systems/localisation.md)). Anything else, such as the
`AudioManager`, is `self.container.get(T)`, the escape hatch. Ask the scene for
physics, with `self.physics_engine`: the `IPhysicsEngine` in the container is
another world, with none of this scene's bodies in it.

```python
class Pause(Scene):
    def on_enter(self) -> None:
        panel = Panel(...)
        self.ui_manager.add_element(panel, UILayer.OVERLAY)

    def _resume(self) -> None:
        self.ui_manager.clear(UILayer.OVERLAY)
        self.scene_manager.pop_scene()
```

**Ask from `on_enter()` onwards.** The container arrives in
`resolve_dependencies()`, after `__init__`, so an accessor read in the
constructor raises `SceneNotReadyError` and says so. Each read is a lookup in
the container, not a cached copy, so a service a test substitutes is the one
the scene sees. ADR 0012 records why this, and not constructor injection.

**A scene's constructor takes nothing it has to be handed.** The name
defaults to the class name, and the dispatcher arrives with the container:

```python
class Level(Scene):
    def __init__(self, number: int) -> None:
        super().__init__(f"level-{number}")
        self.number = number
```

A scene that passes a dispatcher of its own, `super().__init__(name,
dispatcher)`, keeps it, and can then subscribe in its constructor.

## What ends with the scene

A scene cleans up after itself: its systems, its physics world, the assets it
got from `self.load()`, and every event subscription that it or one of its
systems made. Two things need to be told that they belong to it:

```python
self.start_coroutine(self.intro())          # stopped when the scene exits
self.on_teardown(lambda: channel.stop())    # anything else to undo
```

A sequence started on `CoroutineManager` directly goes on in the next scene.
Teardown callbacks run after `on_exit()`, the last one registered first.

## Registering

```python
manager.register(Level("level_1", dispatcher))
```

Registration order and container availability do not matter: a scene
registered before the DI container arrives is wired when it does. Registering
a second scene under a name already in use replaces it and logs a warning,
since the displaced scene becomes unreachable. Registering the same scene
object again changes nothing.

## Switching versus stacking

Two ways to change what is active, with different lifetimes:

```python
manager.switch_to("menu")            # replace everything
manager.push_scene("pause")          # overlay, keeping what is beneath alive
manager.pop_scene()                  # return to what is beneath
```

**`switch_to()` tears down the entire stack.** Every scene currently live is
exited, LIFO — the current one first, then the stack top-down — before the new
scene is entered. Nothing survives a switch.

**A scene can be entered again.** Going back to the menu from a game, or
switching to the scene already current, exits it and enters it afresh: it is
wired again first, so its engine systems and its DI scope are new, and then
`on_enter()` runs. Systems the scene registered itself are gone with the
exit, so register them in `on_enter()`, not `__init__`. Its entities are not
cleared, so an `on_enter()` that spawns should clear what the last visit
left. `Application.begin(scene)` leaves a scene that is already current as
it is.

**`push_scene()` keeps the scene beneath alive.** It is paused, not exited, and
`pop_scene()` resumes it. This is the pause-menu, dialog and inventory shape.
A scene already on the stack cannot be pushed again: that raises `ValueError`.

### `pause_below`

```python
manager.push_scene("pause", pause_below=True)    # default: freeze what's under
manager.push_scene("dialog", pause_below=False)  # let it keep running
```

`pause_below` controls **updates only**. Scenes beneath are always still
rendered, which is what makes a pause menu show the frozen game behind it.

The rule composes down a deep stack: the walk starts at the current scene and
stops at the first `pause_below=True` it meets, so an inventory over a
non-pausing dialog over a level updates all three, while one pausing layer
freezes everything below it.

## Persistent layers

A third lifetime, for the thing neither of the above covers: a scene that
outlives a `switch_to()` of the world beneath it.

```python
manager.add_layer("hud")             # enters it, and keeps it
manager.switch_to("floor2")          # the stack unwinds; the HUD does not
manager.remove_layer("hud")          # exits it
```

A roguelike floor change is "swap the world scene, keep the HUD": a run-wide
HUD, minimap or status overlay keeps its state across it.

A layer lives **outside** the stack, which is why `switch_to()` — which unwinds
the stack entirely — leaves it alone.

| | Lifetime |
| --- | --- |
| `switch_to()` | replaces the stack; nothing in it survives |
| `push_scene()` | keeps what is beneath alive, paused |
| `add_layer()` | survives both, until `remove_layer()` or `cleanup()` |

### Render order

Layers draw **above the whole stack**, in `order` then insertion order:

```python
manager.add_layer("hud", order=0)
manager.add_layer("modal", order=10)    # covers the HUD
manager.layers                          # ("hud", "modal") — render order
```

They also draw above an **in-flight transition**. A persistent HUD that blinks
out during every floor change defeats the point of persisting it; a game that
wants one covered by the fade can remove it for the duration.

### Updates

A layer updates every frame, including **during a transition**, when the stack
does not — its own animations should not freeze mid-fade.

`pause_below` does not reach a layer in either direction: a layer neither
pauses the stack nor is paused by it. Freezing the HUD behind a pause menu is
explicit, because a HUD that keeps animating while paused is just as often what
a game wants:

```python
manager.pause_layer("hud")      # stops updates; it still renders
manager.resume_layer("hud")
```

A paused layer still draws. Pausing stops its updates, not its pixels.

### What a layer may not be

One scene cannot be in the stack *and* be a layer — each would enter and exit
it independently — so `add_layer()`, `switch_to()` and `push_scene()` all raise
rather than allowing it.

Removal goes through the same teardown as any other scene exit: `on_exit()`,
`on_teardown()` callbacks, owner-scoped subscriptions, coroutines, systems and
the DI scope.

## Transitions

```python
from pyguara.scene.transitions import FadeTransition

manager.switch_to("menu", FadeTransition())
```

A transition defers the lifecycle hooks so the outgoing scene is still alive
to be rendered while it fades: the outgoing scene exits when it is fully
hidden, and the incoming one enters when it becomes visible.

| In `pyguara.scene.transitions` | What it draws |
| --- | --- |
| `FadeTransition()` | Through a colour and back |
| `SlideTransition(direction="left")` | A panel that slides: `left`, `right`, `up` or `down` |
| `WipeTransition(direction="left_to_right")` | A straight edge: also `right_to_left`, `top_to_bottom` and `bottom_to_top` |
| `CircularWipeTransition()` | A circle that closes and opens |

Each takes a `TransitionConfig` with its `duration` in seconds, its `easing`
(an `EasingFunction`) and its `color`:

```python
from pyguara.common.types import Color
from pyguara.scene.transitions import CircularWipeTransition, TransitionConfig

config = TransitionConfig(duration=0.8, color=Color(20, 12, 8))
manager.switch_to("menu", CircularWipeTransition(config))
```

For one of your own, subclass `Transition` and write `render()`, which draws
over the finished frame. `get_eased_progress()` says how far along it is.

!!! warning "One at a time"
    A `switch_to()`, `push_scene()` or `pop_scene()` requested while a
    transition is running is **ignored and logged**.

    Check `manager.is_transitioning()` before changing the stack, or drive
    changes from a transition's completion.

While a transition runs, `update()` and `fixed_update()` are skipped entirely —
the world is frozen for its duration. Persistent layers are the exception;
see above.

## The frame

`SceneManager.fixed_update()` runs at the fixed rate and, per active scene:

1. remembers where every `Transform` with `interpolate=True` is and how it is
   turned, **before** any system moves it. `PhysicsSystem` sets the flag on
   every body that can move, and leaves static ones alone;
2. ticks that scene's `SystemManager`;
3. calls the scene's own `fixed_update()`;
4. flushes its `EntityManager`, the frame boundary the ECS lifecycle defers
   index cleanup to.

Active scenes run bottom-to-top, so an overlay sees the state its base already
produced this tick.

`SceneManager.update()` runs once a frame and, per active scene, calls
`variable_update()` on the systems that have one, then the scene's `update()`,
then moves its camera, which so follows what both have just done.

`render()` draws the whole stack bottom-to-top and sets `render_alpha` on each
scene first, so `Transform.interpolate` entities are drawn between fixed steps
rather than snapping at the physics rate.

## Systems

A scene's `SystemManager` holds its systems and updates them in **ascending**
priority order — a lower number runs earlier.

```python
class Level(Scene):
    def on_enter(self) -> None:
        self.system_manager.register(CombatSystem(self.entity_manager), priority=500)
```

`resolve_dependencies()` registers the six engine systems in the 100–399 band
and calls `initialize()`. Game systems should use **500 or above** to stay
clear of it. `pyguara.systems.phases.Phase` names the points in between:

| Phase | Priority | What runs there |
| --- | --- | --- |
| `INPUT` | 100 | Turning device state into intent |
| `AI` | 200 | The engine's AI, and yours |
| `LOGIC` | 500 | The game's own systems |
| `PHYSICS` | 900 | `use_physics()`; triggers at 890 and joints at 895 |
| `POST` | 1000 | What reacts to where physics left things |
| `PRESENTATION` | 1100 | `use_lighting()`, and what only drives the picture |

Registering after `initialize()` is fine: a late system is initialised as it is
registered. That matters because `resolve_dependencies()` runs *before*
`on_enter()`, so anything a game registers in `on_enter()` is by definition
late.

!!! note "Priority runs the other way from events"
    `SystemManager` runs **lower** priority first; `EventDispatcher` runs
    **higher** priority first. Systems are a pipeline — input, then physics,
    then rendering — where ascending reads as a sequence. Event handlers
    compete for one event, where "most important first" is the natural
    reading.

### Retrieving systems

```python
combat = self.system_manager.get_system(CombatSystem)
```

Lookup is keyed by type. Several systems may share a key — they all update —
but `get_system()` and `unregister()` then reach only the most recently
registered, and that is logged. Pass a distinct `system_type=` to keep them
individually addressable:

```python
self.system_manager.register(spawner_a, system_type=EnemySpawnerA)
self.system_manager.register(spawner_b, system_type=EnemySpawnerB)
```

`set_system_enabled(CombatSystem, False)` stops one from ticking without
removing it: it keeps its state and its place, and is not cleaned up. It
returns False when no system is registered under that key.

Systems are cleaned up when the scene exits, via `SceneManager`, so a system
implementing `cleanup()` gets it called exactly once.

## Shutdown

`cleanup()` exits every live scene exactly once, LIFO — persistent layers
first (they draw on top), then the current scene, then the stack top-down —
including a scene a transition has started entering but not yet made current,
so an application shutting down mid-fade does not leave one holding its world.
A scene the transition has not entered yet is not exited, and the transition
itself is dropped.

An exit always runs to its end. If `on_exit()`, a teardown callback or a
system's `cleanup()` raises, that is logged and the rest still happens.

`Application.shutdown()` calls it for you.

## Rules of thumb

1. `push_scene()` when you intend to come back; `switch_to()` when you do not.
2. Nothing in the *stack* survives `switch_to()` — do not stash state on a
   stacked scene across one. What must survive is a persistent layer.
3. Check `is_transitioning()` before changing the stack.
4. Deterministic work in `fixed_update()`, visual work in `update()`.
5. Override `on_pause`/`on_resume` for music and timers; the system manager is
   already gated for you.
6. A run-wide HUD, minimap or status overlay is a layer, not something to
   re-push after every switch.
