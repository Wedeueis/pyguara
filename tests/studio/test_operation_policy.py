"""What an agent may do in each approval mode, and which files it reaches."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from pyguara.common.components import Transform
from pyguara.ecs.manager import EntityManager
from pyguara.resources.loaders.data_loader import JsonLoader
from pyguara.resources.manager import ResourceManager
from pyguara.studio.agent.harness import RgbaImage, StudioHarness
from pyguara.studio.agent.journal import Actor
from pyguara.studio.commands.base import EditError
from pyguara.studio.commands.entity import DuplicateEntity, SetEnabled, SetField
from pyguara.studio.model.values import decode
from pyguara.studio.ops.builtin import default_registry
from pyguara.studio.ops.registry import Operation, OperationRegistry, RiskClass
from pyguara.studio.ops.run import MAX_FRAMES
from pyguara.studio.session import ApprovalMode, EditorMode, StudioSession

pytestmark = pytest.mark.unit


class _Application:
    """Counts the frames it is stepped."""

    def __init__(self) -> None:
        self.frames = 0

    def step(self) -> bool:
        self.frames += 1
        return True


class _SceneIO:
    """Remembers what was saved and opened."""

    open_name: str | None = None

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def exists(self, name: str) -> bool:
        return True

    def left_out(self, name: str) -> tuple[str, ...]:
        return ()

    def saves(self) -> list[str]:
        return ["level"]

    def save(self, name: str) -> bool:
        self.calls.append(("save", name))
        return True

    def load(self, name: str) -> bool:
        self.calls.append(("load", name))
        return True


class _Config:
    """A configuration that can only be saved."""

    file_path = Path("config.json")
    saved = False

    def save(self) -> bool:
        self.saved = True
        return True


@pytest.fixture
def ops() -> OperationRegistry:
    return default_registry()


@pytest.fixture
def session(
    populated: EntityManager, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> StudioSession:
    project = tmp_path / "project"
    (project / "assets").mkdir(parents=True)
    (project / "assets" / "hero.json").write_text('{"hp": 3}', encoding="utf-8")
    (tmp_path / "secret.json").write_text('{"key": "x"}', encoding="utf-8")
    manager = ResourceManager()
    manager.register_loader(JsonLoader())
    session = StudioSession(
        populated,
        scene_name="level",
        project_root=project,
        scene_io=_SceneIO(),
        config_manager=_Config(),  # type: ignore[arg-type]
        resource_manager=manager,
    )
    harness = StudioHarness(_Application(), session, out_dir=project / ".agent-view")
    monkeypatch.setattr(harness, "_compose", lambda: RgbaImage(b"\0\0\0\xff" * 4, 2, 2))
    monkeypatch.setattr(harness, "_world_image", lambda: None)
    session.attach_harness(harness)
    return session


def _invoke(
    ops: OperationRegistry,
    session: StudioSession,
    operation_name: str,
    /,
    actor: Actor = Actor.AGENT,
    **arguments: Any,
) -> Any:
    return ops.invoke(session, operation_name, arguments, actor=actor)


# The verbs that run the game or write a file, by operation.
NOT_REVIEWABLE: list[tuple[str, dict[str, Any]]] = [
    ("run_frames", {"frames": 1}),
    ("capture_frame", {"name": "x"}),
    ("scene", {"operation": "save"}),
    ("scene", {"operation": "open", "name": "level"}),
    ("config", {"operation": "save"}),
    ("resources", {"operation": "reload", "name": "hero.json"}),
]


class TestApprovalModeIsEnforced:
    @pytest.mark.parametrize("mode", [ApprovalMode.ASK, ApprovalMode.PLAN])
    @pytest.mark.parametrize("actor", [Actor.AGENT, Actor.SCRIPT])
    @pytest.mark.parametrize(("name", "arguments"), NOT_REVIEWABLE)
    def test_what_cannot_be_reviewed_needs_a_person(
        self,
        ops: OperationRegistry,
        session: StudioSession,
        mode: ApprovalMode,
        actor: Actor,
        name: str,
        arguments: dict[str, Any],
    ) -> None:
        session.set_approval_mode(mode)
        result = _invoke(ops, session, name, actor, **arguments)

        assert not result.ok
        assert "only a person" in result.error
        assert session.scene_io.calls == []
        assert session.config_manager.saved is False  # type: ignore[union-attr]
        assert session.harness.frame == 0
        assert not session.harness.out_dir.exists()
        assert session.journal.failures()[-1].actor is actor

    @pytest.mark.parametrize(
        ("name", "arguments"),
        [
            ("run_frames", {"frames": 1}),
            ("scene", {"operation": "save"}),
            ("config", {"operation": "save"}),
        ],
    )
    def test_the_person_may_in_any_mode_and_an_agent_in_auto(
        self,
        ops: OperationRegistry,
        session: StudioSession,
        name: str,
        arguments: dict[str, Any],
    ) -> None:
        assert _invoke(ops, session, name, **arguments).ok
        session.set_approval_mode(ApprovalMode.ASK)
        assert _invoke(ops, session, name, Actor.HUMAN, **arguments).ok

    @pytest.mark.parametrize(
        ("name", "arguments"),
        [
            ("scene", {"operation": "list"}),
            ("resources", {"operation": "list"}),
            ("history", {"operation": "list"}),
            ("history", {}),
            ("approvals", {}),
            ("journal", {}),
            ("scene_tree", {}),
        ],
    )
    def test_reading_is_always_allowed(
        self,
        ops: OperationRegistry,
        session: StudioSession,
        name: str,
        arguments: dict[str, Any],
    ) -> None:
        session.set_approval_mode(ApprovalMode.PLAN)
        result = _invoke(ops, session, name, **arguments)
        assert result.ok, result.error

    @pytest.mark.parametrize("mode", [ApprovalMode.ASK, ApprovalMode.PLAN])
    @pytest.mark.parametrize("verb", ["undo", "redo", "undo_to"])
    def test_an_agent_does_not_take_back_a_persons_edit(
        self,
        ops: OperationRegistry,
        session: StudioSession,
        mode: ApprovalMode,
        verb: str,
    ) -> None:
        session.apply(SetEnabled("root", False))
        session.apply(SetEnabled("child_a", False))
        session.undo()
        session.set_approval_mode(mode)

        extra = {"index": 0} if verb == "undo_to" else {}
        result = _invoke(ops, session, "history", operation=verb, **extra)

        assert not result.ok
        assert len(session.stack.undo_labels) == 1
        assert len(session.stack.redo_labels) == 1

    def test_the_verbs_an_operation_takes_are_the_ones_it_has_a_risk_for(
        self, ops: OperationRegistry
    ) -> None:
        for operation in ops:
            properties = operation.parameters.get("properties", {})
            verbs = properties.get("operation", {}).get("enum")
            assert set(operation.verb_risks) == set(verbs or ()), operation.name

    def test_the_description_says_what_each_verb_risks(
        self, ops: OperationRegistry
    ) -> None:
        assert "save: write_disk" in ops.require("scene").description

    def test_an_unknown_verb_is_a_correction_in_every_mode(
        self, ops: OperationRegistry, session: StudioSession
    ) -> None:
        session.set_approval_mode(ApprovalMode.ASK)
        result = _invoke(ops, session, "scene", operation="export")
        assert "Valid: save, open, new, list" in result.error


class TestApproval:
    @pytest.fixture
    def queued(self, session: StudioSession, ops: OperationRegistry) -> str:
        session.set_approval_mode(ApprovalMode.ASK)
        result = _invoke(ops, session, "set_enabled", entity_id="root", enabled=False)
        return str(result.result["pending_id"])

    @pytest.mark.parametrize("actor", [Actor.AGENT, Actor.SCRIPT, Actor.SYSTEM])
    @pytest.mark.parametrize("mode", list(ApprovalMode))
    def test_only_a_person_approves(
        self,
        ops: OperationRegistry,
        session: StudioSession,
        queued: str,
        actor: Actor,
        mode: ApprovalMode,
    ) -> None:
        session.set_approval_mode(mode)
        result = _invoke(
            ops, session, "approvals", actor, operation="approve", pending_id=queued
        )

        assert not result.ok
        assert session.world.is_entity_enabled("root") is True
        assert [entry.pending_id for entry in session.pending] == [queued]

    def test_the_record_says_who_approved_and_who_asked(
        self, ops: OperationRegistry, session: StudioSession, queued: str
    ) -> None:
        result = _invoke(
            ops,
            session,
            "approvals",
            Actor.HUMAN,
            operation="approve",
            pending_id=queued,
        )
        assert result.ok, result.error
        entry = session.journal.tail(1)[0]
        assert (entry.action, entry.actor) == ("approve", Actor.HUMAN)
        assert entry.detail["requested_by"] == "agent"

    def test_an_agent_may_withdraw_its_edit_under_its_own_name(
        self, ops: OperationRegistry, session: StudioSession, queued: str
    ) -> None:
        result = _invoke(
            ops, session, "approvals", operation="reject", pending_id=queued
        )
        assert result.ok, result.error
        assert session.pending == ()
        assert session.journal.tail(1)[0].actor is Actor.AGENT


class TestCapturePaths:
    @pytest.mark.parametrize(
        "name",
        [
            "../escape",
            "a/b",
            "a\\b",
            "/tmp/escape",
            "C:escape",
            "..",
            ".",
            "",
            "x\0y",
            "x\ny",
        ],
    )
    def test_a_name_that_is_a_path_is_refused(
        self, ops: OperationRegistry, session: StudioSession, tmp_path: Path, name: str
    ) -> None:
        before = sorted(tmp_path.rglob("*"))
        result = _invoke(ops, session, "capture_frame", name=name)

        assert not result.ok
        assert sorted(tmp_path.rglob("*")) == before

    def test_a_plain_name_and_the_default_are_written_inside(
        self, ops: OperationRegistry, session: StudioSession
    ) -> None:
        out_dir = session.harness.out_dir
        assert _invoke(ops, session, "capture_frame", name="after jump.2").ok
        assert _invoke(ops, session, "capture_frame").ok
        assert {path.name for path in out_dir.iterdir()} == {
            "after jump.2.png",
            "frame_0000.png",
        }

    def test_a_link_out_of_the_folder_is_not_followed(
        self, ops: OperationRegistry, session: StudioSession, tmp_path: Path
    ) -> None:
        out_dir = session.harness.out_dir
        out_dir.mkdir(parents=True)
        victim = tmp_path / "victim"
        victim.write_text("mine", encoding="utf-8")
        try:
            (out_dir / "x.png").symlink_to(victim)
        except OSError:
            pytest.skip("this machine does not let a test make a link")

        assert not _invoke(ops, session, "capture_frame", name="x").ok
        assert victim.read_text(encoding="utf-8") == "mine"


class TestRunFrames:
    @pytest.mark.parametrize("frames", [MAX_FRAMES + 1, 10**12, -1, True, 1.5])
    def test_a_count_it_will_not_run_is_refused(
        self, ops: OperationRegistry, session: StudioSession, frames: Any
    ) -> None:
        assert not _invoke(ops, session, "run_frames", frames=frames).ok
        assert session.harness.frame == 0

    def test_the_limit_is_in_the_schema(self, ops: OperationRegistry) -> None:
        frames = ops.require("run_frames").parameters["properties"]["frames"]
        assert frames["maximum"] == MAX_FRAMES


class TestResourcePaths:
    @pytest.mark.parametrize("verb", ["preview", "spawn", "reload"])
    def test_a_file_outside_the_project_is_refused(
        self,
        ops: OperationRegistry,
        session: StudioSession,
        tmp_path: Path,
        verb: str,
    ) -> None:
        root = session.project_root
        assert root is not None
        link = root / "link.json"
        names = [
            str(tmp_path / "secret.json"),
            str(root / ".." / "secret.json"),
            "/etc/hostname.json",
        ]
        try:
            link.symlink_to(tmp_path / "secret.json")
            names.append(str(link))
        except OSError:  # Windows without the right to make one
            pass
        for name in names:
            result = _invoke(ops, session, "resources", operation=verb, name=name)
            assert not result.ok, name
            assert "not one of this project's resources" in result.error
        assert list(session.resource_manager.iter_cached()) == []  # type: ignore[union-attr]

    def test_a_file_inside_it_is_read(
        self, ops: OperationRegistry, session: StudioSession
    ) -> None:
        path = session.project_root / "assets" / "hero.json"  # type: ignore[operator]
        result = _invoke(ops, session, "resources", operation="preview", name=str(path))
        assert result.ok, result.error
        assert result.result["data"] == {"hp": 3}

    def test_a_path_starts_from_the_project_not_from_the_shell(
        self,
        ops: OperationRegistry,
        session: StudioSession,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        elsewhere = tmp_path / "elsewhere" / "assets"
        elsewhere.mkdir(parents=True)
        (elsewhere / "hero.json").write_text("{}", encoding="utf-8")
        monkeypatch.chdir(elsewhere.parent)
        for _ in range(2):
            result = _invoke(
                ops, session, "resources", operation="preview", name="assets/hero.json"
            )
            assert result.ok, result.error
            assert result.result["data"] == {"hp": 3}

    def test_an_indexed_file_is_read_wherever_it_is(
        self, ops: OperationRegistry, session: StudioSession, tmp_path: Path
    ) -> None:
        """The game's bootstrap chose it: a shared asset folder, say."""
        shared = tmp_path / "shared"
        shared.mkdir()
        (shared / "common.json").write_text(json.dumps({"a": 1}), encoding="utf-8")
        session.resource_manager.index_directory(str(shared))  # type: ignore[union-attr]
        for name in ("common", str(shared / "common.json")):
            result = _invoke(ops, session, "resources", operation="preview", name=name)
            assert result.ok, result.error


class TestPlaying:
    """A playing game's world is thrown away by Stop, so nothing edits it."""

    @pytest.fixture
    def playing(self, session: StudioSession) -> StudioSession:
        session.apply(SetField("root", Transform, "rotation", 1.0))
        session.apply(SetField("root", Transform, "rotation", 2.0))
        session.undo()
        session.set_mode(EditorMode.PLAY)
        return session

    @pytest.mark.parametrize(
        ("name", "arguments"),
        [
            ("history", {"operation": "undo"}),
            ("history", {"operation": "redo"}),
            ("history", {"operation": "undo_to", "index": 0}),
            ("scene", {"operation": "save"}),
            ("scene", {"operation": "open", "name": "level"}),
            ("scene", {"operation": "new"}),
            ("set_enabled", {"entity_id": "root", "enabled": False}),
        ],
    )
    def test_nothing_reaches_the_world(
        self,
        ops: OperationRegistry,
        playing: StudioSession,
        name: str,
        arguments: dict[str, Any],
    ) -> None:
        before = playing.snapshot().to_dict()
        result = _invoke(ops, playing, name, Actor.HUMAN, **arguments)
        assert not result.ok
        assert "Stop" in result.error
        assert playing.snapshot().to_dict() == before
        assert playing.scene_io.calls == []

    def test_a_queued_edit_waits_for_stop(self, session: StudioSession) -> None:
        session.set_approval_mode(ApprovalMode.ASK)
        queued = session.apply(SetEnabled("root", False)).pending_id
        assert queued is not None
        session.set_mode(EditorMode.PLAY)
        with pytest.raises(EditError, match="Stop"):
            session.approve(queued)
        session.set_mode(EditorMode.EDIT)
        assert session.approve(queued).applied


def test_a_refusal_names_the_verb_a_call_left_out(session: StudioSession) -> None:
    ops = OperationRegistry()
    ops.register(
        Operation(
            name="files",
            summary="",
            risk=RiskClass.WRITE_DISK,
            parameters={
                "type": "object",
                "properties": {"operation": {"type": "string", "default": "save"}},
            },
            handler=lambda *_: None,
            verb_risks={"save": RiskClass.WRITE_DISK},
        )
    )
    session.set_approval_mode(ApprovalMode.ASK)
    result = _invoke(ops, session, "files")
    assert not result.ok and "'files save'" in result.error


def test_a_duplicate_can_be_undone_and_redone(session: StudioSession) -> None:
    """The ids are the same each time, so they must be free by then."""
    session.apply(DuplicateEntity("root"))
    for _ in range(2):
        session.undo()
        session.redo()
    world = session.world
    copy = world.get_entity("root_copy")
    assert copy is not None
    with_transform = {e.id for e in world.get_entities_with(Transform)}
    assert {"root_copy", "child_a_copy", "grandchild_copy"} <= with_transform
    world.flush_pending_removals()
    assert with_transform == {e.id for e in world.get_entities_with(Transform)}


@pytest.mark.parametrize("value", [True, False])
def test_a_bool_is_not_an_integer(value: bool) -> None:
    with pytest.raises(ValueError, match="integer"):
        decode(value, int)


def test_the_operations_that_run_or_write_say_so(ops: OperationRegistry) -> None:
    for name, arguments in NOT_REVIEWABLE:
        risk = ops.require(name).risk_for(arguments)
        assert risk in (RiskClass.RUN, RiskClass.WRITE_DISK), name
