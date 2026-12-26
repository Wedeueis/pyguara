# Decision log -- choice points resolved during implementation

Collected from merged PRs' `## Decisions` sections. A feature PR does not
edit this file; see `docs/agents/branching.md`.

## Fork as a separate private repository with full history
- **Context:** Isolating the columnar/native-runtime work from `Wedeueis/pyguara` so the original engine carries none of the risk.
- **Alternatives:** (a) a long-lived branch in the original repo; (b) a GitHub fork (not possible into the same account); (c) a fresh repo seeded with a squashed snapshot; (d) a new repo carrying the full history, with the original as a push-disabled `upstream` remote.
- **Chose:** (d). Full history keeps `git blame` and the SHAs the ADRs cite, and `upstream` lets fixes from the original be merged in while a disabled push URL makes writing back to it impossible by accident. Private and named `pyguara-next` as reversible defaults.
- **Tags:** repository, fork, risk

## Sparse sets with deferred order-preserving compaction, not archetype tables
- **Context:** Choosing the storage layout for the native column store (`rust/src/world.rs`).
- **Alternatives:** (a) archetype tables -- aligned columns across components, but an entity moves tables on every add/remove and row order follows swap-removes; (b) sparse set per component with swap-remove -- O(1) removal, reorders rows; (c) sparse set per component with tombstones compacted in insertion order at `flush()`.
- **Chose:** (c). Query order is part of the simulation here (#324), and the existing `EntityManager` already defers index cleanup to the frame boundary, so (c) reproduces today's ordering and removal semantics exactly. Archetypes stay a candidate to price once render extraction exists.
- **Tags:** ecs, columnar world, determinism

## f64 columns for simulation floats
- **Context:** Picking the dtype a Python `float` field maps to.
- **Alternatives:** f32 (half the memory, what the GPU wants, what the particle pools use) or f64 (what Python computes in).
- **Chose:** f64. A column must hold exactly the value Python wrote or every system reading it diverges from the object ECS in its last bits, which is the tolerance regime the pools needed and gameplay state cannot accept. f32 remains available as an explicit dtype and is where a render pack would convert.
- **Tags:** columnar world, determinism, parity

## Structural changes raise while array views are alive
- **Context:** A NumPy array over a column holds a raw pointer into a `Vec` that a later insert may reallocate.
- **Alternatives:** (a) invalidate views on change and raise on later access -- NumPy cannot be told its memory is gone; (b) chunked storage with stable addresses -- views stop being one contiguous array; (c) count live buffer exports and refuse any reallocating or compacting change while the count is non-zero, as `bytearray` does.
- **Chose:** (c). It is the only option that is memory-safe with a plain contiguous `ndarray`, and it fails loudly at the offending write with a `BufferError`.
- **Tags:** columnar world, memory safety, numpy

## The native world has no Python fallback
- **Context:** Whether `pyguara.columnar` follows the two-store pattern of ADR 0004.
- **Alternatives:** write a pure-Python column store alongside and a parity suite, or load through `native.require_extension()` as audio and net do.
- **Chose:** no fallback. The point of the fork is native ownership of state; a NumPy-backed twin would double the work being priced and its parity suite would test nothing the object ECS comparison does not.
- **Tags:** native boundary, columnar world

## Native descriptors for view access, not Python properties
- **Context:** A held view's `Vector2` read measured 350 ns against `Transform.position`'s 37 ns, with the view built from Python `property` objects calling `NativeWorld.get_pair`.
- **Alternatives:** (a) keep properties and accept it; (b) a native view class resolving names in `__getattr__` -- only reached after normal lookup fails, so it pays for the failure first; (c) a native `RowView` base with one native `FieldAccessor` descriptor per field on a generated subclass.
- **Chose:** (c). The interpreter calls `tp_descr_get` directly, so there is no Python frame and no argument tuple. Reads went 350 -> 170 ns for a vector and 105 -> 67 ns for a scalar; writes reached parity with `Transform` (88 vs 94 ns).
- **Tags:** columnar world, performance, native boundary

## Build Vector2 through tuple's own constructor, not a raw allocation
- **Context:** Returning a `Vector2` from a native read without paying 210 ns for `Vec2d.__new__`.
- **Alternatives:** (a) call `Vector2(x, y)` from Rust; (b) `PyType_GenericAlloc` plus `PyTuple_SetItem`, the cheapest; (c) call `tuple`'s `tp_new` slot with the subclass, i.e. `tuple.__new__(Vector2, (x, y))` without the Python call.
- **Chose:** (c). (b) leaves the tuple header to zero-initialisation, and the wheel is `abi3` so it runs on interpreters newer than the one it was built for -- a CPython that caches a tuple's hash in its header would get 0 instead of the "not computed" sentinel and hash every vector alike. (c) runs the allocator that owns the layout.
- **Tags:** columnar world, abi3, memory safety


## Target the profile, not the plan: wall probes before columnar storage
- **Context:** Asked to make the current Reclaimer run much faster on the fork. Profiled it first: at 200 enemies, `CharacterMover`'s per-pixel `overlap_box` was 31% of a rendered frame and half of a host tick, each probe building a `pymunk.Body` and `Poly` in Python.
- **Alternatives:** (a) continue the columnar world into `Transform`/`EntityManager`, the architecture the report leads with; (b) cache and reuse the probe shape in Python; (c) move the swept move itself native.
- **Chose:** (c). The profile says columnar storage would not touch Reclaimer's top costs, and the owner had already ruled (2026-11-09) that the mover waits for a native sweep rather than a Python fix.
- **Tags:** performance, character mover, reclaimer

## A mirror that answers only when certain, not a second collision engine
- **Context:** Making the mover's overlap queries native while Chipmunk stays the physics backend.
- **Alternatives:** (a) reimplement Chipmunk's box and segment queries bit-exactly in Rust; (b) a Rust static-collision backend replacing pymunk for wall-only worlds; (c) a native mirror of the static boxes that returns "certainly clear", "certainly this box" or "ask Chipmunk", deferring anything within 1e-6 px of touching and any multi-box overlap.
- **Chose:** (c). Exactness holds by construction instead of by matching another library's float operations, so it cannot diverge -- only decline. (a) would be a parity obligation against code this project does not own.
- **Tags:** physics, native boundary, parity

## The mirror turns itself off for anything but static axis-aligned boxes
- **Context:** Which spaces may be answered from the mirror.
- **Alternatives:** track dynamic and kinematic bodies in the mirror and refresh them per step, or mirror only when every solid in the space is a static, unrotated box and otherwise return None.
- **Chose:** the second. It is exactly the level-geometry world a mover sweeps against, and a space with anything richer keeps today's behaviour untouched.
- **Tags:** physics, native boundary

## Geometry read from each shape's cached bounding box
- **Context:** Where the mirror reads a wall's extent from.
- **Alternatives:** compute it from the body's position plus the collider's dimensions, or read `shape.bb`.
- **Chose:** `shape.bb`. Chipmunk does not reindex a static body that is repositioned, so its queries keep answering from the old place; the cached box is what those queries test, and the mirror has to share the quirk to stay identical.
- **Tags:** physics, parity

## A shared flag instead of a callback for "a static body moved"
- **Context:** The body adapter must tell the engine to rebuild the mirror when a static body is repositioned.
- **Alternatives:** give the adapter a bound method of the engine, or share a one-element list both can set.
- **Chose:** the list. The bound method made every adapter reference the engine, and Studio's scene snapshot deep-copies `RigidBody` handles: the copy walked into the engine and failed a Studio test.
- **Tags:** physics, studio

## The mover accepts a tuple, not "anything but None"
- **Context:** `CharacterMover` finds the optional `sweep_box` with `getattr`.
- **Alternatives:** a `runtime_checkable` capability protocol and `isinstance`, or checking the returned value's type.
- **Chose:** `type(swept) is tuple`. A `MagicMock` engine satisfies any `getattr` and any structural `isinstance`, and nine existing tests pass one; only the answer's type tells a real engine from a double.
- **Tags:** physics, testing

## One integration branch, `next`, instead of a branch per increment from main
- **Context:** The repo's rule is that every independent branch is cut from `main` and gets its own PR. The increments here are independent of each other, but each one has to be measured against Reclaimer together with all the others.
- **Alternatives:** separate branches from `main`, merged into a throwaway branch for every measurement; or one integration branch carrying one commit per increment.
- **Chose:** `next`, one commit per increment. Nothing here is being reviewed into `main` yet, and the commits stay split so each can be lifted onto its own branch when it is.
- **Tags:** repository, workflow

## wgpu for the renderer, behind the existing protocols
- **Context:** Asked to replace the most critical infrastructure first, naming the OpenGL stack.
- **Alternatives:** (a) keep ModernGL and fix its UI upload (issue #334); (b) SDL's own GPU API through a newer SDL; (c) wgpu in the Rust extension behind `IRenderer`/`UIRenderer`.
- **Chose:** (c). OpenGL 3.3 is deprecated on macOS and absent from the browser, so fixing (a) improves a backend with no future. wgpu reaches DX12, Metal, Vulkan, GL and WebGPU from one code path and lives beside the rest of the native code. It grows the extension from 2.6 MB to 7.6 MB.
- **Tags:** renderer, wgpu, platform

## Stage A renders offscreen and presents by copying into the pygame window
- **Context:** The first wgpu increment needs a way to show a frame.
- **Alternatives:** go straight to a swapchain on the SDL window's native handle, or render offscreen and blit a readback to the pygame surface.
- **Chose:** offscreen plus readback first. It can be verified here, headless, against the pygame renderer's own pixels, before any platform's window handle is involved. The readback costs about 19 ms a frame on this machine, so the backend is opt-in and stage B (the swapchain) is what makes it usable.
- **Tags:** renderer, wgpu, verification

## One instanced quad pipeline; a primitive is a row
- **Context:** How the native renderer represents rectangles, circles, lines, sprites and text.
- **Alternatives:** separate pipelines per primitive kind (as the ModernGL renderer has for sprites and shapes), or one pipeline whose fragment shader branches on a per-instance kind.
- **Chose:** one pipeline. Painter's order must be kept across kinds, and a separate pipeline per kind breaks a batch every time the kind changes; with one, a batch breaks only on a texture or scissor change. 600 mixed rectangles, circles and lines are one draw call.
- **Tags:** renderer, wgpu, batching

## Match the pygame renderer's pixels, not the ModernGL renderer's
- **Context:** Which existing backend the new one is held to.
- **Alternatives:** ModernGL (the other GPU backend) or pygame (software).
- **Chose:** pygame. It is what Reclaimer runs on, and its conventions are checkable without a GPU on the reference side. That meant learning them: a circle is centred on a pixel's corner and drawn 0.25 px inside its radius; a thick line is thickened along its minor axis, not across itself, and an even width sits half a pixel towards positive.
- **Tags:** renderer, parity

## Text stays rasterised by pygame.font, cached white and tinted
- **Context:** Drawing text on the GPU.
- **Alternatives:** native shaping and a glyph atlas now, or `pygame.font` into a cached texture per string.
- **Chose:** `pygame.font`, rendered once in white and tinted by the instance colour, so one texture serves every colour and every step of a fade. Glyphs are then identical to the pygame backend's. Native shaping is its own workstream.
- **Tags:** renderer, text

## Keep pygame's texture type and image loader for the wgpu backend
- **Context:** What a `Texture` is under the new backend.
- **Alternatives:** a new GPU texture type with its own loader and factory, or keep `PygameTexture` (a CPU surface) and upload it on first draw.
- **Chose:** keep it. No new loader, the UI's `as_surface` path works unchanged, and nothing reads pixels back from the GPU. The cost is one copy of each image in system memory.
- **Tags:** renderer, resources

## A device-open panic becomes RuntimeError, and the pixel suite also runs in a clean process
- **Context:** wgpu's GL backend panics with EGL `BadAccess` if another OpenGL context is current, which is the case inside a full test run after the ModernGL tests.
- **Alternatives:** let the `PanicException` propagate; skip the suite whenever a device cannot be opened; or convert the panic and add a wrapper test that runs the suite in a fresh interpreter.
- **Chose:** convert and wrap. Skipping alone would leave a full run green having drawn nothing, which is the failure this repo's own instructions warn about for its parity suites.
- **Tags:** renderer, testing

## Present to the SDL window's own handle; keep pygame for the window and input
- **Context:** Stage B needs a swapchain.
- **Alternatives:** replace the window too, with winit, in the same step; or keep the pygame/SDL window and hand its native handle (HWND, X11 window, Wayland surface) to wgpu.
- **Chose:** keep the window. It changes one thing at a time: input, events and every test that opens a pygame display are untouched, and the windowing swap stays its own workstream.
- **Tags:** renderer, wgpu, window

## Choose the window kind by SDL's driver name
- **Context:** `pygame.display.get_wm_info()` returns a dictionary describing the native window.
- **Alternatives:** infer the platform from which keys are present, or ask `pygame.display.get_driver()`.
- **Chose:** the driver name. On X11 the dictionary also carries `surface` and `shell_surface`, the Wayland members of the same C union, holding leftover bytes; inferring from keys read them as a Wayland surface and crashed the process. Regression-tested in `tests/test_wgpu_window.py`.
- **Tags:** renderer, window, crash

## Always render offscreen, then copy to the window
- **Context:** Where the frame is drawn when a swapchain exists.
- **Alternatives:** draw straight into the swapchain's texture, or keep drawing into the offscreen target and copy it across in a second pass.
- **Chose:** offscreen plus a copy, for now. `read_pixels` -- and so headless capture and the pixel suite -- works identically with or without a window, and the swapchain's format (often BGRA, sometimes sRGB) never reaches the drawing pipeline. It costs one extra pass, which is recorded in the plan as something to take back.
- **Tags:** renderer, wgpu

## Measure the batched draw interface before building it, and defer it
- **Context:** Workstream 2 was next; the plan said per-primitive drawing was "most of the 53%".
- **Alternatives:** build `ShapeBatch` support in the pygame and wgpu backends and port Reclaimer's view; or measure the split first.
- **Chose:** measure. `draw_world` was 2.6 ms of 6.6 ms at 200 enemies, about 1.5 ms of it in renderer calls and 1.0 ms in the view's own Python, so a batch call could save about 1.2 ms. The top-down step was 1.28 ms with more of it removable, and the user chose it.
- **Tags:** performance, renderer, measurement

## Batch the top-down step through the engine, keep `step_body` as the reference
- **Context:** The Python around each native sweep cost about 6.4 us per body.
- **Alternatives:** make `step_body` leaner in Python; move the whole `TopDownSystem` (separation too) into Rust; or one engine call taking a row per body and returning per-body results or None.
- **Chose:** the per-body-row call, `step_bodies`, offered by the engine like `sweep_box` is. Exact because the mirror only exists for all-static worlds, so the order of moves cannot matter. Separation stays in Python because its order does matter and it costs 0.06 ms. `step_body` stays unchanged for client prediction.
- **Tags:** physics, native, parity

## Hand the centre across already offset
- **Context:** Rust could add the collider offset itself, which would be one fewer Python operation per body.
- **Alternatives:** add in Rust, or have Python pass the centre exactly as `collider_bounds` computes it.
- **Chose:** Python passes the centre. With no collider `step_body` adds nothing, and `-0.0 + 0.0` is `+0.0`, so adding a zero offset is not bit-identical. Pinned by a dedicated test, the only one that catches it.
- **Tags:** parity, floats

## Trim the FSM's per-tick cost in the engine, leave the brains to the game
- **Context:** Enemy brains were named as the next largest host cost. Split unprofiled: 0.81 ms of 3.62 ms, of which about 0.5 ms is Reclaimer's own state code and about 0.3 ms the engine's `AISystem`/`StateMachine`.
- **Alternatives:** rewrite Reclaimer's `_Chase`/`nearest_target` in the fork's Reclaimer worktree; a native FSM; or only make the engine's dispatch leaner.
- **Chose:** the engine's dispatch only. Skip the transition table when none is declared, reuse the empty pending-event list, and read each `AIComponent` field once. 0.81 to 0.74 ms, tick hash unchanged. Game changes made in the fork's worktree would never reach Reclaimer itself, and a native FSM cannot help states written in Python.
- **Tags:** performance, ai, parity

## Stage C's demo check: compare whole frames on a pinned clock, in clean processes
- **Context:** The plan named "the visual snapshot suite and the demos" as stage C's check. The snapshot suite records backend calls through a recording renderer, so it never touches a backend.
- **Alternatives:** extend the snapshot suite; extend `test_demos_render` (not-blank only); or render each pygame demo on both backends and compare frames.
- **Chose:** compare frames, every pixel within 2/255, each render in its own process with the clock pinned to 1/60 s and `PYTHONHASHSEED=0`, and the pygame frame rendered twice so an unreproducible demo fails as that rather than as a renderer bug. Without the pinned clock `ecs_mental_model` differed by 4 px only because wgpu's headless frames are slower.
- **Tags:** renderer, testing, parity

## Move a sprite batch's placement into Rust, in f64, keeping the Python loop as the reference
- **Context:** `render_batch` cost 0.5-1.2 us a sprite, nearly all of it Python placing each sprite before its `quad` call.
- **Alternatives:** vectorise the placement in NumPy, as the ModernGL packer does; or port the loop to Rust.
- **Chose:** Rust, taking the batch's lists as pyo3 extracts them, with the loop's arithmetic in f64 and in its order. Rust's `f64::cos` is the platform libm, as `math.cos` is, so the frames are byte-identical to the old loop, which stays as `sprites_one_by_one` and is what the test compares against. NumPy's own trig gives no such promise.
- **Tags:** renderer, native, parity, performance

## Defer `ShapeBatch` on wgpu to stage D
- **Context:** `render_shapes` was listed in stage C.
- **Alternatives:** take the rows as ModernGL draws them; convert them in Rust to wgpu's pygame-matching primitives; or defer.
- **Chose:** defer. Its consumers are the four GL demos, which need stage D to run on wgpu at all, and in Reclaimer `Sparks` averages 5 live and 0.04 ms a frame. Taking the rows as they are would also make sparks look different depending on which path drew them, a choice better made with those demos in front of it.
- **Tags:** renderer, scope

## Warn once on a material under wgpu rather than dropping it silently
- **Context:** A material is a GLSL program; wgpu runs WGSL.
- **Alternatives:** silent, as pygame does; raise; or draw without it and log once.
- **Chose:** draw without and log once. Raising would stop a game that runs today on pygame; silence leaves an author guessing why a shader has no effect.
- **Tags:** renderer, materials

## Stage D: one pass hierarchy on a GraphicsDevice, shaders in both languages until E
- **Context:** Passes and effects received a `moderngl.Context` and ran GLSL; two demos ship their own GLSL passes. The user chose a neutral API with WGSL, held to ModernGL's frames.
- **Alternatives:** wgpu twins of every pass beside the ModernGL ones; translate GLSL with naga; or one hierarchy over a device that runs either language.
- **Chose:** one hierarchy. `GraphicsDevice.run(shader, inputs, uniforms, output, blend, viewport, clear)`; `FullscreenShader` carries `glsl` and `wgsl`; `ModernGLDevice` and `WgpuDevice` run them. `RenderGraph`/`FramebufferManager` accept a device or a bare context (wrapped), so no existing caller changed. Stage E deletes the GLSL and the context path.
- **Tags:** renderer, architecture, render-graph

## Devices are an ABC, not a Protocol
- **Context:** The graph must tell a device from a ModernGL context, and unit tests pass `MagicMock` as the context.
- **Alternatives:** a runtime-checkable Protocol; duck-typing on an attribute.
- **Chose:** an abstract base class. A mock satisfies any runtime-checkable protocol and has every attribute, so either alternative would treat a mock context as a device. Unit-tested.
- **Tags:** architecture, testing

## WGSL's uv has its origin top-left; GLSL's bottom-left; ports flip deliberately
- **Context:** GL framebuffer rows run bottom-up, wgpu's top-down.
- **Alternatives:** flip every wgpu target to imitate GL; or let each language use its own native convention and flip in the shaders that have a direction.
- **Chose:** native conventions. Shaders that only sample at `uv` port unchanged; directional ones (rain, rising heat, light positions) flip `y` in their WGSL. The graph test's picture carries a corner marker so an upside-down port fails.
- **Tags:** renderer, shaders, parity

## Input buffers sample linear and repeating, as GL framebuffer textures do
- **Context:** The sampler wgpu's fullscreen passes read inputs through.
- **Alternatives:** clamp-to-edge, the usual choice; or ModernGL's defaults.
- **Chose:** ModernGL's -- linear, repeat. Effects were written against them, and one offsetting UVs near an edge reads the far side on GL; clamping would change those edge pixels.
- **Tags:** renderer, parity

## Pin the clock and seed unseeded streams to compare GL demo frames
- **Context:** Checking the D1 refactor left the GL demos unchanged.
- **Alternatives:** compare pass-level tests only; or compare whole demo frames before and after.
- **Chose:** whole frames, byte for byte, through a wrapper of `agent_view` that pins `PygameClock` to 1/60 s and gives an unseeded `RandomStream` seed 0. Unpinned, five of six differed from themselves; `true_coral` is unseeded by design.
- **Tags:** testing, parity

## Procedural shaders are ported in GL's coordinate convention
- **Context:** Heat haze and storm hash screen position into noise.
- **Alternatives:** port in wgpu's top-left convention and accept different noise; or rebuild GL's `v_uv` (y up) in the WGSL and flip only at the texture read.
- **Chose:** GL's convention. The same inputs give the same noise, so the frames can be compared exactly; a mirrored port would draw a different storm, not a flipped one. Sabotage-tested.
- **Tags:** shaders, parity

## Keep the heat haze's inverted horizon in the port
- **Context:** Measured on ModernGL, ground heat builds towards the top of the frame; the docstring says bottom.
- **Alternatives:** fix it in the WGSL only; fix both; or port it as it is.
- **Chose:** port it as it is and record it. Fixing one side breaks the comparison that proves the port, and fixing both changes how `protocolo_bandeira` looks -- a decision for the user, made separately.
- **Tags:** shaders, bug, parity

## ShapeBatch on wgpu follows ModernGL's shapes, not pygame's
- **Context:** A batch's rows use ModernGL's conventions (capsule lines, distance-tested circle edges); wgpu's per-primitive calls match pygame.
- **Alternatives:** convert rows to pygame-style primitives in Rust; or port `shape.vert/frag` as they are.
- **Chose:** port them. The only producer is `Sparks`, and the four GL demos that use it were made to look like ModernGL, which stage D holds them to. Side effect: Reclaimer's sparks on wgpu become capsules.
- **Tags:** renderer, parity

## Defer materials to stage E
- **Context:** Materials were listed in D4.
- **Alternatives:** design a WGSL sprite-material API now; or defer.
- **Chose:** defer. No game, demo or Reclaimer uses a material; the API is a wrapped ModernGL `Program`. With no consumer, nothing would check the design. On wgpu a material is drawn without, with a warning once.
- **Tags:** renderer, scope

## Compare 8-bit buffers on colour; alpha is a known divergence
- **Context:** The shape case differed on 700 pixels, almost all in alpha.
- **Alternatives:** make wgpu blend alpha as GL does; or compare colour and state the divergence.
- **Chose:** colour. GL lowering a buffer's alpha under translucent draws is the worse behaviour (the final blit then shows the window's previous frame through), and imitating it would make wgpu wrong to make the test pass.
- **Tags:** renderer, testing, parity

## Sprite materials: the author writes one function, the engine owns the vertex stage
- **Context:** The user asked for per-sprite shaders after materials had been deferred.
- **Alternatives:** let a material supply its own vertex shader, as the ModernGL `Shader` route allows; or a fragment-only `material(sprite)` on the engine's vertex stage.
- **Chose:** fragment-only. A material sprite is then placed, batched and ordered exactly as a plain one, which is what lets each material be tested against a plain draw byte for byte; a custom vertex stage is a later addition if a game needs one. Natively a material is a pipeline variant with a third bind group, carried per run.
- **Tags:** renderer, materials, api

## Test materials against plain draws on the same backend, not across backends
- **Context:** GL and wgpu place sprites by different conventions (wgpu follows pygame).
- **Alternatives:** compare material sprites between backends with a tolerance; or choose material functions whose output a plain draw can also produce.
- **Chose:** the latter, on each backend: identity, inverted texture, uniform tint vs per-sprite tint, mask vs pre-masked texture. Exact, and a dropped tint in the native wrapper fails it.
- **Tags:** testing, materials

## Fix the shape shader's rotation rather than the producers' angles
- **Context:** `shape.vert` rotated from +x towards -y; both producers (`draw_line`, the spark pool) pass `atan2(dy, dx)` in screen space. Every diagonal line and streak on ModernGL was mirrored, and the D4 WGSL port copied it.
- **Alternatives:** negate the angle in each producer and keep the documented "counter-clockwise"; or turn the shader the way the producers measure.
- **Chose:** the shader, in both languages, and correct the layout doc. Two producers agree on the convention and the shader was the odd one out; sprites have their own vertex stage and are unaffected.
- **Tags:** renderer, bug

## Hold the GL demos to ModernGL with a bound, not exactly
- **Context:** Whole demo frames on wgpu against ModernGL differ at every shape edge: wgpu rasterises primitives as pygame does, ModernGL by distance, with round line caps.
- **Alternatives:** make wgpu's primitives match ModernGL's; exact comparison per pass only; or a bounded whole-frame comparison.
- **Chose:** passes exact (`test_wgpu_graph.py`), frames bounded -- 1.5% of pixels over 32 apart, mean 2.0, against measured 0.03-0.98% and 0.03-0.66 -- and sabotage-checked: no lights on wgpu fails four demos by wide margins. wgpu stays matched to pygame, which is what Reclaimer runs on.
- **Tags:** testing, parity

## A config naming the retired backend raises; it does not fall back
- **Context:** Removing ModernGL left configs and `PYGUARA_BACKEND` values naming it. The enum's usual handling of an unknown value is to log and keep the default.
- **Alternatives:** map `moderngl` to `wgpu` silently; log and fall back to pygame; or raise at startup.
- **Chose:** raise, on the user's call: `RenderingBackend._missing_` raises `RetiredBackendError(RuntimeError)` naming both live backends. A `RuntimeError`, not a `ValueError`, so neither the env-override loader nor the config fallback swallows it.
- **Tags:** config, renderer, api

## Port the borderless window chrome to WgpuWindow rather than drop it
- **Context:** Minimise, maximise, drag and close for a borderless window lived only on the GL window, and Studio's title bar uses them.
- **Alternatives:** drop borderless Studio with the GL window; or move the methods across.
- **Chose:** move them. They are SDL window calls with nothing GL in them, and Studio's title bar is what a borderless editor has to close with.
- **Tags:** studio, window

## Delete the isolated wgpu pixel runner along with GL
- **Context:** `test_wgpu_pixels_isolated.py` ran the wgpu pixel suite in a subprocess because wgpu's GL backend panics when another GL context is current, which ModernGL's tests made the case.
- **Alternatives:** keep it as a guard; or delete it.
- **Chose:** delete. With no GL context left in the process there is nothing to isolate from, and it doubled the suite's GPU time.
- **Tags:** testing

## The agent harness loses its `gl` flag
- **Context:** `open_headless(gl=True)` chose SDL's `offscreen` driver so a ModernGL scene could create a context.
- **Alternatives:** keep the flag as a no-op for compatibility; or remove it.
- **Chose:** remove. wgpu renders offscreen under `dummy`, the only caller was a test scenario, and a flag that does nothing invites a wrong belief about what it buys.
- **Tags:** studio, api

## Workstream 3: winit + gilrs for the window and input (user's call)
- **Context:** Taking the wgpu backend's window and input off SDL-through-pygame.
- **Alternatives:** winit + gilrs in the existing crate; SDL3 via the Rust crate (needs a C toolchain and CMake in every wheel build); SDL3 via Python bindings.
- **Chose:** winit + gilrs, on the user's call. Pure Rust, hands wgpu its window directly, and the event loop is pumped once a frame from Python.
- **Tags:** window, input, native

## Workstream 3 also takes images and fonts off pygame (user's call)
- **Context:** Deciding how much of pygame leaves the wgpu path.
- **Alternatives:** window, input and clock only (textures stay `pygame.Surface`); or images and fonts as well.
- **Chose:** images and fonts as well, on the user's call. Done when a wgpu game runs without pygame ever being imported. The software renderer keeps pygame.
- **Tags:** resources, text, native

## Workstream 4 owns the audio device through cpal (user's call)
- **Context:** What making native audio the default includes.
- **Alternatives:** default to native with output still on `pygame.mixer`; or a Rust mixer writing to the device through cpal.
- **Chose:** cpal, on the user's call. On Linux the wheel now links ALSA, which `audio.rs` used to avoid on purpose.
- **Tags:** audio, native, packaging

## The wgpu window goes offscreen only under `PYGUARA_WINDOW=offscreen` (user's override)
- **Context:** Without SDL, nothing makes the wgpu window headless; every test, `agent_view` and the Studio harness asked for it through `SDL_VIDEODRIVER=dummy`.
- **Alternatives:** only a new engine variable (touch every caller); only fall back when no display can be opened (tests would open real windows under WSLg); honour both the SDL variable and a new one.
- **Chose:** I first honoured both; in review the user chose the engine's variable alone. `tests/conftest.py`, `agent_view` and the Studio harness set it; SDL's variable no longer reaches the wgpu window. A failure to open a window still falls back to offscreen, with a warning.
- **Tags:** window, testing, tools

## Synthetic input goes through `post_event` on the window backend, as engine events
- **Context:** `agent_view` injected keys and clicks by posting pygame events into SDL's queue, which a winit window never reads.
- **Alternatives:** a winit-side injection of raw tuples; dispatching straight to `InputManager` (skips the editor's routing and replay); `post_event(engine_event)` on both window backends, returned by the next `poll_events`.
- **Chose:** `post_event`. An injected event takes the same path as a real one, on either backend, and the tool stops needing SDL constants for it.
- **Tags:** window, input, tools

## SIGTERM becomes a QuitEvent on the wgpu window
- **Context:** Off the SDL window, a windowed game ignored SIGTERM: `pygame.mixer` still opened SDL, SDL caught the signal and queued a quit nobody read.
- **Alternatives:** only set `SDL_NO_SIGNAL_HANDLERS` (SIGTERM kills outright, no shutdown, no save flush); a Python handler posting `QuitEvent`, as SDL effectively did.
- **Chose:** both: the hint keeps SDL out, and the handler keeps the clean shutdown games had. Installed only over `SIG_DFL` and on the main thread, restored on close.
- **Tags:** window, lifecycle

## WallClock reports fractional milliseconds and sleeps rather than spins
- **Context:** Replacing `pygame.time.Clock` on the wgpu backend.
- **Alternatives:** copy pygame exactly (whole milliseconds, sleep); round nothing and sleep; sleep then busy-wait the last millisecond for precision.
- **Chose:** fractional and sleep-only. Whole milliseconds alternate 16/17 at 60 Hz, jitter the game then absorbs; spinning buys sub-millisecond pacing nobody sees at the cost of a core. Same blocking behaviour as pygame's `tick`.
- **Tags:** clock, application

## The wgpu path still draws a pygame.Surface a game made, but never imports pygame for it
- **Context:** Moving the wgpu backend's textures to `ImageTexture` (RGBA decoded in Rust).
- **Alternatives:** accept only `ImageTexture` (a game drawing its own surface breaks); keep `as_surface`, which imports pygame; recognise a surface only when `pygame` is already in `sys.modules`.
- **Chose:** the last. A game that uses pygame itself keeps working, and one that does not never loads it.
- **Tags:** textures, renderer, api

## JPEG decodes are held to pygame within 4/255, PNGs exactly
- **Context:** Testing the Rust decoder against `pygame.image.load`.
- **Alternatives:** byte-exact for everything (JPEG fails: two IDCTs round differently); a frame-level tolerance only.
- **Chose:** exact on every PNG the repository ships (all 21 are), and a bound for the three JPEGs (measured max 4, mean under 0.13).
- **Tags:** textures, testing

## The default font is Liberation Sans 2.1.5, on both renderers (user's call)
- **Context:** Text leaves `pygame.font`, so the engine needs a face of its own; before, each renderer asked for system "arial" and got Arial on Windows, Ubuntu on Ubuntu.
- **Alternatives:** Liberation Sans 2.x (OFL, Arial's metrics, downloaded); DejaVu Sans (local, permissive, wider than Arial); Noto Sans or Inter (OFL, a different look).
- **Chose:** Liberation Sans 2.1.5, on the user's call, from the official release (sha256 7191c669...). Embedded in the extension from the same files the pygame renderers open, so both backends draw one typeface on every platform.
- **Tags:** text, renderer, packaging

## Text is hinted with skrifa, laid out as SDL_ttf lays out (user's override)
- **Context:** Rasterising text in Rust.
- **Alternatives:** fontdue (simple, no hinting interpreter); skrifa or swash (TrueType hinting, closer to FreeType's pixels, more work).
- **Chose:** I first used fontdue (widths exact on 97%, up to 8 px out); in review the user chose hinting. skrifa runs the font's TrueType instructions in FreeType's v40 normal mode, ab_glyph_rasterizer fills the hinted outline, kerning comes from the `kern` table. Now heights exact, widths exact on 99.2% and never more than 1 px out, and no text pixel off by more than 64/255 from pygame.
- **Tags:** text, renderer

## The UI's polygons are GPU triangles (user's override)
- **Context:** `draw_polygon` on wgpu drew into a scratch `pygame.Surface` with `pygame.draw.polygon`.
- **Alternatives:** tessellate into wgpu triangles (different edge pixels); a Rust rasteriser; transcribe pygame-ce 2.5.6's `draw_fillpoly`, `draw_filltri` and `draw_line_width` into Python.
- **Chose:** I first transcribed pygame's rules (identical on 750 random polygons); in review the user chose GPU triangles. Fill by ear clipping, outline as one mitred ring (miter limit 4, so a translucent outline blends once at its corners), one native `mesh` step. Edges sit within a pixel of pygame's; a thin diagonal outline is fuller, since pygame measures width along an axis.
- **Tags:** renderer, ui

## Whole-demo parity gets a measured text budget per demo, not a tolerance
- **Context:** Text no longer matches pygame pixel for pixel, so four demo frames stopped being identical.
- **Alternatives:** a global tolerance (would hide a broken sprite); render pygame's text through `NativeFont` too (pygame backend's look would depend on the extension being built); a budget per demo that has text, zero for the rest.
- **Chose:** per-demo budgets, measured plus a quarter, with every other demo still exact.
- **Tags:** testing, text

## The no-pygame promise is tested now, with joysticks and audio stood in, and pinned by a strict xfail
- **Context:** Gamepads (3b) and audio (4b) are blocked on system headers, but the rest of the wgpu path is clear of pygame.
- **Alternatives:** wait for 3b/4b before testing; test the real configuration only (it cannot pass yet); test with stand-ins for just those two, plus the real one as a strict xfail.
- **Chose:** the stand-ins plus a strict xfail. The first guards everything else from regressing today; the second fails the suite as soon as it passes, so the marker cannot outlive its reason.
- **Tags:** testing, packaging

## cpal behind a default-on `audio-output` feature
- **Context:** The mixer is pure Rust; only the device links ALSA on Linux, and this machine has no ALSA headers.
- **Alternatives:** make cpal unconditional (no Linux build without headers, so nothing here builds); split the mixer into its own crate; an optional dependency behind a default feature.
- **Chose:** the feature. Every wheel has it; a headerless build gets a mixer that runs silent and says so in `output` and the boot log, which is also what a machine with no sound card gets.
- **Tags:** audio, packaging, native

## The mixer clamps the sum, pygame-style, and the policy stays in Python
- **Context:** Rebuilding `NativeAudioSystem` without `pygame.mixer`.
- **Alternatives:** move priorities, buses and spatial maths into Rust; keep them in Python over a voice API.
- **Chose:** Python. It is `PygameAudioSystem`'s logic, so a game hears the same mix on either backend, and none of it is per-sample. The mixer only knows voices, two groups and gains, and hard-clips the sum as SDL's mixer does.
- **Tags:** audio, architecture

## Bus volumes now reach sounds already playing, on the native backend
- **Context:** pygame fixed a channel's loudness when it started; the native backend can recompute gains.
- **Alternatives:** copy pygame (a slider moves only new sounds); recompute every playing voice on a bus change.
- **Chose:** recompute. A looping ambience that ignores the volume slider is a bug players report; the pygame backend keeps its behaviour.
- **Tags:** audio, behaviour

## Linux wheels use the system's libasound and libudev (`--auditwheel warn`)
- **Context:** cpal links ALSA and gilrs links udev, neither in the manylinux whitelist.
- **Alternatives:** `repair` (bundles libasound, which then cannot load the host's ALSA plugins, so no sound through PulseAudio/PipeWire); a dlopen-based ALSA (not available in cpal); `warn`, leaving them as system dependencies every desktop Linux has.
- **Chose:** `warn`, as other cpal-based wheels do; aarch64 moves to a native ARM runner because the cross image has no target sysroot for the headers. Unverified until CI runs it.
- **Tags:** packaging, audio, ci

## Gamepad buttons come from gilrs's standard layout, not raw indices
- **Context:** pygame handed `GamepadManager` a joystick's raw button indices, which matched `GamepadButton` only on pads that report in that order.
- **Alternatives:** expose gilrs's raw codes (same problem); map gilrs's standard buttons (SDL's controller database) onto the engine's numbering.
- **Chose:** the standard layout. `GamepadButton.A` is the south button on every pad gilrs knows; sticks are flipped to the engine's y-down.
- **Tags:** input, gamepads

## Linux's audio device loads ALSA with dlopen instead of linking it through cpal
- **Context:** The CI wheel linked `libasound.so.2` (via cpal), so in `python:3.12-slim` the whole extension failed to import, not only audio.
- **Alternatives:** dlopen ALSA when a mixer opens the device (cpal has no such option, so our own small ALSA writer on Linux); move the device code into a second extension module.
- **Chose:** dlopen, on the user's call (2026-11-13). cpal kept on Windows/macOS. The writer uses ALSA's simple API: 16-bit stereo, 48 kHz, 40 ms latency to `default`, 256-frame periods. ALSA's stderr error handler is silenced only while the device opens. libudev (gilrs) left linked: present in Debian and Fedora base images.
- **Tags:** audio, native-extension, wheels, linux
- **Review:** approved by the user 2026-11-13.

## Over Steam, renet rides Steam's unreliable messages rather than Steam's own reliable lanes
- **Context:** 5a, the Steam core. Steam's ISteamNetworkingMessages has its own reliable and unreliable sends, so renet could be dropped as well as renetcode.
- **Alternatives:** map the five channels onto Steam's reliable/unreliable sends directly; keep renet and carry its packets in Steam's unreliable, no-Nagle messages.
- **Chose:** keep renet. The channel limits, the half-limit rule in `bytes_to_check`, backpressure through `can_send_message`, slicing and link stats then behave exactly as on UDP, which is what lets `tests/test_net_steam_core.py` re-run 18 of `test_net_transport.py`'s tests unchanged. Steam's reliability would have needed its own limits and its own stats.
- **Tags:** net, steam, transport
- **Review:** approved by the user 2026-11-13.

## The Steam core's handshake is a repeated HELLO answered by WELCOME, with renetcode's reason names
- **Context:** 5a. With no renetcode, something has to carry the guest's user data (versions, content hash) and tell the guest it was admitted.
- **Alternatives:** send the user data as the first CONTROL message over renet (but renet needs a connection first, and a refusal needs a reason before one exists); a raw tagged HELLO resent every 100 ms until any reply.
- **Chose:** the tagged HELLO; a host answers every HELLO from a peer with WELCOME, so a lost one costs a resend, not the join. Refusals (`REFUSED`, rate-limited by the shared stranger budget) and goodbyes (`BYE`, three times) carry a reason. A client's reasons reuse renetcode's names (`ConnectionDenied`, `ConnectionTimedOut`, `ConnectionRequestTimedOut`, `DisconnectedByServer`) so `session._explain` words them the same for players. A host is closed by default (admits only `allow`ed Steam IDs, which 5c's lobby will drive); `open_room` admits anyone, for development.
- **Tags:** net, steam, transport, security
- **Review:** approved by the user 2026-11-13.

## Steam callbacks by manual dispatch, drained by the caller each frame
- **Context:** 5b, the Steam binding. Steam delivers session requests and failures as callbacks.
- **Alternatives:** Steam's automatic dispatch (`SteamAPI_RunCallbacks` into registered C++ objects: needs the C++ ABI, and would run code on whatever thread calls it); manual dispatch drained on one thread.
- **Chose:** manual dispatch through the flat C API, drained by `NativeSteam.run_callbacks()` and returned as tuples, so no C++ ABI is involved and nothing Steam does runs Python behind the frame loop. Messages go unreliable + no-Nagle + auto-restart-broken-session on channel 0, since renet carries its own reliability (see the 5a entry). The class is `unsendable` and one per process, as Steam allows.
- **Tags:** net, steam, native-extension
- **Reviewed:** approved by the user 2026-11-14, after the binding ran against real Steam on Windows.

## Lobby results as call results only, not broadcast callbacks
- **Context:** 5c, `NativeSteam.create_lobby`/`join_lobby`. Steam reports `LobbyCreated_t`/`LobbyEnter_t` as call results for the handle, and may also post them as broadcast callbacks.
- **Alternatives:** handle the broadcasts (would also see lobby entries this object never asked for, and needs de-duplicating against the call results); handle both and de-duplicate by lobby ID; take only the call results for handles this object holds.
- **Chose:** call results only. Each request yields exactly one event, and a result for a handle this object did not ask for is dropped. A failed or unreadable call result still yields its event (EResult 2 / enter response 5), so a request never hangs silently.
- **Tags:** net, steam, native-extension
- **Reviewed:** approved by the user 2026-11-14.

## SteamLobby reports join requests instead of acting on them
- **Context:** 5c, `pyguara/net/steam_lobby.py`. An overlay invite accepted, or "Join Game" clicked, while the game is already running.
- **Alternatives:** leave the current lobby and join the new one automatically; report a `JoinRequested` event and let the game decide.
- **Chose:** report it. Leaving mid-match is a game decision (confirm dialog, save, etc.), and the lobby ID comes from a friend's untrusted rich presence, so nothing is done with it beyond strict parsing.
- **Tags:** net, steam, lobby
- **Reviewed:** approved by the user 2026-11-14.

## Lobby membership is admission, and guests show "Join Game" too
- **Context:** 5c. Who the host allows on the Steam transport, and whether a guest advertises the lobby.
- **Alternatives:** admit only players the host invited personally; admit every lobby member; guests advertise the lobby or not.
- **Chose:** every member of the friends-only lobby is admitted (`MemberAdmitted`/`MemberRemoved` map to the core's `allow`/`revoke`), and guests set the same `connect` rich presence. That is Steam's friends-only policy ("allows those who join to invite their own friends"), which suits a co-op game for friends; a game wanting host-only invites can ignore guests' presence later.
- **Tags:** net, steam, lobby, security
- **Reviewed:** approved by the user 2026-11-14.

## SteamNetwork hub owns the one callback stream
- **Context:** 5d. Steam has one callback stream, and both the lobby (lobby results, membership) and the transport (session requests, failures) need it; the lobby exists before the transport, since a guest learns the host from it.
- **Alternatives:** the transport drains callbacks in its `poll` and forwards lobby ones (but there is no transport yet while joining); the game drains and routes by hand; a hub that drains once per frame and routes to both.
- **Chose:** `SteamNetwork.update()`, once a frame before the session. It also applies admission (lobby member in/out to `allow`/`revoke`), so a game cannot forget to.
- **Tags:** net, steam, lobby
- **Reviewed:** approved by the user 2026-11-14.

## No native thread for Steam; pump from the frame
- **Context:** 5d, `SteamTransport.poll` receives, ticks the core and sends. `UdpTransport` runs a Rust thread so a stalled frame does not stall acks.
- **Alternatives:** a Rust thread calling Steam's networking functions while Python runs callbacks on the main thread; pump everything from the frame.
- **Chose:** pump from the frame. Steam's API is not documented as safe across threads in manual dispatch mode, and the core's 10 s timeout dwarfs any frame stall. Can be revisited if the playtest shows acks lagging.
- **Tags:** net, steam, native-extension
- **Reviewed:** approved by the user 2026-11-14.

## Session requests before admission wait, bounded
- **Context:** 5d. A guest's first message can reach the host before the host sees the guest enter the lobby.
- **Alternatives:** refuse and rely on Steam's auto-restart of a broken session; accept everyone and let the core refuse strangers; hold the request until the lobby admits them.
- **Chose:** hold it (at most 64 strangers, oldest dropped), accept on `allow`. Accepting everyone would let any Steam user make the host open a relay session; refusing would cost each guest a failed session first.
- **Tags:** net, steam, security
- **Reviewed:** approved by the user 2026-11-14.

## steam_api copied into the built game by `pyguara dist steam`
- **Context:** 5d. Valve's library must sit beside the executable; the engine cannot ship it.
- **Alternatives:** `pyguara build --add-binary` (PyInstaller puts it in `_internal` or a temp dir for onefile); copy it into the content root at `pyguara dist steam --steam-api`; leave it to the developer.
- **Chose:** `dist steam --steam-api`, copying beside the executable where Valve expects it, refusing a file that is not a 64-bit steam_api, and printing a note when the content has none. At run time `find_steam_api` looks: explicit path, `PYGUARA_STEAM_API`, beside the executable, PyInstaller's bundle dir, the working directory.
- **Tags:** net, steam, dist
- **Reviewed:** approved by the user 2026-11-14.

## Reclaimer opens the Steam lobby before the room starts
- **Context:** 5e wiring. `HostGame`/`ClientGame` take a session at construction, and on Steam the transport needs an open lobby (host) or the lobby owner (guest), which arrive asynchronously.
- **Alternatives:** make the scenes start without a session and attach one when the lobby answers (touches HostGame/ClientGame and every scene path); a lobby screen scene; wait for the lobby in `__main__` before the room, up to 15 s, failing with Steam's reason.
- **Chose:** wait in `__main__`, before the window is created (a terminal line, not a frozen window). The room and join scenes then receive a ready `SteamNetwork` and change only where the transport comes from. A lobby browser or in-game "host" menu can replace the wait later. The wall clock is passed in, since Reclaimer's gameplay modules may not read one.
- **Tags:** net, steam, reclaimer
- **Reviewed:** approved by the user 2026-11-14.

## SimulatedSteam is public engine API, not a test helper
- **Context:** Reclaimer needed to test its Steam path; the fake Steam lived in the engine's tests.
- **Alternatives:** copy the fake into Reclaimer's tests; expose it in the engine beside `SimulatedNetwork`.
- **Chose:** `pyguara.net.simulated_steam.SimulatedSteamCloud`, exported from `pyguara.net`, so every game tests its Steam path the same way and the engine's tests run on the same double.
- **Tags:** net, steam, testing
- **Reviewed:** approved by the user 2026-11-14.

## Steam is flushed after the session's driver
- **Context:** `HostDriver`/`ClientDriver` send in `after_fixed_updates`; Steam has no thread, so those sends waited for the next frame's pump.
- **Alternatives:** flush inside `SteamTransport.send` (one Steam call per message, and renet only packs on tick); accept a frame of delay; a `flush()` the game calls after the fixed updates.
- **Chose:** `SteamNetwork.flush()`, run by Reclaimer's `SteamFrame.after` hook registered after the driver.
- **Tags:** net, steam
- **Reviewed:** approved by the user 2026-11-14.

## The fork merges back before the 5e playtest
- **Context:** 2026-11-14. The merge into `pyguara` was gated on 5e, and 5e is postponed indefinitely (no second Steam account).
- **Alternatives:** keep waiting, continuing other work in the fork; merge now and carry the playtest as an issue on `pyguara`.
- **Chose:** merge now (the user's call). The Steam code is complete and tested over SimulatedSteam and against one real account; the risks a merge carries (new defaults on untried machines) do not shrink by waiting. The playtest is pyguara #402.
- **Tags:** repo, merge, steam
- **Reviewed:** chosen by the user 2026-11-14.


# From the pyguara checkout's local log, before the merge

## Keyed invites instead of renetcode's Unsecure mode
- **Context:** Phase 1 handshake for networked multiplayer. Owner asked for no security issues; Unsecure mode lets anyone connect and seals tokens with an all-zero key.
- **Alternatives:** (a) Unsecure mode, encryption added later, as the plan said. (b) A random 256-bit session key shared in an invite string; each client mints its own token under it, with a fixed placeholder as the token's server address so a host behind NAT need not know its public IP.
- **Chose:** (b). It is the same code with one real key: strangers can't connect, so the renet panic path needs an invited player, and traffic is actually confidential. Cost: an invite is a long string to paste rather than an IP.
- **Tags:** networking, security, handshake
- **Status:** Approved by owner 2026-11-06.

## Token time counts from zero instead of wall clock
- **Context:** renetcode expires tokens by comparing a client-minted timestamp with the host's clock; a guest with a wrong clock would fail silently.
- **Alternatives:** (a) wall clock plus a long expiry, tolerating skew up to that expiry. (b) Both cores start their netcode time at zero and tokens get a 10-year expiry, so no wall clock is involved.
- **Chose:** (b). Skew stops being possible rather than merely tolerated, and tests need no clock faking. Expiry normally bounds token replay, but a replayer lacks the keys to finish a handshake, and renetcode refuses one token from a second address.
- **Tags:** networking, security, handshake
- **Status:** Approved by owner 2026-11-06.

## Rate limit only after authentication
- **Context:** plan section 5 said malformed input "counts against the peer".
- **Alternatives:** (a) strike or throttle by source address before the MAC check, as the plan said. (b) Only authenticated traffic counts against a peer; unauthenticated traffic shares one global budget.
- **Chose:** (b). UDP source addresses are spoofable, so (a) would let anyone get a real player kicked or throttled with forged packets.
- **Tags:** networking, security, rate-limiting
- **Status:** Approved by owner 2026-11-06.

## One mutex-guarded core, not message queues between thread and Python
- **Context:** the plan describes a Rust socket thread handing messages to Python through a queue.
- **Alternatives:** (a) the thread owns the core, with command and event queues either way. (b) The sans-IO core sits behind one `Mutex`, locked briefly by the thread and by Python's send and poll; the thread never needs the GIL.
- **Chose:** (b). It is less code, has no queue to keep bounded twice, and sans-IO and socket modes share every code path. The thread holds the lock for microseconds per datagram (a frame's core work measured 23 us), so Python can't stall on it noticeably. Revisit if contention measures badly.
- **Tags:** networking, native-boundary, threading
- **Status:** Approved by owner 2026-11-06.

## Messages pumped into a bounded inbox each tick
- **Context:** renet returns nothing from a connection once it is disconnected, so a refusal message could be lost if Python polled after the disconnect arrived.
- **Alternatives:** (a) Python polls renet directly, with back-pressure but losing final messages. (b) The core moves messages into an inbox each tick, and stops pumping above a byte limit so reliable back-pressure still reaches renet.
- **Chose:** (b). A refused guest must see why, per the plan's version check.
- **Tags:** networking, handshake
- **Status:** Approved by owner 2026-11-06.

## Reliable sends capped at half the channel limit
- **Context:** renet's sender counts actual bytes but its receiver charges each sliced message as whole 1,200-byte slices, against the same limit, and disconnects the peer when over. A test found a message the sender accepted that made the receiver disconnect.
- **Alternatives:** (a) patch renet, which means a fork. (b) Reject only a single message whose rounded size exceeds the limit, which still fails with many small sliced messages. (c) Only accept a reliable send if used + rounded size fits in half the limit, since rounding can at most double the charge.
- **Chose:** (c). It covers the worst case with no fork. Cost: the usable backlog is half the configured figure, so LEVEL's largest message is 8 MiB.
- **Tags:** networking, reliability
- **Status:** Approved by owner 2026-11-06.

## Host holds a peer's traffic until the client confirms the handshake
- **Context:** renetcode deadlocks a join: if the first keepalive is lost, the client ignores payloads while waiting for another, and each payload resets the host's keepalive timer. A seeded test found the host admitting a player whose client then timed out.
- **Alternatives:** (a) patch renetcode to accept a payload as confirmation, which means a fork. (b) Host delays its first payload by a fixed time, which only narrows the race. (c) The client sends a one-byte confirmation (a byte renet never uses as a packet type) until it hears a payload, and the host sends no renet traffic and reports no connection until any authenticated payload arrives from that peer.
- **Chose:** (c). It closes the deadlock with no fork, and "connected" now means both ends know, so the host's view can't desync from the client's. Cost: admission waits about one round trip longer.
- **Tags:** networking, handshake, desync
- **Status:** Approved by owner 2026-11-06.

## Quick saves serialize on a worker thread and coalesce per key
- **Context:** owner wants a guest's character saved as run events arrive, without hurting performance. `save_data` serializes and fsyncs on the calling thread.
- **Alternatives:** (a) serialize on the main thread, write on a worker: safe against later mutation, but the serialization cost lands on the frame. (b) Hand over the value and do everything on a worker, keeping only the newest value per key and writing at most once per interval.
- **Chose:** (b). `request` is O(1), and a burst of events costs one write. The cost is a rule: the caller must hand over a value it won't mutate. The GIL means a huge blob can still cost a frame; measured in docs.
- **Tags:** persistence, performance
- **Status:** Approved by owner 2026-11-02. Follow-up: add a form taking a function, called on the main thread only when a write is due, so a game doesn't build a copy per event.

## Spawn and despawn run on the interpolation timeline
- **Context:** Phase 2. Plan's desync rules say to hold records for unseen spawns and to apply events at their tick.
- **Alternatives:** (a) apply on arrival, dropping records for unknown ids: a kill shows 100 ms before the death animation on screen. (b) Queue spawns and despawns in order, and apply when the render clock reaches their tick; a spawn known but not yet applied keeps its records.
- **Chose:** (b). Things appear and vanish in step with the motion around them, and it gives the plan's "hold" rule for free. Records for a spawn that has not arrived at all are dropped, since the next snapshot repeats them.
- **Tags:** networking, replication, desync
- **Status:** Approved by owner 2026-11-02. Covers appearing and vanishing only; hit sparks and damage numbers are decided in Phase 4.

## Network ids freed on a time quarantine rather than per-client acks
- **Context:** plan said to hold a freed 16-bit id until every client acknowledged a newer snapshot.
- **Alternatives:** (a) clients ack event sequence numbers, costing an upstream message and per-peer state. (b) Keep freed ids unusable for 30 seconds of ticks. Any peer that far behind on reliable traffic has already timed out, at 10 seconds of silence.
- **Chose:** (b). No wire cost. Stale records are already dropped by the per-entity tick rule, so the worst case is one brief wrong position. Acks can come with delta encoding if that gets built.
- **Tags:** networking, replication, desync
- **Status:** Approved by owner 2026-11-02. Revisit if delta encoding is built, since that needs acks anyway.

## Over-budget snapshots rotate instead of prioritising
- **Context:** plan section 6 says send nearby and recently changed entities first when over budget.
- **Alternatives:** (a) priority by distance now. (b) A per-client round-robin cursor, so every entity is sent within a few snapshots, with priority added once a measurement asks.
- **Chose:** (b). Starvation is a desync (an entity that never updates), and rotation rules that out by construction. At 500 entities a snapshot is 6 KB against a 16 KB budget, so this path is rare today.
- **Tags:** networking, replication, performance
- **Status:** Approved by owner 2026-11-02. Follow-up: priority that builds with waiting when a real game goes over budget; adaptive sending in Phase 5, because a host's upload can saturate before the fixed budget applies.

## Commands numbered by host tick, not by a client sequence
- **Context:** Phase 3. The host has to know which input belongs to which step, and the client has to know which inputs a host state already includes.
- **Alternatives:** (a) a sequence number, with the host applying one queued command per tick and acknowledging the sequence, as Quake and Source do. No shared clock, but the queue depth drifts and a tick has no shared meaning. (b) Commands name the host tick they apply to, as the plan says, and a state "at tick N" includes every command before N.
- **Chose:** (b). Reconciling needs no separate ack, and Phase 4's projectile events and any later lag compensation can use the same numbers. Cost: the client has to run ahead of the host by the right amount.
- **Tags:** networking, prediction
- **Status:** Approved by owner 2026-11-05.

## Client lead steered by how early commands arrive, not by round trip
- **Context:** the client has to run ahead just enough for its commands to arrive in time. The plan said to estimate that from round-trip time.
- **Alternatives:** (a) derive lead from RTT plus a margin, which needs jitter estimated separately and is wrong whenever the two directions differ. (b) The host measures the slack it actually saw when taking each command, and echoes the smallest; the client adds or skips ticks to hold a target. Each change starts a new epoch that commands carry and the host echoes. An earlier version compared tick numbers instead, and swung by 200 ticks after a rewind, because commands from before a rewind have the larger numbers. (c) Run the client's simulation slightly faster or slower. Smoothest, but the fixed step belongs to `Application`, which is core.
- **Chose:** (b). It measures the only thing that matters and needs no transport stats. Cost: an adjustment moves the character one tick off the steady rhythm, which happens rarely and is small.
- **Tags:** networking, prediction
- **Status:** Approved by owner 2026-11-05.

## Owner state is a separate message of exact doubles
- **Context:** replay is only bit-exact from position and `_remainder`, and `QuantisedVector` rounds positions.
- **Alternatives:** (a) add owner-only fields to the schema and records, which complicates the shared record and its digests. (b) A separate unreliable message per player, holding `PredictedBody.capture()` as doubles, with finiteness checked on arrival.
- **Chose:** (b). Exact, independent of the snapshot budget, and a game with a dash timer just returns a longer tuple. Cost: about 50 bytes per player at 20 Hz.
- **Tags:** networking, prediction, desync
- **Status:** Approved by owner 2026-11-05.

## Correction smoothing shown through the step hooks
- **Context:** a correction should glide, but the mover reads `Transform.position`, so a visual offset must never reach the simulation.
- **Alternatives:** (a) a separate render-position component, which every renderer and game would have to learn. (b) Add the offset to `Transform` after the fixed updates and restore the exact simulated state before the next ones.
- **Chose:** (b). Rendering needs no changes, and the simulation only ever sees exact state. Cost: code running between `after_fixed_updates` and the next frame reads the shown position.
- **Tags:** networking, prediction
- **Status:** Approved by owner 2026-11-05.

## No audio output falls back to SDL's dummy driver
- **Context:** the Windows CI runner has no sound device, and `pygame.mixer.init` raising during bootstrap stopped every game from starting.
- **Alternatives:** (a) set `SDL_AUDIODRIVER=dummy` in the failing test, as other tests do. It would pass CI and leave players affected. (b) A `NullAudioSystem` chosen at bootstrap, which is one more backend to keep in step, and bootstrap would have to probe the device. (c) Retry on the dummy driver inside the existing backend.
- **Chose:** (c). Every caller, including the native backend that inherits from it, works unchanged, and it's a few lines. Cost: a mistyped `SDL_AUDIODRIVER` now gives silence and a warning rather than an error.
- **Tags:** audio, windows, bootstrap
- **Status:** Approved by owner 2026-11-05.

## A projectile judges a hit from the target's Transform, not the index's copy
- **Context:** pyguara ProjectileSystem swept hits (for Reclaimer's Precise Shot)
- **Alternatives:** add `SpatialHash.position_of()` (a Rust API on the native store as well); read the target's `Transform`
- **Chose:** `Transform`. No native change, and it is the entity's current position. Cost: a target must have one (anything tracked by `SpatialIndexSystem` already does); manual index users without one are now skipped.
- **Tags:** projectiles, spatial hash, engine boundary
- **Status:** Approved by owner 2026-11-05.

## A declined hit is a pass, remembered per projectile
- **Context:** `on_hit` returning False (a dodge)
- **Alternatives:** stop the shot on any contact; let it fly on and re-offer the target next tick; fly on and remember the target as passed
- **Chose:** remember it in `Projectile.passed`, so a dodge rolls once per shot rather than every tick it overlaps. Same mechanism a piercing shot would use later.
- **Tags:** projectiles, dodge, determinism
- **Status:** Approved by owner 2026-11-05.

## The handler sees the shot at the impact point
- **Context:** where `projectile.position` is when `on_hit` runs
- **Alternatives:** the step's end; the closest point on the step to the target
- **Chose:** the impact point, so hit sparks and damage numbers are placed right; a declined shot then continues to the step's end.
- **Tags:** projectiles, feel
- **Status:** Approved by owner 2026-11-05.

## A sound over its limit is dropped, not queued and not stealing a voice
- **Context:** `AudioManager.set_sfx_limit`, so ten hits in one frame don't start ten copies of one clip.
- **Alternatives:** (a) drop the new play. (b) Stop the oldest copy and start the new one (FMOD's "steal oldest"). (c) Queue it for when a voice frees.
- **Chose:** (a). The copies already playing are that moment's sound; a queued one is heard late, after the thing it was for, and stealing cuts a sound off mid-way, which is audible as a click on short clips. Stealing can be added as an option if a game wants a rapid-fire sound to restart.
- **Tags:** audio
- **Status:** Approved by owner 2026-11-06.

## Sound limits keyed by clip path, timed by real time
- **Context:** same feature.
- **Alternatives:** (a) key by path, which `play_sfx_clip` reads from the clip. (b) A separate name a game chooses, so several clips share one limit. Timing: (i) `time.monotonic`, injectable. (ii) Frames or ticks, counted by whoever calls `update`.
- **Chose:** (a) and (i). A path is what both play methods already have, with nothing new to name. Real time because the gap is heard in real time, and `AudioManager` has no tick of its own; a test passes a clock.
- **Tags:** audio
- **Status:** Approved by owner 2026-11-06.

## Placeholder sounds: the demo's builders moved into the engine as they were
- **Context:** Reclaimer needs placeholder sounds; the only builder was a script inside Quintal do Cerrado. Owner chose to move it into the engine.
- **Alternatives:** (a) move the functions unchanged, standard library only, 22,050 Hz fixed. (b) Rewrite on numpy, which is already a dependency, and make the sample rate a parameter.
- **Chose:** (a). The demo's files then rebuild byte for byte, which a test pins, and a few short clips build in well under a second without numpy. The rate stays a module constant because a placeholder doesn't need a choice of quality.
- **Tags:** audio, tooling
- **Status:** Approved by owner 2026-11-06.

## Placeholder recipes are a tree of one-key nodes mirroring the functions
- **Context:** a game keeps its tuning in data, so sounds need a data form too.
- **Alternatives:** (a) a tree where each node names a function and holds its arguments (`{"envelope": {"of": {"mix": [...]}}}`). (b) A flat list of layers per sound, each with its own envelope, mixed together. (c) Python only, with games writing their own script.
- **Chose:** (a). It says exactly what the functions do, so one page documents both, and anything the functions can build a recipe can too. (b) can't express a sequence of notes. Errors name the path down the tree and the closest valid name.
- **Tags:** audio, tooling, data
- **Status:** Approved by owner 2026-11-06.

## Faded text: alpha baked into the glyph pixels, not set on the surface
- **Context:** `Font.render` ignores a colour's alpha; fixing faded text on all four renderers.
- **Alternatives:** (a) `surface.set_alpha(a)` after rendering. (b) Multiply the alpha into every pixel (`BLEND_RGBA_MULT`).
- **Chose:** (b). Surface alpha applies only when blitting; the ModernGL world renderer uploads the pixels to a texture, where (a) would be lost. (b) works for both, from one shared helper.
- **Tags:** graphics, rendering
- **Status:** Approved by owner 2026-11-06.

## Game events ride replication's reliable stream, declared on its schema
- **Context:** network Phase 4, for Reclaimer M2: hits, kills and heals must agree on every screen.
- **Alternatives:** (a) a separate event module with its own message kind, its own fingerprint check, and its own way to name entities. (b) Events registered on `ReplicationSchema` and sent by `ReplicationHost`, queued in the same per-peer outbox as spawns and despawns and applied on the same delayed timeline by `ReplicationClient`.
- **Chose:** (b). Ordering against spawns and despawns comes for free (a kill always lands before that enemy's despawn), entity references use replication's own network ids, and the existing hello fingerprint covers events, so a client with different event layouts refuses rather than misreading. Cost: replication grows a little; a small `EventRelay` stays separate to forward a dispatcher's events.
- **Tags:** networking, events, replication
- **Status:** Approved by owner 2026-11-06.

## An event is stamped with the first tick whose state includes it
- **Context:** a client applies an event when its delayed view reaches the event's tick.
- **Alternatives:** (a) the tick of the last snapshot, as despawns are. (b) `fixed_tick + 1` during the fixed update that produced it, the tick of the first snapshot that shows its result.
- **Chose:** (b). A hit number appears with the snapshot where the health drops, not a frame before it. Spawns still go out before any event queued after them, since sending an event first announces pending spawns.
- **Tags:** networking, events, ticks
- **Status:** Approved by owner 2026-11-06.

## No separate engine PR for projectiles in M2: shots ride game events
- **Context:** Phase 4's second half, "projectile spawn events", for Reclaimer's M2.
- **Alternatives:** (a) an engine projectile-replication module: shot ids, spawn and removal messages, fast-forwarding by latency. (b) The game registers its own `ShotFired` event (origin, velocity, skill, shot id) on the event schema just built; a client spawns it into a display-only `ProjectileSystem` (walls, no targets), and the host's hit event, carrying the shot id, switches it off.
- **Chose:** (b) for now. Events already apply on the delayed timeline, so a shot spawned there is in step with the enemies and the Shell that fired it, and needs no fast-forward. That correction only matters for enemy bullets aimed at a player who sees their own Shell in the present; M2's only enemy is melee, so it waits for the first enemy that shoots (M3), which is when to build it in the engine if it proves general.
- **Tags:** networking, projectiles, scope
- **Status:** Approved by owner 2026-11-06.

## Shots over the network live in the projectiles kit, not in `pyguara.net`
- **Context:** Phase 4 projectile spawn events need `ProjectileSystem`; `tests/test_kit_layering.py` forbids core importing a kit.
- **Alternatives:** (a) a generic shot relay in `pyguara.net` with no kit dependency, leaving the game to wire it to its pool. (b) `pyguara.kits.projectiles.net`, depending on core `pyguara.net`, not imported by the kit's `__init__`.
- **Chose:** (b). The relay needs the pool's spawn and end hooks to be exact, and a single-player game still imports no networking.
- **Tags:** networking, layering, projectiles
- **Status:** Pending owner review.

## A predicted shot is matched by (slot, tick, index), not by an id the host assigns
- **Context:** M2 decision: a guest's own shots appear at once, the host decides hits.
- **Alternatives:** (a) the client sends a shot id in its command, which the host echoes. (b) Both sides derive the key from who fired, the command's tick, and the order within that tick.
- **Chose:** (b). Commands already name host ticks, so no command field or trust in a client-chosen id is needed. Cost: both sides must fire a tick's shots in the same order. A mismatch degrades visibly but safely (ghost removed after 30 ticks, or the host's copy shown late), and is counted.
- **Tags:** networking, prediction, projectiles
- **Status:** Pending owner review.

## The host sends a shot's end only when it stops early
- **Context:** clients must stop their copy where the host's stopped.
- **Alternatives:** (a) an end event for every shot. (b) Only for a hit, a wall or a clear; expiry is computed identically on both sides.
- **Chose:** (b). Halves the events for shots that miss, and the client's walls may not match the host's after quantisation, so walls are sent rather than recomputed.
- **Tags:** networking, bandwidth, projectiles
- **Status:** Pending owner review.

## Client shots advance on the delayed view's clock, not the frame's
- **Context:** first version used frame dt and drifted 11 px from the host over a 3 s flight under jitter.
- **Alternatives:** (a) frame dt. (b) the change in `ReplicationClient.render_tick` each frame.
- **Chose:** (b). Shots stay in step with the interpolated world they fly through. Own predicted shots move on the same clock, which runs at about real time.
- **Tags:** networking, interpolation, projectiles
- **Status:** Pending owner review.

## Callbacks whose result is ignored return `object`, not `None` (#394)
- **Context:** strict mypy refused `on_event=dispatcher.dispatch`, the documented call, since `dispatch` returns a bool.
- **Alternatives:** (a) change only `on_event`. (b) every net callback whose result is discarded, plus the kit's `EndHandler`.
- **Chose:** (b). The same trap waited in each of them. Callbacks whose result is read (`send`, `drop`, `HitHandler`) are unchanged.
- **Tags:** networking, typing
- **Status:** Pending owner review.

## Prediction names the tick being simulated, as `PredictionClient.advancing` (#395)
- **Context:** an own shot fired from inside `advance` needs the host tick, but one `step` can advance several and a replay re-runs past ones.
- **Alternatives:** (a) pass the tick to `PredictedBody.advance`, changing the protocol for every body. (b) the game counts advances itself from `tick` before stepping. (c) a read-only property valid during `advance`.
- **Chose:** (c). No protocol change and no game bookkeeping that mirrors engine internals.
- **Tags:** networking, prediction
- **Status:** Pending owner review.

## Own shots are numbered per advance, via `PredictionClient.advances` (#396)
- **Context:** a replay of the tick last fired on looked like more shots on that tick and showed twice.
- **Alternatives:** (a) the game passes each shot's index itself. (b) a monotonic advance counter on prediction, which `ProjectileClient` reads when given `prediction`.
- **Chose:** (b). The engine keeps owning the numbering both sides must agree on. Without `prediction` the old behaviour stays, for clients that fire outside prediction.
- **Tags:** networking, prediction, projectiles
- **Status:** Pending owner review.

## Reclaimer: skill readiness rides in the prediction state, not in snapshots
- **Context:** a guest must know when its skills are ready to show its own shots at once.
- **Alternatives:** (a) read the replicated, delayed `Energy`/`Loadout` and accept mispredictions. (b) predict them in `ShellPrediction`, with the host capturing the same tuple (11 movement values plus 2 and 2 per skill: 23 of the 32 allowed).
- **Chose:** (b). Exact, and corrected like position. Cost: a Shell with many more skills could reach the 32-value limit.
- **Tags:** reclaimer, networking, prediction
- **Status:** Pending owner review.

## Reclaimer: a guest's own shot stops at the enemy as drawn, on the delayed view
- **Context:** own shots fly in the present, enemies are drawn about 100 ms behind.
- **Alternatives:** (a) never stop own shots until the host's end arrives. (b) stop at the first enemy the guest draws in the way.
- **Chose:** (b). It matches what the player sees. The host still decides hits, so a drawn stop with no host hit is a cosmetic disagreement.
- **Tags:** reclaimer, networking, feel
- **Status:** Pending owner review.

## PyGuara: settle memory when the scenes being run change (#397)
- **Context:** full garbage collections walk everything a game loaded and stall a tick by 15-20 ms.
- **Alternatives:** (a) hook each of the scene manager's entry paths (switch, push, pop, layers, with or without transitions). (b) check once a frame, in `Application.step()`, whether the current scene's name or the layers changed. (c) leave it to games to call `gc.freeze()`.
- **Chose:** (b), on by default behind `PerformanceConfig.freeze_on_scene_change`, with `settle_memory()` public for loads the engine can't see. One check covers every path, and transitions settle only at the end because that's when the manager makes the target current. Cost: re-entering a scene under the same name isn't seen.
- **Tags:** pyguara, performance, application
- **Status:** Pending owner review.

## The default wgpu renderer fails without a GPU instead of falling back
- **Context:** phase 3 of `engine_completion_roadmap.md`, wgpu as the default `display.backend`. A machine with no usable GPU (no driver, a VM, a server) cannot open it.
- **Alternatives:** fall back to the pygame renderer with a warning; fail at startup with an error saying how to choose pygame.
- **Chose:** fail, with `NoGraphicsAdapterError` naming `display.backend = "pygame"` (the user's call). The renderers look different -- pygame has no lighting or post-processing -- so a silent switch would make the same game look different per machine, which the engine's no-silent-fallback rule exists to prevent. Only Rust's "no graphics adapter" failure is mapped; any other window failure propagates unchanged.
- **Tags:** graphics, config, bootstrap
- **Reviewed:** chosen by the user 2026-11-14.

## Scene service accessors look up on each read
- **Context:** phase 3 item 2 (ADR 0012), `Scene.application`, `scene_manager`, `ui_manager`, `input_manager`.
- **Alternatives:** resolve the four once in `resolve_dependencies()` and store them as attributes; look each up in `self.container` on every read.
- **Chose:** look up on read. Resolving eagerly would make every scene fail to resolve in a container that lacks one of the four (tests build such containers), and a copy taken at resolve time would miss a service a test substitutes later. A container `get` of a registered instance is a dict hit, and these are read in event handlers, not per entity.
- **Tags:** scene, di
- **Reviewed:** approved by the user 2026-11-14.

## Not-ready accessors raise `SceneNotReadyError(RuntimeError)`
- **Context:** the same accessors, read before `resolve_dependencies()` (typically from `__init__`).
- **Alternatives:** return `None` and type the accessors `X | None`; raise a plain `RuntimeError` as `start_coroutine` did; raise a named subclass of it.
- **Chose:** a named subclass. Optional types would push a `None` check into all ~100 call sites and invite a plausible wrong value, which AGENTS.md forbids; subclassing `RuntimeError` keeps `start_coroutine`'s existing callers working.
- **Tags:** scene, errors
- **Reviewed:** approved by the user 2026-11-14.

## Crash reporting is opt-in, by game name
- **Context:** roadmap phase 2, crash capture (`pyguara.crash`).
- **Alternatives:** install the hook automatically in `create_application()`, naming the folder after `display.title` or the engine; make the game call `install_crash_reporter(app_name)`.
- **Chose:** the explicit call, as `user_data_path` already does: the engine cannot invent the game's name, and a folder named "Pyguara Engine" shared by every game mixes their reports. An explicit call can also be made before `create_application()`, which is where startup failures such as `NoGraphicsAdapterError` happen; an automatic install inside it would miss anything raised earlier.
- **Tags:** crash, shipping, bootstrap
- **Reviewed:** approved by the user 2026-11-14.

## Facts reach the report through module-level notes
- **Context:** the report should say which renderer and GPU were running, which the hook, installed before the app exists, cannot ask for.
- **Alternatives:** pass the `Application` to the reporter; have the reporter search for a running app; let the engine `note(key, value)` facts as it learns them into a module dict the reporter reads.
- **Chose:** notes. They work before an application exists, let a game add its own (the level, a build id), and need nothing from the reporter but a dict. Bootstrap notes `renderer` and, on wgpu, `gpu`.
- **Tags:** crash, bootstrap
- **Reviewed:** approved by the user 2026-11-14.

## Only the main thread's crashes are reported, and Ctrl+C is not one
- **Context:** which exceptions the hook writes a report for.
- **Alternatives:** also hook `threading.excepthook`; report every `BaseException` that reaches `sys.excepthook`.
- **Chose:** main thread, `KeyboardInterrupt` skipped. A background thread's exception does not end the game, so reporting it as a crash would mislabel it and fill the 20-report limit with noise; Ctrl+C is the player stopping the game.
- **Tags:** crash
- **Reviewed:** approved by the user 2026-11-14.

## String tables are flat JSON per locale
- **Context:** localisation L1, `pyguara.i18n`, the format translators and the game write.
- **Alternatives:** gettext `.po` files (English text as the key); Mozilla Fluent `.ftl`; Android-style XML; one flat JSON object per locale, keys like `hud.salvage`, a plural entry being an object of CLDR forms.
- **Chose:** flat JSON. Python reads it with no dependency, Crowdin, Weblate and Lokalise all import it, a key survives the English text changing (gettext's does not), and plural forms are just an object. Nested namespaces were left out because a nested object would be ambiguous with a plural entry.
- **Tags:** i18n, data-format
- **Reviewed:** approved by the user 2026-11-15.

## Placeholders are plain names only, checked at load
- **Context:** the same; filling `{player}` and `{count}` in translated text.
- **Alternatives:** `str.format` as is; `string.Template` (`$name`); `str.format` restricted to `{name}` and `{name:spec}`, refusing attribute, index, positional, conversion and nested fields when the file loads.
- **Chose:** restricted `str.format`. Translation files come from outside the code, and unrestricted `format` can walk the attributes of a passed object (`{player.__class__}`). Keeping `{name:spec}` lets a translator format numbers (`{ratio:.0%}`); `$name` would lose that.
- **Tags:** i18n, security
- **Reviewed:** approved by the user 2026-11-15.

## A missing translation shows English; a missing English string raises
- **Context:** the same; what a lookup does when a key is absent.
- **Alternatives:** show the key itself; raise always; fall back to the source locale and log once per key and locale, but raise `MissingStringError` when the source has no such key.
- **Chose:** the split. A gap in a translation is expected mid-project and English is the readable answer; a key missing from English is code asking for text nobody wrote, and showing the key would be a plausible wrong value. A missing plural form falls back to `other`.
- **Tags:** i18n, errors
- **Reviewed:** approved by the user 2026-11-15.

## Plural rules are hand-transcribed from CLDR for the supported languages
- **Context:** the same; choosing `one`/`few`/`many`/`other` for a count.
- **Alternatives:** depend on Babel, which carries all of CLDR (tens of MB); transcribe the integer rules for the languages the engine supports and refuse any other.
- **Chose:** transcribe. Eleven small functions cover the ten target languages (plus Italian), tested against CLDR's examples; an unknown language is refused rather than given English's rule. Babel can replace them if the list grows.
- **Tags:** i18n, dependencies
- **Reviewed:** approved by the user 2026-11-15.

## Scenes translate with `self.tr(key, ...)`; other code takes the `Translator`
- **Context:** localisation L1; how game code reaches the translator.
- **Alternatives:** a module-level `tr()` bound to a global current translator, as gettext's `_()` is; `self.container.get(Translator)` only; a `Scene.translator` property in the ADR 0012 style plus a `Scene.tr()` shorthand, with systems and UI builders handed the `Translator`.
- **Chose:** the property and the shorthand. A global would make two applications in one process (as the tests run) share a language, and ADR 0012 already makes scene accessors the way in; `tr` is there because a translated screen calls it on nearly every line. A game with no locales folder gets a `RuntimeError` naming the folder, not a lookup failure.
- **Tags:** i18n, scene, di
- **Reviewed:** approved by the user 2026-11-15.

## The locale is chosen once at startup, from config, then the system
- **Context:** the same; which language a game starts in.
- **Alternatives:** require the game to choose; read only the config; read config, else the operating system's locale, narrowed to the closest available file (`pt-PT` to `pt-BR`, Chinese by script, else the source).
- **Chose:** config, then system, narrowed. A player sees their language without a settings screen, and a game on Steam overrides it with Steam's language (`locale_from_steam`). The folder is optional: without `locales/` no translator is registered, so a game that is not localised pays nothing.
- **Tags:** i18n, config, bootstrap
- **Reviewed:** approved by the user 2026-11-15.

## Fallback faces are engine-wide, set by the game, tried per character
- **Context:** localisation L2, drawing CJK text that Liberation Sans lacks.
- **Alternatives:** bundle Noto Sans CJK in the engine (about 16 MB per region and weight in the wheel); make fallbacks a per-font or per-label option; one engine-wide ordered list the game sets with `set_fallback_fonts()`, tried per character, which both renderers read.
- **Chose:** the engine-wide list set by the game. The game knows its languages and ships only the faces it needs; one list keeps the two renderers in agreement; the order is how a game picks Japanese or Chinese Han forms for the player's language. Single-face files only, because pygame opens fonts by path and cannot pick a face from a collection.
- **Tags:** i18n, text, fonts

## Line metrics stay the default face's when a fallback draws
- **Context:** the same; how tall a string with a CJK character is.
- **Alternatives:** take ascent and descent from every face in use, so a line grows when a CJK glyph appears; keep the default face's metrics always.
- **Chose:** the default face's. A label must not change height because of which characters it holds, and Noto Sans CJK's box fits inside Liberation's at the same size (ascent 0.88 em against 0.905, descent 0.12 against 0.21). Kerning applies only between glyphs of the same face.
- **Tags:** i18n, text, layout

## The pygame renderer splits text into runs using the native character maps
- **Context:** the same, on the software renderer, where SDL_ttf draws one file and does not report missing glyphs.
- **Alternatives:** parse `cmap` tables in Python; depend on fontTools; ask the extension's `NativeFace.covers()`, the same answer the wgpu path uses, and render each run with its own `pygame.font.Font` on the default face's baseline.
- **Chose:** the extension. The two renderers then agree on which face draws each character by construction, and with no fallbacks set the default face renders exactly as before, so existing pixel goldens are untouched. Without the extension, fallbacks are inert and one warning is logged.
- **Tags:** i18n, text, pygame

## CJK line breaking is a hand-written subset of UAX #14
- **Context:** localisation L3, wrapping Chinese and Japanese, which have no spaces between words.
- **Alternatives:** the full Unicode line-breaking algorithm through a Rust crate (`unicode-linebreak`) exposed by the extension; ICU through PyICU; break between CJK characters, between CJK and other text, and nowhere else, with the kinsoku tables for what may not start or end a line.
- **Chose:** the subset. It is what the ten target languages need (Korean and the rest wrap on spaces), it stays in the pure-Python layout that both renderers share and the tests drive with a fake measure, and it adds no dependency. The full algorithm can replace `break_offsets()` behind the same signature if Thai or Khmer, which need dictionaries, are ever added.
- **Tags:** i18n, text, layout

## Case changes take an engine-wide case language
- **Context:** the same; the design system's `uppercase` buttons, wrong in Turkish with `str.upper()`.
- **Alternatives:** pass a locale to every case change; read the translator's locale from the container where the case changes; one engine-wide case language in `pyguara.ui.text_case`, set from the locale.
- **Chose:** the engine-wide setting. A button's draw has no container, threading a locale through every widget would touch every call site, and a game has one text language at a time. Wiring it to `Translator`'s locale changes waits for L1 (#415) to merge; until then a game calls `set_case_language()`.
- **Tags:** i18n, text, ui

## Packs are ZIP files (#430)
- **Context:** packed assets (roadmap phase 2), the pack format `pyguara build` will write.
- **Alternatives:** a custom archive (an index plus concatenated blobs, possibly obfuscated); one SQLite file; a ZIP.
- **Chose:** ZIP. The standard library reads it with random access and no dependency, already-compressed PNG and OGG can be stored and text deflated, and any tool can open one for debugging. Hiding assets from players is not a goal here: the point is an install with one file instead of hundreds, and source protection is a separate item (Nuitka, W29).
- **Tags:** assets, shipping, data-format

## Loaders keep `load(path)`; one module serves the bytes (#430)
- **Context:** the same; how loaders reach packed files ("loader protocol from path to opener" in the roadmap).
- **Alternatives:** change the loader protocol to take an opener or a bytes source; keep `load(path)` and have every loader read through `pyguara.assets`, a mount table consulted before the disk.
- **Chose:** keep the protocol. The path is still the asset's identity (cache key, index entry, error message), a game's own loaders keep working for loose files, and the change to each engine loader is one line. A pack is mounted with a `root`, and a path is looked up in it only if it lies under that root, so the same path names the same asset loose or packed.
- **Tags:** assets, resources, api

## A frozen game mounts its bundled packs on its first asset read (#431)
- **Context:** `pyguara build --pack`; how the shipped game finds the pack.
- **Alternatives:** the game calls `assets.mount_pack()` itself; bootstrap mounts it in `create_application()`; `pyguara.assets` mounts every `.pak` at the bundle root, lazily, on the first read, only when frozen.
- **Chose:** lazily on the first read. Nothing for a game to forget, and it works for a game that reads its data before building the application (Reclaimer checks its game data first). Unfrozen, nothing is mounted, so development reads loose files. The pack's root is the bundle, which is where `--add-data` would have put the folders and where the game's code lives, so code-built paths match.
- **Tags:** assets, shipping, build

## `--pack` is opt-in (#431)
- **Context:** the same; whether `pyguara build` packs by default.
- **Alternatives:** pack by default with `--loose` to opt out; keep loose by default with `--pack` to opt in.
- **Chose:** opt-in, for now. A game whose own reads still call `open()` (Reclaimer, until its PR) would break silently when packed by default. The default can flip once the engine's demos and Reclaimer read through `pyguara.assets`.
- **Tags:** assets, build, cli

## CI runs in two tiers, chosen by what a pull request changes (#432)
- **Context:** CI took about 16 minutes per push, with 14 jobs, and runs queued behind each other when several PRs were open.
- **Alternatives:** keep everything on every push; move the slow platforms to a nightly schedule; a `full-ci` label that turns the full tier on; a tier chosen by the changed paths.
- **Chose:** changed paths. Every pull request push runs quality, Linux 3.12 with coverage, the Python store and Windows. Python 3.13, macOS and the wheels run on a push to main, on `workflow_dispatch`, and on a PR that touches `rust/`, `Cargo.*`, `pyproject.toml`, `uv.lock`, `pyguara/native.py` or the workflows, which is what those jobs exist to check. A label would need someone to remember it, and adding any label would restart the run. A nightly schedule would find breakage hours after a merge, not on the merge.
- **Tags:** ci

## Windows stays on every pull request; macOS does not (#432)
- **Context:** which platform jobs belong in the fast tier.
- **Alternatives:** both on every PR; neither (Linux only).
- **Chose:** Windows on every PR, because the game ships there first and this suite's Windows failures (encoding, file locks, timers) came from plain Python changes. macOS failures so far came from the native side, which puts a PR in the full tier anyway, and every merge runs it.
- **Tags:** ci, platforms

## Duplicate CI work removed rather than kept as belt and braces (#432)
- **Context:** three jobs repeated work another job already did.
- **Alternatives:** keep them; remove them.
- **Chose:** removed. The 3.12 job ran unit and integration tests and then the whole suite again for coverage, so coverage is now the one run. Build Verification's `uv build` repeats what the wheels and sdist jobs build. Network (Windows) ran 449 network tests that the Windows test job also runs, so only its loopback measurement moves into the Windows job.
- **Tags:** ci

## Parallel tests (pytest-xdist) wait for a native crash fix (#432)
- **Context:** `-n auto` halved the local suite (204 s to 102 s), but with coverage one worker aborts in `WgpuWindow.present()` or segfaults during garbage collection.
- **Alternatives:** ship xdist now with `--dist loadfile`; ship it with the failing test excluded; fix the crash first.
- **Chose:** fix first, on its own branch. Replaying that worker's test order serially crashes too, so it is an engine defect that the default order hides, not an xdist problem. Hiding it would make CI fail at random on whichever order a run gets.
- **Tags:** ci, native, wgpu

## Docstring baseline keyed by dotted name, not line number (#434)
- **Context:** the check needs to ignore the 732 findings that exist today and fail on new ones.
- **Alternatives:** (a) `path:line` keys, as ruff prints; every edit above a docstring would make the entry stale. (b) `# noqa`-style markers in 500 docstrings, which adds noise to the files being cleaned. (c) `RULE path dotted.name` in one text file, which the check also fails on when an entry matches nothing.
- **Chose:** (c). Entries survive unrelated edits, the file can only shrink, and `--prune-baseline` only removes. Cost: two objects with the same dotted name in a file share an entry.
- **Tags:** tooling, docstrings, ci

## History and benchmark rules narrowed to phrasings, at the cost of misses (#434)
- **Context:** the first scan flagged "used to", "no longer", "previously" and any `N ms`; about half the hits were reference text ("the key used to load it", "waits 100 ms").
- **Alternatives:** (a) broad patterns and a long allowlist. (b) Narrow patterns: "used to" only after a subject that makes it past tense, a figure only with a decimal point or as a speed-up.
- **Chose:** (b). A CI rule that flags correct text gets allowlisted by reflex. Cost: it misses some history (131 hits broad, 50 narrow); `DS001`'s length cap catches most of those docstrings anyway.
- **Tags:** tooling, docstrings

## The docstring check also runs inside pytest (#434)
- **Context:** the documented gate is `pytest && ruff check . && mypy pyguara`; `make lint` is what CI's Code Quality job runs.
- **Alternatives:** (a) `make lint` only, so the documented gate would not see a finding until CI. (b) A fourth command in the gate. (c) One test that runs the check on the repository.
- **Chose:** (c), with `make lint` as well. The gate stays three commands.
- **Tags:** tooling, ci

## Leaked wgpu devices are bounded by the test suite, not shared by the engine (#437)
- **Context:** the 10th live `NativeGpu` segfaults on Mesa GL-on-D3D12 (WSLg). Tests that never shut down an application kept its device alive until a full GC, so test order decided whether the suite crashed.
- **Alternatives:**
  - share one wgpu instance, adapter and device per process across `NativeGpu` objects;
  - raise a clear error past a fixed count;
  - make every test shut its applications down;
  - collect garbage from a conftest fixture when too many devices are alive.
- **Chose:** the fixture, plus the `live_devices()` counter for it to read.
  - A game holds one device. Sharing would restructure `gpu.rs`, and GL needs the display handle when an instance is created, all for a case only tests reach.
  - A fixed error count would be wrong on every driver but this one.
  - Fixing each test fixes today's tests, not the next one.
- **Tags:** native, wgpu, tests

## DOC502 left off; only DOC501 enabled (#441)
- **Context:** the plan proposed enabling ruff's DOC502 (a documented exception is not raised) and called its 100 findings false docstrings.
- **Alternatives:** (a) enable it and delete the 100 `Raises:` entries. (b) Enable it with 100 `noqa`s. (c) Leave it off and enable only DOC501.
- **Chose:** (c). Nearly all 100 document an exception raised by a callee, which ruff cannot see; (a) would delete true contracts.
- **Tags:** tooling, docstrings, ruff

## DOC501 exempts Click commands and Studio's operation handlers (#441)
- **Context:** DOC501 flagged 7 Click commands and 11 handlers in `studio/ops/builtin.py`.
- **Alternatives:** (a) add `Raises:` to each. (b) Per-file ignores.
- **Chose:** (b). A Click docstring is the `--help` text; every operation handler raises `OperationError` for a bad argument, which the protocol states once.
- **Tags:** tooling, docstrings, cli, studio

## Removed measurements go to `performance.md` only when they were nowhere else (#442)
- **Context:** about 22 docstrings carried benchmark figures.
- **Alternatives:** (a) move every figure into `docs/guides/performance.md`. (b) Check each against the docs and move only the missing ones.
- **Chose:** (b). Most were already in the guide or an ADR under another rounding (63x there is 56.3x; 30.9 ms is 30.87 ms). Three were not, and are now in one table.
- **Tags:** docs, performance

## Module examples move under an `Example:` section (#442)
- **Context:** many module docstrings held a code sample in the middle of their prose, which counts toward the 8-line limit.
- **Alternatives:** (a) drop the samples. (b) Keep them under `Example:`, which ends the prose.
- **Chose:** (b). The sample is usually the most useful part of the docstring.
- **Tags:** docs, docstrings

## Bold removed mechanically; length fixed by hand (#444)
- **Context:** 63 test docstrings used `**bold**` and 110 were over the prose limit.
- **Alternatives:** (a) rewrite all by hand. (b) Strip bold with a script, since removing the markers cannot change meaning, and rewrite only the long ones.
- **Chose:** (b).
- **Tags:** docs, tests, docstrings

## An unverifiable claim in a test docstring is cut, not restated (#444)
- **Context:** many long test docstrings narrated a past defect in a backend or code path that has since been retired or rewritten.
- **Alternatives:** (a) keep the narrative, shortened. (b) Keep only what the test asserts today and why, and drop statements about code I could not confirm still exists.
- **Chose:** (b). A shortened story about ModernGL is still a statement about code that is gone.
- **Tags:** docs, tests

## Comment findings are named after the enclosing definition (#445)
- **Context:** an allowlist entry for a comment needs a key that survives line moves.
- **Alternatives:** (a) `path:line`. (b) The dotted name of the definition around the comment, plus `#comment`.
- **Chose:** (b), the same key shape docstrings use. Cost: all comments in one function share an entry per rule.
- **Tags:** tooling, docstrings

## The baseline file is deleted; the mechanism stays (#445)
- **Context:** the baseline reached zero entries.
- **Alternatives:** (a) delete the file and the baseline code. (b) Delete the file, keep `--write-baseline` and `--prune-baseline`.
- **Chose:** (b). Extending the check to `games/` and `tools/` (#267) will need a baseline again.
- **Tags:** tooling, docstrings

## Parallel tests are opt-in per command, not in addopts (#438)
- **Context:** enabling pytest-xdist.
- **Alternatives:** `-n auto` in `pyproject.toml`'s `addopts`; or in the Makefile targets and CI steps only.
- **Chose:** the Makefile (`PARALLEL ?= -n auto --dist loadgroup`) and CI. A single test run stays serial, performance timings are never skewed by sibling workers, and `make test PARALLEL=` runs serially.
- **Tags:** testing, ci

## A test's leaked UI theme is restored by an autouse conftest fixture (#438)
- **Context:** the demo render tests run games that install their own theme as the global, and under xdist a UI test could follow one.
- **Alternatives:** restore the theme in `test_demos_render.py` only; an autouse fixture for every test.
- **Chose:** the fixture. Any test that runs a game can install a theme, and it costs one identity read per test.
- **Tags:** testing, ui

## The engine sets the case language from the locale, not each game (#440)
- **Context:** the roadmap had wiring `text_case` to the locale as Reclaimer's job.
- **Alternatives:** each game calls `set_case_language` on a locale change; `install_translator` does it at startup and on every change.
- **Chose:** the engine. Every game with a translator needs it, and leaving it out gives a plausible wrong answer: English casing that looks right until a Turkish player sees it.
- **Tags:** i18n, text

## Waiting for the GPU on close lives in `detach_window()` (#452)
- **Context:** an offscreen wgpu process could exit while a driver thread still rendered, and segfault under a software driver (#436).
- **Alternatives:** a new `wait_idle()`; a wait in `Drop`; the existing `detach_window()`.
- **Chose:** `detach_window()`. `close()` already calls it on every path, and `Drop` runs at garbage collection in no defined order. `NativeGpu.idle` was added so a test can observe the wait.
- **Tags:** wgpu, shutdown

## `Application.quit()` and a closed-window check, both (#453)
- **Context:** game code had no sanctioned way to end the loop, and closing the window inside a frame crashed that frame's render.
- **Alternatives:** only `quit()`; only tolerating a closed window.
- **Chose:** both. `quit()` is the sanctioned way, and the check keeps games that already call `Window.close()` from crashing. `quit()` dispatches `QuitEvent`, so a game saves in one handler however the player left.
- **Tags:** application, lifecycle

## A scene's name and dispatcher become optional, not removed (#454)
- **Context:** `pyguara.run(MyScene)` needs to build a scene without the caller passing a dispatcher; ADR 0010 proposes the constructor stop taking one.
- **Alternatives:** remove the parameters, breaking every scene in `games/` and Reclaimer; make them optional.
- **Chose:** optional, the same entry point with no break. `run()` has a `setup` hook, because almost every demo registers something between wiring and the first frame. `pyguara.run` imports on call, so the root package stays light.
- **Tags:** api, entry point, scenes

## Demos keep the documented script form (#455)
- **Context:** the roadmap asked for demos to run as modules once `sys.path.append` was gone.
- **Alternatives:** change twenty documented commands to `python -m`; keep `python games/<demo>/main.py`.
- **Chose:** keep it. The editable install makes both forms work, and changing the commands buys nothing.
- **Tags:** demos, docs

## `pyguara new` templates are string constants, with no generated config (#456)
- **Context:** scaffolding a project that runs.
- **Alternatives:** package data or a scaffolding library; string constants in `pyguara/cli/new.py`. A generated `game_config.json`, or a `configure` hook.
- **Chose:** constants (nothing to declare in the wheel, no dependency) and the hook, because a generated config would pin every default of the engine version that wrote it. A non-empty target directory is refused rather than overwritten or merged.
- **Tags:** cli, scaffolding

## The API reference is generated at build time (#457)
- **Context:** publishing an API reference from the docstrings.
- **Alternatives:** commit the generated pages (431 files); generate them on each build.
- **Chose:** generate. Committed pages would drift on every change. `mkdocs-gen-files` and `mkdocs-literate-nav` are pinned below the releases that depend on the `properdocs` fork of MkDocs; moving to the fork is a separate decision. Eight packages gained `__init__.py` rather than being left out of the reference.
- **Tags:** docs, ci

## A capture cut inside a frame drops the partial frame (#458)
- **Context:** SDL's disk audio driver can be closed partway through a frame, and the reader raised on the odd tail.
- **Alternatives:** raise; drop the tail.
- **Chose:** drop it. The stream ends wherever the last write did, so the tail is not data, and raising made a test fail on timing.
- **Tags:** tooling, audio

## The frame profiler marks phases in the frame loop (#461)
- **Context:** a profiler that works in a shipped build.
- **Alternatives:** a step hook; a development tool; marks in `Application.step()`.
- **Chose:** marks in the loop, the only place with all six phase boundaries. `wait` is a phase of its own, so the phases add up to the frame and 5 ms of work doesn't look like 16. The overlay holds one summary for 15 frames: cheaper, and readable.
- **Tags:** profiling, application

## Aseprite frame durations are a field on the clip (#462)
- **Context:** importing tags whose frames have different durations.
- **Alternatives:** duplicate frames at a common tick; a `frame_durations` field. A resource loader, or a function.
- **Chose:** the field (83 ms and 117 ms share only a 1 ms tick) and a function, since `.json` already belongs to `JsonLoader`. A ping-pong tag with a repeat count is refused: the engine has no mode for it, and either approximation would play something the artist didn't draw.
- **Tags:** animation, import

## A config edit in Studio is an `EditCommand` on the scene's stack (#463)
- **Context:** making engine configuration editable from Studio.
- **Alternatives:** a second history for config; the scene's stack.
- **Chose:** the scene's stack, for one history, journal and approval mode. The cost is a play-mode refusal and losing the entry on a scene switch. It is one `config` operation with three verbs, classed `write_disk`, because the operation surface is budgeted. Saving keeps the undo history. Whether `None` is allowed is judged by the declaration, in `ConfigManager`, so a game's own options menu gets the same answer.
- **Tags:** studio, config

## Saving under a profile writes the values underneath (#464)
- **Context:** `ConfigManager.save()` wrote an active profile's overrides into the file.
- **Alternatives:** write the base wholesale (drops a direct assignment, which the docs allow); refuse to save under a profile (stops a mid-run options save); write live values with only profile-owned settings swapped for the base.
- **Chose:** the last.
- **Tags:** config

## The resource browser is its own operation (#465)
- **Context:** listing, previewing and spawning from assets in Studio.
- **Alternatives:** fold the verbs into `scene` or `project_overview`; a new `resources` operation, raising the cap to 25.
- **Chose:** a new operation. Neither existing one is about assets, and a verb an agent has to guess the home of costs more than one more tool. Spawn refuses a whole file when one component can't be built, and skips keys that aren't components. Preview loads data files only. The panel caches its listing for 30 frames.
- **Tags:** studio, resources

## The tone-loop capture waits for four idle polls (#466)
- **Context:** the capture ended a lap early on Windows.
- **Alternatives:** a longer fixed drain (tried, aimed at the wrong cause); waiting for the file to reach its size (not reliably readable while open on Windows); consecutive idle polls.
- **Chose:** four consecutive idle polls.
- **Tags:** tooling, audio, windows

## pygame as an extra: no fallback, and a fixed headless input backend (#467)
- **Context:** making `pygame-ce` optional.
- **Alternatives:** use pygame's input when importable; always the null backend. Fall back to wgpu when pygame is missing; raise.
- **Chose:** always the null backend in headless applications, since a backend that depends on what is installed makes a test pass on one machine and fail on another; and raise before the import, since the engine never switches renderer on its own. `dev` lists `pygame-ce` directly, not a self-referencing extra.
- **Tags:** packaging, pygame

## A Rust-only subsystem keeps golden vectors and a Python reference (#468, #470, #471, #475, #476)
- **Context:** retiring the Python twin of each native subsystem (ADR 0011, Decision 3).
- **Alternatives:** golden vectors only; the Python reference only; both.
- **Chose:** both. The reference keeps two independent witnesses, and the vectors still stand if the reference and the Rust are ever changed together. Tests fail, not skip, without the extension, since a skip is a green run that tested nothing. `accelerate=` is removed, not accepted and ignored, which would report a store not in force. Flocking goldens compare exactly (the solver is reproducible); the pools compare to 0.001 (exact would fail where `cos` differs in the last bit; the old parity's 0.05 would pass a real slip). `Particle` is removed rather than exported unused. The pools leave the idle-to-full ratio guard, since compacting a 2.7 us pool is no longer a question. Order-independence tests use the reference `SpatialHash`, the one that can falsify the claim; complexity guards measure the shipped index.
- **Tags:** native, testing, adr-0011

## `SpatialHash` writes go to a pending list (#473)
- **Context:** the native index rebuilt its grid on every write.
- **Alternatives:** a fully incremental grid with per-cell lists (O(1) inserts, but loses the flat layout the sweep path is fast for); a pending list scanned by queries.
- **Chose:** the pending list, flushed past `max(16, sqrt(2n))` entries, which balances scanning against rebuilding. `remove` leaves the grid alone; a reused slot is marked pending so its old entry can't answer for the new key.
- **Tags:** spatial, performance

## A steer-only flock steers by the positions it was given (#474)
- **Context:** the native store advanced positions internally under `integrate=False`, then discarded them.
- **Alternatives:** keep the native behaviour; match the Python path.
- **Chose:** the Python path's. `integrate=False` means something else moves the agents, so within a tick nobody has moved.
- **Tags:** ai, flocking

## Console logging resolves stdout when it emits (#477)
- **Context:** a logger created before `studio ops` reserved stdout wrote into the protocol stream.
- **Alternatives:** re-point existing handlers inside the Studio command; resolve stdout at emit time.
- **Chose:** at emit time. Any caller that redirects stdout gets the same behaviour, and there is no list of loggers to keep in step.
- **Tags:** logging, studio

## `native_acceleration` is removed, not left at `required` (#478)
- **Context:** ADR 0011 said the switch "ends as `required`".
- **Alternatives:** an enum with one legal value; keep the old values and ignore them; remove it.
- **Chose:** remove it. A setting that can only be one thing is noise, and ignoring old values would be a plausible wrong value; old config files load with the unknown-key warning. The Python-store CI job went with it.
- **Tags:** native, config, adr-0011

## Only all-interpolating components blend natively on a guest (#479)
- **Context:** moving replication's interpolation beside the transport.
- **Alternatives:** every component; only those whose every field interpolates.
- **Chose:** the latter. Discrete fields are Python objects that change only when a snapshot does. Rust calls a generated writer per component (straight-line attribute writes, `setattr` for a name that isn't an identifier), and remotes are keyed by a client-side handle, not the network id.
- **Tags:** networking, performance

## Batched primitives reuse the per-primitive drawing (#480)
- **Context:** drawing arrays of rectangles, circles and lines in one call.
- **Alternatives:** the shape shader; new native entry points over the per-primitive drawing.
- **Chose:** the per-primitive drawing, so pixels match drawing them one at a time. A row truncates as `Rect` does.
- **Tags:** graphics, wgpu

## Pymunk rays: first hit, every hit only when needed (#482)
- **Context:** `raycast` hit sensors, and a moved static body stayed at its old place for queries.
- **Alternatives:** collect every hit always (14x slower on long rays); first hit, then all hits only when needed. Reindex on step; reindex on every position or rotation set.
- **Chose:** first hit, and reindex on every set (0.5 us, for queries correct before the next step). The pymunk engine was retired in the same release (#494).
- **Tags:** physics, pymunk

## Rapier reproduces Chipmunk where the contract depends on it (#483, #484, #485, #486)
- **Context:** adding Rapier beside pymunk, held to the same tests.
- **Alternatives:** follow Rapier's own conventions; reproduce the pymunk backend's behaviour wherever games depend on it.
- **Chose:** reproduce it, each case covered by a test run on both engines: joints follow the pymunk backend's mapping, not the enum's descriptions; one-way platforms use the same normal test, in Rapier's contact-modification hook, every solver step; the native sweep calls the same query as `overlap_box`, so it's exact by construction. Events are reported after each substep, with the one-step difference documented. `rapier2d-f64` at 100 pixels per unit. `max_force` is refused where Rapier can't honour it.
- **Tags:** physics, rapier, parity

## A letterboxed game draws its UI into the final pass's input (#488)
- **Context:** UI and mouse ignored the letterbox when the window was resized.
- **Alternatives:** a native screen viewport for the UI; draw the UI into the buffer the final pass scales.
- **Chose:** the buffer: no Rust change, and scissors, polygons and text stay in render pixels. The cost is UI scaled bilinearly with the world. The mouse is mapped from the graph's own letterbox, after the editor's first refusal and before `InputManager`, so replays record game pixels.
- **Tags:** graphics, ui, input

## The window system is chosen in Python, forced in Rust (#489)
- **Context:** WSLg's Wayland drew a garbage band round winit's window.
- **Alternatives:** decide in Rust; decide in Python and have Rust only force a backend and check libraries.
- **Chose:** Python, where the policy can be unit-tested and logged. WSLg is detected from `WSL_DISTRO_NAME`, `WAYLAND_DISPLAY` and `DISPLAY`. A missing `libxkbcommon-x11` under WSLg falls back to Wayland with a warning; an explicit `x11` without it is an error.
- **Tags:** window, linux, wsl

## `create_physics_engine` takes `PhysicsConfig` and returns the engine uninitialised (#490)
- **Context:** letting a game's own physics worlds follow `physics.backend`.
- **Alternatives:** take the whole config or the `ConfigManager`; take the one section it reads.
- **Chose:** `PhysicsConfig`, returning the engine uninitialised so the caller calls `initialize(gravity)`, as bootstrap and Reclaimer already did.
- **Tags:** physics, api

## A copied component skips engine handles through the deepcopy memo (#491)
- **Context:** Studio's Play and duplicate copied a Rapier body handle.
- **Alternatives:** a `__deepcopy__` on each backend's body type; exclude handles through the deepcopy memo.
- **Chose:** the memo: one place covers both copy paths and any backend's handle type.
- **Tags:** studio, physics

## Pymunk retired in the same release as the Rapier default (#492, #494, #495)
- **Context:** ADR 0011 said pymunk would be retired a release after Rapier became the default.
- **Alternatives:** keep pymunk selectable for a release; retire it in the same one.
- **Chose:** the same release (the user's call, 2026-11-18, by merging #494; ADR 0011 amended in #495), because Reclaimer pins a commit rather than a release. `pymunk` is refused by name (`RetiredBackendError`), not mapped to Rapier. The default stays at 4 substeps: lowering it needs its own measurements.
- **Tags:** physics, adr-0011, release

## `Vector2` keeps a tuple's equality and hash (#496)
- **Context:** replacing the `pymunk.Vec2d` subclass with a native type.
- **Alternatives:** a plain value type that compares unequal to tuples; one that equals and hashes as `(x, y)`.
- **Chose:** keep tuple equality and hash: an unequal tuple would make `v == (0, 0)` a silently wrong False. Squares are `x * x` everywhere, which moves pymunk's `**` methods by at most one bit. Components are stored as `f64` and as Python floats, chosen over PyO3 getters and `double` members after measuring all three. An infinite angle, or NaN in `snapped`, raises as Python's `math` and `round` did. The wheel matrix's skipped platforms stay skipped; that is a separate decision.
- **Tags:** vector2, native, compatibility

## Columnar extraction pushes into `NativeGpu` directly (#498)
- **Context:** drawing a columnar world's sprites in one native call (ADR 0008, increment 2).
- **Alternatives:** return instance bytes to Python; push into the GPU's instance list from Rust.
- **Chose:** push directly: both live in one crate, and a return trip is the crossing the design removes. One per-sprite function serves both paths, so they can't drift. Everything is validated before anything is pushed. A NaN depth raises, since Python leaves NaN keys in an arbitrary order and Rust's sort can panic on them. No atlas regions, materials or parenting yet.
- **Tags:** columnar world, graphics, adr-0008

## Wiring columns into `EntityManager` is postponed (#499)
- **Context:** the next step of 6g was a core change: `EntityManager` storing some components in columns.
- **Alternatives:** build it as an opt-in foundation; postpone until a consumer exists.
- **Chose:** postpone (the user's call, 2026-11-18). Measured first: no demo and not Reclaimer draws sprites through `Scene.render`, frame time is native GPU work, and per-entity view reads are 3.5x slower than `Transform.position`. Resume when a game draws thousands of sprites that way, measuring it before and after.
- **Tags:** columnar world, ecs, measurement

## A sprite flip is a negative scale set in `submit` (#500)
- **Context:** `Sprite.flip_x` and `flip_y` were read by nothing.
- **Alternatives:** a flip flag through every backend; a negative scale; read the flags with `getattr` and a default.
- **Chose:** a negative scale, which the backends already agreed means a mirror, with the flip done before the turn, as `draw_texture` does. `Renderable` declares both fields strictly, so an unflipped sprite pays two attribute reads. `ColumnarSprite` has no flip yet.
- **Tags:** graphics, sprites

## Studio is excluded from builds by default (#508)
- **Context:** `pyguara build` bundled `pyguara.studio` into every shipped game.
- **Alternatives:** keep bundling it; exclude it with a flag to opt in; move Studio to an extra.
- **Chose:** exclude it by default, with `--with-studio` to keep it, since a shipped game is the common case. Studio stays in the base package because `pyguara studio ops` needs no extra dependency. The lookup's broad `except` was narrowed: a guard must not return a plausible wrong value.
- **Tags:** build, studio

## Studio's operations split by domain, registration order kept (#509)
- **Context:** `studio/ops/builtin.py` held every operation.
- **Alternatives:** split and reorder freely; split and keep the exact registration order.
- **Chose:** keep the order exactly, so the tool list clients see is unchanged and the refactor is provable by a diff. `list_operations` stays in `builtin.py`, since moving it would make an import cycle. Shared helpers are public names in a private `_args.py`.
- **Tags:** studio, refactor

## Pre-alpha history archived, retired probes deleted (#510, #513)
- **Context:** cleanup step 1 of `repo_cleanup_plan.md`.
- **Alternatives:** repair the retired probe tools; delete them; keep everything in the tree.
- **Chose:** archive the history under `archive/pre-alpha-history` and delete the retired probes, since each answered a question an ADR records and the code it measured is gone. `columnar_probe.py` was kept against the plan, as 6g's measurement, and `rust_core.md` because ADRs cite it by path. The dependency map became `tests/test_layering.py` rather than a regenerated document, so it cannot go stale. The slicer moved into its demo rather than becoming a CLI command.
- **Tags:** cleanup, repository

## `games/` becomes `examples/`, each demo with its own tests (#511)
- **Context:** cleanup step 3.
- **Alternatives:** a `conftest.py` at the repo root; `examples/conftest.py` importing the engine's autouse fixtures.
- **Chose:** `examples/conftest.py`, which keeps the top level clean. The moved tests keep their file names inside `tests/` packages, so same-named files in different demos cannot collide. The docstring check's test rules apply to any `tests` folder rather than to all of `examples/`.
- **Tags:** cleanup, examples, tests

## Demos booted from `PYGUARA_EXAMPLES` (#514)
- **Context:** capture tools and pixel tests need to boot demos from a copy outside the repo.
- **Alternatives:** a pytest option; an environment variable.
- **Chose:** an environment variable, because the capture tools and the subprocess frame scripts need it too. Callers change the working directory, not `load_demo`, so importing a demo has no side effect. A same-named package already imported from the repo is guarded against.
- **Tags:** tests, examples, tools

## No direct swapchain path, and 4 substeps stay (#515)
- **Context:** #506 asked for the present copy's cost and physics at 1, 2 and 4 substeps, to change either only on the numbers.
- **Alternatives:** render straight to the swapchain; keep the copy. Lower the substep count; keep 4.
- **Chose:** keep both. The copy is under 1% of a frame on a discrete GPU (94/152 us at 1080p/1440p on an RTX 3050), measured without a window so WSLg's compositor is excluded. Joints need 4 substeps, and the one real game never steps the solver. The copy on an integrated GPU is still to be measured on hardware.
- **Tags:** graphics, physics, measurement

## `NativeSteam` hardened against the SDK, with a C fake (#516)
- **Context:** the unsafe audit (#503) of `steam.rs` and `mixer.rs`.
- **Alternatives:** check struct offsets by reasoning about packing, or by compiling against the SDK headers; test with a Rust mock or a fake `steam_api` in C.
- **Chose:** compile against the headers, kept out of the repo, and a fake `steam_api` in C, so the tests drive the real loading and manual-dispatch path. Clippy in CI denies only `undocumented_unsafe_blocks`, so the existing style warnings do not become a cleanup.
- **Tags:** steam, native, safety

## The no-GPU dialog lives in Python (#518)
- **Context:** a windowed build that dies at startup showed the player nothing (#504).
- **Alternatives:** a dialog in the crate or in `pyguara.crash`; the fallback as an optional backend name or as a bool.
- **Chose:** `pyguara.crash`, so it still works when the extension fails to load, and only where nobody reads stderr, so development runs and tests never open one. `display.software_fallback` is a bool, because pygame is the only software renderer and config coercion has no rule for an optional enum. `pyguara build` already bundles pygame whenever it is importable; that is now documented.
- **Tags:** startup, graphics, crash

## The Windows version resource uses `--game-version` (#519)
- **Context:** #354, unblocked once CI had a Windows job.
- **Alternatives:** `--version`; `--game-version`. A `0.0.0` default; no resource without a version.
- **Chose:** `--game-version`, since `--version` reads as the CLI's own flag, and no resource rather than a made-up version. The resource is not limited to Windows hosts, matching `--bundle-id` on macOS.
- **Tags:** build, windows

## One `EndCode` for every session end (#520)
- **Context:** `Refused`, `Left`, `PlayerLeft` and `SessionFailed` carried only English text (#447).
- **Alternatives:** one enum per event or one for all; the code as a byte inside the refusal or as its own control message.
- **Chose:** one enum, so a game keeps one table of translation keys, sent as its own control message so refusals stay readable across engine versions. `code` defaults to `UNKNOWN` so code that builds these events keeps working.
- **Tags:** net, localisation

## `fitted_size` binary-searches the size (#521)
- **Context:** #448 asked for Reclaimer's `draw_fitted` as an engine helper.
- **Alternatives:** step down one size at a time; binary search. A helper alone, or an option on `Text`.
- **Chose:** binary search, returning only a size measured to fit, and the helper alone, as the issue asked.
- **Tags:** ui, text

## The game applies Steam's language itself (#522)
- **Context:** reading `GetCurrentGameLanguage` (#446).
- **Alternatives:** `install_translator` applies it; the game applies it after opening Steam.
- **Chose:** the game, because Steam opens after startup. A null `ISteamApps` gives `None` rather than refusing Steam.
- **Tags:** steam, localisation

## A system's code reload swaps the class and keeps the state (#523)
- **Context:** #512, where phase 8 had said "no state carried, `on_enter` runs again".
- **Alternatives:** rebuild the system and re-run the scene's `on_enter`; swap the class of the live object.
- **Chose:** swap the class. Re-running `on_enter` would duplicate the scene's entities, and the engine cannot rebuild a system without its constructor arguments; `on_reload()` covers new setup. Every class in a reloaded module must be a system. No event is dispatched on a reload, which would have needed a change to `pyguara/events/`; `drain()` returns the results and they are logged.
- **Tags:** dev, hot-reload, systems

## Replays are one file each, with no index (#524)
- **Context:** the replay library API (#58).
- **Alternatives:** an index file beside the replays; the directory as the index.
- **Chose:** the directory, so there is no second record to get out of step. A damaged replay is listed rather than skipped.
- **Tags:** replay, persistence

## Replay speed counts whole frames, and seeking back restarts (#526)
- **Context:** pausing, stepping, speeding and seeking a replay (#58).
- **Alternatives:** scale the recorded delta, or play whole recorded frames; seek back through snapshots, or by replaying from the start.
- **Chose:** whole frames, because a scaled delta changes the fixed-step count and desyncs the replay. Seeking back replays from the start through a game-supplied `restart`, since snapshots would mean serialising arbitrary game state; without `restart` a seek back raises. A seek runs at most 240 frames per displayed frame. The bar is drawn beside the frame profiler, not as a `tools/` `Tool`, so it works in a shipped build. Shown controls hold at the end; hidden ones hand input back as before.
- **Tags:** replay, determinism

## A rewind cancels pending delayed events (#529)
- **Context:** a `dispatch_after` event scheduled before a rewind still arrived after it, and the world left the recording.
- **Alternatives:** a public `EventDispatcher.cancel_delayed()`; refuse to rewind while events are pending; leave it to the game's `restart`; rewind from a world snapshot.
- **Chose:** `cancel_delayed()`, a core change approved by the user. Refusing would block any game with timers, `restart` had no way to cancel them, and snapshots are too big for this fix. Queued events and subscriptions are left alone.
- **Tags:** replay, events

## Atlas trimming is opt-in, with the offset as its own field (#527)
- **Context:** #61's trimming, fitting and multi-page items.
- **Alternatives:** trim by default or on request; put the trim offset in `original_size` or in its own field.
- **Chose:** on request, since a trimmed region drawn at its rect's size comes out smaller without warning. The offset is its own field, because `original_size` already means the source size. Pages spill over only when metadata is written, as the page index lives nowhere else. Equal-height sprites are ordered by name. Shelf packing is kept; MaxRects and rotation are outside phase 8's scope.
- **Tags:** atlas, cli, assets

## Scene re-entry is fixed in `SceneManager` (#528)
- **Context:** #525 found that `switch_to()` then `begin()` on one scene dropped its systems. The cause was wider: any scene re-entered after it exited ran without its engine systems and with a disposed scope.
- **Alternatives:** special-case `begin()`; re-wire any exited scene on entry. Make switching to the current scene a no-op, or a re-entry.
- **Chose:** re-wire on entry in `SceneManager`, for switch, push, layer and transition alike. Switching to the current scene re-enters it, which a "restart level" needs, and `begin()` skips the switch when its scene is already current. Entities persist across re-entry, as before, now documented.
- **Tags:** scene, lifecycle

## #267 narrowed to examples and tools (#530)
- **Context:** whether ruff's docstring rules should cover tests, examples and tools.
- **Alternatives:** close it as not planned; enforce on all three; enforce on examples and tools only.
- **Chose:** examples and tools, which people read to learn the engine: 70 findings under the Google convention. Docstrings on every test would mostly repeat its sentence-shaped name. `tools/check_docstrings.py`'s content rules still do not cover examples and tools.
- **Tags:** docstrings, lint

## Phase 9 builds its own trigger (#532)
- **Context:** phase 8 left six issues waiting for a game that needs them.
- **Alternatives:** keep waiting for Reclaimer; build the production layers now, with a horde demo as the measurement.
- **Chose:** build them now. The production layers are what a professional engine has anyway, and the performance items need a measurement, not a consumer. Changes to `EntityManager` and `events/` go to the user first.
- **Tags:** roadmap, process

## Sprites are drawn over the frame, not after a clear (#533)
- **Context:** drawing a scene's sprites cleared the frame to black first.
- **Alternatives:** make the clear's colour configurable; remove it.
- **Chose:** remove it. A clear per flush is wrong for layers, whatever its colour.
- **Tags:** graphics, scene

## Culling lives in `Scene.render`, on by default (#535)
- **Context:** a scrolling horde builds sprites for enemies far off screen (#161).
- **Alternatives:** cull in `RenderSystem`; off by default.
- **Chose:** `Scene.render`, which owns the camera; giving `submit` one would change its API. The bound is the sprite's diagonal, so no turn hides something visible. On by default with `Scene.cull_sprites` to opt out, since an opt-in leaves the gain to those who know to ask.
- **Tags:** graphics, performance

## Animators advance in one exact pass (#536)
- **Context:** `AnimationSystem`'s per-animator cost at 10,000.
- **Alternatives:** a due-time scheduler; a batch pass that keeps the per-tick logic.
- **Chose:** the batch pass, so frame timing and frame events stay where they were.
- **Tags:** animation, performance

## Correição is the horde benchmark (#537, #546)
- **Context:** phase 9's trigger, a demo that measures a horde.
- **Chose:** every sprite through `Scene.render`, the path culling and the swarm change. A fixed seed and an autopilot, so every run is the same raid. The camera, decals and pulse ring sit on whole pixels, since pixel art shimmers otherwise and the backends round differently. The probe reports systems per fixed tick, since a slow frame runs several. As a `Swarm`, the raid has eight kinds rather than a speed per ant, and its detail band is the screen's half-diagonal plus 100 px, so anything visible steers every tick.
- **Tags:** examples, performance, swarm

## Hordes are a native swarm, not columns in the ECS (#538, #540, ADR 0013)
- **Context:** Correição's profile showed per-entity work is the cost (6g).
- **Alternatives:** opt-in column storage inside `EntityManager` (#538, proposed then dropped); a flock that owns its agents outside the ECS.
- **Chose:** a swarm outside the ECS. It sweeps Jacobi-style, every agent steering from the tick's starting state, so the sweep can use threads; it takes the *k* nearest neighbours, not the first *k* found, which would depend on scan order. `rayon` joined as a dependency.
- **Tags:** swarm, ecs, adr

## The swarm's sum order is the grid's (#541)
- **Context:** neighbour sums must be reproducible against a reference.
- **Alternatives:** sort neighbours by slot.
- **Chose:** the grid's order, reproduced by the reference. Sorting put the 10,000 tick at 18.5 ms, missing criterion 2. The cost is that the goldens depend on `grid.rs`'s hash constants, documented there. Freed slots are reused last-freed first; an id is the generation shifted 32 bits joined to the slot; batch calls validate everything before changing anything.
- **Tags:** swarm, determinism, native

## Swarm level of detail coasts from the tick's start (#542)
- **Chose:** off-tick agents coast from the starting state and bands are measured from it, so update order still cannot matter. The phase is `(slot + tick) % period`, not random per agent, which would need stored state. A neighbour cap was measured slower and dropped.
- **Tags:** swarm, performance

## A swarm draws as a batch source in the render queue (#543)
- **Alternatives:** draw straight to the backend, as `ParticleSystem` does.
- **Chose:** a batch source, so a swarm stacks among sprites by layer. The frame rate is per kind, not per agent, and looks have no frame events; an agent that needs them is promoted.
- **Tags:** swarm, graphics

## Swarm threads collect steps, then write back (#544)
- **Alternatives:** per-thread copies of the grid.
- **Chose:** a step per agent, collected and written back. The shared pool is used only from 512 slots, so small swarms skip the hand-out cost. Visited buckets go in a list up to 32 cells and a hash set beyond.
- **Tags:** swarm, native, performance

## Promotion keeps the visible frame; adoption restarts the clip (#547)
- **Chose:** a promoted `Animator` is advanced by the agent's age within its cycle, so the frame doesn't jump. Adoption restarts the clip, since carrying a phase into the swarm would need a spawn-with-age call nothing needs yet. `SwarmLook.z_index` became an `int` to match `Sprite`.
- **Tags:** swarm, animation

## Spawn tables resolve everything before creating anything (#549)
- **Context:** weighted prefab picks (#51).
- **Alternatives:** `PrefabPool`, which reads as object pooling; `SpawnEntry`, which `kits.spawn` already uses.
- **Chose:** `SpawnTable` and `SpawnChoice`. Every pick resolves before any entity exists, so a failure leaves no half-spawned wave.
- **Tags:** prefabs

## Prefab migrations reuse persistence's, on raw data (#550)
- **Alternatives:** a prefab-only migration registry; migrate the parsed `PrefabData`.
- **Chose:** persistence's `MigrationManager`, one shape for every versioned file, run on the raw data so a step can rename a component before anything looks it up.
- **Tags:** prefabs, persistence

## Variants wrap the resolver (#551)
- **Alternatives:** `factory.create_variant`, which would also need a `variant` field on spawn choices and children.
- **Chose:** a resolver, so every entry point takes a variant name with no new plumbing. A field both multiplied and overridden is refused at construction; multiplied `int` fields round to the nearest.
- **Tags:** prefabs

## Prefab data that does not fit its field raises (#552, #560)
- **Context:** bad data passed through, and the `hints = {}` fallback skipped every conversion.
- **Alternatives:** refuse a component with an unresolvable annotation at registration; keep guessing that a dict with `x` and `y` is a vector.
- **Chose:** handle unresolvable annotations per field, since refusing would break `AIComponent`; unwrap `X | None` instead of the shape guess, which cannot tell a vector from data with those keys. Number checks keep `isinstance` rather than exact types, which would reject NumPy scalars.
- **Tags:** prefabs, validation

## Prefab children are validated, built, then rolled back on failure (#556)
- **Alternatives:** warn and skip a missing child, as before.
- **Chose:** raise, since a parent without its children is a plausible wrong value. Validation catches resolution, cycles and ids; rollback covers the rest and keeps "nothing created".
- **Tags:** prefabs, ecs

## Asset fields load when a component is built (#557, #559)
- **Alternatives:** load assets in `PrefabLoader`, which has neither the registry nor a resource manager.
- **Chose:** the registry, where the field's type is known. Build errors are wrapped as `ValueError`, keeping the original as `__cause__`. Correição's animator stays in code, since its frames are live textures prefab data can only name one at a time, and the scene checks every prefab before its 4,000-entity scatter.
- **Tags:** prefabs, resources

## A duplicate entity id raises, even for the same object (#558)
- **Context:** #554, an id reused silently left the old entity in every query. An `ecs/` change.
- **Chose:** raise for any id a live entity has, including re-adding the same object, which is more likely a mistake than an intent.
- **Tags:** ecs

## Scenes share the container's prefab loader (#561)
- **Alternatives:** move `PrefabCache` onto `ResourceManager`.
- **Chose:** share the loader and keep the cache. The move belongs with dependency work, if anywhere.
- **Tags:** prefabs, resources

## Loaders are chosen by the longest registered suffix (#562)
- **Alternatives:** split the file name on its first dot.
- **Chose:** longest match, so `my.level.json` still goes to the JSON loader while `.prefab.json` goes to prefabs.
- **Tags:** resources

## Resource dependencies come from nested loads (#563)
- **Context:** #272.
- **Alternatives:** loaders declare their dependencies; a dependency raises its reference count; a separate cascading reload.
- **Chose:** edges recorded from nested loads, so every loader takes part with no protocol change. A dependency is held by a "has a cached dependent" check, so callers' `acquire()`/`release()` balance means what it did. `reload()` cascades, since stale dependents would be a plausible wrong result. `load_atlas` pins the atlas per call, so `unload_unused()` cannot free it under a caller.
- **Tags:** resources

## A destroyed entity leaves the spatial hierarchy in the scene's subscriber (#564)
- **Alternatives:** fix it in `EntityManager`, an `ecs/` change.
- **Chose:** the scene's removal subscriber. A surviving child keeps its world position, so it doesn't jump when its parent dies.
- **Tags:** scene, transform

## Every test starts with the case language in English (#545, #565)
- **Alternatives:** find the one leaking fixture.
- **Chose:** reset to a fixed default per test, since any future wider-scoped fixture that boots an application would leak it again.
- **Tags:** tests, localisation

## Tile size is a pair; square-only code keeps `tile_size` (#566)
- **Context:** #346.
- **Chose:** `tile_size` stays as a property that raises on a rectangular map rather than guessing. Only orthogonal maps; isometric and hexagonal need another transform and are refused by name.
- **Tags:** tilemap

## Fonts are bytes; a theme names four faces (#567, #568)
- **Alternatives:** a `FontFactory` holding backend objects; one theme font.
- **Chose:** `Font` holds the file's bytes, which every renderer already builds a face from. `bold=` or `italic=` with a `Font` raises, since only pygame can fake a style and the two renderers would disagree. `.ttc` is not claimed. Four faces, since `RichLabel` draws `[b]` and `[i]`; a missing face raises rather than falling back. `text_style` returns only non-default arguments, and `fonts.family` stays as a label.
- **Tags:** text, ui, resources

## Sound variations are named on the manager, on their own stream (#569)
- **Alternatives:** `play_sfx(paths=[...])`.
- **Chose:** named, like `set_sfx_limit`, since avoiding repeats needs a name to remember the last take under. Picks use their own `RandomService` stream, so audio never moves gameplay randomness. Pitch support is checked when set; limits stay per take.
- **Tags:** audio

## Crossfades, layers and ducking live in the mixer (#572)
- **Alternatives:** do them in Python on the music bus.
- **Chose:** the mixer, the only place a sample-exact shared start and per-sample ramps are possible. A crossfade starts when the new track has decoded, so a slow decode leaves no gap and a failed one leaves the old track. Shorter layers are padded with silence. One capability flag covers crossfades and layers. Only music ducks, the deepest duck wins, and the envelope follows the triggering voice.
- **Tags:** audio, native

## Input time is a clock the application advances (#573)
- **Alternatives:** an injected wall clock; event timestamps.
- **Chose:** the sum of `advance()` calls, the live frame time or the recorded delta in a replay, since wall time would not replay. Gestures are built from actions, so rebinding applies; they dispatch under their own name, are buffered like presses and never watch other gestures. The plain action still fires alongside a gesture, since delaying presses adds latency. Sequences ignore presses of actions they do not name. A release lets go of what its key pressed, whatever the context is now.
- **Tags:** input, replay

## A malformed binding is skipped on import (#574)
- **Alternatives:** coerce `"32"` to `32`; raise.
- **Chose:** skip with a warning, as for other malformed entries, so a hand-edited file loads what it can.
- **Tags:** input

## A co-op player leaves through `release()`, with no default leave button (#575)
- **Alternatives:** return None for an unassigned device; Back as the default leave button.
- **Chose:** `KeyError` for an unassigned device, a caller bug. No default, since Back is often a menu button; the same button for join and leave is refused. A player who leaves reads as released.
- **Tags:** input, coop

## Binding capture lives in `InputManager`, per device (#576)
- **Alternatives:** a listener on raw events; change `rebind()`'s default.
- **Chose:** `InputManager`, which can stop the captured press from also firing its old action. A keyword-only `device_only` flag keeps existing callers' behaviour. The capture refuses `ERROR`, defaults to `SWAP`, and reports its outcome in an event rather than raising inside input handling.
- **Tags:** input, ui

## Atlas input is recursive, named with `/` (#577)
- **Alternatives:** opt-in `--recursive`; `.` or `:` as the separator.
- **Chose:** recursive by default, since the old scan silently ignored subfolders. `/` everywhere, so a name doesn't depend on the OS that built the atlas.
- **Tags:** atlas, cli

## Atlas metadata comes from the `.meta` sidecars, strictly (#579)
- **Alternatives:** an atlas manifest; CLI flags.
- **Chose:** the sidecar the loaders already read, so one file describes a sprite loose or atlased. The build refuses a bad sidecar, which would otherwise ship silently; the runtime loader still warns. Frames are plain regions named `name/i`; pivots are in source pixels, so trimming doesn't move them; nine-slice sprites are never trimmed.
- **Tags:** atlas, assets

## Skyline packing; the watch polls a snapshot; the skip hashes content (#581)
- **Alternatives:** MaxRects; `PollingFileWatcher`; file times.
- **Chose:** skyline by default, with shelf as an option. MaxRects saved a page or two on 256 px pages but filled a cropped last page worst and took up to 1.4 s for 400 sprites. No rotation, which needs both renderers to sample rotated regions (#583). The watch compares every file's path, time and size, since `PollingFileWatcher` misses new files and treats deleted ones as unchanged. The skip hashes bytes, settings and engine version, so a fresh checkout skips too. #578 and #580 were replaced by #581 when they conflicted with #577 and #579.
- **Tags:** atlas, cli, performance

## 0.9.0 revised after the engine assessment (#587)
- **Context:** `project/backlog/active/engine_assessment_0_9.md`, an assessment of 0.9.0 before its tag.
- **Chose:**
  - Scene features are methods (`use_physics`, `use_lighting`, `load`), not a `Scene2D` subclass; they cost nothing until called.
  - Maps bake into chunk textures rather than batches of tile sprites: no seams at any zoom, and few draw calls.
  - Shadows compare a distance by angle for each light, worked out in Rust, rather than shadow volumes, so any number of lights stays one draw. Light reaches 8 px into an occluder by default, so walls are lit on the side facing the lamp.
  - The UI marks a press `consumed` and actions skip it, so a game's raw handlers still hear it.
  - A game with an `app_name` uses the player's folders in development too, so a shipped game has already been tried.
  - `load` returns a status, and `load_data` keeps returning the data or None.
  - Smooth shapes are off by default: whole pixels suit pixel art, and the two renderers agree on them.
  - Native stubs are generated from the Rust source by a small script, with no new Rust dependency.
  - `pack`, `echolocation` and `trail` stay in `kits/`; moving them breaks imports for no gain.
  - The columnar spike is removed, to come back as tables (#588).
- **Tags:** release, scene, graphics, physics, input

## Tables beside the ECS, with NumPy columns (#588, ADR 0014)
- **Context:** thousands of things with the game's own rules had no home between entities (2,000 to 3,000 a frame) and `Swarm` (its own rules only).
- **Alternatives:** columns inside `EntityManager` (rejected in ADR 0013); the spike's sparse set per component, with Rust owning the columns; one aligned table per kind of thing.
- **Chose:** one aligned table per kind, drawn through a `TableView`, so a rule is one array expression with no join and `ecs/` is untouched. NumPy owns the columns: Rust only draws and finds neighbours, and an array from before a resize turns read-only instead of blocking it. Ids only rise, so a sorted id column finds a row by binary search with nothing to keep in step. The view reads fields with fixed names, type-checked when made. The wgpu renderer takes a native `RowBatch` (0.5 ms for 10,000, against 5.3 ms as a `RenderBatch`). A scene file leaves a table's rows out with a warning: rows are state of play, saved by the game through `to_dict()` and `restore()`.
- **Tags:** columnar, architecture, native

## Too large is its own status, not corruption (#611)
- **Context:** a save over the limit is refused; what becomes of the file?
- **Alternatives:** treat it as corrupt, which quarantines it and promotes the backup.
- **Chose:** `TOO_LARGE`, untouched. The file may be a good save read by a build with a lower limit.
- **Tags:** persistence

## Tuples are saved as lists, sets as tagged sets (#611)
- **Alternatives:** tag tuples too, so they come back as tuples.
- **Chose:** lists. That is what a tuple has always been read back as, and tagging would change it for existing saves. Sets could not be saved at all, so a tag breaks nothing.
- **Tags:** persistence, api

## A flush is a round number, not a flag (#611)
- **Alternatives:** a counter of active flushes.
- **Chose:** each flush starts a round and each value remembers the last round it was attempted in. That also says when a flush that failed is over, which a counter does not.
- **Tags:** persistence, concurrency

## Steam's library is never unloaded (#612)
- **Context:** shutting down closed the library, and opening Steam again could crash.
- **Alternatives:** keep unloading it; refuse to open Steam twice in a process.
- **Chose:** leave it loaded. Its threads outlive `SteamAPI_Shutdown`, and the memory goes with the process.
- **Tags:** native, steam

## An infinite weight is a wall, a NaN or a negative one is an error (#612)
- **Alternatives:** require every weight to be finite.
- **Chose:** allow infinity. The sweep ends on it and it has one clear meaning; the other two have none.
- **Tags:** native, ai

## A version mismatch is reported, not refused (#612)
- **Context:** an extension built before a pull still loads.
- **Alternatives:** stop at startup.
- **Chose:** say so in `describe()`. Most version bumps change nothing in the extension, and stopping would break every checkout on each bump.
- **Tags:** native

## `GraphicsDevice.run()` replaces by default (#613)
- **Context:** every fullscreen pass in the engine and the demos writes the whole picture, and all but one relied on the blending default.
- **Alternatives:** pass `blend="replace"` in each and leave the default.
- **Chose:** the default. Forgetting it then costs nothing, where forgetting `replace` smears frames and only shows with translucent pixels.
- **Tags:** rendering, api

## Bloom's knee starts at the threshold (#613)
- **Alternatives:** a knee centred on it, as the old code meant to have.
- **Chose:** at it, so that `threshold` still means that nothing below glows.
- **Tags:** rendering, vfx

## Without an `AmbientLight` the light is the component's default (#613)
- **Alternatives:** keep the last one; full brightness.
- **Chose:** the default, which is what a scene that never had one gets.
- **Tags:** rendering, lighting

## A failing exit is logged, not raised (#614)
- **Context:** `on_exit()` raising left subscriptions, coroutines and the DI scope alive.
- **Alternatives:** run everything and raise at the end.
- **Chose:** log, as `on_teardown` callbacks already are. The scene is over either way, and raising would stop the next one from starting.
- **Tags:** scene, error-handling

## A malformed scene file leaves the world; an unbuildable component is skipped (#614)
- **Alternatives:** refuse the whole file for one component.
- **Chose:** skip it with a warning that names it, so an older save still opens.
- **Tags:** scene, serialization

## Shared handlers instead of a parent logger (#614)
- **Context:** the issue proposes a parent logger.
- **Alternatives:** a `pyguara` parent that owns the handlers.
- **Chose:** one set of handlers that take a record once. Engine loggers named `Application` or `Bootstrap`, and those of a game, have no common parent short of the root logger, which belongs to the program.
- **Tags:** logging

## Copy an index only when it changes under a reader (#614)
- **Alternatives:** copy the ids for every query; keep a query's changes until it ends.
- **Chose:** counting readers. A query that changes nothing copies nothing, and a change is visible at once everywhere else.
- **Tags:** ecs, performance

## A skipped entity rather than a stale one (#614)
- **Context:** an entity may lose the component between the start of a query and its turn.
- **Alternatives:** return it, as before; `get_components()` raised `KeyError`.
- **Chose:** skip it. Who asks for a type can rely on it.
- **Tags:** ecs

## Axes are a binding device of their own (#615)
- **Context:** `GamepadButton.A` and `GamepadAxis.LEFT_STICK_X` are both 0, and bindings are keyed by device and number.
- **Alternatives:** offset axis codes; keep enum members as keys, which changes every export.
- **Chose:** `InputDevice.GAMEPAD_AXIS`, filled in from the enum. A bare number for an analog action raises instead of guessing.
- **Tags:** input, api

## No time budget for queued events while recording or replaying (#615)
- **Alternatives:** record how many events each frame handled.
- **Chose:** drain the queue. The count would have to be enforced against a queue that differs, and a long frame while recording is harmless.
- **Tags:** replay, determinism

## The checksum is the game's (#615)
- **Alternatives:** sum up every component automatically.
- **Chose:** a callable, with `world_checksum` for transforms. Components hold native handles and caches that differ between equal worlds.
- **Tags:** replay

## A release goes to the context of its press (#615)
- **Alternatives:** release everything on a context change, which would end a held run for each time a menu flickers open.
- **Chose:** remember what each input drives until it comes up.
- **Tags:** input

## `Phase` moves to where scenes run things (#616)
- **Context:** physics ran at 900 and `Phase.PHYSICS` said 500, which is where every guide tells a game to register its systems.
- **Alternatives:** move physics to 500. Every game registered at 500 or above would then run after it.
- **Chose:** new values for `Phase`, and the scene's constants derived from them.
- **Tags:** scene, physics

## `Color` is frozen (#616)
- **Alternatives:** copy on write in the tweener only, which leaves `Color.WHITE.a = 0` possible anywhere else.
- **Chose:** a frozen dataclass like `Vector2`. Building one is no slower.
- **Tags:** common, animation

## One-way and layers are asked of `overlap_box` (#616)
- **Alternatives:** a query of its own for movers; filtering in Python from `overlap_box_all`.
- **Chose:** two optional keywords. Without them the query answers as before, and the native sweep and the Python loop ask the same question.
- **Tags:** physics

## A character's box never turns (#616)
- **Context:** `collider_bounds()` ignored rotation for everyone.
- **Chose:** two functions. A solid is as wide as it is turned; a character that leans still fits its door.
- **Tags:** physics

## A gear is the engine's own constraint (#616)
- **Context:** Rapier has no gear joint.
- **Alternatives:** refuse `GEAR`, or go on locking the rotation.
- **Chose:** an impulse on both spins before each substep, with the angle still off taken out over the next ones.
- **Tags:** physics

## Joints and triggers have the physics system bring bodies up to date (#616)
- **Alternatives:** run them after physics, which leaves the first step unconstrained; create bodies one at a time.
- **Chose:** they call `sync_kinematic_transforms()`, and only in a tick that needs it.
- **Tags:** physics, scene

## Where a GPU error is raised (#617)
- **Context:** wgpu reports most errors to a callback, not to the call that caused them.
- **Alternatives:** log them and draw on; an error scope around every call; note them and raise at the next check.
- **Chose:** note and raise, checked at each call that creates something and at the end of the frame. Logging would hide a broken frame, and a scope per call costs on the hot path.
- **Tags:** graphics, native, errors

## A viewport past the target's edge (#617)
- **Context:** the issue asks for `set_viewport` to be clamped.
- **Alternatives:** clamp the viewport's size; clamp only the scissor.
- **Chose:** only the scissor. The GPU accepts a viewport that hangs over the edge, and shrinking it would squash the picture instead of cutting it. One larger than the GPU takes is a `ValueError`.
- **Tags:** graphics, native

## Caches keyed by the object, not by a strong reference (#617)
- **Context:** effects and materials held their shader forever; images used a weak reference with a race.
- **Alternatives:** an LRU for each; one weakly keyed cache for all three.
- **Chose:** one `OwnedCache`. A size limit would recompile shaders still in use; the owner's lifetime is the right limit.
- **Tags:** graphics, memory

## A window that cannot be drawn to (#617)
- **Context:** the log promised a slow copy that does not exist.
- **Alternatives:** implement the copy; refuse to start; say what happens.
- **Chose:** say it, as an error. The offscreen frame is still useful to captures and tests, and `gpu.has_surface` tells a game.
- **Tags:** graphics, window

## The command layout is announced, not put in the handshake (#618)
- **Context:** `CommandSchema` had no fingerprint, and a mismatch reads as nonsense commands.
- **Alternatives:** add it to `Versions`, which every game builds by hand; prefix every command message, 60 a second.
- **Chose:** one reliable message from the host when a player is added, sent again until it is accepted.
- **Tags:** net, prediction

## Ticks stay 32 bits on the wire (#618)
- **Alternatives:** 64 bits, four more bytes on every message; raise at the end.
- **Chose:** send the lower 32 bits and take the tick nearest to the newest one known.
- **Tags:** net

## Name lookup is a transport that is not connected yet (#618)
- **Alternatives:** make every caller wait on a future; keep the lookup on the caller's thread and document it.
- **Chose:** a small `Transport` that opens the real one when the name is known, so sessions need no new state.
- **Tags:** net, api

## The inbox is shared evenly (#618)
- **Alternatives:** a fixed amount per peer, which has no total; one total with eviction, which loses reliable messages.
- **Chose:** the same 32 MiB, divided by how many may connect. A peer at its share waits in its own connection.
- **Tags:** net, security

## An approval mode binds agents, through the risk of the verb (#619)
- **Context:** `ask` and `plan` queued or described edits, but an agent could still save, run, rewind and approve its own queue.
- **Alternatives:** a rule in each handler; queueing every call; refusing by operation rather than by verb.
- **Chose:** one check in `OperationRegistry.invoke`, by the declared risk of the verb. Running and writing have no diff to queue, so they are refused.
- **Tags:** studio, security

## Only a person approves, and anyone may reject (#619)
- **Context:** the `approvals` operation is on the same wire as the edits it guards.
- **Alternatives:** remove it from the agent's surface; a second credential.
- **Chose:** refuse `approve` to every actor but a person, in every mode. Rejecting is how an agent withdraws.
- **Tags:** studio, security

## Panels are given the session to use, not a session (#619)
- **Context:** panels built on the first scene kept editing it after a switch.
- **Alternatives:** rebuild the panels on every switch, losing their state; notify each one.
- **Chose:** a provider called when it is needed, as the hierarchy and viewport already had.
- **Tags:** studio, architecture

## A save is not written over a file that could not be read whole (#619)
- **Context:** opening a scene with an unregistered component dropped it, and saving then deleted it.
- **Alternatives:** carry the unknown data through; warn only.
- **Chose:** refuse under that name and allow another. Carrying it needs the save format to hold unknown data, which is a larger change.
- **Tags:** studio, persistence

## The servers fall back to no graphics, and say so (#619)
- **Context:** the engine stops with no GPU rather than changing renderer. A server on a build machine draws nothing until asked for a capture.
- **Alternatives:** fail to start; the pygame renderer.
- **Chose:** the headless container, a line on stderr, and an error from `capture_frame`.
- **Tags:** studio, cli

## Steam's scripts refuse a quote instead of escaping it (#619)
- **Context:** the VDF read by `steamcmd` has no agreed escape. Valve's examples end a path with a bare backslash before the closing quote.
- **Alternatives:** C-style escapes, which double every Windows path's backslashes.
- **Chose:** refuse a quote or a line break, and write backslashes as they are.
- **Tags:** cli, dist

## Extrusion is on, at one pixel (#619)
- **Context:** a scaled or turned sprite showed seams from the transparent padding.
- **Alternatives:** off by default; as wide as the padding.
- **Chose:** one pixel, which is what bilinear filtering reads, bounded by the padding. Existing atlases rebuild once.
- **Tags:** cli, graphics

## Two halves and two queues, not a shorter lock (#620)
- **Context:** the callback took the lock the game and the decoders held while growing buffers of several megabytes.
- **Alternatives:** `try_lock` with a silent block on failure; a double buffer of the whole state.
- **Chose:** the callback owns the voices. Requests go through one ring, retired buffers through another, both from the `rtrb` crate.
- **Tags:** audio, rust, real-time

## The game's half bounds the engine's (#620)
- **Context:** a fixed voice list and a full ring both need an answer for when they run out.
- **Alternatives:** drop requests; grow on the audio thread; wait.
- **Chose:** a voice counts until its buffer comes back, so neither the list nor the return ring can overflow. A request the ring has no room for waits on the game's side, where only the last position of each sound is kept.
- **Tags:** audio, rust

## The defaults of `AudioConfig` stay (#620)
- **Context:** the volumes were never read. Applying them makes every game that relied on that quieter.
- **Alternatives:** change the defaults to 1.0.
- **Chose:** apply what the file, the documentation and Studio have always shown.
- **Tags:** audio, config

## Pausing goes by bus (#620)
- **Context:** effects and dialogue shared one group, so pausing effects silenced speech, and separating them left no way to hold both.
- **Alternatives:** a `pause_voice` beside the others.
- **Chose:** `pause_bus`, with the hierarchy volumes already have. The four existing calls are shorthands.
- **Tags:** audio, api

## A culled loop is retried and a culled one-shot is not (#620)
- **Context:** a source that could not start was tried every frame, so a gunshot could be heard seconds late.
- **Alternatives:** drop both; keep both as silent voices.
- **Chose:** a loop is a place and should be heard on the way in. A one-shot is a moment, and it has passed.
- **Tags:** audio, ecs

## `extension-module` is a default feature of the crate (#620)
- **Context:** `cargo test` has to link a Python, and that feature prevents it.
- **Alternatives:** move the mixer's engine to a crate of its own; test it only from Python.
- **Chose:** a feature that `make test-rust` turns off. A bare `cargo build` still makes a loadable library.
- **Tags:** rust, build

## A shared file name names neither file (#621)
- **Context:** two folders holding `hero.png` left `load("hero.png")` with whichever was indexed last.
- **Alternatives:** keep the last, or the first, with a warning.
- **Chose:** refuse the name and list the files, as was already done for bare stems.
- **Tags:** resources

## Relative keys use forward slashes on Windows too (#621)
- **Context:** a cache key is what a saved scene names its textures by.
- **Alternatives:** the platform's separators; absolute keys.
- **Chose:** forward slashes, so a scene saved on one system loads on another. Absolute paths keep the platform's form, since they do not travel.
- **Tags:** resources, persistence

## Cached prefab data is read-only (#621)
- **Context:** `PrefabCache` handed out one mutable object, and keeping what `extends` comes to needs data that cannot change under it.
- **Alternatives:** a copy per load, which would also have to be flattened again at every spawn; a revision counter on every resolver.
- **Chose:** dictionaries and lists that refuse changes and deep-copy to plain ones. Data a game builds in memory stays mutable, and is worked out each time.
- **Tags:** prefabs, performance

## The registry copies what a component keeps (#621)
- **Context:** the factory deep-copied all the data at every level of inheritance so that no two entities shared a list.
- **Alternatives:** one deep copy per spawn.
- **Chose:** `ComponentRegistry.create` never lets a component hold its input. That also covers callers other than the factory.
- **Tags:** prefabs, performance

## A modal is an overlay with something to focus (#622)
- **Context:** the pointer and the keyboard needed one meaning of "a modal is open", and a saved-game notice may sit on the same layer.
- **Alternatives:** an explicit `modal` flag; anything visible on the layer.
- **Chose:** the rule the Tab ring already used, so the keyboard and the pointer cannot disagree and no game has to set a flag.
- **Tags:** ui, input

## A container ignores its children's anchor (#622)
- **Context:** constraints on a box's child were skipped, or applied twice when it had children of its own.
- **Alternatives:** let `anchor` choose the side across the stack.
- **Chose:** ignore it. The default anchor cannot be told from one that was set, so every centred child with a `min_size` would have jumped to the left.
- **Tags:** ui, layout

## The keyboard reaches a focused HUD field (#622)
- **Context:** the arrows skip the HUD, since they belong to the game.
- **Alternatives:** gate typing on the Tab ring as well.
- **Chose:** gate it on modals only, or a chat line on the HUD could be clicked and not typed into.
- **Tags:** ui, input

## A cooldown outlasts `reset()` (#623)
- **Context:** the tree resets its root after every finished run, and a cooldown exists to span runs.
- **Alternatives:** stop resetting on completion (breaks `WaitNode` and memory composites); key cooldowns by time (needs a clock the context does not have).
- **Chose:** `reset()` leaves it, and the explicit `BehaviorTree.reset()` clears it by walking the tree.
- **Tags:** ai

## Scale the heuristics to 1.414 rather than the step to √2 (#623)
- **Context:** heuristic and step cost disagreed in the fourth digit.
- **Alternatives:** make the step √2, which changes every recorded flow-field cost and the Rust sweep.
- **Chose:** one constant, `DIAGONAL_COST`, that both use.
- **Tags:** ai, pathfinding

## Equal routes in a flow field are decided by the steepest step (#623)
- **Context:** counting the step makes many routes tie, and float order would decide.
- **Alternatives:** first neighbour wins, which turns open-ground diagonals into straight runs and changed every scenario.
- **Chose:** ties within 1e-9 go to the cheapest neighbour, so only cells that were wrong changed.
- **Tags:** ai, native

## Wander state lives on `SteeringAgent` (#623)
- **Context:** the system kept it by entity id and leaked it.
- **Alternatives:** prune the dictionary every tick.
- **Chose:** a component field, which goes with the entity and is saved with the scene.
- **Tags:** ai, ecs

## `Tilemap.collision_rects` stays in cell coordinates (#623)
- **Context:** the body now includes a layer's offset.
- **Alternatives:** add it there too; the rectangles are whole pixels and an offset need not be.
- **Chose:** documented the difference, and only `tile_colliders` adds it.
- **Tags:** tilemap, physics

## Environment overrides are remembered, not re-derived (#624)
- **Context:** `save()` must not write what an environment variable set.
- **Alternatives:** Keep a second, clean copy of the configuration; or refuse to save while an override is active.
- **Chose:** Remember the value underneath each override and write that, until `update_setting()` sets the same field. An options menu keeps working and the file only ever holds what somebody chose.
- **Tags:** config

## Separation looks at walls once per actor (#624)
- **Context:** Pushing actors apart could push them into walls.
- **Alternatives:** Sweep every push; or leave walls to the next movement step.
- **Chose:** Push as before, then check each actor that moved, and sweep only those that ended inside something. In the open the result is the same to the bit, at about half the cost of checking every push.
- **Tags:** kits, physics

## WFC changes what a seed produces (#624)
- **Context:** Propagating only from decided cells leads into contradictions, and reading-order ties give grids a visible direction.
- **Alternatives:** Keep the old order behind a flag.
- **Chose:** One algorithm, and a breaking change stated in the changelog. A flag would keep a known-worse path alive in an alpha.
- **Tags:** kits, procgen

## A module is judged from its source before it runs (#624)
- **Context:** Re-importing a module to find out that it cannot be reloaded has already registered its components.
- **Alternatives:** Import a copy under another name, which runs it just the same.
- **Chose:** Read the classes from the syntax tree and refuse what is certainly not a system. A class whose base cannot be traced is let through, and the check after the import still applies.
- **Tags:** dev

## How a component knows it is attached to nothing (#625)
- **Context:** A dataclass's generated `__init__` does not call the base's, so the `entity` slot was unset and each component set it by hand.
- **Alternatives:** `__new__` on the base, which costs about 190 ns per component; `__getattr__`, which slows every attribute read; keeping the hand-written calls.
- **Chose:** A private slot read through a property. Creation gets faster, and only reading `entity`, which systems rarely do, gets slower.
- **Tags:** ecs, performance

## Strict and lenient reading in one codec (#625)
- **Context:** Configuration and Studio refuse a string where a number belongs. Prefabs take such a value as written, as assigning it in code would.
- **Alternatives:** Make prefabs strict too, which refuses files that load today; keep separate implementations.
- **Chose:** One `ValueCodec` with a `strict` setting. Either way, an engine type, an enum or a nested dataclass that cannot be made raises.
- **Tags:** serialization, prefabs, config

## A registry for each application (#625)
- **Context:** Converters that load textures were registered on the process-wide registry, so the last application built served them all.
- **Alternatives:** A registry with nothing shared, which would lose what `register_component` registers; copying the shared one, which would miss a component imported later.
- **Chose:** A child that asks its parent for what it does not have.
- **Tags:** prefabs, application

## `random`, `spatial` and `animation` stay where they are (#625)
- **Context:** The issue asks to consider merging small packages with the modules in `common` they build on.
- **Alternatives:** Move the modules, and keep the old paths as aliases.
- **Chose:** Leave them. `pyguara.random` and `pyguara.spatial` already re-export the types from `common`, which others there need without importing a service, so a move would break imports and gain nothing.
- **Tags:** packaging, api

## Where a frame's uniforms and geometry live (#626)
- **Context:** Each pass, material and mesh made its own buffer and bind group every frame.
- **Alternatives:** A pool of buffers by size, which still writes each one; a ring over several frames, which needs fences.
- **Chose:** One buffer for each kind, written once before the frame is submitted, with dynamic offsets for uniforms. wgpu orders the write before the draws, so one copy is enough.
- **Tags:** rendering, performance

## Glyphs or whole strings in the atlas (#626)
- **Context:** A texture for each string made changing text slow and every label a draw of its own.
- **Alternatives:** Pack whole strings, which keeps every pixel but packs again whenever a number changes.
- **Chose:** Glyphs. Two that overlap both show on the shared pixel, where the string kept the stronger.
- **Tags:** rendering, text

## Shapes join any draw (#626)
- **Context:** Shapes sampled a white pixel, so a panel and its label alternated textures.
- **Alternatives:** A white pixel in the atlas, which helps text but not sprites.
- **Chose:** Shapes sample nothing, so they fit a run of any texture. With a material they still have to match, since a material may read the texture.
- **Tags:** rendering, batching

## The order of textures at equal depth (#626)
- **Context:** Grouping by texture needs an order among textures.
- **Alternatives:** `id(texture)`, as the issue says, which changes from run to run and with it the picture where sprites overlap.
- **Chose:** The order each texture was first submitted that frame.
- **Tags:** rendering, determinism

## What a removal does to a table's arrays (#627)
- **Context:** Each removal made every array anew, sized to the rows left, and the next spawn made them again.
- **Alternatives:** Move rows down within the same array, which changes the values in an array read before under whoever still holds it.
- **Chose:** Two sets of arrays in turn. An array read before keeps its values until the removal after next, at the price of twice the memory.
- **Tags:** columnar, performance

## How drag follows the frame rate (#627)
- **Context:** Both pools multiplied the velocity once a step, so effects flew further on a slower display.
- **Alternatives:** Raise the share to the length of the step, which still leaves gravity and distance to differ; run the pools at a fixed rate, which stutters.
- **Chose:** The closed form of the 60 Hz steps. Any split of the time gives the same place, and 60 Hz gives what it gave.
- **Tags:** vfx, determinism

## Where text sizes are remembered (#627)
- **Context:** Every widget measured its text each frame.
- **Alternatives:** A cache in each widget, five of them, each to be invalidated on a font or language change.
- **Chose:** The renderer remembers sizes, and forgets them with its fonts.
- **Tags:** ui, performance

## What a delta is a delta of (#628)
- **Context:** The audit asks for baseline deltas. ADR 0007 kept snapshots whole because a lost one then costs nothing.
- **Alternatives:** Differences of fields against the last acknowledged snapshot; a dirty flag set by whoever writes; whole records, left out once acknowledged.
- **Chose:** Whole records, left out once acknowledged. It keeps the property the ADR wanted, needs no per-client copy of old state, and no system has to report what it moved.
- **Tags:** net, protocol, adr-0007

## What a client sees of an entity out of its reach (#628)
- **Context:** With an area of interest, an entity can leave it and still exist.
- **Alternatives:** Leave it where it was last seen; hide it; despawn it.
- **Chose:** Despawn, and spawn again on return, with a margin so one on the edge does not flicker. The client's world then holds only what is true, and existing spawn code handles it.
- **Tags:** net, interest

## One ring for a track, not one for each layer (#628)
- **Context:** Layers of a piece must stay in step to the sample, even when decoding falls behind.
- **Alternatives:** A ring and a thread for each layer, with the engine lining them up; one ring of frames that hold every layer.
- **Chose:** One ring. When it runs dry every layer goes silent together, and nothing has to be lined up again.
- **Tags:** audio, streaming

## How the network thread waits (#628)
- **Context:** A socket timeout is rounded up to the kernel's timer, which halved the tick rate on one Linux kernel.
- **Alternatives:** Keep waking every 2 ms; a shorter timeout and a spin; `poll` with a precise timeout.
- **Chose:** `poll` through `rustix`, already in the dependency tree, on Unix. Windows kept the socket timeout until #632.
- **Tags:** net, rust

## Large files are split by concern, and only the ones the audit named (#629)
- **Context:** the 0.9 assessment had listed splitting `gpu.rs`, `bootstrap.py` and `application.py` for length as not worth doing.
- **Alternatives:** leave them; split by size; split what has its own state or its own reason to change.
- **Chose:** the last. Issue 609 asks for it, which supersedes the assessment, and both documents say so. What stays in `Application` is the order of a frame.
- **Tags:** architecture

## The atlas is a resource, and a recorded event is input's (#629)
- **Context:** `resources` and `graphics` imported each other, as did `input` and `replay`, and `physics` and `graphics`.
- **Alternatives:** import inside functions; leave re-exporting modules at the old paths; move each thing to the package it belongs to.
- **Chose:** move them. An import inside a function hides a cycle and does not remove it, and a second path to a class would be one more thing to keep. The `pyguara.graphics` names still work.
- **Tags:** architecture, breaking

## mypy's `type-abstract` is off (#629)
- **Context:** `container.get(IRenderer)` passes a Protocol where a `type[T]` is wanted, which the container is for. Thirty-three lines carried an ignore for it.
- **Alternatives:** keep the ignores; a typed helper beside `get()`.
- **Chose:** turn the check off in `pyproject.toml`. The mistake it guards against, instantiating a Protocol, still raises at once.
- **Tags:** typing, di

## Fixing the macOS tests on a branch of its own, on top of the stack (#630)
- **Context:** the tests that fail on macOS are in branches whose PRs are open.
- **Alternatives:** push to each of those branches; a branch on top.
- **Chose:** a branch on top. A branch is frozen once its PR is open, and changing #619 would mean merging it upwards through ten more.
- **Tags:** branching, ci

## The crossfade test renders the fade, and the engine is unchanged (#631)
- **Alternatives:** cutting short a track that has started when another replaces it.
- **Chose:** render in the test. A crossfade is meant to keep the old track until it has faded.
- **Tags:** audio, tests

## The network thread waits with `poll` on every platform (#632)
- **Alternatives:** setting the socket timeout once, as before; an event object with a high-resolution timer on Windows.
- **Chose:** `poll`, then a read that does not block. A fixed timeout still crashed, and this leaves one code path for all three platforms.
- **Tags:** net, rust

## The isometric grid is arithmetic only, with no renderer or tilemap changes (#582)
- **Alternatives:** an isometric mode in `pyguara/tilemap/`, or a renderer of its own.
- **Chose:** a pure module. How columns are drawn differs between games, while the projection, picking and occlusion do not.
- **Tags:** graphics, api

## The isometric grid asks a callable for heights (#582)
- **Alternatives:** the grid holding its own height map.
- **Chose:** `height_of(cell)`, returning `None` where there is no ground, so a game keeps its map in whatever form it has. The caller also passes `max_height`, which bounds the search.
- **Tags:** graphics, api

## Many particles from one call, as plain values (#591)
- **Alternatives:** an emitter component that describes an effect in data.
- **Chose:** `spawn` with a list of `Particle`. How an effect is laid out differs between games; moving and drawing it does not.
- **Tags:** particles, scripting, resources

## `finish` stops at a false condition (#591)
- **Alternatives:** passing it, or running until an iteration limit.
- **Chose:** stopping and returning `False`. What the condition waits for may never happen by itself, and passing it could break what follows.
- **Tags:** particles, scripting, resources

## Unread fields are mistakes (#591)
- **Alternatives:** a list of allowed fields, or a schema.
- **Chose:** tracking what was read. The reader is the only description of the format, so the two cannot disagree.
- **Tags:** particles, scripting, resources

## Drag and damping are one number in the pool (#591)
- **Alternatives:** two columns, each applied every tick.
- **Chose:** turning drag into a share for each sixtieth of a second when a particle starts, and multiplying the two. The motion that is exact at any frame rate then covers both, and a tick takes no extra power.
- **Tags:** particles, scripting, resources

## A fixed step counts as passed when a sequence is skipped (#591)
- **Alternatives:** stopping there, as at a false condition, or advancing the manager's count of steps.
- **Chose:** the wait ends when it is told of the very long time `finish` gives. A step always comes, unlike a condition, and advancing the count would have woken other sequences.
- **Tags:** particles, scripting, resources

## A demo's original design stays, below what was built (#634)
- **Context:** five `DESIGN.md` files described games that were built differently, so a reader could not tell plan from fact.
- **Alternatives:** rewrite each file as a description of the game; delete the design; keep it under a heading of its own.
- **Chose:** an "As built" section first, then the untouched text under "The original design". The page is true from its first line and nothing the design says is lost.
- **Tags:** docs, examples

## Measurements of the retired ModernGL backend leave the performance page (#634)
- **Context:** four sections measured code that no longer exists, in a page whose use is to answer "can the engine do N of this".
- **Alternatives:** keep them with a note each; move them to a page of their own; drop them and name the tag that has them.
- **Chose:** drop them and name `v0.9.0-alpha`. A figure for code that is gone can only be misread.
- **Tags:** docs, performance

## The tutorials' code is what `zero_to_hero.md` quotes, and a test holds it (#634)
- **Context:** the page and the example files had drifted apart, and nothing noticed.
- **Alternatives:** keep the page's own snippets; include files with a mkdocs plugin; quote the files and compare in a test.
- **Chose:** quote and compare. The page stays readable on GitHub and needs no plugin.
- **Tags:** docs, testing

## `TextLoader` keeps claiming the GLSL extensions beside `.wgsl` (#635)
- **Context:** the engine reads only WGSL, and the loader claimed only GLSL's extensions.
- **Alternatives:** replace them with `.wgsl`; claim both.
- **Chose:** both. A game may load a `.frag` as text for its own use, and dropping it would break that for no gain.
- **Tags:** resources, api

## A snapshot carries a count of spawns and despawns (#638)
- **Context:** a client could apply a snapshot from before or after the entities it knows, and so read the wrong records (#636).
- **Alternatives:** a generation number on each entity.
- **Chose:** the count. Two bytes a message instead of one or more for every record, and it also covers an entity whose ownership changed.
- **Tags:** net

## An entity is left out of snapshots until they reach its spawn's tick (#638)
- **Alternatives:** stamping snapshots with the later tick.
- **Chose:** leaving it out. The client's clock follows the snapshots, and a tick that has not been simulated would make it run ahead.
- **Tags:** net

## Glyph pages are freed one by one, and all together only when far too many are in use (#639)
- **Context:** past 8 pages of glyphs the atlas freed every page each frame, and drew all the text again (#637).
- **Chose:** freeing all of them only when more than twice as many are in use as are kept: many nearly empty pages, each held by one glyph. The limit then grows with what a frame needs, so a frame that really uses that many settles.
- **Tags:** graphics, text

## A nested section is checked by the outer one (#639)
- **Alternatives:** requiring a `with` or a `check()` call.
- **Chose:** the outer section checks it, and asking for the same section twice returns the same object, so reading it a field at a time still works.
- **Tags:** config, persistence

## A level set on music that has ended is ignored (#639)
- **Alternatives:** the `IndexError` it was.
- **Chose:** ignoring it. A game that follows the action with its layers cannot know the frame a track ends on.
- **Tags:** audio

## A turned region's `rect` is the area on the page (#640)
- **Context:** rotated atlas packing (#583).
- **Alternatives:** `rect` in the image's own orientation.
- **Chose:** the page's, with `size` for the image. `rect` is what a renderer cuts out; the other way round every user of it would have to know about turning.
- **Tags:** graphics, atlas

## The turn is undone where the command is built (#640)
- **Alternatives:** in each renderer.
- **Chose:** the render system and the table code. Both renderers already draw any turn and scale, and batching is unchanged.
- **Tags:** graphics, atlas

## Only the skyline packer rotates (#640)
- **Chose:** refusing `--packer shelf --rotate`. Shelves are there for plain rows.
- **Tags:** cli, atlas

## The asset check compares with what a run read (#641)
- **Context:** the build gaps of #583.
- **Alternatives:** scanning the source for paths.
- **Chose:** a list that grows with each recorded run. Paths are mostly built at run time, so a scan would miss some and invent others.
- **Tags:** cli, build

## `pyguara run` gives its options through the environment, which wins over `configure` (#641)
- **Alternatives:** arguments the game has to read; writing the settings to its file.
- **Chose:** the environment: no code in the game, and nothing saved. It had to win over the `configure` hook, as it did over the file.
- **Tags:** cli, config

## A folder inside the project keeps its place in the bundle (#641)
- **Alternatives:** its own name at the root of the bundle, as before.
- **Chose:** its place, so a path built from `Path(__file__)` is the same in both. Breaking for a game that already looks for `levels` when frozen; it can pass `--add-data`.
- **Tags:** cli, build

## `build_info()` is None from source (#641)
- **Alternatives:** a record with made-up values.
- **Chose:** None, so that a game cannot show a version nobody built.
- **Tags:** cli, build

## The application closes the splash (#641)
- **Alternatives:** each game closes it.
- **Chose:** the application, after the first frame, and the crash reporter before its dialog, which the splash would cover.
- **Tags:** application, build

## The seam capture starts later, and the check ignores nothing (#642)
- **Context:** one silent buffer 53 frames into the tone, twice on Windows CI (#548). Start-up as the cause is inferred, not reproduced.
- **Alternatives:** have `read_capture` skip a silent buffer near the start.
- **Chose:** play the tone only once the device has written four buffers. Skipping would hide a real gap there.
- **Tags:** audio, testing

## A narrowed query checks its filters again only once something has changed (#643)
- **Context:** `without` and `any_of` were resolved when a query began and not held after that.
- **Alternatives:** checking every entity as it is reached.
- **Chose:** a count of component changes, compared per entity. Checking always made a filtered query about a quarter slower for a case most loops never meet.
- **Tags:** ecs, performance

## A spent one-shot is marked on its own record (#643)
- **Context:** a dispatch inside a pass could spend a one-shot that the outer pass still had on its list.
- **Alternatives:** skipping one that is missing from the listeners.
- **Chose:** the mark. One that a handler unsubscribed during the pass still runs in it, as any other handler does.
- **Tags:** events

## Only the first entity to be disabled counts as a change to a query under way (#644)
- **Context:** an entity disabled inside a loop was skipped only if another was disabled when the loop began.
- **Alternatives:** counting each one; filtering every query against the disabled set.
- **Chose:** the first. A query that begins with something disabled already looks at the set as it goes, so a pool that releases inside a loop pays nothing new. Filtering always would slow every query of a game that disables nothing.
- **Tags:** ecs, performance
