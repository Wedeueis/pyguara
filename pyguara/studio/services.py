"""What a session needs from the engine container, gathered in one place.

A session opened by the live editor and one opened by the headless
harness reach the same services, so an operation that works in one works
in the other.
"""

from __future__ import annotations

from dataclasses import dataclass

from pyguara.config.manager import ConfigManager
from pyguara.di.container import DIContainer
from pyguara.di.exceptions import DIException
from pyguara.log import get_logger
from pyguara.prefabs.registry import ComponentRegistry, get_component_registry
from pyguara.resources.manager import ResourceManager
from pyguara.studio.sceneio import SceneIO

logger = get_logger(__name__)


@dataclass(frozen=True)
class SessionServices:
    """The services of one container, each None when it has none.

    An operation that needs a missing one says which.

    Attributes:
        component_registry: Resolves component names.
        scene_io: Saves and opens the current scene.
        config_manager: The engine's configuration.
        resource_manager: The engine's resources.
    """

    component_registry: ComponentRegistry
    scene_io: SceneIO | None
    config_manager: ConfigManager | None
    resource_manager: ResourceManager | None


def services_of(container: DIContainer) -> SessionServices:
    """Gather what a session needs from `container`.

    Args:
        container: The engine container, or a hand-built one with less in it.

    Returns:
        The services.
    """
    from pyguara.scene.manager import SceneManager
    from pyguara.scene.serializer import SceneSerializer

    serializer = _get(container, SceneSerializer)
    scenes = _get(container, SceneManager)
    return SessionServices(
        component_registry=(
            _get(container, ComponentRegistry) or get_component_registry()
        ),
        scene_io=(
            None
            if serializer is None or scenes is None
            else SceneIO(serializer, lambda: scenes.current_scene)
        ),
        config_manager=_get(container, ConfigManager),
        resource_manager=_get(container, ResourceManager),
    )


def _get[T](container: DIContainer, service: type[T]) -> T | None:
    """Return a service, or None when the container has no such service."""
    try:
        return container.get(service)
    except DIException as exc:
        logger.info(f"Studio goes without {service.__name__}: {exc}")
        return None
