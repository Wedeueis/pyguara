# The native extension

`AGENTS.md` keeps the rules; this has the reasons and the detail.

Four subsystems and one shared primitive are Rust with a Python reference kept
as test code in `tests/reference/`:

| | gain over Python | |
| --- | ---: | --- |
| `FlowFieldService` | **26-32x** | 96x96 recompute, 52 ms -> 1.6 ms |
| `ParticleSystem` | 15-20x | whole frame, update plus render pack |
| `Sparks` | 13-24x | whole frame, via `ShapeBatch` |
| `FlockingSystem` | 8-19x | whole tick, 1000 agents 16 ms -> 1.9 ms |
| `SpatialHash` | 17x | the index; **1.3-4.3x** for its consumers |

**Read the `SpatialHash` row carefully** -- it is the one entry that is a
primitive rather than a subsystem, and the two numbers mean different
things. The index itself goes 7.5 ms to 0.44 ms at 1000 keys. What its
consumers feel is much less, because in each of them the broad-phase was
only ever a fraction of the tick: 1.87x for `TopDownSystem`'s actor
separation at 1000 clumped actors and 1.32x for `ProjectileSystem`. `docs/guides/performance.md`
has the whole table and ADR 0004 Decision 7 has why a primitive is priced
differently.

Writing to the index and querying it by turns is cheap: a written slot goes on a
short pending list and is checked directly, and the grid is rebuilt only once about
`sqrt(2n)` slots are pending. `docs/guides/performance.md` has the table.

A key whose `__hash__` or `__eq__` calls back into the same index raises
`RuntimeError: Already borrowed`, because the index holds an
exclusive borrow of itself for the length of a call. No engine key does
that; they are entity ids. Iterating a query's result while removing keys
is safe, because a query returns a list.

**The wheel ships it**, so nobody who installs PyGuara runs `cargo`. maturin is
the build backend, so a *source* build -- `uv sync`, `uv build`, the sdist, a
platform outside the wheel matrix -- needs a Rust toolchain.
`docs/adr/0006-shipping-the-native-extension.md` has why.

**`FlowFieldService`** (ADR 0011, Decision 3). What it must compute is held three
ways:

- `tests/golden/flow_field.json`: the cost and direction of every cell
  in ten scenarios, as float hex, recorded while the Python and Rust
  stores still agreed. `tests/test_flow_field_golden.py` compares exactly.
- `tests/reference/flow_field.py`: the Python version, as test code on the
  generic `dijkstra_map` and `flow_field`
  functions, which the engine still ships for graphs that are not grids.
  `tests/test_flow_field_reference.py` compares it cell for cell.
- Sabotage: `DIAGONAL` set to `SQRT_2` in `rust/src/flowfield.rs` fails
  30 tests, 9 of them golden.

**`Sparks`** is held the same three ways, with one difference: the pool is f32
where the Python one is f64, so nothing about it is bit-exact.

- `tests/golden/sparks.json`: every slot, every unbatched primitive and
  every batched row after seven scenarios, recorded from the Rust pool
  where the Python pool agreed to the parity tolerance. Compared to
  0.001, not exactly, because a burst's velocity passes through
  `math.cos` and a row's angle through the platform's `atan2`.
- `tests/reference/sparks.py`: the Python pool, which
  `tests/test_sparks_reference.py` compares with the old tolerances.
  The benchmark tools use it as their Python side.
- Sabotage: gravity applied before drag in `rust/src/sparks.rs` fails 7
  golden tests and 3 reference tests.

Both effect pools move by `rust/src/drag.rs`, which lands a step of any length
where steps of a sixtieth of a second would. The recordings and the references
step by a sixtieth; `tests/test_effect_pools.py` holds the other rates to them.

**`ParticleSystem`** is the same shape as `Sparks`:
`tests/golden/particles.json` (eight scenarios, compared to 0.001),
`tests/reference/particles.py`, and `tests/test_particles_reference.py`.
Damping applied before acceleration in `rust/src/particles.rs` fails one
golden and one reference test, the ones whose scenario has both. The pool has no
per-particle objects: `_native.slot(index)` reads one slot's columns.

**`FlockingSystem`** and its reference do not agree bit for bit, because a
neighbour sum has no fixed order in Python. The Rust solver *is* reproducible:
it is f64, sweeps in a fixed order and calls no platform
maths function, and it gives the same bits across processes and hash
seeds.

- `tests/golden/flocking.json`: every agent's position and velocity
  after ten scenarios, as float hex, recorded from the Rust solver and
  compared exactly. Recorded where the Python path was within 4e-13 on
  the thirty-tick scenarios and 2e-8 after 240 ticks.
- `tests/reference/flocking.py`: the Python path, which
  `tests/test_flocking_reference.py` compares in three tiers
  (neighbourhoods exactly, one-flockmate arithmetic exactly, real flocks
  to 1e-9). It uses the Python `SpatialHash` by name.
- Sabotage: the alignment force scaled by the cohesion weight fails one
  golden test and two reference tests. Only the "tuned" scenario has
  unequal weights, which is why it is one.

**`SpatialHash`**: membership is exact, so
`tests/golden/spatial.json` records the sorted answer to every query in
six scripts of interleaved writes (1,000 to 4,000 queries each), and
`tests/test_spatial_hash_golden.py` compares exactly.
`tests/reference/spatial.py` is the Python index;
`tests/test_spatial_hash_reference.py` compares against it. Making the rect query inclusive on its right edge in
`rust/src/spatialhash.rs` fails three golden tests and one reference
test. Tests that exist to prove a caller does not depend on result order
use `ReferenceSpatialHash`, because its order changes per process and the
Rust index's does not.

None of the five runs without the extension, and their tests fail rather
than skip without it.

**`Swarm` (ADR 0013) was native from the start,** and is held the same
three ways:

- `tests/golden/swarm.json`: nine scenarios, compared exactly.
- `tests/reference/swarm.py`: a Python swarm that agrees with it bit for
  bit, because it reproduces the grid's bucket hash and visit order.
  The grid's hash constants therefore reach the swarm's last bits:
  changing them means re-recording.
- Sabotage: the alignment force weighted by the cohesion weight fails
  the two-kinds scenario, against both the recording and the reference.
  Reading a flockmate's velocity after it moved, rather than from the
  tick's start, fails 19 tests.
- **Threads.** `Swarm(threads=...)` must give the same bits on any count,
  so the recorded scenarios run on 1, 2, 7 and the shared pool. Each step
  reads only the tick's starting state and writes only its own slot. The
  grid's shared query, `neighbours_shared`, keeps its visited buckets in
  the caller's scratch. Leaving that scratch uncleared between queries
  fails 64 tests.

**`Table` (ADR 0014) keeps its data in NumPy,** and calls Rust for two things,
each held to something other than itself:

- `place_table_rows`: `tests/integration/test_table_scene.py` compares the
  frame with the same picture drawn as `Sprite`s, pixel for pixel, on both
  renderers.
- `NativePoints`, behind `near` and `Points`: `tests/test_near.py` compares it
  with measuring every pair.

Both read the columns through the buffer protocol and keep no reference to them
after the call. `NativePoints` keeps a copy.

**The mixer is in two halves (`mixer.rs`, `mixer/engine.rs`).** The `Engine`
is moved into the audio callback, where nothing may lock, allocate, free or
wait. The game's half reaches it through one queue and takes back the memory
of ended sounds through another. Whatever the audio thread needs is allocated
in `engine::link()`. `rendering_neither_allocates_nor_frees` counts both while
sounds start, duck, fade and end; extend it with a new command. Never put a
type that owns memory in a `Voice` without a way to retire it.

```bash
uv sync                              # maturin is the backend; this builds it
make native                          # rebuild in place after editing Rust
make test-rust                       # the crate's own unit tests
```

A `#[test]` in the crate is for what Python cannot reach, such as code that
runs on another thread. Everything else is tested through the extension that
ships, in `tests/`.

`make native` is `maturin develop --release`, and the `--release` matters:
`maturin develop` alone produces a *debug* build, which is slower than the
Python it replaces. A bare `cargo build --release` still works and is
still found, but it is the second place looked at -- an installed library
wins, so after `uv sync` a plain `cargo build` leaves the new code
silently unused.

**The extension is required.** Bootstrap calls
`pyguara.native.require_extension()` before it builds anything, so a
missing or broken extension stops the game at startup with an error that
lists where it looked, and what each library it found there said.
`pyguara.native.describe()` says where it was loaded from,
`pyguara.native.status()` returns the same as fields, and Studio's
`project_overview` reports it. The extension carries the package version it
was built for as `__version__`; `describe()` says so when it is not the
installed one, which means a checkout moved on without a rebuild.

The physics engine is Rapier, in the extension, with no Python twin.

Real-GPU pixel comparisons are in `tests/integration/test_wgpu_pixels.py`,
and they skip when there is no adapter.

**A test that compares against Python names the Python class from
`tests/reference/`.** Constructing the engine's own class there compares Rust with
itself, and passes whatever is broken.

**How closely a store has to match its reference depends on what the subsystem is for.**
The pools compare with a tolerance, because they hold f32 where Python
holds f64 and a spark half a pixel away is a spark. The flow field is
**bit-exact** against its reference and tested with `==` on every cell,
because a field steers
enemies and one cell pointing elsewhere is a pack that goes the other way
round a wall. Changing `1.414` to `SQRT_2` in `rust/src/flowfield.rs`, or
reordering its neighbour table, breaks that on purpose -- both are
sabotage-tested.

Flocking is the one case where exactness is **not available**: the Python
reference visits each cell's members in CPython set iteration order, and
`flock_force` sums over them, so the last bits differ. Its reference suite
therefore has one permitted cause and pins everything else exactly --
including a bit-exact tier on constructed geometry where no agent has
more than one flockmate, because a tolerance loose enough to admit the
ordering (6.4e-13) can never catch a transcription slip (one ulp). If
you touch `rust/src/flocking.rs`, read that file's module docstring
first. See `docs/adr/0004-the-native-boundary.md`, Decision 5.

`SpatialHash` is **bit-exact** on membership, for the flow field's
reason: an index decides which enemy a magnet pulls and who is a
flockmate, and `query_radius` confirms every candidate against an exact
squared distance, so being in range is a property of the positions alone.
Exactly one thing diverges, and it is the result's **order** -- the Python
reference yields from a `set`, so `PYTHONHASHSEED` changes it per process.
Every comparison sorts,
and a caller wanting a particular one of several results must pick it by
distance or by id rather than taking the first.

The flow field is also where to look for how a native boundary should be
shaped: nothing outside `FlowFieldService` reads a cell, so the cost map
and the field never come back to Python and only `vector_at` crosses --
which is why it gains more than flocking, whose agents are ECS entities.

`Sparks` also added `ShapeBatch` and the `ShapeBatchRenderer` capability
(`pyguara/graphics/types.py`, `protocols.py`), because a spark is one
primitive and 55-73% of a Python spark frame is `draw_circle`/`draw_line`
call overhead. Only the wgpu world renderer takes a batch; every
other renderer keeps the per-primitive path, and `tests/test_graphics_protocol_conformance.py`
asserts both halves of that on purpose.

The crate is wired into `pyproject.toml` through maturin, which puts the
extension inside the package: it is importable as
**`pyguara.pyguara_core_rs`**, not as a top-level `pyguara_core_rs`, since
a mixed python/rust wheel requires it to live under the Python package.
Two files spell that name -- `[tool.maturin] module-name` and
`pyguara/native.py` -- and `tests/test_native_loader.py` asserts they
agree, because a mismatch is silent: the import fails, the `target/`
library answers in a checkout, and only an installed PyGuara fails.

One wheel per platform, not per platform and interpreter: `abi3-py312`
means the 3.12 build runs natively under 3.13 as well. Five are built --
Linux x86_64 and aarch64, macOS x86_64 and arm64, Windows x64 -- and
`.github/workflows/wheels.yml` says why the omissions are omissions.

**Each `NativeGpu` is a whole wgpu device**: its own instance, adapter and
device. A game holds one. A process that opens applications and never shuts
them down holds one per application until a full garbage collection, and a
driver can segfault past its cap rather than refuse: Mesa's GL-on-D3D12
under WSLg does at the tenth. `NativeGpu.live_devices()` counts them, and
`tests/conftest.py` collects garbage after any test that leaves more than
four alive. A test that crashes inside `present()` or during garbage
collection, only in some orders, is this until shown otherwise.

See `docs/adr/0003-native-core-spike.md` for why this is an accelerator
rather than a rewrite, and `0006-shipping-the-native-extension.md` for why
it ships in the wheel and what that costs.

**`make lint-rust` runs Clippy with its default lints**, on the tests too, and
any warning fails it, in CI as well. CI names the release of Rust it uses for
this, so a new Clippy's lints arrive when somebody raises that number. Answer
a finding in the code; `#[allow]` one only where the lint is wrong about it,
as `too_many_arguments` is about a method Python calls with keywords.

**Unsafe code says why it is sound.** The crate denies
`unsafe_op_in_unsafe_fn` and warns on `clippy::undocumented_unsafe_blocks`,
which `make lint-rust` makes an error. Each `unsafe` block
and `unsafe impl` carries a `// SAFETY:` comment naming the invariant it
relies on. Most of the crate's `unsafe` is in two places:

- `steam.rs` reads structs Steam hands back, some of whose contents another
  player wrote. Every layout it reads is checked against the Steamworks
  headers by `tools/steam_offsets.cpp`, and
  `tests/test_native_steam_hostile.py` loads a stand-in `steam_api`
  (`tests/fakes/fake_steam_api.c`) that returns short callbacks,
  unterminated strings, nulls and a message count past the buffer. A new
  callback or accessor gets a case there.
- `mixer/device_alsa.rs` calls ALSA through functions it looks up. The
  handle is owned by one value, `Pcm`, which closes it when dropped.
