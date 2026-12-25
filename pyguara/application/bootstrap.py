"""Application setup and dependency wiring."""

from collections.abc import Callable
from typing import Any

from pyguara import crash, native
from pyguara.application.application import Application
from pyguara.application.backends import (
    Backends,
    headless_backends,
    open_backends,
)
from pyguara.application.backends import (
    NoGraphicsAdapterError as NoGraphicsAdapterError,
)
from pyguara.application.clock import Clock
from pyguara.application.paths import AppPaths, app_paths
from pyguara.audio.audio_system import IAudioSystem, apply_audio_settings
from pyguara.audio.manager import AudioManager
from pyguara.common.extras import require_pygame
from pyguara.common.spatial import SpatialHash
from pyguara.config.manager import ConfigManager
from pyguara.config.types import AudioBackend, GameConfig
from pyguara.crash import crash_reporter_installed, install_crash_reporter
from pyguara.di.container import DIContainer
from pyguara.events.dispatcher import EventDispatcher
from pyguara.graphics.pipeline.framebuffer import FramebufferManager
from pyguara.graphics.pipeline.graph import RenderGraph
from pyguara.graphics.protocols import IRenderer, TextureFactory, UIRenderer
from pyguara.graphics.window import Window
from pyguara.i18n import Translator, install_translator
from pyguara.input.manager import InputManager
from pyguara.input.protocols import IInputBackend
from pyguara.input.types import GamepadConfig
from pyguara.log import EngineLogger, LogManager, default_log_manager
from pyguara.persistence.manager import PersistenceManager
from pyguara.persistence.migration import MigrationManager, get_global_registry
from pyguara.persistence.storage import FileStorageBackend
from pyguara.physics.collision_system import CollisionSystem
from pyguara.physics.engines import create_physics_engine
from pyguara.physics.protocols import IPhysicsEngine
from pyguara.prefabs.loader import PrefabCache, PrefabLoader
from pyguara.prefabs.registry import ComponentRegistry, get_component_registry
from pyguara.random.service import RandomService
from pyguara.resources.atlas import Atlas
from pyguara.resources.exceptions import ResourceError
from pyguara.resources.font import FontLoader
from pyguara.resources.loader import IResourceLoader
from pyguara.resources.loaders.blob_loader import BlobLoader, TextLoader
from pyguara.resources.loaders.data_loader import JsonLoader
from pyguara.resources.manager import ResourceManager
from pyguara.resources.types import AudioClip, Resource, Texture
from pyguara.scene.base import Scene
from pyguara.scene.manager import SceneManager
from pyguara.scene.serializer import SceneSerializer
from pyguara.scripting.coroutines import CoroutineManager
from pyguara.tilemap.loader import TilemapLoader
from pyguara.tilemap.tilemap import Tilemap
from pyguara.ui.manager import UIManager

from .sandbox import SandboxApplication

Configure = Callable[[GameConfig], None]
"""A hook to adjust configuration before anything is built from it.

Called once, after `ConfigManager.load()` and **before** the window, the
renderer or the physics engine exist -- which is the only point where
changing `display.backend` or `display.screen_width` still decides
anything. A game uses it to name its window and pick its backend without
reimplementing the wiring that follows:

```python
def _configure(config: GameConfig) -> None:
    config.display.title = "My Game"
    config.display.backend = RenderingBackend.WGPU
```
"""

Setup = Callable[[DIContainer], None]
"""A hook to add to the wired container, before the application is built.

Called once, after the engine has registered its services and **before**
`Application` exists. A game uses it to register services of its own or to
add passes to the `RenderGraph`:

```python
def _setup(container: DIContainer) -> None:
    container.register_instance(Inventory, Inventory())


pyguara.run(TitleScene, setup=_setup)
```
"""

RegisterSections = Callable[[ConfigManager], None]
"""A hook to register game-defined config sections, before anything loads.

Called once **before** `ConfigManager.load()`, which is the only point at
which `register_section()` can still do anything: `from_dict()` builds only
the sections the registry knows about, so a registration after the load has
already discarded whatever the file said about them.

`Configure` is the hook *after* the load, for adjusting values. This one is
for declaring what values there are.

```python
def _sections(config_manager: ConfigManager) -> None:
    config_manager.register_section("balance", BalanceConfig)


pyguara.run(MyScene, configure=_configure, register_sections=_sections)
```
"""


def _sandbox_on(container: DIContainer) -> SandboxApplication:
    """Build a sandbox that a scene finds through `container.get(Application)`.

    Without this the container would build a second, plain `Application` for anything
    asking for one, and whatever it registered there would never run.
    """
    application = SandboxApplication(container)
    container.register_instance(Application, application)
    return application


def create_container(
    configure: Configure | None = None,
    register_sections: RegisterSections | None = None,
    *,
    app_name: str | None = None,
    app_author: str | None = None,
) -> DIContainer:
    """Build the fully-wired engine container.

    The same container `create_application()` runs on, handed over before
    an `Application` is built from it -- for a game that needs to register
    its own services, or add passes to the `RenderGraph`, between the
    engine's wiring and the first frame.

    `Application` is registered as a singleton rather than constructed
    here, so `container.get(Application)` builds it on first use: after
    whatever the caller adds, not before.

    Args:
        configure: Optional hook to adjust configuration before the window
            and backends are built from it. See `Configure`.
        register_sections: Optional hook to register game-defined config
            sections before the configuration loads. See
            `RegisterSections`.
        app_name: The game's name. With one, settings, saves and logs go in the
            player's data folder. See `app_paths`.
        app_author: Vendor name, used only on Windows.

    Returns:
        The configured container.
    """
    return _setup_container(
        configure=configure,
        register_sections=register_sections,
        paths=app_paths(app_name, app_author),
    )


def create_application(
    configure: Configure | None = None,
    register_sections: RegisterSections | None = None,
    *,
    app_name: str | None = None,
    app_author: str | None = None,
) -> Application:
    """Construct and configure the Application instance.

    This factory function handles the Dependency Injection wiring:
    1. Creates the container.
    2. Loads configuration.
    3. Setup logging.
    4. Initializes the Window based on config.
    5., 6., 7. ... Registers all core subsystems (Input, Physics, UI, Resources).

    Args:
        configure: Optional hook to adjust configuration before the window
            and backends are built from it. See `Configure`.
        register_sections: Optional hook to register game-defined config
            sections before the configuration loads. See
            `RegisterSections`.
        app_name: The game's name. With one, settings, saves and logs go in the
            player's data folder. See `app_paths`.
        app_author: Vendor name, used only on Windows.

    Returns:
        A fully configured Application ready to run.
    """
    return create_container(
        configure, register_sections, app_name=app_name, app_author=app_author
    ).get(Application)


def run(
    scene: Scene | type[Scene],
    *,
    configure: Configure | None = None,
    register_sections: RegisterSections | None = None,
    setup: Setup | None = None,
    app_name: str | None = None,
    app_author: str | None = None,
) -> None:
    """Build the engine, run `scene` until the window closes, and shut down.

    The whole of a game's entry point when it needs nothing unusual. The
    explicit form is `create_container()` followed by `Application.run()`.

    Args:
        scene: The first scene: an instance, or a `Scene` subclass that is
            built with no arguments.
        configure: Optional hook to adjust configuration before the window
            and backends are built from it. See `Configure`.
        register_sections: Optional hook to register game-defined config
            sections before the configuration loads. See
            `RegisterSections`.
        setup: Optional hook to add to the container before the
            application is built from it. See `Setup`.
        app_name: The game's name. With one, settings, saves and logs go in the
            player's data folder. A crash
            leaves a report there too. See `app_paths`.
        app_author: Vendor name, used only on Windows.

    Raises:
        TypeError: If `scene` is neither a `Scene` nor a subclass of it.
    """
    is_scene_class = isinstance(scene, type) and issubclass(scene, Scene)
    if not (is_scene_class or isinstance(scene, Scene)):
        raise TypeError(
            "pyguara.run() takes a Scene or a Scene subclass, "
            f"not {type(scene).__name__}: {scene!r}"
        )

    paths = app_paths(app_name, app_author)
    if paths.app_name and not crash_reporter_installed():
        install_crash_reporter(paths.app_name, app_author)
    container = _setup_container(
        configure=configure, register_sections=register_sections, paths=paths
    )
    if setup is not None:
        setup(container)
    starting_scene = scene() if isinstance(scene, type) else scene
    container.get(Application).run(starting_scene)


def create_sandbox_application(
    configure: Configure | None = None,
    register_sections: RegisterSections | None = None,
    *,
    app_name: str | None = None,
    app_author: str | None = None,
) -> SandboxApplication:
    """Construct and configure the SandboxApplication instance.

    Includes developer tools.

    Args:
        configure: Optional hook to adjust configuration before the window
            and backends are built from it. See `Configure`.
        register_sections: Optional hook to register game-defined config
            sections before the configuration loads. See
            `RegisterSections`.
        app_name: The game's name. With one, settings, saves and logs go in the
            player's data folder. See `app_paths`.
        app_author: Vendor name, used only on Windows.
    """
    container = _setup_container(
        configure=configure,
        register_sections=register_sections,
        paths=app_paths(app_name, app_author),
    )
    return _sandbox_on(container)


def create_headless_container() -> DIContainer:
    """Build the engine container on the headless graphics backend.

    What `create_headless_application()` runs on, handed over before an
    `Application` is built from it, as `create_container()` does. It draws
    nothing and loads no texture, so it needs no GPU.
    """
    return _setup_container(headless=True)


def create_headless_application(
    register_sections: RegisterSections | None = None,
) -> Application:
    """Construct an Application wired onto the headless graphics backend.

    Test-only entry point: swaps the window/renderer/UI-renderer/texture-
    factory quartet for their no-op `pyguara.graphics.backends.
    headless_renderer` equivalents, which never touch `pygame.display` (or
    any other SDL video call). Everything else -- ECS, physics, audio,
    persistence -- wires up exactly as `create_application()` does.

    Not a third shipped rendering backend (the engine ships pygame and
    wgpu) -- this exists so the integration suite can boot a real
    `Application` without an SDL video driver, dummy or otherwise.

    Args:
        register_sections: Optional hook to register game-defined config
            sections before the configuration loads, for a test that needs
            one. See `RegisterSections`.
    """
    container = _setup_container(headless=True, register_sections=register_sections)
    return container.get(Application)


def create_headless_sandbox_application(
    register_sections: RegisterSections | None = None,
) -> SandboxApplication:
    """Construct a SandboxApplication wired onto the headless graphics backend.

    Test-only entry point; see `create_headless_application()`.

    Args:
        register_sections: Optional hook to register game-defined config
            sections before the configuration loads. See `RegisterSections`.
    """
    container = _setup_container(headless=True, register_sections=register_sections)
    return _sandbox_on(container)


def _setup_container(
    headless: bool = False,
    configure: Configure | None = None,
    register_sections: RegisterSections | None = None,
    paths: AppPaths | None = None,
) -> DIContainer:
    """Build every service of the engine, and register it.

    Args:
        headless: For a test: the backend that draws nothing, whatever
            `config.display.backend` says.
        configure: Optional hook to adjust configuration after it loads and
            before anything is built from it. See `Configure`.
        register_sections: Optional hook to register game-defined config
            sections, called before the configuration loads. See
            `RegisterSections`.
        paths: Where the game's files go. The working directory by default.

    Raises:
        NoGraphicsAdapterError: If the wgpu backend finds no GPU it can use.
        RuntimeError: If the window cannot be created for any other reason.
    """
    container = DIContainer()
    # The container resolves itself, which is what lets `Application` be
    # auto-wired: its only argument without a default is the container.
    container.register_instance(DIContainer, container)

    config = _register_core(container, configure, register_sections, paths)
    logger = container.get(LogManager).get_logger("Bootstrap")
    logger.info("Core services (Events, Config, Log) initialized.")

    # Before anything is built, so a missing extension stops the game with an
    # error naming where it looked, rather than from whichever service happens
    # to be constructed first.
    native.require_extension("PyGuara")
    logger.info(native.describe())

    _register_common(container, config)
    backends = (
        headless_backends(config.display)
        if headless
        else open_backends(config.display, logger)
    )
    _register_backends(container, config, backends)
    sound_loader = _register_audio(container, config)
    _register_resources(container, backends.texture_loader, sound_loader)
    _register_physics(container, config, logger)
    _register_persistence(container, logger)

    # A singleton rather than an instance, so it is built on the first
    # `container.get(Application)`, after whatever a game registers on top of
    # this. Its constructor resolves the services above.
    container.register_singleton(Application, Application)
    logger.info("Engine bootstrap complete. Handing over to Application.")
    return container


def _register_core(
    container: DIContainer,
    configure: Configure | None,
    register_sections: RegisterSections | None,
    paths: AppPaths | None,
) -> GameConfig:
    """Register the events, the configuration and the log, and return the settings."""
    events = EventDispatcher()
    paths = paths if paths is not None else app_paths()
    config_manager = ConfigManager(
        event_dispatcher=events,
        logger=default_log_manager.get_logger("pyguara.config"),
        file_path=paths.config_file,
        defaults_path=paths.shipped_config_file,
    )

    # Before the load, not after: `from_dict()` builds only the sections the
    # registry knows about, so a registration afterwards has already lost
    # whatever the file said about them.
    if register_sections is not None:
        register_sections(config_manager)
    config_manager.load()
    # Before the window, the renderer or the physics engine exist -- the
    # only point at which changing `display.backend` still decides anything.
    if configure is not None:
        config_manager.adjust(configure)

    config = config_manager.config
    log_file = config.debug.log_file_path if config.debug.log_to_file else None
    default_log_manager.configure(
        level=config.debug.log_level,
        console=config.debug.console_logging,
        dispatcher=events,
        log_file=paths.root / log_file if log_file is not None else None,
    )

    container.register_instance(AppPaths, paths)
    container.register_instance(EventDispatcher, events)
    container.register_instance(ConfigManager, config_manager)
    container.register_instance(LogManager, default_log_manager)
    return config


def _register_common(container: DIContainer, config: GameConfig) -> None:
    """Register what needs no window: randomness, text, space, scripts, prefabs."""
    container.register_instance(
        RandomService, RandomService(root_seed=config.debug.rng_seed)
    )
    # Text in the player's language, if the game has a locales folder.
    translator = install_translator(config.i18n, container.get(EventDispatcher))
    if translator is not None:
        container.register_instance(Translator, translator)
        crash.note("locale", translator.locale)
    container.register_instance(SpatialHash, SpatialHash())
    container.register_instance(CoroutineManager, CoroutineManager())

    # `PrefabFactory` is not here: it belongs to a scene, whose own entities
    # it builds (`Scene.resolve_dependencies()`).
    registry = get_component_registry().child()
    register_core_components(registry)
    container.register_instance(ComponentRegistry, registry)
    # One loader for the cache scenes resolve through and for the resource
    # manager, so migrations a game sets on it, through
    # `container.get(PrefabLoader).migrations`, reach every prefab it loads.
    prefab_loader = PrefabLoader()
    container.register_instance(PrefabLoader, prefab_loader)
    container.register_instance(PrefabCache, PrefabCache(prefab_loader))


def _register_backends(
    container: DIContainer, config: GameConfig, backends: Backends
) -> None:
    """Register what the backend brought, and what runs on it."""
    container.register_instance(Window, backends.window)
    container.register_instance(IRenderer, backends.renderer)
    container.register_instance(UIRenderer, backends.ui_renderer)
    container.register_instance(TextureFactory, backends.textures)
    container.register_instance(Clock, backends.clock)
    container.register_instance(IInputBackend, backends.input)
    if backends.graph is not None:
        container.register_instance(RenderGraph, backends.graph)
    if isinstance(backends.graph, RenderGraph):
        container.register_instance(FramebufferManager, backends.graph.fbo_manager)

    container.register_instance(
        GamepadConfig,
        GamepadConfig(
            enabled=config.input.gamepad_enabled,
            deadzone=config.input.gamepad_deadzone,
        ),
    )
    container.register_singleton(InputManager, InputManager)
    container.register_singleton(SceneManager, SceneManager)
    container.register_singleton(UIManager, UIManager)


def _register_audio(container: DIContainer, config: GameConfig) -> IResourceLoader:
    """Register the audio system `audio.backend` names, and return its clip loader."""
    audio_system: IAudioSystem
    sound_loader: IResourceLoader
    if config.audio.backend is AudioBackend.NATIVE:
        from pyguara.audio.backends.native.loaders import NativeSoundLoader
        from pyguara.audio.backends.native.native_audio import NativeAudioSystem

        native_audio = NativeAudioSystem()
        audio_system = native_audio
        # Clips are converted to the rate this mixer runs at, which on a
        # device is the device's own.
        sound_loader = NativeSoundLoader(native_audio.mixer)
    else:
        require_pygame('audio.backend = "pygame"')
        from pyguara.audio.backends.pygame.loaders import PygameSoundLoader
        from pyguara.audio.backends.pygame.pygame_audio import PygameAudioSystem

        audio_system = PygameAudioSystem()
        sound_loader = PygameSoundLoader()
    apply_audio_settings(audio_system, config.audio)
    container.register_instance(IAudioSystem, audio_system)
    container.register_singleton(AudioManager, AudioManager)
    return sound_loader


def _register_resources(
    container: DIContainer,
    texture_loader: IResourceLoader,
    sound_loader: IResourceLoader,
) -> None:
    """Register the resource manager, with a loader for each kind of file."""
    resources = ResourceManager()
    for loader in (
        JsonLoader(),
        # Shader stages as text, font and binary files as bytes.
        TextLoader(),
        BlobLoader(),
        FontLoader(),
        sound_loader,
        texture_loader,
        TilemapLoader(),
        container.get(PrefabLoader),
    ):
        resources.register_loader(loader)
    container.register_instance(ResourceManager, resources)

    # A prefab names a texture or a sound by its path. Loading it as the
    # prefab is built makes a missing file fail there, naming the prefab,
    # rather than as a string that fails when first drawn.
    registry = container.get(ComponentRegistry)
    for resource_type in (Texture, AudioClip, Tilemap):
        registry.register_type_converter(
            resource_type, _resource_converter(resources, resource_type)
        )


def _register_physics(
    container: DIContainer, config: GameConfig, logger: EngineLogger
) -> None:
    """Register the physics engine, and what turns its collisions into events."""
    engine = create_physics_engine(config.physics)
    collisions = CollisionSystem(container.get(EventDispatcher))
    engine.set_collision_system(collisions)
    container.register_instance(IPhysicsEngine, engine)
    container.register_instance(CollisionSystem, collisions)
    logger.info(
        "physics: %s, %d substeps",
        config.physics.backend.value,
        config.physics.substeps,
    )


def _register_persistence(container: DIContainer, logger: EngineLogger) -> None:
    """Register what saves the game, and what saves a scene."""
    # What the game registered with `@register_migration` before this ran.
    registered = get_global_registry()
    migrations = MigrationManager(current_version=registered.latest_version)
    registered.register_all(migrations)
    container.register_instance(MigrationManager, migrations)

    storage = FileStorageBackend(base_path=str(container.get(AppPaths).saves))
    persistence = PersistenceManager(storage, migrations)
    container.register_instance(PersistenceManager, persistence)

    # Built here rather than auto-wired, because the resolver is a closure the
    # container cannot reflect over. A scene stores a texture as its path;
    # without this every component holding one would be skipped on load.
    container.register_instance(
        SceneSerializer,
        SceneSerializer(
            persistence,
            component_registry=container.get(ComponentRegistry),
            texture_resolver=_scene_resources(container.get(ResourceManager), logger),
        ),
    )


def _scene_resources(
    resources: ResourceManager, logger: EngineLogger
) -> Callable[[str], Resource | None]:
    """Return what loads a resource by the path a scene file recorded."""

    def resolve(path: str) -> Resource | None:
        """Load it, or return None with a warning if that fails.

        The serializer then skips the component; raising here would take the
        whole scene down over one stale reference.
        """
        file, _, name = path.partition("#")
        try:
            atlas = resources.cached(file)
            if isinstance(atlas, Atlas):
                return atlas.image(name)
            return resources.load(path, Resource)
        except (
            ResourceError,
            FileNotFoundError,
            KeyError,
            ValueError,
            TypeError,
        ) as error:
            logger.warning(f"Scene references '{path}', which failed: {error}")
            return None

    return resolve


def _resource_converter(
    resources: ResourceManager, kind: type[Resource]
) -> Callable[[Any], Resource]:
    """Return a converter that loads a `kind` named by its path."""

    def convert(value: Any) -> Resource:
        if isinstance(value, kind):
            return value
        if not isinstance(value, str):
            raise ValueError(f"a {kind.__name__} is named by its path, not {value!r}")
        return resources.load(value, kind)

    return convert


def register_core_components(registry: ComponentRegistry) -> None:
    """Register core engine components with the component registry.

    Args:
        registry: ComponentRegistry to register components with.
    """
    # Common components
    from pyguara.common.components import ResourceLink, Tag, Transform

    registry.register(Tag)
    registry.register(Transform)
    registry.register(ResourceLink)

    # Ownership. Registered so `SceneSerializer` can restore parent/child
    # links -- without it a saved hierarchy reloaded flat, and the cascade
    # destroy that rides on `ChildOf` went with it. Attach it through
    # `EntityManager.set_parent()`, never `add_component()`: the manager's
    # parent -> children index is maintained there.
    from pyguara.ecs.relations import ChildOf

    registry.register(ChildOf)

    # Sprites. A `Sprite` holds a live `Texture`, which is why this was
    # absent for so long -- and why the serializer encodes a resource as its
    # path and resolves it on load. Registering it without that encoding
    # would have made every save fail on a non-JSON-serializable texture.
    from pyguara.graphics.components.sprite import Sprite

    registry.register(Sprite)
    from pyguara.graphics.lighting.components import (
        AmbientLight,
        LightOccluder,
        LightSource,
    )

    registry.register(AmbientLight)
    registry.register(LightOccluder)
    registry.register(LightSource)

    # Physics components. No `PlatformerController` here: it moved to
    # `kits/platformer_movement`, and core neither imports a kit nor
    # registers one's components (see `pyguara.kits`). A game that wants it
    # in prefabs registers it itself:
    #
    #     container.get(ComponentRegistry).register(PlatformerController)
    from pyguara.physics.components import Collider, ExtraColliders, RigidBody
    from pyguara.physics.joints import Joint
    from pyguara.physics.trigger_volume import EntityTags, TriggerVolume

    registry.register(RigidBody)
    registry.register(Collider)
    registry.register(ExtraColliders)
    registry.register(Joint)
    registry.register(TriggerVolume)
    registry.register(EntityTags)

    # Maps
    from pyguara.tilemap.components import TileCollision, TilemapView

    registry.register(TilemapView)
    registry.register(TileCollision)

    # AI components
    from pyguara.ai.components import AIComponent, Navigator, SteeringAgent

    registry.register(AIComponent)
    registry.register(SteeringAgent)
    registry.register(Navigator)

    # Animation components
    from pyguara.graphics.components.animation import AnimationStateMachine, Animator

    registry.register(Animator)
    registry.register(AnimationStateMachine)

    # Prefab metadata
    from pyguara.prefabs.types import PrefabInstance

    registry.register(PrefabInstance)

    # Audio components
    from pyguara.audio.components import AudioEmitter, AudioListener, AudioSource

    registry.register(AudioSource)
    registry.register(AudioListener)
    registry.register(AudioEmitter)
