"""Module 5: bodies that fall, land, lean and roll.

`use_physics()` gives the scene its own world and steps it after the scene's
own systems. From there a body is three components on an entity:

* `Transform`: where it is, in world pixels, and how far it is turned, in
  radians, clockwise on screen.
* `RigidBody` and `Collider`: that it is simulated, and its shape around that
  position.
* `Sprite`: what it looks like, centred on the same position and turned with
  it, so the picture is where the collision is.

Nothing here draws. `Scene.render` draws every sprite, between the last two
physics steps, so motion is smooth at any refresh rate.
"""

import math
from pathlib import Path

from pyguara.common.components import Transform
from pyguara.common.types import Color, Vector2
from pyguara.ecs.entity import Entity
from pyguara.events.dispatcher import EventDispatcher
from pyguara.graphics.components.sprite import Sprite
from pyguara.graphics.protocols import IRenderer, UIRenderer
from pyguara.physics.components import Collider, RigidBody
from pyguara.physics.types import BodyType, PhysicsMaterial, ShapeType
from pyguara.resources.manager import ResourceManager
from pyguara.resources.types import Texture
from pyguara.scene.base import Scene

ASSETS = Path(__file__).parent / "assets"


class PhysicsScene(Scene):
    """Crates and a ball come down a ramp onto a floor."""

    def __init__(self, event_dispatcher: EventDispatcher):
        """Initialize the scene."""
        super().__init__("PhysicsScene", event_dispatcher)

    def on_enter(self) -> None:
        """Switch physics on and create the bodies."""
        self.use_physics()

        self._body("floor", Vector2(400, 550), [800, 20], BodyType.STATIC)
        self._body(
            "ramp",
            Vector2(230, 400),
            [300, 20],
            BodyType.STATIC,
            rotation=math.radians(25),
        )
        for index in range(4):
            self._body(
                "crate",
                Vector2(520 + 12 * index, 420 - 90 * index),
                [48, 48],
                BodyType.DYNAMIC,
                rotation=math.radians(12 * index),
            )
        self._body("ball", Vector2(130, 100), [20], BodyType.DYNAMIC)

    def _body(
        self,
        picture: str,
        position: Vector2,
        dimensions: list[float],
        body_type: BodyType,
        rotation: float = 0.0,
    ) -> Entity:
        """Create one body and the sprite that shows it.

        Args:
            picture: The PNG in `assets/`, without its extension.
            position: The middle of the body.
            dimensions: Width and height of a box, or the radius of a ball.
            body_type: Static to stay put, dynamic to be simulated.
            rotation: Clockwise turn, in radians.

        Returns:
            The entity.
        """
        assert self.container is not None
        texture = self.container.get(ResourceManager).load(
            str(ASSETS / f"{picture}.png"),
            Texture,  # type: ignore[type-abstract]
        )
        entity = self.entity_manager.create_entity()
        entity.add_component(Transform(position=position, rotation=rotation))
        entity.add_component(RigidBody(body_type=body_type))
        entity.add_component(
            Collider(
                shape_type=ShapeType.CIRCLE if len(dimensions) == 1 else ShapeType.BOX,
                dimensions=dimensions,
                material=PhysicsMaterial(friction=0.6, restitution=0.1),
            )
        )
        entity.add_component(Sprite(texture=texture))
        return entity

    def render(self, world_renderer: IRenderer, ui_renderer: UIRenderer) -> None:
        """Clear to the background, then draw the scene."""
        world_renderer.clear(Color(30, 30, 30))
        super().render(world_renderer, ui_renderer)
