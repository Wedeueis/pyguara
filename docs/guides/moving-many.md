# Moving many things

Four systems move things by themselves. They differ in what each thing is, who
writes its rules, and how many there are.

| | `SteeringSystem` | `FlockingSystem` | `Swarm` | `Table` |
| --- | --- | --- | --- | --- |
| Each one is | an entity with a `SteeringAgent` | an entity with a `FlockingAgent` | an id in the swarm | a row of the table |
| Its rules are | seek, arrive, flee, wander, pursue or evade | keeps together, keeps apart, heads the same way, seeks | the same as a flock, tuned per kind | yours, written over arrays |
| They see each other | no | yes | yes | if you ask, with `near` |
| Its data is | any component | any component | position and velocity | the fields of your dataclass |
| Good for | dozens to hundreds | up to about 2,000 | thousands | thousands |
| Runs | in every scene already | when you register it | when you call `update()` | in your own system |

**Start from the first column** and move right when what you see calls for it:

- An enemy that chases the player, a drone that circles, a fish that wanders:
  `SteeringSystem`. Give the entity a `SteeringAgent` and set `behavior`.
- A pack that surrounds, a flock of birds, guards who do not stand inside each
  other: `FlockingSystem`. They stay entities, so each may have its health, its
  animation and its AI.
- A horde that crowds towards something: `Swarm`. Its members are killed,
  spawned and queried in batches.
- Bullets, embers, coins, seeds, anything simple that comes in thousands and
  follows rules of your own: `Table`.

`promote()` turns one member of a swarm, or one row of a table, into an entity
when it has to matter, a boss or the one the player grabbed. `adopt()` takes it
back.

What each costs is measured in [Measured Limits](performance.md). Entities cost
more because Python visits each one every tick; nothing visits the members of a
swarm or the rows of a table one at a time.

## A table

A dataclass declares a row, of `float`, `int`, `bool`, `IntEnum`, `Vector2` and
`Color` fields:

```python
@dataclass
class Ember:
    position: Vector2
    velocity: Vector2
    life: float = 3.0
    heat: int = 1
    color: Color = field(default_factory=lambda: Color(255, 160, 60))
```

A `TableView` has the scene draw it, among the sprites on its layer:

```python
def on_enter(self) -> None:
    self.embers = Table(Ember)
    view = TableView(self.embers, [self.load("ember.png")], layer=30)
    self.entity_manager.create_entity().add_component(view)
```

A rule is an expression over a whole column. Nothing here loops:

```python
def fixed_update(self, dt: float) -> None:
    embers = self.embers
    embers["velocity"][:, 1] += 40.0 * dt            # they fall
    embers["position"] += embers["velocity"] * dt
    embers["life"] -= dt

    hit, _ = near(embers["position"], self.player_position, 12.0)
    self.health -= int(embers["heat"][hit].sum())
    embers["life"][hit] = 0.0
    embers.remove(embers["life"] <= 0.0)

    embers.spawn(20, position=self.fire, velocity=self.rng.normal(0, 60, (20, 2)))
```

`near` reads its points again at each call. To ask about the same ones more than
once in a tick, make `Points(embers["position"])` and pass that instead.

**An `if` becomes a mask.** Where a loop would say "if this one is hunting", a
table picks those rows out:

```python
hunting = embers["kind"] == Kind.HUNTING
embers["velocity"][hunting] *= 1.02
```

**Read a column again after adding or removing.** An array from before covers
rows that may be gone, so it turns read-only, and writing to it is an error.

**Rows move, ids do not.** `hit` above is row numbers, good until the next
`spawn` or `remove`. To follow one thing over time keep its id, which `spawn`
and `add` return: `embers.get(id)`, `embers.row(id)`, `embers.alive(ids)`.

**Draw randomness from NumPy, seeded by the game**, so that a replay repeats it:

```python
stream = self.container.get(RandomService).stream("embers")
self.rng = np.random.default_rng(stream.randint(0, 2**31 - 1))
```

### How a row looks

The view draws by the fields of these names, if the dataclass has them:

| Field | Type | What it does |
| --- | --- | --- |
| `position` | `Vector2` | The centre of the image, in the world. Required |
| `previous_position` | `Vector2` | Draws the row between two fixed steps, so it is smooth at any refresh rate. The scene keeps it. Write both to move a row without a streak |
| `rotation` | `float` | Radians, clockwise |
| `scale` | `float` or `Vector2` | |
| `frame` | `int` | Which of the view's `frames` |
| `color` | `Color` | A tint, and how solid it is |
| `flip_x`, `flip_y`, `visible` | `bool` | |

An animation is `embers["frame"] = (embers["age"] * 12).astype(int) % 4`.

Rows that show the same texture are drawn together, the oldest first. Pack the
frames in an atlas and list them with `atlas_frames(atlas, "ember")`: they are
then one texture and one draw, and overlap in the order they were added.

### What a table cannot do

- **No physics body.** `near` answers what touches what: a table against the
  player, against every enemy, or against itself.
- **Not found by queries**, and no events, tags or parent. Keep a dict by id for
  the odd thing that is no number, or promote the row.
- **All of it is at one depth.** `y_sort` orders the rows among themselves, not
  among the scene's sprites.
- **Not in a scene file.** Save `table.to_dict()` with your own data, and give
  it to `restore()`.

`examples/boitata` is a game of 10,000 embers of four kinds, in one table.

## Getting around walls

None of the four knows about walls. Pair them with what does:

- One agent, one destination: `AStarPathfinder` on a grid, or `NavMesh`, and a
  `Navigator` component to walk the path.
- Many agents, one destination: `FlowFieldService` computes the way from
  everywhere at once. Set each agent's `seek_target` a little way ahead of it,
  along `vector_at(position, cell_size)`.

## Things that only fly

Sparks, smoke, rain and debris need no steering at all. Use `ParticleSystem` or
`Sparks`: they move and draw natively and cost far less than any of the above.
