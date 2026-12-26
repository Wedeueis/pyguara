"""Trigger volume components for zone-based gameplay mechanics.

Trigger volumes are sensor colliders that track which entities are inside them.
They're essential for implementing checkpoints, collectibles, damage zones,
teleporters, and any gameplay mechanic that activates when entities enter an area.

``Scene.use_physics()`` runs everything a volume needs. ``TriggerSystem`` gives
the entity the sensor ``Collider`` and static ``RigidBody`` it takes part with,
records who is inside, and dispatches ``OnVolumeEnter`` and ``OnVolumeExit``.

Usage:
    from pyguara.physics.trigger_volume import TriggerVolume

    # Create a checkpoint trigger. No Collider or RigidBody needed --
    # TriggerSystem adds both. Add your own KINEMATIC RigidBody instead if
    # the trigger must move with a platform.
    checkpoint = entity_manager.create_entity()
    checkpoint.add_component(Transform(position=Vector2(400, 300)))
    # Only the player sets it off.
    checkpoint.add_component(TriggerVolume.box(100, 100, tags={"player"}))

    # Check what's inside
    if checkpoint.get_component(TriggerVolume).contains_entity(player.id):
        save_checkpoint()
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Self, TypedDict, Unpack

from pyguara.common.types import Vector2
from pyguara.ecs.component import BaseComponent, pure_query
from pyguara.physics.types import ShapeType, checked_sizes


class TriggerOptions(TypedDict, total=False):
    """What every shape of `TriggerVolume` can be given, by keyword."""

    tags: set[str]
    active: bool
    one_shot: bool


@dataclass
class TriggerVolume(BaseComponent):
    """High-level trigger volume component that tracks entities inside it.

    A sensor zone that records which entities are inside it, with optional
    tag filtering. `TriggerSystem` keeps `entities_inside` up to date and
    dispatches `OnVolumeEnter` and `OnVolumeExit`. The query predicates
    (`contains_entity()`, `matches_tags()`) have no side effects.

    Attributes:
        shape_type: Geometric shape of the trigger zone.
        dimensions: Size parameters [radius] for circle, [width, height] for box.
        points: The outline of a `POLYGON` or the line of a `SEGMENT`, around
            the entity's position. Unused by the other shapes.
        tags: Set of tags that can trigger this volume (empty = all entities trigger).
        entities_inside: Set of entity IDs currently inside the trigger.
        active: Whether it lets anything in. Set it at any time: switched on,
            it is entered by everything already there.
        one_shot: If True, trigger deactivates after first entity enters.
    """

    # Shape configuration (creates sensor Collider)
    shape_type: ShapeType = ShapeType.BOX
    dimensions: list[float] = field(default_factory=lambda: [100.0, 100.0])

    # Filtering
    tags: set[str] = field(default_factory=set)

    # State (managed by TriggerSystem or manual event handlers)
    entities_inside: set[str] = field(default_factory=set, repr=False, init=False)

    # Behavior
    active: bool = True
    one_shot: bool = False

    points: list[Vector2] = field(default_factory=list)

    @classmethod
    def box(
        cls, width: float, height: float, **options: Unpack[TriggerOptions]
    ) -> Self:
        """Make a rectangular zone, centred on the entity.

        Raises:
            ValueError: If a side is not a finite number above 0.
        """
        sides = checked_sizes(width=width, height=height)
        return cls(shape_type=ShapeType.BOX, dimensions=sides, **options)

    @classmethod
    def circle(cls, radius: float, **options: Unpack[TriggerOptions]) -> Self:
        """Make a round zone, centred on the entity.

        Raises:
            ValueError: If the radius is not a finite number above 0.
        """
        size = checked_sizes(radius=radius)
        return cls(shape_type=ShapeType.CIRCLE, dimensions=size, **options)

    @classmethod
    def polygon(
        cls, points: Iterable[Vector2], **options: Unpack[TriggerOptions]
    ) -> Self:
        """Make a zone with an outline of its own, around the entity.

        Raises:
            ValueError: If there are fewer than three points.
        """
        outline = list(points)
        if len(outline) < 3:
            raise ValueError(f"a polygon needs three points, got {len(outline)}")
        return cls(shape_type=ShapeType.POLYGON, points=outline, **options)

    @pure_query
    def contains_entity(self, entity_id: str) -> bool:
        """Check if an entity is currently inside the trigger.

        Args:
            entity_id: Entity ID to check.

        Returns:
            True if entity is inside, False otherwise.
        """
        return entity_id in self.entities_inside

    @pure_query
    def get_entity_count(self) -> int:
        """Get number of entities currently inside.

        Returns:
            Count of entities in the trigger.
        """
        return len(self.entities_inside)

    @pure_query
    def is_empty(self) -> bool:
        """Check if trigger is empty.

        Returns:
            True if no entities are inside, False otherwise.
        """
        return len(self.entities_inside) == 0

    @pure_query
    def has_any_entity(self) -> bool:
        """Check if trigger has any entities inside.

        Returns:
            True if at least one entity is inside, False otherwise.
        """
        return len(self.entities_inside) > 0

    @pure_query
    def matches_tags(self, entity_tags: set[str] | None) -> bool:
        """Check if entity's tags match this trigger's filter.

        Args:
            entity_tags: Set of tags from the entity (or None).

        Returns:
            True if entity should trigger this volume, False otherwise.
        """
        # Empty filter = accept all entities
        if not self.tags:
            return True

        # No tags on entity = no match if filter is set
        if not entity_tags:
            return False

        # Check for any tag overlap
        return bool(self.tags & entity_tags)


@dataclass
class EntityTags(BaseComponent):
    """Component for tagging entities with string identifiers.

    Tags are used by TriggerVolumes for filtering which entities can
    activate them. They can also be used for general entity categorization.

    Note:
        Pure data plus side-effect-free query predicates. Add/remove a tag by
        mutating `.tags` directly (a plain `Set[str]`) -- no natural System
        owns tag mutation, and neither wrapped more than one `set` call.

    Attributes:
        tags: Set of string tags for this entity.
    """

    tags: set[str] = field(default_factory=set)

    @pure_query
    def has_tag(self, tag: str) -> bool:
        """Check if entity has a specific tag.

        Args:
            tag: Tag string to check.

        Returns:
            True if entity has the tag, False otherwise.
        """
        return tag in self.tags

    @pure_query
    def has_any_tag(self, *tags: str) -> bool:
        """Check if entity has any of the specified tags.

        Args:
            *tags: Tag strings to check.

        Returns:
            True if entity has at least one of the tags, False otherwise.
        """
        return bool(self.tags & set(tags))

    @pure_query
    def has_all_tags(self, *tags: str) -> bool:
        """Check if entity has all of the specified tags.

        Args:
            *tags: Tag strings to check.

        Returns:
            True if entity has all the tags, False otherwise.
        """
        return set(tags).issubset(self.tags)
