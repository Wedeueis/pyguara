# Application Lifecycle

`pyguara.application` owns the game loop, the composition root that wires
everything together, and the shutdown sequence.

## The loop

`Application.run()` drives a **fixed-timestep loop with an accumulator**, so
physics behaves identically whatever the display framerate:

```
per frame:
  1. measure frame time, clamped to physics.max_frame_time
  2. poll input and system events
  3. drain the queued-event backlog  (once, under a time budget)
  4. while accumulator >= fixed_dt:  _fixed_update(fixed_dt)  (a few at most)
  5. _update(frame_time)
  6. _render()
```

**`_fixed_update(fixed_dt)`** may run several times in one frame, or none at
all. Anything that must be reproducible belongs here: physics, AI decisions,
collision response.

**`_update(dt)`** runs exactly once per frame, at display rate. Anything that
should look smooth belongs here: UI, tweens, particles, camera smoothing,
coroutines.

**`_render()`** computes `alpha` — how far the frame sits between the last two
fixed steps — and hands it to the scene so `Transform.interpolate` entities do
not visibly move at the physics rate.

### Why a slow frame does not catch up in full

A frame that takes longer than the work it schedules would add ever more fixed
updates to the next one — the "spiral of death". Two settings stop it:

| Setting | Default | What it bounds |
| --- | --- | --- |
| `physics.max_frame_time` | 0.25 s | How much time one frame can add |
| `physics.max_steps_per_frame` | 5 | How many fixed updates one frame runs |

What is owed beyond the last step is dropped, so the game slows down instead of
falling further behind. At 60 Hz, five steps keep real time down to 12 frames a
second. `Application.dropped_fixed_steps` counts what was dropped.

### Why the event queue is drained outside that loop

Queued events are drained **once per frame**, before the fixed updates that
consume them, under `event_queue_time_budget_ms` (5ms by default).

Draining inside the accumulator loop would multiply the budget by the step
count, at exactly the moment a spiral is beginning. The budget exists to
prevent that, so it is spent per frame. While a replay is recorded or played
there is no budget, since how many events fit in one differs every time.

## Slow motion and pausing

```python
self.application.time_scale = 0.3   # slow motion
self.application.paused = True      # game time stops; frames still draw
```

Both change how much game time a frame is worth, not `fixed_dt`: slow motion
means fewer fixed updates per real second, and a paused game runs none.
`update(dt)` gets the scaled time too, and so does what waits in
`EventDispatcher.dispatch_after()`. `paused` wins over `time_scale`, which
keeps its value for when play resumes.

## Lifecycle events

```python
from pyguara.events.lifecycle import ApplicationStartEvent, QuitEvent

dispatcher.subscribe(ApplicationStartEvent, on_start)
dispatcher.subscribe(QuitEvent, save_before_exit)
```

`ApplicationStartEvent` fires once, after the starting scene is active and
before the first frame. `QuitEvent` fires when the window reports a close
request or the game calls `quit()`, before `shutdown()` runs, so handlers can
still touch live state.

## Quitting

```python
self.application.quit()   # from a scene, on_enter() or later
```

`Application.quit()` ends the loop once the frame in progress is done: that
frame is still drawn, then `run()` returns through `shutdown()`. It dispatches
`QuitEvent`, so a game saves in one handler whether the player used the menu
or the window's close button.

Closing the `Window` from game code also ends the loop, without drawing the
frame it happened in. `quit()` is the one to use: it says what is meant, and
it is the only one of the two that announces itself.

## The frame profiler

```json
{"debug": {"enable_profiler": true}}
```

That line in `config/game_config.json` shows where each frame's time goes,
in a shipped build as well as in development: it needs neither the sandbox
application nor Studio. From code it is `app.enable_frame_profiler()`.

| Row | What it is |
| --- | --- |
| *n* fps | The whole frame: its mean, and the longest of the last 120 |
| work | The frame without `wait`: what the game costs |
| wait | The clock holding the frame to `display.fps_target`. Idle, not work |
| input | Polling devices and the window's events |
| events | Draining the event queue |
| fixed | Every fixed update the frame ran, with the step hooks around them |
| update | The variable-rate update |
| render | Drawing and presenting. With vsync on, this includes waiting for the display |
| fixed steps | Fixed updates per frame. Above 1 means the simulation is catching up |

The work row turns red when its mean exceeds the frame budget,
`1000 / fps_target`. The numbers refresh four times a second at 60 fps, so
they can be read.

```python
profiler = self.application.enable_frame_profiler(visible=False)
# ...bound to a key:
profiler.visible = not profiler.visible
```

Recording goes on while the overlay is hidden, so it shows a full history the
moment it appears. `profiler.stats()` returns the same figures as numbers, for
a game that logs them or sends them with a crash report.

## Shutdown

`run()` always calls `shutdown()` on the way out — normal exit, `KeyboardInterrupt`,
or an uncaught exception alike. It is idempotent, so calling it yourself
afterwards is harmless.

Each teardown step is isolated: scene cleanup, render-graph release and window
close each run even if an earlier one raised, and a failure is logged rather
than swallowed. The log manager is shut down last, since everything above
reports through it.

## Bootstrapping

`bootstrap.py` is the **composition root**: every service is registered and
wired before the game starts, one group of services to a function. What
`display.backend` decides -- the window, the renderers, the clock, the
gamepads -- is built together in `backends.py`.

```python
import pyguara

pyguara.run(MyScene)
```

`pyguara.run()` is the whole entry point of a game that needs nothing
unusual: it builds the engine, runs the scene until the window closes, and
shuts down. It takes a `Scene` subclass, which it builds with no arguments,
or a scene the game built itself, and three optional hooks:

| Hook | Called | For |
| --- | --- | --- |
| `register_sections` | before the configuration loads | declaring the game's own config sections |
| `configure` | after the load, before the window exists | the window title, the backend, the resolution |
| `setup` | with the wired container, before the application is built | registering the game's services, adding render passes |

The explicit form is the same three steps by hand, for a game that needs the
application before the loop starts:

```python
from pyguara.application.bootstrap import create_application

app = create_application()
app.run(MyScene())
```

| Entry point | Backend |
| --- | --- |
| `create_application()` | The configured backend — wgpu or pygame |
| `create_container()` | Same, handed over before the `Application` is built from it, for a game that adds services or render passes |
| `create_sandbox_application()` | Same, plus the developer tool overlays |
| `create_headless_application()` | No window and no GPU; for tests |
| `create_headless_container()` | Its container, as `create_container()` is the other's |
| `create_headless_sandbox_application()` | Headless, plus tools |

The headless entry points swap the window, the two renderers and the texture
factory for equivalents that do nothing, so a test can boot a real
`Application` without a display. Everything else wires up identically.
Studio's servers use the container too, on a machine with no GPU.

`create_application()`, `create_container()` and `pyguara.run()` take an
`app_name`, and an optional `app_author`. With a name, saves, settings and logs
go in the player's data folder; see [Persistence](../systems/persistence.md).

## Configuration

Configuration is managed by `ConfigManager` (`pyguara/config`) — see
**[Configuration](configuration.md)** for the full reference. In brief:
- **Loading/Saving**: JSON serialization.
- **Validation**: Rules checking (e.g., the screen must be at least 640 wide).
- **Events**: Dispatches `OnConfigurationChanged` when settings are modified.

---

# Error Handling

Subsystems that run user-supplied callbacks share one policy for what happens
when that code raises, defined in `pyguara.errors`:

```python
from pyguara.errors import ErrorHandlingStrategy

EventDispatcher(error_strategy=ErrorHandlingStrategy.LOG)
DIContainer(error_strategy=ErrorHandlingStrategy.LOG)
```

- **`RAISE`** (default): log, then re-raise. Fail fast during development.
- **`LOG`**: log and carry on. Graceful degradation in production.
- **`IGNORE`**: swallow silently. Tests and narrow edge cases only.

`EventDispatcher` applies this to both handlers and their filters;
`DIContainer` applies it to constructor introspection failures.
