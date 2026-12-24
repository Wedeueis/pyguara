# Zero to Hero: Making your First PyGuara Game

Welcome to the **Zero to Hero** tutorial series for the **PyGuara Game Engine**! This guide takes you step-by-step through the structure and concepts of PyGuara using the tutorial modules under the `examples/` folder of the repository.

By the end of this guide, you will understand how the engine boots up, how to design code around the Entity-Component-System (ECS) mindset, how to hook up input maps and handle events, how to integrate physical simulation via Rapier, how to construct constraint-based UI scene graphs, and finally, how to compile and distribute your game as a standalone binary.

---

## 🗺️ Tutorial Roadmap

The tutorial is structured into six parts:
1. **The Boot Sequence** (`examples/boot_process`): Initializing the engine, Dependency Injection, and starting your first Scene.
2. **The ECS Mindset** (`examples/ecs_mental_model`): Composing game objects using pure data components and executing logic with Systems.
3. **Input Mapping & Events** (`examples/input_events`): Binding keyboard controls to logical actions and using the event queue for decoupled communication.
4. **Physical Simulation** (`examples/physics_integration`): Adding rigid bodies, colliders, and collision listeners.
5. **UI & Scene graphs** (`examples/ui_scene_graph`): Organizing menu layouts, panels, and responsive widgets.
6. **Standalone Compilation**: Building and packaging the final game executable using `pyguara build`.

`examples/` has seven tutorial modules. The two this guide does not walk
through are `examples/asset_pipeline` (loading sprites with `.meta` files
through `ResourceManager`) and `examples/tilemap_authoring` (building a level
from a Tiled map). Each is short enough to read directly, and
[examples/README.md](https://github.com/Wedeueis/pyguara/blob/main/examples/README.md)
describes both.

---

## 🛠️ Part 1: The Boot Sequence (`examples/boot_process`)

Before we can render characters or handle physics, we must initialize the engine. In PyGuara, this is done using **Dependency Injection (DI)** and a **bootstrap configuration** file.

The entry point of any PyGuara game performs the following core steps:
1. Configures logging.
2. Bootstraps the DI container.
3. Retrieves the global `Application` instance from the container.
4. Initializes the starting `Scene`.
5. Runs the game loop.

### The Entry Point (`main.py`)
```python
import logging
from pyguara.application.application import Application
from pyguara.events.dispatcher import EventDispatcher
from examples.boot_process.bootstrap import configure_game_container
from examples.boot_process.scenes import BootScene

def main():
    # 1. Configure logging
    logging.basicConfig(level=logging.INFO)

    # 2. Bootstrap Dependency Injection
    container = configure_game_container()

    # 3. Resolve the Application
    app = container.get(Application)

    # 4. Create the starting scene
    event_dispatcher = container.get(EventDispatcher)
    start_scene = BootScene(event_dispatcher)

    # 5. Run the Game Loop
    app.run(starting_scene=start_scene)

if __name__ == "__main__":
    main()
```

### The Bootstrap Wiring (`bootstrap.py`)
Inside `bootstrap.py`, we instantiate the central `DIContainer` and register our managers, window backends, and renderers. Because PyGuara is completely decoupled, we can register any concrete implementation that conforms to our protocols (e.g., `IRenderer` or `UIRenderer`):

```python
from pyguara.di.container import DIContainer
from pyguara.events.dispatcher import EventDispatcher
from pyguara.config.manager import ConfigManager
from pyguara.graphics.window import Window, WindowConfig
from pyguara.graphics.backends.pygame.pygame_window import PygameWindow
from pyguara.graphics.backends.pygame.pygame_renderer import PygameBackend
from pyguara.graphics.backends.pygame.ui_renderer import PygameUIRenderer
from pyguara.graphics.protocols import IRenderer, UIRenderer
from pyguara.input.manager import InputManager
from pyguara.scene.manager import SceneManager
from pyguara.resources.manager import ResourceManager
from pyguara.ui.manager import UIManager
from pyguara.systems.manager import SystemManager
from pyguara.scripting.coroutines import CoroutineManager
from pyguara.application.application import Application

def configure_game_container() -> DIContainer:
    container = DIContainer()
    container.register_instance(DIContainer, container)

    # Event System (The Backbone)
    event_dispatcher = EventDispatcher()
    container.register_instance(EventDispatcher, event_dispatcher)

    # Central Config
    config_manager = ConfigManager(event_dispatcher)
    config_manager.load()
    container.register_instance(ConfigManager, config_manager)

    # Window & Graphics Configuration
    win_config = WindowConfig(title="Module 1: Boot Process", screen_width=800, screen_height=600)
    window_backend = PygameWindow()
    window = Window(win_config, window_backend)
    window.create()
    container.register_instance(Window, window)

    # Renderer implementations conform to IRenderer & UIRenderer protocols
    renderer = PygameBackend(window.native_handle)
    container.register_instance(IRenderer, renderer)

    ui_renderer = PygameUIRenderer(window.native_handle)
    container.register_instance(UIRenderer, ui_renderer)

    # Core Systems registered as Singletons
    container.register_singleton(InputManager, InputManager)
    container.register_singleton(SceneManager, SceneManager)
    container.register_singleton(ResourceManager, ResourceManager)
    container.register_singleton(UIManager, UIManager)
    container.register_singleton(SystemManager, SystemManager)
    container.register_singleton(CoroutineManager, CoroutineManager)
    container.register_singleton(Application, Application)

    return container
```

> **This module wires the engine by hand, on the software renderer, to show
> what the container holds.** It is not how a game starts. A real game calls
> `create_application()`, or `create_container()` when it needs to add its
> own services first: both read `config/game_config.json` and build the
> configured backend, which is **wgpu** by default. The capstone demos'
> `bootstrap.py` files (for example `examples/guara_falcao/bootstrap.py`) show
> that form, and [Project Structure](PROJECT_STRUCTURE.md) has the template.
>
> ```python
> from pyguara.application import create_application
> from pyguara.events.dispatcher import EventDispatcher
>
> app = create_application()
> app.run(BootScene(app.container.get(EventDispatcher)))
> ```

---

## 🧩 Part 2: The ECS Mindset (`examples/ecs_mental_model`)

Instead of writing classic Object-Oriented inheritance trees (like a `Player` class that inherits from `PhysicsObject` which inherits from `GameObject`), PyGuara leverages a strict **Entity-Component-System (ECS)** composition architecture.

- **Entity**: A lightweight ID container (simply an identification number).
- **Component**: Pure data container with no logic whatsoever.
- **System**: Pure logic execution. Systems query entities containing specific components and manipulate their data.

### 1. Defining Components (`components.py`)
```python
from dataclasses import dataclass
from pyguara.ecs.component import Component
from pyguara.common.types import Vector2, Color

@dataclass
class Transform(Component):
    position: Vector2

@dataclass
class Sprite(Component):
    color: Color
    size: Vector2
```

> This module defines its own tiny `Transform` and `Sprite` so nothing is
> hidden. In a game, use the engine's (`pyguara.common.components.Transform`,
> `pyguara.graphics.components.Sprite`), and write your own components as
> `@dataclass(slots=True)` classes that inherit from `BaseComponent`, which
> rejects a component that declares a method.

### 2. Creating a System (`systems.py`)
To process movement logic, we create a `MovementSystem`. In its constructor, we register our query to enable high-performance $O(1)$ query caching:

```python
from pyguara.ecs.manager import EntityManager
from pyguara.common.types import Vector2
from examples.ecs_mental_model.components import Transform

class MovementSystem:
    def __init__(self, entity_manager: EntityManager):
        self._em = entity_manager
        # Speed up lookups from O(N) to O(1) by caching this query
        self._em.register_cached_query(Transform)

    def update(self, dt: float) -> None:
        # Loop through entities possessing the Transform component
        for entity in self._em.get_entities_with_cached(Transform):
            transform = entity.get_component(Transform)

            # Update coordinate state (diagonal movement at 100 px/sec)
            speed = 100.0
            new_x = transform.position.x + speed * dt
            new_y = transform.position.y + speed * dt

            # Wrap around boundaries
            if new_x > 800: new_x = 0
            if new_y > 600: new_y = 0

            transform.position = Vector2(new_x, new_y)
```

### 3. Assembling the Scene (`scenes.py`)
In the scene's `on_enter` method, we register the system, spawn an entity, and attach components to it:

```python
from pyguara.scene.base import Scene
from pyguara.common.types import Vector2, Color, Rect
from examples.ecs_mental_model.components import Transform, Sprite
from examples.ecs_mental_model.systems import MovementSystem

class ECSScene(Scene):
    def on_enter(self) -> None:
        self.movement_system = MovementSystem(self.entity_manager)

        # Spawn our visual entity
        hero = self.entity_manager.create_entity("hero")
        hero.add_component(Transform(position=Vector2(100, 100)))
        hero.add_component(Sprite(color=Color(255, 0, 0), size=Vector2(50, 50)))

    def update(self, dt: float) -> None:
        self.movement_system.update(dt)

    def render(self, world_renderer: IRenderer, ui_renderer: UIRenderer) -> None:
        world_renderer.clear(Color(30, 30, 30))

        # Custom immediate rendering loop (Usually handled by RenderSystem)
        for entity in self.entity_manager.get_entities_with(Transform, Sprite):
            transform = entity.get_component(Transform)
            sprite = entity.get_component(Sprite)

            rect = Rect(transform.position.x, transform.position.y, sprite.size.x, sprite.size.y)
            world_renderer.draw_rect(rect, sprite.color)
```

---

## 🎮 Part 3: Input Mapping & Events (`examples/input_events`)

PyGuara decouples player input from the engine loop using semantic action bindings and a pub/sub event dispatcher.

1. **InputManager**: Maps keyboard, mouse, or gamepad inputs (e.g. `SPACE`) to virtual actions (e.g. `"dash"`).
2. **EventDispatcher**: Broadcasts event payloads across systems. Systems can subscribe to actions without holding references to windows or input devices.

There is no physics in this part. The square moves because you are holding a
key, full stop — `Part 4` below is where a body first moves under forces, and
doing a rough version of it here would only teach the wrong answer one section
early.

### 1. Registering Action Bindings
Inside your scene's `on_enter`:
```python
from pyguara.input.manager import InputManager
from pyguara.input.types import InputDevice, ActionType
from pyguara.input.keys import SPACE, A, D, S, W

input_manager = self.container.get(InputManager)

# HOLD for the directions: true for as long as the key is down.
for action in ("move_up", "move_down", "move_left", "move_right"):
    input_manager.register_action(action, ActionType.HOLD)
# PRESS for the dash: it happens once, on the way down.
input_manager.register_action("dash", ActionType.PRESS)

input_manager.bind_input(InputDevice.KEYBOARD, W, "move_up")
input_manager.bind_input(InputDevice.KEYBOARD, S, "move_down")
input_manager.bind_input(InputDevice.KEYBOARD, A, "move_left")
input_manager.bind_input(InputDevice.KEYBOARD, D, "move_right")
input_manager.bind_input(InputDevice.KEYBOARD, SPACE, "dash")
```

### 2. Translating Inputs to Events (`systems.py`)
We create an `InputBridgeSystem` that intercepts input mappings and turns them
into game-specific results. Note that it does **two different things**, and the
difference matters:

* a *held* direction becomes **state** on a component — "am I still holding
  left" is a question about now, not about a moment;
* a *pressed* dash becomes an **event** — it happened once, and anything that
  cares should hear about it once.

Reaching for an event where state was wanted (or the reverse) is the commonest
way this wiring goes wrong.

```python
from pyguara.events.dispatcher import EventDispatcher
from pyguara.input.events import OnActionEvent
from examples.input_events.events import DashEvent

class InputBridgeSystem:
    def __init__(self, entity_manager, dispatcher: EventDispatcher, player_id: str):
        self._em = entity_manager
        self._dispatcher = dispatcher
        self._player_id = player_id
        self._held: set[str] = set()
        # Subscribe to standard engine action events
        self._dispatcher.subscribe(OnActionEvent, self.on_action)

    def on_action(self, event: OnActionEvent) -> None:
        pressed = event.value > 0.5

        if event.action_name in _DIRECTIONS:   # state
            if pressed:
                self._held.add(event.action_name)
            else:
                self._held.discard(event.action_name)
            self._write_direction()
            return

        if event.action_name == "dash" and pressed:   # event
            self._dispatcher.dispatch(DashEvent(self._player_id, distance=80.0))
```

### 3. Handling Gameplay Events in PlayerSystem
`PlayerSystem` knows nothing about keys or actions — only about the `Movement`
component and the gameplay event. That is what lets the same system be driven
by a gamepad, a replay or an AI without a line changing here:

```python
class PlayerSystem:
    def __init__(self, entity_manager: EntityManager, dispatcher: EventDispatcher):
        self._em = entity_manager
        dispatcher.subscribe(DashEvent, self.on_dash)

    def on_dash(self, event: DashEvent) -> None:
        """One instant hop the way the player is facing."""
        entity = self._em.get_entity(event.entity_id)
        if entity is None or not entity.has_component(Movement):
            return
        movement = entity.get_component(Movement)
        direction = movement.direction
        if direction.length == 0:
            direction = Vector2(1, 0)   # standing still: dash right
        transform = entity.get_component(Transform)
        transform.position = transform.position + direction * event.distance

    def update(self, dt: float) -> None:
        for entity in self._em.get_entities_with(Transform, Movement):
            transform = entity.get_component(Transform)
            movement = entity.get_component(Movement)
            # Position, straight from intent. Nothing is integrated here --
            # `dt` is only what makes a held key cover the same distance per
            # second on any machine.
            transform.position = transform.position + movement.direction * (
                movement.speed * dt
            )
```

`PlayerSystem` is registered with the scene's own `SystemManager`
(`self.system_manager.register(...)`), so it is ticked for you every fixed
step — the scene's `update()` has nothing to call by hand.

---

## 🏃 Part 4: Physical Simulation (`examples/physics_integration`)

For advanced simulation, PyGuara runs the **Rapier** rigid body engine, in its native extension. Rather than calculating gravity manually, physical objects register `RigidBody` and `Collider` components. The `PhysicsSystem` automatically simulates rigid body calculations and mirrors the resulting coordinates back onto `Transform` components.

> For a **player or NPC**, use `CharacterBody` with `CharacterMover` instead of
> a dynamic `RigidBody` — it gives crisp, non-bouncy movement with ground and
> wall detection. See [`docs/physics/character-movement.md`](../physics/character-movement.md).
> The dynamic-body example below is for props and projectiles.

### 1. Attaching Physical Components
```python
from pyguara.physics.components import RigidBody, Collider
from pyguara.physics.types import BodyType, ShapeType

# Create a dynamic falling circle
ball = self.entity_manager.create_entity("ball")
ball.add_component(Transform(position=Vector2(400, 100)))
# RigidBody carries mass and body type; friction/restitution live on the
# Collider's PhysicsMaterial.
ball.add_component(RigidBody(body_type=BodyType.DYNAMIC, mass=1.0))
# Collider dimensions are [radius] for a circle, [width, height] for a box.
ball.add_component(Collider(shape_type=ShapeType.CIRCLE, dimensions=[20.0]))
```

### 2. Managing Static Ground Boundaries
Static physics boundaries prevent entities from falling into the void:
```python
ground = self.entity_manager.create_entity("ground")
ground.add_component(Transform(position=Vector2(400, 500)))
# Static body does not move under gravity or collisions
ground.add_component(RigidBody(body_type=BodyType.STATIC))
# Box collider bounds
ground.add_component(Collider(shape_type=ShapeType.BOX, dimensions=[800, 40]))
```

---

## 🖥️ Part 5: UI Scene Graphs & Layouts (`examples/ui_scene_graph`)

Creating buttons, health bars, and overlay dialogs requires a layout-agnostic framework to handle resolution adjustments automatically. PyGuara provides a constraint-based UI layout system.

### 1. Building responsive buttons and panels
You instantiate UI widgets, attach declarative `LayoutConstraints`, and add
the roots to the `UIManager`. The manager runs a layout pass over every root
before it draws (and again after a window resize), so a constrained element's
`position`/`size` are placeholders -- the constraints decide the final rect.

```python
from pyguara.common.types import Vector2
from pyguara.ui.manager import UIManager
from pyguara.ui.components import Panel, Button
from pyguara.ui.constraints import LayoutConstraints
from pyguara.ui.types import UIAnchor

# 1. Grab UIManager from DI Container
ui_manager = self.container.get(UIManager)

# 2. A panel covering the centre 50% x 60% of the screen.
#    position/size are placeholders; the constraint wins.
panel = Panel(Vector2(0, 0), Vector2(10, 10))
panel.constraints = LayoutConstraints(
    anchor=UIAnchor.CENTER,
    width_percent=0.5,
    height_percent=0.6,
)
ui_manager.add_element(panel)

# 3. A button centred inside the panel's content rect.
button = Button("Start Game", Vector2(0, 0))
button.constraints = LayoutConstraints(
    anchor=UIAnchor.CENTER,
    width_percent=0.3,
    height_percent=0.1,
)

def on_click(btn: Button):
    print("Transitioning to main level scene...")
    # Scene transition command (via SceneManager)

button.on_click = on_click
panel.add_child(button)
```

### 2. Rows, grids and scrolling lists
A `BoxContainer`, `GridContainer` or `ScrollContainer` places its own
children inside its `padding`. A child's `constraints` still give its size
and margin there; its `anchor` is ignored, since the container says where it
goes. `keep_aspect_ratio=True` keeps a picture's shape whatever sizes it.

### 3. Who gets a click
The front-most widget with a use for it: one that takes the focus, has an
`on_click`, or keeps the pointer from the game (`blocks_pointer`, as a panel
does). A label or a layout box lets it through to what is behind, and what is
scrolled out of view, hidden or disabled gets nothing.

A dialog goes on `UILayer.OVERLAY`. While that layer has something to focus
it is modal: nothing below it can be hovered, clicked or typed into.

> If you mutate something a layout depends on after the first frame -- a
> label's text, an element's `visible` flag -- call
> `ui_manager.invalidate_layout()` so the next render re-runs the pass.

---

## 📦 Part 6: Standalone Compilation (`pyguara build`)

Once your game is complete, you will want to share it with players without requiring them to install Python or Pip. PyGuara provides a packaging utility built directly into its Command Line Interface.

### How to Compile Your Game
The `pyguara build` command compiles your entry script, copies all associated assets (like images, sound clips, and configurations), resolves external dynamic libraries, and outputs a ready-to-run folder.

```bash
# Basic directory-based build
uv run pyguara build examples/guara_falcao/main.py --output dist/guara_falcao

# Compact single-executable build
uv run pyguara build examples/true_coral/main.py --onefile --output dist/true_coral
```

### Build Options Reference
- `-o`, `--output`: Specifies the destination directory for the package (default: `dist/`).
- `-n`, `--name`: Changes the final binary name (defaults to the entry script's filename).
- `--onefile`: Merges all resources and Python script libraries into a single file executable.
- `--windowed`: Suppresses the OS command shell terminal console on boot (default behavior).
- `--icon`: Bundles a custom application icon (e.g. `icon.ico` for Windows or `icon.icns` for macOS).
- `-a`, `--assets`: Explicitly specifies directories containing game assets (textures, music, shaders) to package with the executable.
- `--dry-run`: Prints the PyInstaller command that would run, without building.

See [Command-Line Tools](../systems/cli.md) for the full option list and for
`pyguara atlas`, the sprite-atlas packer.

Now you have all the knowledge required to bootstrap, design, script, and publish your own 2D games using the PyGuara game engine! Keep exploring the demos under the `examples/` folder to study advanced scripts, spatial audio routing, and the in-engine debug overlays.
