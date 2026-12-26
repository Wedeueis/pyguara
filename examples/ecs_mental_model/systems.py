"""Module 2: the systems.

Logic processors. They query data and update it.
"""

from examples.ecs_mental_model.components import Transform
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
            dt: Seconds since the last step. Multiplying by it is what makes
                the speed the same on every machine.
        """
        for entity in self._entities.get_entities_with(Transform):
            transform = entity.get_component(Transform)

            x = transform.position.x + SPEED * dt
            y = transform.position.y + SPEED * dt
            transform.position = Vector2(x % 800, y % 600)
