"""Base scene abstraction."""

from __future__ import annotations

import math
from collections.abc import Callable, Generator
from typing import TYPE_CHECKING, Any, ClassVar, TypeVar, overload

from pyguara.ai.ai_system import AISystem
from pyguara.ai.steering_system import SteeringSystem
from pyguara.animation.tweener import TweenSystem
from pyguara.audio.audio_source_system import AudioSourceSystem
from pyguara.audio.audio_system import IAudioSystem
from pyguara.columnar.view import TableView, submit_table
from pyguara.common.components import Transform, render_pose, set_parent
from pyguara.common.types import Vector2
from pyguara.di.container import DIContainer, DIScope  # Import Container

if TYPE_CHECKING:
    from pyguara.application.application import Application
    from pyguara.i18n import Translator
    from pyguara.input.manager import InputManager
    from pyguara.physics.physics_system import PhysicsSystem
    from pyguara.physics.protocols import IPhysicsEngine
    from pyguara.scene.manager import SceneManager
    from pyguara.scripting.coroutines import Coroutine
    from pyguara.ui.manager import UIManager
from pyguara.di.exceptions import ServiceNotFoundException
from pyguara.ecs.entity import Entity
from pyguara.ecs.events import EntityDestroyed
from pyguara.ecs.manager import EntityManager
from pyguara.events.dispatcher import EventDispatcher
from pyguara.events.resources import ResourceReloaded
from pyguara.graphics.animation_system import AnimationSystem
from pyguara.graphics.components.camera import Camera2D
from pyguara.graphics.components.sprite import Sprite
from pyguara.graphics.lighting.components import AmbientLight
from pyguara.graphics.lighting.light_system import LightingSystem
from pyguara.graphics.lighting.passes import ensure_light_passes
from pyguara.graphics.pipeline.graph import RenderGraph
from pyguara.graphics.pipeline.passes.light_pass import LightPass
from pyguara.graphics.pipeline.render_system import RenderSystem
from pyguara.graphics.protocols import IRenderer, TextureFactory, UIRenderer
from pyguara.log import get_logger
from pyguara.prefabs.factory import PrefabFactory
from pyguara.prefabs.loader import PrefabCache
from pyguara.prefabs.registry import ComponentRegistry
from pyguara.random.service import RandomService
from pyguara.resources.manager import ResourceManager
from pyguara.resources.types import Resource, Texture
from pyguara.systems.manager import SystemManager
from pyguara.systems.phases import Phase
from pyguara.tilemap.components import TilemapView
from pyguara.tilemap.renderer import TilemapRenderer
from pyguara.tilemap.system import TilemapSystem
from pyguara.tilemap.tilemap import Tilemap

# Priority band reserved for engine-registered systems on a scene's
# SystemManager (TilemapSystem=110, TweenSystem=120, SteeringSystem=150,
# AISystem=200, AudioSourceSystem=250, AnimationSystem=300). Game/scene
# systems should register at `Phase.LOGIC` or later.
ENGINE_SYSTEM_PRIORITY_MIN = 100
ENGINE_SYSTEM_PRIORITY_MAX = 399
GAME_SYSTEM_PRIORITY_MIN = Phase.LOGIC

# What `use_physics()` and `use_lighting()` register, after the game's own
# systems so that this tick's decisions are in this tick's simulation, and a
# light is where its carrier ends up. A system that reads the result of the
# physics step goes between the last two, at `Phase.POST`.
TRIGGER_SYSTEM_PRIORITY = Phase.PHYSICS - 10
JOINT_SYSTEM_PRIORITY = Phase.PHYSICS - 5
PHYSICS_SYSTEM_PRIORITY = Phase.PHYSICS
LIGHTING_SYSTEM_PRIORITY = Phase.PRESENTATION


logger = get_logger(__name__)

_T = TypeVar("_T")
_R = TypeVar("_R", bound=Resource)


class SceneNotReadyError(RuntimeError):
    """A scene asked for an engine service before it was given a container.

    The container arrives in `Scene.resolve_dependencies()`, which runs when
    the scene is registered with a `SceneManager`, so a service is there from
    `on_enter()` onwards and never in `__init__`.
    """


class Scene:
    """Base class for all game scenes. Every lifecycle hook is optional.

    Manages the lifecycle of a specific game state (Menu, Gameplay, etc).

    Owns its own world: `entity_manager` and `system_manager` are private to
    this scene, so a scene pushed over another (e.g. a pause menu) never sees
    or affects the entities/systems underneath it. `resolve_dependencies()`
    populates `system_manager` with `default_systems` plus `camera` and
    `render_system`, all live before `on_enter()` ever runs.

    Attributes:
        default_systems: The engine systems a scene starts with. A subclass
            that does without some names the rest.
    """

    default_systems: ClassVar[tuple[type[Any], ...]] = (
        TilemapSystem,
        TweenSystem,
        SteeringSystem,
        AISystem,
        AudioSourceSystem,
        AnimationSystem,
    )

    def __init__(
        self,
        name: str | None = None,
        event_dispatcher: EventDispatcher | None = None,
    ) -> None:
        """Initialize the scene.

        Args:
            name: What the `SceneManager` registers the scene under. Defaults
                to the class name.
            event_dispatcher: The dispatcher to publish and subscribe on.
                When omitted, the engine supplies the application's own in
                `resolve_dependencies()`, so it is there from `on_enter()`.
        """
        self.name = name if name is not None else type(self).__name__
        self._event_dispatcher = event_dispatcher
        self.entity_manager = EntityManager()
        self.system_manager = SystemManager()

        # Built in resolve_dependencies() from the active renderer, and read
        # through the properties below. Their names leave `_camera` and the
        # like to the game's own scenes.
        self._scene_camera: Camera2D | None = None
        self._scene_render_system: RenderSystem | None = None
        self._scene_prefab_factory: PrefabFactory | None = None

        # Whether `render()` skips sprites wholly outside the camera's view.
        # Off for a scene whose materials draw beyond a sprite's own box.
        self.cull_sprites = True

        # New: Application will set this before on_enter
        self.container: DIContainer | None = None

        # Built in resolve_dependencies(): one DIScope per visit, disposed by
        # SceneManager._exit_scene() when this scene exits, and built again
        # if it is entered again. For
        # a scope spanning multiple scenes -- a roguelike run outliving its
        # floor transitions -- see DIContainer.run_scope instead.
        self.scope: DIScope | None = None

        # Set by SceneManager.render() immediately before this scene's own
        # render() runs each frame. 1.0 = fully at the current fixed step --
        # a sane default before the first real render() call.
        self.render_alpha: float = 1.0

        # Callbacks registered through `on_teardown()`, run by
        # `SceneManager._exit_scene()`.
        self._teardown_callbacks: list[Callable[[], None]] = []
        # What `load()` holds until the scene exits.
        self._held_assets: dict[str, ResourceManager] = {}
        self._physics_engine: IPhysicsEngine | None = None
        self._tilemaps: TilemapRenderer | None = None
        self._republishing_removals = False

    def resolve_dependencies(self, container: DIContainer) -> None:
        """Call by the Application/SceneManager to inject the container.

        Builds this scene's engine systems, camera, render system, prefab
        factory, and DI scope (`self.scope`, for `SCOPED` services that live
        as long as the scene), before `on_enter()` runs. An override calls
        `super().resolve_dependencies(container)` first.

        Called again with the same container while the scene is wired, it
        changes nothing.

        Raises:
            RuntimeError: If the scene is still wired to another container.
        """
        if self.scope is not None and not self.scope.disposed:
            if container is self.container:
                return
            raise RuntimeError(
                f"Scene {self.name!r} is already wired to another container; "
                f"its systems and subscriptions are there. Exit it first, or "
                f"make a new one."
            )
        self.container = container
        self.scope = container.create_scope()
        if self._event_dispatcher is None:
            self._event_dispatcher = container.get(EventDispatcher)

        # EntityManager stays decoupled from the event system; this scene
        # subscribes to its removals and republishes them as EntityDestroyed.
        # Once only: a scene entered again after exiting is wired again, and
        # a second subscription would report every removal twice.
        if not self._republishing_removals:
            self.entity_manager.subscribe_entity_removed(
                self._dispatch_entity_destroyed
            )
            self._republishing_removals = True

        for system_type, priority, build in (
            (TilemapSystem, 110, lambda: TilemapSystem(self.entity_manager)),
            # A tween driving `transform.position` must be applied before
            # steering, AI or the scene's own update reads a position this
            # tick, or every reader is one frame behind the animation they
            # can see on screen.
            (TweenSystem, 120, lambda: TweenSystem(self.entity_manager)),
            (
                SteeringSystem,
                150,
                lambda: SteeringSystem(
                    self.entity_manager,
                    rng=container.get(RandomService).stream("steering"),
                ),
            ),
            (AISystem, 200, lambda: AISystem(self.entity_manager)),
            (
                AudioSourceSystem,
                250,
                lambda: AudioSourceSystem(
                    self.entity_manager,
                    container.get(IAudioSystem),  # type: ignore[type-abstract]
                    container.get(ResourceManager),
                ),
            ),
            (
                AnimationSystem,
                300,
                lambda: AnimationSystem(self.entity_manager, self.event_dispatcher),
            ),
        ):
            if system_type in self.default_systems:
                self.system_manager.register(
                    build(), priority=priority, system_type=system_type
                )
        self.system_manager.initialize()

        backend = container.get(IRenderer)  # type: ignore[type-abstract]
        # Until the game moves it, a world position is a screen position.
        self.camera = Camera2D(backend.width, backend.height)
        self.camera.position = Vector2(backend.width / 2, backend.height / 2)
        self.render_system = RenderSystem(backend)

        self.prefab_factory = PrefabFactory(
            self.entity_manager,
            container.get(ComponentRegistry),
            prefab_resolver=container.get(PrefabCache).load,
        )
        self.event_dispatcher.subscribe(ResourceReloaded, self._follow_map_reload)

    def _follow_map_reload(self, event: ResourceReloaded) -> None:
        """Show the new version of a map whose file changed."""
        assert self.container is not None
        for entity in self.entity_manager.get_entities_with(TilemapView):
            view = entity.get_component(TilemapView)
            if view.tilemap.path == event.key:
                view.tilemap = self.container.get(ResourceManager).load(
                    event.key, Tilemap
                )

    # -- What a scene draws and spawns with --------------------------------

    @property
    def camera(self) -> Camera2D:
        """The camera this scene is drawn with.

        Whatever turns a world position into a screen one from outside the
        frame reads this, as the editor's viewport does. A scene that draws
        with a camera of its own assigns it here.

        Raises:
            SceneNotReadyError: Before `resolve_dependencies()` has run.
        """
        if self._scene_camera is None:
            raise self._not_ready("use its camera")
        return self._scene_camera

    @camera.setter
    def camera(self, camera: Camera2D) -> None:
        self._scene_camera = camera

    @property
    def has_camera(self) -> bool:
        """Whether there is a camera yet; `camera` raises while there is not."""
        return self._scene_camera is not None

    @property
    def render_system(self) -> RenderSystem:
        """What `render()` submits the scene's sprites, maps and tables to.

        Raises:
            SceneNotReadyError: Before `resolve_dependencies()` has run.
        """
        if self._scene_render_system is None:
            raise self._not_ready("draw")
        return self._scene_render_system

    @render_system.setter
    def render_system(self, render_system: RenderSystem) -> None:
        self._scene_render_system = render_system

    @property
    def prefab_factory(self) -> PrefabFactory:
        """Creates this scene's entities from prefabs.

        Raises:
            SceneNotReadyError: Before `resolve_dependencies()` has run.
        """
        if self._scene_prefab_factory is None:
            raise self._not_ready("create a prefab")
        return self._scene_prefab_factory

    @prefab_factory.setter
    def prefab_factory(self, prefab_factory: PrefabFactory) -> None:
        self._scene_prefab_factory = prefab_factory

    # -- What a scene switches on ------------------------------------------

    @property
    def physics_engine(self) -> IPhysicsEngine:
        """This scene's own physics world, tuned as the configuration says.

        Bodies in it meet only each other, and it goes when the scene exits.

        Raises:
            SceneNotReadyError: Before `resolve_dependencies()` has run.
        """
        if self._physics_engine is None:
            from pyguara.physics.collision_system import CollisionSystem
            from pyguara.physics.protocols import IPhysicsEngine

            shared = self._service(IPhysicsEngine, "simulate physics")  # type: ignore[type-abstract]
            self._physics_engine = shared.new_world()
            self._physics_engine.set_collision_system(
                CollisionSystem(self.event_dispatcher)
            )
        return self._physics_engine

    @property
    def has_physics(self) -> bool:
        """Whether this scene has a physics world; `physics_engine` makes one."""
        return self._physics_engine is not None

    def use_physics(self, gravity: Vector2 | None = None) -> PhysicsSystem:
        """Simulate this scene's `RigidBody` entities, their joints and triggers.

        Call it in `on_enter()`. The systems run after the game's own, and
        stop with the scene.

        Args:
            gravity: Pixels per second squared, y down. Defaults to the
                configuration's `physics.gravity_x` and `gravity_y`.

        Returns:
            The physics system.

        Raises:
            SceneNotReadyError: Before `resolve_dependencies()` has run.
        """
        from pyguara.config.manager import ConfigManager
        from pyguara.physics.joint_system import JointSystem
        from pyguara.physics.physics_system import PhysicsSystem
        from pyguara.physics.trigger_system import TriggerSystem

        existing = self.system_manager.get_system(PhysicsSystem)
        if existing is not None:
            return existing
        if gravity is None:
            config = self._service(ConfigManager, "simulate physics").config.physics
            gravity = Vector2(config.gravity_x, config.gravity_y)
        entities, dispatcher = self.entity_manager, self.event_dispatcher
        physics = PhysicsSystem(self.physics_engine, entities, dispatcher, gravity)
        self.system_manager.register(
            TriggerSystem(entities, dispatcher, self.physics_engine, physics),
            priority=TRIGGER_SYSTEM_PRIORITY,
        )
        self.system_manager.register(
            JointSystem(self.physics_engine, entities, dispatcher, physics),
            priority=JOINT_SYSTEM_PRIORITY,
        )
        self.system_manager.register(physics, priority=PHYSICS_SYSTEM_PRIORITY)
        return physics

    def use_lighting(self, ambient: AmbientLight | None = None) -> LightingSystem:
        """Light this scene by its `LightSource` entities.

        Call it in `on_enter()`. The software renderer has no lights and
        goes on drawing the scene fully lit.

        Args:
            ambient: The light where no source reaches. Defaults to an
                `AmbientLight` in the scene, or a dim one.

        Returns:
            The lighting system.

        Raises:
            SceneNotReadyError: Before `resolve_dependencies()` has run.
        """
        lighting = self.system_manager.get_system(LightingSystem)
        if lighting is None:
            lighting = LightingSystem(self.entity_manager)
            self.system_manager.register(lighting, priority=LIGHTING_SYSTEM_PRIORITY)
        if ambient is not None:
            self.entity_manager.create_entity().add_component(ambient)
        # The first frame may be drawn before the first tick.
        lighting.update(0.0)
        graph = self._render_graph()
        if graph is not None:
            ensure_light_passes(graph)
        return lighting

    def _render_graph(self) -> RenderGraph | None:
        """Return the application's render graph, or None if it draws without."""
        if self.container is None:
            return None
        try:
            return self.container.get(RenderGraph)
        except ServiceNotFoundException:
            return None

    def release_world(self) -> None:
        """Drop the physics world. Called by `SceneManager` when the scene exits."""
        if self._physics_engine is not None:
            self._physics_engine.cleanup()
            self._physics_engine = None
        self._tilemaps = None

    @overload
    def load(self, path: str) -> Texture: ...

    @overload
    def load(self, path: str, kind: type[_R]) -> _R: ...

    def load(self, path: str, kind: Any = Texture) -> Any:
        """Load an asset for as long as this scene is running.

        It stays in memory until the scene exits, and is then freed unless
        something else holds it. An asset the next scene loads too is not
        read from disk again.

        Args:
            path: The file, or the name it is indexed under.
            kind: What it is: `Texture`, `AudioClip`, `Tilemap`.

        Returns:
            The asset.

        Raises:
            SceneNotReadyError: Before `resolve_dependencies()` has run.
            FileNotFoundError: If there is no such file.
        """
        resources = self._service(ResourceManager, "load an asset")
        asset = resources.load(path, kind)
        if path not in self._held_assets:
            resources.acquire(path)
            self._held_assets[path] = resources
        return asset

    def take_held_assets(self) -> dict[str, ResourceManager]:
        """Hand over what `load()` holds, for `SceneManager` to release."""
        held, self._held_assets = self._held_assets, {}
        return held

    def on_teardown(self, callback: Callable[[], None]) -> None:
        """Register a callback to run when this scene exits.

        For anything scene-lived that needs undoing: a spawned entity, an
        audio channel, a subscription on a dispatcher the scene does not own.

        Run by `SceneManager`, not by `on_exit()`, so a scene that overrides
        `on_exit()` without calling `super()` still gets them. Callbacks run
        in reverse registration order. One that raises is logged and the rest
        still run.

        Args:
            callback: Takes nothing, returns nothing. Called exactly once.
        """
        self._teardown_callbacks.append(callback)

    def run_teardown(self) -> None:
        """Run and drop every `on_teardown()` callback.

        Called by `SceneManager._exit_scene()`. Idempotent: the list is
        cleared first, so a scene re-entered after exiting starts empty
        rather than running the previous visit's callbacks again.
        """
        callbacks = self._teardown_callbacks
        self._teardown_callbacks = []

        for callback in reversed(callbacks):
            try:
                callback()
            except Exception as error:
                logger.exception(
                    error,
                    f"A teardown callback for scene '{self.name}' raised; "
                    "the remaining callbacks still run.",
                )

    def _dispatch_entity_destroyed(self, entity: Entity) -> None:
        """Republish a soft-removed entity as an `EntityDestroyed` event.

        Subscribed to `self.entity_manager` in `resolve_dependencies()`; fires
        synchronously from `EntityManager.remove_entity()` with the entity's
        components still intact.

        Args:
            entity: The entity that was just removed.
        """
        if entity.has_component(Transform):
            transform = entity.get_component(Transform)
            # Out of the spatial hierarchy both ways: a parent would keep the
            # dead transform in `children`, and a child that outlives it
            # stays where it is on screen, as a root.
            set_parent(transform, None, keep_world_transform=False)
            for child in transform.children:
                set_parent(child, None)
        self.event_dispatcher.dispatch(EntityDestroyed(entity=entity, source=self))

    def on_enter(self) -> None:
        """Lifecycle hook: Called when scene becomes active."""

    def start_coroutine(self, generator: Generator[Any, None, None]) -> Coroutine:
        """Start a scripted sequence owned by this scene.

        Tagged with the scene, so `SceneManager` stops it on exit. A sequence
        started on `CoroutineManager` directly is untagged, and keeps ticking
        after the scene is gone.

        Args:
            generator: The generator to run.

        Returns:
            The `Coroutine`, for `stop()` or `on_complete()`.

        Raises:
            SceneNotReadyError: If called before `resolve_dependencies()`,
                since there is no container to find the manager in.
        """
        from pyguara.scripting.coroutines import CoroutineManager

        manager = self._service(CoroutineManager, "start a coroutine")
        return manager.start_coroutine(generator, owner=self)

    # -- The engine's common services ------------------------------------
    #
    # The sanctioned way for a scene to reach them (ADR 0012). Anything not
    # listed here is `self.container.get(T)`, the escape hatch. Each is a
    # lookup, not a cached attribute: the container is the one place a test
    # substitutes a service, and a copy taken at resolve time would miss it.

    @property
    def event_dispatcher(self) -> EventDispatcher:
        """The dispatcher this scene publishes and subscribes on.

        The one passed to the constructor, or else the application's own,
        which arrives with the container.

        Raises:
            SceneNotReadyError: If none was passed to the constructor and
                `resolve_dependencies()` has not run yet.
        """
        if self._event_dispatcher is None:
            raise SceneNotReadyError(
                f"Scene {self.name!r} has no event dispatcher before "
                "resolve_dependencies() has run. Subscribe in on_enter() or "
                "later, or pass a dispatcher to the constructor."
            )
        return self._event_dispatcher

    @event_dispatcher.setter
    def event_dispatcher(self, dispatcher: EventDispatcher) -> None:
        self._event_dispatcher = dispatcher

    @property
    def application(self) -> Application:
        """The running `Application`: step hooks, time scale, quitting.

        Raises:
            SceneNotReadyError: Before `resolve_dependencies()` has run.
        """
        from pyguara.application.application import Application

        return self._service(Application, "reach the application")

    @property
    def scene_manager(self) -> SceneManager:
        """The `SceneManager` this scene is registered with.

        Raises:
            SceneNotReadyError: Before `resolve_dependencies()` has run.
        """
        from pyguara.scene.manager import SceneManager

        return self._service(SceneManager, "reach the scene manager")

    @property
    def ui_manager(self) -> UIManager:
        """The `UIManager` that owns the HUD and overlay layers.

        Raises:
            SceneNotReadyError: Before `resolve_dependencies()` has run.
        """
        from pyguara.ui.manager import UIManager

        return self._service(UIManager, "reach the UI manager")

    @property
    def input_manager(self) -> InputManager:
        """The `InputManager`: actions, bindings and contexts.

        Raises:
            SceneNotReadyError: Before `resolve_dependencies()` has run.
        """
        from pyguara.input.manager import InputManager

        return self._service(InputManager, "reach the input manager")

    @property
    def translator(self) -> Translator:
        """The `Translator` for the game's locales; see `tr()`.

        Raises:
            SceneNotReadyError: Before `resolve_dependencies()` has run.
            RuntimeError: If the game has no locales folder, so none was
                registered.
        """
        from pyguara.i18n import Translator

        if self.container is not None and not self.container.is_registered(Translator):
            raise RuntimeError(
                "No translator: the game has no locales folder (config "
                "i18n.directory, 'locales' by default) holding an en.json, "
                "so there is no text to look keys up in."
            )
        return self._service(Translator, "translate text")

    def tr(self, key: str, /, **values: Any) -> str:
        """Return `key`'s text in the player's language.

        `self.tr("hud.salvage", count=3)`. See `pyguara.i18n.Translator`.

        Raises:
            SceneNotReadyError: Before `resolve_dependencies()` has run.
            RuntimeError: If the game has no locales folder.
            MissingStringError: If the source locale has no such key.
        """
        return self.translator(key, **values)

    def _service(self, service_type: type[_T], purpose: str) -> _T:
        """Look `service_type` up in this scene's container, or say when to ask.

        Raises:
            SceneNotReadyError: If the scene has no container yet.
        """
        if self.container is None:
            raise self._not_ready(purpose)
        return self.container.get(service_type)

    def _not_ready(self, purpose: str) -> SceneNotReadyError:
        """Return the error for asking before `resolve_dependencies()` has run."""
        return SceneNotReadyError(
            f"Scene {self.name!r} cannot {purpose} before "
            "resolve_dependencies() has run -- there is no container yet. "
            "Ask in on_enter() or later."
        )

    def on_exit(self) -> None:
        """Lifecycle hook: Called when scene is removed/swapped."""

    def on_pause(self) -> None:
        """Lifecycle hook: Called when scene is covered by another scene.

        Override this to pause game logic, music, etc. when the scene is no longer
        the top of the stack. By default, disables this scene's own system_manager
        (a second, independent gate alongside SceneManager's pause_below skip).
        """
        self.system_manager.set_enabled(False)

    def on_resume(self) -> None:
        """Lifecycle hook: Called when scene becomes top of stack again.

        Override this to resume game logic, music, etc. when returning to this scene
        after a scene above it is popped. By default, re-enables this scene's own
        system_manager.
        """
        self.system_manager.set_enabled(True)

    def fixed_update(self, fixed_dt: float) -> None:
        """Fixed-rate update for physics and deterministic game logic.

        Called at a fixed rate (default 60 Hz) regardless of display framerate.
        Override this method to implement physics, collision detection, and
        game logic that must behave consistently regardless of frame rate.

        Args:
            fixed_dt: Fixed delta time in seconds (e.g., 1/60 for 60 Hz physics).

        Example:
            def fixed_update(self, fixed_dt: float) -> None:
                # Physics updates at consistent rate
                self.physics_system.update(fixed_dt)
                # AI decisions at fixed rate for determinism
                self.ai_system.update(fixed_dt)
        """
        pass  # Default: no fixed update logic

    def update(self, dt: float) -> None:
        """Variable-rate update for animations and visual effects.

        Called once per frame at display framerate. Use this for:
        - Smooth animations and tweens
        - Camera smoothing
        - Particle effects
        - Audio updates

        For physics and game logic, use fixed_update() instead.

        Args:
            dt: Variable delta time in seconds (frame time).
        """

    def render(self, world_renderer: IRenderer, ui_renderer: UIRenderer) -> None:
        """Frame render logic.

        The default submits every `TilemapView`, every `TableView` and every
        visible `Sprite`, flushes, and then calls `light()`. A sprite is drawn at its entity's
        `Transform`, as `render_pose` gives it, and skipped when wholly
        outside the camera's view, unless `cull_sprites` is off.

        Override to add manual draws, calling
        `super().render(world_renderer, ui_renderer)` first.
        """
        camera, render_system = self.camera, self.render_system
        cull = self.cull_sprites
        view = camera.get_view_bounds()
        # A pixel of slack: the bounds are whole pixels, the camera is not.
        left, top = view.x - 1, view.y - 1
        right, bottom = view.x + view.width + 1, view.y + view.height + 1

        alpha = self.render_alpha
        self._submit_maps(render_system, alpha)
        self._submit_tables(render_system, alpha)
        submit = render_system.submit

        for entity in self.entity_manager.get_entities_with(Sprite):
            sprite = entity.get_component(Sprite)
            if not sprite.visible:
                continue
            position = sprite.position
            turn = 0.0
            scale: Vector2 | None = None
            if entity.has_component(Transform):
                place, turned, size = render_pose(
                    entity.get_component(Transform), alpha
                )
                if size.x != 1.0 or size.y != 1.0:
                    scale = size
                    position = Vector2(position.x * size.x, position.y * size.y)
                if turned:
                    turn = math.degrees(turned)
                    position = position.rotated(turned)
                position = place + position
            if cull:
                # The image reaches no further than its far corner is from
                # its anchor, whichever way it is turned. Only a sprite whose
                # anchor is out of view is measured.
                x, y = position.x, position.y
                if x < left or x > right or y < top or y > bottom:
                    texture, own, anchor = sprite.texture, sprite.scale, sprite.anchor
                    width, height = texture.width * own.x, texture.height * own.y
                    if scale is not None:
                        width, height = width * scale.x, height * scale.y
                    reach = math.hypot(
                        width * max(abs(anchor.x), abs(1.0 - anchor.x)),
                        height * max(abs(anchor.y), abs(1.0 - anchor.y)),
                    )
                    if (
                        x + reach < left
                        or x - reach > right
                        or y + reach < top
                        or y - reach > bottom
                    ):
                        continue
            submit(sprite, position, turn, scale)

        render_system.flush(camera)
        self.light(camera)

    def _submit_maps(self, render_system: RenderSystem, alpha: float) -> None:
        """Queue the scene's visible maps.

        Raises:
            ValueError: If the entity of one is turned or scaled.
        """
        for entity in self.entity_manager.get_entities_with(TilemapView):
            view = entity.get_component(TilemapView)
            if not view.visible:
                continue
            position = Vector2(0, 0)
            if entity.has_component(Transform):
                position, turned, scale = render_pose(
                    entity.get_component(Transform), alpha
                )
                if turned or scale.x != 1.0 or scale.y != 1.0:
                    raise ValueError(
                        f"the map on entity '{entity.id}' is turned or scaled; "
                        f"a tilemap is only ever moved"
                    )
            if self._tilemaps is None:
                self._tilemaps = TilemapRenderer(
                    self._service(ResourceManager, "draw a map"),
                    self._service(TextureFactory, "draw a map"),  # type: ignore[type-abstract]
                    hold=self.load,
                )
            self._tilemaps.submit(view, position, render_system)

    def _submit_tables(self, render_system: RenderSystem, alpha: float) -> None:
        """Queue the scene's visible tables.

        Raises:
            ValueError: If the entity of one has a `Transform`, which would
                not move its rows.
        """
        for entity in self.entity_manager.get_entities_with(TableView):
            if entity.has_component(Transform):
                raise ValueError(
                    f"the table on entity '{entity.id}' is placed by its rows' "
                    f"positions, in the world; remove the entity's Transform"
                )
            submit_table(entity.get_component(TableView), render_system, alpha)

    def light(self, camera: Camera2D) -> None:
        """Light what this frame drew with `camera`, if the scene uses lighting.

        `render()` ends with it. A scene that draws without calling
        `super().render()` calls it itself.
        """
        lighting = self.system_manager.get_system(LightingSystem)
        graph = self._render_graph() if lighting is not None else None
        light_pass = graph.get_pass("light") if graph is not None else None
        if isinstance(light_pass, LightPass):
            light_pass.set_camera(camera, alpha=self.render_alpha, lighting=lighting)
