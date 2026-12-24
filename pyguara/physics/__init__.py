"""Physics subsystem."""

from pyguara.physics.backends.rapier_impl import RapierEngine
from pyguara.physics.character_mover import CharacterMover, MoveResult
from pyguara.physics.collision_system import CollisionSystem
from pyguara.physics.components import (
    CharacterBody,
    Collider,
    ExtraColliders,
    MovingSolid,
    Pushable,
    RigidBody,
)
from pyguara.physics.engines import create_physics_engine
from pyguara.physics.events import (
    OnActorSquished,
    OnCollisionBegin,
    OnCollisionEnd,
    OnCollisionPersist,
    OnTriggerEnter,
    OnTriggerExit,
    OnTriggerStay,
    OnVolumeEnter,
    OnVolumeExit,
)
from pyguara.physics.joint_system import JointSystem
from pyguara.physics.joints import (
    Joint,
    create_distance_joint,
    create_gear_joint,
    create_motor_joint,
    create_pin_joint,
    create_slider_joint,
    create_spring_joint,
)
from pyguara.physics.materials import Materials
from pyguara.physics.physics_system import PhysicsSystem
from pyguara.physics.protocols import IPhysicsBody, IPhysicsEngine
from pyguara.physics.solid_system import SolidSystem
from pyguara.physics.trigger_system import TriggerSystem
from pyguara.physics.trigger_volume import EntityTags, TriggerVolume
from pyguara.physics.types import (
    BodyType,
    CollisionLayer,
    PhysicsMaterial,
    RaycastHit,
    ShapeType,
)

__all__ = [
    "BodyType",
    "ShapeType",
    "CollisionLayer",
    "PhysicsMaterial",
    "RigidBody",
    "Collider",
    "PhysicsSystem",
    "RapierEngine",
    "create_physics_engine",
    "CollisionSystem",
    "Joint",
    "JointSystem",
    "create_pin_joint",
    "create_distance_joint",
    "create_spring_joint",
    "create_slider_joint",
    "create_gear_joint",
    "create_motor_joint",
    "TriggerVolume",
    "EntityTags",
    "TriggerSystem",
    "CharacterMover",
    "MoveResult",
    "CharacterBody",
    "ExtraColliders",
    "MovingSolid",
    "Pushable",
    "SolidSystem",
    "Materials",
    "IPhysicsBody",
    "IPhysicsEngine",
    "RaycastHit",
    "OnActorSquished",
    "OnCollisionBegin",
    "OnCollisionEnd",
    "OnCollisionPersist",
    "OnTriggerEnter",
    "OnTriggerExit",
    "OnTriggerStay",
    "OnVolumeEnter",
    "OnVolumeExit",
]
