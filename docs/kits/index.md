# Kits

`pyguara/kits/` is the **opt-in layer**. Core is what every game needs; a kit is
a genre's vocabulary, packaged so a game that wants it can import it and a game
that doesn't never pays for it. Nothing in core imports a kit, and nothing in a
kit registers itself.

| Kit | What it gives |
| --- | --- |
| `action_combat` | `Health` and `apply_damage()`, `Hitbox` and `Hurtbox`, and active frames driven by an animation |
| `echolocation` | Pulses that reveal the world, what hides from them, and how long it is remembered |
| `effects` | Effects with a duration and a stacking rule: buffs, items, equipment |
| `loot` | Drop tables and rarity rolls |
| `pack` | A pack of agents that share a blackboard: roles, commands, flanking, retreat |
| `platformer_movement` | Coyote time, jump buffer, wall slide and wall jump. See [Character Movement](../physics/character-movement.md) |
| `procgen` | Dungeons by BSP, tiles by WFC, graphs, Poisson-disc spots, and placement under rules |
| `progression` | [Experience, levels, upgrade offers and the pickup magnet](progression.md) |
| `projectiles` | Pooled shots checked against the `SpatialHash`, stopped by walls |
| `spawn` | A director for waves and continuous pressure |
| `stats` | Stats with modifiers, damage types, resistance and mitigation |
| `topdown_movement` | Movement in any direction, actors that keep apart, and directional animation |
| `trail` | A chain of grid cells that follows a head and can meet itself |

Kits stand alone, except the ones about combat: `action_combat` uses `stats`,
and `projectiles` uses both. Anything else goes through an event or a callable
that the game supplies.

Each kit's own docstrings are its reference; `progression` has a page as well.
The capstone demos under `examples/` use all of them but `procgen`.
