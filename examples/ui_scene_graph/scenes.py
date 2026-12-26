"""Module 7: UI Scenes.

A menu and a game, and the buttons that go from one to the other.
"""

from pyguara.common.types import Color, Vector2
from pyguara.events.dispatcher import EventDispatcher
from pyguara.graphics.protocols import IRenderer, UIRenderer
from pyguara.graphics.window import Window
from pyguara.scene.base import Scene
from pyguara.ui.base import UIElement
from pyguara.ui.components.button import Button
from pyguara.ui.components.text import Label
from pyguara.ui.layout import BoxContainer


class GameScene(Scene):
    """A dummy gameplay scene."""

    def __init__(self, event_dispatcher: EventDispatcher) -> None:
        """Create the scene under the name `GameScene`.

        Args:
            event_dispatcher: The engine's event bus.
        """
        super().__init__("GameScene", event_dispatcher)

    def on_enter(self) -> None:
        """Show a label, and a button that goes back."""
        back = Button("BACK", position=Vector2(20, 20), size=Vector2(100, 40))
        back.on_click = self.on_back_click
        self.ui_manager.add_element(back)

        self.ui_manager.add_element(
            Label("GAMEPLAY ACTIVE", position=Vector2(300, 250))
        )

    def on_back_click(self, element: UIElement) -> None:
        """Return to the menu.

        Args:
            element: The button.
        """
        self.scene_manager.switch_to("MenuScene")

    def on_exit(self) -> None:
        """Take this scene's widgets away: the manager is shared by all scenes."""
        self.ui_manager.clear()

    def render(self, world_renderer: IRenderer, ui_renderer: UIRenderer) -> None:
        """Clear to green. The widgets are drawn over it by the engine.

        Args:
            world_renderer: Draws the world.
            ui_renderer: Draws the interface.
        """
        world_renderer.clear(Color(20, 50, 20))


class MenuScene(Scene):
    """The main menu scene."""

    def __init__(self, event_dispatcher: EventDispatcher) -> None:
        """Create the scene under the name `MenuScene`.

        Args:
            event_dispatcher: The engine's event bus.
        """
        super().__init__("MenuScene", event_dispatcher)
        self._game = GameScene(event_dispatcher)

    def on_enter(self) -> None:
        """Show the buttons, and make the game known by its name."""
        # `switch_to()` takes a name. The scene the application started with is
        # registered already, and any other one has to be.
        self.scene_manager.register(self._game)

        # A box places its children one under the other, so they need no
        # position of their own.
        menu = BoxContainer(
            position=Vector2(300, 200), size=Vector2(200, 200), spacing=10
        )

        start = Button("START GAME", position=Vector2(0, 0))
        start.on_click = self.on_start_click
        menu.add_child(start)

        quit_button = Button("QUIT", position=Vector2(0, 0))
        quit_button.on_click = self.on_quit_click
        menu.add_child(quit_button)

        self.ui_manager.add_element(menu)

    def on_start_click(self, element: UIElement) -> None:
        """Start the game.

        Args:
            element: The button.
        """
        self.scene_manager.switch_to("GameScene")

    def on_quit_click(self, element: UIElement) -> None:
        """Close the window.

        The main loop runs while the window is open, so `Application` leaves
        `run()` and shuts down in order, which `sys.exit()` would skip.

        Args:
            element: The button.
        """
        self.container.get(Window).close()

    def on_exit(self) -> None:
        """Take this scene's widgets away."""
        self.ui_manager.clear()

    def render(self, world_renderer: IRenderer, ui_renderer: UIRenderer) -> None:
        """Clear to red. The widgets are drawn over it by the engine.

        Args:
            world_renderer: Draws the world.
            ui_renderer: Draws the interface.
        """
        world_renderer.clear(Color(50, 20, 20))
