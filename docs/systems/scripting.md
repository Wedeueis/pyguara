# Scripting System

`pyguara.scripting` runs **coroutines** — Python generator functions that
`yield` control back to the engine — so sequential, time-based game logic can
be written as a straight-line function instead of a state machine or a chain
of callbacks. The model is close to Unity's coroutines.

## Wiring

The bootstrap registers a single `CoroutineManager` as a DI singleton, and
`Application` ticks it once per frame from `_update()` — the **variable-rate**
step, alongside UI and tweens, so sequences look smooth rather than being
frame-reproducible. A scene starts one of its own:

```python
class MyScene(Scene):
    def on_enter(self) -> None:
        self.start_coroutine(self.intro())

    def intro(self):
        yield from ...  # see below
```

A sequence started with `Scene.start_coroutine()` is stopped when its scene
exits. The manager itself is app-wide, so one started on it directly keeps
ticking, against entities that may no longer exist: use it for what outlives a
scene, and keep the handle for `stop_coroutine()`.

## Wait instructions

A coroutine controls its own timing by yielding a `WaitInstruction`:

| Yield | Resumes when |
| --- | --- |
| `WaitForSeconds(seconds)` | that much game time has elapsed |
| `WaitForFrames(count)` | that many updates have run |
| `WaitForFixedUpdate()` | a fixed step has run after this moment, for lining up with physics |
| `WaitUntil(predicate)` | `predicate()` first returns truthy |
| `WaitWhile(predicate)` | `predicate()` first returns falsy |
| `None` (a bare `yield`) | next frame. The `yield` returns the seconds that frame brings |
| another `Coroutine`, or a generator | that sub-sequence has finished |

Each has a factory of the same name in lower case, such as
`wait_for_seconds()` and `wait_for_fixed_update()`. All are exported from
`pyguara.scripting`. An instruction yielded again waits again from the start,
and `WaitForSeconds(nan)` raises `ValueError`.

`WaitForFixedUpdate` watches the manager that runs the sequence, which
`Application` tells of every fixed step. A manager of your own needs
`notify_fixed_update()` called for it.

For one of your own, subclass `WaitInstruction`: `is_complete(dt)` is asked
every update, and `begin(fixed_steps)` is called when it is yielded.

```python
from pyguara.scripting import wait_for_seconds, wait_until

def wave_sequence(spawner, enemies):
    print("wave starting")
    yield wait_for_seconds(2.0)

    spawner.spawn_wave()
    yield wait_until(lambda: len(enemies) == 0)

    print("wave cleared")
```

Because a bare `yield` returns the seconds that have passed, a sequence can
move something as it goes:

```python
def slide(box, seconds):
    start, passed = box.x, 0.0
    while passed < seconds:
        passed += yield
        box.x = start + 200 * min(1.0, passed / seconds)
```

### Nested sequences

Yielding another coroutine or a raw generator suspends the parent until the
child completes, then resumes the parent in the same frame:

```python
def cutscene():
    yield pan_camera_to(boss)          # a generator function call
    yield wait_for_seconds(0.5)
    yield boss_intro_lines()           # another one
    hud.show()
```

`WaitForSeconds` timing is frame-granular: the frame that yields the
instruction is not counted, and time elapsed past the duration is not carried
into the next wait, so a long chain of short waits drifts by up to a frame
each. Use `WaitUntil` against a clock you own if a sequence must hit a wall
time exactly.

## Managing coroutines

`CoroutineManager`:

- `start_coroutine(generator) -> Coroutine` — begins running it next
  `update()`; the returned handle is what you stop.
- `stop_coroutine(coroutine) -> bool` — stops and drops one; `False` if it
  was already gone (a finished coroutine removes itself).
- `stop_all()` — stops and drops every coroutine.
- `active_count` / `active_coroutines` (a copy) — introspection.

Stopping a coroutine **closes its generator**, so `finally` blocks and
`with` statements inside the sequence run their cleanup immediately rather
than whenever the generator is garbage-collected:

```python
def show_dialogue(box):
    box.open()
    try:
        yield wait_until(box.dismissed)
    finally:
        box.close()          # runs even if the coroutine is stopped early
```

The order is always the same: the sequence it was waiting for is cleaned up,
then its own `finally` blocks run, then the `on_complete()` subscribers are
told. An exception in any of these is logged, and the rest still happens, so
`stop_all()` stops them all.

### Skipping to the end

`Coroutine.finish()` does everything a sequence has left to do, now. It is
what a "skip" button needs, where `stop()` would drop the rest: the boss still
appears and the door still opens.

```python
if skip_pressed:
    self._cutscene.finish()
```

Waits for time or frames are over at once, and a bare `yield` returns a very
long time. A wait for a condition is passed only if the condition holds;
otherwise the sequence stays there, still running, and `finish()` returns
`False`.

Coroutines may call `start_coroutine()`, `stop_coroutine()` and `stop_all()`
from inside their own body during `update()` — including stopping
themselves. The pass iterates a snapshot: a coroutine stopped mid-frame is
skipped, one started mid-frame is carried forward and first runs next frame,
and no sibling is skipped by the mutation. A coroutine that stops *itself*
runs on to its next `yield`, and is cleaned up there, in the same update.

## Errors

What happens when a coroutine body raises is governed by the manager's
`error_strategy` (`pyguara.errors.ErrorHandlingStrategy`), the same knob
`EventDispatcher` and `DIContainer` use:

| Strategy | Behaviour |
| --- | --- |
| `RAISE` (default) | log the traceback, stop the offender, re-raise |
| `LOG` | log the traceback, stop the offender, carry on |
| `IGNORE` | stop the offender silently |

Under every strategy the failing coroutine is stopped and removed, and the
other coroutines still run that frame — one bad sequence cannot strand the
rest or corrupt the manager's list. An exception inside a nested sequence is
handled the same way at the top-level coroutine.

```python
from pyguara.errors import ErrorHandlingStrategy
from pyguara.scripting import CoroutineManager

manager = CoroutineManager(error_strategy=ErrorHandlingStrategy.LOG)
```
