# Changelog

All notable changes to PyGuara will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- **`pyguara.graphics.isometric.IsometricGrid`** (#582): isometric projection for a square grid with height, with drawing order, picking and the columns that hide a tile.
- **Aimed particles** (#591). `ParticleSystem.emit` takes a `direction`, `aligned`, a `delay`, `fade_in`, `fade_out` and a `source_rect` to cut from a sheet. `spawn` starts particles with values of their own, `batches` returns what `render` would draw, and `clear` removes them all.
- **`pyguara.resources.DataSection`** (#591) reads a JSON file strictly. A mistake raises `DataError`, naming the file and the field.
- **`Coroutine.finish()`** skips to the end of a sequence, and a bare `yield` returns the seconds that have passed (#591).
- **`create_from_bytes(..., smooth=True)`** makes a texture with linear filtering (#591).
- **Saves** (#611): sets, frozensets and enums can be saved, and sets come back as sets. `LoadStatus.TOO_LARGE` and `SaveTooLargeError` report a file over the size limit, 256 MiB by default.
- **`pyguara.pyguara_core_rs.__version__`** (#612), also in `native.status()`. `native.describe()` reports an extension built for another version.
- **Scenes and events** (#614, #625, #629): `Scene.has_camera`, `TransitionManager.cancel()`, and `EventDispatcher.has_subscribers()` and `is_delivering()`. `IEventDispatcher` now lists `subscribe_once`, `has_subscribers`, `is_delivering`, `dispatch_after`, `cancel_delayed`, `advance` and `get_history`.
- **Input** (#615, #617, #622): `InputManager.just_pressed()`, `just_released()` and `let_go()`; `motion` and `modifiers` on `OnMouseEvent`; `GamepadAxisEvent.consumed`; and `MOD_SHIFT`, `MOD_CTRL`, `MOD_ALT` and `MOD_GUI` in `pyguara.input.keys`. The Command/Windows key is reported among an event's modifiers.
- **A replay can tell where it diverged** (#615): `checksum` for `start_recording()` and `load_replay()`, `replay.world_checksum()` and `ReplayControls.diverged_at`.
- **Physics** (#616): `Joint.axis`, `ratio` and `motor_speed`, with `create_gear_joint()` and `create_motor_joint()`. `overlap_box()` takes `layer` and `moving`, `CharacterMover`'s methods take `layer`, and `layers_collide()` answers for two layers.
- **Shapes have constructors** (#625): `Collider.box()`, `circle()`, `capsule()`, `polygon()` and `segment()`, and `TriggerVolume.box()`, `circle()` and `polygon()`.
- **Rendering** (#617, #626): `Window.scale_factor`, `FramebufferManager.declare(scale=...)` for a buffer that is a part of the viewport's size, and `LightingSystem.occluders_on_screen(within=...)`.
- **An area of interest for each player** (#628): `Interest`, and `Replicated.everywhere` for what everyone sees.
- **Networking** (#618): `ReplicationHost.close()`, `PredictionClient.failed`, `PredictionClient(max_repeat_ticks=)`, `CommandSchema.fingerprint()`, and an optional `signature` on a custom `FieldCodec`.
- **Studio** (#619): working keyboard shortcuts, Play and Stop in the Run menu, and a warning before a save would drop components it could not read. `pyguara studio ops` and `pyguara studio mcp` take `--register MODULE`, for a game's own components.
- **`pyguara atlas --extrude`** (#619), 1 by default, repeats a sprite's edge pixels into its padding, so a scaled or turned sprite shows no seam.
- **`pyguara atlas --rotate`** (#640) packs a sprite on its side where that fits better, and saves about a page in twenty on large sets. `AtlasRegion.rotated` and `AtlasRegion.size` describe such a region; a `Sprite` or a `TableView` shows it upright.
- **`pyguara run`, `pyguara doctor` and `pyguara dist github`** (#641): start a game with settings for that launch alone, check what a machine lacks, and write a workflow that builds the game on Windows, macOS and Linux.
- **Builds** (#641): `pyguara.build_info()` returns the version, commit and time of a built game, and crash reports include them. `pyguara run --record-assets` and `pyguara build --check-assets` find the assets a build would leave out, and `pyguara build --splash` shows a picture while a `--onefile` build unpacks.
- **`debug.hot_reload`** (#641) turns on asset and code hot reload from the configuration.
- **Audio** (#620, #628): `pause_bus`, `resume_bus` and `is_bus_paused` on `IAudioSystem`, the first two also on `AudioManager`; `play_sfx_at_position(..., spatial=)`, how one sound fades with distance; and `mixer.music_missed`.
- **Resources and prefabs** (#621, #628, #629): `ResourceManager.source_files(name)`, `ResourceManager.cached(path)` for a resource that is already loaded, and `assets.region(path)` for where a file's bytes lie on disk, inside a pack or not. Prefab fields can be of type `Rect`, and a prefab's `tags` are put on the entity it makes (#639).
- **UI** (#622, #624): `UIManager.dispose()` and `screen_size`; `UIElement.click_target()`, `takes_clicks`, `contains()` and `place()`. `LayoutConstraints.keep_aspect_ratio` takes effect.
- **Plural rules for every language Steam offers** (#622), with `register_plural_rule()` and `Translator.off_change()`.
- **Polygons and polylines drawn in a map editor** become colliders and triggers (#623), through `TriggerVolume.points`.
- **AI and scripting** (#623): `Blackboard.delete()`, `CooldownNode.clear()` and `remaining`, `TileLayer.has_turned` and `WaitInstruction.begin()`. `pyguara.scripting` exports every wait class and helper.
- **`ConfigManager.adjust()` and `CharacterMover.fits()`** (#624).
- **`pyguara.common.codec`** (#625): `encode()`, `decode()` and `ValueCodec`, the one codec that prefabs, scene files, the configuration and Studio now share.
- **`DIContainer.register_factory()`, `ComponentRegistry.child()`, `SpatialHash.clear()` and `CharacterBody.remainder`** (#625), and more exports from `pyguara`, `pyguara.ai`, `common`, `events`, `ecs`, `physics`, `graphics.pipeline`, `graphics.fonts` and `kits.platformer_movement`.
- **`pyguara.columnar.Points`** (#627), positions indexed once and passed to `near()` many times. A `TableView` takes an `IntEnum` as `frame`.
- **For engine work:** `create_headless_container()` in `pyguara.application.bootstrap` (#619), and `make test-rust`, the unit tests of the Rust crate (#620).

### Changed
- **Upgrading from 0.9.0:** a few changes can make a working game raise, look or sound different; the entries below have the details. **Scenes:** `Scene.camera`, `render_system` and `prefab_factory` raise before the scene has them, and `Phase`'s values moved. **Drawing:** `GraphicsDevice.run()` overwrites its output, sprites at equal depth are grouped by texture, and `Color` cannot be changed in place. **Physics:** `apply_force()` is four times stronger at the default substeps, and a `SLIDER` joint moves along its `axis`. **Sound:** the configured volumes now apply, so a game that never set them is quieter. **Input:** an `ANALOG` action needs a `GamepadAxis` or a `GamepadButton`, not a bare number. **Maps:** LDtk entities move to where the editor shows them. **Data:** a file name that two folders share raises, and a prefab inherits its parent's children and tags. **Networking:** the protocol is version 4, so a host and its clients must be updated together. **Kits:** `PackMember.dog_id` is `member_id`, and `generate_wfc()` gives another grid for the same seed. **Builds:** `pyguara build -a data/levels` puts the folder at `data/levels` in the bundle, not at `levels`. **Moved:** `pyguara.graphics.atlas` is `pyguara.resources.atlas`, and `pyguara.physics.debug_draw` is `pyguara.graphics.collider_debug`.

#### Scenes, ECS and the application
- **Breaking: `Scene.camera`, `Scene.render_system` and `Scene.prefab_factory` raise `SceneNotReadyError`** before the scene has them (#625), where they were `None`. Ask `Scene.has_camera` instead of comparing with `None`.
- **Breaking: `Phase.LOGIC`, `PHYSICS`, `POST` and `PRESENTATION`** are 500, 900, 1000 and 1100, where scenes run those things (#616). They were 400 to 700. `use_lighting()` runs at 1100.
- **Breaking: `Transform` and `Entity` have `__slots__`** (#627), so they take no attributes of your own. Use a component.
- **Breaking: `EditorInputSink` and `StepHook` are in `pyguara.application.protocols`** (#629). `pyguara.application.application` still has the names.
- `SceneManager.push_scene()` raises `ValueError` for a scene already on the stack, and an exception while a scene exits is logged while the rest of the exit runs (#614).
- Attaching a `ChildOf` whose owner is missing, or would own itself, raises. The clone of a parented `Transform` is a root at the same world position (#614).
- Log events are delivered with the queue, one step later, instead of at once (#614).
- A query keeps to what it asked for until an entity's turn comes. One that was disabled meanwhile (#644), or whose components no longer fit `without` or `any_of` (#643), is skipped.
- Each application has its own `ComponentRegistry` (#625). It has everything in the one `get_component_registry()` returns; what is registered on it stays with it.
- An unknown key in a nested configuration object is reported and ignored (#625). `display.fps_target = 0` is valid and means no cap (#624).

#### Graphics
- **Breaking: `GraphicsDevice.run()` overwrites its output by default** (`blend="replace"`) (#613). A pass that draws over what is there must pass `blend="alpha"`. A shader's `input_sampler` clamps at the edges instead of repeating.
- **Breaking: sprites at equal layer, sort group, depth and material are grouped by texture** (#626). Give sprites that overlap different depths if one has to be in front.
- **Breaking: `Color` is immutable and hashable** (#616). Use `with_alpha()` or build a new one.
- **Breaking: `pyguara.graphics.atlas` is `pyguara.resources.atlas`, and `pyguara.physics.debug_draw` is `pyguara.graphics.collider_debug`** (#629). `from pyguara.graphics import Atlas` works as before. `GraphicsDevice` is a Protocol, so a device need not inherit from it.
- A `DIRECTIONAL` light covers the whole screen, and its `radius` is not read (#613).
- Bloom fades in from its threshold, so pixels just past it glow less (#613), and is computed at half the screen's width and height (#626).
- `Camera2D` smoothing does not depend on the frame rate; at 60 frames a second it is slightly slower. `CameraShake.frequency` sets how many times a second the view is thrown a new way, must be positive, and the shake moves smoothly between throws (#617).
- `Sparks` and `ParticleSystem` move alike at any frame rate (#627), so effects tuned on a display that is not 60 Hz look different. A `drag` that is not from 0 to 1 raises `ValueError` (#591), as a negative `damping` does.
- A framebuffer created with an explicit `width` or `height` keeps it when the window is resized. `IRenderer.clear` honours the colour's alpha on the wgpu backend (#617).

#### Physics and movement
- **Breaking: `apply_force()` acts for the whole step** (#616): four times what it was at the default four substeps.
- **Breaking: a `SLIDER` joint moves along `axis` and does not turn** (#616). For limits on distance alone, use `DISTANCE`.
- `OnCollisionPersist` comes once a tick, and its `impulse` is the tick's (#616).
- The movement kits' movers pass through what their `Collider.layer` does not collide with, and through one-way colliders from their open side (#616).
- `collider_bounds()` counts rotation; `character_bounds()` does not (#616).
- **Breaking: `SpatialHash.query_radius` raises `ValueError` for a negative radius** (#627). `SpatialIndexSystem.cleanup()` takes its entities out of the index.

#### Input, UI and replays
- **Breaking: `bind_input()` raises `ValueError` for a bare number on a gamepad with an `ANALOG` action** (#615). Pass a `GamepadAxis` or a `GamepadButton`. Axis bindings are under `InputDevice.GAMEPAD_AXIS`; bindings exported before are converted on import.
- `register_action()`'s `deadzone` defaults to 0, on top of the pad's own, and what is past it is rescaled. `GamepadConfig.deadzone` defaults to 0.2 (#615).
- Replays are written in format 4, `pyguara.replay.types.FORMAT_VERSION`. Older ones still load (#615).
- The arrows and a gamepad move the UI's focus to whatever is straight ahead, even if only part of it is (#591), so a slider at the end of a wide row is no longer skipped.
- A click passes through an element that is not focusable, has no `on_click` and does not set `blocks_pointer` (#622). A custom widget that handles its own presses in `_process_input` should set one of them.
- Nothing below an open modal on `UILayer.OVERLAY` takes input, the HUD included (#622).
- A container honours the size, margin and offset in its children's `constraints`; their `anchor` is ignored there (#622).
- `KeyboardEditable.handle_key` is given `keys.MOD_*` masks, as events carry (#622).
- Steam's `portuguese` is `pt-PT` and `latam` is `es-419`; `Translator.choose` still finds `pt-BR` and `es`. A translation with an invalid format spec, or one wider than 99, is refused when it loads (#622).

#### Audio
- **Breaking: the configured volumes are applied** (#620). A game that never set them is quieter than before, by the defaults: effects at 0.8, music at 0.6.
- `pause_sfx` and `pause_all_sfx` pause the SFX bus alone; use `pause_bus(AudioBusType.MASTER)` to hold everything (#620).
- An `AudioSource` that plays once and starts out of earshot does not start later. `NativeAudioSystem(num_channels=)` is refused outside 1 to 1024 (#620). At most 32 tracks can fade out at once (#628).
- `NativeMixer.close()` and an offline `render()` wait for music that is still being decoded (#639).
- **Breaking: `NativeMixer.play_music` takes sources and levels** (#628), and its `pause` and `resume` take a group (#620). `play` returns `None` when no voice is free. `play_music` and `play_music_layers` on the audio system are as they were.
- **Music is decoded as it is heard** (#628). Four stereo stems of four minutes take 3 MB instead of 353, and are heard after 2 ms instead of 2,010. Decoding while they play takes 0.90% of a core instead of 0.24%.

#### Resources, prefabs and saves
- **Breaking: loading a file name that two indexed folders share raises `AmbiguousResourceError`** (#621). It used to load the one indexed last.
- **Breaking: a prefab inherits its parent's children and tags** (#621). One that extends a prefab that does not load raises `ValueError`; so do a child without a `"prefab"` and a file `PrefabCache.load` cannot parse. `PrefabData` from a `PrefabCache`, and a `PrefabVariant`'s data, are read-only.
- A resource's cache key, and its `path`, is the normalised path, with forward slashes when relative (#621).
- Data of the wrong type in a prefab, a scene file, the configuration or Studio is reported in one wording: "expected ..., got ..." (#625).
- `MigrationManager.migrate` upgrades a copy, and `has_migration_path` returns `False` for a version newer than the current one. Scope names and `user_data_path`'s names must each name a single directory (#611).
- `Table.restore()` raises `ValueError` for a value the column cannot hold as it is, such as 1.5 in an `int` column (#639).

#### AI, scripting and maps
- **Breaking: LDtk entities whose pivot is not the top left move** to where the editor shows them (#623). A game that corrected for it must stop. Collision and map objects follow layer and group offsets.
- A `CooldownNode`'s cooldown survives the end of the tree's run. Call `BehaviorTree.reset()` for an agent that starts over (#623).
- `Coroutine.on_complete` subscribers are told after the sequence's cleanup, and an error in one of them while stopping is logged and not raised (#623).
- Wandering agents draw from the `"steering"` stream of the scene's `RandomService`. A container built by hand must register one (#623).
- `EuclideanDistance.estimate` is scaled by 1.414/√2, to agree with the cost of a diagonal step, so it returns 4.999 for a 3-4-5 triangle (#623).
- `FlowFieldService` and `FlockingSystem` raise `ValueError` for numbers they cannot work with (#612).

#### Networking
- **Breaking: the network protocol is version 4** (#618, #628, #638). A host and a client must both have it; a player on another version is refused with a message naming both.
- **Breaking: a client writes a replicated value once, when it changes, not every frame** (#628). A client system that writes a replicated field keeps what it wrote.
- **Breaking: a game that runs its own network loop** should send `ReplicationClient.take_acks()` and pass messages to `ReplicationHost.handle_message` (#628). The drivers do.
- `UdpTransport.client()` returns a `Transport`. For a host given by name it does not raise if the name is unknown or malformed: `poll()` reports it (#618, #639). Two schemas that differ in a step, a codec or an enum's order no longer have the same fingerprint (#618).
- **Snapshots carry what changed** (#628). With 1,000 entities at rest a client receives 0.001 Mbit/s instead of 2.09, and 0.21 with a tenth of them moving. With all of them moving, a client's frame takes 0.90 ms instead of 3.66, and the host's 1.33 instead of 1.19.

#### Kits, Studio and the command line
- **Breaking: `PackMember.dog_id` is `member_id`** (#624), and so is the parameter of `assign_flanker_vector()` and `flanker_vector_for()`.
- **Breaking: `generate_wfc()` gives a different grid for the same seed** (#624). It propagates further and does not break ties in reading order.
- **Breaking: `kits.progression.take()` raises `ValueError`** for an upgrade that is not eligible, and `mitigation_from_defense()` for a `scaling` that is not positive (#624).
- `PlatformerController.acceleration` and `EXTERNAL_VELOCITY_DECAY` are per sixtieth of a second. At 60 Hz nothing changes. An attack never hits its `attacker` or the entity that owns it (#624).
- **Studio limits what an agent can do** (#619). Outside `auto` it cannot run frames, write files or rewind the history, and in no mode can it approve an edit. Files are reached inside the project only, and `run_frames` is limited to 3600 frames a call.
- `pyguara build --dry-run` writes nothing, and a build's scratch files are in `<output>/.pyguara-build` (#619).
- **Breaking: `pyguara build -a FOLDER` keeps a folder's place below the script** (#641), so a path built from `__file__` is the same in the bundle. A game that looks for `levels` when frozen can pass `--add-data`. A `locales` folder is bundled without being asked.
- `PYGUARA_*` environment variables win over a game's `configure` hook, as they did over the file (#641).

#### Speed

Every number is in `docs/guides/performance.md`.

- **Text comes from a glyph atlas, and the wgpu frame keeps its buffers** (#626). A frame of 200 new labels takes 2.8 ms instead of 426, one of 20,000 sprites with 8 textures mixed takes 50.9 instead of 147.7, and one of 50 shadowed lights takes 4.2 instead of 14.7. Building 200 labels that never change takes 0.6 ms instead of 0.3.
- **Work repeated every tick is done once** (#627). Drawing 5,000 sparks takes 0.18 ms instead of 4.2, a hundred raycasts through 50 bodies take 0.18 instead of 4.9, and a hundred one-shot handlers fire in 0.04 instead of 10.9, or in 0.55 instead of 16.5 when 5,000 others wait for the same event (#643). Table removals, `ease()` and `render_pose` are faster too.
- **`CoroutineManager.update` is linear** in the number of sequences (#623): 1,000 waiting take 0.46 ms instead of 9.7.

### Deprecated
- `StrictComponent` (#625). Derive from `BaseComponent`.

### Removed
- **Breaking:** `NativeMixer.play_music_bytes` and `play_music_layers_bytes`, and `ComponentSchema.apply`, `write_blended` and `ReplicationSchema.payload_size` (#628).
- The network test hook is no longer in the published wheels (#625).

### Fixed
- **Saves** (#611): a short write could replace a good save with a truncated one, and a damaged save was set aside for a backup that could not be used either. `QuickSaver` used a whole core while a write kept failing with `min_interval=0`, lost a value whose flush failed, and could leave one of two simultaneous flushes waiting.
- **The native extension** (#612): a negative or NaN flow-field weight hung the game and filled memory. A malformed Steam message or error could be read past its end, and opening Steam again after a shutdown could crash. The extension could be reported missing to a thread that asked while another was loading it, and was not found in a source tree on macOS and Windows.
- **Lighting and post-processing** (#613): effects showed the previous frame through translucent pixels, and wide lights had a dark middle on some GPUs. A scene without a light map was drawn darker than it is, a removed `AmbientLight` went on lighting its scene, and `use_lighting()` did nothing in a game with a post-processing chain on the world.
- **Scenes, events and the ECS** (#614, #625, #643): entities and components can be created and removed inside a query, and a new entity that takes a removed one's id is not taken for it. A `subscribe_once` handler ran twice if a handler before it dispatched the same event type again. A long frame could skip a scene change, a malformed scene file emptied the world, and closing a DI scope could deadlock. Dictionaries keyed by integers or enums keep their keys through a scene file, and a component needs no `__post_init__` for its `entity` to be readable. Two applications in one process no longer load each other's textures and sounds.
- **Input and replays** (#615, #639): gamepad input was never recorded, and live pads played into replays. Losing the window's focus during a replay could let go of a key the recording held. Holds and sticks stuck after a context change or an unplugged pad.
- **Physics and animation** (#616, #638, #639): joints let their bodies fall for a tick before they held. An off-centre force went on turning its body on every later step, and a body disabled inside a trigger never left it. What `on_complete` set on a tweened property was written over, a `Timeline` started again from there did not play, and a tween stopped before its first update left its transform interpolating.
- **Rendering** (#617): GPU errors and a lost device raise `RuntimeError` instead of panicking. Compiled shaders, fonts, glyphs and unreleased buffers no longer accumulate, and a frame that drew an image is freed without the garbage collector. An editor's view override no longer changes where the game's camera goes, the pygame renderer no longer shears an unevenly scaled, turned sprite, and minimising a window no longer resizes the render targets to zero.
- **Text and particles** (#591, #627): letters that reach below the line, such as g and y, lost their lowest row at some sizes. The fire, smoke and sparks presets rise and the rain preset falls; they drifted sideways. `Sparks(0)` and `ParticleSystem(0)` stopped the game at the first burst.
- **Networking** (#618, #632): a client that ran far ahead of the host jumped to the wrong place when it came back, and joining a Steam game again after a crash hung or lost messages. A game using `UdpTransport` on Windows could crash with an access violation when a datagram arrived as the network thread's wait ran out.
- **Studio** (#619, #630): undo, save and open are refused while playing, Pause and Step no longer run the game with no copy to restore, and Stop returns to the scene that was played. Panels and gizmo follow a scene switch, and Open, Add Component and the Inspector's `Transform` and enum fields work. The servers can run frames, capture, save scenes and read resources. On macOS the menus name the Cmd key, the one that works there.
- **The command line** (#619, #634, #641): `pyguara` starts without Pillow. In `pyguara atlas`, half-transparent pixels keep their alpha, and `--incremental` and `--watch` respect `--flat`. `pyguara dist` quotes values in the scripts it generates. `pyguara build` on a package named the program `__main__`, left its assets out, and gave its `__main__.py` a wrong `__file__`. The `--help` of `pyguara new` and `pyguara studio` no longer shows notes for developers.
- **Audio** (#620): the audio thread no longer waits for the game or for music being decoded, and never allocates or frees memory. ALSA's error handler was called with the wrong calling convention, and devices and threads leaked when a mixer was dropped. Music stuck quiet after a duck of depth 0, loops overran at a high pitch, and music could start at an old volume. On the pygame backend, moving a sound lost its import gain and counted the distance twice.
- **Resources and prefabs** (#621, #635): `TextLoader` did not load `.wgsl` files. Textures leaked when one was loaded twice at once or was not of the type asked for. The cache budget could not evict the pages of an atlas, and could evict a part of a resource still being built. Packed files can be read from several threads while packs are mounted or unmounted, and a failed `PrefabFactory.spawn` leaves nothing behind.
- **UI** (#622): Shift and Ctrl did nothing in a text field, and Shift+Tab went forward. Widgets scrolled out of view, hidden, disabled or behind a modal took input, and a stick that moved a menu's focus drove the game as well. Boxes ignored `padding`, and a slider with a readout was off from the pointer and stepped from 0 rather than its least value.
- **Pathfinding and AI** (#623, #639): navmesh paths, A\*, smoothed paths and flow fields are the shortest ones and cut no corner. A `CooldownNode` lost its cooldown whenever the tree finished a run, an event posted from a transition predicate was matched twice, and `SteeringSystem` kept wander state for dead entities. A disabled `FlockingAgent` with a very large radius stopped the whole flock with an error.
- **Coroutines** (#623): `stop()` closes the sequence even if a subscriber raises, and `stop_all()` no longer stops half-way. An instruction yielded twice waits twice, and `WaitForSeconds(nan)` raises.
- **Tilemaps** (#623): a layer's `material` and `collision_layer` reach its collision, a Tiled group's offset and visibility reach its objects, and `load_ldtk_level` reads only the level's own file. A tile larger than its cell shows through its neighbour's transparent pixels, and turning a non-square tile while playing no longer crashes.
- **Settings and shutdown** (#624): environment overrides and the software fallback are no longer saved as the player's settings. Shutdown ends scenes and the run before what they use is released. The sandbox handles resizes, focus, the editor and letterboxing as the game does.
- **Kits** (#624): shots, spawn schedules, platformer acceleration and knockback do not depend on the tick rate. Kit systems and effects unsubscribe when they are removed, separation stops at walls, and large Delaunay clouds are fully triangulated.
- **Hot reload** (#624): file watchers stop at once, and asset reload survives a file that is still being saved.
- **The spatial index and tables** (#627): an entity that lost `SpatialTracked`, or was returned to a pool, stayed in the spatial index. A component that is not a dataclass and has `__slots__` was saved empty. Table rows and swarm agents were culled by the camera's own size when drawn into a larger viewport.
- **The documentation** (#634): every page, tutorial and demo is in line with the code, and tilemaps have a page of their own.

### Security
- A hostile host could make a client hold gigabytes before it was admitted, and one player could fill the host's inbox for everyone (#618).
- A crafted save cannot fill memory: one over the size limit is refused (#611).

## [0.9.0] - 2026-12-24

### Added
- **A native error dialog when a shipped game cannot start** (#518). A crash in a build with no console shows the player the error and where the report was written. `pyguara new` projects install the crash reporter.
- **`display.software_fallback`** (#518): a game can choose to start on the software renderer when there is no usable GPU. The engine still never switches on its own.
- **`pyguara build` gives a Windows `.exe` its file details** (#519), with `--game-version`, `--company` and `--copyright`. The version defaults to the game's `pyproject.toml`; with none found there is no resource.
- **`pyguara.net.EndCode`** (#520), and a `code` field on `Refused`, `Left`, `PlayerLeft` and `SessionFailed`, so a localised game can translate why a session ended. `code` defaults to `UNKNOWN`; the engine always sets it.
- **`pyguara.ui.text_layout.fitted_size`** (#521): the largest font size at which one line of text fits a width.
- **`SteamNetwork.game_locale`** (#522): the language the player chose for the game in Steam, from `NativeSteam.game_language`. **`Translator.choose()`** switches to the closest available locale.
- **Reloading a system's code while the game runs** (#523): `Application.enable_code_hot_reload()` and `pyguara.dev.SystemCodeReloader`, development only. A system keeps its state across a reload, and `on_reload()` covers new setup. `SystemManager.add_key()` and `SceneManager.scenes`.
- **`pyguara.replay.ReplayLibrary` and `ReplayEntry`** (#524): list, save, load, rename and delete a game's replays by name.
- **Replay controls** (#526): `Application.replay_controls` (`ReplayControls`) pauses, steps, plays at 0.25x to 8x and seeks a playing replay, with a scrub bar and keys when `visible`. `load_replay(..., restart=)` enables seeking back. `ReplayPlayer.duration` and `ReplayPlayer.timestamps()`.
- **Atlas trimming, fitting and pages** (#527): `pyguara atlas --trim`, `--fit fixed|tight|pot`, a non-square `--size WxH`, and multi-page output when `-m` is given. `AtlasRegion.offset`, `.page`, `.trimmed` and `.center_offset`; `Atlas.pages` and `Atlas.texture_of()`; `AtlasGenerator.pack_pages()`. `ResourceManager.load_atlas` reads every page.
- **`EventDispatcher.cancel_delayed()`** (#529) drops every event `dispatch_after()` is still waiting to deliver.
- `pyguara build --with-studio` keeps the editor in a build (#508).
- `tests/test_layering.py`: the foundation packages may import only each other and the native extension (#513).
- `tools/present_copy_probe.py` and `tools/substep_probe.py` measure the present copy and the substep count (#515).
- `docs/guides/contributing.md`: how defects are found and fixed in the engine (#510).
- **`pyguara.ai.Swarm`, a native pool of flocking agents** (ADR 0013; #541 to #547). Thousands of agents are spawned, killed and queried in batches by id, steer across threads with the same result on any thread count (`threads=`), and steer less often far from a focus point (`set_detail_bands`, `set_detail_focus`). `SwarmLook`, `set_look` and `submit` draw and animate them natively, sorted among sprites; `promote` turns an agent into an entity and `adopt` turns one back. `RenderSystem.submit_batches` draws ready-made batches at a place in the sprite order.
- **`examples/correicao`**, a horde demo and benchmark of up to 10,000 ants (#537, #546), and `tools/horde_probe.py`, which measures it at several sizes. Its raid is a `Swarm`, built from the scene's prefab factory (#559).
- **Spawn tables** (#549): `SpawnTable`, `SpawnChoice`, `load_spawn_table` and `PrefabFactory.spawn`, weighted and seeded picks among prefabs, authored as `.spawn.json`.
- **Prefab schema migrations** (#550): a prefab file carries a schema version, and a `PrefabLoader` with migrations upgrades it as it loads, through persistence's `MigrationManager`.
- **Named prefab variants** (#551): `PrefabVariant`, `VariantLibrary` and `load_variants`, a base prefab plus overrides, multipliers and tags. `VariantLibrary.resolver` makes a variant's name usable wherever a prefab path is.
- **`PrefabFactory.check` and `check_path`** (#557) raise wherever `create` would, without creating anything.
- **Resource dependencies** (#563). A resource loaded during another's load stays cached while that one is, and `reload()` rebuilds what depends on it. `ResourceManager.dependencies_of`, `dependents_of` and `build()`.
- **Rectangular tiles** (#566): `Tilemap(tile_size=(w, h))`, `tile_width` and `tile_height`. `load_tmx` reads maps whose tile width and height differ.
- **Game fonts** (#567, #568). `Font` and `FontLoader` load a `.ttf` or `.otf` through `ResourceManager`, and every renderer's text calls take `font=`. A UI theme names the faces its widgets draw in: `FontScheme.regular`, `bold`, `italic` and `bold_italic`, `text_style` for custom widgets, and `resources=` on `UITheme.load`, `from_json` and `from_dict`.
- **Sound variation** (#569): `SoundVariation`, `AudioManager.set_sfx_variation`, `get_sfx_variation` and `play_sfx_variation`. Several takes of a sound, one picked per play at a varied pitch and volume, from their own random stream.
- **Crossfades, layered music and ducking** (#572): `play_music(..., crossfade=True)`, `play_music_layers`, `set_music_layer` and `get_music_layers`, and `set_sfx_ducking`, `get_sfx_ducking`, `duck_music` and `SfxDucking`, which dip the music while a chosen sound plays. The native backend has both (`AudioCapability.INTERACTIVE_MUSIC` and `DUCKING`); the pygame backend refuses them.
- **Input buffering, held time and gestures** (#573): `InputManager.was_pressed_within`, `consume_press`, `is_held`, `held_for`, and `add_gesture` with `Hold`, `Tap`, `DoubleTap`, `Chord` and `ActionSequence`. They run on an input clock that `Application` advances, so replays reproduce them.
- **Leaving local co-op** (#575): `PlayerRouter.release()` and `PlayerRouter(leave_button=...)` let a player drop out without unplugging.
- **Rebinding from a settings screen** (#576): `InputManager.capture_binding()`, `capturing`, `cancel_capture()` and `BindingCaptureEndedEvent` bind an action to the next key or button pressed. `KeyBindingManager.rebind(..., device_only=True)` and `unbind(action, context, device)` leave other devices' bindings alone.
- **`pyguara atlas` reads `.meta` sidecars** (#579). A sprite's `pivot` and `nine_slice` reach its region, and a spritesheet's frames are packed as regions listed under `sequences`. `AtlasRegion.pivot`, `nine_slice` and `nine_patch`; `Atlas.sequences` and `Atlas.frames(name)`; `TextureMeta.pivot`, `nine_slice` and `SpritesheetMeta.frame_count`.
- **`pyguara atlas --incremental` and `--watch`** (#581). The first skips a build whose files and settings match the last one; the second rebuilds on every change under `-i`.
- **Scenes switch features on with one call** (#587): `Scene.use_physics()`, `use_lighting()` and `load()`, with `Scene.physics_engine` as the scene's own world. A scene's camera updates itself; `Camera2D.follow` takes a `Transform`, and the camera can rotate. `Scene.update` and `on_exit` are optional.
- **Maps drawn and solid** (#587): `TilemapView` and `TileCollision`, for Tiled and LDtk maps, with tileset images, flips, animated tiles, infinite maps, tile collision shapes, opacity, offsets, parallax and live reload.
- **Shadows** (#587): `LightOccluder`, `LightSource.shadows` and `shadow_softness`.
- **Physics shapes and motion** (#587): `ShapeType.CAPSULE` and `POLYGON` colliders, `ExtraColliders`, `RigidBody.velocity`, `angular_velocity`, `linear_damping`, `angular_damping` and `continuous`. `CharacterMover.move(step_height=)`, `CharacterMover.slide()` and `PlatformerController.step_height`; top-down characters slide along diagonal walls. `OnVolumeEnter` and `OnVolumeExit`, and a `TriggerVolume` sees characters without a body.
- **`Sprite.anchor` and `Sprite.additive`, and `display.smooth_shapes`** (#587).
- **Input and windows** (#587): `InputManager.get_vector` and `get_axis`, `consumed` on raw input events, `WindowFocusEvent`, and gamepad navigation in menus. `Window.set_fullscreen`, `set_size`, `set_vsync` and `set_cursor_visible`.
- **The player's data folders** (#587): `pyguara.run(app_name=)` puts saves, settings and logs there. `PersistenceManager.load` says whether a save is missing, damaged or from a newer version.
- **Top-level imports from `pyguara`**, type stubs for the native extension, `examples/lantern` and a guide to moving many things (#587).
- **Tables** (#588, ADR 0014): `pyguara.columnar.Table`, `TableView`, `near`, `promote`, `adopt` and `atlas_frames`, for thousands of simple things with rules of the game's own, beside the ECS. 10,000 take 2.6 ms a frame, against 62 ms as entities. `RowBatch` and the `RowBatchRenderer` capability draw natively placed rows. `examples/boitata`, 10,000 embers, and `tools/table_probe.py`.
- **Atlas images as textures** (#589): `Atlas.image(name)` and `Atlas.images(sequence)` for `Sprite` and `AnimationClip`, and `AtlasTexture.anchor`, the region's pivot as a sprite anchor.

### Changed
- **Upgrading from 0.8.0:** a few changes can make a working game raise or look different. **Placement:** a `Sprite`'s position is its centre (set `anchor=Vector2(0, 0)` for the old corner), and rotation is in radians everywhere physics reads or writes it. **Scenes:** stop calling `update()` on a scene's own `camera`, which now starts at the middle of the window; `scene.physics_engine` is the scene's world, and `container.get(IPhysicsEngine)` is another one; a key or click the UI used no longer reaches actions. **Data:** prefab data that does not fit a field's type, an unregistered component, a missing child prefab, a missing texture or audio file, and an entity id already in use all raise `ValueError`. A prefab's children are destroyed with it. `Tilemap.tile_size` is read-only and raises on rectangular tiles. A `.ttf` or `.otf` loads as a `Font`. `load_atlas` pins the atlas, released with `unload(metadata_path)`. **Assets:** `pyguara atlas` packs subfolders and uses skyline packing, so a rebuilt atlas has new names for nested sprites and a new layout; `--flat` and `--packer shelf` keep the old ones. **Drawing:** sprites no longer clear the frame first, and sprites off camera are skipped unless `Scene.cull_sprites` is off. `games/` is now `examples/`, the root `main.py` is gone, and `pyguara.columnar`'s spike is replaced by tables.
- **`games/` is now `examples/`** (#511). Each demo carries its own `tests/` and a `DESIGN.md`; `make run` takes `DEMO=<name>`. `tools/slice_spritesheet.py` moved into its demo, as `python -m examples.guara_falcao.slice_spritesheet` (#513).
- **A graphics device that cannot be opened raises `NoGraphicsAdapterError`** (#518), as a missing adapter does.
- **Atlas metadata gains `pages`, and `offset` and `page` per region** (#527). Older metadata still loads, and trimming and fitting are off unless asked for.
- **`SystemManager.unregister()` removes a system under every key that reaches it** (#523).
- **Studio's built-in operations are split by domain** under `pyguara/studio/ops/` (#509). `build_registry` and `default_registry` stay in `pyguara.studio.ops.builtin`, and the tool list is unchanged.
- Capture tools and pixel tests boot demos from `PYGUARA_EXAMPLES` when it is set (#514).
- The Rust crate requires a `SAFETY` comment on every `unsafe` block, checked by `make lint-rust` in CI (#516).
- Ruff's docstring rules cover `examples/` and `tools/`, outside each demo's tests (#530).
- **`Scene.render` skips sprites wholly outside the camera's view** (#535). `Scene.cull_sprites` turns it off.
- **`AnimationSystem` is about 25% cheaper a tick** (#536): 10,000 animators take 4.0 ms instead of 5.4. `advance_animators()` advances many in one call.
- **Spawning a prefab is about five times faster** (#549, #560): 4,000 spawns take about 225 ms instead of 1,141, with the stricter validation below included.
- **A prefab's child entities are owned by their parent** (`ChildOf`) and destroyed with it (#556). `PrefabFactory.create` checks the whole child tree first: a missing child, a cycle or a clashing id raises `ValueError` with nothing created, where a missing child used to be skipped with a warning.
- **The application's component registry loads `Texture` and `AudioClip` fields from their paths** (#557), so a prefab naming a missing file fails as it is built. A component that cannot be built raises `ValueError` naming the prefab and the component, with the original error as its cause.
- **`load_atlas` caches the atlas under its metadata path** and pins it per call; release it with `unload(metadata_path)` (#563). Reloading a page rebuilds the atlas, which is now a `Resource`.
- **`Tilemap.tile_size` is read-only and raises on a map whose tiles are not square** (#566). `load_tmx` refuses non-orthogonal maps, naming the orientation.
- **`BlobLoader` no longer claims `.ttf` or `.otf`** (#567). A font loads as a `Font`, whose bytes are `font.data`.
- **`pyguara atlas` packs with a skyline by default** (#581), which needs fewer pages for mixed sprite sizes; `--packer shelf` keeps the old layout. **It takes sprites from subfolders too**, naming each by its path, such as `enemies/goblin` (#577); `--flat` keeps the one-folder scan.
- **`SpritesheetMeta` is a `TextureMeta`** (#579), so a spritesheet sidecar's texture settings, such as `filter`, now apply when the sheet loads.
- **`pyguara new` writes a game to walk around in**, with pictures in `assets/` (#587).
- **Catch-up after a slow frame is capped** (#587), and `Application.dropped_fixed_steps` counts the steps dropped.

### Removed
- **The root `main.py`** (#511). Start a demo with `python -m examples.<name>.main`, or a new project with `pyguara new`.
- The pre-alpha process history, three retired probe tools, two superseded backlog notes and `DEPENDENCY_MAP.md` (#510, #513). All of it is kept in the tag `archive/pre-alpha-history`.
- **Breaking: the columnar spike** (#587, #588). `ColumnarSprite`, `ColumnarTransform`, `ColumnarSpriteRenderer` and the rest of ADR 0008's world are gone; `pyguara.columnar` now holds tables.

### Fixed
- **A scene entered a second time has its engine systems and DI scope** (#528). Going back to a scene, such as the menu from a game, used to leave it without tweens, animation, AI, audio sources and steering. `Application.begin(scene)` no longer exits and re-enters a scene that is already current, and registering a scene twice no longer wires it twice.
- **`pyguara build` no longer bundles `pyguara.studio`** into a shipped game (#508). An error while resolving the editor layer is raised instead of being read as "no editor attached".
- **`NativeSteam` no longer crashes or leaks** when `steam_api` reports more messages than fit its buffer, a null persona name or a null interface (#516). A lobby request whose result cannot be read reports a failure instead of nothing.
- **A replay paused through `ReplayPlayer.pause_playback()` stops the world** (#526), instead of simulating on the wall clock with input swallowed.
- **Rewinding a replay no longer delivers `dispatch_after` events** scheduled before the rewind (#529).
- **Drawing a scene's sprites no longer clears the frame to black first** (#533), so a scene's clear colour, `display.default_color` and the scene beneath a layer show behind its sprites.
- **Prefab data that does not fit a field's type raises `ValueError`** instead of passing through (#552). `Color` fields convert from a dict, a list or hex; `Vector2` needs both coordinates rather than falling back to `(0, 0)`; `X | None` fields convert as `X`; `Transform` rejects unknown keys. A component with an annotation that exists only for type checking still converts its other fields.
- **`EntityManager.create_entity` and `add_entity` raise `ValueError` for an id a live entity already has** (#558). They used to replace it, leaving the old entity in every query.
- **Migrations set on `container.get(PrefabLoader)` apply to the prefabs a scene spawns** (#561). Scenes used to load through a second loader with none.
- **A `.prefab.json` loads as a prefab, not as JSON data** (#562). `ResourceManager` picks the loader by the longest registered suffix.
- **A loader failure during asset hot reload is logged** rather than raised into the frame loop (#563).
- **Destroying an entity removes its `Transform` from its parent's `children`** (#564), and a surviving child becomes a root at its current world position.
- **`TileLayer.collision_rects` no longer returns a merge cached for a different tile size** (#566).
- **`Button` and `BevelButton` draw their label at `fonts.size_normal`**, the size they measure it at, instead of 16 (#568).
- **A native voice ends in the render where its last frame plays** (#572), a buffer earlier than before.
- **An action no longer stays held** after its key is released under another input context, or its pad is unplugged (#573). `PlayerRouter.is_pressed` reads False for a player who left holding a button (#575).
- **`KeyBindingManager.import_bindings` skips a binding whose `code` is not an integer**, with a warning, instead of binding one that never matches (#574).
- **Fixes from the 0.9.0 assessment** (#587): a reused entity id no longer disappears from queries, a system registered during an update no longer runs another twice, and deep ownership chains no longer raise `RecursionError`. A finished scene is freed and its systems stop hearing events. A failed first scene closes the window and the audio. New saves carry the current schema. Hitboxes hit only in their active frames, and walking off a ledge no longer falls at top speed. `AudioSource` works without a `Transform` and honours `max_distance`. Studio's gizmo drags a child where the cursor goes. `make run` names modules that exist.
- **A `Sprite` can show an image of an atlas**, trimmed or not (#589).
- **A scene file naming a missing asset loads without that component**, with a warning, as documented, instead of failing to load (#589).

## [0.8.0] - 2026-11-18

### Changed
- **Upgrading from 0.7.0:** the engine is one Rust core with Python as its interface (ADR 0011), and four things a game may notice change. `pip install pyguara` no longer installs pygame: install `pyguara[pygame]` for the software renderer or the pygame audio backend. The native extension is required, with no setting or environment variable that runs without it. Rapier is the only physics engine: `physics.backend: pymunk` raises `RetiredBackendError`, and Chipmunk's `physics.penetration_recovery` and `physics.sleep_time_threshold` are unknown keys. And `Vector2`'s components are always floats, and it is no longer a `tuple`, though it still equals, hashes, unpacks and indexes as `(x, y)`.
- **Breaking: pygame is an optional extra.** `pygame-ce` is no longer a dependency. Without `pyguara[pygame]`, choosing `display.backend = "pygame"` or the pygame audio backend raises `MissingExtraError` at startup. `create_headless_application()` uses `NullInputBackend`, which reports no gamepads.
- **Breaking: the native extension is required**, and every wheel ships it. `FlowFieldService`, `Sparks`, `ParticleSystem`, `FlockingSystem` and `SpatialHash` run in Rust only: their `accelerate=` argument and `accelerated` property are removed. `pyguara.native.status()` returns `loaded` and `source`, and Studio's `project_overview` and crash reports name the extension's location.
- **Breaking: Rapier is the physics engine.** It covers everything the pymunk backend did, including every joint type, one-way platforms, sensors, collision events, every query, and `CharacterMover` and `TopDownSystem` moves, which run natively and end exactly where the Python loop does. Rigid-body stacks settle differently from Chipmunk's, so replays and golden frames containing them change once. See `docs/physics/simulation.md`. A `max_force` on a joint other than a motor is refused. Bootstrap logs the engine and its substep count.
- **Breaking: `Vector2` is a native value type.** Its components are always floats, and a non-number raises `TypeError` at construction. Arithmetic is 3 to 8x faster, reading `v.x` 1.6x faster, and unpacking `x, y = v` 1.7x slower. Flocking ticks are 1.2 to 1.36x faster and the sprite batcher 1.3x. See `docs/guides/performance.md`.
- **Breaking: `Renderable` requires `flip_x` and `flip_y`.** A game's own renderable class must define both.
- **`SpatialHash` no longer rebuilds its grid on every write.** A loop that alternates `insert` and a query is about 20x faster at 4,000 keys.
- **A network guest blends replicated state natively.** At 200 moving entities, replication costs 0.26 ms a frame instead of 0.68.
- **Eight packages under `pyguara/` are regular packages** with an `__init__.py` (`common`, `graphics.backends`, `graphics.pipeline`, `physics.backends`, `audio.backends` and three below them). Imports are unchanged.
- **The demos no longer edit `sys.path`.** They rely on the editable install, and also start as modules, `python -m games.<name>.main`.

### Removed
- **Breaking: the pymunk physics engine and the `pymunk` dependency.** `PymunkEngine`, the native static-solid mirror and `tools/preflight_pymunk_vector.py` are gone.
- **Breaking: the native/Python store switch.** `PerformanceConfig.native_acceleration`, the `PYGUARA_NO_NATIVE` environment variable, and `pyguara.native.NativeAcceleration`, `configure`, `resolved` and `in_use`.
- **Breaking: `pyguara.graphics.components.Particle`.** The particle pool has no per-particle objects.
- **Breaking: `Vector2.get_length_sqrd`, `get_dist_sqrd`, `count` and `index`.** Use `length_squared` and `get_distance_squared`.

### Added
- **`pyguara.run(MyScene)`**, a whole entry point in one call. It takes a scene or a `Scene` subclass, plus the `configure`, `register_sections` and `setup` hooks. A `Scene` no longer needs a name or an event dispatcher: the name defaults to the class name, and the engine supplies the application's dispatcher.
- **`pyguara new <name>`** creates a project that runs: one scene, an entry point on `pyguara.run()`, a `pyproject.toml`, an assets folder, and `AGENTS.md` for coding agents. `cd <name> && python -m <package>` starts it.
- **`Application.quit()`** ends the loop once the current frame is done and dispatches `QuitEvent`. From a scene, `self.application.quit()`.
- **A frame profiler for shipped builds.** `debug.enable_profiler`, or `Application.enable_frame_profiler()`, shows how long each phase of a frame took: wait, input, events, fixed, update and render. `profiler.stats()` gives the same as numbers.
- **`pyguara.graphics.aseprite.load_aseprite()`** imports an Aseprite sprite sheet export as textures and one `AnimationClip` per tag, keeping direction, repeat count and each frame's duration. `AnimationClip.frame_durations` holds seconds per frame for a clip whose frames differ in length.
- **`pyguara.graphics.primitives.draw_rects`, `draw_circles` and `draw_lines`** draw an array of primitives in one call. On wgpu, handing over 4,000 rectangles takes about 9x less time, and the frame is identical to drawing them one at a time. `PrimitiveArrayRenderer` is the capability protocol, and `WgpuRenderer` implements it.
- **Studio: a Config panel and a `config` operation** (`get`, `set`, `save`), and **a Resources panel and a `resources` operation** (`list`, `preview`, `spawn`, `reload`), both undoable and journaled (#330). `ConfigManager.check_setting()` says why a value would be refused, and `ConfigManager.pinned_by()` names the active profile that owns a setting.
- **`pyguara.physics.create_physics_engine(config)`** builds the engine the configuration describes, for a game's own physics worlds.
- **`pyguara.columnar.render`**: `ColumnarSprite`, `ColumnarTransform` and `ColumnarSpriteRenderer` draw a columnar world's sprites in one native call per frame. Building a 20,000-sprite frame takes 1.7 ms, against 51 ms through the object path. This is a spike beside the ECS (ADR 0008), not wired into it.
- **An API reference on the documentation site**, generated from the docstrings: one page per public module.
- **`PYGUARA_WINDOW_SYSTEM=x11|wayland`** chooses the Linux window system, and the window logs which one it opened on.
- `SpatialHash.cell_size` and `len(SpatialHash)`; `NativeGpu.pending_instance_bytes`; `pyguara.common.extras.MissingExtraError` and `require_pygame()`; `pyguara.input.backends.NullInputBackend`; `tools/frame_probe.py`, which breaks each demo's frame into phases.

### Fixed
- **`Sprite.flip_x` and `flip_y` mirror the sprite.** Before, nothing read them. A negative scale in a `RenderBatch` no longer raises on the pygame renderer, and lands in the right place on wgpu.
- **A letterboxed game letterboxes its UI and mouse.** With `display.keep_aspect` (the default), the UI is scaled and placed with the world when the window is resized, and mouse positions reach the game in its render pixels instead of window pixels.
- **A wgpu process no longer segfaults on exit under a software GPU driver** (#436). Closing the window waits for the GPU to finish its last frame, whether or not it draws to a surface.
- **Closing the window from game code inside a frame no longer crashes** that frame's render on the software renderer.
- **Under WSLg the wgpu window opens on X11**, removing the garbage band Wayland drew round the window. A missing `libxkbcommon` or `libxkbcommon-x11` is a `RuntimeError` naming the package to install, not a Rust panic.
- **`FlockingSystem(integrate=False)` steers by the positions it was given.** It used positions the solver had advanced internally and then discarded.
- **On Rapier, `raycast_all` reports a body with several shapes once**, at its nearest shape.
- **Studio's Play works on a scene with physics bodies**, and a duplicated entity gets its own physics body instead of a copy of the original's.
- **`ConfigManager.save()` no longer writes an active profile's overrides** into the config file, and Studio's `config save` works while a profile is active.
- **`ConfigManager.update_setting()` accepts `None` only where a field is optional**, so `debug.rng_seed` can be cleared once set.
- **`Animator.is_finished` is true for a `LOOP_TIMES` clip that has played its loops**, so a state machine waiting on `ANIMATION_END` leaves it.
- **A `PYGUARA_<SECTION>_<FIELD>` variable naming a retired enum value is refused**, as the same value in a config file is, instead of being ignored with a warning.
- **Log output no longer reaches `pyguara studio ops`'s protocol stream** when a logger existed before the command reserved stdout.

## [0.7.0] - 2026-11-16

### Changed
- **Upgrading from 0.6.0:** the renderer, the window, text and audio change backend (below). A game that names `display.backend: moderngl` stops at startup; one that relied on the system's Arial gets Liberation Sans, which has Arial's metrics; a machine with no usable GPU needs `display.backend = "pygame"`.
- **wgpu is the default renderer.** `display.backend` defaults to `wgpu`, with the render graph, lighting and post-processing; `pygame` is the software renderer, chosen by name. A machine where wgpu finds no usable GPU now stops at startup with `NoGraphicsAdapterError`, which says to install a driver or set `display.backend = "pygame"`. It does not switch renderer silently, because the two look different. The repository's own `config/game_config.json` follows the new default.

- **Text is drawn in one bundled face, Liberation Sans 2.1.5** (SIL OFL, `pyguara/graphics/fonts/`), on both renderers and every platform, instead of whatever the system called "arial". On wgpu it is rasterised in Rust and hinted as FreeType hints it; heights and line advances match pygame's at every size from 10 to 40.
- **The native audio backend is the default.** `AudioConfig.backend` defaults to `native`: a Rust mixer with continuous pitch, sample-exact loop regions, buses and streamed music. On Linux ALSA is loaded at run time, so the wheel imports without it, and a machine with no output starts silently and says so. `PYGUARA_AUDIO_BACKEND=pygame` selects the old backend.
- **A wgpu game imports no pygame.** Its window and input run on winit, gamepads on gilrs, and images are decoded in Rust. `PYGUARA_WINDOW=offscreen` makes the window headless; `SDL_VIDEODRIVER` no longer reaches it.
- **Locale files and fallback fonts load from a pack.** `pyguara.i18n` (including `pyguara i18n check`) and `fonts.set_fallback_fonts` read through `pyguara.assets`, so `locales/` and CJK faces can ship inside a `pyguara build --pack` pack. Fallback faces are read once, when set.
- **A host tick at 200 enemies with four players went from 13.97 ms to 4.28 ms**, bit-identical: `PymunkEngine` answers a character's sweep against static, unrotated boxes from a native mirror (ADR 0009). `Vector2` operators skip pymunk for vector and scalar operands (a Reclaimer frame at 200 enemies, 12.2 ms to 10.5 ms), and the application settles memory after the first frame of new scenes, so a full garbage collection no longer walks everything a game loaded (Reclaimer's 99th-percentile host tick, 18.8 ms to 6.9 ms).

### Removed
- **The ModernGL backend.** `display.backend: moderngl` raises `RetiredBackendError` at startup, with no silent fallback; use `wgpu`, or `pygame` for software rendering.

### Added
- **A wgpu renderer**, pixel-matched to the pygame renderer: the render graph, lights, post-processing, sprite materials (shaders in WGSL), `ShapeBatch` and native sprite batching. Studio runs on it. At 1080p on Windows a Reclaimer frame took 4.58 ms on wgpu against 10.25 ms on pygame at 200 enemies.
- **Steam online play**: `pyguara.net.steam`, `steam_lobby` and `simulated_steam`. A Steam core (renet keyed by Steam ID) with `steam_api` loaded at run time and never shipped; friends-only lobbies, rich presence and overlay invites, with lobby membership deciding who may join; `SteamTransport` under the existing sessions; `SimulatedSteam` for a game's tests; and `pyguara dist steam --steam-api` to copy Valve's library into a built game. See `docs/systems/networking.md`.
- **Packed assets: `pyguara.assets`.** Every engine loader now reads through one layer, so a game's assets can ship as a single pack (a ZIP) mounted with `assets.mount_pack(path, root=game_dir)`, instead of as loose files. That covers images on both renderers, sounds, music, JSON, text, blobs, `.meta` files, the folder index, atlases, prefabs, sprite sheets, Tiled and LDtk maps, themes, locale files and fallback fonts. A path means the same thing loose or packed. Packs are searched before the disk, the last mounted first, and anything not packed is read from disk as before. In Rust, `decode_image_bytes`, `decode_audio_bytes` and `NativeMixer.play_music_bytes` decode from memory. See `docs/systems/resources.md`.
- **`pyguara build --pack`** bakes the asset folders into one reproducible `<name>.pak` and bundles that instead of loose files. The frozen game mounts every `.pak` in its bundle on its first asset read, with nothing to call, and the paths the game's code builds find the packed files unchanged. See `docs/systems/cli.md`, "Asset packs".
- **Chinese and Japanese wrap between characters.** `Label` and `RichLabel` broke only at spaces, so a Chinese or Japanese sentence was one word, cut wherever it overflowed. They now break between characters and follow the kinsoku rules: no line starts with `。`, `」`, a small kana or `ー`, and none ends with `「`. Latin text inside stays whole, and Korean still wraps at its spaces. `text_layout.break_offsets()` says where a word may break.
- **`pyguara.ui.text_case`: upper and lower case that are right in Turkish.** `i` becomes `İ` and `ı` becomes `I` when the case language is `tr` or `az`. The design system's `uppercase` buttons use it, and the translator sets the case language from the locale, at startup and on every change.
- **`NativeGpu.live_devices()`** reports how many wgpu devices are alive in the process. Each is a whole instance, adapter and device, and some drivers crash past a small number: Mesa's GL-on-D3D12 under WSLg at the tenth.
- **Localisation: `pyguara.i18n`.** Player-visible text lives in `locales/<locale>.json`, one flat file of keys per language. A scene calls `self.tr("hud.salvage", count=3)`. Placeholders are `{name}`, and nothing else is allowed, because a translation file comes from outside the code. Plural forms follow CLDR's rules for English, German, Turkish, Spanish, Italian, French, Portuguese, Russian, Chinese, Japanese and Korean. A key a translation lacks shows the English text, logged once; a key English lacks raises `MissingStringError`. The new `i18n` config section picks the locale (empty follows the system) and the folder; `locale_from_steam()` maps Steam's language names. Changing the locale dispatches `LocaleChanged`. `pyguara i18n check locales/` reports missing and stray keys, placeholder mismatches, missing plural forms and unreviewed translations (`--require-reviewed` fails on those, for release builds). See `docs/systems/localisation.md`.
- **Fallback fonts for scripts Liberation Sans lacks.** `pyguara.graphics.fonts.set_fallback_fonts([...])` sets faces, such as Noto Sans CJK, to draw a character from when the default face has no glyph for it. Both renderers use the list, character by character, and agree on which face draws what. Line height stays the default face's, Latin text is unchanged, and changing the list redraws cached text. In Rust, `NativeFace` holds a font file's bytes once, `NativeFont.set_fallbacks()` takes a list of them, and `faces_used()` reports which face drew each character. See `docs/graphics/rendering.md`, "Text and fallback fonts".
- **A scene reaches the common services through typed properties**: `self.scene_manager`, `self.ui_manager`, `self.input_manager` and `self.application`. Reading one before the scene is resolved raises `SceneNotReadyError` (a `RuntimeError`), which names `on_enter()` as the earliest place to ask; `start_coroutine()` raises it too. `self.container.get(T)` still works and stays the way to reach anything else, and `app.container` is the public way in from outside a scene. The demos use the properties throughout. See ADR 0012 and `docs/core/scenes.md`.
- **Crash reports: `pyguara.crash.install_crash_reporter(app_name)`.** An unhandled exception writes a report under `crashes/` in the player's data directory and prints where. The report holds the traceback, the engine and Python versions, the platform, whether the build is frozen, the native store, the renderer and GPU the engine noted at startup, and anything the game adds with `pyguara.crash.note()`. The newest 20 are kept. The previous `sys.excepthook` still runs, and a report that cannot be written never hides the crash. It matters most for a windowed build, which has no console. See `docs/systems/cli.md`.
- **Game events over the network** (phase 4 of the plan). `ReplicationSchema.register_event` declares an event's fields, `EventRelay` sends what the host's game dispatches, and `ReplicationClient(on_event=)` dispatches it on each client when its delayed view reaches the event's tick, in order with spawns and despawns. `EntityRef` names a replicated entity and arrives as the client's own id, and `Choice` sends a string from a fixed list. See `docs/systems/networking.md`.
- **`AudioManager.set_sfx_limit(path, max_voices=, min_interval=)`** caps how much of one sound plays at once, so a burst of hits in one frame doesn't start a dozen copies of one clip. A play over the limit is dropped and returns None. See `docs/systems/audio.md`.
- **Placeholder sounds: `pyguara.audio.placeholder` and `pyguara sounds`.** These build short stand-in sound effects from tones and noise, using only the standard library, either from code or from a JSON recipe file, and write them as `.wav`. Output is deterministic, and every recipe is checked before anything is written, so a mistake names its place in the tree. Quintal do Cerrado's generator now uses it and rebuilds its files byte for byte. See `docs/systems/audio.md`.
- **`ProjectileSystem.spawn()` returns the projectile and takes a `payload`**, for whatever the game's `on_hit` needs to know about the shot: its own damage rules, or the skill that fired it. A full pool returns None.
- **`ProjectileSystem(on_hit=, solids=)`.** `on_hit` lets a game decide what a hit does (its own dodge, shields and events) and whether the shot is spent; a declined target is a dodge, passed and not offered again. `solids` takes an `IPhysicsEngine` with the level's walls, and a shot stops at the first one it meets. A target now needs a `Transform` as well as `Hurtbox` and `Health`.
- **`FlockingSystem(integrate=False)` steers a flock without moving it**, so something that collides can, and a flock in a level stops walking through walls. Pair it with `TopDownSystem`: see `docs/ai/intelligence.md`.
- **`TopDownBody.moved_elsewhere`** keeps `TopDownSystem` from moving a body that a controller or network prediction already steps, so it isn't moved twice in a tick.
- **`QuickSaver`, for saving during play** without stalling a frame. It writes on a worker thread and keeps only the newest value per key: a character-sized save costs the main thread about 5 us, against 4 ms for `save_data`. See `docs/systems/persistence.md`.
- **Prediction, in `pyguara.net`** (phase 3 of the plan). `PredictionClient` runs your own character at once and corrects it from the host's exact state, replaying newer commands, and `PredictionHost` applies one command per tick whatever a client sends. `Replicated(controller=)` says whose character an entity is. `TopDownPrediction` connects the top-down kit, and `step_body` is now the one movement step the host and a replay share. See `docs/systems/networking.md`.
- **Replication, in `pyguara.net`** (phase 2 of the plan). `ReplicationHost` and `ReplicationClient` keep a client's world matching the host's through loss and reordering, drawn about 100 ms behind with interpolation. `Replicated(owner=)` makes an entity visible to one player only, for per-player drops. See `games/net_horde` to watch it run.
- **`Application.add_step_hook()` and `fixed_tick`**: a subsystem can now run around the fixed updates, outside any scene.
- **`pyguara.net`, the networked multiplayer transport and session** (phase 1 of the plan). A Rust thread owns a UDP socket and keeps the connection alive while Python stalls. Joining takes an invite carrying a random 256-bit key, so traffic is encrypted and strangers can't connect, and mismatched versions are refused with a message naming both sides. `SimulatedNetwork` drives the real core through a seeded fake wire. `tools/net_probe.py` measures a real path. Replication and prediction are later phases. A source build now also compiles `renet` and `renetcode`. See `docs/systems/networking.md` and ADR 0007.
- **`RichLabel`, with inline bold, italic, colour and size** (#340), in BBCode-style markup: `[b]`, `[i]`, `[color=#rrggbb]`, `[size=N]`, and `[[` for a literal bracket. A malformed string raises `MarkupError` when it is set, and `escape_markup` is for anything a player typed. `UIRenderer.draw_text` and `get_text_size` gain keyword-only `bold` and `italic`, which a custom renderer needs in order to draw one.
- **`spawn_objects` turns a map's objects into entities, through prefabs** (#345), from `pyguara.tilemap.spawning`. Every problem is listed with nothing spawned, a property named `Component.field` overrides that field, and a sized rectangle or a circle shapes the prefab's `Collider` or `TriggerVolume`.

### Fixed
- **A packed `locales/` folder is found at startup.** `install_translator` checked the folder on disk only, so a game built with `--pack` started without its translations.
- **Saving works on Windows.** `FileStorageBackend.save` synced the directory with `os.O_DIRECTORY`, which Windows lacks, and the `AttributeError` escaped, so every save failed there.
- **Diagonal lines and spark streaks were mirrored about their centre** on the GPU renderers: a line from (10, 10) to (60, 60) was drawn through (15, 55). They now run between their endpoints.
- **Heat haze and rain draw the same noise on every GPU.** They hashed with `fract(sin(x) * 43758.5453)`, which depends on a GPU's `sin` precision; an integer hash replaces it.
- **ECS callbacks may return a value**, which is ignored. They were typed `-> None`, so strict mypy refused `dispatcher.dispatch` as a subscriber.
- **Text files are UTF-8 on every platform.** Themes, the atlas JSON and a `ResourceManager` metadata read used the locale's encoding, which is cp1252 on Windows, so a non-ASCII name round-tripped wrongly there. ruff's PLW1514 now rejects a text-mode `open()` without an `encoding`.
- **Images are closed once loaded.** The atlas generator, `pyguara dist icons` and `SpriteSheet` held their source files open, because Pillow reads lazily, and Windows will not delete or replace an open file.
- **Closing a wgpu window lets go of its surface first** (#405). The renderers share the GPU object with the window, so dropping the window's own reference freed nothing. The surface then outlived the native window until garbage collection at exit, which is where CI saw a rare segfault after shutdown. `WgpuWindow.close()` now calls the new `NativeGpu.detach_window()` before destroying the window. That waits for the GPU to go idle and drops the surface; anything still holding the GPU draws offscreen.
- **Translucent colours blend in the pygame world renderer, and text fades on every backend.** `draw_rect`, `draw_circle` and `draw_line` on `PygameBackend` replaced the screen's pixels, alpha and all, so a `ScreenFlash` meant as a faint wash painted the screen solid; they now composite like the UI renderer. `Font.render` ignores a colour's alpha, so `FloatingText` and any faded text stayed solid until it vanished; all four renderers now draw text through `surface_blending.render_text`, which keeps the alpha.
- **A fast projectile no longer passes through targets between ticks.** `ProjectileSystem` only checked where a shot ended each tick, so one moving further than its `hit_radius` in a tick could skip a target entirely. It now checks the whole step.
- **`ProjectileSystem` hits the same target from the same seed.** It took the first candidate in the spatial index's order, which is a set's and changes per process; it now takes the one the shot reaches first, then the smaller id.
- **`TopDownSystem`'s separation now repeats from a seed.** It took neighbours in the spatial index's set order, which string hashing changes per process, and each push moves what the next one sees.
- **The engine's types now reach games built on it.** The package had no `py.typed` marker, so mypy in a game treated every PyGuara type as `Any` and checked nothing against the engine.
- **A connected controller no longer triggers a deprecation warning every frame.** `GamepadManager` rescans devices each frame, and the pygame backend initialized each joystick again, which pygame has deprecated.
- **`create_headless_application()` and the sandbox factories built a second `Application`**, so anything a scene registered through `container.get(Application)` went to an instance nobody ran. Normal game entry points were never affected.
- **A seeded simulation now reproduces** (#324). ECS queries iterated a `set` of uuid4 strings, so order differed per process, and a Gauss-Seidel system such as `FlockingSystem` simulated differently every run, which meant no replay containing a flock could reproduce. The component index, the query cache and `children_of` now keep insertion order, on either store and under any `PYTHONHASHSEED`. **Existing flocks will settle differently once**, since the order they had was arbitrary. Queries also got faster, up to 1.41x at 10,000 entities: see `docs/guides/performance.md`.
- **A UI can draw what `ResourceManager` loads** (#363). Both UI renderers returned silently for anything but a raw `pygame.Surface`. A texture is now unwrapped, and on ModernGL the first UI draw reads it back from the GPU and keeps the copy, at 2.1 ms for 1024x1024. `NinePatchPanel.from_resources()` loads from `sprite.texture_path`, and anything a UI still cannot draw logs one warning.
- **`MapObject.center` handles tile objects and rotation** (#345). A tile object's origin is its bottom left, and Tiled rotates about that corner, so a rotated or tile-stamped object's centre was wrong.

## [0.6.0] - 2026-11-01

The audit remediation tracked in #305, reconciled with the Rust core RFC. Three things to know before upgrading: **a source build now needs a Rust toolchain**, because the wheel ships the native accelerator (an install from a wheel does not); **a playing sound is a `SoundHandle`, not a channel number**; and **`pyguara.editor` is now part of `pyguara.studio`**. Every breaking change is marked below.
- **A machine with no audio output could not start any game.** The mixer failing to open raised during bootstrap. It now logs a warning and runs silently. Found on a Windows CI runner, which has no sound device.

### Known issues
- **A seeded flock does not simulate the same way twice** (#324), because ECS query order depends on `uuid4` entity ids. A replay of anything containing a flock therefore does not reproduce, even on the machine that recorded it.

### Added
- **A second audio backend, with pitch and loop points** (W28b, #357). `AudioConfig.backend = "native"` (or `PYGUARA_AUDIO_BACKEND=native`) selects `NativeAudioSystem`, which decodes with `symphonia` and resamples in Rust, then plays through the existing `pygame.mixer` output, so it reports `PITCH | LOOP_POINTS` and still declines `BUS_EFFECTS`. **The default stays `pygame`.** Pitch is resampling, so it changes duration, and it is quantised to 1% with a 32 MB cache: a first play costs 0.79 ms per second of audio and a later one 0.5 us. **`PYGUARA_NO_NATIVE=1` no longer means "no native code runs"**: ADR 0004 Decision 4 is amended so that switch governs stores rather than backends, and `PYGUARA_AUDIO_BACKEND=pygame` is the equivalent for audio. `IAudioSystem` gains `update()`, called once a frame. Wheels now distribute `symphonia`, which is MPL-2.0.
- **`NinePatchPanel`, and `Image` can name a region** (#332). `render_ninepatch` has worked since W15 and no widget called it. `NinePatchPanel` is a container drawn from a nine-patch plate, `Image` takes `source_rect=`, and `UIBuilder` gains `nine_patch_panel()`. Both take a resolved surface: resolving `NinePatchSprite.texture_path` is **not** included, because a UI renderer silently draws nothing for a `resources.Texture`, and under ModernGL there is no surface to hand it (#363).
- **`UIRenderer.get_line_height(size)`** (#341), the font's own line advance. A custom `UIRenderer` needs to add it.
- **A* and Wave Function Collapse are measured at last, and both are declined as native ports** -- the two candidates [ADR 0004](docs/adr/0004-the-native-boundary.md) named as having no measurement behind them, with the figures now in `docs/guides/performance.md` and `tools/price_native_boundary.py` (which grew a second table, because both are priced **per call rather than per tick** and must not be read beside the frame-cost rows). WFC clears the 5x threshold by thirteen times over at 67.7x and is still a no: it is paid once per generated level, and `T_pinned` is 98% of its floor because `generate_wfc` returns `dict[Cell, S]`, so every cell is a Python dict entry under a tuple key whoever filled it in. Before the fix above it would have priced in the hundreds, which makes it the second candidate that Decision 6 -- the algorithmic question before the boundary -- dissolved rather than merely re-priced. **A* prices at 4250x, and that number is a finding about the formula rather than about A*:** with the grid native and only the endpoints and the path crossing, `T_cross` is 0.005 ms, so the ratio divides by nothing and reports only that the boundary is not the problem. It is declined because its expensive case -- many agents converging on one goal -- is already native and already O(1) per agent, which is what the flow field is, and because `AStarPathfinder` solves any `Graph[Node]` while a native one could only serve `GridGraph`. One A* query corner-to-corner on 96x96 is **20.2 ms, 121% of a frame**, and 51 agents each repathing is 305 ms; `get_neighbors` is 55% of that and `cost` another 19%, so a faster `GridGraph.get_neighbors` is the one surviving target -- recorded as its own work because its yield order is replicated bit-exactly by the Rust flow field.
- **`pyguara dist` — the per-store scripts that take a built game to players** (W31). Three subcommands, all of which **write scripts and never upload**: that needs `steamcmd` or `butler`, a store account and, for Steam, a Steam Guard code, and a command wrapping it would be a thin shell around credentials it cannot hold. `dist steam` writes a content-builder script set — the app and depot VDFs, an upload wrapper for both shells, and a README carrying the manual steps — with two deliberate defaults: `Preview` is `1`, because a wrong `ContentRoot` produces a *completely successful* build of the wrong files whose only symptom is the file list, and `SetLive` is **empty**, because naming a branch there publishes to customers the moment the upload finishes. **The audit's phrasing is corrected here**: it asked for "a Steam depot layout with `steam_appid.txt`", and that file must never reach a depot — it overrides the App ID Steam supplies *and* makes `SteamAPI_RestartAppIfNecessary` return false, so a customer who launches the executable directly plays with no client attached, no overlay, no achievements, no cloud saves and no error. It is written to `dev/` outside the content root *and* excluded by name in the depot script, because someone will copy it next to the executable to test locally and then upload that directory. `dist itch` writes a `butler push` wrapper and **refuses a channel name that names no platform**: itch.io tags an upload from its channel name alone, so `release-candidate` would be tagged for nothing and offered to nobody while butler reported success — the error lists the tokens that work (`win`, `mac`, `osx`, `linux`, `android`, and several in one name is fine). `dist icons` writes `icon.ico`, `icon.icns` and `icon.png` from one source image, the `.ico` carrying every size from 16 to 256 because Windows picks one per context and a single-size file is a blurry taskbar icon; sizes above the source are skipped rather than upscaled. One uncertainty is recorded rather than hidden, in both the generated README and `docs/systems/cli.md`: the depot script's root key is `DepotBuildConfig`, what the SDK's own samples and every working pipeline use, while Valve's documentation page spells the same block `DepotBuild`.
- **`pyguara build --icon` takes any image**, and converts it to the format the host toolchain needs — `.ico` on Windows, `.icns` on macOS, `.png` elsewhere — into PyInstaller's work directory rather than the shipped bundle. PyInstaller converts nothing and **fails** on Windows given a `.png`, so a project carrying one `logo.png` simply could not be built there. An already-correct file is used untouched, and since PyInstaller cannot cross-compile, "host" and "target" are the same thing. Also `--bundle-id` for the macOS bundle identifier, passed through un-gated on purpose: PyInstaller ignores it when it is not building a `.app`, and gating it would mean a spec file generated on Linux differing from the one generated on macOS for the same command.
- **`IAudioSystem` declares what its backend can actually do** (`AudioCapability`, `UnsupportedAudioCapability`), and gains the three features no `pygame.mixer` can express: per-play **pitch** (`pitch=` on both `play_sfx` forms, and `AudioSource.pitch`), **loop points** inside a clip (`loop_start` / `loop_end`, which finally give `AudioMeta.loop_start` / `loop_end` a reader -- they were referenced by nothing but their own declaration), and **DSP on a bus** (`set_bus_effects` / `get_bus_effects`, taking `LowPassFilter`, `HighPassFilter` and `Reverb` applied in list order). `PygameAudioSystem` reports `AudioCapability.NONE` and **declines by raising**: the mixer resamples a clip once at load and plays it at its own rate, `Channel.play` takes a loop count and nothing else, and a channel's only processing is a left/right gain pair. A backend that accepted `pitch=1.2` and played at the original speed would report success for a sound that is wrong, with nothing for the caller to check -- the same argument that made `ShapeType.SEGMENT` raise rather than return `None`. Every capability has a request meaning *not asked for* (`pitch=1.0`, `loop_start=None`, an empty chain), so code using none of them runs anywhere, and a game that would rather degrade than fail reads `capabilities` first. **Two deliberate asymmetries.** The check happens *before* `play_sfx_at_position`'s out-of-earshot shortcut, so whether a bad request is reported does not depend on where the listener is standing. And loop points read from a clip's `.meta` sidecar **warn once per clip and loop the whole file** where an explicit argument raises: a sidecar is the asset describing itself, and refusing would let one line of metadata silence a sound that worked before anybody wrote it. A malformed range raises `ValueError` on every backend, before the capability is consulted. Bus effects are a settled seam rather than a shipped feature -- nothing implements them, which is why `get_bus_effects` reports `()` instead of the chain it was handed, since holding one that will never be applied would describe an effect nobody can hear. Prerequisite for [#72](https://github.com/Wedeueis/pyguara/issues/72)'s P1 sound variation, which is blocked on the backend and not on the feature list.
- **`TextInput` has a caret, a selection and a clipboard.** 136 lines that read as a finished widget and could only append: no caret index, so typing anywhere but the end was impossible; DELETE wired to `self.text[:-1]` exactly as BACKSPACE was, so one erase direction under two keys; and a caret drawn from the measured width of the whole string, pinning it to the end whatever you did. Now: LEFT/RIGHT/HOME/END with shift to select, Ctrl+A/C/X/V, click to position, drag to select, and a blinking caret. **The blocker was not the widget** — `OnRawKeyEvent` has carried `modifiers` all along and `UIManager` dropped it on the way in, so no widget could tell Left from Shift+Left or C from Ctrl+C; selection and shortcuts were unreachable rather than unimplemented. `KeyboardEditable` carries them, as an optional capability tested with `isinstance` alongside `TextInsertable` and `Scrollable` — those exist precisely because widening `UIElement.handle_event` would break every three-argument override in any game, so a fourth parameter would have contradicted a decision the codebase had written down twice. `keys.HOME` and `keys.END` did not exist and now do. The clipboard is a `Clipboard` protocol (`pyguara/ui/clipboard.py`) because `pyguara/ui` may not import a backend; the default `InMemoryClipboard` is **process-local**, so copy between two fields works and copy from a browser does not — a field built in a test or a headless tool needs a clipboard that cannot fail, and `PygameClipboard` (in the input backend, guarded against a missing display and a non-text clipboard) is the real one. An unshifted arrow against a selection collapses to its near edge; a pasted newline becomes a space, since the field is one line tall; the value scrolls horizontally and is clipped so the caret stays in the box; and the selection highlight is the theme's focus ring at alpha 90 rather than a colour the theme does not define. The IME path is untouched and was already right.
- **`Label` wraps to its width and honours explicit newlines.** It made exactly one `draw_text` call however long the string was, so text wider than the label ran straight out of it — measured, 423 px of text drawn through a 150 px label, 273 px of overflow across whatever sat beside it; `width` positioned the single line and did nothing else. The newline half was not in the brief and is worse: **a `UIRenderer`'s measure and draw disagree about `\n`**. `get_text_size` is `pygame.font.Font.size`, which measures one line and ignores newlines, while `draw_text` is `Font.render`, which honours them — so `"first line\nsecond line"` measured 146×18 and drew 79×38, the width too wide by 67 px and the height exactly half, and a container stacking siblings from the measured height put the next widget on top of the second line. The two agree now because the label splits the text itself and draws one line per call. The algorithm is `pyguara/ui/text_layout.py`, pure functions over a measuring callback so it is tested against arithmetic rather than against whichever font the host has installed; it is greedy rather than minimum-raggedness, which is not worth a per-frame dynamic program for a HUD. A word longer than the line is **broken mid-word** rather than allowed to overflow, always keeping at least one character so a width narrower than a glyph terminates; runs of spaces survive (`str.split()` would collapse `"10  20"`, which is somebody's column alignment); blank lines take their height without a draw call; and alignment applies per line, so a centred paragraph looks centred instead of like a left-aligned block starting in the middle. The wrap is cached on `(text, font_size, width, renderer)`, since `render` measures every frame and breaking costs a measurement per word. Line spacing is the font's own height, measured from the empty string so the step is a property of the font rather than of a line's accents — pinned by a test, because `UIRenderer` promises nothing about the height it reports. **Rich-text markup is not part of this** — a parser plus per-span styling is a different and larger job than wrapping.
- **An LDtk loader** (`load_ldtk`, `load_ldtk_level`), producing the same `Tilemap`, `TileLayer`, `Tileset` and `MapObject` the Tiled loader does. The alternative — an `LdtkLevel` with its own layers, tilesets and collision query — would mean every consumer in the engine, and every game, learning both. The translation is not a renaming exercise, because the formats disagree about four things: a file is a **world** (one `Tilemap` per level, keyed by identifier); tile ids are **per-tileset** with no global space, so Tiled's `firstgid` scheme is synthesised by laying tilesets end to end from 1, keeping gid 0 as `EMPTY_GID`; tile layers are **sparse** lists of placed tiles, filled into a dense grid with unplaced cells left empty and `gridTiles`/`autoLayerTiles` read together; and **IntGrid layers have no tileset at all**, so each gets a synthetic one and its values resolve through the same `properties_for` path as any other tile. Two things a caller controls: **nothing is solid unless you say so** (`solid_int_grid_values`, with no default — LDtk records a value's name and colour and nothing about whether it blocks, and guessing from the name would be right for English projects and wrong for the rest), and a tile's free-text **custom data** becomes properties directly when it parses as a JSON object, which is what makes `{"solid": true}` work with `collision_rects` without a translation table, or is kept verbatim under `"data"` otherwise. Levels saved to separate files and multi-world projects are both handled. Refused by name: a level whose layers disagree about grid size, since `Tilemap.tile_size` is one integer and the alternative is a collision grid silently offset from the art.
- **Tiled maps: external tilesets, compressed layers, and object groups.** Three gaps in `load_tmx`, which failed in three different ways — and the quiet one was the real defect. An **external `.tsx` tileset** raised, which is a fair decision except that Tiled writes one the moment a tileset is shared between two maps; they resolve relative to the map now, with `firstgid` still taken from the map, because a shared tileset occupies a different gid range in each map that uses it. A **non-CSV encoding** raised, with the stated reason "a compression dependency" — but `gzip` and `zlib` are in the standard library, so there never was one; base64 with none, gzip or zlib all read, as does Tiled's original `<tile gid=…>` form, and `zstd` still raises by name because that one genuinely is a dependency. And an **`<objectgroup>` was silently dropped**, as was any layer nested in a `<group>`: a map with spawn points loaded "successfully" and lost them, and *organising* a map into folders made its layers disappear. `pyguara/tilemap/objects.py` adds `MapObject`, `ObjectLayer` and `ObjectShape`, flattening the five different child elements Tiled uses to express a shape into one field, reading both `type` and Tiled 1.9's `class`, and keeping polygon points relative as Tiled stores them with `absolute_points()` for drawing. These stay **data**: turning an object into an entity needs `prefabs`, `physics` and `ecs`, and `pyguara/tilemap` imports none of them, which is what lets `load_tmx` be tested with no world at all.
- **`UIRenderer.draw_texture` can name a region of its texture** (`source_rect: Rect | None = None`, on the protocol and all three implementations). The UI half of the engine was the only half that could not address an atlas: `RenderCommand.source_rect` and `RenderBatch.source_rects` have always reached the world renderers — the pygame backend blits regions straight out of a sheet on its fast `blits()` path — while a HUD icon or one frame of an animated widget had to be handed a surface somebody had already cut, which is a copy per frame for a sheet packed precisely to avoid them. The region is cut **before** the scale, so a sub-rect scales exactly as a standalone texture of that size would. An out-of-bounds region is clipped to the overlap rather than refused, and logged once per process: refusing means one bad atlas entry blanks the surface around it instead of showing one wrong sprite. The two real implementations now share one `blit_texture` (`graphics/backends/surface_texture.py`) — their bodies were byte-identical before, by coincidence rather than by construction, and a source region that worked on one backend and not the other would be worse than none.
- **`FlockingSystem(..., groups=N)` staggers steering across ticks.** One group re-decides its heading per tick while *every* agent keeps integrating its position, so motion stays smooth and only the decision rate drops to 60/N Hz; the accumulated acceleration is scaled by `groups` so a staggered agent turns at the same rate rather than N times slower. At 3000 agents: 53.5 ms at `groups=1`, 24.9 at `groups=3`. It does not scale as 1/N — the hash rebuild, component resolution and position integration are paid every tick regardless, and that floor is what stops large group counts being interesting.
- **A measured performance baseline** (`tests/performance/`, `docs/guides/performance.md`). Two tiers: cheap *guards* that assert a complexity class by comparing the same operation at N and 4N in one process — which cancels machine speed out, so they are safe on any CI runner — and *sweeps* that assert nothing and produce the published tables via `make benchmark`. GL benchmarks use `moderngl.create_standalone_context()`, so they need no display and no SDL. The `performance` pytest marker was declared but used by zero tests; it now gates a real suite, wired into `make ci` as `perf-guard` and excluded from the coverage targets, since tracing every line costs more than the code being timed.
- **`HeatHazeEffect`**: a post-process effect refracting the frame with rising hot air and drifting dust (`pyguara/graphics/vfx/effects/heat_haze.py`, `shaders/heat_haze.frag`). Same split as `StormEffect` — the shader owns the appearance, the caller drives `haze`, `dust` and `wind`, and `gust()` kicks up a cloud that settles on its own, so an explosion can raise dust on the frame it goes off.
- **`Sparks` and `Shaker` promoted into the engine** (`pyguara/graphics/vfx/sparks.py`, `shake.py`), out of True Coral where they were written. `Sparks` is a bounded pool of coloured shape particles — the tool for particles that are *not* sprites, which ModernGL forces the distinction on since its sprite path carries no per-instance tint. `Shaker` sums overlapping `CameraShake` impulses into one offset, so a second impact adds to the first instead of cutting it short.
- **`StormEffect`**: a post-process effect drawing procedural rain and forked lightning over a finished frame (`pyguara/graphics/vfx/effects/storm.py`, `shaders/storm.frag`). The shader owns the appearance; the caller drives `rain`, `flash` and `bolt`, so one strike can light the scene, shake the camera and fire a thunderclap on the same frame.

### Changed
- **A corner-to-corner A* query on 96x96 went from 20.09 ms to 13.63 ms, and the Python flow field from 85.9 ms to 50.3 ms** (#351), by inlining the bounds and wall tests in `GridGraph.get_neighbors`, with the yield order the native field replicates left untouched. **The flow field's native gain falls from 46-53x to 26-32x as a result**, with the native time unchanged at 1.6 ms. Figures for it elsewhere in this changelog predate this.
- **BREAKING (pre-alpha): the wheel ships the native accelerator, so an installed PyGuara runs native by default** ([ADR 0006](docs/adr/0006-shipping-the-native-extension.md)). **maturin replaces hatchling** as the build backend and the compiled extension is built into the wheel, which ends the arrangement where the engine's headline numbers -- a flow field at **46-53x**, a 1000-agent flock from 16 ms a tick to 1.9 ms -- were a lottery decided by whether the person installing had `cargo` on their machine. **The price, stated rather than minimised: a source build now needs a Rust toolchain where none was needed before.** `uv sync` compiles the crate, so a checkout without `rustup` no longer produces a working environment at all -- where previously it produced one that silently ran Python -- and so do the sdist and any platform outside the wheel matrix. Three mechanical consequences. The extension moves **inside** the package, because a mixed python/rust wheel requires it to: it is importable as **`pyguara.pyguara_core_rs`**, not a top-level `pyguara_core_rs`, and since two files now spell that name, `tests/test_native_loader.py` reads `[tool.maturin] module-name` and asserts `native.py` agrees -- a mismatch is silent, with the `target/` library answering in a checkout while an *installed* engine runs pure Python and reports nothing wrong. **One wheel per platform rather than per platform and interpreter**, since the crate already targeted `abi3-py312`: verified by installing the 3.12-built wheel under 3.13, where `native.store_name()` reports `native`. Five are built -- Linux x86_64 and aarch64, macOS x86_64 and arm64, Windows x64 -- and Windows x86/arm64 plus Linux armv7/s390x/ppc64le are *deliberately* absent, because `pygame-ce` and `pymunk` ship no wheels there and a PyGuara wheel for a platform the engine cannot run on is a trap. And **the `hatchling>=1.27,<1.28` pin retires with the backend**: it existed because 1.28 emits `Metadata-Version: 2.5`, which released `twine` rejects, and maturin emits 2.4 with `twine check` passing -- which the release workflow now runs on every artifact, asserting what the pin stood in for. The pure-Python implementations are kept and still run under `PYGUARA_NO_NATIVE=1`, under `native_acceleration = "off"`, on an uncovered platform, and in a checkout with nothing built; ADR 0004's engine-wide switch is unchanged, its premise merely narrowed. `make native` (`maturin develop --release`) rebuilds in place after editing Rust, and the `--release` is load-bearing: `maturin develop` alone builds *debug*, which is slower than the Python it replaces. A bare `cargo build --release` still works and is still found, but an installed library now wins, so after `uv sync` a plain `cargo build` leaves the new code silently unused. maturin's sdist also had to be trimmed from the whole checkout -- **1156 files**, `assets/`, `games/`, `docs/`, `tests/` and two agent scratch directories, where hatchling shipped 404 -- to the 414 a source build actually needs. **`pyguara build` freezes the accelerator into the game**, which needed saying explicitly: `native.py` imports the extension through `importlib.import_module`, so PyInstaller's static analysis sees no import and would have bundled a game that installs, launches, plays every scene and is merely slower -- a 1000-agent flock back to 16 ms a tick. It is a default hidden import now, named from `native.py`'s own constant so there is no third spelling to keep in step, and `tests/test_build_tool.py` asserts it is passed.
- **CI compiles the crate, which it never did before.** The pipeline had **no `cargo` step at all**, so every native parity suite -- particles, sparks, the flow field, flocking, the spatial hash -- skipped on every pull request, and the five Track R subsystems were merged by a run that compiled nothing and reported green. CI was precisely the contributor-without-Rust that `AGENTS.md` warns about. `make install` builds the extension now, and a step calls `configure(REQUIRED)` -- the engine's own mechanism for refusing to run Python by accident -- so a lost extension fails rather than skips, exactly as `PYGUARA_REQUIRE_GL` does for the GL suites. Tests also run on **3.13** as well as 3.12, because the single `abi3` wheel claims to serve both; coverage stays gated on 3.12 so the threshold is one number. A new **`python-fallback`** job runs the unit suite under `PYGUARA_NO_NATIVE=1`: native is what everybody runs now, which makes the Python implementations the code at risk of rotting unnoticed. `wheels.yml` is a reusable workflow called by both `ci.yml` and `release.yml`, so a release publishes artifacts built by the same job that verified them on the branch, and it opens each archive to assert a compiled extension is actually inside -- a wheel that quietly shipped without one would install, import, run every demo, and merely be slower.
- **BREAKING (pre-alpha): a playing sound is addressed by `SoundHandle`, not by channel number.** `play_sfx` and `play_sfx_at_position` return one; `stop_sfx`, `is_channel_active` -> **`is_sound_active`** and `set_channel_mix` -> **`set_sound_mix`** take one, as does `AudioSource.handle` (was `channel_id`). The token is minted per play and never reused in a process, which removes two hazards the int had. A mixer channel is recycled the instant its sound ends, so `stop_sfx(7)` with an id held for a few frames stopped whatever had taken channel 7 over -- a stale handle now resolves to nothing and the call is a no-op. And channel `0` is a real channel *and* a falsy int, so `if channel_id:` dropped a live sound; both traps had a test pinning the old behaviour, and both tests are kept, rewritten against the representation that makes the bug structurally impossible. The methods were renamed rather than left alone because they no longer take a channel, and a parameter whose name has drifted from what it carries is how `IRenderer.draw_texture` ended up advertising a keyword that raised on every backend. No game code consumed the returned id -- the change is confined to `pyguara/audio` and its tests. `tests/test_audio_capabilities.py` now also pins the protocol's signatures against the backend's by reflection, as `tests/test_graphics_protocol_conformance.py` does for the renderers.
- **`System.update` is documented as the fixed step, and keeps its name** ([ADR 0005](docs/adr/0005-fixed-and-variable-step-naming.md)). No behaviour changed. `Scene.update` is the variable, per-frame step and `Scene.fixed_update` the fixed one; `System.update` is the **fixed** step and `System.variable_update` the variable one — exactly inverted, which an audit asked to have corrected by renaming. Renaming it is the one thing that cannot be done safely here: `System` is a `runtime_checkable` Protocol whose conformance is matched by method *name* at runtime, and nothing in the tree declares that it implements it, so a class still defining `update` would keep satisfying the protocol while `SystemManager` called a name that was not there — 55 definitions under `pyguara/` alone, plus every system in every game, each silently ceasing to tick with no error anywhere. What was actually wrong was the prose: `System.update` said "Update system logic. Args: dt: Delta time in seconds since last update", true of either channel, and the fixed meaning was written down only on `VariableStepSystem` — the one protocol a system need not implement in order to have `update` called on it. All three `update`-bearing protocols now name the step, name `Scene.update` as the opposite channel, and cite the ADR, and the prose is pinned by a test, because it is the only mechanism conveying a fact that a mistake about re-times a game loop.
- **Navmesh paths are pulled straight.** `NavMeshPathfinder` ran A* over the polygon adjacency graph and then walked the polygon **centres**, which its own comment flagged ("For production, consider implementing the funnel algorithm"). A* says which polygons to cross, not where to walk inside them, and the centres are a route in the way that driving to the middle of every town on the way is a route: a straight ten-cell corridor produced **ten waypoints** for a straight line, and an L-shaped corridor of five cells came out **22% longer** than the shortest path through its inner corner. Both are now two or three waypoints at the optimal length. The implementation is Mononen's simple stupid funnel over the portals between consecutive polygons, which `get_edge_between` and `NavMeshEdge` already supplied. Three details each produced a wrong path before they were right: a portal has to be **oriented** (a `NavMeshEdge` stores its endpoints in whichever order the polygons were compared in, and a portal handed over backwards turns the funnel the wrong way, on half the corners in a mesh); the scan must **restart from each new apex** rather than simply advancing, or on a staircase it returns a *shorter* path straight through a wall; and repeated waypoints must be collapsed **before** collinear ones are dropped, because the funnel emits a U-turn's corner twice and a duplicate has zero area against anything, so the collinear prune deleted the real corner and sent the route across the gap. A mesh whose neighbour lists and edge list disagree falls back to the old centre path rather than returning one with a gap in it. Interior waypoints are mesh **vertices**, so `get_polygon_at()` may report one as outside — `contains_point` excludes part of its own boundary — and a pulled path runs *along* walls by construction; the segments between waypoints are what stay inside.
- **BREAKING (pre-alpha): the `pyguara/tools` overlay no longer edits anything.** It diagnoses: frame timing (F1), the event stream (F3), collision wireframes (F4) and the help table (F8), drawn on the engine's own `UIRenderer` so they work on every backend. `gizmos.py`, `hierarchy.py`, `inspector.py`, `config_inspector.py`, `assets_browser.py` and `tweakable.py` are removed, and F2/F5/F6/F7/F9 are left **unbound** rather than renumbered so an old key finds nothing rather than something else. Three were a second, weaker copy of a Studio panel — Studio's gizmo is 814 lines against 353, with drag state, handle hit-testing, axis lock, snap and one undo entry per drag; its Inspector routes an edit through `set_field` onto an undo stack and an audit journal where this one wrote straight onto the component. Keeping both meant two ways to change the world, only one of which kept a record. **The other two were not duplicates:** `ConfigInspector` and `AssetsTool` have no Studio counterpart, and removing them removes capability — recorded as [#330](https://github.com/Wedeueis/pyguara/issues/330). They went with the rest because all five were built on the same widget layer, and that layer is the real argument: **nothing in the overlay scrolled** (a grep for `scroll` or `wheel` across the package returned nothing, so a list longer than its panel ran off the bottom) and its number editor stepped by a hard-coded `1.0` applied by clicking the left or right half of a row, which cannot express a `0.5` damping value. This reverts the 2026-09-08 `pyguara/tools` audit, which wired `TransformGizmo` to F9 because nothing registered it — right then, when the choice was an unreachable gizmo against a reachable one rather than two gizmos.
- **The Pygame backend has no authoring surface at all**, stated in `docs/systems/editor.md` rather than left to be discovered. Studio and the ImGui editor layer draw through the GL context the render graph owns, and a Pygame window is a software surface with none. That backend keeps the four diagnostics above — enough to debug a running game, not enough to build a scene in one.
- **BREAKING (pre-alpha): `pyguara.editor` is now part of `pyguara.studio`.** The Dear ImGui layer — the context, the input routing, the render pass, the theme, the title bar, the toasts, the panel contract and the Hierarchy and Inspector panels — moved into `pyguara/studio/`, and `attach_editor` sits beside `attach_studio` in `pyguara/studio/attach.py`. Imports change from `pyguara.editor.X` to `pyguara.studio.X`, `from pyguara.editor import attach_editor` to `from pyguara.studio import attach_editor`, and `from pyguara.editor import EditorPanel, PanelContext` to `from pyguara.studio.panels.base import ...`. No shim is left behind. The split described no boundary anyone defended: Studio imported the editor across ten call sites, subclassed one of its panels to change a single method, and the two shared a context lifecycle, an input path and a render pass. What *is* a boundary is `pyguara/tools`, the `UIRenderer`-drawn runtime overlay, which needs no ImGui and is still the only dev surface on the Pygame backend. `attach_editor` remains supported on its own: the layer with no session behind it.
- **One `InspectorPanel` instead of two.** `StudioInspectorPanel` existed only to override the one method that writes, across the package boundary that is now gone. The single class takes the attachment as a constructor argument: with one, every accepted field becomes the same `set_field` operation an agent calls, so it lands on the same undo stack, in the same journal, and under the same approval mode; without one — the bare `attach_editor` layer — it is the direct write plus `notify_component_changed()`, which is what an editor with no history can honestly do. The branch is unit-tested in both directions, including that the operation path never also assigns.
- **The guard on "importing Studio must not import Dear ImGui" was vacuous, and is now real.** It installed an `importlib` meta-path finder that raised on `imgui_bundle` and re-imported `pyguara.studio`. A meta-path finder is only consulted on a `sys.modules` miss, and `imgui_bundle` is always already cached by the time the test runs — including, under exactly the regression it guards, by the test module's own collection-time import. Verified vacuous: adding `from pyguara.studio.layer import EditorLayer` to `pyguara/studio/__init__.py` left it green. It is three subprocess tests now — that the agent transport leaves `imgui_bundle` out of `sys.modules` at all (which also catches a module-scope `availability` import, something the blocker could never see, since that module *handles* the absence), that it still imports with ImGui genuinely blocked, and a control proving the blocker is reached. This matters more than it did: the layer and the transport share a package now, so they are one unguarded import apart at all times.
- **Flocking is about 4x faster, and the crowd ceiling moved from ~300 to ~1000 agents at 60 Hz** (or ~2000 with steering staggered to 20 Hz). Four changes, each measured: the three steering behaviours were fused into a single pass over the neighbour list (-24%); flockmates are addressed by slot into parallel component lists instead of by entity id, removing a manager lookup plus two component lookups per neighbour (-11%); the inner loop does scalar arithmetic instead of `Vector2`, whose `__add__` probes `hasattr` twice before reconstructing and measures 6.5x slower than a float pair (-48%, the largest and the one nobody predicts); and `FlockingSystem` became the first *core* consumer of `register_cached_query` (-4.7%). Equivalence with the original `SteeringBehavior` composition is pinned by tests and was mutation-checked. **3000 fully-simulated boids at 60 Hz remains out of reach** — worth stating plainly, since it was the number a proposed demo assumed.
- **`SpatialHash` queries are about twice as fast.** `_candidates` allocated a set per query to deduplicate keys that cannot be duplicated — `insert` discards a key from its old cell before adding it to the new, so a key lives in exactly one cell. It is a generator now; the cell range is derived from `center ± radius` instead of via a `Rect`; and the distance test is squared, so confirming a candidate no longer calls `Vector2.distance_to`. 10.8 µs → 5.1 µs per query, still flat in the number of keys held.

### Fixed
- **`ColorScheme(primary=...)` builds a palette, as `derive()` does** (#335). The constructor set the named field and left every role at the engine's default, so a brown theme drew steel-blue buttons with no warning. `protocolo_bandeira`, `true_coral` and `tamandua_murundus` were built that way and now draw in their own colours. So does a partial JSON theme. **A theme that set only base colours through the constructor will change appearance**; one that names a role outright is unaffected.
- **Multi-line `Label`s advance by the font's line step, not its height** (#341). A block ran a pixel short per line. Single-line labels are exactly as tall as they were.
- **The flocking density guard no longer fails under CPU contention** (#353), which had made the documented pre-PR gate go red for unrelated reasons.
- **Wave Function Collapse was quadratic in the cell count, and 95% of it was not the algorithm.** A 64x64 generation went from **3.5 seconds to 27 ms** (128x; 34.8x at 32x32, 8.2x at 16x16), and the scaling from 16-19x per 4x the cells to **4.4x**. WFC repeatedly collapses the lowest-entropy undecided cell, and finding that cell was done by listing every undecided cell and sorting it -- once per collapse. At 48x48 that was 0.709 s in `list.sort`, 2.57 million calls to the sort key and **7.69 million calls to `len`**, against 0.014 s in `propagate`, which is the constraint propagation the algorithm actually consists of. It now keeps a heap keyed on `(entropy, row-major position)`, lazily invalidated: narrowing a cell pushes a fresh entry rather than rewriting the old one, and an entry is live only while its recorded entropy still matches its cell -- sound because possibilities only ever shrink, so a superseded entry is always larger than the live one and sorts behind it. Only undecided cells are pushed, which is what lets one comparison at the pop recognise every stale entry; an entry for a cell that narrowed straight to one state would still match its cell and be collapsed again, drawing from `rng` for a choice of one and moving the stream. **Output is unchanged bit for bit**, including how far the RNG was consumed: the selection order decides which cell collapses and therefore which draw lands where, so a plausible-but-different structure yields a valid grid from the same seed that is a *different* grid -- which would silently break every world already generated. Ten shapes are pinned by digest in `tests/test_kits_procgen_wfc.py`, with `tall` and `wide` both present because the tie-break is row-major while the cell list is built column-major, so a structure that confused the two agrees on a square grid and disagrees on either oblong one.
- **Spatial `Transform` parenting is saved.** The engine has two kinds of parent and only one of them round-tripped: `ChildOf` is ownership and cascades on destroy, while `Transform` parenting is spatial and is what makes a child's stored position **local**. So losing it did not merely flatten a hierarchy — it silently moved everything, because the local coordinate came back as a world one. A turret stored at local (10, 0) under a hull at (100, 200) reloaded as a root at world (10, 0), 190 pixels from where it was saved. A `Transform` points at its parent `Transform` rather than at an entity, so the link is now named by the parent's entity id, found through the component's own owner, and restored in the deferred pass that already existed for `ChildOf` — a child may appear before its parent and `set_parent` will not resolve forward. The restore passes `keep_world_transform=False`, which is the subtle half: the stored position is already local, so re-linking with the default would read it as a world coordinate and rewrite the local one to compensate, leaving the hierarchy correct about a position that was never saved. The key is **omitted** when there is no parent, so a scene with no spatial hierarchy writes exactly the file it wrote before. A parent id that is not in the file, a parent with no `Transform`, and a cycle are each dropped as one link with a warning rather than failing the load.
- **`CircularWipeTransition` draws a circle.** It drew a full-screen fade, behind a `# TODO: Proper circular mask rendering`, while its class docstring promised "expands a circle from center" — and not approximately a fade: at the same progress its output was **byte-identical** to `FadeTransition`'s, so two exported classes were one effect under two names, with no test covering either the shape or the difference. It is an iris wipe now: the scene stays visible inside a circle that contracts to nothing and reopens over the new scene. An annulus is not something `UIRenderer.draw_polygon` can express, so the cover is **one self-touching outline** — round an outer rectangle, in along a seam, round the circle in the opposite winding, back out — which a scanline fill resolves into a ring. The two alternatives were built and measured and both lose: a fan of 68 quads is 1.04 ms but blends a translucent cover twice along every shared edge (visible as spokes), and non-overlapping scanline rects have no seam but cost 1440 draw calls and 2.62–5.89 ms. One outline is 0.3 ms with no seam at any radius. Three details each caused a visible artefact and are pinned: the fully-revealed radius is the half-diagonal scaled by `1/cos(π/segments)`, because an inscribed polygon's *edges* fall inside the window corners and left 2131 pixels dark at full reveal; the ring begins at its leftmost vertex, or the seam crosses the hole and leaves a dotted scar through the revealed scene; and the outer loop is the window inflated to contain the circle, because for most of a wipe the circle is larger than the window and an un-inflated loop left a 42-pixel band of cover across the top. The last two were found by rendering frames and looking at them — every test passed while both were on screen.
- **A flipped tile stopped being solid.** Tiled packs horizontal, vertical and diagonal flip flags into the top three bits of a global tile id, so a mirrored tile 1 arrives as 2147483649. No `Tileset`'s range contains that, `Tilemap.properties_for` returned `{}`, and the tile silently lost every property it had — in exactly the places an author chose to mirror something, which is the hardest kind of bug to reproduce. Nothing in the loader acknowledged the flags existed. They are masked off everywhere a gid is read, including tile objects. The flags themselves are not yet exposed; making the tile id usable came first.
- **A ModernGL UI frame copied itself twice on the CPU before uploading.** 43% cheaper at 1280×720 (10.1 → 5.8 ms) and about half at 1920×1080 (26.7 → ~12 ms), with every pixel identical — verified by rendering an asymmetric frame through both paths and diffing: **0 of 19200 pixels**. The renderer rasterises widgets onto an offscreen pygame surface and uploads it whole, and in front of that upload sat a `pygame.transform.flip` (to invert for OpenGL) and a `pygame.image.tobytes(…, "RGBA")` (to normalise the pixels). The flip is now the quad's `v` coordinate, so the sampler does it; the conversion is gone because a 32-bit pygame surface already holds B,G,R,A contiguously with no row padding, so `present()` hands GL the surface's own memory and the texture's swizzle is `BGRA`. **The cost that remains is the upload, and it is flat in UI complexity** — one label and a 49-primitive HUD cost the same, because rasterising is 3% of the frame. Removing *that* needs instanced SDF primitives, which the shape shader cannot express yet (no rounded rect, and `border_radius` has 30 live call sites; no polygon): [#334](https://github.com/Wedeueis/pyguara/issues/334), with the numbers in `docs/guides/performance.md`.
- **`GLUIRenderer.resize()` built a bare replacement texture**, losing both the LINEAR filter and the swizzle the original was given. Latent while the required swizzle equalled the default; with the raw upload above it depends on it, so a resized window would have rendered every UI colour with red and blue swapped. Both settings now come from one place, and the resize case is covered in both forms — the pixels, and the texture's own settings, because a pixel test alone would still pass if the default happened to be right, which is exactly how it survived the first time.
- **`render_ninepatch` drew nothing, and `NinePatchSprite.source_rect` was read by nothing.** Two defects in one small module, both shipped. The render function was a bare `pass` with a comment saying a real implementation would need to query the texture size — while being exported from `pyguara.graphics.__init__`, so the public API carried a render function that produced no draw calls at all. The metrics half around it was complete and well covered; the slices had nowhere to go until `UIRenderer.draw_texture` grew a `source_rect`. Separately, `get_patch_rects` computed every slice from (0, 0) of the whole texture and never read the sprite's own `source_rect`, so a nine-patch packed into an atlas at (100, 200) reported its top-left corner at (0, 0) and would have drawn whatever sits in the sheet's corner — the most likely way to use one in a shipped game, since that is what `pyguara atlas` produces. `render_ninepatch` now takes the resolved texture (resolving a `texture_path` is the resource manager's job, one layer up) and returns how many slices it drew, 0 to 9 — which is what tells "drew nothing" from "drew nine degenerate rects". At exactly the minimum destination size a nine-patch is four corners and no stretchable span, which is pinned rather than left to be discovered. **No widget draws one yet** — `ui.components.Panel` is still a flat rect, which the design system's bevelled plate is not — tracked as [#332](https://github.com/Wedeueis/pyguara/issues/332).
- **Both world backends renamed the parameter `IRenderer.draw_texture` advertises.** The protocol, its docstring and the headless backend call it `destination`; the pygame and ModernGL backends called it `position`, so `draw_texture(texture, destination=...)` raised `TypeError` on every renderer a game can run. Nothing noticed because every caller passes it positionally, which is equally why the correction changes no behaviour. Found by a new `TestEveryRendererKeepsItsProtocolSignature`, which compares parameter names and defaults across both renderer protocols and all six implementations: `isinstance` against a runtime-checkable Protocol compares method *names*, so the existing conformance assertions stayed green through the drift.
- **`EntityPool.release()` was O(n), making a pool drain quadratic in its size.** It did an `in` scan followed by a `list.remove()`, both linear from index 0, so cost depended entirely on the order entities came back: releasing oldest-first found its match immediately, releasing newest-first scanned the whole list every time. Draining 3000 entities took 74 ms — four and a half frames — from a structure whose stated purpose is high-frequency spawn and despawn. The active set is now a dict keyed on entity id: **55× faster at 3000 and independent of release order**, with `get_active()`'s acquisition-order guarantee preserved because dicts are insertion-ordered. `release()` compares the stored object by identity rather than trusting the key, since `EntityManager` permits duplicate ids and two pools over one manager routinely hold identically-named entities.
- **The renderer's "10,000+ sprites at 60 FPS" claim was never measured** — it was copied from a migration backlog goal into the `ModernGLRenderer` docstring. Replaced with what the benchmarks actually show: a 20,000-sprite batch costs ~16 ms, of which four fifths is the Python instance-pack loop — a share that grows with sprite count — while `Batcher` upstream costs more than three times the whole GL path for the same batch. Also corrected a `REFACTOR_STATE.md` row that still listed `time_scale`/`paused` as missing after they landed in `22c8038`.
- **Protocolo Bandeira's enemy AI ignored every range it was configured with.** `is_player_detected()` and `is_in_attack_range()` hardcoded 300 and 150, so the per-type `detection_range`/`attack_range` the enemy pool set (a shooter's 400, a bomber's 350) never had any effect. Both now read the enemy's own ranges, carried on `AIContext`.
- **Lights were displaced by a whole camera position.** `LightingSystem.collect_lights_screen_space()` subtracted the camera position from every light, on top of the `screen_offset` that already has it subtracted out. With a camera centred on its viewport this threw the entire light map off the left of the frame, so nothing was lit and only the ambient clear survived — a scene with lighting enabled looked identical to one without. The transform is now `Camera2D`'s single `world * zoom + screen_offset` definition, and the method no longer takes `camera_position`. (Same double-subtraction `PulsePass` documented for itself.)

### Changed
- **Protocolo Bandeira rebuilt on the ModernGL backend** as a cerrado wave arena: a lit clearing, procedural art for the anteater and the swarm, tracers and bloom, the new heat-haze shader, an arcade HUD, and a feedback layer (sparks, screen shake, hit-stop, damage numbers, screen flash, spawn telegraphs) hung entirely off events the combat systems already dispatched. It is the third GL-only demo, so like `mourisco_ressonancia` and `true_coral` it is excluded from the dummy-driver demo tests and from `games/validate_demos.py`, and covered by `tools/agent_view.py protocolo_bandeira --gl`.
- **True Coral rebuilt on the ModernGL backend**, with a lit forest floor, bloom, a vignette, and the new storm shader; the arena interpolates the snake between grid cells instead of snapping. It is the second GL-only demo, so like `mourisco_ressonancia` it is excluded from the dummy-driver demo tests and covered by `tools/agent_view.py true_coral --gl`.

## [0.5.0] - 2026-09-09

This release is the output of a **systematic subsystem audit** (2026-09-06 →
2026-09-09): every Tier 1–4 subsystem got a code-and-architecture → tests →
docs → capability-gap pass, one subsystem at a time. ~50 PRs. Per-subsystem
detail, including what each pass found and why, is in `REFACTOR_STATE.md`.
Being Pre-Alpha, breaking changes ship without deprecation shims.

**Closed defect issues:** [#9](https://github.com/Wedeueis/pyguara/issues/9)
(pygame in the backend-agnostic core), [#23](https://github.com/Wedeueis/pyguara/issues/23)
(camera rotation ignored by the render path),
[#30](https://github.com/Wedeueis/pyguara/issues/30) (drifted physics guide
docs). Dozens of capability gaps found during the audit were opened as tracked
issues rather than fixed in place — #16, #19, #28, #37, #40, #43, #46, #49,
#51, #53, #55, #58, #61, #64–#73, #75.

### Removed
- **BREAKING: pygame is confined to `pyguara/graphics/backends/`, `pyguara/audio/backends/`, `pyguara/input/backends/`.** `application.py`, `input/manager.py`, `pyguara/tools/*` and `sandbox.py` no longer import it. (#9)
- **BREAKING: `Camera2D.rotation` removed.** It changed what `world_to_screen` reported but the render path never rotated. (#23)
- **BREAKING: `pyguara.dev.HotReloadManager`, `StatefulSystem`, `reload_system_class()` gone.** The Python-module hot-reload layer was never wired into the loop, ran on a background thread, and could not migrate state. `PollingFileWatcher` stays, now driving asset hot-reload.
- **BREAKING: the Dear ImGui editor (`pyguara/editor`) deleted** — it had never executed. Its useful parts were rebuilt as `UIRenderer`-drawn tools (see below).
- Dead parameters and attributes across subsystems (`Collider` `allow_rotation`, `PerformanceMonitor`'s unused `pygame.time.Clock`, and others named in `REFACTOR_STATE.md`).

### Changed
- **BREAKING: `Color` and `Rect` are no longer `pygame.Color`/`pygame.Rect` subclasses.** Plain backend-agnostic `@dataclass(slots=True)` value types in `pyguara.common.types`; only the pygame backend converts, via `graphics/backends/pygame/conversions.py`. Construction, equality, mutation and float→int truncation behave as before. `Color` gains `to_hsv()`/`from_hsv()` and named constants; `Rect` gains `colliderect()`, `contains()`, `inflate()`.
- **BREAKING: `Window.poll_events()` yields engine events**, not raw SDL structs — `QuitEvent`, `KeyDownEvent`, `KeyUpEvent`, `MouseButtonEvent`, `MouseMotionEvent`, `WindowResizeEvent`. `InputManager.process_event()` and every tool consume these. Key codes still pass through as SDL values, so bindings and replays are unchanged. (#9)
- **BREAKING: `Camera2D.world_to_screen` / `screen_to_world` / `get_view_bounds` take an optional `viewport`** and are now defined in terms of a single `screen_offset(viewport)` transform, shared with the batcher, particle system and light pass. (#23)
- **BREAKING: character movement is `CharacterMover` / `CharacterBody`**, not hand-rolled kinematic `RigidBody` sync. `PhysicsSystem` uses the pull pattern (queries entities itself).
- `ErrorHandlingStrategy` hoisted to a single `pyguara.errors` (was defined twice, in `di` and `events`, with incompatible members).
- Ruff `target-version` → `py312`; `UP`/`B`/`I`/`SIM` rule sets enabled; legacy `typing.Dict`/`Optional[X]` modernized engine-wide.
- Every subsystem package now exports a curated `__all__`.
- Frame timing goes through a new `Clock` protocol (below) instead of `pygame.time.Clock` directly.

### Added
- **`Clock` protocol** (`pyguara.application.clock`) — `FixedClock` for deterministic headless/test runs, `PygameClock` under the backend. Resolved from DI. (#9)
- **`WindowResizeEvent` now has a publisher** — the window boundary translates SDL `VIDEORESIZE`; it was defined but never dispatched.
- **Physics: spatial queries** (`raycast_all`, `point_query`, `overlap_box`/`overlap_box_all`, `overlap_circle`, `region_query`), per-body sleeping, configurable solver substeps, and a rebuilt trigger + joint layer (`TriggerVolume`, `EntityTags`, pin/spring/slider joints).
- **In-engine dev tools** on the engine's own `UIRenderer` (F12 master toggle, F1–F9): performance, entity inspector, event monitor, physics debugger, hierarchy, config inspector, assets browser, shortcuts panel, and an F9 transform gizmo. Tool lifecycle hooks (`Tool.on_removed()`, `ToolManager.unregister_tool()`/`clear()`).
- **ECS:** `Entity.get_all_components()`, `EntityManager.clear()`, `subscribe_entity_removed()`/`unsubscribe_entity_removed()` (multi-observer), `StrictComponent` (rejects logic methods at class-definition time).
- **Resources:** `ResourceManager.reload()`, `iter_indexed()`, `iter_cached()`.
- **Render-pipeline snapshot tests** (Syrupy) recording the backend call stream `RenderSystem.flush()` produces — deterministic, no rasterisation. `tests/integration/test_demos_render.py` asserts each demo draws a non-flat frame.
- `tools/agent_view.py` — boots a demo headlessly, drives it, writes PNG frames, for agent visual inspection.
- `pyguara.__version__` (via `importlib.metadata`).

### Fixed
- **Physics collision tunnelling** — fast bodies passed through thin static geometry; solver substepping added. (#24, #25)
- **Blank window under vsync** — SDL silently promoted the display to an OpenGL surface that never presented software blits; vsync is dropped with a warning when that happens. (#21)
- **Batcher counted the viewport origin twice** — invisible at fullscreen, displaced everything under a letterboxed viewport. Batcher and particle system unified on `Camera2D.screen_offset()`. (#22)
- `Camera2D` accepted zero/negative zoom and then produced coordinates six orders of magnitude out or raised `ZeroDivisionError`; the setter now rejects non-positive values.
- `ToolManager` double-ran a tool on repeat registration (twice per frame); `PerformanceMonitor` fed a `0.0` FPS sample on any `dt <= 0`, dragging the rolling average.
- `InputContext` was inert end to end (no setter); gamepad identity was keyed on the pygame device index instead of the SDL instance id, so unplugging a non-last pad flagged the wrong one.
- `pyguara atlas` silently dropped a sprite on a filename-stem collision and cropped a sprite wider than the atlas; both now raise.
- **Docs that described APIs which never existed** — `pyguara.log.config.setup_logging`, an entire `pyguara.error` hierarchy, `IPhysicsEngine.get_body`, `Collider(radius=)`, `EntityManager.add_component`. `tests/test_docs_api.py` now guards every `pyguara`-dotted reference under `docs/`. (#30)
- Roughly sixty smaller correctness fixes across every subsystem — see the `REFACTOR_STATE.md` iteration log.

## [0.4.0] - 2026-06-03

### Added
- **Click-Based build CLI Command**: Added `pyguara build` using PyInstaller to package games into standalone executable directories/binaries, including automatic asset mapping.
- **Headless Validation Suite**: Added `games/validate_demos.py` to automatically run and test all demo games for 30 ticks under headless SDL drivers (`dummy` driver setup).
- **Zero to Hero Tutorial Guide**: Created the comprehensive walkthrough guide `docs/guides/zero_to_hero.md` explaining booting, ECS, inputs, physics, UI, and compilation.
- **Compiler CLI Unit Tests**: Created unit tests in `tests/test_build_tool.py` for Click CLI and PyInstaller argument builders.

### Fixed
- **Platformer System Crash**: Fixed crash in `PlatformerSystem` when handling entities lacking a `Collider` component.
- **Headless Test Key Modifiers Crash**: Wrapped `pygame.key.get_mods()` in `pyguara/input/manager.py` with try-except block to support headless/non-windowed testing environments.
- **Broken Documentation References**: Removed non-existent brand guide links in `index.md`.

### Removed
- **Obsolete Scene Files**: Removed `pyguara/app_scene.py` (legacy scene class) and duplicate `pyguara/scene/__init__py` (incorrect extension file).

### Added - Advanced Graphics Pipeline (P1-011)

#### Multi-Pass Render Graph
- New `RenderGraph` orchestrator for multi-pass rendering
- `FramebufferManager` for FBO lifecycle management (create/resize/release)
- `BaseRenderPass` abstract class for render pass implementations
- New protocols: `IFramebuffer`, `IRenderPass` in `graphics/protocols.py`

#### Render Passes
- `WorldPass`: Renders sprites/geometry to world framebuffer
- `LightPass`: Renders dynamic lights with additive blending to light map
- `CompositePass`: Multiplies world texture by light map for final lit scene
- `PostProcessPass`: Executes post-processing effect stack
- `FinalPass`: Blits composed result to screen via fullscreen quad

#### Material System
- `Material` dataclass combining shader, texture, and uniforms
- `Shader` wrapper with uniform caching
- `ShaderCache` for avoiding redundant shader compilation
- `DefaultMaterialManager` with inline default shaders
- Material-based batching: sort by `(layer, material_id, z_index)`
- Backward compatible: sprites without materials use default

#### 2D Dynamic Lighting
- `LightSource` component with color, radius, intensity, and falloff
- `AmbientLight` component for global scene illumination
- `LightingSystem` queries and manages light entities
- Radial gradient lights with configurable quadratic falloff
- Light map compositing with ambient color base

#### Post-Processing Effects
- `PostProcessStack` with ping-pong FBO management
- `PostProcessEffect` base class for screen-space effects
- `BloomEffect`: threshold extraction, Gaussian blur, additive composite
- `VignetteEffect`: edge darkening with configurable radius/softness
- Chainable effects with enable/disable per effect

#### GLSL Shaders
- `fullscreen_quad.vert`: Generates fullscreen quad via gl_VertexID
- `blit.frag`: Simple texture copy
- `light.vert` / `light.frag`: Radial gradient light rendering
- `composite.frag`: World * lightmap multiplication
- `bloom_threshold.frag`: Bright pixel extraction
- `blur.frag`: Separable 9-tap Gaussian blur
- `bloom_composite.frag`: Additive bloom compositing
- `vignette.frag`: Edge darkening effect

#### Pygame Backend Graceful Degradation
- `PygameLightingSystem`: No-op stub (renders fully lit)
- `PygamePostProcessStack`: Pass-through stub
- `PygameFramebufferManager`: Returns None for all FBOs
- `PygameRenderGraph`: No-op execution
- Game code using advanced features runs unchanged on Pygame

### Changed

#### Application Render Loop
- `Application` now uses `RenderGraph` when available
- Falls back to direct renderer calls when RenderGraph not registered
- UI rendering happens after render graph execution

#### Render Pipeline
- `RenderCommand` and `RenderBatch` now include optional `material` field
- Batching sorts by material ID in addition to layer and z_index
- `Sprite`, `Geometry`, and `Particle` classes have `material` attribute

---

## [0.3.2] - 2026-01-25

### Added

#### Prefab System
- New `pyguara.prefabs` module for data-driven entity creation
- `PrefabData`: template definition with components and metadata
- `PrefabFactory`: creates entities from templates with override support
- `PrefabLoader`: loads prefabs from JSON files
- `PrefabCache`: caches loaded prefabs for performance
- `ComponentRegistry`: maps component names to classes for serialization
- Inheritance support via 'extends' field for prefab composition
- Deep merge for partial component overrides

#### Replay System
- New `pyguara.replay` module for deterministic input recording/playback
- `ReplayRecorder`: records input events with frame-accurate timestamps
- `ReplayPlayer`: plays back recorded input deterministically
- `ReplaySerializer`: saves/loads replays with optional compression
- Seed support for deterministic random state reproduction
- Event handlers for custom playback integration
- Pause/resume and seek functionality

#### Development Tools
- New `pyguara.dev` module for faster development iteration
- `FileWatcher`: monitors files for changes via polling
- `HotReloadManager`: coordinates Python module reloading
- `StatefulSystem` protocol for systems that preserve state across reloads
- `reload_system_class()`: reloads a system while preserving its state

#### Audio Components
- `AudioSource` component: persistent audio with play/stop/loop control
- `AudioListener` component: marks listener position for spatial audio
- `AudioEmitter` component: one-shot fire-and-forget audio events
- `AudioSourceSystem`: processes audio components each frame
- Spatial audio support with distance-based attenuation
- Automatic clip caching for performance

#### Input Rebinding
- Runtime rebinding support in `KeyBindingManager`
- `ConflictResolution` strategies: ERROR, SWAP, UNBIND, ALLOW
- Reverse mapping for fast action → bindings lookup
- Serialization/deserialization for persisting user preferences
- New types: `ConflictResolution`, `RebindResult`, `BindingConflict`

#### ECS Improvements
- `Archetype` class for cache-friendly component storage
- `ArchetypeGraph` for tracking component transitions
- Parallel arrays for improved iteration performance
- Swap-and-pop removal for O(1) entity deletion

#### Lifecycle Improvements
- `cleanup()` method added to `IPhysicsEngine` protocol
- `cleanup()` method added to `SceneManager`
- `cleanup()` method added to `PhysicsSystem`

### Changed

#### Application Lifecycle
- Game loop now wrapped in try/except/finally for robust cleanup
- `KeyboardInterrupt` handled gracefully
- Critical errors logged with stack traces before shutdown
- Cleanup guaranteed even with `sys.exit()`

#### Scene Serializer
- Refactored to use `ComponentRegistry` instead of hardcoded component map
- Supports custom components via registry
- Fallback to legacy deserialization for complex types

#### Event Protocol
- `Event` protocol now uses class attributes instead of properties
- Simpler implementation for dataclass-based events

### Tests
- All 1018 tests passing (up from 887 in v0.3.1)
- New test files:
  - `test_input_rebinding.py` (23 tests)
  - `test_audio_components.py` (29 tests)
  - `test_prefab.py` (18 tests)
  - `test_replay.py` (25 tests)
  - `test_hot_reload.py` (36 tests)

---

## [0.3.1] - 2026-01-20

### Added

#### UIRenderer Protocol Enhancements
- Added `width` parameter to `draw_circle()` for outline support
- Added `draw_polygon()` method for shape rendering
- Both `PygameUIRenderer` and `GLUIRenderer` updated with new methods

#### Test Coverage Improvements
- Added 57 comprehensive MetaLoader tests covering:
  - TextureMeta, AudioMeta, SpritesheetMeta dataclasses
  - Type inference from file extensions
  - Caching behavior and roundtrip integrity
  - Error handling (invalid JSON, missing files, unknown types)

### Changed

#### Backend-Agnostic Debug Tools
- Refactored `PhysicsDebugger` to use UIRenderer protocol instead of direct pygame access
- Refactored `TransformGizmo` to use UIRenderer protocol methods
- Debug tools now work with any renderer backend (Pygame, ModernGL)

### Documentation
- Updated v0.3.0 assessment document with all issues resolved
- Marked all beta blockers as complete
- Updated test coverage gaps status

### Tests
- All 887 tests passing (up from 742 in v0.3.0)
- New test files: `test_meta.py` (57 tests)
- Previous additions: `test_tools.py`, `test_scene_serializer.py`, `test_spatial_audio.py`

---

## [0.3.0] - 2026-01-18

### Added - ModernGL Rendering Backend & P3 Polish 🚀

#### P1-010: ModernGL Rendering Backend
- Implemented GPU-accelerated rendering with OpenGL 3.3+ Core Profile
- Hardware instancing for efficient batch rendering (10,000+ sprites at 60 FPS)
- New `PygameGLWindow` backend for OpenGL context management
- New `ModernGLRenderer` with instanced sprite rendering
- New `GLTexture` and `GLTextureFactory` for GPU texture management
- New `GLTextureLoader` for loading textures to GPU
- New `GLUIRenderer` with hybrid pygame/OpenGL UI compositing
- GLSL shaders for instanced sprite rendering (`sprite.vert`, `sprite.frag`)
- Orthographic projection with Y-inverted coordinates (pygame compatibility)
- Alpha blending support (SRC_ALPHA, ONE_MINUS_SRC_ALPHA)

#### Backend Selection System
- Added `RenderingBackend` enum to `WindowConfig` (PYGAME, MODERNGL)
- Backend selection in bootstrap based on configuration
- Seamless switching between pygame and ModernGL renderers

#### TextureFactory Protocol
- Added `TextureFactory` protocol for backend-agnostic texture creation
- Implemented `PygameTextureFactory` for pygame backend
- Implemented `GLTextureFactory` for ModernGL backend
- Refactored `SpriteSheet` to use Pillow instead of pygame
- Added `SpriteSheet.from_image()` class method for in-memory images

#### P2-012: Logging Standardization
- Replaced all `print()` calls in library code with proper `logging`
- Added loggers to: window, animation, audio, tools, editor, headless renderer
- Consistent log levels (DEBUG for internal ops, INFO for lifecycle, ERROR for failures)

#### Error Message Quality Pass
- Added `exc_info=True` to all exception handlers for stack traces
- Improved error messages with contextual information
- Enhanced config manager error messages with file paths
- Enhanced persistence manager error messages with keys
- Enhanced physics backend error messages with type information

### Changed
- `UIRenderer` protocol now includes `present()` method for GL compositing
- `Application` and `Sandbox` now call `ui_renderer.present()` in render loop
- Improved import organization in editor modules

### Dependencies
- Added `moderngl>=5.8.0` for GPU rendering
- Added `numpy>=1.26.0` for efficient data packing

### Tests
- All 742 tests passing
- Full type checking compliance (mypy)
- Code quality passing (ruff)

### Documentation
- Updated logging-refactor.md with completion status
- Updated product-enhancement-proposal.md to Phase 3

---

## [0.2.0] - 2026-01-10

### Added - All P0 Critical Issues Resolved (7/7 Complete) 🎉

#### P0-001: Component Removal Tracking (ECS)
- Added component removal tracking in EntityManager
- Entities now properly clean up component index when components are removed
- Fixed potential memory leaks from orphaned component references

#### P0-002: DIScope Public API (DI)
- Added public `get()` method to DIScope class
- Scoped services can now be resolved within scope context
- Improved scope lifecycle management

#### P0-003: UI Event Type Enum (UI)
- Created UIEventType enum for type-safe UI events
- Replaced magic strings with structured event types
- Enhanced UI event handling consistency

#### P0-004: Resource Memory Leak (Resources)
- Implemented reference counting for resources
- Added automatic unloading of unused resources
- Added `unload()` method for manual resource cleanup
- Fixed memory leaks in long-running applications

#### P0-005: Error Handling Strategy (Events/DI)
- Added ErrorHandlingStrategy enum (LOG, RAISE, IGNORE)
- Configurable error handling in EventDispatcher
- Configurable error handling in DIContainer
- Enhanced error messages with full context and stack traces
- Default fail-fast behavior for development

#### P0-006: Gamepad Support (Input)
- Implemented comprehensive GamepadManager class
- Added GamepadButton enum (17 buttons: A, B, X, Y, bumpers, triggers, D-pad)
- Added GamepadAxis enum (6 axes: left stick, right stick, triggers)
- Hot-plug detection for controller connect/disconnect
- Multi-controller support (4+ simultaneous controllers)
- Configurable deadzone for analog inputs
- Rumble/vibration support (platform-dependent)
- Event-driven and polling APIs
- 9 comprehensive gamepad tests

#### P0-007: Audio System (Audio)
- Implemented AudioManager for high-level audio coordination
- Enhanced IAudioSystem protocol with 9 new methods
- Three-level volume control (Master → Category → Per-Sound)
- Complete playback control (play, stop, pause, resume)
- Channel management with ID tracking for SFX
- Looping support (infinite and finite)
- Music streaming from disk
- Fade in/out support for music transitions
- 32 simultaneous sound channels
- Resource manager integration
- 23 comprehensive audio tests

### Changed
- Enhanced EventDispatcher with error handling
- Enhanced DIContainer with error handling
- Improved ResourceManager with reference counting
- Updated InputManager with GamepadManager integration
- Enhanced PygameAudioSystem with volume hierarchy

### Tests
- Added 169 new tests across all modules
- All tests passing (ECS, DI, Events, Resources, Input, Audio, UI)
- Full type checking compliance (mypy)
- Code quality passing (ruff)

### Documentation
- Added 7 implementation plan documents (.github/IMPLEMENTATION_P0-*.md)
- Added PHASE1_SETUP_COMPLETE.md
- Updated Product Enhancement Proposal
- Added comprehensive API examples

### Performance
- Gamepad polling: < 0.1ms per frame
- SFX playback: < 0.1ms (cached in memory)
- Resource cleanup: Automatic reference counting

## [0.1.0] - 2026-01-05

### Initial Release
- Core ECS (Entity-Component-System) architecture
- Dependency Injection container
- Event dispatcher system
- Basic rendering pipeline (pygame-ce backend)
- Physics integration (pymunk)
- Input management (keyboard, mouse)
- Basic audio stub
- Resource management
- UI system with components
- Scene management
- Configuration system

---

[0.9.0]: https://github.com/wedeueis/pyguara/compare/v0.8.0-alpha...v0.9.0-alpha
[0.8.0]: https://github.com/wedeueis/pyguara/compare/v0.7.0-alpha...v0.8.0-alpha
[0.7.0]: https://github.com/wedeueis/pyguara/compare/v0.6.0-alpha...v0.7.0-alpha
[0.6.0]: https://github.com/wedeueis/pyguara/compare/v0.5.0-alpha...v0.6.0-alpha
[0.5.0]: https://github.com/wedeueis/pyguara/compare/v0.4.0-alpha...v0.5.0-alpha
[0.4.0]: https://github.com/wedeueis/pyguara/compare/v0.3.2...v0.4.0
[0.3.2]: https://github.com/wedeueis/pyguara/compare/v0.3.1...v0.3.2
[0.3.1]: https://github.com/wedeueis/pyguara/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/wedeueis/pyguara/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/wedeueis/pyguara/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/wedeueis/pyguara/releases/tag/v0.1.0
