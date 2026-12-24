"""Every protocol in `pyguara.graphics.protocols` is checkable at runtime.

Five of the then-seven carried `@runtime_checkable` and two -- `IFramebuffer` and
`IRenderPass` -- did not, for no reason the module recorded. The cost was not
theoretical: the parity tests added by the backends audit assert a shipped
implementation satisfies its protocol via `isinstance`, and those two were the
ones that could not be covered. That is the same gap that let the pygame stubs
drift undetected.

The enumeration test is the guard against the split coming back; the two
conformance tests are the coverage it unblocks.
"""

from __future__ import annotations

import inspect
from typing import Protocol
from unittest.mock import MagicMock

import pytest

from pyguara.graphics import protocols
from pyguara.graphics.pipeline.framebuffer import FramebufferManager
from pyguara.graphics.pipeline.passes import FinalPass, PostProcessPass
from pyguara.graphics.protocols import IFramebuffer, IRenderPass


def graphics_protocols() -> list[type]:
    """Every Protocol class the module defines, in declaration order."""
    return [
        member
        for _, member in inspect.getmembers(protocols, inspect.isclass)
        if Protocol in member.__bases__ and member.__module__ == protocols.__name__
    ]


class TestEveryProtocolIsRuntimeCheckable:
    def test_the_module_defines_the_expected_protocols(self) -> None:
        """A new protocol should fail this until it is added below -- which is
        the prompt to decide whether it is runtime-checkable too."""
        assert {p.__name__ for p in graphics_protocols()} == {
            "IFramebuffer",
            "IRenderPass",
            "IRenderer",
            "IDisplayControl",
            "IWindowBackend",
            "ScaledUIRenderer",
            "IWindowChrome",
            "PrimitiveArrayRenderer",
            "Renderable",
            "RowBatchRenderer",
            "ShapeBatchRenderer",
            "ShapeRenderer",
            "TextureFactory",
            "UIRenderer",
        }

    @pytest.mark.parametrize(
        "protocol", graphics_protocols(), ids=lambda p: str(p.__name__)
    )
    def test_it_is_runtime_checkable(self, protocol: type) -> None:
        assert getattr(protocol, "_is_runtime_protocol", False), (
            f"{protocol.__name__} cannot be used with isinstance(), so no parity "
            "test can assert an implementation satisfies it"
        )


class TestFramebufferConforms:
    """`Framebuffer` against `IFramebuffer`, on a real wgpu frame."""

    def test_framebuffer_conforms(self, wgpu_frame) -> None:
        from pyguara.graphics.pipeline.device import WgpuDevice

        manager = FramebufferManager(WgpuDevice(wgpu_frame(64, 64)), 64, 64)

        assert isinstance(manager.get_or_create("world"), IFramebuffer)


class TestRenderPassesConform:
    """Passes compile nothing until they run, so any can be checked here."""

    def test_final_pass_conforms(self) -> None:
        assert isinstance(FinalPass(), IRenderPass)

    def test_post_process_pass_conforms(self) -> None:
        assert isinstance(PostProcessPass(MagicMock()), IRenderPass)


class TestShapeBatchRendererIsACapability:
    """`ShapeBatchRenderer` is optional by design, so both answers matter.

    A caller picks its route with `isinstance`, which means "does not
    satisfy it" is as much a contract as "does". If the pygame backend ever
    grows a `render_shapes` that just loops, `Sparks` would start handing
    it batches and these would catch the change rather than it being
    noticed as a slowdown.
    """

    def test_the_wgpu_renderer_satisfies_it(self) -> None:
        from pyguara.graphics.backends.wgpu.renderer import WgpuRenderer

        assert hasattr(WgpuRenderer, "render_shapes")

    def test_the_pygame_backend_does_not(self) -> None:
        from pyguara.graphics.backends.pygame.pygame_renderer import PygameBackend

        assert not hasattr(PygameBackend, "render_shapes")

    def test_the_headless_backend_does_not(self) -> None:
        from pyguara.graphics.backends.headless_renderer import HeadlessBackend

        assert not hasattr(HeadlessBackend, "render_shapes")


class TestRowBatchRendererIsACapability:
    """Only a renderer that takes rows natively has it.

    The others are given lists by `RenderSystem`, so a `render_rows` that
    unpacked the rows itself would add nothing.
    """

    def test_only_the_wgpu_renderer_satisfies_it(self) -> None:
        from pyguara.graphics.backends.headless_renderer import HeadlessBackend
        from pyguara.graphics.backends.pygame.pygame_renderer import PygameBackend
        from pyguara.graphics.backends.wgpu.renderer import WgpuRenderer

        assert hasattr(WgpuRenderer, "render_rows")
        for backend in (PygameBackend, HeadlessBackend):
            assert not hasattr(backend, "render_rows"), backend.__name__


class TestPrimitiveArrayRendererIsACapability:
    """The same contract as `ShapeBatchRenderer`: who has it is the point.

    `pyguara.graphics.primitives` falls back to one call per row on a
    renderer without it, so a backend growing a looping `draw_rects` would
    change nothing visible and is not wanted.
    """

    def test_the_wgpu_renderer_satisfies_it(self) -> None:
        from pyguara.graphics.backends.wgpu.renderer import WgpuRenderer

        for name in ("draw_rects", "draw_circles", "draw_lines"):
            assert hasattr(WgpuRenderer, name), name

    def test_the_pygame_and_headless_backends_do_not(self) -> None:
        from pyguara.graphics.backends.headless_renderer import HeadlessBackend
        from pyguara.graphics.backends.pygame.pygame_renderer import PygameBackend

        for backend in (PygameBackend, HeadlessBackend):
            assert not hasattr(backend, "draw_rects"), backend.__name__


def _parameters(function: object) -> list[tuple[str, object]]:
    """The `(name, default)` pairs of a method, `self` dropped.

    Names and defaults only, not annotations: the modules disagree about
    `from __future__ import annotations`, so the same type reads back as
    `Rect` from one file and `'Rect'` from another, and that difference
    means nothing to a caller.
    """
    signature = inspect.signature(function)  # type: ignore[arg-type]
    return [
        (name, parameter.default)
        for name, parameter in signature.parameters.items()
        if name != "self"
    ]


def _signature_drift(protocol: type, implementation: type) -> list[str]:
    """Every public method whose signature differs from the protocol's."""
    drift = []
    for name, declared in inspect.getmembers(protocol, inspect.isfunction):
        if name.startswith("_"):
            continue
        provided = getattr(implementation, name, None)
        if not callable(provided):
            drift.append(f"{name}: missing entirely")
            continue
        want, have = _parameters(declared), _parameters(provided)
        if want != have:
            drift.append(f"{name}: protocol takes {want}, implementation takes {have}")
    return drift


def _ui_renderers() -> list[type]:
    from pyguara.graphics.backends.headless_renderer import HeadlessUIRenderer
    from pyguara.graphics.backends.pygame.ui_renderer import PygameUIRenderer
    from pyguara.graphics.backends.wgpu.ui_renderer import WgpuUIRenderer

    return [HeadlessUIRenderer, PygameUIRenderer, WgpuUIRenderer]


def _world_renderers() -> list[type]:
    from pyguara.graphics.backends.headless_renderer import HeadlessBackend
    from pyguara.graphics.backends.pygame.pygame_renderer import PygameBackend
    from pyguara.graphics.backends.wgpu.renderer import WgpuRenderer

    return [HeadlessBackend, PygameBackend, WgpuRenderer]


class TestEveryRendererKeepsItsProtocolSignature:
    """Every renderer's methods take the parameters its protocol names.

    `isinstance` against a runtime-checkable Protocol checks method names
    only, and mypy does not check a class against a Protocol it never
    annotates. So a parameter renamed or added in one backend fails only
    at the first call that passes it by keyword.

    This compares the signatures of every implementation with the
    protocol's.
    """

    @pytest.mark.parametrize(
        "implementation", _ui_renderers(), ids=lambda c: str(c.__name__)
    )
    def test_a_ui_renderer_matches_the_protocol(self, implementation: type) -> None:
        from pyguara.graphics.protocols import UIRenderer

        assert _signature_drift(UIRenderer, implementation) == []

    @pytest.mark.parametrize(
        "implementation", _world_renderers(), ids=lambda c: str(c.__name__)
    )
    def test_a_world_renderer_matches_the_protocol(self, implementation: type) -> None:
        from pyguara.graphics.protocols import IRenderer

        assert _signature_drift(IRenderer, implementation) == []

    def test_the_drift_check_can_actually_fail(self) -> None:
        """The guard above is only worth having if it catches a change, and
        a reflection-driven comparison is easy to write so loosely that it
        never does. This is the control: a renderer missing the newest
        parameter is reported, by name."""
        from pyguara.graphics.protocols import UIRenderer

        class Behind:
            def draw_texture(self, texture: object, rect: object) -> None: ...

        drift = _signature_drift(UIRenderer, Behind)
        assert any("draw_texture" in line for line in drift)
