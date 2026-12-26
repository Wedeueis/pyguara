"""What an application calls that it does not own."""

from typing import Protocol, runtime_checkable


@runtime_checkable
class EditorInputSink(Protocol):
    """Something that may consume an input event before the game sees it.

    Declared here, structurally, rather than importing `EditorLayer`: the
    editor is an optional dev surface that needs Dear ImGui, and the core
    runtime must import cleanly without it.
    """

    def process_event(self, event: object) -> bool:
        """Take one engine event and report whether it was consumed.

        Args:
            event: An engine event from `Window.poll_events()`.

        Returns:
            True when the implementation is using that input this frame, so
            the caller must not also route it to the game.
        """
        ...


class StepHook(Protocol):
    """Something that needs a place in the frame, around the fixed updates.

    For a subsystem that has to run outside any scene. Networking is one:
    received state must be applied before the simulation runs, and new state
    sent after it, and neither belongs to whichever scene happens to be active.
    """

    def before_fixed_updates(self, frame_time: float) -> None:
        """Run after input and queued events, before this frame's fixed updates.

        Args:
            frame_time: This frame's simulated seconds, after clamping and scaling.
        """
        ...

    def after_fixed_updates(self, frame_time: float) -> None:
        """Run after this frame's fixed updates, before `_update()` and rendering.

        Args:
            frame_time: This frame's simulated seconds, after clamping and scaling.
        """
        ...
