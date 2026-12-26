"""Physics and spatial debugger tool."""

from pyguara.common.components import Transform
from pyguara.common.types import Color
from pyguara.di.container import DIContainer
from pyguara.graphics.collider_debug import colliders_of, draw_outline
from pyguara.graphics.protocols import UIRenderer
from pyguara.physics.bounds import collider_outline
from pyguara.physics.components import Collider
from pyguara.physics.types import ShapeType
from pyguara.tools.base import Tool


class PhysicsDebugger(Tool):
    """Draws the active scene's colliders over the picture, sensors apart."""

    def __init__(self, container: DIContainer) -> None:
        """Initialize the debugger.

        Args:
            container: DI Container.
        """
        super().__init__("physics_debugger", container)
        self._collider_color = Color(0, 255, 0)
        self._sensor_color = Color(255, 255, 0)
        self._center_color = Color(255, 0, 0)

    def update(self, dt: float) -> None:
        """No update logic needed for pure visualization."""
        pass

    def render(self, renderer: UIRenderer) -> None:
        """Draw every collider's outline where the scene's camera shows it.

        Args:
            renderer: UI Renderer (backend-agnostic).
        """
        from pyguara.scene.manager import SceneManager

        scene = self._container.get(SceneManager).current_scene
        if scene is None or not scene.has_camera:
            return
        to_screen = scene.camera.world_to_screen

        for entity in scene.entity_manager.get_entities_with(Transform, Collider):
            transform = entity.get_component(Transform)
            for collider in colliders_of(entity):
                outline = [to_screen(p) for p in collider_outline(transform, collider)]
                draw_outline(
                    renderer,
                    outline,
                    self._sensor_color if collider.is_sensor else self._collider_color,
                    closed=collider.shape_type is not ShapeType.SEGMENT,
                )
            renderer.draw_circle(
                to_screen(transform.world_position), 2, self._center_color
            )
