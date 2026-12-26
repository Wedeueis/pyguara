# Zero to Hero

This guide walks through the seven tutorials in `examples/`, in order. Each is a
small program to run, read and change. By the end you will have seen how a game
starts, how it is put together from entities, components and systems, and how it
shows pictures, reads input, simulates physics, loads a level and draws a menu.

The guide assumes a checkout of the repository:

```bash
git clone https://github.com/Wedeueis/pyguara.git
cd pyguara
uv sync --all-extras
```

To start a game of your own instead, `pip install pyguara` and
`pyguara new my-game`; see [Project Structure](PROJECT_STRUCTURE.md).

| Part | Tutorial | What it shows |
| --- | --- | --- |
| 1 | `examples/boot_process` | What starts when a game does |
| 2 | `examples/ecs_mental_model` | Entities, components and systems |
| 3 | `examples/asset_pipeline` | Loading a picture and showing it |
| 4 | `examples/input_events` | Keys, actions and events |
| 5 | `examples/physics_integration` | Bodies that fall, collide and roll |
| 6 | `examples/tilemap_authoring` | A level drawn in Tiled |
| 7 | `examples/ui_scene_graph` | A menu, and going from scene to scene |
| 8 | | Packaging the game with `pyguara build` |

Code blocks that name a file are quoted from it, with `...` where lines are left
out.

---

## Part 1: How a game starts

```bash
uv run python examples/boot_process/main.py
```

A blue window. A game starts in the same few steps, whatever its size:

```python
# examples/boot_process/main.py
# 2. Bootstrap the Dependency Injection Container
# This is where we wire up all our systems
container = configure_game_container()
...
# 3. Resolve the Application instance
app = container.get(Application)

# 4. Create Initial Scene
# Note: Scene constructor needs EventDispatcher
event_dispatcher = container.get(EventDispatcher)
start_scene = BootScene(event_dispatcher)
    ...
    app.run(starting_scene=start_scene)
```

- **The container** holds the engine's services: the window, the renderers, the
  input, the audio. Whatever needs one asks for it by its type.
- **The application** runs the loop until the window closes.
- **The scene** is your game: one self-contained slice of it, such as a level or a
  menu.

```python
# examples/boot_process/scenes.py
class BootScene(Scene):
    """A simple scene that does nothing but clear the screen."""
    ...
    def on_enter(self) -> None:
        """Report that the scene started."""
        print("BootScene entered!")
    ...
    def update(self, dt: float) -> None:
        ...
        self.frame_count += 1
    ...
    def render(self, world_renderer: IRenderer, ui_renderer: UIRenderer) -> None:
        ...
        world_renderer.clear(Color(0, 0, 100))
```

`on_enter()` runs once, when the scene starts. `update()` runs once a frame. A scene
overrides only what it uses.

### What the container holds

This tutorial, and only this one, builds its container by hand, on the software
renderer, which needs the `pygame` extra:

```python
# examples/boot_process/bootstrap.py
container = DIContainer()
container.register_instance(DIContainer, container)
...
event_dispatcher = EventDispatcher()
container.register_instance(EventDispatcher, event_dispatcher)
...
window_backend = PygameWindow()
window = Window(win_config, window_backend)
window.create()
container.register_instance(Window, window)
...
renderer = PygameBackend(window.native_handle)
container.register_instance(IRenderer, renderer)
...
container.register_singleton(SceneManager, SceneManager)
container.register_singleton(ResourceManager, ResourceManager)
```

`IRenderer` is a protocol, not a class: whatever fits it can be registered under it,
and no scene knows which one it draws with. That is how the same game runs on the GPU
and in software.

A game calls `create_container()`, which does all of this, reads `config/game_config.json` and
picks the GPU renderer. The other tutorials do that. Shorter still:

```python
import pyguara

pyguara.run(BootScene)
```

More: [Application & Lifecycle](../core/application.md),
[Dependency Injection](../core/dependency-injection.md), [Scenes](../core/scenes.md).

---

## Part 2: Entities, components and systems

```bash
uv run python examples/ecs_mental_model/main.py
```

A red square that crosses the screen. There is no `Square` class with a `move()`
method. Instead:

- An **entity** is a thing in the game. By itself it is only an id.
- A **component** is data about it, with no methods.
- A **system** is the logic. It asks for the entities that have certain components,
  and changes them.

So a new kind of thing is a new mix of components, and a new rule is a new system,
and neither edits the other.

### Components

```python
# examples/ecs_mental_model/components.py
@dataclass(slots=True)
class Transform(BaseComponent):
    """Where the middle of an entity is, in world space."""

    position: Vector2
...
@dataclass(slots=True)
class Sprite(BaseComponent):
    """What an entity looks like: a coloured rectangle, for now."""

    color: Color
    size: Vector2
```

This tutorial defines its own `Transform` and `Sprite`, so nothing is hidden. A game
uses the engine's, as part 3 does, and writes only the components that are its own.

### A system

```python
# examples/ecs_mental_model/systems.py
class MovementSystem:
    """Moves every entity diagonally, and wraps it round the screen."""
        ...
        self._entities = entity_manager
    ...
    def update(self, dt: float) -> None:
        ...
        for entity in self._entities.get_entities_with(Transform):
            transform = entity.get_component(Transform)

            x = transform.position.x + SPEED * dt
            y = transform.position.y + SPEED * dt
            transform.position = Vector2(x % 800, y % 600)
```

`get_entities_with()` is an index lookup, not a search through every entity.

### The scene puts them together

```python
# examples/ecs_mental_model/scenes.py
self.system_manager.register(MovementSystem(self.entity_manager), Phase.LOGIC)
...
hero = self.entity_manager.create_entity("hero")
hero.add_component(Transform(position=Vector2(100, 100)))
hero.add_component(Sprite(color=Color(255, 0, 0), size=Vector2(50, 50)))
```

A registered system is updated at every fixed step, 60 times a second, whatever the
display does. Nothing in the scene calls it.

More: [Entity Component System](../core/ecs.md).

---

## Part 3: Pictures

```bash
uv run python examples/asset_pipeline/main.py
```

The same movement, with a picture and the engine's own components:

```python
# examples/asset_pipeline/scenes.py
texture = self.load("hero.png", Texture)
...
hero = self.entity_manager.create_entity("hero")
hero.add_component(Transform(position=Vector2(100, 100), scale=Vector2(10, 10)))
hero.add_component(Sprite(texture=texture))
...
self.system_manager.register(MovementSystem(self.entity_manager), Phase.LOGIC)
```

Every entity with a `Transform` and a `Sprite` is drawn by `Scene.render()`, centred on
its position. Nothing has to be called.

- **`self.load()`** gives the scene an asset, and lets go of it when the scene ends. The
  same file loaded twice is one texture.
- **The file's name is enough** because `bootstrap.py` indexes the folder. Without that,
  give its path.
- **`hero.png.meta`**, beside the picture, holds import settings. `"filter": "nearest"`
  keeps pixel art sharp when it is enlarged.

```python
# examples/asset_pipeline/systems.py
position = transform.position + Vector2(SPEED, SPEED) * dt
if position.x <= 800 and position.y <= 600:
    transform.position = position
else:
    # A jump, not a movement. With `interpolate` on, a plain
    # assignment would be drawn as a streak across the screen.
    teleport(transform, Vector2(position.x % 800, position.y % 600))
```

`teleport()` is for a jump from one place to another. The engine can draw a moving thing
between two steps, to keep it smooth, and a jump must not be smoothed.

More: [Resources](../systems/resources.md), [Rendering](../graphics/rendering.md),
[Animation](../systems/animation.md).

---

## Part 4: Input and events

```bash
uv run python examples/input_events/main.py
```

WASD moves the square, and Space makes it dash. A game names what the player can do,
and binds keys to the names:

```python
# examples/input_events/scenes.py
for action in ("move_up", "move_down", "move_left", "move_right"):
    input_manager.register_action(action, ActionType.HOLD)
input_manager.register_action("dash", ActionType.PRESS)
...
input_manager.bind_input(InputDevice.KEYBOARD, W, "move_up")
input_manager.bind_input(InputDevice.KEYBOARD, S, "move_down")
input_manager.bind_input(InputDevice.KEYBOARD, A, "move_left")
input_manager.bind_input(InputDevice.KEYBOARD, D, "move_right")
input_manager.bind_input(InputDevice.KEYBOARD, SPACE, "dash")
```

`HOLD` reports a key going down and coming up. `PRESS` reports it once.

The rest of the game hears about actions, never about keys. `InputBridgeSystem` turns
them into the game's own terms, in two different ways:

```python
# examples/input_events/systems.py
self._dispatcher.subscribe(OnActionEvent, self.on_action)
...
pressed = event.value > 0.5

if event.action_name in _DIRECTIONS:
    if pressed:
        self._held.add(event.action_name)
    else:
        self._held.discard(event.action_name)
    self._write_direction()
    return
...
if event.action_name == "dash" and pressed:
    ...
    self._dispatcher.dispatch(DashEvent(self._player_id, distance=80.0))
```

- A **held** direction becomes **state** on a component. "Is left held?" is a question
  about now.
- A **pressed** dash becomes an **event**. It happened once, and whoever cares should
  hear of it once.

`PlayerSystem` knows only the `Movement` component and the `DashEvent`:

```python
# examples/input_events/systems.py
dispatcher.subscribe(DashEvent, self.on_dash)
...
for entity in self._em.get_entities_with(Transform, Movement):
    transform = entity.get_component(Transform)
    movement = entity.get_component(Movement)
    ...
    step = movement.direction * (movement.speed * dt)
    transform.position = self._clamped(transform.position + step)
```

So the same system works with a gamepad, a replay or an AI. For a gamepad, bind its
buttons to the same actions.

More: [Input](../systems/input.md), [Event System](../core/events.md).

---

## Part 5: Physics

```bash
uv run python examples/physics_integration/main.py
```

Crates and a ball come down a ramp. A scene asks for physics, and a body is three
components:

```python
# examples/physics_integration/scenes.py
self.use_physics()
...
texture = self.load(str(ASSETS / f"{picture}.png"))
entity = self.entity_manager.create_entity()
entity.add_component(Transform(position=position, rotation=rotation))
entity.add_component(RigidBody(body_type=body_type))
entity.add_component(
    Collider(
        shape_type=ShapeType.CIRCLE if len(dimensions) == 1 else ShapeType.BOX,
        dimensions=dimensions,
        material=PhysicsMaterial(friction=0.6, restitution=0.1),
    )
)
entity.add_component(Sprite(texture=texture))
```

- `BodyType.DYNAMIC` falls and is pushed, `STATIC` never moves, and `KINEMATIC` moves
  only as it is told.
- `Collider.box(width, height)` and `Collider.circle(radius)` are shorter ways to write
  the usual shapes.
- Gravity is a setting, in pixels per second squared, and 0 by default. This tutorial
  sets it in `bootstrap.py`. `self.use_physics(gravity=Vector2(0, 900))` does the same for
  one scene.

After each step the body's place and turn are written to the `Transform`, so the sprite
follows.

> For a **player or an enemy**, use a `CharacterMover` rather than a dynamic body. It
> moves exactly as told and knows about floors and walls. See
> [Character Movement](../physics/character-movement.md).

More: [Simulation](../physics/simulation.md), [Spatial Queries](../physics/queries.md).

---

## Part 6: A level from an editor

```bash
uv run python examples/tilemap_authoring/main.py
```

The cave is `assets/cerrado_cave.tmx`, drawn in [Tiled](https://www.mapeditor.org). Three
lines show it and make it solid:

```python
# examples/tilemap_authoring/scenes.py
tilemap = self.load(str(MAP_PATH), Tilemap)
...
level = self.entity_manager.create_entity("level")
level.add_component(TilemapView(tilemap))
level.add_component(TileCollision(layers=(TERRAIN_LAYER,)))
```

Which tiles are walls is decided in Tiled, by a `solid` property. The game reads the
others it cares about by name: `spawn` is where the player starts, and `damage` hurts.
Edit the map, save it, and run again: the code does not change.

More: [Tilemaps](../graphics/tilemaps.md).

---

## Part 7: A menu, and scenes

```bash
uv run python examples/ui_scene_graph/main.py
```

A menu is made of widgets, given to the `UIManager`:

```python
# examples/ui_scene_graph/scenes.py
menu = BoxContainer(
    position=Vector2(300, 200), size=Vector2(200, 200), spacing=10
)

start = Button("START GAME", position=Vector2(0, 0))
start.on_click = self.on_start_click
menu.add_child(start)
...
self.ui_manager.add_element(menu)
```

A `BoxContainer` places its children one under the other. The arrow keys, Tab and Enter
work without another line.

`on_click` is any function that takes the widget. This one goes to another scene, by its
name:

```python
# examples/ui_scene_graph/scenes.py
self.scene_manager.register(self._game)
...
self.scene_manager.switch_to("GameScene")
```

`switch_to()` ends the scene it leaves. A pause menu uses `push_scene()` instead, which
keeps the game underneath, and `pop_scene()` to return to it. The widgets belong to all
scenes, so each takes its own away:

```python
# examples/ui_scene_graph/scenes.py
def on_exit(self) -> None:
    """Take this scene's widgets away: the manager is shared by all scenes."""
    self.ui_manager.clear()
```

To place a widget by the screen rather than by pixels, give it constraints:

```python
panel.constraints = LayoutConstraints(
    anchor=UIAnchor.CENTER, width_percent=0.5, height_percent=0.6
)
```

More: [UI Builder](../systems/ui-builder.md), [the UI system](../graphics/rendering.md#ui-system),
[UI Design System](../systems/ui-design-system.md).

---

## Part 8: Packaging the game

`pyguara build` makes a folder that runs on a machine without Python, using PyInstaller,
which is in the `dev` extra:

```bash
uv run pyguara build examples/guara_falcao/main.py --name guara_falcao
```

Build on the system you ship for: a Windows build is made on Windows.

| Option | What it does |
| --- | --- |
| `-o`, `--output` | Where to put it. `dist/` by default |
| `-n`, `--name` | The program's name |
| `--onefile` | One file, which is slower to start; `--splash` shows a picture meanwhile |
| `--icon` | The program's icon |
| `-a`, `--assets` | A folder of assets to include, as often as needed |
| `--check-assets` | Stop if an asset the game reads would be left out |
| `--dry-run` | Show what would be done |

`uv run pyguara build --help` has the rest, and
[Command-Line Tools](../systems/cli.md) covers `pyguara dist`, which makes the folder a
store takes.

---

## Where next

- `examples/lantern` is the smallest whole game: a map, a character, light and shadows,
  coins and a label, in one scene file.
- The other games in `examples/` each show a part of the engine at full size;
  [their index](https://github.com/Wedeueis/pyguara/blob/main/examples/README.md) says
  which.
- [Project Structure](PROJECT_STRUCTURE.md) is how to lay out a game of your own.
