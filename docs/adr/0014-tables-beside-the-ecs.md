# ADR 0014: Columns are a table beside the ECS

**Status:** Accepted and built, 2026-12-22. 10,000 things with rules of the
game's own take 2.6 ms a frame, against 62 ms as entities.
**Scope:** `pyguara/columnar/`, over `rust/src/table.rs`. `pyguara/ecs/` is
not touched.

## Context

An entity costs a game about 2 µs for its rules and 4 µs to draw, nearly all of it
Python.
That puts the limit at 2,000 to 3,000 entities a frame. Above it the engine
had two answers, and both own the logic: `ParticleSystem` for things that only
fly, and `Swarm` (ADR 0013) for things that flock and seek. Nothing served
thousands of things whose rules the game writes: bullets, embers, coins,
seeds, falling blocks.

ADR 0008 measured columns at 290 to 1000 times faster than a loop over
entities for bulk work, and 5 to 10 times slower read one value at a time. ADR
0013 then rejected columns inside `EntityManager`, because every feature of
the ECS would have to work in two storage modes. Both still stand.

## Decision

### 1. A `Table` is not part of the ECS

A dataclass declares a row, and `Table(Ember)` holds one NumPy array for each
field. A row has no components, tags, events or parent, and no query finds it.
A `TableView` component on one entity has the scene draw the whole table, as
`TilemapView` does for a map.

### 2. One table for each kind of thing, with every column aligned

Row *n* of every column is the same thing. The spike kept one sparse set for
each component, so joining two cost a lookup a row; with aligned columns a
rule is one array expression. A thing that needs different fields goes in
another table.

### 3. NumPy owns the memory, not Rust

The spike held its columns in Rust, and lent them out. Rust gains nothing from
owning them: the rules are Python expressions, and drawing reads a NumPy array
in place just as well. It costs a lot: the lent array has to be tracked, and
changing the table while one was alive raised an error. NumPy was a dependency
already.

Rust does the two things that NumPy does badly: placing and culling the rows
to draw, and finding what is near what.

### 4. Changing the rows ends the arrays read before

Adding or removing makes the arrays handed out earlier read-only. Writing to
one is then an error that says so, instead of a write that is lost.

### 5. Order is kept, and ids only rise

Removing keeps the others in order, so the oldest is drawn first and a replay
sees the same rows. New rows go at the end with a higher id, so the id column
is always sorted and finding an id is a binary search. There is no index to
maintain and no generation to check.

### 6. The fields that say how to draw have fixed names

`position`, `rotation`, `scale`, `frame`, `color`, `flip_x`, `flip_y` and
`visible` are used when the dataclass has them, and `previous_position` turns
on drawing between ticks. A field of the right name and the wrong type is an
error when the view is made. The alternative, a mapping on the view, is more to
write for every table and has more ways to be wrong.

### 7. One row can become an entity, and go back

`promote` gives it a `Transform`, a `Sprite` and its own dataclass as a
component, which is why that dataclass is then a `BaseComponent`. `adopt` does
the reverse. It is how one of ten thousand gets a body or a mind.

### 8. What a table does not do

- **Physics:** rows have no bodies. `near` finds what touches what.
- **Sorting among sprites by height:** all the rows are drawn at one place in
  the order. `y_sort` orders them among themselves only.
- **Scene files:** a saved scene leaves a table's rows out and warns.
  `to_dict()` and `restore()` are for a game's own save.
- **Networking and Studio:** rows are not replicated, and Studio shows the
  view as one component.

## Consequences

- Rules are array expressions, which is another way to write a game. For a few
  hundred things a loop over entities is as fast and easier to read.
- `docs/guides/moving-many.md` says when to use which.
- A renderer gets a second kind of batch, `RowBatch`. Handing 10,000 sprites
  over as Python lists cost 5.3 ms, and as native rows 0.5 ms. Only the wgpu
  renderer takes it; the others are given a `RenderBatch` of the same sprites.
