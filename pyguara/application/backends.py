"""What draws the game, times it and reads its pads, by `display.backend`.

Each builder opens a window. A backend's modules are imported only by its
own, so a game on wgpu never loads pygame.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from pyguara import crash
from pyguara.application.clock import Clock, FixedClock, WallClock
from pyguara.common.extras import MissingExtraError, require_pygame
from pyguara.config.types import RenderingBackend, WindowConfig
from pyguara.graphics.pipeline.graph import RenderGraph
from pyguara.graphics.protocols import IRenderer, TextureFactory, UIRenderer
from pyguara.graphics.window import Window
from pyguara.input.protocols import IInputBackend
from pyguara.log import EngineLogger
from pyguara.resources.loader import IResourceLoader

if TYPE_CHECKING:
    from pyguara.graphics.backends.pygame.stubs import PygameRenderGraph
    from pyguara.graphics.backends.wgpu import WgpuWindow


class NoGraphicsAdapterError(RuntimeError):
    """The wgpu renderer, the default, found no GPU to draw with.

    Raised at startup rather than falling back to the software renderer:
    the two look different -- pygame has no lighting or post-processing --
    so a silent switch would change how the game looks on that machine. A
    game that accepts the difference turns on `display.software_fallback`.
    """


@dataclass(frozen=True, slots=True)
class Backends:
    """One backend's services, its window open.

    Attributes:
        window: The window drawn to.
        renderer: Draws the world.
        ui_renderer: Draws the interface over it.
        textures: Makes textures from pixels.
        texture_loader: Loads them from files.
        clock: Paces the frames.
        input: Reads the gamepads.
        graph: The render passes, the software renderer's stand-in for them,
            or None.
    """

    window: Window
    renderer: IRenderer
    ui_renderer: UIRenderer
    textures: TextureFactory
    texture_loader: IResourceLoader
    clock: Clock
    input: IInputBackend
    graph: RenderGraph | PygameRenderGraph | None = None


def open_backends(display: WindowConfig, logger: EngineLogger) -> Backends:
    """Open the window `display` asks for, with everything of its backend.

    Args:
        display: The display settings. They stay what the player chose, so a
            launch that had to fall back does not decide the next one.
        logger: Where a fallback is reported.

    Raises:
        NoGraphicsAdapterError: If the wgpu backend finds no GPU it can use.
        RuntimeError: If the window cannot be created for any other reason.
    """
    crash.note("renderer", display.backend.value)
    if display.backend is RenderingBackend.PYGAME:
        require_pygame('display.backend = "pygame"')
        return pygame_backends(display)

    from pyguara.graphics.backends.wgpu import WgpuWindow

    native = WgpuWindow()
    window = Window(display, native)
    try:
        window.create()
    except RuntimeError as error:
        if not _is_no_gpu(error):
            raise
        # The window may already be open: the device is made after it.
        native.close()
        _allow_fallback(display, error)
        logger.warning(
            f"No usable GPU ({error}); starting on the software renderer, "
            f"as display.software_fallback asks."
        )
        crash.note("renderer", "pygame (software fallback: no usable GPU)")
        return pygame_backends(display)
    return _wgpu_backends(display, window, native)


def _is_no_gpu(error: RuntimeError) -> bool:
    """Whether the wgpu window failed for want of a GPU it can use."""
    message = str(error)
    return (
        "no graphics adapter" in message
        or "graphics device could not be opened" in message
    )


def _allow_fallback(display: WindowConfig, error: RuntimeError) -> None:
    """Return if the game accepts the software renderer, and has it.

    Raises:
        NoGraphicsAdapterError: If it does not, saying what would help.
    """
    found = f"The wgpu renderer found no GPU it can use ({error})"
    if not display.software_fallback:
        raise NoGraphicsAdapterError(
            f"{found}. Install or update the graphics driver. The software "
            f"renderer has no lighting or post-processing; to use it, "
            f'set display.backend = "pygame", or '
            f"display.software_fallback to use it only on a machine "
            f"with no usable GPU."
        ) from error
    try:
        require_pygame("display.software_fallback")
    except MissingExtraError:
        raise NoGraphicsAdapterError(
            f"{found}, and display.software_fallback is on, but the software "
            f"renderer is not installed: it is the pyguara[pygame] "
            f"extra. Install or update the graphics driver."
        ) from error


def _wgpu_backends(
    display: WindowConfig, window: Window, native: WgpuWindow
) -> Backends:
    """Build what draws on the native renderer, whose window is open.

    The render graph draws the world into its own buffer and blits that to the
    window, so a game can add passes -- lighting, post-processing -- between.
    """
    from pyguara.graphics.backends.wgpu import WgpuRenderer, WgpuUIRenderer
    from pyguara.graphics.backends.wgpu.textures import (
        ImageTextureFactory,
        NativeImageLoader,
    )
    from pyguara.graphics.pipeline.device import WgpuDevice
    from pyguara.graphics.pipeline.passes import FinalPass
    from pyguara.input.backends.native_backend import NativeInputBackend

    frame = native.frame
    assert frame is not None  # `create()` opened it or raised
    crash.note("gpu", frame.gpu.adapter)
    graph = RenderGraph(WgpuDevice(frame), display.screen_width, display.screen_height)
    graph.add_pass(FinalPass(input_fbo_name="world"))
    return Backends(
        window=window,
        renderer=WgpuRenderer(frame),
        ui_renderer=WgpuUIRenderer(frame),
        textures=ImageTextureFactory(),
        texture_loader=NativeImageLoader(),
        clock=WallClock(),
        input=NativeInputBackend(),
        graph=graph,
    )


def pygame_backends(display: WindowConfig) -> Backends:
    """Open a window on the software renderer.

    Its render graph is a stub, so that a game which adds lighting or
    post-processing runs without them.
    """
    from pyguara.graphics.backends.pygame.clock import PygameClock
    from pyguara.graphics.backends.pygame.loaders import PygameImageLoader
    from pyguara.graphics.backends.pygame.pygame_renderer import PygameBackend
    from pyguara.graphics.backends.pygame.pygame_window import PygameWindow
    from pyguara.graphics.backends.pygame.stubs import PygameRenderGraph
    from pyguara.graphics.backends.pygame.types import PygameTextureFactory
    from pyguara.graphics.backends.pygame.ui_renderer import PygameUIRenderer
    from pyguara.input.backends.pygame_backend import PygameInputBackend

    window = Window(display, PygameWindow())
    window.create()
    return Backends(
        window=window,
        renderer=PygameBackend(window.native_handle),
        ui_renderer=PygameUIRenderer(window.native_handle),
        textures=PygameTextureFactory(),
        texture_loader=PygameImageLoader(),
        clock=PygameClock(),
        input=PygameInputBackend(),
        graph=PygameRenderGraph(display.screen_width, display.screen_height),
    )


def headless_backends(display: WindowConfig) -> Backends:
    """Build what draws nothing, reads nothing and never waits, for a test.

    Time passes by a fixed amount a frame. Images are decoded as wgpu's are,
    which takes no window.
    """
    from pyguara.graphics.backends.headless_renderer import (
        HeadlessBackend,
        HeadlessTextureFactory,
        HeadlessUIRenderer,
        HeadlessWindowBackend,
    )
    from pyguara.graphics.backends.wgpu.textures import NativeImageLoader
    from pyguara.input.backends.null_backend import NullInputBackend

    crash.note("renderer", "headless")
    window = Window(display, HeadlessWindowBackend())
    window.create()
    return Backends(
        window=window,
        renderer=HeadlessBackend(display.screen_width, display.screen_height),
        ui_renderer=HeadlessUIRenderer(),
        textures=HeadlessTextureFactory(),
        texture_loader=NativeImageLoader(),
        clock=FixedClock(),
        input=NullInputBackend(),
    )
