"""Module 6: a level authored in Tiled, not in Python.

Every other module in this series builds its world in code. That is fine
for a tutorial and wrong for a game: a level is content, and content wants
an editor. This module loads a `.tmx` file authored in Tiled and derives
everything from it -- what to draw, where the walls are, where the player
starts, and which tiles hurt.

The lesson is the *separation*. `assets/cerrado_cave.tmx` can be opened in
Tiled, edited, and saved, and this file does not change. Nothing here
knows the shape of the cave; it knows that a tile with `solid` is a wall,
a tile with `spawn` is where the player goes, and a tile with `damage`
hurts. Those three names are the whole interface between the map and the
game, and they are custom properties the map author sets.

Two components do the work:

* **`TilemapView` draws the map** from its tileset's picture, several tiles
  at a time, and only what is in view.
* **`TileCollision` makes it solid.** It merges runs of solid tiles into the
  fewest rectangles that cover them, so this 450-tile map is 9 colliders
  rather than 139, and rebuilds them when a tile changes.
"""

from __future__ import annotations

from pathlib import Path

from pyguara.common.components import Transform
from pyguara.common.grid import Cell
from pyguara.common.types import Color, Vector2
from pyguara.ecs.entity import Entity
from pyguara.events.dispatcher import EventDispatcher
from pyguara.graphics.components.sprite import Sprite
from pyguara.graphics.protocols import IRenderer, UIRenderer
from pyguara.physics.components import Collider, RigidBody
from pyguara.physics.types import BodyType
from pyguara.resources.manager import ResourceManager
from pyguara.resources.types import Texture
from pyguara.scene.base import Scene
from pyguara.tilemap import EMPTY_GID, TileCollision, Tilemap, TilemapView

ASSETS = Path(__file__).parent / "assets"
MAP_PATH = ASSETS / "cerrado_cave.tmx"

# The layer the map author put the terrain on. Named, not indexed: a map
# with a second decorative layer should not shift what the game reads.
TERRAIN_LAYER = "terrain"

# Tiles that tell the game something rather than show it: where the player
# starts. Hidden in the file, so it is not drawn; open its eye in Tiled to edit.
MARKER_LAYER = "markers"

BACKGROUND = Color(26, 24, 32)
PLAYER_SIZE = 24

# Where the caption sits, below the 576-pixel-tall map.
CAPTION_Y = 580


class TilemapScene(Scene):
    """Shows a Tiled map, then drops a body into it."""

    def __init__(self, event_dispatcher: EventDispatcher) -> None:
        """Initialise the scene.

        Args:
            event_dispatcher: The engine's dispatcher.
        """
        super().__init__("TilemapScene", event_dispatcher)
        self.tilemap: Tilemap | None = None
        self._hazard_cells: set[Cell] = set()
        self._player: Entity | None = None

    def on_enter(self) -> None:
        """Load the map and build the world from it."""
        assert self.container is not None
        self.use_physics()

        tilemap = self.container.get(ResourceManager).load(str(MAP_PATH), Tilemap)
        self.tilemap = tilemap
        self._hazard_cells = self._cells_with(tilemap, "damage", TERRAIN_LAYER)
        self._spawn_player(self._spawn_position(tilemap))

        level = self.entity_manager.create_entity("level")
        level.add_component(TilemapView(tilemap))
        level.add_component(TileCollision(layers=(TERRAIN_LAYER,)))

    # -- Building the world from the map --

    def _spawn_player(self, position: Vector2) -> None:
        """Drop a dynamic body at `position`.

        It exists to prove the collision came from the map: it falls, and
        it lands on geometry nothing in this file described.

        Args:
            position: Where to put it.
        """
        assert self.container is not None
        texture = self.container.get(ResourceManager).load(
            str(ASSETS / "explorer.png"),
            Texture,  # type: ignore[type-abstract]
        )
        player = self.entity_manager.create_entity("player")
        player.add_component(Transform(position=position))
        player.add_component(RigidBody(body_type=BodyType.DYNAMIC, mass=1.0))
        player.add_component(Collider(dimensions=[PLAYER_SIZE, PLAYER_SIZE]))
        player.add_component(Sprite(texture=texture))
        self._player = player

    def _spawn_position(self, tilemap: Tilemap) -> Vector2:
        """Find the spawn marker, or fall back to the middle of the map.

        A fallback rather than an exception: a map someone is editing may
        not have placed the marker yet, and a demo that refuses to open is
        a worse way to find that out than a player standing in the middle.

        Args:
            tilemap: The loaded map.

        Returns:
            The spawn position in world pixels.
        """
        layer = tilemap.layers[TERRAIN_LAYER]
        for cell in self._cells_with(tilemap, "spawn", MARKER_LAYER):
            x, y = cell
            return Vector2(
                x * tilemap.tile_size + tilemap.tile_size / 2,
                y * tilemap.tile_size + tilemap.tile_size / 2,
            )
        return Vector2(
            layer.width * tilemap.tile_size / 2,
            layer.height * tilemap.tile_size / 2,
        )

    @staticmethod
    def _cells_with(tilemap: Tilemap, property_name: str, name: str) -> set[Cell]:
        """Return every cell of a layer whose tile carries a truthy property.

        The general form of "where is the spawn" and "which tiles hurt":
        the map author marks tiles, the game asks for the marks.

        Args:
            tilemap: The loaded map.
            property_name: The custom property to look for.
            name: The layer to look in.

        Returns:
            The matching cells.
        """
        layer = tilemap.layers[name]
        found: set[Cell] = set()
        for y in range(layer.height):
            for x in range(layer.width):
                gid = layer.get_tile((x, y))
                if gid == EMPTY_GID:
                    continue
                if tilemap.properties_for(gid).get(property_name):
                    found.add((x, y))
        return found

    # -- Drawing --

    def render(self, world_renderer: IRenderer, ui_renderer: UIRenderer) -> None:
        """Clear to the cave's darkness, draw the scene, and caption it.

        Args:
            world_renderer: The world renderer.
            ui_renderer: The UI renderer, for the caption.
        """
        world_renderer.clear(BACKGROUND)
        super().render(world_renderer, ui_renderer)
        if self.tilemap is None:
            return
        ui_renderer.draw_text(
            f"cerrado_cave.tmx: {len(self.tilemap.collision_rects(TERRAIN_LAYER))} "
            f"merged colliders, {len(self._hazard_cells)} hazard tiles",
            Vector2(12, CAPTION_Y),
            Color(188, 184, 196),
            14,
        )
