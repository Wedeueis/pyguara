# Finishing the engine: the roadmap

Written 2026-11-14, from a whole-codebase evaluation made the same day
against `next` at `6154b5a`. It asked four questions: can a professional
game ship on this, is the design coherent, is it overbuilt, and what does
a professional developer experience still lack.

This file orders what is left. It does not replace
`next_engine_plan.md`, which stays the record of workstreams 1 to 7 and
their measurements; where a row below is one of those workstreams, that
file has the detail.

## Where the engine stands

Checked on the day, with the native extension built:

- `pytest`: 8,451 passed, 4 skipped (all four deliberate), 0 failed.
- `ruff check .` and `mypy pyguara` (strict): clean.
- Workstreams 1 to 4 done: wgpu renderer, winit window, gilrs gamepads,
  native images, text and audio. The wgpu path runs without pygame.
- Workstream 5 (Steam) was done **through 5b** when this was written:
  the sans-IO core and the binding, run against real Steam on Windows.
  5c (lobbies, `0240300`) and 5d (the transport, `64de9a9`) landed the
  same day; only 5e, the two-machine playtest, is open.
  `next_engine_plan.md` has the live status.

**The verdict the roadmap is built on:** a professional 2D desktop game
can ship on this engine if its author is also the engine programmer. It
is not yet something another team could pick up. The core is sound; what
is missing is the last mile of shipping and the first hour of onboarding.

## The feedback, mapped

Every finding from the evaluation, and the phase that answers it.

| Finding | Kind | Phase |
| --- | --- | --- |
| Steam lobbies, Python transport and the two-machine playtest are open | shipping | 1 |
| No packed assets; a shipped game exposes loose files (W30) | shipping | 2 |
| No source protection (W29, Nuitka) | shipping | 2 |
| No Windows version resource (#354) | shipping | 2 |
| `ci.yml` tests Ubuntu and one Windows network job; no macOS job | shipping | 2 |
| Native audio unheard on a real Linux desktop; macOS unrun | shipping | 2 |
| No localisation anywhere in `pyguara/` | shipping | 2 |
| No crash capture for a shipped build | shipping | 2 |
| `display.backend` defaults to `pygame` while wgpu is the stated future | coherence | 3 |
| Studio attaches only on wgpu, so it is absent on the default path | coherence | 3 |
| Game code uses the container as a service locator (173 `container.get` calls in `games/`); `main.py` reads `app._container` | coherence | 3 |
| README is stale: "production-grade", "currently pygame-ce", the retired F12 editor, a broken docs link, `pip install pyguara` | coherence | 3 |
| Status disagrees: `AGENTS.md` says Pre-Alpha, README and classifier say Alpha | coherence | 3 |
| No `pyguara new`; every demo opens with a `sys.path.append` | DevEx | 4 |
| No one-call entry point; a scene is handed the dispatcher by hand, and module 1 hand-wires 94 lines of bootstrap | DevEx | 4 |
| No hosted docs site or API reference (PyPI: 0.6.0 is published) | DevEx | 4 |
| No Aseprite or skeletal import; the animation editor is #53 | DevEx | 5 |
| Studio lost its config editor and resource browser (#330) | DevEx | 5 |
| No in-game profiler suitable for a shipped build | DevEx | 5 |
| Each native subsystem keeps a Python twin, paid for by five parity suites, though the wheel always ships the extension | overbuilt | 6 |
| pygame and pymunk are required dependencies; `Vector2` is a `pymunk.Vec2d`, so every position depends on a physics library | coherence | 6 |
| DI offers three lifetimes and scopes for what is mostly singleton lookup | overbuilt | 6 |
| About half the non-blank lines in `pyguara/` are docstrings and comments; `REFACTOR_STATE.md` is 4,080 lines | overbuilt | 6 |
| `steam.rs` (71 `unsafe`) and `mixer.rs` (18) have had no focused review; Steam callbacks are network-reachable | shipping | 7 |
| No GPU in a windowed build: `NoGraphicsAdapterError` is reported on stderr, which a windowed build lacks, so the player sees nothing | shipping | 7 |
| A built game probably bundles `pyguara/studio/` through a lazy import in `application.py` | shipping | 7 |
| The offscreen-to-swapchain copy and Rapier's 4 substeps (a pymunk-era default) are unmeasured on low-end GPUs | performance | 7 |
| Desktop only: no web, mobile or console | ceiling | not planned |
| One maintainer | risk | not planned |

## Order of work

Shipping first, because Reclaimer is waiting on it and it is what
"commercially viable" means. Coherence second, because it is cheap and
the merge back into `pyguara` is the moment to do it. Onboarding after,
because it only matters once someone else can install the thing.

### Phase 1. Steam, to the end (workstream 5)

| Increment | What | Needs |
| --- | --- | --- |
| **5c** | Friends-only lobby on hosting, rich presence, overlay invite and `+connect_lobby`, admit only lobby members | **Done** (`0240300`) |
| **5d** | `SteamTransport` under `Transport`; `pyguara dist` copies `steam_api` beside the game | **Done** (`64de9a9`) |
| **5e** | Reclaimer hosts and joins through Steam across two home connections | Wired; the playtest needs two accounts ([#402](https://github.com/Wedeueis/pyguara/issues/402)) |

**Done when** two people on different home connections finish a
Reclaimer session through a Steam invite.

**The fork merges back without waiting for 5e** (the user's call,
2026-11-14: there is no second Steam account yet, and the playtest is a
check, not code; it continues as
[pyguara #402](https://github.com/Wedeueis/pyguara/issues/402)). A
merge-commit PR from `next` into `pyguara`'s `main`, Reclaimer repointed,
`pyguara-next` archived. Phases 2 onward happen in `pyguara`.

### Phase 2. What a store release needs

| Item | What | Size |
| --- | --- | --- |
| **Packed assets** (W30, workstream 6) | Loader protocol from path to opener, across every loader; a bake step in `pyguara build`. *Done: `pyguara.assets` (#430), `pyguara build --pack` (#431), locales and fonts from a pack (#439, #440). Reclaimer reads through it and builds with `--pack` (reclaimer_v2#38); a real packed Linux build ran with no loose files* | XL |
| **Platform verification** | A macOS test job and a full Windows test job in `ci.yml`; native audio heard on a real Linux desktop; a wgpu frame seen on macOS. *CI part done: `Tests (windows-latest)` and `Tests (macos-latest)` run the suite with a real adapter (DX12 WARP, Metal) and found two engine bugs. Still needs a person: audio heard on Linux, a window seen on a Mac* | M |
| **Crash capture** | An `excepthook` that writes a report (traceback, engine version, backend, `native.status()`) into the user data directory, and says where. *Done: `pyguara.crash` (#411); Reclaimer installs it (reclaimer_v2#36)* | S |
| **Localisation** | A string table keyed by id, a locale setting in config, font fallback for scripts outside Liberation Sans. *Done in code: L1 to L4 (#415, #424, #425, reclaimer_v2#40 and #41), all ten languages rendered and checked. The language from Steam is read (#522). Still open: native speakers review the nine drafts* | L |
| **Windows version resource** (#354) | Built and checked on the Windows runner. **Done** (#519) | S |
| **Source protection** (W29) | Nuitka, only if the game asks for it | M |

**Done when** a Reclaimer build made by `pyguara build` and `pyguara
dist steam` installs from a Steam depot on a clean Windows machine with
no loose assets, and a crash leaves a report behind.

Localisation is the one item here a game can ship without, in one
language. It is listed because adding it after the UI is written costs
far more than before.

### Phase 3. One story

Small, and best done in the merge-back PR's wake so `pyguara` lands
telling the truth about itself.

1. **wgpu becomes the default `display.backend`** (#406; no GPU raises
   `NoGraphicsAdapterError`, never a silent fallback, the user's call). pygame stays as the
   reference renderer the pixel tests hold wgpu to, selected by name.
   Then decide whether `pygame-ce` can become an extra.
2. **A public way to reach services.** `app.container` exists; fix
   `main.py`, then decide the one sanctioned pattern for a scene
   (constructor injection or `self.container.get`) and make the demos
   agree. An ADR, since it touches the DI container.
   *Done: ADR 0012. Scenes use `self.scene_manager`, `ui_manager`,
   `input_manager` and `application`, with `self.container.get(T)` as the
   escape hatch; `main.py` and the tests use `app.container`.*
3. **Rewrite the README** from the code: backends, Studio in place of the
   F12 editor, working links, an install line that is true. *Rewritten
   before the merge; its fork-era lines (banner, clone line, default
   renderer, where CI runs) corrected after it.*
4. **One status word** across `AGENTS.md`, README and the classifier.
   *Done: "alpha, 0.9.0" in all three.*

**Done when** a new reader's first ten minutes with the README contain
no statement the code contradicts.

### Phase 4. The first hour

| Item | What | Size |
| --- | --- | --- |
| **`pyguara new <name>`** | A project that runs: `pyproject.toml`, a scene, config, an assets folder, `AGENTS.md` from `pyguara studio instructions`. No `sys.path` edits. **Done** (#456) | M |
| **A one-call entry point** | `pyguara.run(MyScene)`, with the scene's dispatcher supplied by the engine. The explicit bootstrap stays for those who want it. **Done** (#454, with `Application.quit()` in #453) | S |
| **Demos as installed code** | Drop the `sys.path.append` from every `examples/*/main.py`; run them as modules. **Done** (#455): no demo edits `sys.path`, and the documented script form stays, since the editable install makes both work | S |
| **PyPI release** | 0.6.0 (2026-11-01), 0.7.0 (2026-11-16), 0.8.0 (2026-11-18) and 0.9.0 (2026-12-24) are published. *0.9.0 closed phase 9* | S |
| **Hosted docs with an API reference** | Deploy the mkdocs site; generate the reference from docstrings, which are already there. **Done** (#457, deploy fixed in #451) | M |

**Done when** `pip install pyguara && pyguara new demo && cd demo &&
python -m demo` opens a window on a machine that has never seen the
repository.

### Phase 5. Authoring

Each is its own issue and none blocks a release.

- Aseprite import into the animation system (#37, #53). **Done** (#462).
- Studio's config editor and resource browser (#330). **Done** (#463, #465).
- A frame profiler overlay that works in a shipped build. **Done** (#461).
- The input production layer (#73) and audio production layer (#72),
  when Reclaimer's plan asks for them.

### Phase 6. One Rust engine, with Python as its interface

**Direction, decided by the user 2026-11-14:** the engine's backend is a
unified, optimised Rust core, and Python is the interface a game is
written in. Whatever in the backend is better in Rust is replaced,
whether it is Python today or someone else's C.

This goes further than ADR 0003, which made Rust "an accelerator, not a
rewrite" and kept a Python twin of every native subsystem.
`docs/adr/0011-one-rust-engine-python-interface.md` supersedes that
position and is the record of this one; read it before building any
item below.

#### Where the line already is

| Rust today | Python or third-party C today |
| --- | --- |
| Renderer (wgpu), window, input, gamepads | ECS storage (`EntityManager`) |
| Image decoding, text, audio mixer | Physics (pymunk, C) |
| Network transport, Steam binding | `Vector2` (a `pymunk.Vec2d`, a tuple subclass) |
| Flow field, particles, sparks, flocking, spatial hash | Render system, batcher and render graph orchestration |
| Static-solid sweep (ADR 0009) | Replication and interpolation, AI, animation, tilemap, UI layout |

#### The rule for "what makes sense"

ADR 0004's pricing rule, unchanged: measure the cost, price the port,
and port what pays. Two findings already on record bound it:

- **Bulk state belongs in Rust; one object at a time does not.** The
  columnar spike (ADR 0008) measured bulk work 290x to 1000x faster and
  per-entity reads 4.7x to 9.5x *slower*. A call across the boundary
  costs more than the Python attribute it replaces.
- **So the unit to move is a system and its data together**, never a
  type that Python then touches per entity, per frame.

What stays Python by design: scenes, the service registry, events, the
UI builder, the gameplay kits, Studio and the CLI. That is the interface.

#### The work, in dependency order

| Item | What | Why it makes sense | Size |
| --- | --- | --- | --- |
| **6a. Retire the Python stores** | The five two-store subsystems keep only their Rust implementation, one at a time. Each parity suite is converted to golden vectors first, not deleted (ADR 0011, Decision 3). **Done:** the flow field, sparks, particles, flocking and `SpatialHash` (#468, #470, #471, #475, #476); `native_acceleration` and `PYGUARA_NO_NATIVE` removed and the extension required (#478) | The wheel always ships the extension; the twins cost five parity suites and a second implementation of every change | M |
| **6b. pygame becomes an extra** | wgpu is the default (phase 3); `pip install pyguara` no longer pulls pygame; the software renderer is `pyguara[pygame]` and stays in `dev` as the pixel reference. **Done** (#467) | The wgpu path already runs with pygame unimportable | S |
| **6c. Replication in Rust** | Snapshot interpolation of replicated fields moves beside the transport. **Done** (#479): 2.6x at 200 entities, 2.9x at 500, below ADR 0004's 5x bar and landed by the user's call; 6g is what clears it | The plan names it the largest engine cost on a guest's machine | L |
| **6d. Batched drawing** (workstream 2) | A scene hands over arrays of shapes in one call. **Done** (#480): `pyguara.graphics.primitives`, 9.1x at 4000 rectangles, frames byte-identical to one call each | 0.4 us of Python per primitive is the frame's largest drawing cost on wgpu | M |
| **6e. Physics on Rapier** | A second `IPhysicsEngine` in the crate, then the default; pymunk retired. **Done:** the backend and its parity (#482-#486), the default (#492), pymunk's engine retired in the same release (#494; ADR 0011 amended). The pymunk *package* went with 6f | Removes the last third-party C engine, gives cross-machine determinism (rollback netcode), and is what unblocks 6f | XL |
| **6f. `Vector2` in Rust** | A PyO3 value type in place of the `pymunk.Vec2d` subclass, if the tuple-compatibility audit comes back cheap; otherwise a tuple subclass of the engine's own. **Done** (#496): the audit came back cheap (six call sites and the tests that pinned tuple-ness); the PyO3 class is in, and the pymunk package is gone | Only possible after 6e: pymunk's C layer accepts tuples and nothing else (ADR 0003, finding 1) | L |
| **6g. Columnar components** (workstream 7) | Component data that systems consume in bulk lives in Rust columns. **Postponed (the user's call, 2026-11-18):** sprites drawn from columns meet ADR 0008's criterion 1 (#498, 1.7 ms against 51 ms at 20,000), but no demo and not Reclaimer draws sprites through `Scene.render`, so wiring columns into `EntityManager` would gain nothing measurable today and would make per-entity reads 3.5x slower. Resume when a game draws thousands of sprites that way, and measure that game before and after. **Dropped 2026-11-24:** Correição met that condition, and hordes go to a native swarm instead (ADR 0013). **Back 2026-12-22 as a table beside the ECS**, not inside it (ADR 0014) | The foundation the remaining ports stand on; first consumer is 6d | XL |
| **6h. Pure pixel goldens, pygame dropped** | The wgpu pixel tests compare against golden images, as the render-graph tests already do. **Not doing (the user's call, 2026-11-17):** the software renderer stays as the `pygame` extra, for machines with no usable GPU (an old integrated chip without DX12, Vulkan or OpenGL 3.3, some VMs and remote sessions), so pygame stays in `dev` to test it and the pixel tests keep comparing against it | Removes pygame from `dev` too. Only once nothing but tests needs it | M |

**6e and 6f are one decision.** A Rust `Vector2` cannot be passed to
pymunk, so it either waits for Rapier or pays a conversion on every
physics call. And 6f is worth less alone than it looks: today's add
costs about 290 ns and a PyO3 call still costs 50 to 100 ns, so expect
perhaps 3x on a single operation. It touches about 1,080 uses in
`pyguara/` and 3,660 in tests and demos, all of which may rely on it
being a tuple. Its value is that it stops every position in the engine
depending on a physics library.

**6e must reproduce what pymunk does before it replaces it:** joints,
queries, triggers, collision events and the swept character mover, held
by the existing physics tests run against both backends. Rapier will not
settle a stack identically, so any replay or golden frame containing
rigid bodies changes once.

**Done when** `pip install pyguara` installs no pygame and no pymunk,
one implementation exists of each backend subsystem, and a game written
against the Python interface before phase 6 still runs.

#### Decisions that go with it

1. **The DI container** becomes a typed service registry: see
   `docs/adr/0010-the-container-is-a-service-registry.md`, **status
   proposed**. It subsumes phase 3's item 2 and shares the scene
   constructor change with phase 4's one-call entry point, so the three
   land together. It is Python by design and independent of the items
   above.
2. **Process history** (`REFACTOR_STATE.md` and the rest): archived
   under the tag `archive/pre-alpha-history`, its method kept as
   `docs/guides/contributing.md`; see `repo_cleanup_plan.md`.

### Phase 7. Hardening before launch

From an external review of 0.8.0 on 2026-11-18, checked against the code
the same day. What it raised that this roadmap already answers is left
where it was: #402 (its checklist now names relay traversal and recovery
under packet loss), columnar components (6g, postponed), the desktop
ceiling, and API stability, which waits for a team outside the project.

| Item | What | Size |
| --- | --- | --- |
| **Unsafe audit** ([#503](https://github.com/Wedeueis/pyguara/issues/503)) | Every `unsafe` block in `steam.rs` and `mixer.rs` documented and checked; Steam-sourced lengths and layouts bounds-checked, each finding a hostile-input test first. **Done** (#516): offsets checked against the SDK headers, four defects fixed against a fake `steam_api`, `mixer.rs` clean, `// SAFETY:` comments enforced by Clippy in CI | M |
| **No-GPU message** ([#504](https://github.com/Wedeueis/pyguara/issues/504)) | A native dialog when a windowed build dies at startup, and one supported way for a game to opt in to the software renderer. The engine still never falls back on its own. **Done** (#518) | M |
| **Studio out of builds** ([#505](https://github.com/Wedeueis/pyguara/issues/505)) | `pyguara build` excludes `pyguara.studio` by default; the runtime survives its absence. **Done** (#508) | S |
| **Two measurements** ([#506](https://github.com/Wedeueis/pyguara/issues/506)) | The swapchain copy's cost per frame, and physics at 1, 2 and 4 substeps. Change either only on the numbers. *Measured 2026-11-19: the copy is 94/152 us at 1080p/1440p on an RTX 3050, so no direct path; 4 substeps stay, since joints need them and Reclaimer never steps the solver. Open: the copy on a real integrated GPU* | S |

**Large files** are split when work next touches them, not on their own.
**Done**: `studio/ops/builtin.py` by operation domain, and, after the December
audit, `gpu.rs`, `bootstrap.py`, `application.py` and `resources/manager.py`
by concern.

**Done when** the four issues are closed, and a build on a machine with
no usable GPU says why it cannot start. *Done except #506's integrated-GPU
measurement, which needs the hardware.*

### Phase 8. The rest of the tracker, in order

Agreed with the user 2026-11-22, from every open issue. Ordered by what a
professional game needs, then by how little each needs decided by the
user. Where an issue left a choice open and the repository already
answers it, the choice is made in the PR and logged under `## Decisions`.

**Tier 1. What shipping a game needs**

| Order | Issue | The decision taken |
| --- | --- | --- |
| 1 | No-GPU message and opt-in fallback ([#504](https://github.com/Wedeueis/pyguara/issues/504)) | The message comes from `pyguara.crash`, so it works when the extension does not load: `MessageBoxW` on Windows, `osascript` on macOS, `zenity` or `kdialog` on Linux when present, stderr otherwise. The fallback is `display.software_fallback`, a bool since pygame is the only software renderer, off by default, so the engine still never switches on its own; `pyguara build` is unchanged, as it already bundles pygame whenever it is importable. **Done** (#518) |
| 2 | Windows version resource ([#354](https://github.com/Wedeueis/pyguara/issues/354)) | Unblocked: CI now has a Windows job, which checks the generated file. **Done** (#519) |
| 3 | Reason codes on session ends ([#447](https://github.com/Wedeueis/pyguara/issues/447)) | A `code` enum beside `reason`, which stays as the English fallback. **Done** (#520) |
| 4 | Fit one line to a width ([#448](https://github.com/Wedeueis/pyguara/issues/448)) | Reclaimer's `draw_fitted`, as `fitted_size` in `pyguara.ui.text_layout`. **Done** (#521) |
| 5 | The game language from Steam ([#446](https://github.com/Wedeueis/pyguara/issues/446)) | Tested against the fake `steam_api`; the real client is checked in #402. **Done** (#522) |

**Tier 2. What a professional developer expects**

| Order | Issue | The decision taken |
| --- | --- | --- |
| 6 | Reload a system's code while running ([#512](https://github.com/Wedeueis/pyguara/issues/512)) | Dev only and opt-in; only modules that define nothing but systems; a failed reload keeps the old system and reports. **Done** (#523), differently from what was agreed: the live system's class is swapped, so its state is kept, and `on_reload()` runs instead of `on_enter`, which would duplicate the scene's entities |
| 7 | Replay library and scrubbing ([#58](https://github.com/Wedeueis/pyguara/issues/58)) | The library API first, after checking a flock replay reproduces; scrubbing joins the profiler overlay. **Done** (#524, #526, #529) |
| 8 | Atlas trimming and pages ([#61](https://github.com/Wedeueis/pyguara/issues/61)) | Trimming, with the trim offset in its own field since `original_size` already means the source size, and non-square and multiple pages; build versioning and cross-compiling stay out. **Done** (#527); #61 stays open for its other items |

What these tiers left waiting for a trigger is phase 9.

**Needs a person or hardware:** the Steam playtest (#402), audio on a
Linux desktop and a window on a Mac, the present copy on an integrated
GPU (#506), native speakers for the nine translations, and Nuitka (W29)
if Reclaimer wants it.

**Done when** tiers 1 and 2 are closed. *Done 2026-11-23: tier 1 by #518 to #522, tier 2 by #523 to #529.*

### Phase 9. Hordes, and the production layers

Agreed with the user 2026-11-23. Phase 8 left six issues "waiting for
their trigger", a game that needs them. That is too passive for an
engine meant to run hordes of enemies: the production layers are what a
professional engine has anyway, and the performance items need a
measurement, not a game. So the engine builds its own trigger, a horde
demo, and the rest is built now.

**The trigger, first**

| Order | Item | What |
| --- | --- | --- |
| 1 | **Horde demo** | A capstone in `examples/`: a scrolling world, 1,000 to 10,000 enemies spawned off screen from prefabs, flocking and colliding, animated, the camera following the player. With a frame-time breakdown at 1k, 5k and 10k, recorded in `docs/guides/performance.md`. It is the measurement items 2 and 3 are decided on |
| 2 | **Visibility culling** ([#161](https://github.com/Wedeueis/pyguara/issues/161)) | Measured on the demo, where a survivor camera leaves much of the horde off screen. Lands only on a before and after number |
| 3 | **A native swarm** (ADR 0013), replacing 6g | Correição's profile showed per-entity work is the cost. Columns inside `EntityManager` were designed and dropped (ADR 0008, closed). A native swarm, with an opt-in neighbour cap and simulation level of detail, takes the horde instead, in seven measured increments. **Criterion 1 met 2026-11-24:** Correição at 10,000 ants ticks in 8.4-9.2 ms, against 61.8 before. The neighbour cap was measured slower and dropped. Promotion and adoption (increment 7) are built; ADR 0013 is done |

**The production layers, alongside**

| Order | Issue | What |
| --- | --- | --- |
| 4 | Prefab production layer ([#51](https://github.com/Wedeueis/pyguara/issues/51)) | Spawn tables, variants, schema migration; the demo spawns through them. **Done** (#549 to #552, #556, #557, #559 to #561) |
| 5 | Resource dependency graph ([#272](https://github.com/Wedeueis/pyguara/issues/272)) | After #51, whose prefabs are the first resources to depend on others. **Done** (#562, #563) |
| 6 | Audio production layer ([#72](https://github.com/Wedeueis/pyguara/issues/72)) | Sound variation on a cosmetic stream, interactive music, ducking. **Done** (#569, #572) |
| 7 | Input production layer ([#73](https://github.com/Wedeueis/pyguara/issues/73)) | Buffering, hold, tap, double-tap and chords, local co-op joining. A change to `events/` is asked first. **Done** (#573 to #576), with no change to `events/` |
| 8 | The rest of the asset pipeline ([#61](https://github.com/Wedeueis/pyguara/issues/61)) | Denser packing, namespaced input, richer metadata, a watch mode. **Done** (#577, #579, #581). Rotated packing and #61's `pyguara build` items moved to #583 |
| 9 | Non-square tiles ([#346](https://github.com/Wedeueis/pyguara/issues/346)) | A `(width, height)` tile size through the tilemap model and its collision merge. **Done** (#566) |

**Done when** the horde demo runs 10,000 enemies with its frame time
measured and recorded, culling and the swarm are each landed or dropped on that
measurement, and issues 4 to 9 are closed. *Done 2026-12-22: the demo is Correição (#537), culling landed (#535) and the swarm replaced 6g (#541 to #547).*

### After phase 9

- **The 0.9.0 revision** (2026-12-22): `engine_assessment_0_9.md` reviewed the engine,
  and its table "What was done about it" says what was fixed before the tag.
- **The December audit** (2026-12-26): nineteen issues, #592 to #610, from a second
  review of the code at 0.9.0. **Done** (#611 to #632).

What is open is the list under phase 8's "Needs a person or hardware", #583, and #53.

## What is not in this roadmap

- Web, mobile and console targets. wgpu leaves the browser door open,
  but Python does not walk through it cheaply.
- A second maintainer. The roadmap can make the engine easier to join
  (phases 3 and 4); it cannot staff it.
- What `next_engine_plan.md` excludes and this still does: 3D, visual
  scripting, a custom physics solver, Rust ports of gameplay kits.
  **A Rapier backend is no longer excluded**; it is 6e.
- A rewrite of the Python interface. Phase 6 changes what is underneath
  it.
