"""One editing session: a world, its history, its journal, its rules.

Everything that edits a scene goes through a `StudioSession`. It owns
the `EntityManager` being edited, the `CommandStack`, the `Journal`,
and the approval mode, which decides whether an edit applies at once,
waits for a person, or is only described.

In `PLAN` mode an edit is applied, its diff captured, and then
reverted, so the caller gets the real consequence and the world ends
as it started.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

from pyguara.config.manager import ConfigManager
from pyguara.ecs.manager import EntityManager
from pyguara.log import get_logger
from pyguara.prefabs.registry import ComponentRegistry, get_component_registry
from pyguara.resources.manager import ResourceManager
from pyguara.studio.agent.journal import Actor, Journal
from pyguara.studio.commands.base import EditCommand, EditError
from pyguara.studio.commands.stack import CommandStack
from pyguara.studio.model.snapshot import (
    SceneDiff,
    SceneSnapshot,
    diff_snapshots,
    snapshot_scene,
)

logger = get_logger(__name__)


class EditorMode(str, Enum):
    """Whether the scene is being edited or the game is being played.

    The scene being edited and the game being run are not the same thing
    at the same time: Play snapshots the world, Stop restores it, and an
    edit made while playing is refused.
    """

    EDIT = "edit"
    """Nothing simulates. The scene is the thing on screen, and it is
    editable."""

    PLAY = "play"
    """The game runs. Edits are refused rather than silently lost, and
    Stop puts the scene back as it was."""


class ApprovalMode(str, Enum):
    """How an edit requested by an actor is handled.

    A `str` enum so it crosses a JSON boundary without an encoder hook --
    the mode is part of an agent's reply, so it has to.
    """

    AUTO = "auto"
    """Apply it. The default for a human at the keyboard."""

    ASK = "ask"
    """Hold it for a person to approve or reject.

    What to run an unfamiliar agent under: every edit becomes a queued
    `PendingEdit` carrying the diff it *would* produce, so the reviewer
    sees the consequence rather than the request.
    """

    PLAN = "plan"
    """Describe it and change nothing.

    Implemented by applying the edit, capturing the diff and reverting, so
    the description is the real consequence and not a guess at it.
    """


@dataclass(frozen=True)
class PendingEdit:
    """An edit waiting for a person's decision.

    Attributes:
        pending_id: Its handle, for `approve()` and `reject()`.
        actor: Who asked.
        label: The command's label.
        description: The command's `describe()`.
        diff: What applying it would change.
        command: The command itself, already reverted and ready to re-apply.
    """

    pending_id: str
    actor: Actor
    label: str
    description: dict[str, Any]
    diff: SceneDiff
    command: EditCommand

    def to_dict(self) -> dict[str, Any]:
        """Return the JSON-serializable form.

        Returns:
            The pending edit as a plain dict.
        """
        return {
            "pending_id": self.pending_id,
            "actor": self.actor.value,
            "label": self.label,
            "description": self.description,
            "diff": self.diff.to_dict(),
        }


@dataclass(frozen=True)
class EditOutcome:
    """What happened when an edit was requested.

    Attributes:
        status: `applied`, `pending`, `planned` or `rejected`.
        label: The command's label.
        description: The command's `describe()`.
        diff: What changed -- or, for `pending` and `planned`, what would.
        pending_id: Set when the edit is queued for approval.
    """

    status: str
    label: str
    description: dict[str, Any] = field(default_factory=dict)
    diff: SceneDiff = field(default_factory=SceneDiff)
    pending_id: str | None = None

    @property
    def applied(self) -> bool:
        """Whether the world actually changed."""
        return self.status == "applied"

    def to_dict(self) -> dict[str, Any]:
        """Return the JSON-serializable form.

        Returns:
            The outcome as a plain dict.
        """
        data: dict[str, Any] = {
            "status": self.status,
            "label": self.label,
            "description": self.description,
            "diff": self.diff.to_dict(),
        }
        if self.pending_id is not None:
            data["pending_id"] = self.pending_id
        return data


class StudioSession:
    """A world being edited, with its history, journal and rules."""

    def __init__(
        self,
        world: EntityManager,
        *,
        scene_name: str | None = None,
        project_root: Path | None = None,
        component_registry: ComponentRegistry | None = None,
        journal: Journal | None = None,
        approval_mode: ApprovalMode = ApprovalMode.AUTO,
        scene_io: Any = None,
        config_manager: ConfigManager | None = None,
        resource_manager: ResourceManager | None = None,
    ) -> None:
        """Open a session over `world`.

        Args:
            world: The world to edit. A session is bound to one: an undo
                history that spanned a scene switch would be reverting
                commands into a world that never saw them applied.
            scene_name: The scene's name, for snapshots and the journal.
            project_root: The project directory, for operations that read
                or write files.
            component_registry: Resolves component names. Defaults to the
                global registry, which is the one `create_application()`
                puts in the container.
            journal: Where to record actions. Defaults to an in-memory
                journal.
            approval_mode: How edits are handled.
            scene_io: Reaches the serializer and the live scene, for the
                operations that save and open. None in a session built by
                hand, and those operations then say what is missing
                rather than failing somewhere deeper.
            config_manager: The engine's configuration, for the `config`
                operation. None in a session built by hand, and the
                operation then says what is missing.
            resource_manager: The engine's resource manager, for the
                `resources` operation. None in a session built by hand.
        """
        self._world = world
        self._scene_name = scene_name
        self._project_root = project_root
        self._registry = (
            component_registry
            if component_registry is not None
            else get_component_registry()
        )
        self._journal = journal if journal is not None else Journal()
        self._scene_io = scene_io
        self._config_manager = config_manager
        self._resource_manager = resource_manager
        # Edit unless something says otherwise: a session built by hand,
        # or driven by the agent harness, is editing a scene that is not
        # running. The editor sets this when Play is pressed.
        self._mode = EditorMode.EDIT
        self._stack = CommandStack(world)
        self._approval_mode = approval_mode
        self._pending: dict[str, PendingEdit] = {}
        # Who the session attributes an edit to when a caller does not say.
        # Set for the duration of one operation by `acting_as`, so a
        # handler does not have to thread the actor through every call --
        # and, more to the point, cannot forget to. Handlers that
        # hardcoded `Actor.AGENT` recorded a script's edits as an agent's,
        # which makes the provenance the field exists for a fiction.
        self._actor = Actor.HUMAN
        # Set by a harness that owns the frame loop. None in a live
        # editor, where the application drives its own -- which is why the
        # run operations check for it rather than assuming one.
        self._harness: Any = None

        self._journal.record(
            Actor.SYSTEM,
            "session_open",
            detail={
                "scene": scene_name,
                "project_root": str(project_root) if project_root else None,
                "approval_mode": approval_mode.value,
            },
        )

    @property
    def mode(self) -> EditorMode:
        """Whether the scene is being edited or the game is playing."""
        return self._mode

    @property
    def playing(self) -> bool:
        """Whether the game is playing, so that edits are refused."""
        return self._mode is EditorMode.PLAY

    def set_mode(self, mode: EditorMode) -> None:
        """Switch between editing the scene and playing the game.

        Args:
            mode: The mode to enter.
        """
        if mode is self._mode:
            return
        self._mode = mode
        self._journal.record(Actor.SYSTEM, "mode", detail={"mode": mode.value})
        logger.info(f"Studio is now in {mode.value} mode.")

    def require_editing(self, action: str) -> None:
        """Refuse to go on while the game is playing.

        A playing game rewrites what it drives on every tick, and Stop puts
        the scene back as it was, so a change made now would be lost.

        Args:
            action: What was asked for, in a word, for the message.

        Raises:
            EditError: If the game is playing.
        """
        if self._mode is EditorMode.PLAY:
            raise EditError(
                f"The game is playing, and a playing game is not editable, so "
                f"'{action}' was refused: the game overwrites what it drives, and "
                f"Stop restores the scene. Press Stop, then edit the scene."
            )

    def _require_history_access(self, action: str, actor: Actor) -> None:
        """Refuse a move through the history this actor may not make.

        An undo cannot be queued, and it can take back a person's work.

        Args:
            action: The move, for the message.
            actor: Who is asking.

        Raises:
            EditError: If the game is playing, or `actor` is not a person and
                the approval mode is not `AUTO`.
        """
        self.require_editing(action)
        if actor is Actor.HUMAN or self._approval_mode is ApprovalMode.AUTO:
            return
        raise EditError(
            f"'{action}' cannot be held for review, so in "
            f"'{self._approval_mode.value}' mode only a person may do it."
        )

    @property
    def scene_io(self) -> Any:
        """Saving and opening, or None when the session cannot reach them."""
        return self._scene_io

    @property
    def config_manager(self) -> ConfigManager | None:
        """The engine's configuration, or None when the session has none."""
        return self._config_manager

    @property
    def resource_manager(self) -> ResourceManager | None:
        """The engine's resource manager, or None when the session has none."""
        return self._resource_manager

    @property
    def world(self) -> EntityManager:
        """The world being edited."""
        return self._world

    @property
    def scene_name(self) -> str | None:
        """The edited scene's name, when known."""
        return self._scene_name

    @property
    def project_root(self) -> Path | None:
        """The project directory, when the session was given one."""
        return self._project_root

    @property
    def registry(self) -> ComponentRegistry:
        """The component registry that resolves names to classes."""
        return self._registry

    @property
    def stack(self) -> CommandStack:
        """The undo history."""
        return self._stack

    @property
    def journal(self) -> Journal:
        """The action record."""
        return self._journal

    @property
    def approval_mode(self) -> ApprovalMode:
        """How edits are currently handled."""
        return self._approval_mode

    @property
    def actor(self) -> Actor:
        """Who edits are attributed to when a caller does not say."""
        return self._actor

    @property
    def harness(self) -> Any:
        """The run harness driving the frame loop, or None.

        None in a live editor, where the application drives its own loop
        and stepping it from an operation would fight with it.
        """
        return self._harness

    def attach_harness(self, harness: Any) -> None:
        """Let the run operations drive frames through `harness`.

        Args:
            harness: A `StudioHarness` over this session's application.
        """
        self._harness = harness

    @contextmanager
    def acting_as(self, actor: Actor) -> Iterator[None]:
        """Attribute edits made inside the block to `actor`.

        What a transport wraps one operation in. Restores the previous
        actor on the way out, including on an exception, so a failed
        agent call cannot leave the session attributing a person's next
        edit to the agent.

        Args:
            actor: Who to attribute to.

        Yields:
            None.
        """
        previous = self._actor
        self._actor = actor
        try:
            yield
        finally:
            self._actor = previous

    def set_approval_mode(self, mode: ApprovalMode) -> None:
        """Change how edits are handled.

        Queued edits are left queued: switching to `AUTO` is a statement
        about future edits, not a blanket approval of the ones a person
        has not looked at yet. Approving those is a separate, deliberate
        act.

        Args:
            mode: The new mode.
        """
        if mode is self._approval_mode:
            return
        previous = self._approval_mode
        self._approval_mode = mode
        self._journal.record(
            Actor.SYSTEM,
            "approval_mode",
            detail={"from": previous.value, "to": mode.value},
        )

    # ----------------------------------------------------------------
    # Editing
    # ----------------------------------------------------------------

    def apply(
        self,
        command: EditCommand,
        *,
        actor: Actor | None = None,
        action: str | None = None,
        coalesce: bool = False,
    ) -> EditOutcome:
        """Request `command`, honouring the approval mode.

        Args:
            command: The edit to make.
            actor: Who is asking. Defaults to the session's current actor,
                which a transport sets with `acting_as` -- so a handler
                cannot misattribute an edit by forgetting to pass this.
            action: The operation name to journal this under. Defaults to
                the command's class name.
            coalesce: Offer the command to the previous one to merge with,
                so a continuous gesture is one undo entry.

        Returns:
            What happened, including the diff.

        Raises:
            EditError: If the command could not be applied. The failure is
                journaled before it propagates -- a failed agent call is
                exactly what a reviewer wants to see.
        """
        action = action or type(command).__name__
        actor = actor if actor is not None else self._actor

        self.require_editing(action)
        if self._approval_mode is ApprovalMode.PLAN:
            return self._plan(command, actor=actor, action=action)
        if self._approval_mode is ApprovalMode.ASK:
            return self._queue(command, actor=actor, action=action)
        return self._commit(command, actor=actor, action=action, coalesce=coalesce)

    def _commit(
        self,
        command: EditCommand,
        *,
        actor: Actor,
        action: str,
        coalesce: bool = False,
        detail: dict[str, Any] | None = None,
    ) -> EditOutcome:
        """Apply `command` for real, journaling the result either way.

        Args:
            command: The edit to make.
            actor: Who is asking.
            action: The operation name to journal under.
            coalesce: Merge into the previous command where possible.
            detail: What to journal beside the command's description.

        Returns:
            The outcome.

        Raises:
            EditError: If the command could not be applied.
        """
        before = self.snapshot()
        try:
            self._stack.do(command, coalesce=coalesce)
        except EditError as exc:
            self._journal.record(actor, action, ok=False, error=str(exc))
            raise

        description = command.describe()
        self._journal.record(actor, action, detail={**(detail or {}), **description})
        return EditOutcome(
            status="applied",
            label=command.label,
            description=description,
            diff=diff_snapshots(before, self.snapshot()),
        )

    def _plan(self, command: EditCommand, *, actor: Actor, action: str) -> EditOutcome:
        """Report what `command` would do, and change nothing.

        Applied and reverted, not predicted, so the diff is the real
        consequence.

        The pair runs inside `suppress_notifications()`, so nothing watching
        the world reacts to an edit that is about to be undone. A planned
        delete would otherwise drop the entity from the spatial index and
        queue its physics body for teardown, and the revert cannot restore
        either.

        Args:
            command: The edit to describe.
            actor: Who is asking.
            action: The operation name to journal under.

        Returns:
            The outcome, with `status` of "planned".

        Raises:
            EditError: If the command could not be applied, which is worth
                knowing in plan mode too -- an edit that cannot be made is
                the most useful thing a plan can report.
        """
        before = self.snapshot()
        with self._world.suppress_notifications():
            try:
                command.apply(self._world)
            except EditError as exc:
                self._journal.record(actor, action, ok=False, error=str(exc))
                raise

            description = command.describe()
            diff = diff_snapshots(before, self.snapshot())
            command.revert(self._world)

        self._journal.record(actor, action, detail={"planned": True, **description})
        return EditOutcome(
            status="planned",
            label=command.label,
            description=description,
            diff=diff,
        )

    def _queue(self, command: EditCommand, *, actor: Actor, action: str) -> EditOutcome:
        """Hold `command` for a person, carrying the diff it would make.

        The diff is obtained the same way `_plan` does -- including inside
        `suppress_notifications()`, so a queued edit nobody has approved
        yet does not reach the physics bodies or the spatial index. The
        command is left reverted and re-applied on approval, and *that*
        apply notifies normally, because by then the edit is real.

        Args:
            command: The edit to queue.
            actor: Who is asking.
            action: The operation name to journal under.

        Returns:
            The outcome, with `status` of "pending" and a `pending_id`.

        Raises:
            EditError: If the command could not be applied. An edit that
                cannot be made is not worth a person's attention.
        """
        before = self.snapshot()
        with self._world.suppress_notifications():
            try:
                command.apply(self._world)
            except EditError as exc:
                self._journal.record(actor, action, ok=False, error=str(exc))
                raise

            description = command.describe()
            diff = diff_snapshots(before, self.snapshot())
            command.revert(self._world)

        pending_id = uuid.uuid4().hex[:12]
        self._pending[pending_id] = PendingEdit(
            pending_id=pending_id,
            actor=actor,
            label=command.label,
            description=description,
            diff=diff,
            command=command,
        )
        self._journal.record(
            actor,
            action,
            detail={"pending_id": pending_id, **description},
        )
        return EditOutcome(
            status="pending",
            label=command.label,
            description=description,
            diff=diff,
            pending_id=pending_id,
        )

    # ----------------------------------------------------------------
    # Approval
    # ----------------------------------------------------------------

    @property
    def pending(self) -> tuple[PendingEdit, ...]:
        """Edits waiting for a decision, oldest first."""
        return tuple(self._pending.values())

    def approve(self, pending_id: str, *, actor: Actor | None = None) -> EditOutcome:
        """Apply a queued edit.

        Args:
            pending_id: The handle from the `EditOutcome` that queued it.
            actor: Who approves, which the journal records. Defaults to the
                session's current actor.

        Returns:
            The outcome, now applied.

        Raises:
            EditError: If `actor` is not a person, the game is playing, there
                is no such pending edit, or it no longer applies -- the
                world may have moved since it was queued, and an edit that
                was reviewed against a different state must fail rather
                than land on a surprise.
        """
        actor = actor if actor is not None else self._actor
        if actor is not Actor.HUMAN:
            raise EditError(
                "Only a person can approve an edit. It stays queued; whoever "
                "asked for it may 'reject' it to take it back."
            )
        self.require_editing("approve")
        entry = self._pending.pop(pending_id, None)
        if entry is None:
            raise EditError(
                f"No pending edit '{pending_id}'. It may have been approved, "
                f"rejected, or belong to an earlier session."
            )

        outcome = self._commit(
            entry.command,
            actor=actor,
            action="approve",
            detail={"pending_id": pending_id, "requested_by": entry.actor.value},
        )
        return EditOutcome(
            status="applied",
            label=outcome.label,
            description=outcome.description,
            diff=outcome.diff,
            pending_id=pending_id,
        )

    def reject(
        self, pending_id: str, reason: str = "", *, actor: Actor | None = None
    ) -> EditOutcome:
        """Discard a queued edit. Any actor may: it changes nothing.

        Args:
            pending_id: The handle from the `EditOutcome` that queued it.
            reason: Why, recorded in the journal so an agent reading it
                back can learn what not to propose again.
            actor: Who rejects it. Defaults to the session's current actor.

        Returns:
            The outcome, with `status` of "rejected".

        Raises:
            EditError: If there is no such pending edit.
        """
        entry = self._pending.pop(pending_id, None)
        if entry is None:
            raise EditError(f"No pending edit '{pending_id}'.")

        self._journal.record(
            actor if actor is not None else self._actor,
            "reject",
            detail={
                "pending_id": pending_id,
                "label": entry.label,
                "reason": reason,
            },
        )
        return EditOutcome(
            status="rejected",
            label=entry.label,
            description=entry.description,
            pending_id=pending_id,
        )

    # ----------------------------------------------------------------
    # History
    # ----------------------------------------------------------------

    def undo(self, *, actor: Actor | None = None) -> EditOutcome | None:
        """Revert the most recent edit.

        Args:
            actor: Who is asking. Defaults to the session's current actor.

        Returns:
            The outcome, or None when the history is empty.

        Raises:
            EditError: If the game is playing, or the approval mode leaves
                the history to a person and `actor` is not one.
        """
        actor = actor if actor is not None else self._actor
        self._require_history_access("undo", actor)
        before = self.snapshot()
        command = self._stack.undo()
        if command is None:
            return None

        self._journal.record(actor, "undo", detail={"label": command.label})
        return EditOutcome(
            status="applied",
            label=f"Undo {command.label}",
            description=command.describe(),
            diff=diff_snapshots(before, self.snapshot()),
        )

    def redo(self, *, actor: Actor | None = None) -> EditOutcome | None:
        """Re-apply the most recently undone edit.

        Args:
            actor: Who is asking. Defaults to the session's current actor.

        Returns:
            The outcome, or None when there is nothing to redo.

        Raises:
            EditError: As `undo()` raises it.
        """
        actor = actor if actor is not None else self._actor
        self._require_history_access("redo", actor)
        before = self.snapshot()
        command = self._stack.redo()
        if command is None:
            return None

        self._journal.record(actor, "redo", detail={"label": command.label})
        return EditOutcome(
            status="applied",
            label=f"Redo {command.label}",
            description=command.describe(),
            diff=diff_snapshots(before, self.snapshot()),
        )

    def undo_to(self, index: int, *, actor: Actor | None = None) -> EditOutcome:
        """Undo until only the first `index` edits remain applied.

        Args:
            index: How many edits to leave applied. 0 reverts everything.
            actor: Who is asking. Defaults to the session's current actor.

        Returns:
            The outcome, whose description has `index` and `reverted`, how
            many edits were taken back.

        Raises:
            EditError: As `undo()` raises it.
            ValueError: If `index` is not in the history.
        """
        actor = actor if actor is not None else self._actor
        self._require_history_access("undo_to", actor)
        before = self.snapshot()
        reverted = self._stack.undo_to(index)
        detail = {"index": index, "reverted": reverted}
        self._journal.record(actor, "undo_to", detail=detail)
        return EditOutcome(
            status="applied",
            label=f"Undo {reverted} edit(s)",
            description=detail,
            diff=diff_snapshots(before, self.snapshot()),
        )

    # ----------------------------------------------------------------
    # Reading
    # ----------------------------------------------------------------

    def snapshot(self, *, include_components: bool = True) -> SceneSnapshot:
        """Read the world as it is now.

        Args:
            include_components: Read component field values too.

        Returns:
            The snapshot.
        """
        return snapshot_scene(
            self._world,
            scene_name=self._scene_name,
            include_components=include_components,
        )

    def measure(self, change: Callable[[], None]) -> SceneDiff:
        """Run `change` and report what it did to the world.

        For edits that do not go through a command -- a scene load, a
        system running a frame -- where the question is still "what moved?".

        Args:
            change: The thing to do.

        Returns:
            The difference the call made.
        """
        before = self.snapshot()
        change()
        return diff_snapshots(before, self.snapshot())
