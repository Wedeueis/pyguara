"""What a scene loads is freed when it exits, unless it is still wanted."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from pyguara.application.bootstrap import create_headless_application
from pyguara.resources.manager import ResourceManager
from pyguara.scene.base import Scene, SceneNotReadyError
from pyguara.scene.manager import SceneManager
from pyguara.scene.transitions import FadeTransition, TransitionConfig


class _Loads(Scene):
    def __init__(self, name: str, *paths: str) -> None:
        super().__init__(name)
        self.paths = paths
        self.found: list[object] = []

    def on_enter(self) -> None:
        self.found = [self.load(path) for path in self.paths]


class _Setup:
    def __init__(self, folder: Path) -> None:
        self.app = create_headless_application()
        self.scenes = self.app.container.get(SceneManager)
        self.resources = self.app.container.get(ResourceManager)
        self.paths = {}
        for name in ("cave", "both", "town"):
            path = folder / f"{name}.png"
            Image.fromarray(np.zeros((2, 2, 4), np.uint8)).save(path)
            self.paths[name] = str(path)
        cave = _Loads("cave", self.paths["cave"], self.paths["both"])
        town = _Loads("town", self.paths["town"], self.paths["both"])
        self.cave, self.town = cave, town
        for scene in (cave, town):
            self.scenes.register(scene)

    def cached(self) -> set[str]:
        held = {path for path, _ in self.resources.iter_cached()}
        return {name for name, path in self.paths.items() if path in held}


@pytest.fixture
def setup(tmp_path: Path) -> Iterator[_Setup]:
    made = _Setup(tmp_path)
    yield made
    made.app.shutdown()


def test_the_next_scene_keeps_what_both_load(setup: _Setup) -> None:
    setup.scenes.switch_to("cave")
    shared = setup.cave.found[1]
    setup.scenes.switch_to("town")
    setup.scenes.update(1 / 60)

    assert setup.cached() == {"both", "town"}
    assert setup.town.found[1] is shared


def test_loading_twice_holds_it_once(setup: _Setup) -> None:
    setup.scenes.switch_to("cave")
    setup.cave.load(setup.paths["cave"])
    setup.scenes.switch_to("town")
    setup.scenes.update(1 / 60)

    assert "cave" not in setup.cached()


def test_a_scene_under_another_keeps_its_own(setup: _Setup) -> None:
    setup.scenes.switch_to("cave")
    setup.scenes.push_scene("town")
    setup.scenes.update(1 / 60)
    assert setup.cached() == {"cave", "both", "town"}

    setup.scenes.pop_scene()
    setup.scenes.update(1 / 60)
    assert setup.cached() == {"cave", "both"}


def test_nothing_goes_while_a_transition_draws_it(setup: _Setup) -> None:
    setup.scenes.switch_to("cave")
    setup.scenes.switch_to("town", FadeTransition(TransitionConfig(duration=0.5)))
    setup.scenes.update(1 / 60)
    assert "cave" in setup.cached()
    for _ in range(200):
        setup.scenes.update(1 / 30)
    assert setup.cached() == {"both", "town"}


def test_what_an_asset_loaded_goes_with_it(setup: _Setup) -> None:
    """A thing built from a picture takes the picture along, unless held."""
    from pyguara.resources.types import Texture

    resources = setup.resources
    picture = setup.paths["cave"]
    resources.build("sheet", Texture, lambda: resources.load(picture, Texture))
    assert resources.dependencies_of("sheet") == [picture]
    resources.acquire("sheet")
    resources.unload_with_dependencies(["sheet", "never loaded"])

    assert setup.cached() == set()


def test_asking_too_early_says_when_to(setup: _Setup) -> None:
    with pytest.raises(SceneNotReadyError, match="on_enter"):
        Scene("early").load("x.png")
