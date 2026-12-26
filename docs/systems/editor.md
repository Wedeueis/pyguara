# Developer Tools

Two surfaces help while a game is being made. This page covers both:

- **The overlay** (`pyguara.tools`) reports on a running game: frame time,
  events, collision shapes. It draws through the engine's own `UIRenderer`, so it
  works on every backend.
- **The editor layer** (`pyguara.studio`) draws Dear ImGui panels over the game.
  It needs the wgpu backend and the `studio` extra.

To change a scene and keep the result, use [PyGuara Studio](studio.md), which is
built on the second.

## Enabling the overlay

`SandboxApplication` wires the overlay in automatically:

```python
from pyguara.application.bootstrap import create_sandbox_application

app = create_sandbox_application()
app.run(MyScene())
```

Press **F12** to toggle the whole overlay, then a function key per tool.

| Key | Tool | Purpose |
| --- | --- | --- |
| F1 | `PerformanceMonitor` | FPS, frame timing, counts |
| F3 | `EventMonitor` | Rolling log of recent engine events |
| F4 | `PhysicsDebugger` | Collision shape wireframes |
| F8 | `ShortcutsPanel` | This table, in-game (read live from the `ToolManager`) |

The other function keys are free. The collision shapes are drawn through the
scene's camera, where the bodies are. The sandbox also reloads
[assets as they are saved](dev.md).

The overlay reports and does not edit. On the Pygame backend it is the only
surface there is, since the editor layer needs a GPU device.

## Writing a custom tool

Subclass `Tool` and register it. Draw with the `UIRenderer` primitives
(`draw_rect`, `draw_line`, `draw_circle`, `draw_polygon`, `draw_text`,
`draw_texture`) -- never a GUI library.

```python
from pyguara.tools.base import Tool
from pyguara.graphics.protocols import UIRenderer
from pyguara.common.types import Color, Rect, Vector2


class SpawnCounter(Tool):
    def __init__(self, container):
        super().__init__("spawn_counter", container)
        self._rect = Rect(20, 20, 200, 40)

    def update(self, dt: float) -> None:
        pass

    def render(self, renderer: UIRenderer) -> None:
        count = sum(1 for _ in self._entity_manager.get_all_entities())
        renderer.draw_rect(self._rect, Color(0, 0, 0, 200), 0)
        renderer.draw_text(
            f"Entities: {count}",
            Vector2(self._rect.x + 8, self._rect.y + 10),
            Color(255, 255, 255),
            16,
        )
```

```python
from pyguara.input import keys
from pyguara.tools import ToolManager

app = create_sandbox_application()
app.container.get(ToolManager).register_tool(SpawnCounter(app.container), keys.F10)
```

Registering a name that is already taken **replaces** the old tool (its
render-order slot and shortcut are dropped first). `ToolManager.unregister_tool(name)`
removes a tool and calls its `Tool.on_removed()` hook -- override that to
undo anything `__init__` acquired, such as an `EventDispatcher` subscription
(`EventMonitor` does). `SandboxApplication.shutdown()` clears every tool this
way before the engine tears down.

`Tool._entity_manager` resolves the active scene's `EntityManager` on every
access. **Before the first scene starts there is no world**, so it returns an
empty manager that no scene will ever see: fine to read, pointless to write.
Return `True` from `process_event` to stop an event reaching the game.

## The ImGui editor layer

A second dev surface, `pyguara.studio`: Dear ImGui panels drawn as a render
pass over the finished frame. It needs the **wgpu** backend and is **opt-in**.

```python
from pyguara.application.bootstrap import create_application
from pyguara.studio import attach_editor

app = create_application()
attach_editor(app.container)
app.run(MyScene())
```

`attach_editor` gives you the layer and nothing else: a context, the input
routing, the render pass, and a Hierarchy and an Inspector over live engine
state. [PyGuara Studio](studio.md) is this plus a session -- an operation
registry, a command stack, an audit journal and the rest of the panels --
and `attach_studio` calls `attach_editor` to get it. Ask for the layer when
you want to look at the world, and for Studio when you want to change it
and keep a record.

`attach_editor` returns the `EditorLayer`, and registers it in the container
so game code can reach it. It returns `None` -- logging why -- when the
editor cannot run: ImGui is not installed, or the backend has no GPU render
graph. It does not half-install.

It works with both `create_application()` and `create_sandbox_application()`.

### Why wgpu-only

The editor rasterises ImGui's draw data through the native wgpu frame the
`RenderGraph`'s device owns, as one `mesh` step per frame. The Pygame backend
has none: its `PygameRenderGraph` is a stub with no device, and the window it
opens is a software surface. On that backend `attach_editor` declines and the
`pyguara.tools` overlay above stays the dev surface.

ImGui is optional. `pyguara.studio.availability.IMGUI_AVAILABLE` says whether it
imported. The agent transport, `pyguara studio ops`, runs without it: nothing it
loads imports ImGui.

### Panels

| Panel | Shows |
| --- | --- |
| `HierarchyPanel` | The entity tree, over the ECS parent/child relation; click to select |
| `InspectorPanel` | The selected entity's components, with editable fields |

Both read `PanelContext`, which carries the active scene's `EntityManager`
(or `None` when no scene is active yet) and the shared `Selection`. The
inspector edits `bool`, `int`, `float`, `str`, enum, `Vector2` and `Color` fields
and draws anything else read-only. A `frozen=True` component is drawn
read-only rather than assigned to, and every accepted edit ends with
`EntityManager.notify_component_changed()` so anything mirroring the
component -- physics bodies, render batches, the spatial index -- is told.

**Where an accepted edit goes depends on who attached the panel.** Under
`attach_editor` it is the direct write above, with no undo. Under
`attach_studio` every accepted field becomes the same `set_field` operation an
agent calls, so it lands on the same undo stack, in the same journal, and under
the same approval mode.

### Custom panels

```python
from pyguara.studio.panels.base import EditorPanel, PanelContext


class EntityCount(EditorPanel):
    def __init__(self) -> None:
        super().__init__("Entity Count")

    def draw(self, context: PanelContext) -> None:
        from imgui_bundle import imgui

        imgui.begin(self.title)
        if context.entity_manager is None:
            imgui.text_disabled("No active scene.")
        else:
            total = sum(1 for _ in context.entity_manager.get_all_entities())
            imgui.text(f"Entities: {total}")
        imgui.end()
```

```python
layer = attach_editor(app.container, panels=[EntityCount()])
```

`draw()` runs between `new_frame()` and `render()`, and only while the panel
is visible. Pair every `begin()` with an `end()` unconditionally -- Dear
ImGui owes an `End` even for a collapsed window.

### Input

`EditorLayer.process_event()` takes the engine's own events and returns `True`
when ImGui is using that kind of input, so it does not reach the game. Scroll and
typing arrive as `MouseWheelEvent` and `TextInputEvent`.
