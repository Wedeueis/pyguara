# Engine assessment at 0.9.0

Written 2026-12-22 against `0489655` (`chore/release-0.9.0`). A critical
review: production readiness, design flaws, refactors worth doing, gaps
against other engines, and developer experience.

**How to use it.** Part 1 is the verdict. Part 2 goes one subsystem at a
time; each section stands alone and ends with a call. Part 3 is the big
picture. Part 4 is the order of work, and what *not* to do.

**Evidence marks**

- **[ran]** confirmed on this commit, by a probe or a direct check
  (search, count, command).
- **[read]** concluded from the code, not reproduced.
- **[known]** general knowledge of another engine, not checked for this review.

**Severity**

- **P0** wrong results, lost data or a crash in ordinary use.
- **P1** blocks a commercial release, or most games hit it.
- **P2** worth fixing when the area is next touched.

---

## What was done about it

Everything below was fixed on `fix/engine-assessment-0.9`, the revision made
before the 0.9.0 tag, except what the second table lists. The review itself is
left as it was written, so it still describes `0489655`.

| Finding | Outcome |
| --- | --- |
| P0 1, 2: sprites and `Transform`, two anchors | Sprites use the whole world transform and are centred, with `anchor` |
| P0 3: degrees | Radians throughout; a seam test looks at a tilted wall's pixels |
| P0 4: one physics world | `Scene.use_physics()` gives each scene its own |
| P0 5, and loads that return `None` | Saves carry the current version; `load` says missing, damaged or too new |
| P0 6, and the other `ecs/` and `events/` bugs | Fixed. `component_removed` still does not fire when a whole entity goes; the docstring says to use `subscribe_entity_removed` |
| 3.2: the missing layer | On `Scene` itself, not a `Scene2D`: `use_physics`, `use_lighting`, `load`, a camera that runs itself |
| 2.4, 2.11: maps and shadows | `TilemapView`, `TileCollision`, `LightOccluder`; animated tiles, infinite maps, live reload |
| 2.5: shapes and slopes | Capsules, polygons, several shapes on a body, slopes for platformers, sliding on diagonals for top-down |
| 2.6, 2.7: input and UI | The UI takes a press first; focus loss releases keys; pads drive menus; sharp text at any size; `get_vector` |
| 2.8, 2.9: audio and assets | World positions, no crash without a `Transform`, `max_distance`; assets leave with their scene |
| 2.18: folders and fullscreen | `app_name` puts files in the player's folders; the window changes while it runs |
| 2.3: start-up and slow ticks | A failed start shuts down; catch-up is capped and counted; no forced empty methods |
| 3.1: tests at the seams | `tests/integration/test_default_path.py`, and the `lantern` demo on the default path alone |
| 3.4, 3.5: first contact | README run by the tests, top-level imports, typed native module, new template, guides corrected |
| Refactor 1: delete the columnar spike | Deleted. **Reopened by you the same day:** columns come back as an opt-in store beside the ECS, in their own PR. Built: ADR 0014 |

| Not done | Why |
| --- | --- |
| Two players over Steam (#402) | Needs two people and two accounts. Still the largest unproven claim |
| Native Windows, macOS and Linux desktop runs | CI builds and tests there; nobody has looked at the window or listened |
| Relevance filter by distance in networking | Waits for #402 |
| Studio panels, skeletal animation, a smaller container, splitting long files | Judged not worth doing, below |
| Moving `pack`, `echolocation` and `trail` into their demos | It breaks imports and gains no player or developer anything |
| A demo that uses the Aseprite importer | Tested, still without a user |

---

## Part 1. Verdict

**The parts are strong. The seams between them are not.**

Taken one at a time, most subsystems are careful, documented and tested.
But the path a new user takes first (put a `Transform`, a `Sprite` and a
`RigidBody` on an entity and let the engine draw it) gives wrong results:
the sprite ignores its transform's rotation, scale and parent, is anchored
differently from its collider, and physics reads radians as degrees.

These survived over 10,000 tests for one reason: **nobody uses that
path**. Of the demos, only Correição draws through `Scene.render`, and its
ants go in through the swarm. Reclaimer builds a one-sprite `RenderBatch` by hand for
every actor (`reclaimer/scenes/actors.py:222`). The games drew around the
problem, so it never showed up as a bug.

| Question | Answer |
| --- | --- |
| Can Reclaimer ship on it? | **Yes, after the P1 list.** It avoids most of the P0s by not using those paths. The shipping P1s (fullscreen, focus, install folder) do apply to it |
| Can another team adopt it? | **Not yet.** They would meet several P0s in the first week |
| Is it overbuilt? | **In places.** Studio is the largest subsystem and no shipped game uses it, while there is no tilemap renderer |
| Does it need a rewrite? | **No.** Nearly every P0 is a small, local fix |

### The P0 list

| # | Defect | Where | Size |
| --- | --- | --- | --- |
| 1 | Sprites ignore `Transform` rotation, scale and parent | Graphics | S |
| 2 | Sprites are anchored top-left, colliders and `draw_texture` at the centre | Graphics | S, breaking |
| 3 | Physics exchanges degrees with a radians field | Physics | S |
| 4 | A second scene with physics destroys the first one's world | Physics | M |
| 5 | New saves are stamped with an old schema, then migrated again | Persistence | S |
| 6 | Reusing an entity id within a tick makes the entity invisible to queries | ECS | S |

### State of the checks

- `ruff check .`, `mypy pyguara` (461 files) and `tools/check_docstrings.py`: clean.
- Tests: see "Test run" at the end.
- Size: 49.6k lines of Python code plus 28.4k of docstrings, 15.6k of
  Rust, 112k of tests, 44k of examples.

**0.9.0 is not out yet.** PR #585 is open, there is no `v0.9.0-alpha`
tag, and PyPI's latest is 0.8.0. That matters because the README ships as
the PyPI page and is currently wrong (see DevEx). It can still be fixed
before the tag.

---

## Part 2. Subsystem by subsystem

| Subsystem | Code lines | Grade | One line |
| --- | ---: | --- | --- |
| ECS, systems | 946 | B+ | Sound; two lifecycle bugs |
| Events, DI | 753 | B | Good, but system subscriptions leak worlds |
| Application, scene | 2,474 | B- | Good loop; weak failure and catch-up handling |
| Graphics | 6,731 | C+ | Strong GPU backend, broken sprite path |
| Physics | 1,775 | C | Good engine, poor integration |
| Input | 1,743 | B- | Rich features; no UI routing, no focus handling |
| UI | 3,489 | C+ | Decent widgets; wrong size when letterboxed, no gamepad |
| Audio | 1,953 | B | Capable; small component bugs |
| Resources | 1,206 | A- | The best-designed subsystem |
| Persistence | 832 | C+ | Careful storage, dangerous versioning default |
| Tilemap | 786 | D+ | Loads maps, cannot draw them |
| Animation, scripting | 1,091 | B+ | Solid |
| AI | 1,999 | B+ | Broad, and the swarm is excellent |
| Prefabs | 1,043 | B+ | Validates well |
| Networking | 2,933 | A- | Best in class for Python; unproven over Steam |
| Studio | 9,206 | B- | Well built, wrong priority |
| Kits | 3,257 | B | Useful; three belong to one demo each |
| Build, dist, CLI | 2,153 | B | Good tools, one bad default |

### 2.1 ECS and systems

**Good.** Ordered indexed queries, typed `get_components`, clear errors,
terminal removal, enforced data-only components.

**Problems**

- **P0 [ran] A reused id disappears.** Remove entity `p`, create `p` again
  in the same tick, and `flush_pending_removals()` (`ecs/manager.py:258`)
  deletes the *new* entity's index entries. It exists, `has_component` is
  true, and no query returns it. Respawning a named entity (`"player"`) is
  enough. *Fix:* at flush, skip ids that are alive and hold the component.
- **P1 [ran] Registering a system during an update runs another twice.**
  `SystemManager.register` sorts the list `update` is iterating; the probe
  ran `C, C, D`. *Fix:* build a new sorted list, as `unregister` does.
- **P1 [read] The "notify after every write" rule does almost nothing.**
  `AGENTS.md` and every generated project say physics bodies, batches and
  the spatial index keep old values otherwise. In the engine only the
  projectiles kit subscribes to changes, and only for `Hurtbox`. Users pay
  a call per write for no effect. *Fix:* narrow the rule to what listens.
- **P2 [ran] Destroying a 1,500-deep ownership chain** raises
  `RecursionError`. Make the cascade a loop.
- **P2 [ran] Removing an entity does not fire `component_removed`.** A
  mirror must subscribe to both; easy to miss.

**Performance [ran].** Best of 15, in-process, WSL2:

| Entities | Move all | `Scene.render`, CPU | Spawn |
| ---: | ---: | ---: | ---: |
| 1,000 | 1.3 ms | 1.2 ms | 16 ms |
| 5,000 | 7.3 ms | 6.8 ms | 76 ms |
| 10,000 | 15.7 ms | 15.4 ms | 199 ms |

The honest limit is **2,000 to 3,000 individually scripted entities at 60
Hz**. That is fine for most 2D games, and hordes have the swarm. Between the two,
thousands of simple things with rules of the game's own, there was nothing;
the columnar `Table` (ADR 0014) is for that.

**Call: keep the design, fix the bugs.** `ecs/` needs your approval first.

### 2.2 Events and dependency injection

**Good.** Priorities, filters, owners, a bounded queue, simulated-time
delays. ADR 0012 gave scenes one way to reach services.

**Problems**

- **P1 [ran] Finished scenes stay in memory.** `_exit_scene` clears
  subscriptions owned by the *scene*, but systems subscribe without an
  owner (`PhysicsSystem`, `JointSystem`, triggers, spatial, action
  combat). After `cleanup()` the probe's `EntityManager` was still alive,
  held by the dispatcher. Old systems also keep receiving events.
  *Fix with the most leverage:* when a handler is a bound method, default
  its owner to that object, and have scene exit clear each system's
  subscriptions. It fixes every current and future system at once, but
  touches `events/`, so it needs your approval.
- **P2 [read]** The container has three lifetimes and scopes for what is
  almost all singletons. It is only 393 lines. Leave it alone.

**Call: one targeted change.**

### 2.3 Application and scenes

**Good.** Fixed step with interpolation, step hooks, a real pause, scene
stack and layers, isolated shutdown steps, a profiler that ships.

**Problems**

- **P1 [ran] A crash in the first `on_enter` skips shutdown.** `run()`
  calls `begin()` before its `try` (`application.py:414`), so the window,
  audio and log are never released. Move it inside.
- **P1 [measured in `performance.md`] Slow ticks snowball.**
  `max_frame_time` of 0.25 s allows 15 catch-up ticks. Correição at 5,000
  entities had 25 ms ticks but 455 ms frames. *Fix:* cap catch-up steps
  (5 is reasonable), drop the rest, and count what was dropped.
- **P2 [read] Fixed systems are pre-registered in every scene.** Reclaimer
  has to unregister `AISystem` (`room.py:115`). Yet physics, which most
  games need, is wired by hand. Both sides are backwards; see 3.2.
- **P2 [read] `Scene` forces empty methods.** `update` and `on_exit` are
  abstract, so the README example and the template both define do-nothing
  versions. Make them optional.

**Call: small fixes.** `application.py` is long (1,282 lines) but readable.
Do not split it for its own sake.

### 2.4 Graphics

**Good.** The Rust wgpu backend is the engine's strongest technical asset:
instanced batching, a render graph, lights, post-processing, WGSL
materials, surface-loss recovery, and pixel tests against a reference.

**Problems**

- **P0 [ran] `Scene.render` ignores most of `Transform`.** It reads
  `transform.position`, which is local, and never reads rotation or scale
  (`scene/base.py:488`). A parent rotated 90° at 3x scale was submitted
  with rotation 0 and scale 1. Its child, at world `(100, 130)`, was drawn
  at `(10, 0)`. Lights and audio also use the local position, so a torch
  parented to a player lights the wrong place [read].
- **P0 [ran] Two anchors.** Drawing a 16 px texture at `(32, 32)` covers
  24-39 with `draw_texture`, and 32-47 as a sprite. Colliders are centred,
  so a default sprite sits half its size away from its own body. `Sprite`
  has no anchor field. *Fix:* add `Sprite.anchor`, defaulting to the
  centre. It is breaking, and will never be cheaper than now.
- **P1 [ran] No tilemap renderer.** See 2.11.
- **P1 [read] No shadows.** Lights accumulate and nothing blocks them.
  Godot has had 2D occluders for years [known], and it is the most visible
  quality gap for a top-down dungeon game.
- **P2 [read] Rotation units differ:** `Transform` in radians, `Sprite`
  and spot lights in degrees. Defensible only if every crossing converts.
- **P2 [read] The software renderer sets the GPU's ceiling.** Matching it
  means whole-pixel positions and circle radii. Keep pygame (you decided
  that), but let wgpu have a smooth mode the comparison does not cover.
- **P2 [read] No camera rotation**, and additive sprites need a material.

**Call: fix the default sprite path first.** It is the highest-value work
in this document. Then move one demo and Reclaimer's actors onto it, so
something real exercises it.

### 2.5 Physics

**Good.** Rapier, a native swept mover, sensors, one-way platforms, all
the joints, full queries, explicit refusal of what is unsupported.

**Problems**

- **P0 [ran] Radians are read as degrees.** `IPhysicsBody.rotation` is in
  degrees; `PhysicsSystem` copies it to and from `Transform.rotation`, in
  radians. A 200x10 wall at `rotation=pi/2` stays horizontal in the
  simulation. A body turned 0.0094 rad reports 0.537. The unit test pins
  the bug with a mock (`tests/test_physics.py:70`), and the physics
  tutorial passes `rotation=45.0` and says rotation "needs a renderer".
  *Fix:* use radians in the protocol.
- **P0 [ran] One physics world shared by all scenes.** The engine is a
  container singleton and each `PhysicsSystem` re-initialises it. Pushing
  a second physics scene made the first raise `KeyError: 'no such body'`
  on its next tick. A battle or minigame over an overworld does this.
  *Fix:* one world per scene, built by the scene, dropped with it.
- **P1 [ran] Removing `RigidBody` leaves an invisible body** that still
  collides and answers queries. Subscribe to component removal.
- **P1 [read] Live edits are ignored.** Changing `Collider`, mass or body
  type after creation has no effect, and moving a dynamic body through its
  `Transform` is overwritten. Support them or raise; silence is worst.
- **P1 [read] Boxes and circles only, one per body, no slopes.** Rapier
  already has capsules, polygons and compound shapes. This is exposure
  work, not solver work.

**Cost [ran].** 2,000 moving bodies: 6.0 ms, of which Rapier is 2.1. The
rest is per-entity copying; one bulk read of moved bodies would remove
most of it. Worth doing only when a game needs that many.

**Call: rework the integration, keep the engine.**

### 2.6 Input

**Good.** Actions, contexts, rebinding with conflict rules, gestures,
buffering, co-op joining, replay capture. Ahead of most code-first engines.

**Problems**

- **P1 [ran] UI clicks also trigger gameplay.** Clicking a HUD button
  produced `fire`, then the button's click. Space on a focused button also
  produced `jump`. Actions are dispatched before the UI sees the event,
  and nothing marks it used. *Fix:* offer events to the UI first, and skip
  actions for what it consumes.
- **P1 [read] Alt-Tab can leave keys stuck.** The Rust window reports
  focus changes, but `translate()` (`wgpu/window.py:96`) drops them, and
  the synthetic key releases that accompany focus loss are ignored
  (`window.rs:248`). No game can pause on focus loss either. *Fix:* a
  `WindowFocusEvent`, and release everything held when focus goes.
- **P2 [read] No axis helper.** Demos keep four booleans and an `if/elif`
  chain for movement. `get_vector("left", "right", "up", "down")` would
  remove that from every game.

**Call: two fixes, one helper.**

### 2.7 UI

**Good.** Constraints, containers, focus ring, text input, rich text,
themes, a declarative builder, layout tests.

**Problems**

- **P1 [ran] Wrong layout size when letterboxed.** `keep_aspect` is on by
  default, so the game renders at its design size. The UI is laid out
  against the *window*: at 1920x1200 the renderer was 1280x720 and the UI
  used 1920x1200. Anything anchored right or bottom lands off screen.
  Scene transitions take the window size too [read].
- **P1 [read] No gamepad navigation.** `focus_next` exists; nothing
  connects a pad to it. This fails for couch co-op and Steam Deck.
- **P1 [read] Text is upscaled.** UI is drawn at the design size, then
  stretched, so a 720p design has blurry text at 4K. UI should render at
  window resolution with a scale factor.
- **P2 [ran] Reclaimer uses one import from `pyguara.ui`** and still has
  its own `draw_fitted`, which `fitted_size` (#521) was built to replace.
  Find out why before adding widgets.

**Call: fix sizing and gamepad, then dogfood.**

### 2.8 Audio

**Good.** Rust mixer, buses, effects, sample-exact loops, music layers,
ducking, variation, voice limits.

- **P1 [ran] `AudioSource` without a `Transform` raises `KeyError`** in the
  middle of a tick, because `spatial` defaults to true. Play it flat.
- **P2 [read] `AudioSource.max_distance` is ignored;** attenuation uses
  one shared config.
- **P2** Still not heard by a person on a Linux desktop (roadmap).

**Call: leave it, after the two fixes.**

### 2.9 Resources

**Good.** Async decode with budgeted upload, dependency tracking, budgets,
hot reload, packs, helpful errors. No defect found.

- **P2 [read]** Reference counts are manual and tied to nothing. A scene
  scope that releases what it loaded would prevent the usual leak.

**Call: leave alone.**

### 2.10 Persistence

**Good.** Atomic writes, checksums, backups, quarantine, migrations.

- **P0 [ran] New saves get migrated again.** `save_data` defaults to
  `save_version=1` whatever the manager's current version is. With a
  1-to-2 migration that multiplies gold by 100, saving `gold=500` loads
  as `50000`. It compounds on every save. `SceneSerializer.save_scene`
  gives no way to pass a version at all. *Fix:* default to the migration
  manager's current version.
- **P1 [read] "Missing", "corrupt" and "too new" all return `None`.** A
  game cannot tell the player which, and may start a new game over a
  damaged one. Return or raise something distinct.

**Call: fix the default before anyone ships a second schema.**

### 2.11 Tilemap

**Good.** Tiled and LDtk loading, merged colliders, prefab spawning,
clear refusals.

- **P1 [ran] Nothing draws a tilemap.** No code in `pyguara/` outside the
  loader uses `Tilemap` or `TileLayer`. The tutorial draws coloured
  rectangles from a nested Python loop. Arcade, Godot, GameMaker and
  Defold all include this.
- **P1 [read]** No animated tiles, and no infinite maps.

*Design to build:* bake each layer into native chunks once, draw visible
chunks in one call each, and give them a layer and depth so they sort with
sprites. The swarm already shows the pattern (`submit_batches`).

**Call: the most important missing feature.**

### 2.12 Animation and scripting

**Good.** Clips, state machines with conditions, tweens by property path,
timelines, coroutines tied to scenes, Aseprite import. No defect found.

- **P2** The Aseprite importer is used by no demo or game; only tests.
- Skeletal animation is absent. Do not build it without a game.

**Call: leave alone.**

### 2.13 AI

**Good.** State machines, behaviour trees, steering, A*, navmesh, flow
fields. The native swarm runs 10,000 agents in 8.4 to 9.2 ms a tick. That
is the engine's most distinctive feature.

- **P2 [read]** Three ways to move a crowd (`SteeringSystem`,
  `FlockingSystem`, `Swarm`) and no page saying which to choose.

**Call: write the page.**

### 2.14 Prefabs

**Good.** Inheritance, variants, children, schema migration, and checking
the whole tree before building.

- **P2 [read]** An unregistered component is skipped with a warning, so a
  typo yields an enemy with no health. The project's own rule prefers
  raising.

**Call: leave alone, after that.**

### 2.15 Networking

**Good.** Clear trust boundary, hostile-input tests, pinned crates,
prediction, digests, Steam relay. Unusually mature.

- **P1** Never run between two people over Steam (#402). It is the largest
  unverified claim in the engine, and code review cannot close it.
- **P2 [read]** Every client receives every shared entity; there is no
  relevance filter by distance. Fine for four players.

**Call: stop building, go and test it.**

### 2.16 Studio

**Good.** One command seam gives undo, a journal and agent edits. It is
honestly clean work.

- **P1 [ran] It is 19% of the engine's code**, bigger than graphics and
  five times physics. Reclaimer has no code that uses it.
- **P1 [read]** It edits entities in a running game but has no tile
  painting, the thing people open a 2D editor for. Tiled and LDtk already
  do that well.

**Call: freeze features.** Fix bugs only. Make the Tiled and LDtk round
trip excellent instead: draw the map, reload it live. Decide what #53 still
means.

### 2.17 Kits

**Good.** Combat, stats, projectiles, procgen and top-down movement are
used by Reclaimer, which is the right test.

- **P2 [ran]** `pack`, `echolocation` and `trail` have one user each, a
  demo. Move them into it when convenient.

**Call: add nothing without a second user.**

### 2.18 Build and distribution

**Good.** Five wheels, packed assets, Steam and itch layouts, crash
reports, Windows version resource, `pyguara new`.

- **P1 [ran] A game cannot start from a read-only folder.** The default
  config logs to `./logs`, and startup raised `PermissionError: 'logs'`.
  Saves default to `./saves` too. That is a game installed under Program
  Files. *Fix:* give the game an identity (name and author) and, when
  frozen, put logs, saves and config in the user data folder.
- **P1 [ran] No fullscreen toggle.** Fullscreen, resolution and vsync are
  read once at startup and no window method changes them. An options menu
  cannot work.

**Call: both before Reclaimer's first public build.**

---

## Part 3. The big picture

### 3.1 One root cause

Most P0s are one failure: **two correct parts disagree, and tests check
each alone.** Degrees against radians, centre against corner, local
against world, window against render size, saved against current version.

Mocks hide it: the rotation test proves a number was copied, not that a
wall is vertical. More unit tests will not help. What will:

1. **A seam suite.** About 15 tests with no mocks, each asserting on
   pixels or simulation results: "a rotated body's sprite is drawn over its
   collider", "a torch on a moving player lights the player".
2. **One demo built only on the default path**, with no custom drawing.
   Anywhere it needs a workaround is an engine bug.

### 3.2 The missing layer

The engine offers parts and asks each game to assemble them. Guará &
Falcão's `on_enter` builds about 15 systems by hand, and six demos have
`scenes.py` files over 600 lines. A default 2D scene would close this:

```python
class Level(Scene2D):          # physics, tilemap, lights, camera wired
    gravity = Vector2(0, 980)

    def on_enter(self) -> None:
        self.load_map("level1.tmx")
```

It sits on top of `Scene`, which stays as it is. It would also own the
per-scene physics world from 2.5, so the fix and the feature are one job.

### 3.3 Against the alternatives

Cells for other engines are **[known]** unless linked.

| | PyGuara | Godot | Arcade / pygame-ce | Defold / GameMaker |
| --- | --- | --- | --- | --- |
| Tilemap drawing | **No** | Yes | Yes (Arcade) | Yes |
| 2D shadows | **No** | Yes | Through shaders | Partial |
| Collider shapes | Box, circle | All | Polygons (Arcade) | Several |
| Visual editor | Live inspector | Full | None | Full |
| Web and mobile | No | Yes | Limited | Yes |
| Consoles | No | Third parties | No | Yes ([Defold added Xbox](https://gamedev.net/news/6398-defold-release-1140/)) |
| Multiplayer | **Prediction and Steam relay** | RPC and sync | None | Add-ons |
| 10,000-agent crowds | **Built in** | Custom code | Custom code | Custom code |
| Deterministic replay | **Built in** | No | No | No |
| Agent-driven editing | **Built in** | Add-ons | No | Partial |

**Do not compete with Godot on breadth.** The defensible position is: *the
Python engine for co-op and horde action games on desktop.* Nothing else
in Python has the networking, the swarm and replay together. Against
Arcade, though, the missing tilemap renderer loses the comparison at once.

### 3.4 Developer experience

**Good.** `pyguara new` works, one-call `run()`, helpful errors, `py.typed`,
hosted docs, code and asset hot reload.

- **P1 [ran] The README is wrong, and it is the PyPI page.** It says the
  engine "is not on PyPI yet", then gives `pip install pyguara`. It lists
  packed assets, localisation, crash reporting, the scaffold and Aseprite
  as "not there yet"; all five are done.
- **P1 [ran] `make run` is broken:** it runs `games.<demo>`, a folder
  that is now `examples/`.
- **P1 [ran]** The onboarding guide says physics is pymunk, retired in 0.8.
- **P1 [ran]** `import pyguara` exposes only `run`. The scaffold needs
  seven imports from seven modules. Export the 20 names every game uses.
- **P2 [ran]** No type stubs for the native module, so calls into it are
  `Any`. Mypy cannot check the most fragile boundary in the engine.
- **P2 [read]** PyPI has no project links; add `[project.urls]`.
- **P2 [read]** ADRs 0003 and 0010 still say "proposed".

### 3.5 Process

Test, decision-record and measurement discipline is excellent. Two costs:

- **Documentation outgrows its upkeep.** There is more than one docstring
  line for every two lines of code, yet the README went stale. Check
  claims in CI: run the README example and every `make` target.
- **Feature work outruns use.** Phases 8 and 9 added a great deal, and
  parts have no user outside tests. "Build the trigger" is a good rule;
  extend it to **"and the trigger must use the default path."**

---

## Part 4. What to do

### Order of work

Sizes are relative. Each row is one PR unless noted.

**Step 0. Before tagging 0.9.0**

| Item | Size |
| --- | --- |
| README, `make run`, onboarding guide, `[project.urls]` | S |

**Step 1. Correctness (0.9.1)**

| Item | Section | Size |
| --- | --- | --- |
| Save version default | 2.10 | S |
| Radians in physics | 2.5 | S |
| Sprites use the full transform, with an anchor | 2.4 | M |
| World positions for lights and audio; `AudioSource` crash | 2.4, 2.8 | S |
| Entity id reuse, system registration *(asks: `ecs/`)* | 2.1 | S |
| Subscription ownership *(asks: `events/`)* | 2.2 | S |
| Seam suite, written alongside the fixes above | 3.1 | M |

**Step 2. Shippable (needed by Reclaimer)**

| Item | Section | Size |
| --- | --- | --- |
| UI size when letterboxed, UI before gameplay input | 2.6, 2.7 | M |
| Focus event and key release | 2.6 | S |
| Runtime fullscreen, resolution and vsync | 2.18 | M |
| Game identity and user data folders | 2.18 | M |
| Catch-up cap; shutdown after a failed start | 2.3 | S |
| Gamepad menu navigation | 2.7 | S |
| Two-player Steam test (#402) | 2.15 | a person |

**Step 3. Competitive (0.10)**

| Item | Section | Size |
| --- | --- | --- |
| Native tilemap renderer, with live map reload | 2.11 | L |
| Per-scene physics and `Scene2D` | 2.5, 3.2 | L |
| Capsule, polygon and compound colliders; slopes | 2.5 | M |
| Light occluders | 2.4 | L |
| UI at window resolution | 2.7 | M |

If a physics scene is ever pushed over another before step 3, pull the
per-scene world forward: it is a P0, held back only because no current
game does it.

### Refactors worth doing

1. **Delete `pyguara/columnar/`** with `world.rs`, its tests and probe.
   ADR 0008 is closed and nothing uses it. With `extract.rs`, which only
   it calls, that is 1,840 lines of engine code and about 970 of tests and
   probe.
2. **Per-scene physics**, because it fixes a P0.
3. **Bound-method ownership in the dispatcher**, because it removes a class
   of leak.
4. **Optional `Scene` methods**, because every game benefits.

### Not worth doing

- Splitting `application.py`, `bootstrap.py` or `gpu.rs` for length. *They
  were later split by concern, after the December audit.*
- Simplifying the DI container.
- Columns *inside* `EntityManager`, or more ports to Rust without a measurement.
- Removing pygame.
- Skeletal animation, visual scripting, 3D, web or consoles.
- New kits, new Studio panels, or more networking before #402.

### Decisions for you

1. **Sprite anchor:** centre by default? *Recommended: yes, now.* It moves
   sprites in any game using `Scene.render`.
2. **`ecs/` and `events/`:** approve the three small fixes?
3. **Studio:** freeze features until the tilemap renderer exists?
   *Recommended: yes.*
4. **Position:** co-op and horde games on desktop, or general 2D? It
   decides whether step 3 leads with shadows or with collider shapes.

---

## What this review did not cover

- No run on native Windows, macOS or a real Linux desktop. Everything
  marked [ran] was under WSL2.
- Rust was read selectively: the window and parts of the renderer. The
  mixer, Steam and net core were not re-audited; #516 did that.
- Studio, procgen, navmesh and behaviour trees were surveyed, not read
  line by line. "No defect found" elsewhere is not proof of none.
- Stuck keys on Alt-Tab was concluded from code. Confirm on Windows first.

## Test run

On `0489655`, WSL2, 12 cores:

- `pytest -m "not performance"`, 8 workers: **9,999 passed, 2 skipped**.
- `pytest -m performance`, alone: **121 passed**.

That is the 10,120 that PR #585 reports. None of them catches a P0 above.
