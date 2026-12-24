"""The boitatá, a serpent of fire, crosses a field, and a toad is in it.

Every ember is a row of one `Table`, not an entity: ten thousand of them, of
four kinds that each move by their own rule, bounce off stones, hunt the
toad, burn it, and are cooled into fireflies by its croak. `EmberSystem` has
those rules, and no loop over the embers. A `TableView` has the scene draw
them among the sprites of the toad, the serpent and the stones, which are
entities.

One ember at a time is more than a row: the toad's tongue catches the nearest,
`promote` makes it an entity it swings about, and `adopt` throws it back.

Keys: WASD or the arrows to move, space for the tongue. Until a key is
pressed the toad walks by itself.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from examples.boitata.components import Ember, Kind, Toad
from examples.boitata.systems import (
    CROAK_RADIUS,
    GLOW_FRAMES,
    STONE_RADIUS,
    WORLD,
    EmberSystem,
    SerpentSystem,
    ToadSystem,
    TorchSet,
)
from pyguara.columnar import Table, TableView
from pyguara.common.components import Transform, render_position
from pyguara.common.types import Color, Rect, Vector2
from pyguara.ecs.entity import Entity
from pyguara.events.dispatcher import EventDispatcher
from pyguara.graphics.components.sprite import Sprite
from pyguara.graphics.protocols import IRenderer, UIRenderer
from pyguara.input import keys
from pyguara.input.events import OnActionEvent
from pyguara.input.types import ActionType, InputDevice
from pyguara.random.service import RandomService
from pyguara.resources.types import Texture
from pyguara.scene.base import Scene

ASSETS = Path(__file__).parent / "assets"
DEFAULT_EMBERS = 10_000
SEGMENTS = 26
STONES = 90

NIGHT = Color(12, 14, 26)
CROAK = Color(120, 190, 130)
TEXT = Color(236, 226, 200)

_GROUND, _BODY, _FIRE = 10, 20, 30
_MOVES = {
    "left": (keys.A, keys.LEFT),
    "right": (keys.D, keys.RIGHT),
    "up": (keys.W, keys.UP),
    "down": (keys.S, keys.DOWN),
}


class NightScene(Scene):
    """One toad, one serpent, and `embers` embers."""

    def __init__(
        self,
        event_dispatcher: EventDispatcher | None = None,
        *,
        embers: int = DEFAULT_EMBERS,
        autopilot: bool = True,
    ) -> None:
        """Name the scene. The night is made on entering.

        Args:
            event_dispatcher: The engine's event bus, or None to be given it.
            embers: How many embers the serpent keeps in the air.
            autopilot: Whether the toad walks by itself until a key is
                pressed.
        """
        super().__init__("NightScene", event_dispatcher)
        self.embers = Table(Ember)
        self._target = embers
        self._autopilot = autopilot
        self._held = dict.fromkeys(_MOVES, False)

    def on_enter(self) -> None:
        """Place the stones, the toad and the serpent, and light the embers."""
        assert self.camera is not None and self.container is not None
        self.camera.set_bounds(Rect(0, 0, int(WORLD.x), int(WORLD.y)))
        # NumPy's generator, started from the game's, so a run repeats.
        stream = self.container.get(RandomService).stream("boitata")
        rng = np.random.default_rng(stream.randint(0, 2**31 - 1))

        self.toad = self._body(WORLD / 2, "toad", interpolate=True)
        self.toad.add_component(Toad())
        serpent = [
            self._body(Vector2(0, 0), "scale" if index else "head", interpolate=True)
            for index in range(SEGMENTS)
        ]
        stones = np.round(
            rng.uniform((60, 60), (WORLD.x - 60, WORLD.y - 60), (STONES, 2))
        )
        for x, y in stones.tolist():
            self._body(Vector2(x, y), "stone", layer=_GROUND)

        view = TableView(
            self.embers,
            [self._image(f"spark_{n}") for n in range(len(Kind) * GLOW_FRAMES)],
            layer=_FIRE,
            additive=True,
        )
        self.entity_manager.create_entity("embers").add_component(view)

        self._walk = ToadSystem(self.toad, self._autopilot)
        torches = TorchSet(view, self.toad, self.entity_manager)
        serpents = SerpentSystem(serpent, self.embers, rng, self._target)
        rules = EmberSystem(self.embers, self.toad, stones, torches)
        # The night is under way when the scene opens.
        serpents.spit(self._target, life=(0.05, 1.0))
        flown = 12.0 * rng.uniform(0.0, 1.0, (self._target, 1))
        self.embers["position"] = (
            self.embers["position"] + self.embers["velocity"] * flown
        ) % tuple(WORLD)
        self.embers["previous_position"] = self.embers["position"]
        for order, system in enumerate((self._walk, torches, serpents, rules)):
            self.system_manager.register(system, priority=400 + order)

        self._bind_keys()
        self.event_dispatcher.subscribe(OnActionEvent, self._on_action)

    def on_exit(self) -> None:
        """Stop listening for the keys."""
        self.event_dispatcher.unsubscribe(OnActionEvent, self._on_action)

    def _image(self, name: str) -> Texture:
        return self.load(str(ASSETS / f"{name}.png"))

    def _body(
        self, at: Vector2, image: str, layer: int = _BODY, interpolate: bool = False
    ) -> Entity:
        entity = self.entity_manager.create_entity()
        entity.add_component(Transform(position=at, interpolate=interpolate))
        entity.add_component(Sprite(texture=self._image(image), layer=layer))
        return entity

    def _bind_keys(self) -> None:
        manager = self.input_manager
        for action, codes in _MOVES.items():
            manager.register_action(action, ActionType.HOLD)
            for code in codes:
                manager.bind_input(InputDevice.KEYBOARD, code, action)
        manager.register_action("tongue", ActionType.PRESS)
        manager.bind_input(InputDevice.KEYBOARD, keys.SPACE, "tongue")

    def _on_action(self, event: OnActionEvent) -> None:
        toad = self.toad.get_component(Toad)
        if event.action_name == "tongue":
            toad.wants_tongue = True
        elif event.action_name in self._held:
            self._held[event.action_name] = event.value > 0
            held = self._held
            toad.move = Vector2(
                float(held["right"]) - float(held["left"]),
                float(held["down"]) - float(held["up"]),
            )
        else:
            return
        self._walk.autopilot = False

    def update(self, dt: float) -> None:
        """Keep the camera on the toad, on whole pixels.

        Args:
            dt: Seconds since the last frame.
        """
        assert self.camera is not None
        at = render_position(self.toad.get_component(Transform), self.render_alpha)
        self.camera.position = Vector2(round(at.x), round(at.y))

    def render(self, world_renderer: IRenderer, ui_renderer: UIRenderer) -> None:
        """Draw the night, the croak's ring and the counts.

        Args:
            world_renderer: Draws the world.
            ui_renderer: Draws the counts.
        """
        assert self.camera is not None
        world_renderer.clear(NIGHT)
        super().render(world_renderer, ui_renderer)
        toad = self.toad.get_component(Toad)
        if toad.croaked < 0.3:
            place = self.toad.get_component(Transform)
            screen = self.camera.world_to_screen(
                render_position(place, self.render_alpha)
            )
            grown = math.sqrt(toad.croaked / 0.3)
            world_renderer.draw_circle(
                Vector2(round(screen.x), round(screen.y)),
                max(round(CROAK_RADIUS * grown), STONE_RADIUS),
                CROAK,
                width=2,
            )
        flies = int(np.count_nonzero(self.embers["kind"] == Kind.FIREFLY))
        ui_renderer.draw_text(
            f"embers {len(self.embers) - flies}   fireflies {flies}"
            f"   eaten {toad.eaten}   burns {toad.burns}",
            Vector2(12, 10),
            TEXT,
            18,
        )
