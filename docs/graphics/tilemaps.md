# Tilemaps

`pyguara.tilemap` loads a level drawn in [Tiled](https://www.mapeditor.org) or
[LDtk](https://ldtk.io), draws it, and makes it solid. The level is data: it can
be edited and saved without touching the code that loads it.

```python
from pyguara import RigidBody, Scene, Transform, Vector2
from pyguara.tilemap import TileCollision, Tilemap, TilemapView


class CaveScene(Scene):
    def on_enter(self) -> None:
        self.use_physics(gravity=Vector2(0, 900))
        cave = self.load("assets/cave.tmx", Tilemap)

        level = self.entity_manager.create_entity("level")
        level.add_component(TilemapView(cave))
        level.add_component(TileCollision())
```

`Scene.render` draws the map with its top-left corner at the entity's
`Transform`, or at the origin without one. Nothing else has to be called.

## Drawing

| `TilemapView` | |
| --- | --- |
| `tilemap` | The map |
| `layer`, `z_index` | Where its tile layers go in the [drawing order](rendering.md#depth-ordering). By default just behind an ordinary sprite |
| `layers` | The render layer of a tile layer that goes elsewhere, by name: `{"treetops": 10}`. A `render_layer` property set on the layer in the editor does the same |
| `visible` | Whether to draw it |

Only the part in view is drawn, several tiles to a picture, so the size of a map
does not matter much. A layer's visibility, opacity, tint, offset and parallax
come from the editor, and animated tiles run by themselves.

## Collision

`TileCollision`, beside the `TilemapView`, gives the map a static body. Whether a
tile is in it is decided in the editor:

| On the tile | What it does |
| --- | --- |
| A `solid` property | The whole tile blocks |
| A `one_way` property | It is solid from above only |
| A shape drawn in the collision editor | That shape blocks, which is how a slope is made |

`layers=("terrain",)` limits it to the layers named. Neighbouring solid tiles are
merged into the fewest rectangles, so there are no seams for a character to catch
on. A `LightOccluder` on the same entity makes the same walls cast
[shadows](rendering.md#shadows).

## Reading a map

```python
cave.bounds                                  # a Rect, for camera.set_bounds()
terrain = cave.layers["terrain"]
gid = terrain.get_tile((column, row))        # EMPTY_GID where there is none
cave.properties_for(gid).get("damage")       # the tile's custom properties
cave.objects("Spawn")                        # objects of one type
```

Objects are the things on a map that are not tiles: spawn points, trigger areas,
patrol routes. `MapObject.center` and `absolute_points()` give their place, and
`properties` what the author wrote on them. To make an entity of each, from a
prefab, see [Spawning from a map](../systems/prefabs.md#spawning-from-a-map).

## Changing a map

```python
cave = self.load("assets/cave.tmx", Tilemap).copy()
cave.layers["terrain"].set_tile((12, 7), EMPTY_GID)   # a wall falls
```

The picture and the body follow at the next tick. A loaded map is shared by
everything that loads it, so a scene that changes one takes a `copy()`.

A map can also be made in code, from `Tileset`s and `TileLayer`s, for a level
that is generated.

## What is read

**Tiled** (`.tmx`): orthogonal maps, finite and infinite, with embedded and
external tilesets; tile layers as CSV, base64, gzip or zlib; layers inside
groups; object layers. Image layers are ignored. Another orientation, or zstd
compression, is refused with an error that says so.

**LDtk** (`.ldtk`): every tile, IntGrid and entity layer, with levels in the
project file or in files of their own. A project holds many levels, so name one:

```python
cave = self.load("assets/world.ldtk#Level_0", Tilemap)
```

Nothing in LDtk says which IntGrid value is a wall. One named `solid` or `Solid`
is; for other names, register a loader that knows them before anything is loaded:

```python
resources.register_loader(TilemapLoader(solid=("wall", "rock")))
```

Level backgrounds and entity references are not read.

`load_tmx`, `load_ldtk` and `load_ldtk_level` read a file without a
`ResourceManager`, for a tool or a test.
