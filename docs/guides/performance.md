# Measured limits

Every number on this page came out of `tests/performance/`. Nothing here is
estimated, and nothing here is a target — these are the figures the engine
actually produced on a real machine, reproduced with:

```bash
make benchmark          # the full sweep; prints every table below
make test-performance   # the cheap guards only
```

If you are about to claim the engine can handle *N* of something, this is the
page to check first, and the page to update afterwards.

## How to read these numbers

**A 60 Hz frame is 16.7 ms.** That is the whole budget — every system, plus
rendering, plus whatever the game itself does. A subsystem that takes 16 ms is
not "fast enough", it has eaten the frame.

**CPU-side numbers are portable; GPU-side numbers are not.** The sorting,
batching, flocking, spatial and pooling figures are pure Python and will scale
with a machine's single-core speed in a predictable way. The GL figures depend
entirely on the driver underneath — a real NVIDIA driver, Mesa over D3D12 (what
was used here), and llvmpipe on a CI runner differ by orders of magnitude. When
quoting an engine limit, quote a CPU-side number.

**Measured on:** WSL2 · Mesa 23.2.1 over D3D12 · NVIDIA RTX 3050 · CPython 3.12
· 2026-09-12. Figures are the *minimum* of several rounds, not the mean: a slow
round means something else on the machine got the CPU, and averaging that in
measures the neighbours instead of the code.

---

## Crowd simulation

### `FlockingSystem.update` — milliseconds per tick

Steering can be spread across ticks with `FlockingSystem(..., groups=N)`: one
group re-decides its heading each tick while **every** agent still integrates
its position, so motion stays smooth and only the decision rate drops to 60/N Hz.

| Agents | g=1 | g=2 | g=3 | g=4 | g=1, before |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1000 | 16.0 | 9.6 | 7.4 | 6.2 | 53.7 |
| 1500 | 24.9 | 14.8 | 11.4 | 9.7 | — |
| 2000 | 34.3 | 20.5 | 15.6 | 13.2 | 112.3 |
| 2500 | 44.7 | 26.2 | 19.8 | 17.7 | — |
| 3000 | 53.5 | 32.0 | 24.9 | 21.1 | 177.6 |

**Defensible scale in Python: roughly 1000 fully-simulated boids at 60 Hz, or
2000 with steering at 20 Hz** (`groups=3`). Before the optimisation pass it was
about 300.

**3000 fully-simulated boids at 60 Hz is not reachable in Python**, and
staggering does not get there — at `groups=4` it is still 21 ms. Staggering does
not scale as 1/N either, because a share of every tick cannot be staggered: the
spatial hash is rebuilt, components are resolved, and every agent integrates,
whatever group it is in. That floor is what stops `groups=8` being interesting.

Clumped density costs more, and is not a pathological case — it is a horde
converging on a player. At 3000 agents: 161.9 ms clumped against 53.5 uniform,
down from 664.1 and 177.6 respectively.

#### Ported. 16 ms to 1.9 ms

With the extension built, the same ticks:

| Agents | g=1 | g=2 | g=3 | g=4 | Python g=1 | |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1000 | **1.86** | 1.68 | 1.63 | 1.61 | 16.0 | 8.6x |
| 1500 | **2.79** | 2.54 | 2.60 | 2.54 | 24.9 | 8.9x |
| 2000 | **3.94** | 3.57 | 3.44 | 3.36 | 34.3 | 8.7x |
| 2500 | **5.03** | 4.42 | 4.34 | 4.31 | 44.7 | 8.9x |
| 3000 | **6.21** | 5.41 | 5.34 | 5.36 | 53.5 | 8.6x |

**Defensible scale natively: 3000 fully-simulated boids at 60 Hz**, at 37% of a
frame, with no staggering at all. 1000 agents go from 96% of a frame to 11%.

Three things in that table are worth more than the headline.

**Staggering has become nearly pointless.** 1000 agents at `groups=4` saves
0.25 ms against `groups=1`, where in Python it saved 9.8 ms. What `groups` skips
is the steering decision, and steering is no longer what a tick costs — the
crossing and the component resolution are, and every agent pays those whatever
group it is in. The floor that stopped `groups=8` being interesting in Python is
now most of the tick. A game on the native store should measure before reaching
for it, and probably not reach for it.

**Density is where the port pays most**, which is the case it was built for:

| 3000 agents | Python | native | |
| --- | ---: | ---: | ---: |
| uniform | 52.8 | 6.32 | 8.4x |
| clumped | 156.9 | 8.28 | **19.0x** |

Clumping costs Python 3.0x and the native store 1.3x. What density multiplies is
the per-neighbour arithmetic, which is exactly what moved; the crossing is
unchanged because the same number of agents cross either way. So the speedup is
8x in the easy case and 19x in the hard one, and the hard one is a horde
converging on the player.

**The remaining cost is almost all boundary.** At 1000 agents the 1.86 ms splits
as 0.31 ms resolving entities and components (17%, paid by both stores), 0.29 ms
packing 15 floats per agent (16%), ~0.54 ms of native solve (29%), and the rest
write-back — 2000 `Vector2` constructions, which the native solver now builds
itself and returns, so none is constructed in Python (see
[`Vector2` in Rust](#vector2-in-rust)). Unlike the flow field, none of this can
be kept native between ticks, because a flock is not opaque — every agent is an
ECS entity whose position other systems read. That is the whole reason this
port prices at 9x where the field prices at 57x.

Two things matter more than the headline number.

First, a flocking tick is O(n·k) — n agents each visiting k neighbours — so
**density is an independent variable**. The uniform figures hold agents-per-cell
constant as n grows, isolating the n term; the clumped ones pack everything into
a fixed area, so k grows with n too.

Second, the cost was never the spatial hash. Rebuilding it for 3000 agents takes
3.1 ms, and the full per-tick rebuild `FlockingSystem` does is defended in its
docstring on correctness grounds — an incrementally maintained hash can
accumulate a stale entry for a despawned entity. The measurement supports
keeping it. Where the time actually went, in the order the optimisation pass
found it: `Vector2` arithmetic in the inner loop (the largest, and the one
nobody predicts), then per-neighbour entity and component re-lookup, then
iterating the neighbour list once per steering behaviour.

### `AnimationSystem.update` -- milliseconds per tick

Two-frame walk cycles at 7 to 11 frames a second, one `Animator` each, best
of 30 ticks at 1/60 s. At those rates five ticks in six change no frame, so
the batch path, `advance_animators`, does that case inline with
`advance_animator`'s own arithmetic and agrees with it bit for bit. It
also uses cached queries, and skips the per-entity state-machine check.

| Animators | Before | After |
| ---: | ---: | ---: |
| 1,000 | 0.47 | 0.32 |
| 10,000 | 5.40 | 4.04 |

What is left is Python's cost of visiting an animator at all, about 0.3 us.
Visiting only the animators whose frame is due would go further, but a
catch-up of several ticks at once rounds differently from adding each tick,
so a frame on an exact boundary could flip a tick later. Not done, because
the horde's tick is the flock's: at 10,000 ants animation is 11 ms of 62.

### `SpatialHash`

| Keys | Rebuild (ms) | Query (µs/query) | Query, before |
| ---: | ---: | ---: | ---: |
| 1000 | 1.08 | 5.0 | 11.0 |
| 3000 | 3.08 | 5.2 | 11.2 |
| 10000 | 11.73 | 5.1 | 10.8 |

Rebuild is linear. Query cost is **flat in the number of keys held**, which is
the property that makes it an index rather than a list — a query's cost depends
on how many candidates it returns, not on how much is stored. The constant
halved when `_candidates` stopped allocating a set per query to deduplicate keys
that cannot be duplicated: `insert` discards a key from its old cell before
adding it to the new one, so a key lives in exactly one cell.

#### Ported. 7.5 ms to 0.44 ms

A tick of the index is what `SpatialIndexSystem` and its consumers do
together: re-insert every tracked key, then query once per key. At 1000
keys that is 7.45 ms in Python — 45% of a frame for the *index alone*,
before a single consumer has done anything with the results.

| 1000 keys, per tick | Python | native | |
| --- | ---: | ---: | ---: |
| insert all | 0.480 | 0.099 | 4.9x |
| query all (k=17) | 6.973 | 0.340 | **20.5x** |
| both | 7.453 | 0.439 | **17.0x** |

**The ratio barely moves with density**, which is the whole reason this
port exists in the shape it does. ADR 0004 had ruled out a Python-facing
native index because each query hands back a Python list whose length
grows with the candidate count. It does — and so does the Python
broad-phase it replaces, about twenty times more expensively per
candidate, so the two scale together:

| | k | Python | native | |
| --- | ---: | ---: | ---: | ---: |
| radius 64 | 17 | 6.97 | 0.34 | 20.5x |
| radius 128 | 32 | 11.75 | 0.53 | 22.3x |
| every key coincident | 1000 | 210.5 | 13.2 | 16.0x |

#### What a consumer gets, which is much less

Nothing below changed a line of its own code; the index under it changed.
This is Amdahl, and it is the most useful number in this section:

| consumer | Python | native index | | of a frame |
| --- | ---: | ---: | ---: | --- |
| `TopDownSystem` separation, 1000 clumped | 17.30 | 9.25 | 1.87x | 104% → 56% |
| `TopDownSystem` separation, 1000 uniform | 2.82 | 0.83 | 3.42x | 17% → 5% |
| `TopDownSystem` separation, 200 actors | 0.66 | 0.15 | 4.30x | 4.0% → 0.9% |
| `FlockingSystem`, Python steering, 1000 | 16.37 | 9.8 | 1.67x | 98% → 59% |
| `SpatialIndexSystem.update`, 10000 tracked | 13.17 | 9.73 | 1.35x | 79% → 58% |
| `SpatialIndexSystem.update`, 2000 tracked | 1.79 | 1.15 | 1.55x | 11% → 7% |
| `MagnetSystem.update`, 100 magnets | 1.69 | 1.19 | 1.43x | 10% → 7% |
| `ProjectileSystem.update`, 1000 live | 2.81 | 2.13 | 1.32x | 17% → 13% |

A 17x primitive bought 1.3-4.3x, because the broad-phase was never most
of anyone's tick: what follows a query is an ECS lookup, a component
fetch and arithmetic, all of it Python and all of it untouched. The row
that justifies the port is `TopDownSystem` at crowd scale — a dropped
frame becoming half a frame — and the row that does not is projectiles,
which stay declined.

Separation has since come to stop at solids and to find an actor of any
radius, which costs one overlap query per actor that was pushed: 1000
clumped went from 3.2 to 4.3 ms, 1000 uniform from 1.1 to 1.5 and 200
actors from 0.21 to 0.29, over a world with no solids in it.

The flocking row is a measurement rather than a configuration: the Python
steering path now pins its own index to `accelerate=False`, because a
"Python path" that indexes natively is not one, and because a parity
suite's Python reference has to be Python all the way down.

#### The regime where Python used to win

The native grid is a snapshot. It was rebuilt on the first query after
any write, which is free for a caller that syncs the whole index and
then sweeps it, and made a caller that **alternates** insert and query
pay one rebuild per query: O(n²) against Python's O(n), and 0.25x
Python's speed at 4000 keys.

A written slot is now *pending*: skipped where the stale grid lists it,
and checked directly by each query. Once more than `sqrt(2n)` slots are
pending the next query rebuilds. The alternating loop becomes
O(n sqrt n), and the sync-then-sweep path is unchanged. Milliseconds for
the whole loop, insert then `query_radius` per key:

| keys | Python | native before | native now | now against Python |
| ---: | ---: | ---: | ---: | ---: |
| 500 | 1.9 | 2.5 | 0.5 | 3.5x faster |
| 1000 | 4.4 | 9.0 | 1.2 | 3.8x faster |
| 4000 | 34.3 | 134.2 | 6.8 | 5.1x faster |
| 16000 | 358.3 | not measured | 43.6 | 8.2x faster |

Sync all then sweep all, the engine's own pattern, at 4000 keys: 3.6 ms
before and 3.3 ms now. Moving every key and querying after each move,
from a built index: 7.8 ms at 4000 against Python's 46.3.

`test_alternating_writes_and_queries_is_not_slower_natively` and
`test_alternating_writes_and_queries_does_not_go_quadratic` hold it.

### `EntityPool` — draining a full pool, milliseconds

| Pool size | Newest-first | Oldest-first | Newest-first, before the fix |
| ---: | ---: | ---: | ---: |
| 500 | 0.10 | 0.10 | 2.26 |
| 1000 | 0.19 | 0.19 | 8.67 |
| 2000 | 0.39 | 0.40 | 33.62 |
| 3000 | 0.59 | 0.61 | 74.18 |

Linear, and **independent of release order** — the two columns agree to within
noise at every size.

They did not always. When the active set was a list, `release()` did an `in`
scan followed by a `list.remove()`, both linear from index 0, so cost depended
entirely on the order entities came back. Oldest-first found its match at index
0 and removed it with a C-level memmove — fast, and an accident. Newest-first
scanned the whole list every time, which made draining a pool quadratic in its
size: 74 ms at 3000, four and a half frames, from a structure whose entire
purpose is high-frequency spawn and despawn.

The active set is now a dict keyed on entity id. At 3000 entities that is **55×
faster** in the worst order, and faster than the old *best* order too, since a
dict insert beats a list memmove. `test_pool_churn_is_linear` measures
newest-first specifically, because it was the order that fell over.

### Query order, and what it cost

Queries keep insertion order, because a Gauss-Seidel system's result depends on
who goes first and a `set` of uuid4 strings iterates differently in every
process (#324). The index moved from `set` to a dict used as an ordered set.
Sorting results instead was priced at **3-4x slower**, and was not needed: this
is faster to read. Milliseconds, min of 60 rounds, each entity with two
components and one in ten with a third:

| 10,000 entities | set | ordered | |
| --- | ---: | ---: | ---: |
| One component | 1.069 | **0.816** | 1.31x |
| Two components | 1.527 | **1.112** | 1.37x |
| Narrow intersection | 0.138 | **0.126** | 1.10x |
| `without` | 1.247 | **1.037** | 1.20x |
| Cached query | 1.067 | **0.759** | 1.41x |
| Spawn all of them | 72.76 | 73.01 | no change |

At 1,000 entities reads gain up to 1.17x, and `without` is about 4% slower.
A dict's add and remove are 28% slower in isolation, which does not surface
above the rest of a spawn. **One cost remains**: iterating right after removing
most of an index is about 2.5x slower, because a dict keeps its holes until it
next grows. It takes a mass despawn with no spawns after it to see this.

### Filtering disabled entities out of a query

`get_entities_with`, `get_entities_with_cached`, `get_components` and
`get_components_with_entity` all have to drop entities parked by
`set_entity_enabled(False)`. The obvious advice -- "stop testing membership per
entity in Python, do one set difference in C" -- was measured and **is wrong
here**. 10,000 entities, each with `Transform` and `Tag`, min of 5 rounds,
milliseconds:

| query | disabled | per-entity test | `ids - disabled` | `filterfalse` |
| --- | --- | --- | --- | --- |
| `get_entities_with(Transform)` | 0 | 1.37 | 1.21 | **1.19** |
| `get_entities_with(Transform, Tag)` | 0 | 2.06 | 1.87 | **1.69** |
| `get_components(Transform)` | 0 | 9.03 | 8.37 | **6.89** |
| `get_entities_with(Transform)` | 1,000 | **1.48** | 1.42 | 1.57–1.76 |
| `get_entities_with(Transform, Tag)` | 1,000 | **2.05** | 2.41 | 2.04 |
| `get_components(Transform)` | 1,000 | 7.97 | 7.34 | **7.36** |
| `get_entities_with(Transform)` | 5,000 | 1.09 | 1.10 | **1.00** |
| `get_entities_with(Transform, Tag)` | 5,000 | **1.49** | 1.96 | 1.51 |
| `get_components(Transform)` | 5,000 | 4.17 | 3.73 | **3.19** |

The eager difference loses badly exactly where the filter does any work: with
5,000 disabled, `get_entities_with(Transform, Tag)` went from 1.49 ms to
1.96 ms, **32% slower**. Building a new 5,000-entry set costs more than 10,000
membership tests that allocate nothing — and a multi-type query has already
paid to build its intersection, so this is a second full set per call.

`itertools.filterfalse` over a bound `set.__contains__` wins instead: the
per-item work runs in C without materialising anything. Two further reasons it
is the right shape, beyond the numbers:

- It is **lazy, like the code it replaced**. The old loop consulted the live
  `_disabled` set as it went, so disabling an entity mid-iteration took effect;
  an eager difference snapshots instead. Same semantics, not just same results.
- It cannot corrupt the index. For a single-type query `_matching_entity_ids`
  returns the **live component index**, so `ids -= disabled` would delete those
  entities from the index permanently — they would stop matching every later
  query, re-enabled or not. `TestFilteringDisabledLeavesTheIndexIntact` in
  `tests/test_ecs_dormancy.py` fails if anyone writes it that way.

Most of the remaining win is simply **not filtering when nothing is disabled**,
which is the common case for any game that does not pool: the old code paid a
membership test per entity regardless. Where a moderate number are disabled the
three strategies are within noise of each other, and that cell moved around by
±20% between rounds — read the 0-disabled column as the real result.

---

## Components

### The `entity` property, and what creating a component costs

A component is a dataclass, whose generated `__init__` does not call the
base's, so nothing sets the owner of a component that is attached to nothing.
Each component once had a `__post_init__` for that alone. Now the slot
`_entity` stays unset until the component is attached, and the property
`entity` answers `None` until then.

`timeit`, best of nine rounds of 200,000, nanoseconds, 2026-12-24:

| | A `__post_init__` each | A property |
| --- | ---: | ---: |
| `Bare()` (no fields) | 110 | 102 |
| `Transform()` | 622 | 542 |
| `Transform(position=...)` | 585 | 507 |
| `Health(1, 2)` (dataclass) | 234 | 145 |
| read `tag.name` | 13.5 | 11.9 |
| read `transform.position` | 37.0 | 34.5 |
| read `transform.world_position` | 69.2 | 63.4 |
| read `transform.entity` | 14.6 | 31.3 |

Only reading `entity` itself got slower, which a system does rarely: a query
hands it the entity. The other differences between reads are noise.

Two other ways to do it once, on the base class, were measured earlier and
are worse. `__new__` costs about 190 ns on every component created.
`__getattr__` takes CPython off its fast path for every attribute of the
class, whether or not it is ever called: `transform.position` went from 53 ns
to 100 ns.

---

## Character movement

### The swept `CharacterMover` probe -- milliseconds per fixed tick

`CharacterMover` moves an entity one **whole pixel** at a time along each
axis and tests every step. That is deliberate: it is the guarantee that stops
a fast mover tunnelling through a wall, and the module docstring says so. Each
step calls `overlap_box`, and `PymunkEngine._probe_shape` answers it by
constructing a fresh kinematic `pymunk.Body` **and** a fresh `pymunk.Poly` on
the CFFI heap -- it is a `@staticmethod`, so there is nowhere to cache them.

The cost therefore grows with how **fast** things move, not how many there
are. Characters running at 240 px/s on a floor, 60 ticks per measurement:

| Movers | ms / tick | Probes / tick | CFFI objects / tick | CFFI objects / simulated second |
| --- | --- | --- | --- | --- |
| 1 | 0.12 | 4.0 | 8.0 | 478 |
| 10 | 1.12 | 39.8 | 79.7 | 4,780 |
| 50 | **6.07** | 209.4 | 418.7 | **25,124** |

Fifty movers spend **over a third of a 16.7 ms frame** on movement alone,
before anything is drawn. The allocation figures are counted rather than
sampled: `_probe_shape` allocates exactly two CFFI objects per call, so the
count is the probe count doubled.

For reference, the audit that raised this estimated "18,000+ CFFI
allocations/second" without saying under what conditions. The shape of the
claim is right; the number lands between 10 and 50 movers at this speed, and
is now pinned to a scenario rather than asserted.

**Measured and deliberately not fixed.** RFC-0003's Marco 4 moves the whole
sweep into Rust against static AABBs, removing the CFFI path rather than
optimising it -- so a Python-side fix (a cached probe body, or routing
`overlap_box` through the `space.bb_query` that `region_query` already uses)
would be thrown away. These numbers are that milestone's acceptance
criterion. If RFC-0003 is declined, they are the justification for doing the
Python fix after all.

What must *not* change in either language: every pixel is still tested.
Bisecting the walk would be faster and would reintroduce tunnelling.

---

### Queries that see a body where it now is -- microseconds

Two fixes to the pymunk backend's queries, each with a cost measured on
the same machine:

| | before | after |
| --- | ---: | ---: |
| setting a body's position | 1.10 | 1.61 |
| a ray through 40 boxes | 6.17 | 6.54 |
| a ray hitting one box | 2.40 | 2.43 |

Setting a position now reindexes the body's shapes, without which a query
found a static body where it had been for good, and anything else until
the next step: 0.5 us a set, about 0.1 ms a tick for 200 bodies synced
every tick. A ray now skips sensors, as the protocol promised; it still
asks Chipmunk for the first hit, and collects every hit only when that
one is a sensor or the caster. Collecting every hit unconditionally was
tried first and cost 88.6 us for the 40-box ray.

### Pymunk against Rapier -- milliseconds per tick

20x20 boxes dropped in rows onto a static floor, four substeps, a
collision system attached that accepts every pair, median of 60 ticks,
one machine. "Settled" is after five seconds.

| Boxes | | pymunk | Rapier |
| ---: | --- | ---: | ---: |
| 200 | falling | 8.33 | 1.72 |
| 200 | settled | 0.01 | 0.18 |
| 800 | falling | 34.27 | 8.55 |
| 800 | settled | 33.56 | 0.83 |

Most of pymunk's cost is its Python collision callback per contact per
substep. With no collision system attached the two are close while the
boxes fall (200: 0.83 and 0.82). Pymunk's 800-box pile had not gone to
sleep after five seconds; Rapier's had. Rapier reports no persist for a
pair whose bodies are all asleep, as Chipmunk does; before that it spent
0.92 ms on the settled 200.

### The swept mover on Rapier -- milliseconds per tick

200 16x16 movers bouncing round an 800x600 room with fourteen static
walls, about 3 px per tick on each axis, median of 100 ticks, one
machine. "Mover" calls `CharacterMover.move` per body; "top-down" is
`TopDownSystem.update`. "Python loop" is Rapier with `sweep_box` and
`step_bodies` hidden, so each pixel is one `overlap_box`.

| World | Engine | mover | top-down |
| --- | --- | ---: | ---: |
| static walls only | pymunk, static mirror | 0.79 | 0.39 |
| | Rapier, Python loop | 2.48 | 2.56 |
| | Rapier, native sweep | 0.78 | 0.44 |
| plus one moving crate | pymunk | 17.26 | 16.08 |
| | Rapier, Python loop | 2.47 | 2.59 |
| | Rapier, native sweep | 0.80 | 0.47 |

The native sweep is 3.2x the loop for the mover and 5.6x for the
top-down step, and level with pymunk's mirror. Pymunk's mirror holds
static boxes only, so one dynamic body anywhere sends every probe to
Chipmunk; Rapier's sweep queries the whole world and has no such case.

**A body pressed on a wall** also asks whether it can slide along it, three
or four `overlap_box` calls from Python. 500 bodies, release build, median of
80 ticks, `TopDownSystem.update`:

| 500 bodies | before sliding | with it |
| --- | ---: | ---: |
| walking free | 1.94 | 2.05 |
| all pressed on a flat wall | 2.36 | 7.51 |

About 10 us for each body that is blocked, and nothing for one that is not.

### Rapier's substep count -- what 1, 2 and 4 buy

`tools/substep_probe.py`, 2026-11-19. Wired as bootstrap wires it, with a
collision system that accepts every pair, 60 Hz, 900 px/s^2 of gravity;
medians of 60 ticks. "Settled" is after five seconds.

| | 1 substep | 2 | 4 |
| --- | ---: | ---: | ---: |
| 200 boxes falling, ms a tick | 0.80 | 1.26 | 2.20 |
| 200 boxes settled | 0.34 | 0.38 | 0.47 |
| 800 boxes falling | 2.02 | 3.01 | 4.41 |
| 800 boxes settled | 1.39 | 1.55 | 1.94 |
| Column of 20 boxes, how far the top sinks, px | 12.1 | 12.1 | 12.0 |
| 8 px box at a 2 px wall at 60,000 px/s | stops | stops | stops |
| Chain of 20 pinned links, even weight: stretch | +4.4% | +0.5% | -0.5% |
| The same with the end link 50x heavier | +1466% | +30% | +0.3% |

Stacking and thin walls come out the same at every count; joints are what
the substeps hold together, and a weighted chain comes apart at one.
`test_the_default_substeps_hold_a_weighted_chain_together` pins that. Four
costs 2.7x one while bodies move and 1.4x once they sleep.

**The default stays 4.** Where it costs nothing to keep: Reclaimer steps
its world once, to settle a room's walls, and never during play; its
characters move by `sweep_box` and its projectiles by raycast, neither of
which substeps touch. `physics_integration`, the physics capstone, spends
0.013 ms a tick on physics at 1, 2 or 4. A game with hundreds of moving
bodies and no joints can set `physics.substeps` to 1 or 2.

## Object pools

### The native particle pool -- milliseconds per frame

`ParticleSystem` can be backed by a native structure-of-arrays pool. The
wheel ships the extension and `uv sync` builds it in a checkout (see
`pyguara/native.py` and
`docs/adr/0006-shipping-the-native-extension.md`), so these are the
numbers an installed PyGuara gets. The Python pool has since been
retired (ADR 0011); "Python" below is what it cost, and
`tests/reference/particles.py` keeps it as test code.

Both paths, the same seeded burst, min of 5 rounds:

| Live | Path | `update` | `render` | Frame | |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1000 | Python | 2.132 | 0.442 | 2.574 | |
| 1000 | **native** | 0.006 | 0.119 | **0.126** | **20.5x** |
| 4000 | Python | 6.517 | 1.326 | 7.843 | |
| 4000 | **native** | 0.025 | 0.511 | **0.537** | **14.6x** |

The arithmetic alone is ~268x (2.13 ms -> 0.006 ms), but `update` is only
84% of the frame, so porting it by itself would have capped out near 6x.
Packing for render natively -- the world-to-screen transform, the colour
lerp and the per-texture grouping -- is what turns that into 15-20x.

**What is left is the Python lists.** Inside the native path, `render` is now
94% of the frame (0.119 ms of 0.126 ms), and almost all of that is building
`list[tuple[float, float]]` for `RenderBatch`. Handing over a buffer instead
needs the renderer to accept one, which is RFC-0003's Marco 2. That is still
the next increment there, and this table is its baseline.

**The table above is the conservative case.** It emits an untinted burst. A
burst with a colour animation -- which fire, smoke and every fading effect
sets -- is far worse in Python and no worse natively, because
`_particle_color` builds two `Color` objects and lerps them per particle
where the native pool lerps four bytes:

| Live | Burst | Python frame | native frame | |
| ---: | --- | ---: | ---: | ---: |
| 1000 | plain | 1.941 | 0.105 | 18.5x |
| 1000 | **fading** | 7.643 | 0.132 | **57.8x** |
| 4000 | plain | 8.335 | 0.484 | 17.2x |
| 4000 | **fading** | 31.260 | 0.568 | **55.0x** |

Read the other way, that is a finding about the *Python* path: 1000 fading
particles spend 6.0 ms of a 7.6 ms frame on colour, and lerping the four
channels as integers instead of through `Color` would reclaim most of it.
Deliberately not done -- see "Deliberately not doing" in the remediation
plan -- but it is the cheapest unclaimed win left in `particles.py`.


### The native spark pool -- milliseconds per frame

`Sparks` was backed the same way, and has since lost its Python pool (ADR
0011, Decision 3): it is Rust only, and "Python" below is what
`tests/reference/sparks.py` costs. The shape of its win is different
enough to be worth its own table.

A spark is one primitive, so the Python pool makes one `draw_circle` or
`draw_line` call per live spark. That makes **render the frame**, where for
particles it was the arithmetic:

| | `update` | `render` | render's share |
| --- | ---: | ---: | ---: |
| 1000 particles, plain | 1.574 | 0.367 | 19% |
| 1000 sparks, dots | 2.063 | 2.759 | 57% |
| 1000 sparks, streaks | 2.009 | 5.360 | 73% |

So porting only `update` would have capped sparks at 1.4-1.8x however fast
the arithmetic got. The render half needs the primitives handed over in one
call, which is what `ShapeBatch` and `ShapeBatchRenderer` exist for -- and
measuring the alternatives is what chose that shape:

| Render candidate | 1000 dots | 1000 streaks | frame |
| --- | ---: | ---: | ---: |
| Python, per primitive | 2.525 | 5.165 | — |
| native rows + `ShapeBatch` | **0.329** | **0.349** | **13-20x** |
| native params + draw calls | 2.318 | 3.096 | 1.9-2.3x |
| native params + NumPy pack | 1.288 | 1.217 | 3.4-5.8x |

Packing the instance rows natively wins by 4-10x over handing back draw-call
parameters, because anything that then walks the sparks in Python gives the
saving straight back. That is why `ShapeBatch.instances` carries packed rows
in the layout `graphics/types.py` documents rather than semantic arrays.

End to end, both stores, min of 5 rounds:

| Live | Path | `update` | `render` | Frame | |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1000 dots | Python | 2.063 | 2.759 | 4.822 | |
| 1000 dots | **native** | 0.003 | 0.287 | **0.290** | **16.6x** |
| 1000 streaks | Python | 2.009 | 5.360 | 7.368 | |
| 1000 streaks | **native** | 0.003 | 0.299 | **0.302** | **24.4x** |
| 4000 dots | Python | 8.077 | 11.012 | 19.089 | |
| 4000 dots | **native** | 0.011 | 1.161 | **1.172** | **16.3x** |
| 4000 streaks | Python | 8.085 | 21.937 | 30.021 | |
| 4000 streaks | **native** | 0.011 | 1.269 | **1.280** | **23.5x** |

A streak costs the Python pool twice what a dot does and costs the native
pool the same, which is the clearest statement of what moved: the geometry a
capsule needs is arithmetic, and arithmetic is no longer the frame.

**Only the wgpu world renderer takes the batch.** Any other renderer gets
one call per spark, as before, keeping the native arithmetic and about 1.9x.
That is deliberate: a software backend would be looping internally anyway, so
claiming the capability would buy nothing and hide that fact.

Reproduce both tables with `uv run python tools/bench_native_pool.py`.


### Pricing a native port before writing it

`docs/adr/0004-the-native-boundary.md` turns the two tables above into a
test a candidate can be put through in advance:

    ceiling = T_py / (T_cross + T_pinned)

where `T_cross` is what getting data in and results out costs per tick,
measured in Python because that is where it is paid, and `T_pinned` is work
that cannot move at all -- the ECS, the event dispatcher, resource handles.

`uv run python tools/price_native_boundary.py` computes it for every
candidate:

| Candidate | `T_py` | `T_cross` | `T_pinned` | ceiling | |
| --- | ---: | ---: | ---: | ---: | --- |
| flow field, 96x96 | 83.247 | 1.479 | — | **56.3x** | landed |
| particles, 1000 | 1.942 | 0.104 | — | 18.7x | landed |
| sparks, 1000 streaks | 5.865 | 0.339 | — | 17.3x | landed |
| flocking, 1000 agents | 16.555 | 1.849 | — | **9.0x** | landed, 9.0x (priced 15.4x) |
| sparks, 1000 dots | 4.077 | 0.321 | — | 12.7x | landed |
| render batcher, 20000 sprites | 44.423 | 1.347 | 3.671 | **8.9x** | deferred |
| projectiles, 1000 | 3.041 | 0.339 | 1.143 | **2.1x** | declined |

As a share of a 16.7 ms frame, `T_py` alone is 499% for a 96x96 flow-field
recompute, 99% for 1000 flocking agents, 35% for 1000 streaked sparks and
18% for 1000 projectiles.

**The two landed gameplay rows miss their prices in opposite directions**, and
the pair is more instructive than either. The flow field priced at 161x and
achieved 57x, because `T_cross` models the handoff and not the native work
behind it. Flocking priced at 15.4x and achieved 9.0x with the opposite cause:
its native solve is only 0.5 ms of a 1.85 ms tick, and what was underestimated
is the crossing itself — `T_cross` was measured as the Python loops that pack
and unpack, while a real crossing also pays PyO3's conversion of a
15,000-float list, the tuples it allocates coming back, and the per-tick ECS
prologue that both stores share. Both errors are optimistic, so a price is a
threshold test and the achieved figure should be expected lower.

**The render-batcher row is the one where the algorithm moved the price.**
Priced against the batcher as it was, its `T_py` was 78.8 ms and the ceiling
**12.2x**. Fixing four pieces of per-command waste in Python took `T_py` to
39.2 ms, and the ceiling with it to **7.4–8.9x** — still over the 5x threshold,
but no longer over the bar ADR 0004 set for this item, which was to beat the
13–20x `ShapeBatch` already gets out of ordinary Python lists. Decision 6 says
to ask whether the work is *necessary* before asking whether it is *fast*, and
this is the first candidate where answering in that order changed the verdict
rather than just the reason.

Two things about that row's `T_cross` are worth carrying to the next candidate:

- **One crossing per sprite is the cheap shape.** 20000 individual pushes cost
  2.3 ms; one call taking the whole frame as ten lists costs 1.47 ms, but
  building those lists in Python first costs 6.36 ms, so the batched version is
  7.8 ms against 6.5 ms. RFC-0003 states "one crossing per system per frame" as
  a design law; here it is the more expensive of the two, and the reason is that
  a Python list is not free to produce and not free to extract.
- **Scalars cross almost free; containers do not.** A three-argument
  `NativeSpatialHash.insert` is 0.092 µs a call and an eleven-argument probe
  push is 0.114 µs, so argument count barely registers. A seventeen-argument
  `NativeParticlePool.emit` was 0.405 µs — and that is not the arguments either,
  it was the three Python lists among them, each extracted into a `Vec<f32>`.

**What the flow-field row looked like before it was built, and why the
difference matters.** Priced in advance its `T_cross` was the wall-mask
upload alone -- 0.522 ms against 84.139 ms -- for a ceiling of **161x**.
Built, it achieves **56x**. Nothing about the prediction was wrong: the
upload really is almost free, and the formula models the *boundary*, not
the native work behind it. The native sweep costs 1.3 ms, and for the
first time among these candidates that, rather than the handoff, is the
limit. The pools' predictions landed close because their native work was
genuinely negligible beside their handoff; that is a property of those
candidates, not of the arithmetic. A ceiling of 161x means "far above the
5x threshold", which is the decision it was computed for, and it does not
mean "expect 161x".


### Flow fields -- the number nobody had measured

`dijkstra_map` + `flow_field` over a `GridGraph`, 12% walls, 8-directional:

| Grid | Cells | `dijkstra_map` | `flow_field` | recompute | share of a frame |
| --- | ---: | ---: | ---: | ---: | ---: |
| 30x20 | 600 | 2.911 | 2.114 | **5.024** | 30% |
| 48x48 | 2304 | 11.716 | 8.548 | 20.264 | 122% |
| 96x96 | 9216 | 48.534 | 35.225 | **83.759** | 505% |
| 160x160 | 25600 | 139.231 | 100.161 | 239.392 | 1436% |

A `vector_at` query against a computed field, by contrast, is **0.6 us**.
So the field is cheap to *use* and, above about 2000 cells, cannot be
recomputed at interactive rates at all.

Two separate causes, and they want separate fixes:

- **The interface.** `dijkstra_map(graph, goals)` takes a `Graph`
  **protocol** and calls `get_neighbors` and `cost` per node expansion. For
  8-directional movement with corner-cutting refused, one expansion is
  roughly thirty interpreter operations. This is also why a native port
  must take the grid rather than the graph -- see ADR 0004, Decision 2.
- **The cadence.** `examples/vinagre_matilha` recomputed **every fixed tick**,
  60 times a second, on the 30x20 row above. Its goal is the jaguar's cell,
  which at 158 px/s across 32 px cells changes once every 12 ticks at a
  sprint -- so at least eleven of twelve recomputes reproduced the field
  that was already there. **Fixed**, in the engine rather than the demo:

  | Grid | cold recompute | unchanged re-ask | |
  | --- | ---: | ---: | ---: |
  | 30x20 | 5.000 ms (30% of a frame) | **0.0016 ms** (0.01%) | 3114x |
  | 96x96 | 85.859 ms (515%) | **0.0336 ms** (0.20%) | 2557x |

  `FlowFieldService.recompute()` now skips work that would reproduce the
  field it holds, keyed on the goals **and a fingerprint of the graph** --
  by content, because a `GridGraph` is mutated at runtime and a key over
  the goals alone would steer through a wall that had been opened.
  Fingerprinting the walls and weights costs 0.03-0.06% of a recompute
  (2.7 us against 5.0 ms at 30x20; 77 us against 241 ms at 160x160), so
  soundness is free and there is no invalidation contract to forget.

**What that does to the native port is worth stating, because it is not
"never mind".** The guard removes the *redundant* recomputes; a genuine one
still costs what the table above says. On a 30x20 grid that is a 5 ms spike
every fifth of a second, survivable. On 96x96 it is a single **85 ms
stall** -- five frames dropped the moment a goal moves. So the port's
justification moves from throughput to **worst-case latency**: it turns a
five-frame hitch into a sub-millisecond one. ADR 0004's Decision 6 says to
settle the algorithm before the boundary, and this is what that looks like
in practice -- the guard did not remove the case for porting, it changed
what the porting is for.


#### Ported. 85 ms to 1.6 ms

`FlowFieldService` is backed by the native sweep when the extension is
built, measured end to end -- a fresh service per round, so the wall-mask
upload is paid rather than skipped:

| Grid | Cells | Python | native | | share of a frame |
| --- | ---: | ---: | ---: | ---: | ---: |
| 30x30 | 900 | 7.519 | **0.162** | 46x | 45% -> 1.0% |
| 64x64 | 4096 | 36.449 | **0.739** | 49x | 219% -> 4.4% |
| 96x96 | 9216 | 85.586 | **1.629** | 53x | 513% -> 9.8% |

`FlowFieldService` has since lost its Python store (ADR 0011, Decision
3), so the "Python" column is now what `tests/reference/flow_field.py`
costs. One ratio moved with it. The fingerprint that decides whether to
skip is still Python, and the sweep it is weighed against is Rust:

| Grid | fingerprint and skip | recompute | skip as a share |
| --- | ---: | ---: | ---: |
| 64x64, both in Python (before) | 0.012 ms | 36.449 ms | 0.03% |
| 64x64, sweep in Rust (now) | 0.012 ms | 0.745 ms | 1.6% |

Still fifty times cheaper than what it avoids, and
`tests/performance/test_perf_pathfinding.py` guards it at 10%.

The five-frame hitch is a tenth of a frame. Note what that does *not*
change: the guard above is still what keeps a per-tick caller off the
recompute path at all, because 1.6 ms sixty times a second is still 10% of
every frame for a field that did not change.

**The field never comes back to Python**, and that is the whole reason the
margin is this size. Nothing outside `FlowFieldService` reads an individual
cell -- `vector_at` and `cost_at` are the only ways in -- so the cost map
and the descent field both stay native and there is no download. ADR 0004
calls this opacity, and it is the difference between this row and
flocking's, which has to hand every agent's position back every tick --
measured, 57x against 9x.

**Those ratios are against a Python store that has since got faster.**
`GridGraph.get_neighbors` was inlined afterwards, which the native sweep
does not use, so the numerator moved and the native column did not:

| Grid | Python | native | |
| --- | ---: | ---: | ---: |
| 32x32 | 5.16 | 0.195 | 26x |
| 64x64 | 22.48 | 0.765 | 29x |
| 96x96 | **52.18** | **1.641** | **32x** |

`vector_at` got cheaper too, by **5.7x** (3.27 us -> 0.575 us), and the
boundary had to be picked for it to. A crossing that returned the descent
neighbour would have made the method *slower*: the lookup was never the
cost. Four `Vector2` operations after it are 3.1 us of the 3.27, against
0.044 us for a crossing. So the direction is computed natively and the
whole method is one crossing.

**Bit-exact, not close.** The pools compare with a tolerance because they
hold f32 and a spark half a pixel off is a spark. A flow field steers
gameplay, so `tests/test_flow_field_reference.py` asserts equality on
every cell of every grid it builds. Three things make that reachable: f64
on both sides, `GridGraph.get_neighbors`' order replicated exactly
(the descent pass takes the first strictly-cheaper neighbour, so the order
*is* the tie-break), and the fact that a Dijkstra cost map is
order-independent given non-negative weights.

Reproduce with `uv run python tools/price_native_boundary.py`, or
`uv run pytest tests/performance/test_perf_pathfinding.py -m slow` for the
table.

**Two things to know before trusting a re-measurement.** Use a real texture
object, not a `MagicMock`: the Python path hashes and compares the texture
once per particle, which is cheap for a real object and pathological for a
mock -- it inflated an early version of this table to a fictitious 325x.
And the native pool stores f32 where Python uses f64, so positions drift
sub-pixel over a lifetime; the parity tests bound that rather than ignoring
it.


### Procedural generation -- Wave Function Collapse

`generate_wfc` over a four-state terrain palette (water-sand-grass-rock,
each touching its neighbours in the chain), 4-directional adjacency:

| Grid | Cells | scan and sort | entropy heap | |
| --- | ---: | ---: | ---: | ---: |
| 16x16 | 256 | 11.37 | **1.38** | 8.2x |
| 24x24 | 576 | 68.37 | 3.34 | 20.5x |
| 32x32 | 1024 | 213.28 | **6.12** | 34.8x |
| 48x48 | 2304 | 1063.98 | 14.76 | 72.1x |
| 64x64 | 4096 | 3494.79 | **27.22** | 128.4x |

The multiple grows with the grid because what changed is the complexity
class, not a constant. Per 4x the cells:

| | 16 -> 32 | 32 -> 64 | what that is |
| --- | ---: | ---: | --- |
| scan and sort | 18.8x | 16.4x | quadratic |
| entropy heap | 4.4x | 4.4x | near-linear |

**The algorithm was 95% overhead, and none of it was the algorithm.**
WFC repeatedly collapses the lowest-entropy undecided cell, and finding
that cell was done by listing every undecided cell and sorting it -- once
per collapse. At 48x48 that is 2221 collapses over 2304 cells: 0.709 s in
`list.sort`, 2.57 million calls to the sort key, and **7.69 million calls
to `len`**, against 0.014 s in `propagate`, which is the constraint
propagation the algorithm is actually made of.

It now keeps a heap keyed on `(entropy, row-major position)`, lazily
invalidated: narrowing a cell pushes a fresh entry rather than rewriting
the old one, and an entry is live only while its recorded entropy still
matches its cell. Sound because possibilities only shrink, so a
superseded entry is always larger than the live one and sorts behind it.
After the change `propagate` is the largest line in the profile, which is
what it should have been all along.

**Output is unchanged, bit for bit.** The selection order decides which
cell collapses next, so a plausible-but-different structure still yields
a valid grid obeying every rule -- a different one, from the same seed.
Ten shapes are pinned by digest in `tests/test_kits_procgen_wfc.py`,
including the RNG's end state, because a reordering could land the same
grid while leaving the stream elsewhere.

#### Propagating from undecided cells

Constraints used to spread only from cells already decided. They now
spread from any cell that has been narrowed, each way across a rule, and
ties are broken in an order drawn from the stream rather than in reading
order. The grid a seed produces is therefore a different one from the
table above, and each costs more:

| Grid | from decided cells, ms | from every narrowed cell, ms |
| --- | ---: | ---: |
| 16x16 | 1.47 | 2.29 |
| 32x32 | 6.33 | 9.52 |
| 64x64 | 29.67 | 42.55 |

What it buys is not having to start again. On a 12x12 grid with water and
rock pinned three cells apart, which leaves one way through, 130 of 300
seeds ran into a contradiction on the first attempt before, and none do
now.

#### What this did to the native case

Procgen was listed beside pathfinding as RFC-0003's best-value claim, and
ADR 0004 recorded that nobody had measured it. Measured and then fixed,
the candidate is gone:

| | `T_py` | `T_cross` | `T_pinned` | ceiling |
| --- | ---: | ---: | ---: | ---: |
| wfc, 64x64 | 25.640 | 0.006 | 0.373 | 67.7x |

67.7x looks like an easy yes and is a no, for two reasons the ratio alone
does not carry. It is **once per generated level**, so 67.7x of 25 ms
saves 25 ms when a floor is created -- against a second implementation to
maintain forever. And `T_pinned` is **98% of the floor**: `generate_wfc`
returns `dict[Cell, S]`, so every cell becomes a Python dict entry under
a tuple key whoever filled it in.

Before the fix the same row read 3.5 seconds, where a port would have
looked unavoidable. This is the third row where ADR 0004's Decision 6 --
the algorithmic question before the boundary -- changed the verdict and
not merely the reasoning.


### Procedural generation -- connecting points

`build_graph` and `delaunay_edges` over points scattered uniformly, ms:

| Points | `build_graph` before | after | `delaunay_edges` before | after |
| ---: | ---: | ---: | ---: | ---: |
| 50 | 5.72 | 1.15 | 26.42 | 4.47 |
| 100 | 21.41 | 5.14 | 120.06 | 13.71 |
| 200 | 151.98 | 21.60 | 528.52 | 48.18 |
| 400 | 1416.60 | 135.23 | 1906.34 | 179.39 |

Prim's algorithm rescanned every pair for each edge it added; it now keeps
each outside point's shortest edge into the tree. The triangulation rebuilt
its edge map for every flip; it now keeps the map and looks again only at
the edges around a flip. The edges are the ones there were, but where four
points lie on a circle, as on a square grid, either diagonal is right and
the other one may come out. Flips were also capped at 1000, so a cloud of
400 points came back only partly Delaunay; it now comes back whole.


### A* -- what one query costs

`AStarPathfinder.find_path` corner to corner over a `GridGraph`, 12%
walls scattered, 8-directional with corner-cutting refused:

| Grid | Cells | ms / query | path | share of a frame |
| --- | ---: | ---: | ---: | ---: |
| 32x32 | 1024 | 1.68 | 41 cells | 10% |
| 64x64 | 4096 | 5.98 | 78 cells | 36% |
| 96x96 | 9216 | **13.63** | 114 cells | **82%** |

So a single repath across a 96x96 floor is most of a frame. That is the
number to design against: a game that repaths on a timer, staggered, is
fine; one that repaths a crowd on an event is not.

Where it went was the graph, not the search: at 96x96 `get_neighbors` was
**55%** of a 20.09 ms query, `cost` **19%**, the heuristic 6%, and the heap
operations rounding error, with 51 agents each repathing to their own
target at **305 ms**. Inlining `get_neighbors`' bounds and wall tests took
a third off, with the yield order untouched because the native flow field
replicates it bit-exactly. The figures in the next paragraph predate that.

**Not a native candidate, and the ratio is not why.** `T_cross` for a
flow-field-shaped boundary -- the grid native, endpoints and path across
-- is 0.005 ms, which prices the ceiling at 4250x. That figure is
evidence that the boundary is not the problem and nothing more: the
formula divides by a crossing that has gone to zero, so it stops
describing anything a port would achieve. See ADR 0004, Decision 1.

Two things decide it instead. The expensive case here -- many agents
converging on one goal -- is **already native and already O(1) per
agent**: that is what the flow field is, at 1.6 ms for a whole 96x96
field against 20 ms for one A* query. And `AStarPathfinder` solves any
`Graph[Node]`, while a native implementation could only serve
`GridGraph`; its 74% in `get_neighbors` and `cost` is precisely the part
that cannot cross for a caller-supplied graph. A port would be a second
solver, not this one made faster.

**`GridGraph.get_neighbors` itself is a real Python target** -- it is
also the Python flow field's hot path -- but its yield order is
replicated bit-exactly by `rust/src/flowfield.rs` and pinned by
`tests/test_flow_field_reference.py`, so it is its own careful piece
of work rather than a line in this one.


### `ParticleSystem` / `Sparks` update -- milliseconds per frame

All three self-contained pools -- particles, sparks and projectiles --
pre-allocate their slots and hand them out, so they allocate nothing per
frame. They do walk their **whole capacity** every frame, live slots and dead
alike, and that reads like the thing to fix.

Measured, it is not:

| Pool | Capacity | Live | ms / update | us / slot |
| --- | ---: | ---: | ---: | ---: |
| particles | 1000 | 0 | 0.024 | 0.024 |
| particles | 1000 | 10 | 0.046 | — |
| particles | 1000 | 1000 | 2.196 | 2.196 |
| particles | 4000 | 0 | 0.104 | 0.026 |
| particles | 4000 | 4000 | **9.020** | 2.255 |
| sparks | 1000 | 0 | 0.011 | 0.011 |
| sparks | 1000 | 1000 | 2.849 | 2.849 |
| sparks | 4000 | 4000 | **11.454** | 2.863 |

A dead slot costs one boolean test: **0.024 us**. A live one costs **2.2 us**,
ninety times as much. So an idle 1000-slot pool costs 0.024 ms -- nothing --
and compacting the pool to skip dead slots would buy back exactly that.

**The cost is the per-element arithmetic.** 4000 live particles take 9 ms and
4000 sparks 11.5 ms, over half a 16.7 ms frame for one pool. That is where a
vectorised rewrite would have to win, and it is the opposite of where the
"walks the whole capacity" reading points.

Defensible scale on this machine: roughly **1000 live particles at 60 Hz**
(2.2 ms) alongside everything else a frame does; 4000 is not reachable.

Those are the Python pools. Both pools now exist only in Rust, where the
same update costs about a quarter of a percent as much and the dead-slot
argument stops mattering in either direction. Each table's two columns
were measured in one run, the Python one from `tests/reference/` (which
is faster today than the table above records):

| `Sparks` update | Capacity | Live | Python pool (before) | Rust pool (now) |
| --- | ---: | ---: | ---: | ---: |
| idle | 1000 | 0 | 0.0103 ms | 0.0007 ms |
| full | 1000 | 1000 | 1.246 ms | 0.0027 ms |
| full, 4x | 4000 | 4000 | 5.004 ms | 0.0103 ms |

| `ParticleSystem` update | Capacity | Live | Python pool (before) | Rust pool (now) |
| --- | ---: | ---: | ---: | ---: |
| idle | 1000 | 0 | 0.0236 ms | 0.0007 ms |
| full | 1000 | 1000 | 2.137 ms | 0.0061 ms |
| full, 4x | 4000 | 4000 | 8.552 ms | 0.0240 ms |

An idle Rust spark pool is 26% of a full one and an idle Rust particle
pool 11.5%, where the Python pools' were about 1%, because a live
element is now nearly as cheap as a dead slot. The "idle is under a
fifth of full" guard is therefore gone from
`tests/performance/test_perf_pools.py`: it existed to say compacting a
pool is the wrong optimisation, and at 6 us for a full pool that is not
a question. Both pools are still held to linear scaling with capacity
(3.8x and 3.9x for 4x).

---

## Networking, the guest

### Replication on a guest -- milliseconds per 60 Hz frame

A guest decodes each 20 Hz snapshot and, every frame, writes every remote
entity's state blended between the two snapshots around the render tick.
Measured with a `Transform` of a 16-bit `QuantisedVector` position and an
8-bit `Angle` rotation, every entity moving, one machine, best of three:

| Entities | Before: snapshots | Before: update | Before: total | Now: snapshots | Now: update | Now: total | |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 200 | 0.144 | 0.531 | 0.675 | 0.115 | 0.148 | 0.263 | 2.6x |
| 500 | 0.547 | 1.504 | 2.051 | 0.303 | 0.400 | 0.703 | 2.9x |

**What moved.** A component whose every field interpolates was decoded,
kept and blended by `NativeInterpolator` (`rust/src/replica.rs`), which then
calls one generated writer per component. The rest followed: see below.

**Why not more.** Writing 200 `Transform`s through their property setters
costs 0.081 ms however the values were computed, and the snapshot loop that
keeps a Python record per entity, for digests and discrete fields, is most
of the rest. A tighter Python path, tried first, bought 1.2x. The port
misses ADR 0004's 5x bar; what would clear it is component data that does
not have to be written back to Python at all, which is roadmap item 6g.

### Snapshots of what changed, read natively

2026-12-24. Milliseconds per 60 Hz frame, 20 snapshots a second, three clients,
each entity with a `Transform` and a `Health` of two integers, on 12 cores. The
bandwidth is of the messages to one client.

| Entities | Moving | Host | Client: snapshots | Client: update | Mbit/s |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 200 | all | 0.23 -> 0.25 | 0.138 -> 0.016 | 0.440 -> 0.154 | 0.42 -> 0.42 |
| 1,000 | none | 1.26 -> 0.95 | 0.804 -> 0.003 | 1.338 -> 0.039 | 2.09 -> 0.001 |
| 1,000 | a tenth | 1.26 -> 1.01 | 0.820 -> 0.011 | 1.567 -> 0.120 | 2.09 -> 0.21 |
| 1,000 | all | 1.19 -> 1.33 | 0.886 -> 0.085 | 2.774 -> 0.82 | 2.09 -> 2.10 |

- **A host leaves out what a client has acknowledged.** It still reads every
  entity to find what changed, which is nearly all it costs, and keeping track
  for each client costs it about a tenth when everything moves.
- **A client hands a message to `NativeInterpolator` whole,** which keeps each
  record as its bytes and decodes what it is about to write. A field with a
  codec of Python's is decoded once for each different value. What has not
  changed is not written.
- **The network thread sleeps until its next tick.** It woke every 2 ms to
  look at the clock, which Linux made 8 ms on this machine; it now asks `poll`
  for the time that is left, and ticks at 119 Hz where a socket timeout of the
  same length gave 62.

## A horde, end to end

### Correição at 1,000, 5,000 and 10,000 ants

The horde demo, `examples/correicao`, puts every sprite through the base
`Scene.render`. Its world is about five screens on each side, with 4,000
ground sprites, and the camera follows the calango on its autopilot loop.
`tools/horde_probe.py` boots it headlessly on wgpu, once per size, waits
until the raid is full and has run 240 frames, then measures 300
uncapped frames. WSL2, RTX 3050. Means in milliseconds: per frame for the
first three columns, per fixed tick for the last four.

| Ants | Frame | Render | Sprite building | Sprites (on screen) | Ticks a frame | Tick | Flock | Animation | Combat |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1,000 | 55.1 | 40.4 | 20.1 | 5,001 (583) | 3.3 | 4.37 | 1.81 | 0.81 | 0.13 |
| 5,000 | 455.4 | 76.7 | 51.3 | 9,001 (1,129) | 15.0 | 25.24 | 15.96 | 5.10 | 0.84 |
| 10,000 | 1,068.9 | 143.8 | 110.0 | 14,001 (2,047) | 15.0 | 61.66 | 41.82 | 11.14 | 1.88 |

**From 5,000 ants a fixed tick costs more than the 16.7 ms it stands for**,
so the loop runs as many ticks as `physics.max_frame_time` allows, 15, and
the frame time explodes. Below that, the frame is dominated by rendering.

What this decides, in phase 9's order:

- **Culling (#161) has a case.** About 15% of the sprites built each frame
  are on screen. Sprite building is everything from `Scene.render`'s loop
  to the hand-over to the GPU, so it is the cost culling removes: up to
  110 ms of 144 at 10,000. *Done: see "Visibility culling" below.*
- **The flock is the tick's largest cost**, 68% at 10,000, about 4 us an
  ant. The solver is native. What is not is the Python on either side of
  it: packing 15 floats an ant out of the components each tick, and
  writing positions and velocities back. That is the cost 6g's columns, or
  a flock that keeps its own state natively, would remove.
- **Animation is next**, 18% at 10,000: `AnimationSystem` visits every
  `Animator` in Python each tick, to change a texture a few times a second.
- **The demo's own combat pass is 3%.** It visits every ant at 10 Hz, not
  every tick.

### Correição on the swarm

The same probe, before and after Correição moved its raid from entities
to a `Swarm` (ADR 0013): eight kinds, ants more than 100 px past the
screen's edge steering every fourth tick, and the shared thread pool.
The "before" is `main` with culling and the faster `AnimationSystem`
already in, so it is lower than the first table. Means in milliseconds;
"after" gives the range over two runs. In "before", animation is the
ants' `AnimationSystem`. In "after" only the calango's is left; the ants'
frames are worked out while drawing, inside sprite building.

| Ants | Tick, before | Tick, after | Raid step, after (flock before) | Frame, before | Frame, after |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1,000 | 4.08 | 3.44-3.47 | 1.54-1.59 (1.70) | 28.4 | 25.8 |
| 5,000 | 24.39 | 4.39-4.78 | 2.52-2.54 (16.59) | 395.8 | 28.0-30.7 |
| 10,000 | 61.81 | 8.44-9.18 | 5.94-5.96 (42.65) | 970.7 | 42.0-45.8 |

| Ants | Animation, before | Sprite building, before | Sprite building, after |
| ---: | ---: | ---: | ---: |
| 1,000 | 0.77 | 5.65 | 3.81-4.05 |
| 5,000 | 4.55 | 13.62 | 4.43-4.46 |
| 10,000 | 10.16 | 28.31 | 4.67-4.96 |

**At 10,000 ants a tick is 8.4-9.2 ms, inside the 16.7 ms a 60 Hz tick
stands for.** Before, it was 61.8, and the loop ran 15 catch-up ticks a
frame. That is ADR 0013's criterion 1.

What is left of the frame is mostly not the horde. The render phase is
20 to 23 ms at every size, 1,000 ants included, and sprite building is
under 5 ms of it. The rest is the GPU hand-over on this machine (WSL2, GL
on D3D12). Because a frame takes longer than a tick, the loop still runs
two or three ticks a frame.

### The swarm against the flocking solver

`tools/swarm_probe.py` steps one crowded raid two ways: with the native
solver inside `FlockingSystem`, fed packed rows directly, and with a `Swarm`
(ADR 0013). The raid has Correição's tuning and 75 to 85 flockmates an
agent. The solver's figure is its **sweep alone**, with the cost of
converting its rows subtracted, so it is the floor for any change that
keeps ants as entities. The swarm's figure is its **whole tick**. Best of
30 ticks, in milliseconds, with the range over three runs.

| Agents | Solver sweep | Swarm tick |
| ---: | ---: | ---: |
| 5,000 | 6.5-6.9 | 6.2-6.5 |
| 10,000 | 14.9-15.6 | 13.9-14.6 |

In play, `FlockingSystem` at 10,000 ants costs 43.7 ms a tick. Of that,
28.3 ms is Python glue and the row conversions, which a swarm does not
have. The swarm's sweep is single-threaded.

**Level of detail** (`Swarm.set_detail_bands`): with `--near-share`, a band
round the raid's centre holds that share of the agents and steers every
tick, and the rest steer every fourth. The near band holds the densest
agents, as a crowd round the player does. Swarm tick in milliseconds, two
runs:

| Agents | Every agent every tick | 50% near | 20% near |
| ---: | ---: | ---: | ---: |
| 5,000 | 6.3 | 4.8-4.9 | 3.1 |
| 10,000 | 13.9 | 9.8-10.0 | 6.4 |

**Threads** (`Swarm(threads=...)`, `--threads`): the same raid at
10,000, every agent steering every tick. Swarm tick in milliseconds, two
runs, on a 12-thread machine:

| Threads | 1 | 2 | 4 | 6 to 12 | Shared pool |
| --- | ---: | ---: | ---: | ---: | ---: |
| Every agent near | 14.5-14.7 | 7.8 | 4.3 | 3.7-4.9 | 4.1-5.7 |
| 20% near | 6.8 | 3.8-3.9 | 2.2-2.3 | | 2.8-3.8 |

The gain levels off at about 4 ms from four threads up. What is left runs on
one thread: copying the tick's starting state, building the grid, and
writing the steps back. Every thread count gives the same bits; the
recorded scenarios run on 1, 2, 7 threads and the shared pool.

**Drawing and animating** (`tools/swarm_draw_probe.py`): 10,000 still
ants on wgpu, scattered so about a fifth are on screen, each facing its
heading and walking a two-frame clip. One run draws them as entities with
a `Sprite` and an `Animator`, through `Scene.render` and `AnimationSystem`.
The other draws them as one `Swarm` kind with a `SwarmLook`. Milliseconds a
frame; drawing runs from the scene's render to the GPU hand-over, and the
range is over three runs.

| Ants | Drawing, entities | Drawing, swarm | Animation, entities | Animation, swarm |
| ---: | ---: | ---: | ---: | ---: |
| 5,000 | 7.4 | 0.42 | 3.9 | 0 |
| 10,000 | 15.4 | 0.74-0.77 | 15.8-16.3 | 0 |

A swarm's frame is worked out from its clock while it is drawn, and only
for agents on screen, so animating costs nothing on its own. The drawing
figure includes it.

**A neighbour cap was built and dropped.** Keeping each agent's *k* nearest
flockmates made the 10,000 tick slower, not faster: 14.2-15.0 ms uncapped,
16.7-16.9 at 6, 18.7-19.1 at 16, 20.6-20.7 at 24. The cost of a crowded tick
is scanning the grid's candidates, about 200 an agent to find 74. A cap
that keeps the nearest must test every one of them, then select.
Turning cohesion and alignment off saved only 1.3 ms, and smaller cells
were slower (17.8 ms at 9 px against 14.6 at 26).

Each agent sums its flockmates in the grid's order. Sorting them by slot
first would make the order independent of the grid's hash, but it put the
10,000 tick at 18.5 ms, so it was left out.

## Prefabs

### Spawning from a spawn table

`tools/prefab_spawn_probe.py` spawns 4,000 of Correição's ground prefabs, a
`Transform` and a `Sprite` each, through `PrefabFactory.spawn`, each at its
own position. Best of five:

| | 4,000 spawns | Per spawn |
| --- | ---: | ---: |
| Before | 1,141 ms | 285 us |
| After | 211 ms | 53 us |

Before, `ComponentRegistry` called `typing.get_type_hints` for every
component it built, and that was 65% of a spawn. It now keeps each
dataclass's hints and field names after the first time. A class's hints do
not change once it is defined.

Working out what a prefab extends once, instead of at every spawn, took it
from 48 us to 39 us per spawn (194 ms to 157 ms for the 4,000), 2026-12-24.
The result is shared, so a component now copies any container it is given,
and only that.

One codec for prefabs, scene files, the configuration and Studio, and a
component registry for each application, took it from 39 us to 33 us
(156 ms to 133 ms), 2026-12-24. Asking the application's registry and then
the shared one through a `ChainMap` had made it 45 us; two plain dictionary
lookups cost nothing measurable.

### The cost of validating prefab data

Making bad prefab data raise added checks to every spawn: the `Transform`
data's keys and coordinates, `X | None` fields unwrapped to `X`, and the
child tree checked before `create` builds anything. Then three changes won
part of that cost back:

- the unwrapped field types are cached with the rest of a class's hints;
- the `Transform` and `Vector2` checks no longer build a set per call;
- `create` skips the tree check for a prefab with no children and no
  explicit id.

Same probe and machine, best of five, five runs each, with the table's
tufts and stones only (the boulder variant, added since, costs nothing
measurable):

| | 4,000 spawns |
| --- | ---: |
| Without validation | 212-216 ms |
| With validation | 239-248 ms |
| With validation, after the three changes | 222-231 ms |

The rest, about 3 us a spawn, is mostly checking that each coordinate is a
number, which is the validation itself.

## Rendering, CPU side

These are the portable figures, and the surprise is where the time goes.

### `Batcher.create_batches` — milliseconds

| Sprites | Case | Before | After | |
| ---: | --- | ---: | ---: | ---: |
| 1000 | one texture | 2.22 | 0.32 | **6.99x** |
| 1000 | transformed | 2.10 | 0.32 | 6.64x |
| 1000 | tinted | 2.25 | 0.33 | 6.75x |
| 1000 | 10 textures | 3.65 | 1.54 | 2.36x |
| 5000 | one texture | 11.86 | 1.73 | 6.85x |
| 5000 | transformed | 11.56 | 1.97 | 5.88x |
| 5000 | 10 textures | 19.47 | 8.66 | 2.25x |
| 20000 | one texture | 54.94 | 10.98 | **5.00x** |
| 20000 | transformed | 54.00 | 13.85 | 3.90x |
| 20000 | tinted | 55.48 | 12.44 | 4.46x |
| 20000 | 10 textures | 103.88 | 62.40 | 1.66x |

**The CPU batcher was the bottleneck at scale, not the GPU** — 54.9 ms at 20000
sprites, more than four times the entire GL path for the same batch — **and
almost none of it was the grouping.** The "after" column is the same loop with
three pieces of waste removed, producing batches that are identical field by
field:

| What it was doing | What it costs |
| --- | ---: |
| `(world * zoom) + offset` with `Vector2` arithmetic | **2.8–3.9x** |
| collecting rotations, scales, colours and source rects for every command, then discarding all four if the batch's flag stayed false | ~20% |
| testing the tint through `Color.__eq__`, which builds two tuples per command | ~25% |
| reaching the `material_id` property when neither command has a material | ~5% |

The first one is the finding worth carrying elsewhere. Each `Vector2`
intermediate is a real object allocated and dropped inside the loop; doing the same two float operations on the components is
bit-exact and three to four times faster on its own. **The cost was never the
loop.**

The second row explains a measurement that used to look backwards: the tinted
case was *slower* than the untinted one, because an untinted frame paid the
comparison on every command and never the append. It is now the other way round.

What this does not help is the many-texture case — 1.66x at 20000 across ten
textures. With a batch break on nearly every command the cost moves into
`RenderBatch` construction, which none of the four changes touch. Texture
switching at a fixed 8000 commands: 21.8 ms with one texture, 31.6 ms with ten,
32.2 ms with fifty, so batch breaks cost about 50% and almost all of it is paid
going from one texture to a handful.

Only the first row has a test. `test_the_screen_transform_is_not_done_with
_vectors` times the batcher against a copy of the old loop in the same process,
asserted at 2x against a measured 5x. The other three are each ~5–25%, which on
a shared runner is noise, so they are argued in the class docstring instead —
reverting any of them leaves the suite green, and the test says so rather than
implying coverage it does not have.

### `RenderQueue.sort` — milliseconds

| Commands | Time |
| ---: | ---: |
| 2000 | 0.59 |
| 8000 | 2.87 |

Linear and cheap. The per-command lambda and tuple allocation in the sort key
are real, but at 8000 commands they cost under 3 ms, so **no action is
warranted** — recorded here so the question does not get re-opened from first
principles.

### The whole CPU frame — milliseconds at 20000 sprites

The number that matters for deciding anything, because a native render batcher
would replace all four stages at once and quoting one of them would be the
mistake ADR 0004 Decision 7 names.

| Stage | Before | After |
| --- | ---: | ---: |
| `RenderSystem.submit` — build a command per renderable, push it | 18.90 | 18.90 |
| `RenderQueue.sort` | 2.91 | 2.91 |
| `Batcher.create_batches` | 47.74 | **8.16** |
| `pack_sprite_instances` | 9.25 | 9.25 |
| **total** | **78.80** | **39.22** |

**2.01x on the frame**, with the batcher's share falling from 61% to 21%. What
is left is dominated by `submit`, which is now 48% of it: a `RenderCommand` is a
`slots=True` dataclass with nine fields, and building 20000 of them costs about
0.95 µs each against the 0.21 µs of attribute reads that feed them.

#### Two pieces of headroom, recorded rather than taken

**The instance pack is list-shaped, and the shape is most of the cost.** The
pack spends its time turning Python lists of tuples into arrays, and `numpy`
is much faster at a flat list:

| Converting 20000 rows | Time |
| --- | ---: |
| `asarray(list of 2-tuples)` | 3.74 |
| `asarray(flat list).reshape(-1, 2)` | 1.10 |
| `frombuffer(array('f', flat))` | 0.64 |
| `asarray(list of 4 int tuples)` | 6.24 |
| `asarray(flat ints).reshape(-1, 4)` | 3.28 |

The whole pack measures 13.33 ms with the lists as `RenderBatch` carries them
and **6.16 ms with every column arriving flat — 2.2x.** Not taken, because it
means changing `RenderBatch.destinations` from `list[tuple[float, float]]` to a
flat list, and `len(batch.destinations)` is how every backend and several tests
get the sprite count. That is a protocol change across three renderers, not a
tweak, and it wants its own workstream.

**Batch-break cost is `RenderBatch` construction.** The many-texture rows above
are allocation-bound: 20000 commands across ten textures build roughly 20000
dataclasses with five lists each. A batcher that reused batch objects across
frames, or that carried runs as `(start, count)` into shared columns, would
attack that — and it is the one part of this path a native implementation would
not obviously help with either, since the batches have to come back to Python.

### Visibility culling

Sorting and batching 8000 commands of which roughly a tenth are on screen costs
**25.2 ms**, all of it paid while nothing was culled. `Scene.render` now skips
a sprite wholly outside the camera's view before submitting it (#161), so it
is never sorted, batched or handed to the GPU. Measured on the horde demo in
"A horde, end to end" above; per frame, in milliseconds:

| Ants | Frame | Render | Sprite building | Sprites submitted |
| ---: | ---: | ---: | ---: | ---: |
| 1,000 | 55.1 -> **30.0** | 40.4 -> **21.7** | 20.1 -> **5.8** | 5,001 -> 389 |
| 5,000 | 455.4 -> 402.6 | 76.7 -> **28.5** | 51.3 -> **13.4** | 9,001 -> 1,182 |
| 10,000 | 1,068.9 -> 971.6 | 143.8 -> **41.5** | 110.0 -> **28.4** | 14,001 -> 2,144 |

At 1,000 ants the frame nearly halves. From 5,000 the frame is the fixed
tick's, which culling does not touch.

**When everything is on screen**, as in an arena, the check is what is left.
A sprite whose position is inside the view is kept without reading its
size, so the check costs about 0.1 us a sprite: `Scene.render`'s loop alone,
with submission stubbed out, best of 15:

| Sprites | Culling off | Culling on | Cost |
| ---: | ---: | ---: | ---: |
| 1,000 | 0.53 | 0.62 | +0.09 |
| 5,000 | 2.80 | 3.27 | +0.48 |
| 20,000 | 13.91 | 15.91 | +2.00 |

Against the 4 us it takes to submit, sort and batch a sprite, that is about
2.5%. A scene whose materials draw beyond a sprite's own box can set
`cull_sprites = False`.

### Things with rules of their own — milliseconds a frame

`tools/table_probe.py` runs one small game two ways: an entity for each thing,
or a row of a `Table`. Each thing flies, swerves by its kind, ages, dies and is
replaced, bounces off 90 stones, and is removed when it meets the player. All
are on screen, turned and tinted. *Rules* is a tick; *draw* is from the scene's
`render` to the hand-over to the GPU. Medians, WSL2, CPython 3.12, release
build, 2026-12-22:

| Things | Rules, entities | Rules, table | Draw, entities | Draw, table | Whole frame |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 100 | 0.42 | 0.40 | 0.35 | 0.09 | 1.6x |
| 1,000 | 1.92 | 0.57 | 2.84 | 0.15 | 6.6x |
| 5,000 | 10.30 | 1.15 | 18.75 | 0.39 | 19x |
| 10,000 | 20.98 | 1.93 | 41.50 | 0.70 | 24x |
| 30,000 | 62.62 | 4.94 | 119.04 | 1.98 | 26x |

So entities fit a 60 Hz frame up to about 2,500 of these, and a table past
30,000. At 100 the rules cost the same, and a loop is easier to read. Making
10,000 takes 159 ms as entities and 0.5 ms as rows.

The parts, at 10,000 rows, in milliseconds:

| | |
| --- | ---: |
| `position += velocity * dt` | 0.02 |
| `near`, against one point | 0.05 |
| `near`, against 200 points | 0.26 |
| `near`, every row against every other, at 8 px | 2.2 |
| Placing the rows on screen | 0.33 |
| Handing them to the GPU as native rows | 0.47 |
| Handing them over as a `RenderBatch` of lists | 5.3 |

The last two are why the wgpu renderer takes a `RowBatch`.

`examples/boitata` at 10,000 embers: 2.7 ms a tick and 3.1 ms to draw, its 120
entities included. At 30,000: 7.7 and 4.2.

### Sprites from columns — milliseconds to build a frame

ADR 0008's deciding criterion: the CPU side of a 20,000-sprite frame, under
4 ms. The object side is everything between the components and the GPU's
instance list: `Scene.render`'s loop, `RenderSystem.submit`, the sort, the
`Batcher` and `WgpuRenderer.render_batch` into `NativeGpu.sprites`. The
columnar side is one `ColumnarSpriteRenderer.draw`, which reads the same fields
from columns and pushes the same instances (`tests/test_columnar_render.py`
compares the bytes). Rendering the frame is the same on both and left out.

Every sprite has a transform, a turn, a scale and a tint. Ten textures means
the texture changes on every sprite, which is the worst case for batching.
Best of seven, three fresh processes, WSL2, RTX 3050 through D3D12;
the code and its probe have since been removed (ADR 0008).

| Sprites | Textures | Objects | Columns | |
| ---: | ---: | ---: | ---: | ---: |
| 1,000 | 1 | 2.09 | 0.093 | 23x |
| 5,000 | 1 | 11.42 | 0.415 | 28x |
| 20,000 | 1 | 51.3–52.2 | **1.62–1.75** | **30–32x** |
| 1,000 | 10 | 5.34 | 0.113 | 47x |
| 5,000 | 10 | 29.46 | 0.531 | 55x |
| 20,000 | 10 | 156–170 | 2.00–2.06 | 76–83x |

**Criterion 1 is met:** 1.7 ms against the 4 ms bar. The object frame here is
larger than the 39.9 ms "CPU frame" above because that one stops at the
batches, and this one includes the scene's component reads and the hand-over
to `NativeGpu.sprites`.

**What it is worth today: nothing measured.** No demo and not Reclaimer draws
sprites through `Scene.render`, so this path is not on any of their frames.
`tools/frame_probe.py` runs each demo headlessly, uncapped, under the
`FrameProfiler`. Means over 300 frames after a 60-frame warm-up, in
milliseconds, WSL2 on the GL adapter:

| Demo | Work | Fixed | Update | Render | Sprites through `Scene.render` |
| --- | ---: | ---: | ---: | ---: | ---: |
| net_horde | 16.18 | 2.34 | 0.07 | 13.70 | 0 |
| guara_falcao | 35.51 | 0.07 | 0.15 | 35.21 | 0 |
| tamandua_murundus | 44.62 | 0.31 | 1.18 | 43.00 | 0 |
| true_coral | 46.07 | 0.14 | 0.37 | 45.47 | 0 |
| vinagre_matilha | 13.41 | 0.44 | 0.17 | 12.71 | 0 |

The render phase is native GPU work (`end_frame`, `present`, fullscreen
effects), not Python. Wiring columns into `EntityManager` is postponed until
a game draws thousands of sprites this way; see ADR 0008.

---

## Rendering, GL side

Machine-dependent — see the caveat at the top. Recorded because the *split*
between Python and GPU work is itself informative.

### Many primitives in one call -- milliseconds to hand them over

`WgpuRenderer.draw_rect` once per rectangle, against `draw_rects` with one
array, on an offscreen 1280x720 wgpu frame, best of 30. Only the time to
hand the primitives to the frame is counted; the GPU work is the same
either way. "Building" includes filling a fresh float32 array from
positions the game already holds, which is the realistic case.

| Rectangles | One call each | One array | One array, building it |
| ---: | ---: | ---: | ---: |
| 400 | 0.106 | 0.021 (5.2x) | 0.041 (2.6x) |
| 4000 | 1.037 | 0.114 (9.1x) | 0.176 (5.9x) |

The per-call figure, 0.26 us a rectangle here, is the cost
`next_engine_plan.md` measured at 0.4 us on native Windows. A batch row
runs the same native drawing code as a `draw_rect` call, which is why the
frames are byte-identical (`tests/test_graphics_primitive_arrays.py`).

### Instanced sprite draw — milliseconds

All on the transform path, so the pack column is genuinely a *component* of
the end-to-end column rather than a figure from a different code path.

| Sprites | End-to-end | …of which: instance pack | Pack share | Pack, as a row loop |
| ---: | ---: | ---: | ---: | ---: |
| 1000 | 1.86 | 0.40 | 21% | 0.85 |
| 5000 | 3.33 | 1.99 | 60% | 4.46 |
| 20000 | 11.62 | 8.07 | **69%** | 17.47 |

**The Python pack still dominates at scale, but it no longer runs a row at a
time.** The last column is the row loop the path used to run, measured at the
same widths for comparison: filling the instance array with numpy column writes
instead is about 2.2× faster at 20000, and that alone took the whole
20,000-sprite draw from roughly 16 ms to 11.6 ms. The pack's *share* fell from
four fifths to a bit over two thirds — it is still where the time is, so
anything further done to this path should still be aimed at it, and the
remaining cost is dominated by turning Python lists of tuples into arrays.

### `draw_text` — milliseconds per frame, 20 strings

*(On the ModernGL backend, since retired. The wgpu backend's text is in [What a
frame keeps](#what-a-frame-keeps-milliseconds-a-frame).)*

`draw_text` rasterises a string with `pygame.font` and uploads it as a GL
texture. It used to release that texture at the end of the call, reasoning that
"a fresh piece of text has nothing to reuse anyway" -- true of a string seen
once, and wrong about what actually calls it. `FloatingText` redraws the same
damage numbers every frame for the life of the entry, and the debug overlays
redraw whole static panels, so the common case was twenty uploads and twenty
frees per frame for pixels identical to the previous frame's.

Real GL, standalone context, min of 5 rounds of 120 frames:

| 20 strings per frame | released per call | cached |
| --- | --- | --- |
| the same 20 strings each frame | 9.98 | **1.03** |
| 20 brand-new strings each frame | **11.10** | 16.44 |

The steady-state case is where the engine actually lives, and it gives back
**9 ms of a 16.7 ms frame**.

The second row is the honest cost, and it is not the bound's fault -- it
measures the same at a limit of 32, 64, 128 and 256. Releasing inside the call
meant the driver freed a block and immediately allocated one the same size, over
and over, which an allocator handles about as well as it handles anything.
Caching decouples the two: a miss allocates a new texture while freeing one from
hundreds of frames ago, and the reuse is gone. So text that never repeats pays
~45% more than it did.

That is accepted rather than solved. Twenty entirely new strings every frame
already cost 11 ms before this change -- two thirds of the frame -- so it was
not a case anything could ship with, and the shape that *is* shipped is the
first row. A string that changes every frame on its own (an FPS counter) is one
miss, not twenty.

Two limitations worth knowing: the cache is bounded by **entry count, not
bytes**, so 256 long strings hold more than 256 short ones; and these textures
are the renderer's own, outside `ResourceManager`, so they do not count towards
its cache budget.

### The UI overlay — milliseconds per frame, and why the HUD does not matter

*(Measured on the ModernGL backend, since retired; the wgpu UI renderer draws
widgets as primitives and has no such upload.)* The ModernGL UI renderer was a hybrid. Every widget is rasterised by pygame onto
an offscreen surface, and `present()` uploads that whole surface as a texture
and composites it as a fullscreen quad. So the cost of a UI frame is set by the
**window area**, not by what the UI drew.

That is not a figure of speech. One `draw_text` in the corner and a
forty-nine-primitive HUD — panels, bars, an eight-slot item belt, a minimap,
a six-line stat block — cost the same, because the rasterising is the part that
scales with content and the rasterising is 3% of it:

| 1280x720 | one label | a full HUD (49 primitives) |
| --- | --- | --- |
| rasterise the widgets | 0.006 | 0.330 |
| everything else | 10.9 | 9.8 |

Real GL, standalone context, `pytest-benchmark` minimum. The machine is a
3050 behind Mesa-on-D3D12, so the upload number is a driver number and will
differ by an order of magnitude elsewhere; the CPU numbers below transfer.

**Where the frame went, before and after:**

| Whole UI frame, ms | 1280x720 | 1920x1080 |
| --- | --- | --- |
| before | 10.1 | 26.7 |
| after | **5.8** | **12-14** |
| | *43% faster* | *~50% faster* |

The 1080p figure is a range because it is: repeated runs on this machine land
between 11.6 and 13.8 ms, where the 720p one holds to within 5%. Reported as
measured rather than as the prettiest run.

Two full-surface CPU copies stood in front of the upload, and neither was
buying anything:

- `pygame.transform.flip`, to turn the surface upside down for OpenGL. The
  quad's `v` coordinate now runs 1 at the bottom of the screen instead, so the
  sampler does it for nothing.
- `pygame.image.tobytes(surface, "RGBA")`, to normalise the surface's pixels.
  A 32-bit pygame surface is already a contiguous block of B,G,R,A pixels with
  no row padding, so `present()` hands GL the surface's own memory and sets the
  texture's swizzle to `BGRA`. The texture unit reorders for free.

| Measured alone, ms | 1280x720 | 1920x1080 |
| --- | --- | --- |
| the two CPU copies | 3.4 | 12.7 |
| the raw upload that remains | 5.8 | 12.5 |

The copies are the portable half — same cost on any machine with the same pixel
count. The end-to-end saving (4.3 ms at 720p) is a little larger than the copies
measured alone, because the old path also allocated a flipped `Surface` and a
`bytes` object every frame.

**What is left is the upload itself, and only instancing removes it.** At 720p
a UI frame still costs 5.8 ms whether it draws one label or a HUD — a third of
a 16.7 ms budget, bought by an FPS counter. Drawing the primitives as instanced
SDF shapes instead would make the cost proportional to the UI, but the shape
shader (`shaders/shape.frag`) has no rounded-rect and no polygon SDF today,
while `border_radius` has 30 live call sites in this repository. That is
workstream W16 proper, tracked as
[#334](https://github.com/Wedeueis/pyguara/issues/334) rather than guessed at.
It also carries a decision that is not an engineering one: pygame's rasteriser
and an SDF shader disagree about antialiasing, rounded corners and line caps,
so every shipped HUD would change slightly.

### Instance layout width

Packing and uploading 20000 instances, at each width the layout has had:

| Floats per instance | Time |
| ---: | ---: |
| 7 (position and transform only) | 9.29 ms |
| 11 (with a per-instance tint) | 9.72 ms |
| 15 (with an atlas UV rect) | 9.85 ms |

**A few percent per widening, and the steps are small enough that the 11→15 one
lands inside run-to-run noise about as often as not** — measured across repeats
it ranged from 0.07 ms to 0.44 ms, against a standard deviation of roughly
0.15–0.39 ms. The ordering is consistent; the size of each gap is not.

That is why the GL sprite path carries both the tint and the UV rect
unconditionally, rather than keeping extra shader programs for batches that
want neither — a plain sprite broadcasts white into the four colour columns
and `(0,0)`/`(1,1)` into the four UV columns, which is free once the pack is
vectorised. A uniform would instead force a per-batch state change, which for
the UV rect would defeat the entire purpose: an atlas exists so that sprites
with *different* regions share one draw call.

The bytes uploaded are 1.2 MB per frame at 20,000 sprites.

### The present copy -- microseconds a frame

`NativeGpu` draws every frame offscreen, and `present` copies it to the
window with one full-screen triangle. `tools/present_copy_probe.py`
measures that work with no window: the same full-screen pass, run N times
a frame over hashed noise, with the cost of one read from the slope.
2026-11-19.

| Adapter | 1920x1080 | 2560x1440 |
| --- | ---: | ---: |
| RTX 3050, Mesa GL over D3D12 | 94 | 152 |
| llvmpipe, 12 threads | 1,580 | 2,970 |

On the RTX 3050 it is 0.6% of a 60 Hz frame at 1080p and 0.9% at 1440p.
It reads and writes the frame once, about 16.6 MB at 1080p, so it is
bound by memory bandwidth: the GPU figure is about 175 GB/s. An
integrated GPU sharing dual-channel DDR4 (about 50 GB/s) would take
roughly 0.4 ms and 0.7 ms; that is an estimate, not yet measured on one.
A flat-coloured frame measured half as much on the RTX, because the GPU
compresses it, so the probe copies noise.

Rendering straight into the window's texture would save this copy on a
frame with no readback. It has not been done: under 1% of the frame on a
discrete GPU, and an estimated 2 to 4% on an integrated one. On a
software adapter it is 10 to 18%, which would matter if a software
renderer ever became the fallback for a machine with no GPU.

---

### Shadows -- milliseconds a frame, on the CPU

Working out how far each light reaches, in Rust, for lights of radius 300 and
square occluders of 32 pixels scattered over 1920x1080, 2,048 directions a
light. Without a `LightOccluder` in the scene none of it runs. Median of 30,
2026-12-22.

| Lights | Occluders | ms |
| --- | --- | --- |
| 8 | 50 | 0.20 |
| 8 | 500 | 0.69 |
| 32 | 500 | 2.7 |
| 32 | 2,000 | 9.2 |

Following the occluders costs 0.02 ms a frame for 50 and 1.2 ms for 2,000. A
map's solid tiles are merged into a few rectangles first, so a room is tens of
occluders. The GPU reads the result 13 times for each pixel a shadowed light
covers, and twice where the light has no width; that part was not measured.

Working the rows out no longer holds the GIL, keeps the directions it looks in
from one call to the next, and is shared among threads from 10,000 lights times
occluders. Lights off the screen, and occluders none of them reaches, are left
out first. Milliseconds, 12 cores, median of 30, 2026-12-24:

| | Before | After |
| --- | ---: | ---: |
| 100 occluders, 10 lights | 0.19 | 0.24 |
| 1,000 occluders, 50 lights | 3.9 | 1.5 |
| 5,000 occluders, 100 lights | 34.4 | 6.5 |
| Following 2,000 occluders | 2.7 | 1.5 |

### What a frame keeps -- milliseconds a frame

The wgpu frame made a buffer and a bind group for each material, pass, mesh and
instanced draw, a texture for each new string, and freed them all after the
frame. It now gathers a frame's uniforms and geometry in memory and writes each
kind once into a buffer it keeps, and keeps the bind groups by what they bind.
Glyphs are packed into shared textures. 1920x1080, offscreen, building the frame
and submitting it, median of 55, on an RTX 3050 through WSLg's OpenGL driver,
which is slow to make things. 2026-12-24.

| | Before | After | Draws before | After |
| --- | ---: | ---: | ---: | ---: |
| 200 labels, the same every frame | 4.2 | 4.0 | 200 | 1 |
| 200 labels, new every frame | 426 | 2.8 | 200 | 1 |
| 200 panels with a label on each | 5.4 | 4.5 | 400 | 1 |
| 500 sprites, a material's uniforms for each | 790 | 7.8 | 500 | 500 |
| 500 sprites, a material set alike for each | 784 | 3.9 | 500 | 1 |
| 50 shadowed lights | 14.7 | 4.2 | 1 | 1 |
| Bloom, with reading the screen back | 27.4 | 8.8 | 6 | 6 |
| Reading the screen back alone | 10.4 | 8.6 | | |

A shape samples no texture, so it goes in the same draw as the text or sprite
beside it. A fixed label costs a little more to build than when it was one
quad, 0.6 ms for 200 instead of 0.3. Measuring 200 labels went from 3.6 to
0.3 ms: kerning is kept for each pair of characters.

Bloom's threshold and blur run at half the width and height, on a quarter of
the pixels. The table does not say how much of its gain that is: most of the
time before went to making buffers.

### Grouping textures at equal depth -- milliseconds a frame

`RenderQueue.sort` also groups by texture where the depth is equal. Sorting,
batching, drawing and submitting, median of 15, same machine, 2026-12-24:

| Sprites | Depths | Textures | Before | After | Batches before | After |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 20,000 | 200 | 8, mixed | 147.7 | 50.9 | 17,517 | 1,600 |
| 20,000 | 200 | 1 | 28.8 | 29.1 | 1 | 1 |
| 2,000 | 1 | 8, mixed | 13.7 | 5.3 | 1,769 | 8 |

The sort alone went from 8.3 to 11.4 ms for the first row.

## Trigger volumes

Finding the characters in 20 volumes, for characters moved without a body.
Before, a character without a body never set off a volume, so the time was
zero and so was the result. Milliseconds a tick, 2026-12-22.

| Characters | ms |
| --- | --- |
| 0 volumes, any number | 0 |
| 100 | 0.23 |
| 1,000 | 1.9 |
| 5,000 | 10.5 |

## Resource loading, and the GIL

What decides the shape of asynchronous loading here. `pygame-ce` decodes
images in SDL with the GIL **released**; `json` parses with it **held**. So
"load assets on a worker thread" is right for one and a pessimisation for
the other, and the difference is measured rather than assumed.

Per item, 24 items, 4 worker threads, CPython 3.12.10 (a standard GIL
build -- `Py_GIL_DISABLED` is unset), 12 logical CPUs:

| Operation | Sequential | 4 threads | Speed-up | GIL |
| --- | ---: | ---: | ---: | --- |
| `pygame.image.load`, 2356×1824 jpg | 30.87 ms | 10.58 ms | **2.92×** | released |
| `pygame.image.load`, 1024×1024 png | 6.91 ms | 2.05 ms | **3.37×** | released |
| …plus `convert_alpha` + `tobytes` | 15.12 ms | 7.93 ms | 1.91× | mostly released |
| `json.loads`, ~4k entries | 4.64 ms | 6.51 ms | **0.71×** | held |
| `open().read()`, 2.5 MB, page-cached | 0.17 ms | 0.84 ms | 0.20× | n/a |

Three things follow.

**One image decode can cost more than a frame.** 30.87 ms for a 2356×1824
jpg is nearly two 60 Hz frames, so a scene that loads a dozen textures on
entry stalls for a third of a second. This is the cost asynchronous loading
exists to move.

**Threading pays for image decode and costs for JSON.** 2.9–3.4× against
0.71×: offloading a GIL-holding parse adds contention and returns nothing,
so it finishes *slower* than doing it inline. A loader therefore opts in to
threaded decode rather than getting it by default.

**`asyncio` is the wrong tool for this problem.** It overlaps I/O *waits*,
and there is no wait here worth overlapping -- reading 2.5 MB costs 0.17 ms
while decoding it costs 30.87 ms. The expense is CPU, which an event loop
cannot parallelise on a GIL build; it would also mean running an event loop
inside a synchronous frame loop. A thread pool for the phases that release
the GIL, plus a time-budgeted main-thread pump for everything else, is what
the measurements support.

The last row measures thread-pool overhead, not disk: 2.5 MB out of the
page cache costs 0.17 ms, less than the ~0.7 ms it takes to hand the work
to a pool. Quoted so nobody reads it as "file I/O does not parallelise".

## Atlas packing

`pyguara atlas` packs with a skyline by default: each sprite drops to where
its top lands lowest. It replaced shelf packing, which laid rows as tall as
their first sprite and is still `--packer shelf`. Seeded sprite sets, sizes
including padding, sorted tallest first as the generator sorts them. Each
cell is pages used, how full the pages are (the last page measured by the
box its sprites fill, which is what `--fit tight` writes), and the best of
three runs. Intel i5-10400F, CPython 3.12:

| Sprites | Packer | 256×256 pages | 512×512 pages | 1024×1024 pages |
| --- | --- | --- | --- | --- |
| 400 mixed, 12-100 px | shelf | 24, 78.5%, 0.2 ms | 5, 93.0%, 0.3 ms | 2, 94.8%, 0.3 ms |
| | skyline | **21**, 91.0%, 7.2 ms | 5, 92.9%, 4.6 ms | 2, 94.0%, 4.1 ms |
| 300 tiles of 36 px, 80 wider or taller | shelf | 12, 84.1%, 0.2 ms | 3, 89.6%, 0.3 ms | 1, 92.0%, 0.3 ms |
| | skyline | **11**, 93.6%, 1.9 ms | 3, 94.2%, 1.3 ms | 1, 96.8%, 1.2 ms |
| 300 tall and thin | shelf | 8, 85.6%, 0.2 ms | 2, 84.4%, 0.2 ms | 1, 83.5%, 0.2 ms |
| | skyline | 8, 90.3%, 5.2 ms | 2, 92.9%, 5.2 ms | 1, 88.1%, 7.5 ms |
| 400, half wide and half tall | shelf | 17, 73.1%, 0.3 ms | 4, 82.0%, 0.3 ms | 1, 85.8%, 0.4 ms |
| | skyline | **15**, 83.6%, 18.0 ms | 4, 86.9%, 13.0 ms | 1, 90.7%, 8.4 ms |
| 3000 mixed, 12-68 px | shelf | 86, 86.8%, 2.3 ms | 20, 93.6%, 2.8 ms | 5, 96.7%, 3.4 ms |
| | skyline | **80**, 93.7%, 87.1 ms | 20, 95.1%, 38.8 ms | 5, 97.4%, 18.7 ms |

The skyline never needs more pages, needs up to an eighth fewer when pages are
small, and fills the last page better in all but two cells, where it is
within 1%. It costs milliseconds where shelves cost fractions of one, but
under 90 ms for 3000 sprites is small beside writing the pages out.

MaxRects (best short side fit) was measured on the same sets and not
kept. It saved a page or two on 256-pixel pages, but filled a cropped
last page worst of the three (61% on the tiles at 1024) and took up to
1.4 s for 400 sprites, from pruning its overlapping free rectangles.

## The garbage collector

CPython's cycle collector runs a **full** collection now and then, and a full
collection walks every container object in the process: every module, class,
function, asset, component and system. Nearly all of those were made while
loading and stay alive until the scene ends, so the walk finds nothing and
still costs a frame.

Measured on Reclaimer's host (four players, three of them guests over a
simulated network, 50 enemies), about 80,000 tracked objects, 1200 ticks:

| | Full collections | 95th percentile | 99th percentile | Worst tick |
| --- | ---: | ---: | ---: | ---: |
| Left alone | 21 | 6.2 ms | 18.8 ms | 25.2 ms |
| Frozen once the room had loaded | 22 | 5.5 ms | 6.9 ms | 9.3 ms |
| Frozen mid-fight | 22 | 5.2 ms | 6.7 ms | 7.8 ms |

Left alone, every tick over 15 ms in that room was a full collection: about
one every 0.8 s, each adding 15 to 20 ms. Freezing doesn't make collections
rarer, it makes them cheap, because what was frozen is no longer walked.
Freezing once the room had loaded did nearly as well as freezing mid-fight,
since what a game makes during play is a small part of what it holds.

So the application does it for you: `PerformanceConfig.freeze_on_scene_change`
(on by default) runs `pyguara.application.memory.settle_memory()` after the
first frame of any new set of scenes. That unfreezes what it froze last time,
runs one full collection, which frees the cycles the old scene left, and
freezes what's left. The unfreeze matters: a cycle among frozen objects is
never collected while frozen, so freezing alone would keep every scene's
cyclic garbage forever.

The engine sees scene changes and nothing else. A game that loads more
inside a running scene, such as a level built on demand or a world that
arrives over the network, calls `settle_memory()` itself once the load is done.

## `Vector2` in Rust

`Vector2` moved from a `pymunk.Vec2d` subclass to a class in the native
extension (roadmap 6f), measured 2026-11-18 on the same machine and
interpreter, main against the branch. It holds its components both as `f64`,
for arithmetic, and as the Python floats `x` and `y` return, so a read hands
back an existing object as a tuple field does.

### One operation -- nanoseconds, best of seven

| Operation | pymunk subclass | Rust | |
| --- | ---: | ---: | ---: |
| `Vector2(x, y)` | 226 | 122 | 1.9x |
| `a + b` | 279 | 84 | 3.3x |
| `a * 2.0` | 262 | 94 | 2.8x |
| `a / 2.0` | 275 | 89 | 3.1x |
| `a.x` | 21 | 13 | 1.6x |
| `x, y = a` | 42 | 72 | **0.6x** |
| `a.length` | 128 | 35 | 3.7x |
| `a.normalize()` | 361 | 81 | 4.5x |
| `a.distance_to(b)` | 335 | 44 | 7.6x |
| `a.dot(b)` | 223 | 41 | 5.4x |
| `a.lerp(b, 0.5)` | 408 | 96 | 4.2x |
| `a == b` | 24 | 21 | 1.1x |
| `hash(a)` | 51 | 52 | 1.0x |

**Unpacking is the one thing that got slower.** A tuple unpacks without a
call; anything else goes through `__iter__`. In a loop that runs per entity,
read `v.x` and `v.y`, which are now the fastest way in. Indexing, `v[0]`, is
about 15% slower than a tuple's for the same reason.

Two designs were measured and dropped on the way. With `f64` fields and PyO3
getters, `a.x` cost 33 ns and the CPU render sweeps lost 20-35%; with
`double` member descriptors it cost 31 ns, because each read allocates a
float. Holding the float objects is what made reads cheaper than a tuple's.

### Whole sweeps -- milliseconds, best of two fresh processes each

| Sweep | pymunk subclass | Rust | |
| --- | ---: | ---: | ---: |
| `FlockingSystem`, 1000 agents, native | 1.66 | 1.25 | 1.33x |
| `FlockingSystem`, 3000 agents, native | 5.22 | 4.28 | 1.22x |
| `FlockingSystem`, 1000 agents, Python | 12.54 | 9.91 | 1.27x |
| `Batcher`, 20000 sprites, one texture | 8.69 | 6.61 | 1.31x |
| CPU frame, 5000 sprites | 9.10 | 8.67 | 1.05x |
| CPU frame, 20000 sprites | 40.53 | 39.91 | 1.02x |
| Render submission, 20000 | 22.68 | 22.39 | 1.01x |
| `RenderQueue.sort`, 8000 | 3.65 | 3.58 | 1.02x |
| `SpatialHash.query_radius`, 10000, native | 4.06 | 3.78 | 1.07x |
| Swept character probe, 50 | 46.99 | 44.03 | 1.07x |
| Flow field recompute, 96, Python | 51.26 | 50.92 | 1.01x |

Nothing is slower measured this way. **Run inside one long pytest session,
several rows read 10-20% slower instead**, sort among them, which touches no
vector: main ran its sort in 2.87 ms there against 3.65 ms in a fresh
process, so what moved is the state earlier benchmarks leave behind, not the
sort. Compare these numbers process by process.

---

## Work repeated every tick

Medians of 30 to 200 runs on 12 cores, 2026-12-24. Milliseconds, for the whole
row's work each time.

| | Before | After | What changed |
| --- | ---: | ---: | --- |
| 100 `SpatialHash` queries by the origin, after 19,000 of 20,000 keys were removed | 2.09 | 0.04 | A freed slot is in no bucket. They were all in the origin's |
| `SpatialIndexSystem`, 2,000 entities standing still, and one query | 0.89 | 0.71 | Only what changed is inserted, so the grid is not built again |
| `Table` of 50,000: remove 1,000 and add 1,000 | 0.85 | 0.31 | Rows are gathered into a second set of arrays, and the room is kept |
| `near`, 5 questions of 100 centres about 50,000 points | 5.9 | 1.5 | `Points` are read and indexed once |
| Drawing 5,000 sparks | 4.2 | 0.18 | The rows go to the GPU without a Python value for each |
| Drawing 5,000 particles | 2.4 | 0.35 | Likewise, as a table's rows do |
| `RapierEngine.raycast` through 50 bodies, 100 times | 4.9 | 0.18 | The nearest hit is looked for, not all of them |
| `render_pose` of 1,000 transforms at rest, two parents up | 1.37 | 0.19 | It is the cached world transform |
| `render_pose` of the same, their root moving | 1.53 | 1.61 | |
| `get_components` of a registered pair, 5,000 entities | 2.47 | 0.97 | It reads the cached query, and builds its tuples from lists |
| `ease()`, 10,000 times | 49 | 4.8 | The table of curves is made once |
| 100 one-shot handlers fired among 5,000 others | 10.9 | 0.04 | A handler knows what it was subscribed to |
| Measuring and drawing 200 `Label`s | 2.36 | 1.78 | The renderer remembers a string's size |

Updating 5,000 sparks went from 0.013 to 0.025 ms, and 5,000 particles from
0.031 to 0.034: a step may be of any length now, and costs a little more.
`Transform` takes 312 bytes instead of 336, and `Entity` 533 instead of 558.

## Music, streamed

Four stereo stems of four minutes at 48 kHz, 44 MB each as WAV and already in
the file cache, started with `play_music_layers`. 2026-12-24.

| | Before | After |
| --- | ---: | ---: |
| The call, on the frame | 1,593 ms | 0.2 ms |
| Until it is heard | 2,010 ms | 2 ms |
| Memory held while it plays | 353 MB | 3 MB |
| CPU while it plays | 0.24% | 0.90% |

Every stem was read on the frame and decoded whole into floats. Now a thread for
the track opens the files itself and keeps a second of it in a ring. The CPU is
what decoding costs, spread over the piece instead of paid before it.

## Smaller measurements

Figures that used to live in docstrings and comments, kept here because each
explains a choice in the code.

| What | Measured | The choice it explains |
| --- | --- | --- |
| `Vector2.__add__` against adding two floats | 452 ns against 69 ns (6.5x) on the pymunk-based class; 84 ns against 69 ns on the Rust one | `flock_force` and `Batcher` do their inner-loop arithmetic on floats and build a `Vector2` only at the boundary |
| `Vector2.int_tuple` and `to_int_tuple()`, 2026-12-24 | 588 ns and 482 ns through `builtins`; 59 ns and 57 ns now | A whole number a float holds exactly is made an `int` directly; `int()` is called only for the rest |
| Uploading a 96x96 grid's walls and weights to the native flow field | 0.18 ms, against a 1.36 ms recompute | `FlowFieldService` uploads the whole graph when its contents change, with no incremental path |
| A circular wipe's cover at 1280x720, as a fan of 68 quads | 1.04 ms, with every seam blended twice under a translucent cover | `circular_cover_points` returns one self-touching polygon: 0.3 ms, and no seams |
| The same cover as two scanline rectangles per row | 1,440 draw calls; 2.62 ms opaque, 5.89 ms translucent | As above |
| `EntityManager.create_entities(20000)` against a `create_entity()` loop | 1.06x, within noise; an inlined copy of the registration measured 1.21x | `create_entities` goes through `add_entity()`; it is a convenience, not a fast path |
| Spawning 4,000 entities with one cached query registered, before `QueryCache` stopped copying its result set per component added | 214 ms, against 40 ms with no cached query | The cache updates in place |
| `RenderSystem.submit` of 20,000 sprites, before and after it honoured `Sprite.flip_x`/`flip_y` | 21.3-21.9 ms before, 22.5-23.3 ms after (about 0.05 us a sprite); 25.9-27.0 ms when every sprite is flipped | A flip becomes a negative scale in `submit`, so no backend needs a second flag; an unflipped sprite pays only the two reads |
| `RenderSystem.submit` of 20,000 plain sprites, before and after it took images of an atlas, 2026-12-22 | 23.9-25.1 ms before, 25.3-25.7 ms after (about 0.04 us a sprite); 25.8-26.5 ms when every sprite shows one, 34.4-35.1 ms when each is trimmed | The check is on the exact type: `isinstance` against an abstract class took it to 31.5-31.9 ms |
| A pool of 700 entities each carrying a `FlockingAgent`, all matching queries while idle, in `examples/tamandua_murundus` | about 18 frames per second, against about 60 once idle entities were disabled | `EntityPool` disables an idle entity, so it matches no query |
| A Python flocking tick at 1,000 agents, with the Python spatial index and with the native one | 16.6 ms against 9.8 ms | `FlockingSystem`'s Python path still pins its index to `accelerate=False`, so the Python path is Python throughout |
| `FlowFieldService.vector_at` in Python | 3.27 us, 97% of it four `Vector2` operations | The native path answers the whole lookup in one call |
| The frame profiler, recording one frame (seven timestamps), 2026-11-16 | 2.2 us, against nothing when it is off | It can stay on in a shipped build: 0.013% of a 60 Hz frame |
| The frame profiler's overlay, summarising 120 frames and laying out its rows every frame, before the summary was cached | 157 us a frame | The overlay shows one summary for 15 frames: 33 us a frame, before the renderer's own cost for the text |
| The native mixer rendering 735 frames (one 60 Hz frame) of 32 looping voices and a music track, before and after layers and ducking, 2026-11-25 | 127 us before; 150 us with a scratch buffer and a level ramp on every frame of every voice; 135-137 us as shipped | With nothing ducking, music mixes straight into the output, and a steady layer level is folded into the voice's gains once per render. A ramp runs per frame only while it is moving |
| The same 32 voices with no music, the mixer behind one lock before and split into two halves after, 2026-12-24 | 138.9 us before, 106.7 us after | The seam of a loop is worked out once a wrap, not once a frame |
| Moving 32 playing sounds (`set_sound_mix` each) while the mixer runs on its own clock, 2026-12-24 | median 49 us before and 51 us after; 1 in 1000 above 186 us before, 118 us after | The game no longer waits for a block to finish mixing, nor the mixer for the game |
| `CoroutineManager.update` with 100, 1,000 and 5,000 sequences waiting, 2026-12-24 | 0.14, 9.7 and 236 ms before; 0.05, 0.46 and 2.4 ms after | Sequences are held in a dict and flagged when stopped, so none is searched for in a list |
| `FlowFieldService.recompute` at 96x96 and 256x256, before and after the field counted the step to a neighbour and not only its cost, 2026-12-24 | 1.49 and 11.1 ms before, 1.65 and 12.0 ms after | The path a crowd follows is the one the cost map priced |

## What the test suite guarantees

`tests/performance/` runs in two tiers, and they exist for different reasons.

**Guards** (`-m "performance and not slow"`, ~3 s) assert a **complexity
class**, never a wall-clock time. Each measures the same operation at N and at a
multiple of N in the same process, and asserts the ratio between them. That
cancels machine speed out entirely, which is what makes them safe on a shared CI
runner: a laptop, a loaded container and a CI box all agree that a linear
algorithm costs roughly 4× for 4× the work, even while disagreeing about every
absolute number involved. They catch a change of complexity class — the kind of
regression that is invisible in review and fatal at scale — and deliberately do
not catch a 2× constant-factor slowdown.

**Sweeps** (`-m "performance and slow"`) assert nothing. They are
`pytest-benchmark` runs at sizes too large for CI, and their only job is to
produce the tables above.

Neither tier should ever run under coverage. Tracing every line costs more than
the code being timed and turns every measurement into noise; both `make`
targets pass `--no-cov`.

A machine with no GL context skips the GL tier rather than failing it.
