"""The lantern demo's window."""

from pyguara.application.bootstrap import create_container
from pyguara.config.types import GameConfig
from pyguara.di.container import DIContainer


def configure(config: GameConfig) -> None:
    """Name and size the window.

    Args:
        config: The loaded configuration, to adjust in place.
    """
    config.display.title = "Lantern"
    config.display.screen_width = 800
    config.display.screen_height = 600


def configure_game_container() -> DIContainer:
    """Build the engine container for this demo.

    Returns:
        The configured container.
    """
    return create_container(configure)
