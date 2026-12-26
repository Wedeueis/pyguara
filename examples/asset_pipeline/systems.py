"""Module 3: Systems.

Module 2's movement, on the engine's own `Transform`.
"""

from pyguara.common.components import Transform, teleport
from pyguara.common.types import Vector2
from pyguara.ecs.manager import EntityManager

SPEED = 100.0  # pixels per second


class MovementSystem:
    """Moves every entity diagonally, and wraps it round the screen."""

    def __init__(self, entity_manager: EntityManager) -> None:
        """Move the entities in `entity_manager`.

        Args:
            entity_manager: The scene's entities.
        """
        self._entities = entity_manager

    def update(self, dt: float) -> None:
        """Move all entities with a Transform.

        Args:
            dt: Seconds since the last step.
        """
        for entity in self._entities.get_entities_with(Transform):
            transform = entity.get_component(Transform)

            position = transform.position + Vector2(SPEED, SPEED) * dt
            if position.x <= 800 and position.y <= 600:
                transform.position = position
            else:
                # A jump, not a movement. With `interpolate` on, a plain
                # assignment would be drawn as a streak across the screen.
                teleport(transform, Vector2(position.x % 800, position.y % 600))
