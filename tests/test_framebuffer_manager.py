"""Tests for `FramebufferManager.get_or_create`'s conflict rules.

The manager keys framebuffers by name, and used to hand back whatever was
already registered under a name regardless of the format asked for. That
is the quiet half of the HDR problem: a caller asking for a 16-bit float
buffer and getting an 8-bit one has no way to tell, so a format mismatch
becomes invisible data loss somewhere downstream rather than an error
where it happened.

These run against a mock context. What the framebuffer *does* needs a GL
context and belongs with the pixel tests; which one you get back does not.
"""

from __future__ import annotations

from typing import Any

import pytest

from pyguara.graphics.pipeline.device import WgpuDevice
from pyguara.graphics.pipeline.framebuffer import FramebufferManager


def make_manager(width: int = 800, height: int = 600) -> FramebufferManager:
    """A manager over a mock context."""
    from tests.recording_device import RecordingDevice

    return FramebufferManager(RecordingDevice(), width, height)


class TestCreating:
    def test_a_new_name_creates_a_framebuffer(self) -> None:
        manager = make_manager()

        fbo = manager.get_or_create("world")

        assert fbo.name == "world"

    def test_it_defaults_to_the_viewport_size(self) -> None:
        manager = make_manager(1024, 768)

        fbo = manager.get_or_create("world")

        assert (fbo.width, fbo.height) == (1024, 768)

    def test_it_defaults_to_eight_bit(self) -> None:
        """`f1` unless asked otherwise -- the HDR buffers are the
        exception, and they say so at the point they are claimed."""
        manager = make_manager()

        assert manager.get_or_create("world").dtype == "f1"

    def test_an_explicit_format_is_honoured(self) -> None:
        manager = make_manager()

        fbo = manager.get_or_create("lightmap", dtype="f2", samples=4)

        assert fbo.dtype == "f2"
        assert fbo.samples == 4

    def test_the_same_name_returns_the_same_object(self) -> None:
        manager = make_manager()

        first = manager.get_or_create("world")
        second = manager.get_or_create("world")

        assert first is second


class TestRequirementsAreEnforced:
    """An argument you pass is a requirement. This is the half that used
    to be silent."""

    def test_a_conflicting_dtype_raises(self) -> None:
        """The case the HDR chain kept hitting: a bootstrap claims the
        light map as `f2`, and anything later asking for `f1` should be
        told, not quietly handed a buffer with no range in it."""
        manager = make_manager()
        manager.get_or_create("lightmap", dtype="f2")

        with pytest.raises(ValueError, match="dtype"):
            manager.get_or_create("lightmap", dtype="f1")

    def test_a_conflicting_size_raises(self) -> None:
        manager = make_manager()
        manager.get_or_create("bloom", 256, 256)

        with pytest.raises(ValueError, match="width"):
            manager.get_or_create("bloom", 512, 256)

    def test_a_conflicting_sample_count_raises(self) -> None:
        manager = make_manager()
        manager.get_or_create("world", samples=4)

        with pytest.raises(ValueError, match="samples"):
            manager.get_or_create("world", samples=0)

    def test_the_message_names_what_was_asked_and_what_is_there(self) -> None:
        """An error that only says "conflict" sends the reader back to the
        code to find out which attribute and which way round."""
        manager = make_manager()
        manager.get_or_create("lightmap", dtype="f2")

        with pytest.raises(ValueError) as excinfo:
            manager.get_or_create("lightmap", dtype="f1")

        message = str(excinfo.value)
        assert "lightmap" in message
        assert "'f1'" in message and "'f2'" in message

    def test_every_mismatch_is_reported_at_once(self) -> None:
        """Fixing one and rediscovering the next is a slow way to learn
        the buffer is simply different."""
        manager = make_manager()
        manager.get_or_create("world", 256, 256, dtype="f2")

        with pytest.raises(ValueError) as excinfo:
            manager.get_or_create("world", 512, 512, dtype="f1")

        message = str(excinfo.value)
        assert "width" in message
        assert "height" in message
        assert "dtype" in message


class TestOmittedArgumentsAreNotRequirements:
    """What lets the two kinds of caller coexist: a bootstrap that claims
    a format, and a pass that just wants the buffer."""

    def test_asking_for_nothing_accepts_what_exists(self) -> None:
        """`LightPass` does exactly this, after a game's bootstrap has
        claimed the light map as `f2`. It must not raise."""
        manager = make_manager()
        manager.get_or_create("lightmap", dtype="f2")

        assert manager.get_or_create("lightmap").dtype == "f2"

    def test_asking_for_only_a_dtype_ignores_the_size(self) -> None:
        manager = make_manager()
        manager.get_or_create("bloom", 256, 128, dtype="f2")

        assert manager.get_or_create("bloom", dtype="f2").width == 256

    def test_a_matching_request_is_fine(self) -> None:
        manager = make_manager()
        manager.get_or_create("world", 800, 600, dtype="f1", samples=0)

        assert manager.get_or_create("world", 800, 600, dtype="f1", samples=0)


class TestDeclaringAFormat:
    """Declaring gives a chain of buffers one owner.

    Without it the format is whichever caller reaches a name first: the
    demos widened `lightmap` to `f2` by claiming it in their bootstrap
    before `LightPass` could create it at the 8-bit default, and every
    other buffer in the chain stayed `f1` because nobody did the same.
    """

    def test_a_declared_name_is_created_at_that_format(self) -> None:
        manager = make_manager()
        manager.declare("world", dtype="f2")

        assert manager.get_or_create("world").dtype == "f2"

    def test_declaring_allocates_nothing(self) -> None:
        """A declaration is a format, not a buffer -- a pipeline without
        lighting should not pay for a light map it never binds."""
        manager = make_manager()

        manager.declare("lightmap", dtype="f2")

        assert manager.get("lightmap") is None

    def test_an_undeclared_name_still_defaults_to_eight_bit(self) -> None:
        manager = make_manager()

        assert manager.get_or_create("scratch").dtype == "f1"

    def test_an_explicit_request_still_wins_over_the_declaration(self) -> None:
        """A caller that names a format is stating a requirement; the
        declaration only fills in for callers that do not."""
        manager = make_manager()
        manager.declare("world", dtype="f2")

        assert manager.get_or_create("world", dtype="f1").dtype == "f1"

    def test_declared_format_reports_the_declaration(self) -> None:
        manager = make_manager()
        manager.declare("world", dtype="f2")

        assert manager.declared_format("world") == "f2"

    def test_declared_format_is_none_when_nothing_declared_it(self) -> None:
        assert make_manager().declared_format("world") is None

    def test_declaring_the_same_format_twice_is_fine(self) -> None:
        manager = make_manager()
        manager.declare("world", dtype="f2")

        manager.declare("world", dtype="f2")

        assert manager.declared_format("world") == "f2"

    def test_a_second_conflicting_declaration_raises(self) -> None:
        """Whoever declared first would otherwise win silently."""
        manager = make_manager()
        manager.declare("world", dtype="f2")

        with pytest.raises(ValueError, match="already declared"):
            manager.declare("world", dtype="f1")

    def test_declaring_a_format_the_existing_buffer_contradicts_raises(self) -> None:
        manager = make_manager()
        manager.get_or_create("world", dtype="f1")

        with pytest.raises(ValueError, match="dtype"):
            manager.declare("world", dtype="f2")


class TestScale:
    def test_it_is_that_much_of_the_viewport_and_follows_it(
        self, wgpu_frame: Any
    ) -> None:
        manager = FramebufferManager(WgpuDevice(wgpu_frame(8, 8)), 801, 600)
        manager.declare("half", dtype="f2", scale=0.5)
        manager.declare("speck", dtype="f1", scale=0.001)

        half, speck = manager.get_or_create("half"), manager.get_or_create("speck")

        assert (half.width, half.height, half.dtype) == (401, 300, "f2")
        assert (speck.width, speck.height) == (1, 1)
        manager.resize_all(400, 200)
        assert (half.width, half.height) == (200, 100)
        manager.release_all()

    def test_a_size_in_pixels_wins(self) -> None:
        manager = make_manager()
        manager.declare("half", dtype="f1", scale=0.5)

        fbo = manager.get_or_create("half", width=64)

        assert (fbo.width, fbo.height) == (64, 300)

    def test_it_is_declared_once_and_above_zero(self) -> None:
        manager = make_manager()
        manager.declare("half", dtype="f1", scale=0.5)
        manager.declare("half", dtype="f1", scale=0.5)

        with pytest.raises(ValueError, match=r"already declared at scale 0\.5"):
            manager.declare("half", dtype="f1")
        with pytest.raises(ValueError, match="above zero"):
            manager.declare("none", dtype="f1", scale=0)


class TestDeclaringAScale:
    @pytest.mark.parametrize("scale", [0.0, -1.0, float("inf"), float("nan")])
    def test_one_that_is_no_size_is_refused(self, scale: float) -> None:
        with pytest.raises(ValueError, match="scale"):
            make_manager().declare("bloom", dtype="f2", scale=scale)

    def test_one_that_came_too_late_is_refused(self) -> None:
        manager = make_manager()
        manager.get_or_create("bloom")
        with pytest.raises(ValueError, match="already exists"):
            manager.declare("bloom", dtype="f1", scale=0.5)
        manager.declare("bloom", dtype="f1")

    def test_one_made_in_pixels_takes_no_notice_of_it(self) -> None:
        manager = make_manager()
        made = manager.get_or_create("bloom", width=64, height=32)
        manager.declare("bloom", dtype="f1", scale=0.5)
        manager.resize_all(400, 300)
        assert (made.width, made.height) == (64, 32)
