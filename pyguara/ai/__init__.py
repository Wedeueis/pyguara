"""AI systems for PyGuara.

Provides behavior trees, finite state machines, steering behaviors,
and other AI utilities.
"""

from pyguara.ai.ai_system import AISystem
from pyguara.ai.behavior_tree import (
    ActionNode,
    BehaviorNode,
    BehaviorTree,
    BlackboardCondition,
    CompositeNode,
    ConditionNode,
    CooldownNode,
    DecoratorNode,
    InverterNode,
    NodeStatus,
    ParallelNode,
    RandomSelector,
    ReactiveSelectorNode,
    ReactiveSequenceNode,
    RepeaterNode,
    SelectorNode,
    SequenceNode,
    SetBlackboard,
    SucceederNode,
    UntilFailNode,
    WaitNode,
)
from pyguara.ai.blackboard import Blackboard
from pyguara.ai.components import (
    AIComponent,
    Navigator,
    SteeringAgent,
    SteeringBehaviorType,
)
from pyguara.ai.context import AIContext
from pyguara.ai.flocking_system import FlockingAgent, FlockingSystem
from pyguara.ai.fsm import State, StateMachine
from pyguara.ai.navmesh import (
    NavMesh,
    NavMeshEdge,
    NavMeshPathfinder,
    NavMeshPolygon,
    create_rectangle_polygon,
)
from pyguara.ai.pathfinding import (
    AStarPathfinder,
    DiagonalDistance,
    EuclideanDistance,
    GridGraph,
    ManhattanDistance,
    OctileDistance,
    dijkstra_map,
    flow_field,
    path_to_world_coords,
    smooth_path,
    world_to_grid_coords,
)
from pyguara.ai.pathfinding.flow_field_service import FlowFieldService
from pyguara.ai.steering import SteeringBehavior
from pyguara.ai.steering_system import SteeringSystem
from pyguara.ai.swarm import Swarm, SwarmKind, SwarmLook

__all__ = [
    # Behavior Trees
    "BehaviorNode",
    "ActionNode",
    "ConditionNode",
    "WaitNode",
    "CompositeNode",
    "SequenceNode",
    "SelectorNode",
    "ReactiveSequenceNode",
    "ReactiveSelectorNode",
    "ParallelNode",
    "BlackboardCondition",
    "SetBlackboard",
    "CooldownNode",
    "RandomSelector",
    "DecoratorNode",
    "InverterNode",
    "RepeaterNode",
    "SucceederNode",
    "UntilFailNode",
    "NodeStatus",
    "BehaviorTree",
    # FSM
    "State",
    "StateMachine",
    # Components
    "AIComponent",
    "AIContext",
    "AISystem",
    "SteeringAgent",
    "SteeringBehaviorType",
    "Navigator",
    # Steering
    "SteeringBehavior",
    "SteeringSystem",
    # Crowds
    "FlockingAgent",
    "FlockingSystem",
    "Swarm",
    "SwarmKind",
    "SwarmLook",
    # Blackboard
    "Blackboard",
    # Pathfinding
    "AStarPathfinder",
    "GridGraph",
    "ManhattanDistance",
    "EuclideanDistance",
    "DiagonalDistance",
    "OctileDistance",
    "smooth_path",
    "path_to_world_coords",
    "world_to_grid_coords",
    "dijkstra_map",
    "flow_field",
    "FlowFieldService",
    # Navmesh
    "NavMesh",
    "NavMeshPolygon",
    "NavMeshEdge",
    "NavMeshPathfinder",
    "create_rectangle_polygon",
]
