"""Scenarios for `attach_studio`, run in a subprocess by `test_attach.py`.

A separate process because `attach_studio` opens a real application and
window -- on the wgpu backend, under SDL's dummy driver -- and a scenario's
pygame display and native frame should not outlive it into the suite.

Run as `python -m tests.studio._attach_scenarios <name>`. Each scenario
raises on failure and prints nothing on success, so the exit code is the
result and stderr is the explanation.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

# wgpu draws offscreen itself and copies the frame out, under the dummy driver.
BACKEND = "wgpu"
os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"
os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"

from pyguara.application.bootstrap import create_application  # noqa: E402
from pyguara.common.components import Transform  # noqa: E402
from pyguara.common.types import Vector2  # noqa: E402
from pyguara.config.types import RenderingBackend  # noqa: E402
from pyguara.studio.attach import StudioAttachment, attach_studio  # noqa: E402


def _project_root() -> Path:
    """Return a throwaway directory to attach Studio against.

    Not the repository. Studio keeps the panel arrangement in
    `<project_root>/.pyguara/`, and a test that wrote it into the checkout
    would be the surprise the editor's settings are deliberately opt-in to
    avoid. Nothing here reads the project's own files.

    Returns:
        A fresh temporary directory, cleaned up with the process.
    """
    return Path(tempfile.mkdtemp(prefix="pyguara-studio-scenario-"))


def _configure(config: object) -> None:
    """Select the scenario's backend with vsync off."""
    config.display.backend = RenderingBackend(BACKEND)  # type: ignore[attr-defined]
    config.display.vsync = False  # type: ignore[attr-defined]


def _application() -> object:
    """Build an application on the scenario's backend."""
    return create_application(configure=_configure)


def _scene(app: object) -> object:
    """Build a real demo scene."""
    from examples.guara_falcao.scenes import GameScene

    return GameScene(app._event_dispatcher)  # type: ignore[attr-defined]


def attaches() -> None:
    """It attaches, registers itself, and has no session before a scene."""
    app = _application()
    try:
        attachment = attach_studio(app.container, project_root=_project_root())
        assert attachment is not None, "attach_studio declined"
        assert isinstance(app.container.get(StudioAttachment), StudioAttachment)

        # `attach_studio` runs before `app.run()`, so there is genuinely no
        # world yet.
        assert attachment.session is None, "a session opened with no scene"
        assert [p.title for p in attachment.layer.panels] == [
            "Hierarchy",
            "Inspector",
        ], "Studio's panels installed before a session existed"
    finally:
        app.shutdown()


def session_follows_the_scene() -> None:
    """A session opens over the active scene, and the panels install."""
    app = _application()
    try:
        attachment = attach_studio(app.container, project_root=_project_root())
        assert attachment is not None
        scene = _scene(app)
        app.begin(scene)

        session = attachment.session
        assert session is not None, "no session after a scene became active"
        assert session.scene_name == scene.name
        assert session.world is scene.entity_manager, (
            "the session is bound to a different world than the scene's"
        )
        assert session.journal is attachment.journal, (
            "the journal must outlive a session, so the record is continuous "
            "across a scene switch"
        )

        # Stable while the scene is: rebuilding per access would throw away
        # the undo history.
        assert attachment.session is session

        titles = [p.title for p in attachment.layer.panels]
        for expected in (
            "Viewport",
            "History",
            "Journal",
            "Components",
            "Commands",
        ):
            assert expected in titles, f"{expected} panel was not installed"

        installed = len(attachment.layer.panels)
        assert attachment.session is session
        assert len(attachment.layer.panels) == installed, (
            "panels were installed more than once"
        )
    finally:
        app.shutdown()


def frames_and_operations() -> None:
    """Frames step, the viewport gets a texture, and operations apply."""
    app = _application()
    try:
        attachment = attach_studio(app.container, project_root=_project_root())
        assert attachment is not None
        app.begin(_scene(app))

        for _ in range(5):
            assert app.step() is True, "the frame loop stopped early"

        frame = attachment._frame_texture()
        assert frame is not None, "the viewport got no frame texture"
        texture_id, width, height = frame
        assert texture_id > 0 and width > 0 and height > 0

        # Idempotent: a viewport registers its framebuffer every frame, and
        # a fresh id each time would grow the table without bound.
        app.step()
        assert attachment._frame_texture() == frame

        session = attachment.session
        assert session is not None
        target = next(
            entity.id for entity in session.world.get_entities_with(Transform)
        )
        result = attachment.operations.invoke(
            session,
            "set_field",
            {
                "entity_id": target,
                "component": "Transform",
                "field": "rotation",
                "value": 0.5,
            },
        )
        assert result.ok, f"set_field failed: {result.error}"

        entity = session.world.get_entity(target)
        assert entity is not None
        assert entity.get_component(Transform).rotation == 0.5

        session.undo()
        assert entity.get_component(Transform).rotation == 0.0, (
            "undo did not restore the rotation"
        )
    finally:
        app.shutdown()


def panels_install_under_the_real_loop() -> None:
    """The panels appear without anyone asking for the session.

    The bug this exists for: every other scenario, and every test,
    reached for `attachment.session` by hand -- which is what installs
    the panels. Under `app.run()`, the only way a game actually starts,
    nothing does, so Studio attached, logged that it had, and drew the
    base editor's two panels for ever.

    This scenario therefore touches `.session` nowhere.
    """
    app = _application()
    try:
        attachment = attach_studio(app.container, project_root=_project_root())
        assert attachment is not None
        app.begin(_scene(app))

        # Exactly what `app.run()` does, and nothing else.
        for _ in range(10):
            app.step()

        titles = [panel.title for panel in attachment.layer.panels]
        for expected in (
            "Viewport",
            "Play",
            "History",
            "Journal",
            "Components",
            "Commands",
        ):
            assert expected in titles, (
                f"{expected} was never installed. Studio's panels install "
                f"when its session first resolves, and nothing resolves it "
                f"under the real frame loop unless a frame hook does. "
                f"Installed: {titles}"
            )
    finally:
        app.shutdown()


def the_config_panel_edits_the_real_configuration() -> None:
    """The Config panel draws under the real loop and edits the live config.

    The panel tests drive it with a stand-in attachment and a
    configuration built by hand. This is the one place that checks the
    session was handed the container's own `ConfigManager`: a session
    given none, or a different one, would pass every one of those and
    edit nothing a game reads.
    """
    from pyguara.config.manager import ConfigManager

    app = _application()
    try:
        attachment = attach_studio(app.container, project_root=_project_root())
        assert attachment is not None
        app.begin(_scene(app))
        app.step()

        panel = next(p for p in attachment.layer.panels if p.title == "Config")
        assert panel.visible is False, "the Config panel should open hidden"
        panel.visible = True
        for _ in range(5):
            app.step()

        session = attachment.session
        assert session is not None
        manager = app.container.get(ConfigManager)
        assert session.config_manager is manager, (
            "the session edits a configuration the engine does not read"
        )

        before = manager.config.audio.master_volume
        panel.write("audio", "master_volume", 0.25)
        assert manager.config.audio.master_volume == 0.25, (
            "an edit accepted by the panel did not reach the live config"
        )
        app.step()
        session.undo()
        assert manager.config.audio.master_volume == before
    finally:
        app.shutdown()


def the_resources_panel_browses_the_real_manager() -> None:
    """The Resources panel draws under the real loop over the engine's assets.

    The panel tests hand it a resource manager built for the purpose.
    This checks the session got the container's own, which is the one
    the running game loads through.
    """
    from pyguara.resources.manager import ResourceManager

    app = _application()
    try:
        attachment = attach_studio(app.container, project_root=_project_root())
        assert attachment is not None
        app.begin(_scene(app))
        app.step()

        panel = next(p for p in attachment.layer.panels if p.title == "Resources")
        assert panel.visible is False, "the Resources panel should open hidden"
        panel.visible = True
        for _ in range(5):
            app.step()

        session = attachment.session
        assert session is not None
        manager = app.container.get(ResourceManager)
        assert session.resource_manager is manager, (
            "the session browses a resource manager the game does not load from"
        )

        result = attachment.operations.invoke(
            session, "resources", {"operation": "list"}
        )
        assert result.ok, result.error
        cached = {path for path, _ in manager.iter_cached()}
        assert {entry["path"] for entry in result.result["loaded"]} == cached, (
            "the listing disagrees with what the game has loaded"
        )
    finally:
        app.shutdown()


def studio_owns_the_screen() -> None:
    """The game is drawn inside the viewport, not behind the panels.

    Three things together, and all three were wrong before: the final blit
    still copied the frame to the screen, so the game appeared twice;
    `UIRenderer.present()` composited the HUD onto the screen, so it landed
    over the panels; and the dockspace left its middle empty for a game
    that is now inside a panel.
    """
    from pyguara.graphics.pipeline.graph import RenderGraph
    from pyguara.graphics.protocols import UIRenderer

    app = _application()
    try:
        graph = app.container.get(RenderGraph)
        renderer = app.container.get(UIRenderer)  # type: ignore[type-abstract]
        original_present = renderer.present

        attachment = attach_studio(app.container, project_root=_project_root())
        assert attachment is not None
        app.begin(_scene(app))
        app.step()

        final_pass = graph.get_pass("final")
        assert final_pass is not None
        assert not final_pass.enabled, (
            "the final blit still runs, so the game is drawn full-screen "
            "behind the panels as well as inside the Viewport"
        )

        imgui_pass = graph.get_pass("imgui")
        assert imgui_pass is not None
        assert imgui_pass.after_ui, (
            "the editor runs mid-chain, so the game's HUD composites over its panels"
        )

        assert not attachment.layer.passthrough_centre, (
            "the dockspace still passes through to a game that is now inside a panel"
        )

        assert renderer.present is not original_present, (
            "the game's UI still composites to the screen rather than into "
            "the buffer the Viewport shows"
        )

        # And it all goes back, so a game can detach Studio.
        attachment.release_screen()
        assert final_pass.enabled
        assert attachment.layer.passthrough_centre
        # Compared by equality, not identity: a bound method is a fresh
        # object on every attribute access, so `is` never holds even when
        # the renderer has been restored exactly.
        assert renderer.present == original_present
        assert "present" not in vars(renderer), (
            "an instance attribute was left behind rather than removed"
        )
    finally:
        app.shutdown()


def the_layout_follows_the_window() -> None:
    """Resizing resizes the framebuffers the viewport reads.

    Maximising used to leave the editor drawing into the old window's
    bounds, with the rest of the screen black, because nothing told the
    render graph the window had changed.
    """
    app = _application()
    try:
        attachment = attach_studio(app.container, project_root=_project_root())
        assert attachment is not None
        app.begin(_scene(app))
        for _ in range(3):
            app.step()

        frame = attachment._frame_texture()
        assert frame is not None
        _, width, height = frame

        # The window keeps its shape, so with `keep_aspect` the game
        # renders at the configured resolution and is scaled up: what has
        # to follow the window is the graph's idea of how big the window
        # is, which is what the editor's own chrome is laid out against.
        app._resize_render_output(width * 2, height * 2)
        for _ in range(3):
            app.step()

        graph = app._render_graph
        assert graph.window_size == (width * 2, height * 2), (
            f"the graph still thinks the window is {graph.window_size} "
            f"after a resize to {(width * 2, height * 2)}"
        )
        assert graph.screen_rect == (0, 0, width * 2, height * 2), (
            "a window of the configured shape must get no bars"
        )

        # And with it off, the framebuffer itself follows the window --
        # the original symptom, where it stayed put for the life of the
        # process and the editor drew into a corner of the screen.
        app._config_manager.config.display.keep_aspect = False
        app._resize_render_output(width * 2, height * 2)
        for _ in range(3):
            app.step()

        resized = attachment._frame_texture()
        assert resized is not None
        assert resized[1] == width * 2, (
            f"the framebuffer stayed {resized[1]} wide after a resize to {width * 2}"
        )
        assert resized[2] == height * 2
    finally:
        app.shutdown()


def the_menus_are_studios_own() -> None:
    """Studio replaces the editor's lone panel menu with its full bar.

    And every menu's items draw. A menu is easy to get wrong in a way no
    smoke test catches, because the items only run while the popup is
    open -- so each one is opened here and a frame built with it open.
    """
    from imgui_bundle import imgui

    app = _application()
    try:
        attachment = attach_studio(app.container, project_root=_project_root())
        assert attachment is not None
        app.begin(_scene(app))
        for _ in range(5):
            app.step()

        layer = attachment.layer
        titles = [title for title, _ in layer.menus]
        assert titles == [
            "Scene",
            "Edit",
            "Entity",
            "View",
            "Run",
            "Agent",
            "Help",
        ], titles

        # Draw each menu's items for real. `begin_menu` needs a menu bar
        # to sit in, so one is opened on a window of its own -- the same
        # context ImGui's main menu bar gives them.
        imgui.set_current_context(layer._context)
        for title, draw_items in layer.menus:
            layer.build_frame(1280, 720, dt=1 / 60)
            imgui.new_frame()
            imgui.begin("##menutest", None, imgui.WindowFlags_.menu_bar.value)
            if imgui.begin_menu_bar():
                if imgui.begin_menu(title, True):
                    draw_items()
                    imgui.end_menu()
                imgui.end_menu_bar()
            imgui.end()
            imgui.render()
    finally:
        app.shutdown()


def imgui_clear_colour(graph: object) -> tuple[int, int, int]:
    """The colour the editor's pass clears the screen to, in 0-255."""
    colour = graph.get_pass("imgui")._clear_colour  # type: ignore[attr-defined]
    if colour is None:
        return (0, 0, 0)
    return tuple(round(channel * 255) for channel in colour)  # type: ignore[return-value]


def the_editor_gets_the_whole_window() -> None:
    """The editor is not letterboxed with the game.

    `ctx.screen.viewport` is where the *game's* frame goes: with
    `keep_aspect` the graph narrows it, and the editor's pass used to
    inherit it -- every panel squeezed into the letterbox while ImGui laid
    them out for the whole window. On the 2000x876 window this was
    reported from that is a horizontal scale of 0.73, and an ultrawide
    display makes it worse.
    """
    app = _application()
    try:
        attachment = attach_studio(app.container, project_root=_project_root())
        assert attachment is not None
        app.begin(_scene(app))
        for _ in range(5):
            app.step()

        display = app._config_manager.config.display
        display.keep_aspect = True
        # Deliberately not the configured shape, so there are bars.
        window = (display.screen_width + 700, display.screen_height)
        app._resize_render_output(*window)

        graph = app._render_graph
        assert graph.screen_rect[2:] != window, "nothing was letterboxed"

        # No viewport is left narrowed on wgpu -- each ImGui command
        # clips itself -- so check the outcome: the editor's panels
        # reach into the letterbox bars, where the game never draws.
        for _ in range(3):
            app.step()
        # The frame `step()` already rendered and presented: rendering
        # another here would show only the clear colour.
        gpu = graph.device.frame.gpu
        import numpy as np

        pixels = np.frombuffer(gpu.read_pixels(), dtype=np.uint8)
        image = pixels.reshape(window[1], window[0], 4)[..., :3].astype(int)
        x, _, width, _ = graph.screen_rect
        bars = np.concatenate([image[:, :x], image[:, x + width :]], axis=1)
        # Panels, text and borders: anything that is not the colour the
        # screen was cleared to. A bare clear passes no brightness test.
        clear = np.array(imgui_clear_colour(graph), dtype=int)
        drawn = int((np.abs(bars - clear).max(axis=2) > 6).sum())
        assert drawn > bars.shape[0] * bars.shape[1] // 50, (
            f"only {drawn} pixels of the letterbox bars differ from the "
            f"clear colour: the editor is squeezed into the game's frame "
            f"{graph.screen_rect}"
        )

    finally:
        app.shutdown()


def the_edit_lifecycle_works() -> None:
    """Create, edit, undo and destroy, end to end, against a real demo.

    Reported as "the controls over an entity's components do not seem to
    have any effect". Driving the whole loop and *measuring* it is the
    only way to tell apart the three things that look identical from the
    outside: an edit that is refused, an edit that lands on a component
    nothing draws, and an edit the running game overwrites on its next
    tick.

    The game is paused throughout. Unpaused, the frame changes every tick
    on its own and a pixel comparison says nothing about the edit.
    """
    from pyguara.common.components import Transform
    from pyguara.graphics.pipeline.graph import RenderGraph
    from pyguara.studio.agent.journal import Actor
    from pyguara.studio.session import ApprovalMode

    app = _application()
    try:
        attachment = attach_studio(app.container, project_root=_project_root())
        assert attachment is not None
        app.begin(_scene(app))
        for _ in range(8):
            app.step()

        app.paused = True
        for _ in range(3):
            app.step()

        session = attachment.session
        assert session is not None
        world = session.world
        ops = attachment.operations
        graph = app.container.get(RenderGraph)

        def call(name: str, **arguments: object) -> object:
            return ops.invoke(session, name, dict(arguments), actor=Actor.HUMAN)

        def frame() -> bytes:
            fbo = graph.fbo_manager.get("world")
            assert fbo is not None, "no world framebuffer to compare"
            return bytes(fbo.read_rgba())

        def settle(count: int = 4) -> None:
            for _ in range(count):
                app.step()

        # --- create -------------------------------------------------
        result = call("create_entity", entity_id="probe")
        assert result.ok, result.error
        settle()
        assert world.get_entity("probe") is not None

        result = call(
            "add_component",
            entity_id="probe",
            component="Transform",
            fields={"position": {"x": 300, "y": 300}},
        )
        assert result.ok, result.error
        assert world.get_entity("probe").get_component(Transform) is not None

        # --- a component that cannot be built blind -----------------
        result = call("add_component", entity_id="probe", component="Sprite")
        assert not result.ok, "a Sprite was built with no texture"
        assert "texture" in str(result.error), (
            f"the refusal has to name the field that is missing, not just "
            f"that one is: {result.error}"
        )

        # --- an edit the game does not drive ------------------------
        subject = _drawn_entity(world)
        transform = world.get_entity(subject).get_component(Transform)
        origin = transform.position.x
        before = frame()
        result = call(
            "set_field",
            entity_id=subject,
            component="Transform",
            field="position",
            value={"x": origin + 220, "y": transform.position.y},
        )
        assert result.ok, result.error
        settle()
        moved = world.get_entity(subject).get_component(Transform).position.x
        assert abs(moved - (origin + 220)) < 1.0, (
            f"the component did not take the edit: {moved} != {origin + 220}"
        )
        assert frame() != before, (
            f"'{subject}' moved in the world and the frame did not change. "
            f"Either the edit did not reach the renderer, or this demo does "
            f"not draw that entity from its Transform."
        )

        # --- the Inspector is an operation too ----------------------
        inspector = next(
            panel for panel in attachment.layer.panels if panel.title == "Inspector"
        )
        undoable = len(session.stack.undo_labels)
        recorded = len(session.journal.entries)
        inspector.write(
            world, subject, transform, "position", Vector2(origin, transform.position.y)
        )
        assert len(session.stack.undo_labels) == undoable + 1, (
            "an Inspector edit did not reach the history -- it is writing "
            "onto the component directly, which is a second way to change "
            "the world"
        )
        assert len(session.journal.entries) > recorded

        # --- plan mode changes nothing ------------------------------
        session.set_approval_mode(ApprovalMode.PLAN)
        planned = world.get_entity(subject).get_component(Transform).position.x
        inspector.write(
            world, subject, transform, "position", Vector2(planned + 500, 0)
        )
        assert (
            world.get_entity(subject).get_component(Transform).position.x == planned
        ), "plan mode applied the edit"
        session.set_approval_mode(ApprovalMode.AUTO)

        # --- a refusal reaches the screen ---------------------------
        attachment.layer.toasts.clear()
        inspector.write(world, subject, transform, "no_such_field", 1)
        assert attachment.layer.toasts.toasts, (
            "a refused edit said nothing on screen, which is exactly what "
            "a control that does not work looks like"
        )

        # --- undo and destroy ---------------------------------------
        assert call("history", operation="undo").ok
        assert call("destroy_entity", entity_id="probe").ok
        settle()
        assert world.get_entity("probe") is None
    finally:
        app.shutdown()


def _drawn_entity(world: object) -> str:
    """Return an entity this demo draws from its own Transform.

    Not every entity is: a demo that draws its level from its own data
    renders the same picture whatever the entity's Transform says, and
    asserting on the frame for one of those would fail for a reason that
    has nothing to do with the editor.

    Args:
        world: The entity manager.

    Returns:
        The entity id.
    """
    from pyguara.common.components import Transform

    for candidate in ("player", "tile_0_0"):
        entity = world.get_entity(candidate)  # type: ignore[attr-defined]
        if entity is not None and entity.has_component(Transform):
            return candidate
    raise AssertionError("this demo draws nothing from a Transform")


def editing_and_playing_are_separate() -> None:
    """Edit, play, stop -- the lifecycle every editor has.

    The scene being edited and the game being run are not the same thing
    at the same time: Play snapshots the world, an edit made while playing
    is refused, and Stop restores the snapshot.
    """
    from pyguara.studio.agent.journal import Actor
    from pyguara.studio.session import EditorMode

    app = _application()
    try:
        attachment = attach_studio(app.container, project_root=_project_root())
        assert attachment is not None
        app.begin(_scene(app))
        for _ in range(6):
            app.step()

        session = attachment.session
        assert session is not None
        world = session.world
        play = next(panel for panel in attachment.layer.panels if panel.title == "Play")

        def call(name: str, **arguments: object) -> object:
            return attachment.operations.invoke(
                session, name, dict(arguments), actor=Actor.HUMAN
            )

        def x_of(entity_id: str) -> float:
            return float(
                world.get_entity(entity_id).get_component(Transform).position.x
            )

        subject = _drawn_entity(world)

        # --- attaches in edit mode -----------------------------------
        assert session.mode is EditorMode.EDIT, (
            "Studio attached to a running game: everything it drives "
            "overwrites an edit before it can be seen"
        )
        assert app.paused is True
        assert play.playing is False

        # --- and edit mode edits -------------------------------------
        result = call(
            "set_field",
            entity_id=subject,
            component="Transform",
            field="position",
            value={"x": 777, "y": 16},
        )
        assert result.ok, result.error
        assert abs(x_of(subject) - 777) < 1.0

        # --- play runs ------------------------------------------------
        play.play()
        for _ in range(6):
            app.step()
        assert session.mode is EditorMode.PLAY
        assert app.paused is False
        assert play.playing is True

        # --- and refuses edits ----------------------------------------
        result = call(
            "set_field",
            entity_id=subject,
            component="Transform",
            field="position",
            value={"x": 1, "y": 16},
        )
        assert not result.ok, "a playing game accepted an edit"
        assert "Stop" in str(result.error), (
            f"the refusal has to say how to get back to editing: {result.error}"
        )

        # --- the game changes the world -------------------------------
        transform = world.get_entity(subject).get_component(Transform)
        transform.position = Vector2(5000, transform.position.y)
        for _ in range(20):
            app.step()
        assert x_of(subject) > 4000

        # --- and stop puts it back ------------------------------------
        play.stop()
        for _ in range(4):
            app.step()
        assert session.mode is EditorMode.EDIT
        assert app.paused is True
        assert abs(x_of(subject) - 777) < 1.0, (
            f"Stop left the scene at {x_of(subject)} rather than restoring "
            f"the 777 it was edited to: the snapshot is not being put back"
        )

        # --- editable again -------------------------------------------
        result = call(
            "set_field",
            entity_id=subject,
            component="Transform",
            field="position",
            value={"x": 888, "y": 16},
        )
        assert result.ok, result.error
        assert abs(x_of(subject) - 888) < 1.0
    finally:
        app.shutdown()


def the_editor_follows_a_scene_switch() -> None:
    """The mode, the approval mode, the panels and Stop all follow a switch."""
    from pyguara.scene.base import Scene
    from pyguara.scene.manager import SceneManager
    from pyguara.studio.agent.journal import Actor
    from pyguara.studio.commands.entity import SetEnabled
    from pyguara.studio.session import ApprovalMode, EditorMode

    class Room(Scene):
        def on_enter(self) -> None:
            entity = self.entity_manager.create_entity(f"{self.name}_thing")
            entity.add_component(Transform(position=Vector2(1, 2)))

    app = _application()
    try:
        attachment = attach_studio(app.container, project_root=_project_root())
        assert attachment is not None
        scenes = app.container.get(SceneManager)
        scenes.register(Room("cave", app._event_dispatcher))
        app.begin(Room("town", app._event_dispatcher))
        for _ in range(4):
            app.step()

        panels = {panel.title: panel for panel in attachment.layer.panels}
        play = panels["Play"]
        town = attachment.session
        assert town is not None and app.paused is True

        # An edit that is not in the scene's own code, so only a copy has it.
        thing = town.world.get_entity("town_thing").get_component(Transform)
        thing.position = Vector2(777, 16)
        town.set_approval_mode(ApprovalMode.ASK)

        # Step from edit mode plays first, and pauses again after the frame.
        play.request_step()
        for _ in range(4):
            app.step()
        assert play.playing and app.paused is True
        play.toggle_pause()

        scenes.switch_to("cave")
        for _ in range(4):
            app.step()
        cave = attachment.session
        assert cave is not None and cave.scene_name == "cave"
        assert cave.mode is EditorMode.PLAY, "the switched-to scene was editable"
        assert cave.approval_mode is ApprovalMode.ASK, "the approval mode was lost"

        play.stop()
        for _ in range(4):
            app.step()
        back = attachment.session
        assert back is not None and back.scene_name == "town"
        assert back.mode is EditorMode.EDIT
        thing = back.world.get_entity("town_thing").get_component(Transform)
        assert thing.position == Vector2(777, 16), "Stop lost the authored scene"

        queued = back.apply(SetEnabled("town_thing", False), actor=Actor.AGENT)
        panels["Journal"]._approve(queued.pending_id)
        assert back.world.is_entity_enabled("town_thing") is False
        panels["History"]._undo_to(0)
        assert back.world.is_entity_enabled("town_thing") is True
    finally:
        app.shutdown()


SCENARIOS = {
    "attaches": attaches,
    "session_follows_the_scene": session_follows_the_scene,
    "frames_and_operations": frames_and_operations,
    "panels_install_under_the_real_loop": (panels_install_under_the_real_loop),
    "the_config_panel_edits_the_real_configuration": (
        the_config_panel_edits_the_real_configuration
    ),
    "the_resources_panel_browses_the_real_manager": (
        the_resources_panel_browses_the_real_manager
    ),
    "studio_owns_the_screen": studio_owns_the_screen,
    "the_layout_follows_the_window": the_layout_follows_the_window,
    "the_menus_are_studios_own": the_menus_are_studios_own,
    "the_editor_gets_the_whole_window": the_editor_gets_the_whole_window,
    "the_edit_lifecycle_works": the_edit_lifecycle_works,
    "editing_and_playing_are_separate": editing_and_playing_are_separate,
    "the_editor_follows_a_scene_switch": the_editor_follows_a_scene_switch,
}


def main(argv: list[str]) -> int:
    """Run one scenario by name.

    Args:
        argv: Command-line arguments; the first is the scenario name.

    Returns:
        0 on success, 2 for an unknown name. An assertion failure
        propagates, so pytest sees the traceback on stderr.
    """
    if len(argv) != 1 or argv[0] not in SCENARIOS:
        print(f"usage: {sys.argv[0]} <{'|'.join(SCENARIOS)}>", file=sys.stderr)
        return 2
    SCENARIOS[argv[0]]()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
