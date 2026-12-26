# Game Design Document: *Tamanduá: O Guardião dos Murundus*

**Genre:** Horde Survivor / Density Showcase
**Theme:** A cerrado clearing between dusk and dawn

This describes the demo as it is. Two kinds of number in it are measurements with a
date, and are left as they were taken: the frame times in §2.3 and §10.

---

## 1. Executive Summary

### 1.1 Logline

A giant anteater holds one clearing from dusk to dawn while the cerrado's
insect life rises against it. The termite mounds — *murundus* — are what feed
the swarm. Break one and the tide thins. Survive to first light.

### 1.2 The "Meta" Pitch

Every feature below is there to show one of these. §9 lists what was cut for showing
none of them.

| Engine capability | Where it lives | What the demo does with it |
| --- | --- | --- |
| **Per-instance sprite tint** | `RenderBatch.colors` in `graphics/types.py` | One neutral insect texture, N colours, **one draw call**. Dull brown at dusk, bioluminescent at midnight. |
| **Ambient day/night cycle** | `graphics/lighting/cycle.py` | `AmbientCycle` drives the run's phases and resolves at dawn. One loop of the cycle **is** one run. |
| **Light type, cone and flicker** | `graphics/lighting/` | The anteater carries a `SPOT` light, the cone it reads the clearing by. Murundus glow with `flicker_enabled`. |
| **The progression kit** | `kits/progression/` | Killed insects drop XP motes, `Magnet` pulls them in, and a level freezes the run and offers 1-of-3 cards. |
| **Pooled entities** | `ecs/pool.py` | Seven hundred insects made once. An idle one is disabled, so it matches no query and costs nothing (§10.2). |

It also uses flocking (`ai/flocking_system.py`), the shared `SpatialHash`, and the UI's
focus ring for the upgrade pick.

**The climax is a density climax, not a boss.** §9.

---

## 2. Gameplay Mechanics

### 2.1 Core loop

**240 seconds**, one clearing, four named phases resolving at dawn. One loop of
the `AmbientCycle` is the whole run, so a single number drives the light, the
swarm's tint and the spawn rate and they cannot drift apart.

| Phase | Cycle | Ambient | Releases per feed |
| --- | ---: | ---: | ---: |
| ANOITECER | 0.00 | 0.66 → 0.40 | 1 |
| NOITE | 0.30 | 0.40 → 0.20 | 2 |
| NOITE FECHADA | 0.55 | 0.20 → 0.14 | 3 |
| REVOADA | 0.75 | 0.14 → 0.11 | 4 |
| AMANHECER | 0.88 | first light | 0 |

The phases are aligned to the *light*, not spaced evenly: the peak-density phase
has to sit in the darkest stretch.

The run stops at cycle phase **0.98**, not 1.0. A cycle is a ring — let it reach
1.0 and it is back at phase 0, which is dusk.

### 2.2 The anteater

| Input | Action |
| --- | --- |
| `WASD` / arrows | Move |
| *(automatic)* | **The tongue** auto-lashes the nearest insect in an arc in front of the anteater, on a cooldown |
| `A`/`D`, `Tab`, `Enter` | Pick an upgrade while the run is frozen |

The tongue is `Hitbox`-shaped in spirit but simpler in fact: a cooldown, an arc
test, and a `SpatialHash` radius query for candidates.

### 2.3 The swarm

**The hybrid split, as shipped:**

| Layer | Count | Flocks | Hittable | Costs |
| --- | ---: | --- | --- | --- |
| **Interactive** | `SWARM_CAP` = **700** | yes, `groups=3` | yes | flocking + batching |
| **Decorative** | 1,400 | no — cheap drift | no | batching only |

Both draw in **the same batch, through the same tint channel**. The decorative
layer is dimmed rather than recoloured: it is the same insects further away, and
a second hue would read as a second species.

**`SWARM_CAP` is measured**, in the real scene with every CPU-side system a frame runs,
and the decorative layer at shipping size:

| interactive | ms/frame (CPU) |
| ---: | ---: |
| 300 | 3.75 |
| 500 | 6.26 |
| **700** | **9.08** ← shipped |
| 900 | 12.73 |
| 1100 | 16.88 — over budget on CPU alone |

Measured on WSL2 · Mesa 23.2.1 over D3D12 · RTX 3050 · CPython 3.12 · 2026-09-14, when
flocking was still Python. It is Rust now, so these are upper bounds, and the cap was
not raised. For a crowd of thousands, use the engine's `Swarm`, as
[`correicao`](../correicao/DESIGN.md) does.

### 2.4 Murundus

Five mounds, fixed positions, each a spawn anchor with a flickering
`LightSource`. Breaking one stops it feeding. They keep the swarm distributed
around anchors rather than collapsing onto the player — which is a performance
decision as much as a design one, since clumped flocking costs roughly three
times uniform at the same count.

### 2.5 Motes and cards

Killed insects drop XP motes (`Attracted`, pooled, cap 220). The anteater
carries a `Magnet` of radius **108** — deliberately **shorter than the tongue's
150**. Matching them made the magnet invisible: every kill landed inside the pull
radius, so every mote was collected on the frame it dropped and the genre's
signature mechanic never visibly happened.

**The level curve is measured.** A simulated run with the player orbiting the
clearing kills ~242 insects and collects ~236 of them. Against that yield:

| base | growth | levels reached |
| ---: | ---: | ---: |
| **14.0** | **1.28** | **8** ← shipped |
| 10.0 | 1.24 | 9 |
| 8.0 | 1.20 | 11 |
| 6.0 | 1.18 | 13 |

Eight, because the card table is seven: a run should offer about as many picks as
there are distinct things to pick. An idle player reaches level 2.

The same simulation: **242 kills still leaves 638 of 700 alive.** The player
cannot clear the clearing, which is the point of a density climax.

A level freezes the run and offers **1-of-3** from **seven flat upgrades**, two
thematic. Picked with the keyboard through `UIManager`'s focus ring.

---

## 3. Visual & Audio Aesthetic

### 3.1 Art style

**No sprite art ships.** Every texture is generated at runtime through
`TextureFactory.create_from_bytes` — the insect is one soft white blob, 8×8, and
the *tint* is what makes a thousand of them different colours. That keeps the
repo asset-free and makes the result legible: if the tint path broke, every
insect on screen would be that exact white.

### 3.2 Lighting and glow

`WorldPass → LightPass(f2) → CompositePass → PostProcessPass(Bloom, Vignette) → FinalPass`.
No heat haze — that is *Protocolo Bandeira*'s showcase. Bloom threshold **0.62**,
lower than Bandeira's 0.86, because the clearing spends the run dark and what has
to cross is a bioluminescent insect, not a muzzle flash.

**Insects are not lights** — but a tinted sprite cannot bloom unaided either. The
composite multiplies the world by the light map, so under a sub-1.0 ambient a
sprite comes out *darker* than it was drawn, however bright its tint. The flock
is bucketed into a fixed 3×2 grid instead: at most **six aggregate lights at cell
centroids**, weighted by density. Lighting cost stays independent of `SWARM_CAP`.

**No custom `BaseRenderPass`.**

### 3.3 Audio

None.

---

## 4. Technical Implementation

### 4.1 Module layout

| File | Responsibility |
| --- | --- |
| `scenes.py` | The run: setup, input, the frame, the pick |
| `swarm.py` | Pool, flocking, tint curve, `SWARM_CAP`, the pure `build_batch()` |
| `cerrado_fx.py` | Backdrop, light pool, the cycle, feedback, hit-stop |
| `render.py` | Draw calls and palette |
| `systems.py` | Mounds and the tongue |
| `motes.py` | Pooled XP motes |
| `upgrades.py` | The seven cards and what each does |
| `bootstrap.py` | The container and the render graph |
| `phases.py` | Run clock, phase table, glow curve |
| `upgrade_ui.py` | Card elements and layout |

### 4.2 `build_batch()` is pure

It takes the swarm's state and returns a `RenderBatch`, and touches nothing else. So the
tint can be tested exactly, on any machine and with no GPU: `tests/visual/`-style
snapshots hold the batch's own tint values at three points on the curve.

### 4.3 Run clock and spawn budget

`phases.py` owns both. `SpawnDirector` is not used: it runs a queue of waves on a clock
of its own, and here the time of day is the clock.

### 4.4 Testing

`tests/` covers the upgrades, the phases, the motes, the swarm, the clearing's rules and
the batch snapshots. None of it needs a GPU.

---

## 5. Level Design: "The Clearing"

A single bounded clearing, five mounds at fixed positions, soft bounds. No
scrolling world, no procgen. A bounded arena is what keeps the swarm on screen,
which is what makes a density showcase visible at all.

---

## 6. Cultural note

The *murundu* is real: the earth mounds that dot the Brazilian cerrado, many of
them built by termites over decades, standing above the seasonal flood line. The
tamanduá-bandeira that eats from them is the same animal *Protocolo Bandeira*
casts as a garbage collector. This demo puts it back in its own landscape.

---

## 7. Asset Requirements Checklist

- [x] **Textures:** none on disk. One 8×8 blob generated at runtime.
- [x] **Audio:** none.
- [x] **Fonts:** engine default.
- [x] **Shaders:** none game-local.

---

## 8. How to run it

```bash
uv run python examples/tamandua_murundus/main.py                      # a real window
uv run python tools/agent_view.py tamandua_murundus --frames 2000 --shot 1900
```

**A capture does not reach a level-up on its own.** `agent_view`'s `--press` is a tap
with no way to hold a key, so nothing steers the anteater to its food. To look at the
cards, raise `MOTE_VALUE` for the run.

---

## 9. Cut and deferred

None of these is built.

| Cut | Why |
| --- | --- |
| **The 3-phase Matriarca boss** | The largest piece of content in the plan, and none of it would be used again. |
| **Weapon evolution paths** | The mechanism exists (`Upgrade.requires` and `UpgradeRecord.taken`), so this would be content, not capability. |
| **Claw cleave, tail-sweep ultimate** | Both are the tongue with a different shape. |
| **12-minute run, six phases** | Run length is a balance problem, and a 12-minute run cannot be iterated on through frame captures. |
| **The synergy table** | Replaced by seven flat upgrades. |
| **Audio, meta-progression, sprite art** | None shows anything on the §1.2 list. |
| **Sun-angle shadows, normal-mapped terrain** | The clearing is lit from the ground, by the mounds and the cone. |

---

## 10. What building it taught

### 10.1 The graphics card can be the limit, not the CPU

The CPU table in §2.3 leaves about 7 ms of a frame at 700 insects, and on the machine
that took it the demo ran at roughly 47 frames a second, because three bloom blur passes
at 960×720 cost more than the swarm did. Quote the CPU side when quoting what the engine
can hold, as `docs/guides/performance.md` does.

### 10.2 A pooled entity has to be parked

`EntityPool` never destroys anything. If an idle entity kept matching queries, a pool of
700 insects would cost `FlockingSystem` all 700 every tick, and most when nearly all were
idle at one point: **103 ms a frame against 1.4 ms**, measured in one process with 20 of
700 in play. So the pool disables an idle entity (`set_entity_enabled`), and it keeps its
components and matches nothing. A pool of your own should do the same.

### 10.3 The HUD is drawn onto the finished frame

The clearing's ambient light falls to 0.11, and a HUD drawn into the world would be
multiplied by it. So the HUD and the cards are drawn with the world renderer past the
composite and the post stack. The cards are real `UIElement`s: they own the layout and
the focus, and `scenes.py` draws them. Widgets that draw themselves would do as well,
since the UI is drawn over the final image.
