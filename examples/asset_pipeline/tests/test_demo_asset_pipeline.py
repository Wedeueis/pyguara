"""The hero of the asset tutorial, for longer than it takes to cross the screen."""

from __future__ import annotations

from pathlib import Path

import pytest

from examples.asset_pipeline import scenes
from pyguara.application.bootstrap import create_headless_application
from pyguara.common.components import Transform
from pyguara.events.dispatcher import EventDispatcher
from pyguara.graphics.components.sprite import Sprite
from pyguara.resources.manager import ResourceManager
from pyguara.scene.manager import SceneManager


@pytest.mark.integration
def test_the_hero_goes_round_the_screen():
    app = create_headless_application()
    assets = Path(scenes.__file__).parent / "assets"
    app.container.get(ResourceManager).index_directory(str(assets))
    scene = scenes.AssetScene(app.container.get(EventDispatcher))
    app.begin(scene)
    manager = app.container.get(SceneManager)
    hero = scene.entity_manager.get_entity("hero")
    assert hero.get_component(Sprite).texture.width == 32

    places = []
    for _ in range(900):
        manager.fixed_update(1 / 60)
        places.append(hero.get_component(Transform).position)
    app.shutdown()

    assert all(0 <= place.x <= 800 and 0 <= place.y <= 600 for place in places)
    assert any(b.x < a.x for a, b in zip(places, places[1:], strict=False))
