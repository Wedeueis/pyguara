"""Application setup and dependency wiring."""

from collections.abc import Callable
from typing import Any

from pyguara import crash, native
from pyguara.application.application import Application
from pyguara.application.clock import Clock, FixedClock, WallClock
from pyguara.application.paths import AppPaths, app_paths
from pyguara.audio.audio_system import IAudioSystem, apply_audio_settings
from pyguara.audio.manager import AudioManager
from pyguara.common.extras import MissingExtraError, require_pygame
from pyguara.config.manager import ConfigManager
from pyguara.config.types import (
    AudioBackend,
    GameConfig,
    RenderingBackend,
)
from pyguara.crash import crash_reporter_installed, install_crash_reporter
from pyguara.di.container import DIContainer
from pyguara.events.dispatcher import EventDispatcher
from pyguara.graphics.atlas import Atlas
from pyguara.graphics.pipeline.framebuffer import FramebufferManager
from pyguara.graphics.pipeline.graph import RenderGraph
from pyguara.graphics.protocols import IRenderer, TextureFactory, UIRenderer
from pyguara.graphics.window import Window
from pyguara.input.manager import InputManager
from pyguara.input.protocols import IInputBackend
from pyguara.input.types import GamepadConfig
from pyguara.log import LogManager, default_log_manager
from pyguara.persistence.manager import PersistenceManager
from pyguara.persistence.migration import MigrationManager, get_global_registry
from pyguara.persistence.storage import FileStorageBackend
from pyguara.physics.collision_system import CollisionSystem
from pyguara.physics.engines import create_physics_engine
from pyguara.physics.protocols import IPhysicsEngine
from pyguara.prefabs.loader import PrefabCache, PrefabLoader
from pyguara.prefabs.registry import ComponentRegistry, get_component_registry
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
from pyguara.ui.manager import UIManager

from .sandbox import SandboxApplication


class NoGraphicsAdapterError(RuntimeError):
    """The wgpu renderer, the default, found no GPU to draw with.

    Raised at startup rather than falling back to the software renderer:
    the two look different -- pygame has no lighting or post-processing --
    so a silent switch would change how the game looks on that machine. A
    game that accepts the difference turns on `display.software_fallback`.
    """


def _is_no_gpu(error: RuntimeError) -> bool:
    """Whether the wgpu window failed for want of a GPU it can use."""
    message = str(error)
    return (
        "no graphics adapter" in message
        or "graphics device could not be opened" in message
    )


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
    """Configure common dependencies internally.

    Args:
        headless: Test-only override. When True, wires the no-op headless
            window/renderer/UI-renderer/texture-factory quartet instead of
            whatever `config.display.backend` says, regardless of its value.
            See `create_headless_application()`.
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
    # 1. Event System (Core)
    event_dispatcher = EventDispatcher()

    # 2. Configuration System
    paths = paths if paths is not None else app_paths()
    config_manager = ConfigManager(
        event_dispatcher=event_dispatcher,
        logger=default_log_manager.get_logger("pyguara.config"),
        file_path=paths.config_file,
        defaults_path=paths.shipped_config_file,
    )

    # Before the load, not after: `from_dict()` builds only the sections the
    # registry knows about, so a registration afterwards has already lost
    # whatever the file said about them.
    if register_sections is not None:
        register_sections(config_manager)

    config_manager.load()  # Loads from disk or defaults

    # Before the window, the renderer or the physics engine exist -- the
    # only point at which changing `display.backend` still decides anything.
    if configure is not None:
        configure(config_manager.config)

    # 3. Logging System
    debug_cfg = config_manager.config.debug
    log_manager = default_log_manager
    log_manager.configure(
        level=debug_cfg.log_level,
        console=debug_cfg.console_logging,
        dispatcher=event_dispatcher,
        log_file=paths.root / debug_cfg.log_file_path
        if debug_cfg.log_to_file
        else None,
    )

    # 3.2 Setup bootrap temp logger
    logger = log_manager.get_logger("Bootstrap")
    logger.info("Core services (Events, Config, Log) initialized.")

    # 3.3 Load the native extension, which every backend subsystem needs.
    #
    # Here, before anything is built, so a missing extension stops the
    # game at startup with an error naming where it looked, rather than
    # from whichever service happens to be constructed first.
    native.require_extension("PyGuara")
    logger.info(native.describe())

    # Initialize the container to register the core services
    container = DIContainer()

    # The container resolves itself, which is what lets `Application` be
    # auto-wired below: its only argument without a default is the
    # container it runs on.
    container.register_instance(DIContainer, container)
    container.register_instance(AppPaths, paths)

    container.register_instance(EventDispatcher, event_dispatcher)
    container.register_instance(ConfigManager, config_manager)
    container.register_instance(LogManager, log_manager)

    logger.debug("Core instances registered in DI Container.")

    # 3.5 Deterministic RNG Service
    from pyguara.random.service import RandomService

    rng_service = RandomService(root_seed=debug_cfg.rng_seed)
    container.register_instance(RandomService, rng_service)
    logger.debug(f"RandomService initialized (root_seed={rng_service.root_seed}).")

    # 3.6 Text in the player's language, if the game has a locales folder.
    from pyguara.i18n import Translator, install_translator

    translator = install_translator(config_manager.config.i18n, event_dispatcher)
    if translator is not None:
        container.register_instance(Translator, translator)
        crash.note("locale", translator.locale)

    # 3.6 Non-physics spatial index
    from pyguara.common.spatial import SpatialHash

    container.register_instance(SpatialHash, SpatialHash())
    logger.debug("SpatialHash initialized.")

    # 4. Window System
    # Extract settings from loaded config
    disp_cfg = config_manager.config.display

    win_config = disp_cfg
    crash.note("renderer", "headless" if headless else disp_cfg.backend.value)

    # Select backend based on configuration
    if headless:
        from pyguara.graphics.backends.headless_renderer import (
            HeadlessBackend,
            HeadlessTextureFactory,
            HeadlessUIRenderer,
            HeadlessWindowBackend,
        )

        # Nothing renders, so real-time frame pacing only slows the test down:
        # Clock.tick(0) (see Application.run()) skips its sleep entirely.
        disp_cfg.fps_target = 0

        headless_window_backend = HeadlessWindowBackend()
        window = Window(win_config, headless_window_backend)
        window.create()
        container.register_instance(Window, window)

        headless_renderer = HeadlessBackend(
            disp_cfg.screen_width, disp_cfg.screen_height
        )
        container.register_instance(IRenderer, headless_renderer)  # type: ignore[type-abstract]

        headless_ui_renderer = HeadlessUIRenderer()
        container.register_instance(UIRenderer, headless_ui_renderer)  # type: ignore[type-abstract]

        headless_texture_factory = HeadlessTextureFactory()
        container.register_instance(TextureFactory, headless_texture_factory)  # type: ignore[type-abstract]

        # No RenderGraph registered: Application's lookup gracefully falls
        # back to `_render_direct()` when the container has none at all,
        # which is exactly the single-pass path a headless test wants.
    elif disp_cfg.backend == RenderingBackend.WGPU:
        # The native renderer, in a winit window (`NativeWindow`). A texture
        # is RGBA bytes decoded in Rust (`ImageTexture`), uploaded to the GPU
        # the first time it is drawn.
        from pyguara.graphics.backends.wgpu import (
            WgpuRenderer,
            WgpuUIRenderer,
            WgpuWindow,
        )
        from pyguara.graphics.backends.wgpu.textures import ImageTextureFactory

        wgpu_window_backend = WgpuWindow()
        window = Window(win_config, wgpu_window_backend)
        try:
            window.create()
        except RuntimeError as error:
            if not _is_no_gpu(error):
                raise
            # The window may already be open: the device is made after it.
            wgpu_window_backend.close()
            if not disp_cfg.software_fallback:
                raise NoGraphicsAdapterError(
                    f"The wgpu renderer found no GPU it can use ({error}). "
                    f"Install or update the graphics driver. The software "
                    f"renderer has no lighting or post-processing; to use it, "
                    f'set display.backend = "pygame", or '
                    f"display.software_fallback to use it only on a machine "
                    f"with no usable GPU."
                ) from error
            try:
                require_pygame("display.software_fallback")
            except MissingExtraError:
                raise NoGraphicsAdapterError(
                    f"The wgpu renderer found no GPU it can use ({error}), "
                    f"and display.software_fallback is on, but the software "
                    f"renderer is not installed: it is the pyguara[pygame] "
                    f"extra. Install or update the graphics driver."
                ) from error
            logger.warning(
                f"No usable GPU ({error}); starting on the software renderer, "
                f"as display.software_fallback asks."
            )
            disp_cfg.backend = RenderingBackend.PYGAME
            crash.note("renderer", "pygame (software fallback: no usable GPU)")
        else:
            container.register_instance(Window, window)

            frame = wgpu_window_backend.frame
            assert frame is not None  # `create()` opened it or raised
            crash.note("gpu", frame.gpu.adapter)
            container.register_instance(IRenderer, WgpuRenderer(frame))  # type: ignore[type-abstract]
            container.register_instance(UIRenderer, WgpuUIRenderer(frame))  # type: ignore[type-abstract]
            container.register_instance(TextureFactory, ImageTextureFactory())  # type: ignore[type-abstract]

            # A real render graph, on the native device: the world is drawn
            # into its buffer and blitted to the window, so a game can add
            # passes -- lighting, post-processing -- between the two.
            from pyguara.graphics.pipeline.device import WgpuDevice
            from pyguara.graphics.pipeline.passes import FinalPass

            wgpu_graph = RenderGraph(
                WgpuDevice(frame), disp_cfg.screen_width, disp_cfg.screen_height
            )
            container.register_instance(FramebufferManager, wgpu_graph.fbo_manager)
            wgpu_graph.add_pass(FinalPass(input_fbo_name="world"))
            container.register_instance(RenderGraph, wgpu_graph)

    if not headless and disp_cfg.backend == RenderingBackend.PYGAME:
        # The software Pygame backend. Imported here, not at the top, so a game on
        # wgpu never loads pygame at all.
        require_pygame('display.backend = "pygame"')
        from pyguara.graphics.backends.pygame.pygame_renderer import PygameBackend
        from pyguara.graphics.backends.pygame.pygame_window import PygameWindow
        from pyguara.graphics.backends.pygame.stubs import PygameRenderGraph
        from pyguara.graphics.backends.pygame.types import PygameTextureFactory
        from pyguara.graphics.backends.pygame.ui_renderer import PygameUIRenderer

        pygame_window_backend = PygameWindow()
        window = Window(win_config, pygame_window_backend)
        window.create()
        container.register_instance(Window, window)

        # World Renderer
        pygame_renderer = PygameBackend(window.native_handle)
        container.register_instance(IRenderer, pygame_renderer)  # type: ignore[type-abstract]

        # UI Renderer
        pygame_ui_renderer = PygameUIRenderer(window.native_handle)
        container.register_instance(UIRenderer, pygame_ui_renderer)  # type: ignore[type-abstract]

        # Texture Factory (for SpriteSheet and other texture creation)
        pygame_texture_factory = PygameTextureFactory()
        container.register_instance(TextureFactory, pygame_texture_factory)  # type: ignore[type-abstract]

        # Stub implementations for advanced features (graceful degradation)
        # These allow game code using lighting/post-processing to run on Pygame
        pygame_render_graph = PygameRenderGraph(
            disp_cfg.screen_width, disp_cfg.screen_height
        )
        container.register_instance(RenderGraph, pygame_render_graph)

    # Frame-pacing clock. Headless runs advance by a fixed, reproducible
    # delta (no wall-clock sleep); the software backend wraps
    # `pygame.time.Clock`, and wgpu has the same contract without pygame.
    if headless:
        container.register_instance(Clock, FixedClock())  # type: ignore[type-abstract]
    elif disp_cfg.backend == RenderingBackend.WGPU:
        # pygame's contract without pygame: see `WallClock`.
        container.register_instance(Clock, WallClock())  # type: ignore[type-abstract]
    else:
        from pyguara.graphics.backends.pygame.clock import PygameClock

        container.register_instance(Clock, PygameClock())  # type: ignore[type-abstract]

    # 5. Core Subsystems
    # Gamepads: gilrs on the wgpu backend, SDL's joysticks through pygame
    # on the software one. The headless backend has none.
    input_backend: IInputBackend
    if headless:
        from pyguara.input.backends.null_backend import NullInputBackend

        input_backend = NullInputBackend()
    elif disp_cfg.backend == RenderingBackend.WGPU:
        from pyguara.input.backends.native_backend import NativeInputBackend

        input_backend = NativeInputBackend()
    else:
        from pyguara.input.backends.pygame_backend import PygameInputBackend

        input_backend = PygameInputBackend()
    container.register_instance(IInputBackend, input_backend)  # type: ignore[type-abstract]
    input_config = config_manager.config.input
    container.register_instance(
        GamepadConfig,
        GamepadConfig(
            enabled=input_config.gamepad_enabled,
            deadzone=input_config.gamepad_deadzone,
        ),
    )
    container.register_singleton(InputManager, InputManager)
    container.register_singleton(SceneManager, SceneManager)
    container.register_singleton(UIManager, UIManager)

    # 5.1 Prefab System (ComponentRegistry/PrefabCache are shared, static
    # metadata; PrefabFactory itself is per-scene -- built in
    # Scene.resolve_dependencies() against that scene's own EntityManager.
    # There's no global EntityManager/SystemManager to bind one to here: each
    # scene owns its own world (see Scene-owned world and SystemManager).
    component_registry = get_component_registry()
    _register_core_components(component_registry)
    container.register_instance(ComponentRegistry, component_registry)

    # One loader for the cache scenes resolve through and for the resource
    # manager, so migrations a game sets on it reach every prefab it loads.
    prefab_loader = PrefabLoader()
    container.register_instance(PrefabLoader, prefab_loader)
    container.register_instance(PrefabCache, PrefabCache(prefab_loader))

    # 5.2 Coroutine Manager for scripted sequences
    coroutine_manager = CoroutineManager()
    container.register_instance(CoroutineManager, coroutine_manager)

    # 6. Audio System
    # By `AudioConfig.backend`. Imported here so the pygame backend's
    # modules load only when it is chosen.
    native_audio = config_manager.config.audio.backend is AudioBackend.NATIVE
    audio_system: IAudioSystem
    sound_loader: IResourceLoader
    if native_audio:
        from pyguara.audio.backends.native.loaders import NativeSoundLoader
        from pyguara.audio.backends.native.native_audio import NativeAudioSystem

        native_audio_system = NativeAudioSystem()
        audio_system = native_audio_system
        # Clips are converted to the rate this mixer runs at, which on a
        # device is the device's own.
        sound_loader = NativeSoundLoader(native_audio_system.mixer)
    else:
        require_pygame('audio.backend = "pygame"')
        from pyguara.audio.backends.pygame.loaders import PygameSoundLoader
        from pyguara.audio.backends.pygame.pygame_audio import PygameAudioSystem

        audio_system = PygameAudioSystem()
        sound_loader = PygameSoundLoader()
    apply_audio_settings(audio_system, config_manager.config.audio)
    container.register_instance(IAudioSystem, audio_system)  # type: ignore[type-abstract]
    container.register_singleton(AudioManager, AudioManager)

    # 7. Resources & Physics
    res_manager = ResourceManager()
    res_manager.register_loader(JsonLoader())
    # Shader stages as text, font and binary files as bytes. Neither needs
    # a backend, which is why they can be registered for every one.
    res_manager.register_loader(TextLoader())
    res_manager.register_loader(BlobLoader())
    res_manager.register_loader(FontLoader())
    res_manager.register_loader(sound_loader)

    # The texture loader for the backend. Headless takes the native one, which
    # decodes without a window or SDL.
    if headless or disp_cfg.backend == RenderingBackend.WGPU:
        from pyguara.graphics.backends.wgpu.textures import NativeImageLoader

        res_manager.register_loader(NativeImageLoader())
    else:
        from pyguara.graphics.backends.pygame.loaders import PygameImageLoader

        res_manager.register_loader(PygameImageLoader())

    from pyguara.tilemap.loader import TilemapLoader
    from pyguara.tilemap.tilemap import Tilemap

    res_manager.register_loader(TilemapLoader())
    container.register_instance(ResourceManager, res_manager)

    # A prefab names a texture or a sound by its path. Loading it as the
    # prefab is built makes a missing file fail there, naming the prefab,
    # rather than as a string that fails when first drawn. The registry is
    # process-wide, so the most recently built application's resources
    # serve it.
    for resource_type in (Texture, AudioClip, Tilemap):
        component_registry.register_type_converter(
            resource_type, _resource_converter(res_manager, resource_type)
        )

    # Physics Engine
    physics_config = config_manager.config.physics
    physics_engine = create_physics_engine(physics_config)
    container.register_instance(IPhysicsEngine, physics_engine)  # type: ignore[type-abstract]
    logger.info(
        "physics: %s, %d substeps",
        physics_config.backend.value,
        physics_config.substeps,
    )

    # Collision System (bridges the engine's collision reports to events)
    collision_system = CollisionSystem(event_dispatcher)
    container.register_instance(CollisionSystem, collision_system)

    # Wire collision system to physics engine
    physics_engine.set_collision_system(collision_system)

    # 8. Persistence
    storage = FileStorageBackend(base_path=str(paths.saves))

    # Migration Manager for schema versioning
    # What the game registered with `@register_migration` before this ran.
    registry = get_global_registry()
    migration_manager = MigrationManager(current_version=registry.latest_version)
    registry.register_all(migration_manager)
    container.register_instance(MigrationManager, migration_manager)

    persistence = PersistenceManager(storage, migration_manager)
    container.register_instance(PersistenceManager, persistence)

    # Built here rather than auto-wired, because the texture resolver is a
    # closure the container cannot reflect over. A scene stores a texture as
    # its path (`SceneSerializer.RESOURCE_KEY`); without this hook every
    # component holding one would be skipped on load, and a reloaded scene
    # would be sprite-less -- which, since the default `Scene.render()` draws
    # only sprites, means it would render nothing.
    def _resolve_resource(path: str) -> Resource | None:
        """Load a resource by the path a scene file recorded.

        Args:
            path: The stored resource path.

        Returns:
            The resource, or None when it cannot be loaded -- a missing
            file, or no loader for the extension. The serializer warns and skips
            the component; raising here would take the whole scene down
            over one stale reference.
        """
        file, _, name = path.partition("#")
        atlas = dict(res_manager.iter_cached()).get(file)
        try:
            if isinstance(atlas, Atlas):
                return atlas.image(name)
            return res_manager.load(path, Resource)  # type: ignore[type-abstract]
        except (
            ResourceError,
            FileNotFoundError,
            KeyError,
            ValueError,
            TypeError,
        ) as exc:
            logger.warning(f"Scene references '{path}', which failed: {exc}")
            return None

    container.register_instance(
        SceneSerializer,
        SceneSerializer(
            persistence,
            component_registry=component_registry,
            texture_resolver=_resolve_resource,
        ),
    )

    # The same prefab loader, so a game can give it migrations:
    # `container.get(PrefabLoader).migrations`.
    res_manager.register_loader(prefab_loader)

    # 9. The Application itself, as a singleton rather than an instance, so
    # it is built on the first `container.get(Application)` -- after
    # whatever a game registered on top of this, not before. Its constructor
    # resolves Window, SceneManager and friends eagerly, so building it too
    # early would freeze a half-configured world.
    container.register_singleton(Application, Application)

    logger.info("Engine bootstrap complete. Handing over to Application.")

    return container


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


def _register_core_components(registry: ComponentRegistry) -> None:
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
