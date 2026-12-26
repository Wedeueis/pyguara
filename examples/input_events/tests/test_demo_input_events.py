"""The input tutorial, driven by the actions its keys are bound to."""

from __future__ import annotations

import pytest

from examples.input_events.components import Transform
from examples.input_events.scenes import InputScene
from pyguara.application.bootstrap import create_headless_application
from pyguara.events.dispatcher import EventDispatcher
from pyguara.input.events import OnActionEvent
from pyguara.scene.manager import SceneManager


@pytest.mark.integration
def test_a_held_direction_moves_and_a_dash_jumps():
    app = create_headless_application()
    dispatcher = app.container.get(EventDispatcher)
    scene = InputScene(dispatcher)
    app.begin(scene)
    manager = app.container.get(SceneManager)
    hero = scene.entity_manager.get_entity("hero").get_component(Transform)

    dispatcher.dispatch(OnActionEvent("move_left", "gameplay", value=1.0))
    for _ in range(30):
        manager.fixed_update(1 / 60)
    assert hero.position.x == pytest.approx(400 - 220 / 2)

    dispatcher.dispatch(OnActionEvent("dash", "gameplay", value=1.0))
    assert hero.position.x == pytest.approx(400 - 220 / 2 - 80)

    dispatcher.dispatch(OnActionEvent("move_left", "gameplay", value=0.0))
    for _ in range(30):
        manager.fixed_update(1 / 60)
    assert hero.position.x == pytest.approx(400 - 220 / 2 - 80)
    app.shutdown()
