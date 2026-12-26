"""Module 3: Asset Scene.

Loads a picture and shows it with the engine's own `Transform` and `Sprite`.
"""

from examples.asset_pipeline.systems import MovementSystem
from pyguara.common.components import Transform
from pyguara.common.types import Color, Vector2
from pyguara.events.dispatcher import EventDispatcher
from pyguara.graphics.components.sprite import Sprite
from pyguara.graphics.protocols import IRenderer, UIRenderer
from pyguara.resources.types import Texture
from pyguara.scene.base import Scene
from pyguara.systems.phases import Phase


class AssetScene(Scene):
    """Loads a texture and renders it."""

    def __init__(self, event_dispatcher: EventDispatcher) -> None:
        """Create the scene under the name `AssetScene`.

        Args:
            event_dispatcher: The engine's event bus.
        """
        super().__init__("AssetScene", event_dispatcher)

    def on_enter(self) -> None:
        """Load the picture and create the entity that shows it."""
        # 1. Load the texture. `index_directory()` in bootstrap.py is why the
        #    file's name is enough. The settings in "hero.png.meta" are applied
        #    by the loader: `"filter": "nearest"` keeps the pixels sharp.
        #    The scene holds the asset and lets go of it when it ends.
        texture = self.load("hero.png", Texture)

        # 2. Create the entity. The engine's Transform also has a rotation and
        #    a scale: the picture is 32 pixels wide and shown ten times larger.
        hero = self.entity_manager.create_entity("hero")
        hero.add_component(Transform(position=Vector2(100, 100), scale=Vector2(10, 10)))
        hero.add_component(Sprite(texture=texture))

        # 3. Move it.
        self.system_manager.register(MovementSystem(self.entity_manager), Phase.LOGIC)

    def render(self, world_renderer: IRenderer, ui_renderer: UIRenderer) -> None:
        """Clear to grey, and let the scene draw its sprites.

        Args:
            world_renderer: Draws the world.
            ui_renderer: Draws the interface, unused here.
        """
        world_renderer.clear(Color(30, 30, 30))
        super().render(world_renderer, ui_renderer)
