# AI System

`pyguara.ai` has what an agent needs to decide and to move: behaviour trees, state
machines, pathfinding, steering, flocks and hordes.

## Behavior trees

### Core Components

*   **BehaviorTree**: The runner that executes the tree.
*   **Nodes**:
    *   **ActionNode**: Executes a function (Leaf). Returns `SUCCESS`, `FAILURE`, or `RUNNING`.
    *   **ConditionNode**: Checks a boolean predicate (Leaf).
    *   **SequenceNode**: Runs children in order until one fails (AND logic).
    *   **SelectorNode**: Runs children in order until one succeeds (OR logic).
    *   **ParallelNode**: Ticks all its children, every tick.
    *   **ReactiveSequenceNode**, **ReactiveSelectorNode**: The same as the first
        two, and re-checked from the first child on every tick, so a guard that
        fails or a more urgent branch interrupts what is running.
    *   **RandomSelector**: A selector that tries its children in a random order.
    *   **WaitNode**, **BlackboardCondition**, **SetBlackboard**: Leaves for a
        pause, and for testing and writing a blackboard key.
*   **Decorators**:
    *   `InverterNode`, `RepeaterNode`, `SucceederNode`, `UntilFailNode`.
    *   `CooldownNode(seconds, child)`: fails for that long after its child
        finishes, so a selector takes the next option. The cooldown outlasts
        the end of the run it was in, and passes only on ticks that reach the
        node. `clear()` ends one early, and `BehaviorTree.reset()` ends them all.

### Usage Example

```python
from pyguara.ai import AIComponent, AISystem
from pyguara.ai.behavior_tree import BehaviorTree, SequenceNode, ActionNode, NodeStatus

def move_to_player(context):
    # context.entity, context.dt, context.blackboard are available
    return NodeStatus.SUCCESS

def attack_player(context):
    return NodeStatus.SUCCESS

# Define structure -- leaves are wrapped in ActionNode/ConditionNode
root = SequenceNode([
    ActionNode(move_to_player),
    ActionNode(attack_player),
])

enemy.add_component(AIComponent(behavior_tree=BehaviorTree(root)))

# In on_enter(). Ticks every AIComponent's tree or state machine, once a tick.
self.system_manager.register(AISystem(self.entity_manager), Phase.LOGIC)
```

### The tick context

`AISystem` passes each tree an **`AIContext`** (`pyguara.ai.AIContext`) with
`entity`, `dt`, and `blackboard` fields. Timing nodes such as `WaitNode` read
`context.dt`; ticking a tree with a bare object that has no `dt` falls back to a
fixed step and drifts with the real frame rate.

## State machines

For simpler logic, give the `AIComponent` an `fsm` instead of a tree.

*   **State**: Abstract base class with `on_enter`, `update`, `on_exit`.
*   **StateMachine**: Manages current state and transitions. `add_state(name,
    state)` registers a state and `set_initial_state(name)` starts it. A state
    moves on by returning the next one's name from `update()`, or
    `add_transition(from, to, predicate)` moves it from outside, with `None` as
    `from` for any state, or `on_event="hit"` instead of a predicate. An unknown name is
    logged as a warning and ignored -- the machine is not left in a half-
    transitioned state. An event posted with `post_event()`, from anywhere, is
    delivered once, on the next update.

## Pathfinding and steering

*   **AStarPathfinder**: A generic A* solver over any `Graph` (a `get_neighbors`
    / `cost` protocol). Graph nodes only need to be hashable, not orderable.
*   **GridGraph**: A concrete 4/8-directional grid with pluggable heuristics
    (`ManhattanDistance`, `EuclideanDistance`, `DiagonalDistance`,
    `OctileDistance`), `smooth_path`, and `world_to_grid_coords` /
    `path_to_world_coords` (both floor toward negative infinity, so a non-zero
    grid `offset` works). `OctileDistance` and `EuclideanDistance` never
    overestimate, so the path found is the shortest, unless a cell's weight is
    below 1. A smoothed path cuts no solid corner, as a step in the grid does not.
*   **FlowFieldService**: One field for many agents going to the same place.
    `recompute([goal_cell])` works it out, and does nothing when neither the goal
    nor the grid has changed. `vector_at(position, cell_size)` is the way to go
    from there, and `cost_at(cell)` how far it is.
*   **Steering**: `SteeringSystem` runs an entity's `SteeringAgent` each frame.
    `SteeringAgent.behavior` is a `SteeringBehaviorType`: `SEEK`, `ARRIVE`,
    `FLEE`, `WANDER`, `PURSUIT`, `EVADE`. `PURSUIT` and `EVADE` intercept or
    dodge a *moving* target -- set `SteeringAgent.target_velocity` alongside
    `target`. An unknown behavior string is rejected when the component is
    built. A `target` takes precedence over the entity's `Navigator` path, which
    keeps its place meanwhile. A scene's agents wander by the `"steering"` stream
    of its `RandomService`, so a replay wanders as the recording did.
*   **Navmesh**: `NavMesh` holds convex polygons you supply and connects those
    that share a full edge; `NavMeshPathfinder.find_path` runs A* over the
    polygon graph and returns the shortest path inside the polygons it chose,
    bending only at corners. Edges shared only in part do not connect.

## Blackboard

What an agent knows, such as its target or how alert it is, shared by the nodes of
its tree or the states of its machine. `set(key, value)` and `get(key)` use it,
`delete(key)` forgets one, and `clear()` all of them.

## Flocking in a level with walls

`FlockingSystem` moves each agent by writing `Transform.position`, so by default a flock
goes straight through walls. In a level, steer with the flock and move with something that
collides: build it with `integrate=False`, and it only updates each agent's `velocity`.
Copy that into the agent's `TopDownBody.velocity`, and `TopDownSystem` moves it through
`CharacterMover`, sliding along solids.

```python
flock = FlockingSystem(entity_manager, integrate=False)
movement = TopDownSystem(entity_manager, physics_engine, spatial_index)

flock.update(dt)
for entity in entity_manager.get_entities_with(FlockingAgent, TopDownBody):
    entity.get_component(TopDownBody).velocity = entity.get_component(FlockingAgent).velocity
movement.update(dt)
```

`SteeringSystem` still writes positions directly.

## Hordes: `Swarm`

For thousands of agents that share their logic, use a `Swarm` instead of
`FlockingSystem` (ADR 0013). Its agents are ids, not entities. They have no
components, and Python never visits them one at a time. Shared tuning
lives in a `SwarmKind`, and gameplay goes through batch calls:

```python
from pyguara.ai.swarm import Swarm, SwarmKind

swarm = Swarm(cell_size=26.0)
ant = swarm.add_kind(SwarmKind(max_speed=120.0, neighbor_radius=26.0, separation_radius=12.0))
ids = swarm.spawn(ant, spawn_points)
swarm.set_kind_seek(ant, player_position)    # every ant of the kind, at once
swarm.update(dt)
swarm.kill(swarm.query_radius(player_position, 150.0))
```

- **Every agent steers from the state at the start of the tick**, so the
  result does not depend on the order agents are computed in. That is
  unlike `FlockingSystem`, where an agent sees flockmates already moved
  this tick. Both use the same forces.
- **Ids stay valid until the agent is killed**, and never name another
  agent afterwards. A call given a dead id raises `KeyError` and changes
  nothing.
- **Queries return ids sorted**, so a result does not depend on how the
  swarm is laid out.
- **Threads:** a swarm steers on the machine's cores once it is large
  enough to gain, about 3.4 times faster at 10,000 on four threads. The
  result is the same bits on any thread count. `Swarm(threads=1)` keeps it
  on the calling thread.
- **Far agents can think less.** `set_detail_bands([(900.0, 1), (2000.0,
  4)])` and `set_detail_focus(camera_centre)` steer agents within 900 px
  every tick and the rest every fourth, while every agent still moves
  every tick. With a fifth of a crowded 10,000 near the focus, a tick
  costs less than half as much.
- **Drawing:** `swarm.set_look(ant, SwarmLook(frames=walk, frame_rate=9.0,
  layer=10, face_heading=True))`, then `swarm.submit(self.render_system)`
  in the scene's `render`, before `super().render(...)`. Agents are placed,
  culled and sorted among sprites as `Sprite`s on that layer would be.
  Each agent's clip starts when it spawns. A look has no frame events or
  state machine; give an agent that needs them an `Animator` as an entity.
- **One agent can become an entity, and back.**
  - `entity = swarm.promote(agent, entity_manager)` gives it a `Transform`,
    a `FlockingAgent` with its kind's tuning, velocity and target, and,
    with a look, a `Sprite` and an `Animator` that carry on its clip.
  - `swarm.adopt(entity_manager, entity.id, kind)` turns it back.
  - A promoted agent flocks among entities, not with the swarm.
- **Use entities when an agent needs its own components or logic**, and
  `FlockingSystem` for flocks of up to a couple of thousand.

## Measured ceiling

`FlockingSystem` has been benchmarked — see
[Measured Limits](../guides/performance.md) for the full table.

**3,000 boids take about 6 ms a tick**, a little over a third of a 60 Hz frame.
Most of that is reading and writing their components, so:

- **Density matters less than the count.** The same 3,000 converging on one point
  take about 8 ms.
- **Spreading the steering across ticks saves little.** `FlockingSystem(...,
  groups=N)` re-decides one group's heading per tick, while every agent keeps
  moving. Measure before using it.
- **Past a couple of thousand, use a `Swarm`**, whose agents have no components to
  read.
