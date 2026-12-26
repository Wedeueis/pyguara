# PyGuara Studio

The companion authoring surface: a dockable editor over a running game,
and the same operations exposed to a coding agent.

Studio is **opt-in**. A shipped game never attaches it and pays nothing
for it. It needs the wgpu backend and the `studio` extra:
`pip install 'pyguara[studio]'`.

```python
from pyguara.application.bootstrap import create_application
from pyguara.studio import attach_studio

app = create_application()
attach_studio(app.container)
app.run(MyScene())
```

## Trying it

`tools/studio_demo.py` opens a demo with Studio attached. `--help` lists them:

```bash
uv run python tools/studio_demo.py                       # guara_falcao
uv run python tools/studio_demo.py tamandua_murundus
uv run python tools/studio_demo.py guara_falcao --mode ask
uv run python tools/studio_demo.py guara_falcao --borderless
```

On the Pygame backend `attach_studio` returns `None` and logs why: it draws
through the GPU device the render graph owns, and there is none. The
[overlay](editor.md) works there.

## The one idea

Every change to authored state becomes an `EditCommand` on a
`CommandStack`, whoever asked for it — a panel, the command palette, or an
agent.

```
  human UI      command palette      agent (MCP / JSON-lines)
      |                |                        |
      +----------------+------------------------+
                       |
                  ops registry
                       |
               EditCommand objects
                       |
               CommandStack --> Journal
                       |
                 EntityManager
```

That single seam is why undo/redo, a reviewable audit journal, diffable
agent edits and a deterministic edit-run-check loop are one mechanism
rather than four. See [ADR 0001](../adr/0001-one-mutation-seam-for-studio.md).

## Panels

| Panel | What it is for |
| --- | --- |
| **Viewport** | The rendered frame, with pan, zoom, a grid, selection, marquee and the transform gizmo over it |
| **Hierarchy** | The entity tree, with a filter and same-prefix grouping |
| **Inspector** | The selected entity's components, edited by reflection |
| **Play** | Pause, resume, single-step and slow the running game |
| **History** | Every edit, oldest first. Clicking a row rewinds to it |
| **Journal** | What was done and who asked, plus the approval queue |
| **Components** | Every registered component, its fields and its enum members |
| **Config** | The engine configuration by section, edited in place and saved on request |
| **Resources** | The files the resource manager has indexed and the ones it has loaded, with a preview, Spawn and Reload |
| **Commands** | A person calling the operations an agent calls |

Panels open docked -- hierarchy left, inspector, components and config right,
viewport centre, play on top, history/journal/commands/resources tabbed
below.

### Finding an entity

A generated level can be hundreds of entities with no parent. Two things keep the
list short:

- **A filter box.** Typing narrows the list to what is being worked on.
- **Grouping.** Runs of siblings sharing a name prefix -- everything up to
  the first numeric segment, so `crate_0_0` through `crate_19_11` are all
  `crate` -- fold into one row once there are four or more of them.

The grouping is **display only**: no entity is named `crate`, nothing is
reparented, and the row says so on hover.

Selecting an entity anywhere else -- clicking in the viewport, an agent's
operation -- scrolls the panel to it and opens the group holding it.

The panel reads and selects; it does not edit. Every change goes through
an operation, so it lands on one history and in one journal.

### The view is yours, and selection reaches what is behind

**Panning takes the camera.** Studio shows the game's own picture, so there is
one camera, and a game that follows its player would move it back. So the
viewport *takes* the view. The game keeps writing where it wants the camera, and
those writes are recorded and not displayed. The toolbar says which it is --
*Following the game*, or *Free view* with a **Follow game** button that hands it
back, wherever the game has got to by then.

**Clicking again reaches what is behind.** Picking returns everything
under the point, front-most first, and clicking the same spot walks back
through the stack -- the only way to select a background tile under a
platform, and how Godot's editor reaches a node behind another one.
Clicking somewhere else starts at the front again.

An entity can be picked by its collider or by its sprite, and what is drawn on
top comes first.

**The HUD is not entities.** It is `UIManager` widgets drawn over the frame, and
Studio does not edit them. A click that lands on one says so and leaves the
selection alone.

## Edit, then play

**Studio attaches in edit mode: the scene is loaded and nothing simulates.**

| | Edit | Play |
| --- | --- | --- |
| The game | stopped | running |
| Edits, undo, save, open | everything | refused, naming Stop |
| The scene | is what you see | is a copy, restored on Stop |

Press **Play** and Studio copies the whole world and lets the game run.
Press **Stop** and that copy goes back, exactly as it was when Play was
pressed. Pause and Step are about watching a running game, not editing
one, and live inside Play: pressing either from edit mode presses Play
first, so there is always a copy to go back to.

A game that changes scene while it plays takes the editor with it, still
in play mode. Stop returns to the scene that was played and restores it.
If that scene is no longer registered, nothing is restored and a message
says so.

Editing is **refused** while playing, and the message says to press Stop: an
edit made then would be lost when the copy goes back.

The copy, a `WorldSnapshot`, holds every component, including a game's own that
were never registered. It does not go through `SceneSerializer`, which only knows
registered ones.

`run_frames` is not Play. An agent stepping a stopped game frame by frame
is editing, not playing, and its edits are allowed throughout -- which is
the whole point of the edit/run/check loop.

### Why an edit may not show

| What happened | How to tell |
| --- | --- |
| The edit was **refused** | A toast says so, naming the correction |
| The edit landed, and **the game overwrote it** | An agent stepping the game with `run_frames` sees this: a controller or a physics body writes the transform again at the next tick |
| The edit landed, and **nothing draws from that component** | The world changed and the frame did not |

The third is up to the game. One that draws its `Sprite`s through `Scene.render`
shows a change to them. One that draws a thing by hand, from data of its own,
renders the same picture whatever the component says.

### Everything goes through an operation, including the Inspector

The Inspector sends every accepted field through `set_field`, the same operation
an agent calls, so it is undoable and journaled like any other edit.

The fields it shows are the ones `component_schema` describes: a
`Transform`'s position, rotation and scale, an enum by its members' names,
and no private state. Dragging one number is one undo entry, however many
frames it takes.

### Editing the configuration

The **Config** panel lists every section of `GameConfig`, the engine's
and the ones a game registered, and draws each setting with a widget for
its type: a checkbox, a number field, a text field committed on Enter, a
colour picker, or a list of an enum's members. A float is a drag field;
Ctrl+click types an exact value. It opens hidden, from *View*.

An accepted edit is the `config` operation, which has three verbs:

| Verb | Does |
| --- | --- |
| `get` | Reports every section, or one, with each setting's type, value, default and an enum's valid names |
| `set` | Changes one setting, as an edit on the same history as the scene's |
| `save` | Writes the configuration file |

`set` writes through `ConfigManager.update_setting()`, so the value is
type-checked and validated, and a refusal comes back with the manager's
reason. Because it is an edit like any other, it undoes, it is journaled,
`plan` mode describes it without making it, and it is refused while the
game is playing.

Four things to know:

- **Changing a setting does not make a subsystem re-read it.** The write
  dispatches `OnConfigurationChanged`; whatever read the value once at
  startup keeps the old one until the next launch. Save, then restart.
- **Nothing reaches the file until `save`.** Saving leaves the history
  alone, so an edit can still be undone afterwards, and the file then
  holds the value from before the undo until it is saved again.
- **A setting an active profile sets is shown and not editable.** `save`
  writes such a setting with the value underneath the profile, and the
  profile stays applied.
- **A planned edit announces itself twice.** `plan` mode applies an edit
  and reverts it, and both writes dispatch `OnConfigurationChanged`.

A setting that holds `None` has no widget in the panel; `set` accepts a
value for it, and `null` to clear it again.

### Browsing resources

The **Resources** panel shows two lists under one filter: every resource
currently loaded, with its type and size, and every file
`ResourceManager.index_directory()` mapped. Both scroll. It opens hidden,
from *View*. Selecting a row previews it, and two buttons act on it. All
of it is the `resources` operation:

| Verb | Does |
| --- | --- |
| `list` | Reports the indexed files, each with the names that load it, and the loaded resources. Takes a `filter` and a `limit` |
| `preview` | Describes one resource; a data file comes with its contents |
| `spawn` | Creates an entity from a data file, as one undoable edit |
| `reload` | Re-reads a loaded resource from disk |

A data file is whatever loads as a `DataResource`: `.json`, `.manifest`
and `.config`. `spawn` reads its top-level keys. Each one that names a
registered component, with an object of fields, becomes that component,
built through the `ComponentRegistry` as a scene file's are:

```json
{
  "Transform": {"position": {"x": 40, "y": 50}},
  "Tag": {"name": "Crate"}
}
```

The entity is named after the file (`crate`, then `crate_2`) unless
`entity_id` says otherwise, and carries a `ResourceLink` to the file.

Things to know:

- **Keys that are not components are reported, not hidden.** The reply
  lists them under `skipped`, and the panel's toast names them.
- **One component that cannot be built refuses the whole spawn.** Nothing
  is created, and the error names the component.
- **Previewing a data file loads it**, and it stays in the cache.
  Previewing anything else never loads it: a texture is described only
  if the game already loaded it.
- **`reload` is not undoable**, and code holding the old resource object
  keeps it; see [Resources](resources.md).
- The panel reads the listing again every 30 frames and after each
  action, so a file loaded by the game appears within half a second.

### The camera the gizmo trusts

`Scene.camera` is **the camera the scene renders with**, and everything
that turns a world position into a screen one from outside the frame reads
it: the Viewport panel, picking, and the transform gizmo.

A scene that overrides `render()` and draws with a camera of its own has
to assign it there. Nothing fails if it does not, and the game looks right. Only
the gizmo and the picking are off, by the distance between the two cameras.

### The arrangement

Applied **once**, not on every resize, and then left to ImGui:

- A splitter you drag stays dragged.
- Widening the window widens the **viewport**, not the side docks.
- The arrangement survives a restart, in
  `<project>/.pyguara/studio-layout.ini`. Keep that folder out of git. The bare
  editor writes nothing, unless given a file with
  `EditorLayer.set_settings_file`.

*View > Reset Layout* is the one action that discards both a saved
arrangement and whatever has been dragged since.

## The menus

Studio's menu bar is built over the **operation registry**, not over the
editor's internals. An entry that changes the scene calls the same
operation an agent calls over MCP or JSON lines, so a person choosing
*Entity > Create Empty* and an agent calling `create_entity` take one
path, land in one history, and read the same way in the journal.

| Menu | What is in it |
| --- | --- |
| **Scene** | Save, Open, New, and Quit |
| **Edit** | Undo, Redo, Duplicate, Delete Entity, Deselect |
| **Entity** | Create Empty, Add Component, Enable/Disable |
| **View** | The panels, and Reset Layout |
| **Run** | Play/Pause/Resume, Step, Stop, the time-scale presets |
| **Agent** | The approval mode, Approvals, Journal, and the commands that let an agent in |
| **Help** | The documentation link, and About |

The shortcuts printed beside the entries are read by the menu bar:

| Keys | |
| --- | --- |
| `Ctrl+S`, `Cmd` for `Ctrl` on macOS | Save. The scene that was opened keeps its name |
| `Ctrl+Z`, `Ctrl+Y` | Undo, redo |
| `Ctrl+D`, `Del`, `Esc` | Duplicate, delete, deselect |
| `F5`, `Shift+F5`, `F10` | Play or pause, stop, step |

On macOS they are `Cmd`. While the game plays, only the last row is the
editor's; the others reach the game. None fires while a text field has the
keyboard.

The same menus are drawn into the editor's own title bar when the window
is borderless, and into ImGui's main menu bar when it is not.

**What is greyed out is greyed out for a reason.** *Save* and *Open* need
a session that can reach the serializer, which one built by hand has no
container for; the menu disables them rather than offering an action that
fails. Nothing in the bar reaches around an operation to do its work, so
there is no state a person can reach that an agent cannot.

## The window

Two display flags decide what the operating system gives the editor, and
both default off so a shipped game is unaffected:

| `display.` | What it does |
| --- | --- |
| `resizable` | The user can size the window, and the window system reports it. Without it the window manager may still let the frame be maximised -- WSLg does -- while nothing in the engine is told, and the editor carries on drawing at the starting resolution into a corner of a much larger window |
| `borderless` | Removes the OS title bar, so the editor draws its own |

With `borderless` set, `attach_editor` installs a `TitleBar`: the menus at the
left, the window title centred, and minimise/maximise/close at the right. It does
so only where the backend offers window controls, which `Window.chrome` answers.
Close asks for the same shutdown as the OS's own button.

Keep `resizable` on wherever `borderless` is: removing the frame removes
the OS's resize edges with it.

### Viewport

**Studio owns the screen.** The game, its HUD included, is shown inside the
viewport and not behind the panels. `release_screen()` puts it back.

The frame is **letterboxed**, not stretched: a docked panel is almost
never the render target's shape, and a stretched view means a sprite
lined up in the editor is wrong everywhere else. Every coordinate mapping
uses the drawn image's rectangle rather than the panel's, or a click
would be offset by the width of the bars.

Pan with the middle button or space-drag; zoom with the wheel, anchored on
the cursor. Click to select, ctrl-click to add, drag to marquee. `Enclose`
switches the marquee between selecting what it touches and only what it
fully contains.

Picking measures an entity by its collider, and by its sprite's texture, scale and
offset. One with neither still gets a fixed box, so a spawn point or an empty used
as a parent remains clickable.

### Gizmo

`Q` translate, `W` rotate, `E` scale. Drag an arrow to constrain to an
axis, the centre handle to move freely. `Snap` rounds to the grid step in
absolute world space — snapping the delta would leave an entity that began
off-grid off it forever. Rotation snaps in degrees, since a grid is a
distance and means nothing to an angle. Escape cancels a drag, leaving
neither a change nor a history entry.

**One drag is one undo entry, spanning the whole drag.**

## The operation surface

The operations are one registry, shared by the panels, the command palette and
the agent transports, so none is available to one and missing from another.

```bash
# JSON lines on stdio -- no extra dependency.
pyguara studio ops

# Model Context Protocol -- needs the `studio` extra.
pyguara studio mcp
```

| Group | Operations |
| --- | --- |
| Discovery | `list_operations`, `project_overview`, `list_components`, `component_schema` |
| Reading | `scene_summary`, `scene_tree`, `get_entity`, `find_entities` |
| Editing | `create_entity`, `destroy_entity`, `duplicate_entity`, `add_component`, `remove_component`, `set_field`, `set_parent`, `set_enabled`, `set_tags` |
| Running | `run_frames`, `capture_frame` |
| Session | `history`, `journal`, `approvals`, `scene`, `config`, `resources` |

`scene` carries four verbs behind an "operation" argument -- save, open,
new and list -- as `history` does. That keeps the list short: a client has a
limit on how many tools it will present, and an agent's accuracy falls as the
list grows.

Two of those four clear the undo history, and say so: opening, because
every command on the stack describes a world that no longer exists, and
saving, because undoing past a save leaves the file and the world
disagreeing with nothing on screen to show it. Emptying the scene does
not -- it is a destroy of every root inside one transaction, so it stays
a single undoable entry.

Each declares a **risk class** — `read`, `edit`, `run` or `write_disk` —
so a caller can express "read anything, ask before writing" without
enumerating operations. An operation with verbs declares one for each:
`scene list` reads, `scene save` writes a file. The description a client
sees lists them.

A scene that holds a component this process does not know opens without
it, and `open` returns what was left out. Saving over that file is then
refused, since it would delete those components; saving under another name
is not.

### Which files an operation reaches

- `capture_frame` takes a file name, never a path, and writes it into the
  captures folder.
- `resources` reads what the game's own setup indexed or loaded, and files
  inside the project. A link that leads out of the project is refused.
- `run_frames` runs at most 3600 frames a call, which is a minute of play.

### The servers

`pyguara studio ops` and `pyguara studio mcp` open an empty scene, or the
save named by `--scene`, in a real application with no window. They work
from the project folder, so saves, captures and `config.json` are the
project's whatever folder the command was run in. The project's `assets`
folder is indexed and the speakers stay silent.

A game's own components are known once the module that registers them is
imported: `--register my_game.components`, once for each module.

A machine with no usable GPU still gets every operation but
`capture_frame`, and a line on stderr that says so.

### Approval modes

| Mode | Behaviour |
| --- | --- |
| `auto` | Apply the edit. The default for a person at the keyboard |
| `ask` | Queue it with the diff it *would* make, for someone to approve |
| `plan` | Describe it and change nothing |

`plan` is not a prediction: the edit is applied, the diff captured, and
the edit reverted, so the reported consequence is the real one. Destroying
an entity names every id the ownership cascade would take with it.

The modes bind an agent or a script, not the person at the editor. Outside
`auto`:

| | An agent or a script |
| --- | --- |
| Reading | allowed |
| Editing | queued (`ask`) or described (`plan`) |
| Running frames, writing a file, opening a save | refused: there is no diff to show first |
| Undo, redo, rewind | refused: the edits may be the person's |
| Approving | refused, in `auto` as well. Only a person approves |
| Rejecting | allowed, which is how an agent withdraws an edit |

The journal names who approved an edit and who had asked for it. A server
started with `--mode ask` has no person in it, so there it collects
proposals: the queue and the journal are the result.

```bash
pyguara studio ops --mode ask --journal .studio/journal.jsonl
```

## The harness

A closed loop for an agent with no window: open a scene, edit it, run it,
look at the frames, check what moved.

```python
from pyguara.studio.agent.harness import open_headless
from my_game.scenes import GameScene

harness = open_headless(GameScene)
harness.step(30)
capture = harness.capture("frame")
print(capture.blank, capture.world_flat)
```

**"Headless" means no window, not the headless backend.**
`create_headless_application()` registers no texture loader, so any scene
that loads an image dies before it finishes entering — and a real demo is
almost entirely images. The harness boots the normal bootstrap under an
SDL driver that needs no display, `dummy`, and `PYGUARA_WINDOW=offscreen`,
under which the wgpu backend opens no window and renders offscreen.

Runs are deterministic: the harness installs `FixedClock` and seeds
`RandomService` itself, so the same script twice produces the same frames.
That is what makes "run it again and diff" an answer.

A capture reports whether the composed frame **and the world buffer behind
it** are a single flat colour. They are separate because a composed frame
carries the UI, so a dead world render path still leaves a HUD on screen
and the frame is never flat.

!!! warning "What a capture proves"
    It reads the buffer the renderer drew into, which proves the render
    *path* works. It does **not** prove a window appears on screen, and the two
    can differ. See
    [Visual Inspection](../guides/agent-visual-inspection.md).

## Instruction files

Studio generates the files coding agents read, from the project itself.

```bash
pyguara studio instructions          # write them
pyguara studio instructions --check  # fail if stale, for CI
```

It writes a canonical `AGENTS.md` and thin shims that import it:
`CLAUDE.md`, `GEMINI.md` and `.cursor/rules/pyguara.mdc`. **Generated
regions are fenced, and nothing outside them is touched** — an instruction
file is mostly hand-written knowledge, and a generator that overwrites it
is one nobody runs twice.

See the [agent integration guide](../guides/agent-integration.md).

## What is deliberately absent

- **Generated argument forms in the palette.** A form would be nicer for
  scalars and hopeless for a nested dataclass. Arguments are JSON, which
  is the shape the schema browser shows and the scene files use.
- **Editing a prefab's overrides, and an animation timeline.** Both are data
  files; see [Prefabs](prefabs.md) and [Animation](animation.md).
