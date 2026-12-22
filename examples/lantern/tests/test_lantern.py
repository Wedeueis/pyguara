"""The crypt can be walked, its walls stop the keeper, and coins are taken."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from examples.lantern.scenes import ASSETS, SPEED, CryptScene
from pyguara.application.bootstrap import create_headless_application
from pyguara.common.components import Transform
from pyguara.common.types import Vector2
from pyguara.events.input import KeyDownEvent, KeyUpEvent
from pyguara.input import keys
from pyguara.scene.manager import SceneManager
from pyguara.tilemap import load_tmx

DT = 1 / 60


@pytest.fixture
def crypt() -> Iterator[CryptScene]:
    app = create_headless_application()
    scene = CryptScene()
    scenes = app.container.get(SceneManager)
    scenes.register(scene)
    scenes.switch_to(scene.name)
    yield scene
    app.shutdown()


def _hold(scene: CryptScene, key: int, ticks: int) -> Vector2:
    """Hold a key for some ticks and return where the keeper ends up."""
    scene.input_manager.process_event(KeyDownEvent(key_code=key))
    for _ in range(ticks):
        scene.scene_manager.fixed_update(DT)
    scene.input_manager.process_event(KeyUpEvent(key_code=key))
    return scene.keeper.get_component(Transform).position


def test_the_map_has_one_start_and_its_things() -> None:
    tilemap = load_tmx(ASSETS / "crypt.tmx")
    assert len(tilemap.objects("start")) == 1
    assert len(tilemap.objects("coin")) == 5
    assert tilemap.objects("torch")


def test_the_keeper_walks_and_a_wall_stops_them(crypt: CryptScene) -> None:
    start = crypt.keeper.get_component(Transform).position
    walked = _hold(crypt, keys.D, 30)
    assert walked.x - start.x == pytest.approx(SPEED / 2, abs=4)

    assert _hold(crypt, keys.UP, 120).y == pytest.approx(32 + 9, abs=1)


def test_walking_onto_a_coin_takes_it(crypt: CryptScene) -> None:
    coin = load_tmx(ASSETS / "crypt.tmx").objects("coin")[1]
    crypt.keeper.get_component(Transform).position = Vector2(coin.x - 40, coin.y)
    _hold(crypt, keys.RIGHT, 30)
    assert crypt.coins_left == 4
