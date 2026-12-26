"""The square of the ECS tutorial, for longer than it takes to cross the screen."""

from __future__ import annotations

import pytest

from examples.ecs_mental_model.components import Transform
from examples.ecs_mental_model.scenes import ECSScene
from pyguara.application.bootstrap import create_headless_application
from pyguara.events.dispatcher import EventDispatcher
from pyguara.scene.manager import SceneManager


@pytest.mark.integration
def test_the_square_goes_round_the_screen():
    app = create_headless_application()
    scene = ECSScene(app.container.get(EventDispatcher))
    app.begin(scene)
    manager = app.container.get(SceneManager)
    hero = scene.entity_manager.get_entity("hero")

    places = []
    for _ in range(900):
        manager.fixed_update(1 / 60)
        places.append(hero.get_component(Transform).position)
    app.shutdown()

    assert all(0 <= place.x < 800 and 0 <= place.y < 600 for place in places)
    assert any(b.x < a.x for a, b in zip(places, places[1:], strict=False))
    assert any(b.y < a.y for a, b in zip(places, places[1:], strict=False))
