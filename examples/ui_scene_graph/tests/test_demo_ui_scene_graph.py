"""The menu tutorial, clicked through as a player would."""

from __future__ import annotations

import pytest

from examples.ui_scene_graph.scenes import MenuScene
from pyguara.application.bootstrap import create_headless_application
from pyguara.events.dispatcher import EventDispatcher
from pyguara.graphics.protocols import UIRenderer
from pyguara.graphics.window import Window
from pyguara.input.events import OnMouseEvent
from pyguara.scene.manager import SceneManager
from pyguara.ui.manager import UIManager

START = (350, 220)
QUIT = (350, 270)
BACK = (60, 40)


@pytest.fixture
def app():
    app = create_headless_application()
    app.begin(MenuScene(app.container.get(EventDispatcher)))
    yield app
    app.shutdown()


def click(app, position: tuple[int, int]) -> None:
    """Draw the widgets, which places them, and click on one."""
    app.container.get(UIManager).render(app.container.get(UIRenderer))
    dispatcher = app.container.get(EventDispatcher)
    dispatcher.dispatch(OnMouseEvent(position, is_motion=True))
    dispatcher.dispatch(OnMouseEvent(position, button=1, is_down=True))
    dispatcher.dispatch(OnMouseEvent(position, button=1, is_down=False))


@pytest.mark.integration
def test_the_buttons_go_to_the_game_and_back_every_time(app):
    manager = app.container.get(SceneManager)
    for _ in range(2):
        click(app, START)
        assert manager.current_scene.name == "GameScene"
        click(app, BACK)
        assert manager.current_scene.name == "MenuScene"


@pytest.mark.integration
def test_quit_closes_the_window(app):
    click(app, QUIT)
    assert not app.container.get(Window).is_open
