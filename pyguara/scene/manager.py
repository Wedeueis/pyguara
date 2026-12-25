"""Scene management system."""

import contextlib
import weakref
from collections.abc import Callable
from dataclasses import dataclass

from pyguara.columnar.view import TableView, remember_positions
from pyguara.common.components import Transform
from pyguara.di.container import DIContainer
from pyguara.di.exceptions import ServiceNotFoundException
from pyguara.graphics.protocols import IRenderer, UIRenderer
from pyguara.log import get_logger
from pyguara.resources.manager import ResourceManager
from pyguara.scene.base import Scene
from pyguara.scene.transitions import Transition, TransitionManager
from pyguara.scripting.coroutines import CoroutineManager

logger = get_logger(__name__)


@dataclass
class StackEntry:
    """A scene retained on the stack, plus the pause_below it was pushed with."""

    scene: Scene
    pause_below: bool


@dataclass
class LayerEntry:
    """A persistent layer: a scene held outside the stack.

    Attributes:
        scene: The layer's scene.
        order: Render order among layers; lower draws first. Every layer
            draws above the whole scene stack.
        sequence: Insertion counter, breaking ties between equal orders so
            the order two layers were added in is the order they draw in.
        paused: Whether the game has paused this layer's updates. A paused
            layer still renders.
    """

    scene: Scene
    order: int
    sequence: int
    paused: bool = False


class SceneManager:
    """Coordinator for scene transitions and lifecycle."""

    def __init__(self) -> None:
        """Initialize Scene Manager."""
        self._scenes: dict[str, Scene] = {}
        self._screen_size: tuple[int, int] | None = None
        # What exited scenes had loaded, kept until the next one is in.
        self._leaving_assets: list[dict[str, ResourceManager]] = []
        self._current_scene: Scene | None = None
        self._container: DIContainer | None = None  # Store container ref
        self._transition_manager = TransitionManager()
        self._pending_scene: str | None = None

        # Scene stack for overlays (pause menus, etc.). `_current_pause_below`
        # tracks the pause_below the *current* scene was activated with
        # (False for the base scene); each StackEntry carries the
        # pause_below that applied when that scene was itself current.
        self._stack: list[StackEntry] = []
        self._current_pause_below: bool = False

        # Persistent layers, in render order. Deliberately *not* part of
        # `_stack`: `switch_to()` unwinds the stack, which is exactly what a
        # run-wide HUD must survive.
        self._layers: list[LayerEntry] = []
        self._layer_sequence = 0

        # Scenes entered and not yet exited, the ones there is something to
        # tear down for. During a transition that is neither `_current_scene`
        # nor the pending one alone.
        self._live: weakref.WeakSet[Scene] = weakref.WeakSet()

        # Scenes that have exited since they were last wired. An exit drops
        # a scene's systems and disposes its scope, so entering one of these
        # again wires it afresh first.
        self._exited: weakref.WeakSet[Scene] = weakref.WeakSet()

    def set_container(self, container: DIContainer) -> None:
        """Receive the DI container and wire every scene with it.

        Scenes registered before the container arrived are wired here.
        Without this, `register()` silently skipped `resolve_dependencies()`
        and left the scene live but with no camera, render system or engine
        systems -- surfacing much later as an assertion inside `render()`.

        Args:
            container: The application's DI container.
        """
        self._container = container
        for scene in self._scenes.values():
            if scene.container is None:
                scene.resolve_dependencies(container)

    @property
    def current_scene(self) -> Scene | None:
        """Get the currently active scene."""
        return self._current_scene

    @property
    def scenes(self) -> tuple[Scene, ...]:
        """Every registered scene, active or not, in registration order."""
        return tuple(self._scenes.values())

    def register(self, scene: Scene) -> None:
        """Add a scene under its name, wiring it if the container is available.

        Registering before `set_container()` is fine: the scene is wired when
        the container arrives. Registering a scene that is already registered
        changes nothing, so it is not wired twice.

        Args:
            scene: The scene to register. Replaces any scene already
                registered under the same name, which is logged since the
                displaced scene becomes unreachable.
        """
        existing = self._scenes.get(scene.name)
        if existing is scene:
            return
        if existing is not None:
            logger.warning(
                f"Replacing the scene already registered as '{scene.name}'. "
                f"The previous one is now unreachable by name."
            )

        self._scenes[scene.name] = scene

        if self._container:
            scene.resolve_dependencies(self._container)

    def set_screen_size(self, width: int, height: int) -> None:
        """Set the size of the picture, for transitions and the scenes' cameras.

        A camera that a scene gave a size of its own, as for a split screen,
        keeps it.

        Args:
            width: Screen width in pixels
            height: Screen height in pixels
        """
        self._transition_manager.set_screen_size(width, height)
        before, self._screen_size = self._screen_size, (width, height)
        for scene in self._scenes.values():
            camera = scene.camera
            if camera is not None and camera.viewport_size == before:
                camera.set_viewport_size(width, height)

    def switch_to(self, scene_name: str, transition: Transition | None = None) -> None:
        """Replace the whole scene stack with one scene.

        Every scene currently on the stack is exited, top-down, before the new
        one is activated. A switch requested while a transition is already
        running is ignored, so the in-flight one finishes rather than leaving
        a half-entered scene behind.

        Args:
            scene_name: Name of the scene to switch to.
            transition: Optional transition effect. Switches immediately when
                None.

        Raises:
            ValueError: If `scene_name` is not registered.
        """
        if scene_name not in self._scenes:
            raise ValueError(f"Scene '{scene_name}' not registered.")

        self._assert_not_a_layer(scene_name, f"switch to '{scene_name}'")

        if self._reject_during_transition(f"switch to '{scene_name}'"):
            return

        target_scene = self._scenes[scene_name]
        from_scene = self._current_scene

        # The stack is unwound as part of leaving, LIFO, after the current
        # scene exits. A bare `.clear()` abandoned every scene underneath --
        # still holding its EntityManager, systems and physics bodies --
        # without ever calling on_exit(), the exact leak cleanup() was
        # written to avoid.
        def leave_everything() -> None:
            if from_scene is not None:
                self._exit_scene(from_scene)
            self._unwind_stack()

        if transition:
            # Use transition
            self._pending_scene = scene_name

            # Deferred to on_from_hidden so a fade-out still has the outgoing
            # scene alive to render.
            on_from_hidden: Callable[[], None] | None = leave_everything

            def on_complete() -> None:
                self._current_scene = target_scene
                self._current_pause_below = False
                self._pending_scene = None

            self._transition_manager.start_transition(
                transition,
                from_scene,
                target_scene,
                on_complete,
                on_from_hidden=on_from_hidden,
                on_to_shown=lambda: self._enter_scene(target_scene),
            )
        else:
            # Immediate switch
            leave_everything()

            self._current_scene = target_scene
            self._current_pause_below = False
            self._enter_scene(target_scene)

    def push_scene(
        self,
        scene_name: str,
        pause_below: bool = True,
        transition: Transition | None = None,
    ) -> None:
        """Push a new scene onto the stack.

        Args:
            scene_name: Name of scene to push
            pause_below: If True, scenes below this one won't update
            transition: Optional transition effect

        Raises:
            ValueError: If `scene_name` is not registered, or is already on the
                stack: a scene has one world, to enter and exit once.
        """
        if scene_name not in self._scenes:
            raise ValueError(f"Scene '{scene_name}' not registered.")

        self._assert_not_a_layer(scene_name, f"push '{scene_name}'")

        if self._reject_during_transition(f"push '{scene_name}'"):
            return

        target_scene = self._scenes[scene_name]
        if self._is_stacked(target_scene):
            raise ValueError(
                f"Cannot push '{scene_name}': it is already on the scene stack. "
                f"Pop back to it, or register a second instance under a name of "
                f"its own."
            )

        # Pause current scene if it exists -- happens synchronously
        # regardless of transition, since the scene underneath stays alive
        # either way; only the incoming scene's enter is transition-gated.
        if self._current_scene is not None:
            self._pause_scene(self._current_scene)
            self._stack.append(
                StackEntry(self._current_scene, self._current_pause_below)
            )

        if transition:
            # Use transition
            self._pending_scene = scene_name

            def on_complete() -> None:
                self._current_scene = target_scene
                self._current_pause_below = pause_below
                self._pending_scene = None

            self._transition_manager.start_transition(
                transition,
                self._current_scene,
                target_scene,
                on_complete,
                on_from_hidden=None,
                on_to_shown=lambda: self._enter_scene(target_scene),
            )
        else:
            # Immediate push
            self._current_scene = target_scene
            self._current_pause_below = pause_below
            self._enter_scene(target_scene)

    def pop_scene(self, transition: Transition | None = None) -> Scene | None:
        """Return to the scene beneath the current one.

        A pop requested while a transition is already running is ignored.

        Args:
            transition: Optional transition effect. Pops immediately when None.

        Returns:
            The scene that was popped, or None if the stack was empty or a
            transition was already in flight.
        """
        if not self._stack:
            # No scenes to pop back to
            return None

        if self._reject_during_transition("pop"):
            return None

        popped_scene = self._current_scene
        entry = self._stack[-1]
        previous_scene = entry.scene
        previous_pause_below = entry.pause_below

        if transition:
            # Use transition. The popped scene's exit -- and the previous
            # scene's resume -- fire through the transition's callbacks
            # rather than synchronously, so a fade-out still has the
            # outgoing scene alive to render.
            on_from_hidden: Callable[[], None] | None = None
            if popped_scene is not None:
                captured_popped_scene = popped_scene
                on_from_hidden = lambda: self._exit_scene(captured_popped_scene)  # noqa: E731

            def on_to_shown() -> None:
                self._resume_scene(previous_scene)

            def on_complete() -> None:
                # Only now drop the entry. Popping it up front left the
                # previous scene both off the stack and not yet current, so a
                # cleanup() during the transition never exited it.
                if self._stack and self._stack[-1] is entry:
                    self._stack.pop()
                self._current_scene = previous_scene
                self._current_pause_below = previous_pause_below

            self._transition_manager.start_transition(
                transition,
                popped_scene,
                previous_scene,
                on_complete,
                on_from_hidden=on_from_hidden,
                on_to_shown=on_to_shown,
            )
        else:
            # Immediate pop
            self._stack.pop()
            if popped_scene is not None:
                self._exit_scene(popped_scene)
            self._current_scene = previous_scene
            self._current_pause_below = previous_pause_below
            self._resume_scene(previous_scene)

        return popped_scene

    # -- Persistent layers --

    @property
    def layers(self) -> tuple[str, ...]:
        """Names of the active persistent layers, in render order."""
        return tuple(entry.scene.name for entry in self._layers)

    def has_layer(self, scene_name: str) -> bool:
        """Report whether a scene is currently an active layer.

        Args:
            scene_name: Name of the scene to look for.

        Returns:
            True if that scene is an active layer.
        """
        return self._layer_entry(scene_name) is not None

    def add_layer(self, scene_name: str, order: int = 0) -> None:
        """Activate a scene as a persistent layer above the scene stack.

        A layer lives outside the stack, so `switch_to()` leaves it alone: a
        HUD can outlive a change of world scene.

        Layers draw above every scene in the stack and above an in-flight
        transition, in `order` then insertion order, and keep updating during
        a transition. `pause_below` does not apply to a layer in either
        direction; use `pause_layer()` to freeze one.

        Args:
            scene_name: Name of the registered scene to activate.
            order: Render order among layers; lower draws first. A modal
                that must cover the HUD is a layer with a higher order.

        Raises:
            ValueError: If the scene is not registered, or is already in use
                as the current scene or on the stack -- one scene cannot be
                both, since each would enter and exit it independently.
        """
        if scene_name not in self._scenes:
            raise ValueError(f"Scene '{scene_name}' not registered.")

        if self.has_layer(scene_name):
            logger.warning(
                f"Scene '{scene_name}' is already an active layer; nothing was changed."
            )
            return

        scene = self._scenes[scene_name]
        if self._is_stacked(scene):
            raise ValueError(
                f"Scene '{scene_name}' is already live in the scene stack and "
                f"cannot also be a layer: the stack and the layer list would "
                f"each enter and exit it independently."
            )

        self._layer_sequence += 1
        self._layers.append(LayerEntry(scene, order, self._layer_sequence))
        self._layers.sort(key=lambda entry: (entry.order, entry.sequence))
        self._enter_scene(scene)

    def remove_layer(self, scene_name: str) -> Scene | None:
        """Deactivate a persistent layer, exiting its scene.

        Args:
            scene_name: Name of the layer to remove.

        Returns:
            The scene that was removed, or None if it was not an active
            layer.
        """
        entry = self._layer_entry(scene_name)
        if entry is None:
            return None

        self._layers.remove(entry)
        self._exit_scene(entry.scene)
        return entry.scene

    def pause_layer(self, scene_name: str) -> bool:
        """Stop updating a layer, while it keeps rendering.

        What a pause menu calls when the HUD underneath it should freeze.

        Args:
            scene_name: Name of the layer to pause.

        Returns:
            True if a live, unpaused layer was paused.
        """
        entry = self._layer_entry(scene_name)
        if entry is None or entry.paused:
            return False
        entry.paused = True
        self._pause_scene(entry.scene)
        return True

    def resume_layer(self, scene_name: str) -> bool:
        """Resume updating a paused layer.

        Args:
            scene_name: Name of the layer to resume.

        Returns:
            True if a paused layer was resumed.
        """
        entry = self._layer_entry(scene_name)
        if entry is None or not entry.paused:
            return False
        entry.paused = False
        self._resume_scene(entry.scene)
        return True

    def _layer_entry(self, scene_name: str) -> LayerEntry | None:
        """Find an active layer by scene name.

        Args:
            scene_name: Name to look for.

        Returns:
            The entry, or None.
        """
        return next(
            (entry for entry in self._layers if entry.scene.name == scene_name), None
        )

    def _active_layer_scenes(self) -> list[Scene]:
        """Return the layer scenes that should receive updates, in order."""
        return [entry.scene for entry in self._layers if not entry.paused]

    def _assert_not_a_layer(self, scene_name: str, action: str) -> None:
        """Refuse to put an active layer into the scene stack as well.

        Args:
            scene_name: The scene being pushed or switched to.
            action: Human-readable description, for the message.

        Raises:
            ValueError: If that scene is an active layer.
        """
        if self.has_layer(scene_name):
            raise ValueError(
                f"Cannot {action}: scene '{scene_name}' is an active "
                f"persistent layer. Remove the layer first, or use a "
                f"different scene -- one scene cannot be in the stack and a "
                f"layer at once."
            )

    def is_transitioning(self) -> bool:
        """Check if a scene transition is in progress.

        Returns:
            True if transition is active
        """
        return self._transition_manager.is_transitioning()

    def fixed_update(self, fixed_dt: float) -> None:
        """Fixed-rate update for physics and deterministic game logic.

        Called at a fixed rate (60 Hz by default) whatever the display
        framerate. For each active scene, in order:

        1. Snapshot the previous pose of every `Transform` with
           `interpolate=True`, and the `previous_position` of every drawn
           table that has one, before any system moves them.
        2. Tick the scene's own `SystemManager`.
        3. Call the scene's `fixed_update()`.
        4. Flush the scene's `EntityManager`.

        Args:
            fixed_dt: Fixed delta time in seconds.
        """
        # Layers tick first and keep ticking during a transition: they sit
        # outside the stack, so the stack's pause and transition gates are
        # not theirs, and a persistent HUD freezing mid-fade is the thing
        # layers exist to avoid.
        for scene in self._active_layer_scenes():
            self._snapshot_interpolated(scene)
            scene.system_manager.update(fixed_dt)
            scene.fixed_update(fixed_dt)
            scene.entity_manager.flush_pending_removals()

        if self.is_transitioning():
            return

        # Find which scenes should update based on pause_below flags
        scenes_to_update = self._get_active_scenes()

        for scene in scenes_to_update:
            self._snapshot_interpolated(scene)

        # Fixed update all active scenes (in order, bottom to top)
        for scene in reversed(scenes_to_update):
            scene.system_manager.update(fixed_dt)
            scene.fixed_update(fixed_dt)
            scene.entity_manager.flush_pending_removals()

    def _snapshot_interpolated(self, scene: Scene) -> None:
        """Record this tick's starting pose for every interpolated entity and row.

        Args:
            scene: The scene whose entities to snapshot.
        """
        for entity in scene.entity_manager.get_entities_with(Transform):
            transform = entity.get_component(Transform)
            if transform.interpolate:
                transform.previous_position = transform.position
                transform.previous_rotation = transform.rotation
        for entity in scene.entity_manager.get_entities_with(TableView):
            remember_positions(entity.get_component(TableView).table)

    def update(self, dt: float, alpha: float = 1.0) -> None:
        """Variable-rate update for UI and smooth animations.

        Called once per frame at display framerate.

        Args:
            dt: Delta time in seconds (variable).
            alpha: How far this frame sits between the last two fixed steps,
                which each scene can read as `render_alpha`.
        """
        # Update transition
        self._transition_manager.update(dt)
        if self._leaving_assets and not self.is_transitioning():
            self._release_leaving_assets()

        for scene in self._active_layer_scenes():
            self._update_scene(scene, dt, alpha)

        if self.is_transitioning():
            return

        # Update all active scenes (in order, bottom to top)
        scenes_to_update = self._get_active_scenes()
        for scene in reversed(scenes_to_update):
            self._update_scene(scene, dt, alpha)

    @staticmethod
    def _update_scene(scene: Scene, dt: float, alpha: float) -> None:
        """Update a scene's systems, then the scene, then its camera.

        The scene sees what its systems just did, and the camera goes where
        both have put what it follows.
        """
        scene.render_alpha = alpha
        scene.system_manager.variable_update(dt)
        scene.update(dt)
        if scene.camera is not None:
            scene.camera.update(dt, alpha)

    def _get_active_scenes(self) -> list[Scene]:
        """Get list of scenes that should receive updates.

        Uniform walk, no index arithmetic: start at the current scene with
        its own pause_below as the gate; walk the stack top-down, stopping
        as soon as the gate is True, otherwise including that entry's scene
        and updating the gate to *that entry's own* pause_below.

        Returns:
            List of active scenes based on pause_below flags.
        """
        scenes_to_update: list[Scene] = []
        if self._current_scene is None:
            return scenes_to_update

        scenes_to_update.append(self._current_scene)
        gate = self._current_pause_below

        for entry in reversed(self._stack):
            if gate:
                break
            scenes_to_update.append(entry.scene)
            gate = entry.pause_below

        return scenes_to_update

    def render(
        self,
        world_renderer: IRenderer,
        ui_renderer: UIRenderer,
        alpha: float = 1.0,
        *,
        before_each: Callable[[], None] | None = None,
    ) -> None:
        """Render current scene and transition effects.

        Args:
            world_renderer: World rendering interface
            ui_renderer: UI rendering interface
            alpha: How far the current frame sits between the last two fixed
                steps (`accumulator / fixed_dt`), for `Transform.interpolate`
                entities. Set on each scene as `render_alpha` immediately
                before that scene's `render()` runs, rather than threaded as
                a `Scene.render()` parameter -- every one of the 9 demos
                already overrides that exact two-parameter signature, so
                adding a third would force a mechanical change across all of
                them for a value only the base default combination uses.
            before_each: Called immediately before every scene's `render()`,
                bottom of the stack to the top. `Application` uses it to
                re-bind the world render target: a scene that runs a
                render-graph pass itself leaves that pass's output buffer
                bound, and without this the scene stacked above it would
                draw its whole frame into that buffer instead of the world
                -- which is how a garden pushed over its title screen
                drew nothing at all.
        """
        if self.is_transitioning():
            # Transition manager handles rendering during transition
            self._transition_manager.render(world_renderer, ui_renderer)
        else:
            # Render all scenes in the stack (bottom to top)
            for entry in self._stack:
                if before_each is not None:
                    before_each()
                entry.scene.render_alpha = alpha
                entry.scene.render(world_renderer, ui_renderer)

            # Render current scene on top
            if self._current_scene:
                if before_each is not None:
                    before_each()
                self._current_scene.render_alpha = alpha
                self._current_scene.render(world_renderer, ui_renderer)

        # Layers last, above the stack *and* above a transition. A paused
        # layer still renders -- pausing stops its updates, not its pixels.
        for layer in self._layers:
            if before_each is not None:
                before_each()
            layer.scene.render_alpha = alpha
            layer.scene.render(world_renderer, ui_renderer)

    def cleanup(self) -> None:
        """Tear down every live scene, LIFO, exiting each exactly once.

        Persistent layers go first (they draw on top), then the current
        scene (entered last), then the stack top-down. A transition in
        progress is dropped, and a scene it had entered exits too.
        """
        # Layers first: they draw above the stack, and LIFO teardown means
        # the topmost thing goes first.
        leaving = [layer.scene for layer in reversed(self._layers)]
        for scene in (self._transition_target(), self._current_scene):
            if scene is not None:
                leaving.append(scene)
        leaving += [entry.scene for entry in reversed(self._stack)]
        self._transition_manager.cancel()
        self._pending_scene = None
        self._layers.clear()
        self._current_scene = None
        self._current_pause_below = False
        self._stack.clear()

        # During a transition the one on its way in may not have entered yet,
        # and the one on its way out may have exited already.
        for scene in leaving:
            if scene in self._live:
                self._exit_scene(scene)
        self._release_leaving_assets()

    def _is_stacked(self, scene: Scene) -> bool:
        """Whether a scene is the current one or anywhere beneath it."""
        return scene is self._current_scene or any(
            entry.scene is scene for entry in self._stack
        )

    def _transition_target(self) -> Scene | None:
        """Return the scene an in-flight transition is moving to, if any.

        Returns:
            The pending scene, or None when nothing is transitioning.
        """
        if self._pending_scene is None:
            return None
        return self._scenes.get(self._pending_scene)

    def _unwind_stack(self) -> None:
        """Exit and discard every stacked scene, top-down."""
        for entry in reversed(self._stack):
            self._exit_scene(entry.scene)
        self._stack.clear()

    def _reject_during_transition(self, action: str) -> bool:
        """Refuse a stack change while a transition is running.

        Letting a second request through replaced the pending scene, so the
        first target was skipped without ever receiving `on_enter()` while its
        predecessor had already been exited.

        Args:
            action: Human-readable description, for the log message.

        Returns:
            True if the caller should return without doing anything.
        """
        if not self.is_transitioning():
            return False
        logger.warning(
            f"Ignoring request to {action}: a scene transition is already in "
            f"progress. Wait for is_transitioning() to return False."
        )
        return True

    def _enter_scene(self, scene: Scene) -> None:
        """Run a scene's enter hook, wiring it again first if it has exited.

        An exit drops the scene's systems and disposes its scope, so a scene
        entered a second time, say back to the menu from a game, would
        otherwise run without its engine systems.
        """
        if scene in self._exited and self._container is not None:
            self._exited.discard(scene)
            scene.resolve_dependencies(self._container)
        # Before the hook: one that fails half way has something to undo.
        self._live.add(scene)
        scene.on_enter()

    def _exit_scene(self, scene: Scene) -> None:
        """Run a scene's exit hook and guarantee its resources are torn down.

        Calls `scene.run_teardown()`, `scene.system_manager.cleanup()` and
        disposes `scene.scope` directly rather than relying on
        `scene.on_exit()` to do it: existing scenes already override
        `on_exit()` without calling `super()`, so a base-class default there
        wouldn't reliably fire. `scope.dispose()` runs last, after
        `on_exit()`, so scoped services are still resolvable during a
        scene's own exit-time cleanup. A step that raises is logged, and the
        rest still run.
        """
        self._live.discard(scene)
        for step in (
            scene.on_exit,
            scene.run_teardown,
            lambda: self._drop_subscriptions(scene),
            lambda: self._stop_coroutines(scene),
            scene.system_manager.cleanup,
            scene.release_world,
        ):
            try:
                step()
            except Exception as error:
                logger.exception(
                    error,
                    f"Exiting scene '{scene.name}' failed in part; the rest of "
                    f"its teardown still runs.",
                )
        if scene.scope is not None:
            scene.scope.dispose()
        self._exited.add(scene)
        self._leaving_assets.append(scene.take_held_assets())

    def _drop_subscriptions(self, scene: Scene) -> None:
        """Forget every handler a scene or one of its systems subscribed."""
        # Every subscription the scene or one of its systems made, by owner.
        # A handler that outlives its scene does not merely linger: it fires
        # again for the next one, and keeps the old world in memory.
        for owner in (scene, *scene.system_manager.get_all_systems()):
            scene.event_dispatcher.clear_subscribers(owner=owner)

    def _stop_coroutines(self, scene: Scene) -> None:
        """Stop every coroutine a scene started."""
        # Coroutines the scene started, by the same owner-tag mechanism and
        # for the same reason: `CoroutineManager` is an app-global singleton,
        # so a sequence left running would tick in the next scene, against
        # entities that no longer exist.
        #
        # Treated as optional, like `Application` treats `RenderGraph`: a
        # hand-built container need not register it, and a scene exit must
        # not fail because the service a *tidy-up* step wanted is absent.
        if self._container is not None:
            with contextlib.suppress(ServiceNotFoundException):
                self._container.get(CoroutineManager).stop_by(scene)

    def _release_leaving_assets(self) -> None:
        """Free what exited scenes had loaded and no live scene holds."""
        leaving, self._leaving_assets = self._leaving_assets, []
        for held in leaving:
            by_manager: dict[ResourceManager, list[str]] = {}
            for path, resources in held.items():
                by_manager.setdefault(resources, []).append(path)
            for resources, paths in by_manager.items():
                resources.unload_with_dependencies(paths)

    def _pause_scene(self, scene: Scene) -> None:
        """Run a scene's pause hook and guarantee its SystemManager is disabled.

        Same reasoning as `_exit_scene()`: calls `set_enabled(False)` directly
        rather than trusting every `on_pause()` override to call `super()`.
        """
        scene.on_pause()
        scene.system_manager.set_enabled(False)

    def _resume_scene(self, scene: Scene) -> None:
        """Run a scene's resume hook and guarantee its SystemManager is re-enabled.

        Same reasoning as `_exit_scene()`: calls `set_enabled(True)` directly
        rather than trusting every `on_resume()` override to call `super()`.
        """
        scene.on_resume()
        scene.system_manager.set_enabled(True)
