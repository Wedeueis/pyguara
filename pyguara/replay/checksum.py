"""A short fingerprint of a world, to notice when a replay stops matching."""

from __future__ import annotations

import hashlib
import struct

from pyguara.common.components import Transform
from pyguara.ecs.manager import EntityManager


def world_checksum(manager: EntityManager) -> str:
    """Return a fingerprint of where everything in a world stands.

    It covers the local position, rotation and scale of every `Transform`, to
    the last bit and in query order. Two runs that agree on it can still
    differ in what no `Transform` shows, such as health.

    Args:
        manager: The world.
    """
    digest = hashlib.blake2b(digest_size=8)
    for entity in manager.get_entities_with(Transform):
        transform = entity.get_component(Transform)
        digest.update(
            struct.pack(
                "<5d",
                transform.position.x,
                transform.position.y,
                transform.rotation,
                transform.scale.x,
                transform.scale.y,
            )
        )
    return digest.hexdigest()
