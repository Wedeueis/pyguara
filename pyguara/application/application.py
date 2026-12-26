"""Main application runtime.

Implements a fixed timestep game loop for deterministic physics simulation.
The accumulator pattern decouples physics updates (fixed rate) from rendering
(display framerate), preventing tunneling and ensuring consistent behavior
regardless of frame rate variations.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from typing import TYPE_CHECKING, cast

from pyguara.application.clock import Clock
from pyguara.application.frame_profile import FrameProfiler, draw_frame_profile
from pyguara.application.memory import settle_memory
from pyguara.application.protocols import EditorInputSink, StepHook
from pyguara.application.replay_session import ReplaySession
from pyguara.application.screen import in_game_pixels, render_target
from pyguara.application.timestep import FixedTimestep
from pyguara.audio.audio_system import IAudioSystem, apply_audio_settings
from pyguara.bundle import bundle_folder, close_splash
from pyguara.common.types import Rect
from pyguara.config.events import OnConfigurationChanged
from pyguara.config.manager import ConfigManager
from pyguara.dev.asset_reload import AssetReloadWatcher
from pyguara.dev.code_reload import SystemCodeReloader
from pyguara.di.container import DIContainer
from pyguara.di.exceptions import ServiceNotFoundException
from pyguara.events.dispatcher import EventDispatcher
from pyguara.events.input import KeyDownEvent
from pyguara.events.lifecycle import ApplicationStartEvent, QuitEvent
from pyguara.events.resources import ResourceReloaded
from pyguara.events.window import WindowFocusEvent, WindowResizeEvent
from pyguara.graphics.protocols import IRenderer, ScaledUIRenderer, UIRenderer
from pyguara.graphics.window import Window
from pyguara.input.manager import InputManager
from pyguara.log.manager import LogManager
from pyguara.replay.controls import ReplayControls, draw_replay_controls
from pyguara.replay.types import ReplayData
from pyguara.resources.async_load import DEFAULT_PUMP_BUDGET_MS
from pyguara.resources.manager import ResourceManager
from pyguara.scene.base import Scene
from pyguara.scene.manager import SceneManager
from pyguara.scripting.coroutines import CoroutineManager
from pyguara.ui.manager import UIManager

if TYPE_CHECKING:
    from pyguara.graphics.pipeline.graph import RenderGraph

# Event queue processing budget (milliseconds per frame)
DEFAULT_EVENT_QUEUE_TIME_BUDGET_MS = 5.0


class Application:
    """The main runtime loop coordinator.

    Uses a fixed timestep game loop for deterministic physics:
    - Physics/logic updates run at a fixed rate (default 60 Hz)
    - Rendering runs at display framerate (vsync or target FPS)
    - Accumulator pattern prevents physics tunneling on lag spikes
    """

    def __init__(
        self,
        container: DIContainer,
        event_queue_time_budget_ms: float = DEFAULT_EVENT_QUEUE_TIME_BUDGET_MS,
    ) -> None:
        """Initialize Application with a DI container.

        Args:
            container: The dependency injection container.
            event_queue_time_budget_ms: Time budget in milliseconds for processing
                event queue per frame. Defaults to 5ms.
        """
        self._container = container
        self._is_running = False
        self._has_shut_down = False
        self._step_hooks: list[StepHook] = []
        self._frame_profiler: FrameProfiler | None = None
        self._timestep = FixedTimestep()
        self._event_queue_time_budget_ms = event_queue_time_budget_ms

        # Resolve Core Dependencies

        self._log_manager = self._container.get(LogManager)
        self.logger = self._log_manager.get_logger("Application")
        self._window = container.get(Window)
        self._event_dispatcher = container.get(EventDispatcher)
        self._input_manager = container.get(InputManager)
        self._scene_manager = container.get(SceneManager)
        self._config_manager = container.get(ConfigManager)
        self._input_manager.mouse_sensitivity = (
            self._config_manager.config.input.mouse_sensitivity
        )
        self._event_dispatcher.subscribe(
            OnConfigurationChanged, self._on_setting_changed
        )
        # What the game renders at, which a letterbox makes smaller than the
        # window: a transition or a menu laid out for the window would not fit.
        render, _ = render_target(
            self._config_manager.config.display,
            self._window.width,
            self._window.height,
        )
        self._scene_manager.set_screen_size(*render)
        self._ui_manager = container.get(UIManager)
        self._ui_manager.set_screen_size(*render)
        self._coroutine_manager = container.get(CoroutineManager)
        self._audio_system = container.get(IAudioSystem)

        # Retrieve Renderer
        self._world_renderer = container.get(IRenderer)
        self._ui_renderer = container.get(UIRenderer)

        # Optional render graph for multi-pass rendering (wgpu only).
        # Pygame backends register a `PygameRenderGraph` stub under this same
        # key so game code using lighting/post-processing degrades gracefully;
        # that stub is resolvable but is not a real RenderGraph, so branch on
        # backend identity (isinstance) rather than mere resolvability.
        self._render_graph: RenderGraph | None = None
        try:
            # Imported here, not at module scope, so a pygame-only game never
            # loads the GPU pipeline. ServiceNotFoundException is imported
            # above: naming it in the `except` while importing it inside the
            # `try` meant an ImportError here would raise NameError instead.
            from pyguara.graphics.pipeline.graph import RenderGraph

            candidate = container.get(RenderGraph)
            if isinstance(candidate, RenderGraph):
                self._render_graph = candidate
        except (ImportError, ServiceNotFoundException):
            pass  # Render graph not available (Pygame backend or tests)

        self._scene_manager.set_container(container)

        self._clock: Clock = container.get(Clock)

        # Pumped each frame so queued asset loads finish a slice at a time
        # instead of stalling the frame they were requested on. Free when
        # nothing is queued -- `pump()` returns immediately on an empty
        # queue.
        self._resource_manager: ResourceManager = container.get(ResourceManager)
        self._resource_pump_budget_ms = DEFAULT_PUMP_BUDGET_MS

        # Set for real in begin(), from config, as the timestep is: `step()`
        # before `begin()` is a no-op.
        self._target_fps = 0
        self._max_frame_time = 0.0

        # Which scenes memory was last settled for, and whether to settle it
        # at all; see `_settle_memory_if_scenes_changed()`.
        self._freeze_on_scene_change = False
        self._settled_for: tuple[str | None, tuple[str, ...]] | None = None

        # Global time-scale and pause. Freely settable by game code at any
        # point; see _effective_time_scale() for how they combine, and
        # run()'s docstring for how they interact with fixed_dt and replay.
        self.time_scale: float = 1.0
        self.paused: bool = False

        self._replay = ReplaySession(
            container, self._input_manager, self._timestep, self.logger
        )

        # Asset hot-reload (dev only). Idle unless enable_asset_hot_reload()
        # is called; SandboxApplication calls it automatically.
        self._asset_reload_watcher: AssetReloadWatcher | None = None
        self._code_reloader: SystemCodeReloader | None = None

        self.logger.info("Application instance created.")

    @property
    def _editor_layer(self) -> EditorInputSink | None:
        """The attached editor layer, or None when none is attached.

        Asked of the container each time, because `attach_editor()` may run
        at any point after the application is built.

        Returns:
            Something that can take an engine event and say whether it used
            it, or None.
        """
        # Attaching an editor imports its module. A game that has none does
        # not load it to find that out.
        studio = sys.modules.get("pyguara.studio.layer")
        if studio is None or not self._container.is_registered(studio.EditorLayer):
            return None
        return cast("EditorInputSink", self._container.get(studio.EditorLayer))

    @property
    def container(self) -> DIContainer:
        """The service container this application was built on.

        The public way in: `create_application()` builds the container
        itself, and anything that resolves or registers a service
        afterwards -- `pyguara.studio.attach_editor()`, a game's own
        systems, a test substituting a fake -- goes through this. A scene
        has typed accessors for the common services and uses
        `scene.container` only for the rest (ADR 0012).

        Returns:
            The DI container.
        """
        return self._container

    def enable_asset_hot_reload(self, poll_interval: float = 0.5) -> None:
        """Watch every loaded asset's file and re-import it on change.

        Development aid: edit a texture, tilemap or data file on disk and the
        running game picks it up. Reloads are applied on the main thread at
        frame start (see `_update()`), never from the watcher thread.

        Idempotent -- a second call is a no-op. There is no matching
        disable(); `shutdown()` stops the watcher.

        Args:
            poll_interval: Seconds between file-modification polls.
        """
        if self._asset_reload_watcher is not None:
            return
        resource_manager = self._container.get(ResourceManager)
        self._asset_reload_watcher = AssetReloadWatcher(
            resource_manager, poll_interval=poll_interval
        )
        self._asset_reload_watcher.start()
        self.logger.info("Asset hot-reload enabled")

    def enable_code_hot_reload(self, poll_interval: float = 0.5) -> None:
        """Watch the game's system modules and run their new code on change.

        Development aid: edit a system and the running game uses the new
        code from the next frame, each system keeping its state. Only a
        module that defines nothing but systems is watched; a reload that
        fails is put back, keeps running what ran before, and logs why. Idempotent.

        Args:
            poll_interval: Seconds between file-modification polls.

        Raises:
            RuntimeError: In a frozen build, which has no source to reload.
        """
        if bundle_folder() is not None:
            raise RuntimeError(
                "Code hot-reload is a development tool: a built game has no "
                "source to reload."
            )
        if self._code_reloader is not None:
            return
        self._code_reloader = SystemCodeReloader(
            lambda: [scene.system_manager for scene in self._scene_manager.scenes],
            poll_interval=poll_interval,
        )
        self._code_reloader.start()
        self.logger.info("Code hot-reload enabled")

    @property
    def fixed_tick(self) -> int:
        """How many fixed updates have run. Network messages are stamped with it."""
        return self._timestep.tick

    @property
    def dropped_fixed_steps(self) -> int:
        """Fixed updates skipped because a frame owed more than its limit.

        See `physics.max_steps_per_frame`. A number that grows means the
        game is running slower than real time.
        """
        return self._timestep.dropped

    def add_step_hook(self, hook: StepHook) -> None:
        """Run `hook` around the fixed updates of every later frame.

        Hooks run in the order they were added. An exception from one propagates,
        like one from any other part of a frame. Adding a hook twice is a no-op.

        Args:
            hook: What to run.
        """
        if hook not in self._step_hooks:
            self._step_hooks.append(hook)

    def remove_step_hook(self, hook: StepHook) -> None:
        """Stop running `hook`. Does nothing if it is not registered.

        Args:
            hook: What to stop running.
        """
        if hook in self._step_hooks:
            self._step_hooks.remove(hook)

    @property
    def frame_profiler(self) -> FrameProfiler | None:
        """The frame profiler, or None while profiling is off."""
        return self._frame_profiler

    def enable_frame_profiler(self, visible: bool = True) -> FrameProfiler:
        """Start recording where each frame's time goes.

        `debug.enable_profiler` in the configuration calls this at startup.
        Calling it again returns the profiler already running and applies
        `visible` to it.

        Args:
            visible: Whether the overlay is drawn. A game binds a key to
                the returned profiler's `visible` to toggle it.

        Returns:
            The profiler.
        """
        if self._frame_profiler is None:
            self._frame_profiler = FrameProfiler(visible)
        else:
            self._frame_profiler.visible = visible
        return self._frame_profiler

    def disable_frame_profiler(self) -> None:
        """Stop recording and drop what was recorded."""
        self._frame_profiler = None

    def quit(self) -> None:
        """End the loop once the frame in progress is done.

        The frame finishes and is drawn, `step()` returns False, and `run()`
        goes on to `shutdown()`. Dispatches `QuitEvent` with this application
        as its source, as a window's close button does. Does nothing when the
        loop is not running.
        """
        if not self._is_running:
            return
        self._is_running = False
        self._event_dispatcher.dispatch(QuitEvent(source=self))

    def run(self, starting_scene: Scene) -> None:
        """Execute the main game loop with a fixed timestep, until the window closes.

        A thin loop over `step()`, which is where a frame is actually
        defined; `begin()` does the one-time setup. Everything the loop
        does per frame is documented on `step()`.

        Dispatches `ApplicationStartEvent` before the first frame, and always
        calls `shutdown()` on the way out.

        Args:
            starting_scene: Scene to register and activate before the loop.

        Raises:
            ValueError: If `physics.fixed_timestep_hz` is not positive.
            Exception: Anything raised inside the loop, after logging it.
        """
        try:
            # Inside the `try`: a scene whose `on_enter` raises has already
            # opened a window, an audio device and a log to release.
            self.begin(starting_scene)
            if self.step():
                close_splash()
                while self.step():
                    pass
        except KeyboardInterrupt:
            # Handle Ctrl+C gracefully
            self.logger.info("KeyboardInterrupt received. Stopping.")
        except Exception as error:
            # Log unexpected crashes before shutting down. Bare `raise` rather
            # than `raise error`, which would append this frame to the
            # traceback and obscure the original site.
            self.logger.critical(
                f"Uncaught exception in game loop: {error}", exc_info=True
            )
            raise
        finally:
            # CRITICAL: This ensures cleanup happens even if sys.exit() is called
            self.shutdown()

    def begin(self, starting_scene: Scene) -> None:
        """Register and activate `starting_scene`, then arm the frame loop.

        A scene that is already current stays as it is.

        Split out of `run()` so a frame can be driven from outside it --
        `step()` is unusable before this has run, because `_fixed_dt` is
        still 0 and no scene is active. A headless harness, a test, or
        PyGuara Studio's play-in-editor calls `begin()` then `step()`
        rather than monkeypatching `_render` and flipping `_is_running`,
        which is what every such caller in this repository had to do.

        Args:
            starting_scene: Scene to register and activate.

        Raises:
            ValueError: If `physics.fixed_timestep_hz` is not positive.
        """
        self.logger.info(f"Starting with scene: {starting_scene.name}")

        self._scene_manager.register(starting_scene)
        # Already current, say after a `switch_to()` to set it up: switching
        # again would exit it and enter it afresh, dropping what was set up.
        if self._scene_manager.current_scene is not starting_scene:
            self._scene_manager.switch_to(starting_scene.name)

        self._is_running = True
        physics_config = self._config_manager.config.physics
        # Read once and held, not per frame: these three decide the shape of
        # every frame, and re-reading them mid-loop would let a config edit
        # change the timestep underneath the accumulator.
        self._target_fps = self._config_manager.config.display.fps_target
        debug = self._config_manager.config.debug
        if debug.enable_profiler:
            self.enable_frame_profiler()
        if debug.hot_reload and bundle_folder() is None:
            self.enable_asset_hot_reload()
            self.enable_code_hot_reload()
        self._timestep.dt = physics_config.fixed_dt
        self._max_frame_time = physics_config.max_frame_time
        self._timestep.max_steps = physics_config.max_steps_per_frame
        self._freeze_on_scene_change = (
            self._config_manager.config.performance.freeze_on_scene_change
        )

        self.logger.debug(
            f"Game loop: target_fps={self._target_fps}, "
            f"physics_hz={physics_config.fixed_timestep_hz}, "
            f"fixed_dt={self._timestep.dt}"
        )

        self._event_dispatcher.dispatch(ApplicationStartEvent(source=self))

    def step(self) -> bool:
        """Run exactly one frame, and report whether to run another.

        Each frame measures its own duration, clamps it to
        `physics.max_frame_time`, accumulates it, and runs as many fixed-rate
        updates as that buys before rendering once.

        `time_scale` and `paused` scale the measured duration, not `fixed_dt`,
        so slow motion means fewer fixed steps per real second. While a replay
        loaded via `load_replay()` drives the game, each frame's duration
        comes from the recording and the scale is ignored.

        Exceptions propagate; `run()` owns the logging and the `shutdown()`.

        Returns:
            True while the loop should continue -- the app is running and the
            window is open. False once either stops being true, so
            `while app.step(): pass` terminates exactly where `run()` does.
            Also False when called before `begin()`.
        """
        if not (self._is_running and self._window.is_open):
            return False

        # Read once: a profiler enabled partway through a frame starts
        # with the next one, and never sees half of this one.
        profiler = self._frame_profiler
        if profiler is not None:
            profiler.begin_frame()

        # 1. Measure frame time
        frame_time = self._clock.tick(self._target_fps) / 1000.0
        if profiler is not None:
            profiler.mark("wait")

        # Clamp frame time to prevent spiral of death
        # (when updates take longer than real time, causing ever-growing backlog)
        if frame_time > self._max_frame_time:
            frame_time = self._max_frame_time

        first_tick = self._timestep.tick
        # While a replay drives the game, it steps by the recorded deltas
        # instead, as many frames as its controls say are due.
        if self._replay.is_playing:
            self._step_replay(frame_time, profiler)
        else:
            # 2. Input (once per frame, before physics). The recorder's frame
            # is open for all of it, the gamepads included.
            self._replay.begin_frame(frame_time)
            self._input_manager.advance(frame_time)
            # Gamepad state must be fresh before poll_events() drains this
            # frame's SDL events, since that pump is what keeps pygame's
            # internal joystick device list current.
            self._input_manager.update()
            self._process_input(frame_time)
            # After the input, which may have paused the game.
            simulated_time = frame_time * self._effective_time_scale()
            recorded = self._replay.end_frame(frame_time, simulated_time)
            if profiler is not None:
                profiler.mark("input")
            self._simulate(frame_time, simulated_time, profiler)
            if recorded:
                self._replay.record_checksum()

        # 6. Render at display framerate, interpolating between the
        # last two fixed steps. Not when game code closed the window during
        # this frame: there is nothing left to draw to.
        if self._window_closed_during_frame():
            return False
        self._render()
        if profiler is not None:
            profiler.mark("render")
            profiler.end_frame(self._timestep.tick - first_tick)

        # 7. After the first whole frame of new scenes, keep what they loaded
        # out of the garbage collector's way.
        self._settle_memory_if_scenes_changed()

        return self._is_running and self._window.is_open

    def _simulate(
        self,
        frame_time: float,
        simulated_time: float,
        profiler: FrameProfiler | None,
    ) -> None:
        """Run one frame's events, fixed updates and update, `simulated_time` long.

        Args:
            frame_time: The frame's duration for the player.
            simulated_time: Its duration in game time.
            profiler: The frame profiler, charged for each phase, if any.
        """
        # 3. Drain queued events once per frame, before the fixed
        # updates that consume them. Not inside the accumulator loop:
        # the time budget exists to stop an event death spiral, and a
        # per-step budget multiplies by the step count, so a lagged
        # frame could spend 15x the budget at exactly the moment the
        # spiral is starting. No budget for a run that is or will be a
        # replay: how many events fit in it differs every time.
        self._event_dispatcher.process_queue(
            max_time_ms=(
                None if self._replay.is_active else self._event_queue_time_budget_ms
            )
        )

        # 4. Accumulate time and run fixed updates. Delayed events run on
        # the same clock as physics, so a pending `dispatch_after` waits out
        # a pause instead of firing into a frozen world.
        self._event_dispatcher.advance(simulated_time)
        if profiler is not None:
            profiler.mark("events")

        self._timestep.accumulator += simulated_time
        for hook in self._step_hooks:
            hook.before_fixed_updates(simulated_time)

        if simulated_time == 0.0 < frame_time:
            # Paused: what is pressed meanwhile is no news once play resumes.
            self._input_manager.end_fixed_step()

        self._timestep.run(self._fixed_step)

        for hook in self._step_hooks:
            hook.after_fixed_updates(simulated_time)
        if profiler is not None:
            profiler.mark("fixed")

        # 5. Variable-rate update (UI, animations that should be smooth)
        self._update(simulated_time)
        if profiler is not None:
            profiler.mark("update")

    def _fixed_step(self, fixed_dt: float) -> None:
        """Run one fixed update, with the input that belongs to it.

        Args:
            fixed_dt: Seconds the update simulates.
        """
        self._input_manager.begin_fixed_step()
        self._fixed_update(fixed_dt)
        self._input_manager.end_fixed_step()

    def _step_replay(self, frame_time: float, profiler: FrameProfiler | None) -> None:
        """Run the recorded frames due this displayed frame.

        Each runs exactly as it was recorded: its own input and its own game
        time, then events, fixed updates and update. `time_scale` and `paused`
        are ignored, since the recorded game time has them in it. Gamepads are
        not read: what is held now is not part of the replay.

        Args:
            frame_time: The displayed frame's real duration.
            profiler: The frame profiler, charged for each phase, if any.
        """
        self._process_input(frame_time)
        if profiler is not None:
            profiler.mark("input")
        for frame in self._replay.frames_due():
            simulated = frame.simulated_time
            self._simulate(
                frame.delta_time,
                frame.delta_time if simulated is None else simulated,
                profiler,
            )

    def _window_closed_during_frame(self) -> bool:
        """Whether the window, open when this frame began, has been closed.

        A method so the type checker does not carry the frame's opening
        check down to here and conclude the window must still be open.
        """
        return not self._window.is_open

    def _settle_memory_if_scenes_changed(self) -> None:
        """Settle memory once the scenes being run differ from last time.

        Checked here, once a frame, rather than in each of the scene manager's
        ways in -- a switch, a push, a pop, a layer, each with or without a
        transition -- because they all end the same way: a different set of
        scenes running, and a frame of them done. A transition needs no check
        of its own: the manager makes its target current only once it's over,
        so nothing settles while the old scene is still alive. Re-entering a
        scene under the same name isn't seen; a game that reloads in place
        calls `settle_memory()` itself.
        """
        if not self._freeze_on_scene_change:
            return
        current = self._scene_manager.current_scene
        running = (current.name if current else None, self._scene_manager.layers)
        if running == self._settled_for:
            return
        self._settled_for = running
        frozen = settle_memory()
        self.logger.debug(f"Settled memory for {running}: {frozen} objects frozen")

    def start_recording(
        self,
        seed: int | None = None,
        description: str = "",
        *,
        checksum: Callable[[], str] | None = None,
        checksum_interval: int = 60,
    ) -> int:
        """Start recording input for a deterministic replay.

        The next whole frame is the first one recorded, and the random
        streams are recorded as they are when it begins.

        Args:
            seed: Random seed to record alongside the session. Defaults to the
                seed `RandomService` is currently rooted on, which is the one
                the game is drawing from -- and, if given, re-roots the
                service so the recording and the run agree.
            description: Optional human-readable description for the replay.
            checksum: Sums up the world, for `load_replay()` to notice when
                playback stops matching. `replay.world_checksum` is one.
            checksum_interval: How many frames apart to take it.

        Returns:
            The seed used for this recording.

        Raises:
            RuntimeError: If a replay is currently being played back.
            ValueError: If `checksum_interval` is not at least 1.
        """
        current_scene = self._scene_manager.current_scene
        scene_name = current_scene.name if current_scene is not None else ""
        return self._replay.start_recording(
            seed, scene_name, description, checksum, checksum_interval
        )

    def stop_recording(self) -> ReplayData | None:
        """Stop recording and return the captured replay data.

        Returns:
            The recorded replay data, or None if nothing was recording.
        """
        return self._replay.stop_recording()

    def save_recording(
        self, data: ReplayData, path: str, compress: bool = True
    ) -> bool:
        """Save replay data to disk via `ReplaySerializer`.

        Args:
            data: Replay data, e.g. from `stop_recording()`.
            path: File path to save to.
            compress: Whether to gzip-compress the file.

        Returns:
            True if the save succeeded.
        """
        return self._replay.save(data, path, compress)

    def load_replay(
        self,
        path: str,
        *,
        allow_store_mismatch: bool = False,
        restart: Callable[[], None] | None = None,
        checksum: Callable[[], str] | None = None,
    ) -> bool:
        """Load a saved replay from disk and start driving input from it.

        `replay_controls` then pauses, steps, speeds and seeks it.

        Args:
            path: File path to load, as saved by `save_recording()`.
            restart: Puts the world back where the recording began, usually
                by switching to a fresh copy of its scene. Given it, the
                controls can seek back; the engine reseeds `RandomService`
                and resets its own clock before calling it.
            checksum: What `start_recording()` was given. The first frame
                that sums up differently is logged, and is
                `replay_controls.diverged_at`.
            allow_store_mismatch: Play a replay whose header names a store other
                than the native one. The default refuses, because such a
                replay does not reproduce. Pass True to watch it anyway,
                for its inputs rather than its outcome.

        Returns:
            True if the replay was loaded and playback started.

        Raises:
            RuntimeError: If currently recording, or if the replay was
                recorded on another store and
                `allow_store_mismatch` is False.
        """
        return self._replay.load(path, allow_store_mismatch, restart, checksum)

    @property
    def replay_controls(self) -> ReplayControls | None:
        """The controls of the replay being played, or None.

        A replay viewer sets their `visible` to draw the scrub bar and take
        its keys. Once a replay ends with the bar hidden, the game takes
        input again and this is None; with the bar shown it holds at the end.
        """
        return self._replay.controls

    def _on_setting_changed(self, event: OnConfigurationChanged) -> None:
        """Bring a changed input or audio setting to what it governs, at once."""
        if event.section == "audio":
            settings = self._config_manager.config.audio
            apply_audio_settings(self._audio_system, settings, event.setting)
            return
        if event.section != "input":
            return
        inputs = self._config_manager.config.input
        pads = self._input_manager.gamepad.config
        if event.setting == "mouse_sensitivity":
            self._input_manager.mouse_sensitivity = inputs.mouse_sensitivity
        elif event.setting == "gamepad_enabled":
            pads.enabled = inputs.gamepad_enabled
        elif event.setting == "gamepad_deadzone":
            pads.deadzone = inputs.gamepad_deadzone

    def _process_input(self, frame_time: float) -> None:
        """Poll system events, or feed replayed ones when a replay is active.

        Args:
            frame_time: This frame's duration in seconds.
        """
        # poll_events() pumps the OS event queue (keeping the window
        # responsive) and hands back engine events, never raw SDL structs.
        for event in self._window.poll_events():
            if isinstance(event, QuitEvent):
                self._is_running = False
                # Re-publish with this app as the source so game code and
                # tools can react before shutdown() runs.
                self._event_dispatcher.dispatch(QuitEvent(source=self))
                continue

            if isinstance(event, WindowResizeEvent):
                # The window boundary is the only place a resize is detected;
                # nothing else could give WindowResizeEvent a publisher.
                self._resize_render_output(event.width, event.height)
                self._event_dispatcher.dispatch(event)
                continue

            if isinstance(event, WindowFocusEvent):
                # What a replay holds down, the recording lets go of.
                if not event.focused and self._replay.controls is None:
                    self._input_manager.release_all()
                self._event_dispatcher.dispatch(event)
                continue

            if self._takes_input(event):
                continue

            # While a replay drives the game, real input is swallowed rather
            # than dispatched, so both runs see exactly the same events. The
            # replay's own controls are the exception.
            controls = self._replay.controls
            if controls is None:
                self._input_manager.process_event(self._in_game_pixels(event))
            elif isinstance(event, KeyDownEvent):
                controls.handle_key(event.key_code)

    def _takes_input(self, event: object) -> bool:
        """Offer an input event to whatever sits above the game.

        That is the editor, when one is attached. An event it is using, with
        the cursor over a panel or a text field focused, must not reach the
        game too. Override it to put something else in front, and call this
        one for what that does not take.

        Args:
            event: An engine event, positioned in window pixels.

        Returns:
            Whether it was taken.
        """
        editor = self._editor_layer
        return editor is not None and editor.process_event(event)

    def _in_game_pixels(self, event: object) -> object:
        """Return `event` with its position in render pixels, if it has one.

        The editor, which fills the window, is handed the event before this.
        """
        graph = self._render_graph
        if graph is None:
            return event
        size = (graph.fbo_manager.width, graph.fbo_manager.height)
        return in_game_pixels(event, self._screen_area(graph), size)

    def _resize_render_output(self, width: int, height: int) -> None:
        """Point everything that draws at the new window size.

        Resizes the render graph's framebuffers, if there is a graph, and the
        world and UI renderers, which are resized either way.

        Args:
            width: The new window width in pixels.
            height: The new window height in pixels.
        """
        if width <= 0 or height <= 0:
            return

        display = self._config_manager.config.display
        render, screen = render_target(display, width, height)

        self._world_renderer.resize(*render)
        self._ui_renderer.resize(*render)
        self._ui_manager.set_screen_size(*render)
        self._scene_manager.set_screen_size(*render)

        if self._render_graph is None:
            return
        if (
            self._render_graph.fbo_manager.width == render[0]
            and self._render_graph.fbo_manager.height == render[1]
            and self._render_graph.window_size == (width, height)
            and self._render_graph.screen_rect == screen
        ):
            return
        self._render_graph.resize(*render, screen=screen, window=(width, height))

    def _effective_time_scale(self) -> float:
        """Return the scale actually applied to this frame's simulated time.

        `paused` takes priority over `time_scale` rather than the two being
        multiplied together: a game that sets `time_scale = 0.3` for a boss's
        slow-mo phase and then also pauses (menu opened on top) gets that 0.3
        back automatically on unpause, without having to save and restore it
        around the pause itself.

        Returns:
            0.0 if `self.paused`, otherwise `self.time_scale`.
        """
        return 0.0 if self.paused else self.time_scale

    def _fixed_update(self, fixed_dt: float) -> None:
        """Advance physics and deterministic game logic by one fixed step.

        May run several times in one frame, or none at all, depending on how
        much time the accumulator holds. Anything that must be reproducible --
        physics, AI decisions, collision response -- belongs here rather than
        in `_update()`.

        Args:
            fixed_dt: Fixed delta time in seconds, e.g. 1/60.
        """
        # Each scene owns and ticks its own SystemManager (Steering, AI,
        # AudioSource, Animation); there is no global one.
        self._scene_manager.fixed_update(fixed_dt)

        # Lets a scripted sequence wait on the fixed step. The coroutine
        # manager itself is ticked from the variable-rate `_update`, so
        # without this signal `WaitForFixedUpdate` has nothing to watch and
        # a sequence cannot be synchronised with physics at all.
        self._coroutine_manager.notify_fixed_update()

    def _update(self, dt: float) -> None:
        """Advance everything that should track display framerate, once a frame.

        UI, tweens, particles, camera smoothing and coroutines belong here:
        they should look smooth rather than be reproducible.

        Args:
            dt: This frame's duration in seconds.
        """
        # Apply any pending asset hot-reloads (dev only; no-op when disabled).
        if self._asset_reload_watcher is not None:
            for key in self._asset_reload_watcher.drain():
                # `reload()` swaps the cache entry and leaves every holder of
                # the previous instance stale, so the swap has to be announced
                # or a hot-reloaded sprite changes nothing on screen.
                # `drain()` always returned these keys; nothing used them.
                self._event_dispatcher.dispatch(ResourceReloaded(key, source=self))

        # Changed system code (dev only), between frames like the assets.
        if self._code_reloader is not None:
            self._code_reloader.drain()

        # Finish a slice of any queued asynchronous loads. Device uploads
        # happen here because this is the thread that owns the context; the
        # decode half already ran on a worker for loaders that opted in.
        # See `pyguara/resources/async_load.py` for why it is split that way.
        self._resource_manager.pump(self._resource_pump_budget_ms)

        # Update UI at display framerate for smooth interactions
        self._ui_manager.update(dt)

        # Update coroutines (scripted sequences)
        self._coroutine_manager.update(dt)

        self._audio_system.update()

        # Variable-rate scene update (animations, camera, etc.)
        self._scene_manager.update(dt, self._timestep.alpha)

    def _render(self) -> None:
        """Draw one frame through whichever pipeline the backend provides."""
        alpha = self._timestep.alpha

        if self._render_graph is not None:
            self._render_with_graph(alpha)
        else:
            self._render_direct(alpha)

    def _render_overlays(self) -> None:
        """Draw anything layered above the game's own UI.

        Nothing by default. The extension point exists so a subclass can add
        a layer *without* restating the frame loop: `SandboxApplication` used
        to override `_render()` wholesale to draw its tool overlay, and in
        doing so quietly dropped the render graph and the game's `UIManager`
        from every sandbox frame.

        Called after `UIManager.render()` and before `UIRenderer.present()`,
        on both the direct and the render-graph path, so an overlay sits on
        top of the game's UI and is still composited by the backend.
        """

    def _render_frame_profile(self) -> None:
        """Draw the replay's scrub bar and the profiler, above everything else.

        Separate from `_render_overlays()` so a subclass that overrides that
        hook keeps the profiler.
        """
        controls = self._replay.controls
        if controls is not None:
            draw_replay_controls(
                controls,
                self._ui_renderer,
                self._window.width,
                self._window.height,
            )
        if self._frame_profiler is None:
            return
        budget_ms = 1000.0 / self._target_fps if self._target_fps > 0 else None
        draw_frame_profile(self._frame_profiler, self._ui_renderer, budget_ms)

    def _render_ui(self) -> None:
        """Draw the game's UI, the overlays and the profiler, and present it."""
        self._ui_manager.render(self._ui_renderer)
        self._render_overlays()
        self._render_frame_profile()
        self._ui_renderer.present()

    def _render_direct(self, alpha: float) -> None:
        """Draw straight to the window, for backends with no render graph.

        Args:
            alpha: Interpolation factor between the last two fixed steps.
        """
        self._window.clear()
        self._scene_manager.render(self._world_renderer, self._ui_renderer, alpha)
        self._render_ui()
        self._window.present()

    @staticmethod
    def _screen_area(graph: RenderGraph) -> tuple[int, int, int, int]:
        """Where the picture is on screen, y down from the top.

        `RenderGraph.screen_rect` counts y up from the bottom.
        """
        x, y, width, height = graph.screen_rect
        return x, graph.window_size[1] - y - height, width, height

    def _scaled_ui_area(self) -> Rect | None:
        """Where on screen the UI is drawn larger or smaller than laid out.

        None when it is drawn as it is, or the renderer cannot scale it.
        """
        graph = self._render_graph
        if graph is None or not isinstance(self._ui_renderer, ScaledUIRenderer):
            return None
        x, y, width, height = self._screen_area(graph)
        if (width, height) == (graph.fbo_manager.width, graph.fbo_manager.height):
            return None
        return Rect(x, y, width, height)

    def _render_scaled_ui(self, area: Rect) -> None:
        """Draw the UI into `area` of the screen, at the screen's resolution."""
        renderer: object = self._ui_renderer
        graph = self._render_graph
        if graph is None or not isinstance(renderer, ScaledUIRenderer):
            return
        size = (graph.fbo_manager.width, graph.fbo_manager.height)
        renderer.set_view(size, area)
        try:
            self._render_ui()
        finally:
            renderer.set_view(size, None)

    def _render_with_graph(self, alpha: float) -> None:
        """Draw through the multi-pass render graph (wgpu backend).

        The world is drawn into an offscreen buffer, every other registered
        pass then runs in registration order, and UI is drawn on top. A scene
        still configures each pass's per-frame state (a camera, a set of
        lights); this method only executes them.

        Args:
            alpha: Interpolation factor between the last two fixed steps.
        """
        if self._render_graph is None:
            return

        # Honour the configured clear colour, as the direct path does through
        # window.clear().
        world_fbo = self._render_graph.fbo_manager.get_or_create("world")
        world_fbo.bind()
        world_fbo.clear(self._config_manager.config.display.default_color)

        # Render scenes straight into the world FBO. This is where the
        # world is drawn: there is no "world" pass, because the bind above
        # has to happen *before* the scenes render and every pass runs
        # after them.
        # Re-bound before *each* stacked scene, not once: a scene below
        # may still execute a pass itself and leave its output bound.
        self._scene_manager.render(
            self._world_renderer, self._ui_renderer, alpha, before_each=world_fbo.bind
        )

        # Every other pass, in the order its bootstrap registered them --
        # light/composite/post-process (whichever exist) and finally
        # `"final"`, which blits the result to the screen. A pass that
        # declared `after_ui` is held back; see below.
        #
        # The UI goes on past lighting and post-processing, and lands where
        # the world does. Drawn at the size it is laid out, that is into the
        # buffer `"final"` blits; scaled, it is onto the screen after the
        # blit, so its text is as sharp as the window.
        from pyguara.graphics.pipeline.passes.final_pass import FinalPass

        final = self._render_graph.get_pass("final")
        ui_drawn = False
        for render_pass in self._render_graph.passes:
            if not render_pass.enabled or render_pass.after_ui:
                continue
            if render_pass is final and isinstance(final, FinalPass):
                output = self._render_graph.fbo_manager.get_or_create(
                    final.input_fbo_name
                )
                area = self._scaled_ui_area()
                if area is None:
                    output.bind()
                    self._render_ui()
                render_pass.execute(self._render_graph)
                if area is not None:
                    output.unbind()
                    self._render_scaled_ui(area)
                ui_drawn = True
                continue
            render_pass.execute(self._render_graph)

        if not ui_drawn:
            self._render_ui()

        # Passes that must sit on top of everything the game drew, the
        # game's own UI included. An editor overlay registered as an
        # ordinary pass runs mid-chain, and the HUD then composites over
        # it -- which reads as the editor being *behind* the game.
        for render_pass in self._render_graph.passes:
            if render_pass.enabled and render_pass.after_ui:
                render_pass.execute(self._render_graph)

        # Present to display
        self._window.present()

    def shutdown(self) -> None:
        """Release every resource the application owns.

        Called automatically when `run()` returns, including on the exception
        path, and safe to call again afterwards.

        What feeds the game stops first, then the scenes and the run end while
        everything they use is still there, and the window goes last. Each
        step is isolated: a failure in one is logged and the rest still run.
        """
        if self._has_shut_down:
            return
        self._has_shut_down = True

        self.logger.info("Shutting down application")

        steps: list[tuple[str, Callable[[], None]]] = []
        if self._code_reloader is not None:
            steps.append(("code hot-reload stop", self._code_reloader.stop))
        if self._asset_reload_watcher is not None:
            steps.append(("asset hot-reload stop", self._asset_reload_watcher.stop))
        steps += [
            # Its worker threads outlive the loop otherwise.
            ("decode pool stop", self._resource_manager.shutdown_decode_pool),
            ("scene cleanup", self._scene_manager.cleanup),
            ("run scope end", self._container.end_run_scope),
            ("UI release", self._ui_manager.shutdown),
            ("gamepad release", self._input_manager.shutdown),
            ("audio shutdown", self._audio_system.shutdown),
        ]
        if self._render_graph is not None:
            steps.append(("render graph release", self._render_graph.release))
        steps.append(("window close", self._window.close))

        for name, step in steps:
            try:
                step()
            except Exception:
                self.logger.error(f"Error during {name}; continuing.", exc_info=True)

        # Last: it owns the logger everything above reports through.
        self._log_manager.shutdown()
