# Moving many things

Three systems steer things that move by themselves. They differ in what an
agent is and how many there are.

| | `SteeringSystem` | `FlockingSystem` | `Swarm` |
| --- | --- | --- | --- |
| An agent is | an entity with a `SteeringAgent` | an entity with a `FlockingAgent` | an id in the swarm, not an entity |
| It does | one thing: seek, arrive, flee, wander, pursue or evade | keeps together, keeps apart, heads the same way, and seeks | the same, tuned per kind |
| Agents see each other | no | yes | yes |
| Each has its own rules | yes, any component | yes, any component | no: its kind's. Promote one to give it its own |
| Good for | dozens to hundreds | up to about 2,000 | thousands |
| Runs | in every scene already | when you register it | when you call `update()` |

**Start from the first column** and move right when what you see calls for it:

- An enemy that chases the player, a drone that circles, a fish that wanders:
  `SteeringSystem`. Give the entity a `SteeringAgent` and set `behavior`.
- A pack that surrounds, a flock of birds, guards who do not stand inside each
  other: `FlockingSystem`. They stay entities, so each may have its health, its
  animation and its AI.
- A horde: `Swarm`. Its members are killed, spawned and queried in batches.
  `promote()` turns one into an entity when it has to matter, a boss or the one
  the player grabbed, and `adopt()` takes it back.

What each costs is measured in [Measured Limits](performance.md). The jump from
the second to the third is large because a flock of entities has to write every
agent's position back to Python each tick, and a swarm does not.

## Getting around walls

None of the three knows about walls. Pair them with what does:

- One agent, one destination: `AStarPathfinder` on a grid, or `NavMesh`, and a
  `Navigator` component to walk the path.
- Many agents, one destination: `FlowFieldService` computes the way from
  everywhere at once. Set each agent's `seek_target` a little way ahead of it,
  along `vector_at(position)`.

## Things that only fly

Sparks, smoke, rain and debris need no steering at all. Use `ParticleSystem` or
`Sparks`: they move and draw natively and cost far less than any of the above.
