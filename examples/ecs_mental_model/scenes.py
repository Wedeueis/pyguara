"""Module 2: the scene.

Composition root. We wire up Systems and create initial Entities here.
"""

from examples.ecs_mental_model.components import Sprite, Transform
from examples.ecs_mental_model.systems import MovementSystem
from pyguara.common.types import Color, Rect, Vector2
from pyguara.events.dispatcher import EventDispatcher
from pyguara.graphics.protocols import IRenderer, UIRenderer
from pyguara.scene.base import Scene
from pyguara.systems.phases import Phase


class ECSScene(Scene):
    """Demonstrates Entity creation and System execution."""

    def __init__(self, event_dispatcher: EventDispatcher):
        """Create the scene under the name `ECSScene`.

        Args:
            event_dispatcher: The engine's event bus.
        """
        super().__init__("ECSScene", event_dispatcher)

    def on_enter(self) -> None:
        """Register the movement system and create the hero."""
        print("ECSScene entered! Creating entities...")

        # 1. Register Systems
        # Every Scene owns a SystemManager. Registering here rather than
        # calling update() by hand is what "System" means in this engine:
        # SceneManager ticks the whole set every fixed step, in priority
        # order, and cleans them up when the scene exits. Phase.LOGIC is
        # where a game's own rules go, after the engine's AI and before
        # physics.
        self.system_manager.register(MovementSystem(self.entity_manager), Phase.LOGIC)

        # 2. Create Entities
        # We spawn a "Hero" square
        hero = self.entity_manager.create_entity("hero")
        hero.add_component(Transform(position=Vector2(100, 100)))
        hero.add_component(Sprite(color=Color(255, 0, 0), size=Vector2(50, 50)))

        print(f"Created entity: {hero.id} with Transform and Sprite")

    def on_exit(self) -> None:
        """Do nothing: the scene's systems are cleaned up for it."""

    def update(self, dt: float) -> None:
        """Do nothing; `MovementSystem` moves the hero.

        Args:
            dt: Seconds since the last frame.
        """
        # Nothing here on purpose. MovementSystem is registered with
        # self.system_manager, so it is already being ticked -- this is the
        # difference between "a class with an update() method" and a System.
        pass

    def render(self, world_renderer: IRenderer, ui_renderer: UIRenderer) -> None:
        """Draw every entity's sprite as a rectangle.

        Args:
            world_renderer: Draws the world.
            ui_renderer: Draws the interface, unused here.
        """
        # Clear screen
        world_renderer.clear(Color(30, 30, 30))

        # Drawn by hand, with renderer primitives, because this module has
        # no textures: `Sprite` here is a colour and a size we defined
        # ourselves, to show that a Component is just data. The engine's own
        # Sprite shows a texture, which is module 3's subject, and
        # `Scene.render` draws it for you.
        for entity in self.entity_manager.get_entities_with(Transform, Sprite):
            transform = entity.get_component(Transform)
            sprite = entity.get_component(Sprite)

            # The position is the middle of the entity, as everywhere in the
            # engine. A rectangle starts at its top-left corner.
            corner = transform.position - sprite.size / 2
            rect = Rect(corner.x, corner.y, sprite.size.x, sprite.size.y)
            world_renderer.draw_rect(rect, sprite.color)
