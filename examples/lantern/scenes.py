"""A crypt to walk through by lantern light, picking up coins.

A whole small game on what the engine sets up by itself. The scene asks for
physics and lighting, loads a map drawn in Tiled, and adds components:

* `TilemapView` draws the map, `TileCollision` makes its walls solid, and
  `LightOccluder` makes those walls cast shadows.
* The keeper is a `Transform`, a `Collider` and a `Sprite`, moved by a
  `CharacterMover`, and carries a `LightSource`.
* A coin is a `TriggerVolume`, which says when something with the right tag
  walks into it.
"""

from __future__ import annotations

from pathlib import Path

from pyguara.common.components import Transform
from pyguara.common.types import Color, Vector2
from pyguara.ecs.entity import Entity
from pyguara.events.dispatcher import EventDispatcher
from pyguara.graphics.components.sprite import Sprite
from pyguara.graphics.lighting import AmbientLight, LightOccluder, LightSource
from pyguara.graphics.protocols import IRenderer, UIRenderer
from pyguara.input import keys
from pyguara.input.types import ActionType, InputDevice
from pyguara.kits.topdown_movement.body import TopDownBody
from pyguara.kits.topdown_movement.system import step_body
from pyguara.physics.character_mover import CharacterMover
from pyguara.physics.components import Collider
from pyguara.physics.events import OnVolumeEnter
from pyguara.physics.trigger_volume import EntityTags, TriggerVolume
from pyguara.physics.types import ShapeType
from pyguara.resources.manager import ResourceManager
from pyguara.resources.types import Texture
from pyguara.scene.base import Scene
from pyguara.tilemap import TileCollision, Tilemap, TilemapView
from pyguara.ui import Label

ASSETS = Path(__file__).parent / "assets"

SPEED = 150.0
MOVES = {
    "left": (keys.A, keys.LEFT),
    "right": (keys.D, keys.RIGHT),
    "up": (keys.W, keys.UP),
    "down": (keys.S, keys.DOWN),
}

MOONLIGHT = AmbientLight(color=Color(110, 130, 210), intensity=0.16)
LANTERN = Color(255, 210, 150)
FLAME = Color(255, 140, 70)


class CryptScene(Scene):
    """The crypt, its keeper and its coins."""

    def __init__(self, event_dispatcher: EventDispatcher | None = None) -> None:
        """Name the scene. What is in it comes from the map, on entering.

        Args:
            event_dispatcher: The engine's dispatcher. `pyguara.run` gives the
                scene one by itself.
        """
        super().__init__("crypt", event_dispatcher)
        self.coins_left = 0

    def on_enter(self) -> None:
        """Build the crypt from its map."""
        assert self.container is not None
        self.use_physics(gravity=Vector2(0, 0))
        self.use_lighting(MOONLIGHT)
        self._mover = CharacterMover(self.physics_engine)
        self._resources = self.container.get(ResourceManager)
        self._bind_keys()

        tilemap = self._resources.load(str(ASSETS / "crypt.tmx"), Tilemap)
        crypt = self.entity_manager.create_entity("crypt")
        crypt.add_component(TilemapView(tilemap))
        crypt.add_component(TileCollision())
        crypt.add_component(LightOccluder(reach=20))

        assert self.camera is not None
        self.camera.set_bounds(tilemap.bounds)
        for start in tilemap.objects("start"):
            self.keeper = self._add_keeper(Vector2(start.x, start.y))
        self.camera.follow(self.keeper.get_component(Transform))
        for torch in tilemap.objects("torch"):
            self._add_torch(f"torch-{torch.id}", Vector2(torch.x, torch.y))
        for coin in tilemap.objects("coin"):
            self._add_coin(f"coin-{coin.id}", Vector2(coin.x, coin.y))

        self._tally = Label("", Vector2(16, 12), font_size=20)
        self.ui_manager.add_element(self._tally)
        self._count_coins()
        self.event_dispatcher.subscribe(OnVolumeEnter, self._take_coin)

    def on_exit(self) -> None:
        """Stop listening."""
        self.event_dispatcher.unsubscribe(OnVolumeEnter, self._take_coin)

    def _bind_keys(self) -> None:
        for action, codes in MOVES.items():
            self.input_manager.register_action(action, ActionType.HOLD)
            for code in codes:
                self.input_manager.bind_input(InputDevice.KEYBOARD, code, action)

    def _thing(
        self, name: str, picture: str, position: Vector2, z_index: int
    ) -> Entity:
        """Create an entity that shows a picture."""
        texture = self._resources.load(
            str(ASSETS / f"{picture}.png"),
            Texture,  # type: ignore[type-abstract]
        )
        entity = self.entity_manager.create_entity(name)
        entity.add_component(Transform(position=position))
        entity.add_component(Sprite(texture=texture, z_index=z_index))
        return entity

    def _add_keeper(self, position: Vector2) -> Entity:
        keeper = self._thing("keeper", "keeper", position, z_index=3)
        keeper.add_component(Collider(dimensions=[18, 18]))
        keeper.add_component(TopDownBody(moved_elsewhere=True))
        keeper.add_component(EntityTags(tags={"keeper"}))
        keeper.add_component(
            LightSource(color=LANTERN, radius=280, falloff=1.4, shadow_softness=10)
        )
        return keeper

    def _add_torch(self, name: str, position: Vector2) -> None:
        torch = self._thing(name, "torch", position, z_index=2)
        torch.add_component(
            LightSource(
                color=FLAME,
                radius=170,
                shadow_softness=8,
                flicker_enabled=True,
                flicker_intensity=0.12,
                flicker_speed=6,
            )
        )

    def _add_coin(self, name: str, position: Vector2) -> None:
        coin = self._thing(name, "coin", position, z_index=1)
        coin.add_component(
            Collider(shape_type=ShapeType.CIRCLE, dimensions=[8], is_sensor=True)
        )
        coin.add_component(TriggerVolume(tags={"keeper"}))
        self.coins_left += 1

    def _take_coin(self, event: OnVolumeEnter) -> None:
        self.entity_manager.remove_entity(event.volume_entity)
        self.coins_left -= 1
        self._count_coins()

    def _count_coins(self) -> None:
        left = self.coins_left
        self._tally.set_text(f"Coins left: {left}" if left else "Every coin found")

    def fixed_update(self, fixed_dt: float) -> None:
        """Walk the keeper the way the keys point."""
        body = self.keeper.get_component(TopDownBody)
        body.velocity = SPEED * self.input_manager.get_vector(*MOVES)
        step_body(
            self._mover,
            self.keeper.id,
            body,
            self.keeper.get_component(Transform),
            self.keeper.get_component(Collider),
            fixed_dt,
        )

    def render(self, world_renderer: IRenderer, ui_renderer: UIRenderer) -> None:
        """Clear to black, then draw the scene."""
        world_renderer.clear(Color(0, 0, 0))
        super().render(world_renderer, ui_renderer)
