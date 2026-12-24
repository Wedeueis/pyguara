# Boitatá

The *boitatá* is a serpent of fire that crosses the fields at night, all eyes
and flame. José de Anchieta wrote about it in 1560. Here a cururu toad has the
bad luck to be out in the field it crosses.

## What it is for

Boitatá shows and measures the columnar `Table` (ADR 0014): thousands of things
that are simple, but whose rules are the game's own. Particles have no rules,
and a `Swarm` has only its own, so neither could do this.

- **Four kinds in one table.** An ember drifts, sways or hunts the toad. Cooled,
  the same row becomes a firefly and flies to the toad to be eaten.
- **They touch things.** Embers bounce off 90 stones, burn the toad, and are
  cooled by its croak and by a torch.
- **One of them can matter.** The toad's tongue catches the nearest ember, which
  becomes an entity it swings around as a torch, then throws back.
- **It plays itself** until a key is pressed, on a fixed seed, so a capture and
  a measurement see the same night.

`--embers` sets how many. What a frame costs is in
`docs/guides/performance.md`.

## How it plays

- **WASD or the arrows** move the toad.
- **The croak:** every 1.6 seconds, embers within 130 pixels turn to fireflies.
- **Space** is the tongue. The torch lasts three seconds, and cools what it
  touches.
- The counts of fireflies eaten and of burns are the score. There is no end.

## How it is built

| Piece | Where | What it does |
| --- | --- | --- |
| `Ember` | `components.py` | One row; a component while it is a torch |
| `SerpentSystem` | `systems.py` | Winds the serpent, and spits embers to keep the air full |
| `EmberSystem` | `systems.py` | Every rule of the embers. No loop visits them |
| `TorchSet` | `systems.py` | Catches, swings and throws back one ember |
| `ToadSystem` | `systems.py` | The keys, or a loop of its own |
| `NightScene` | `scenes.py` | Makes the entities and the view, and draws the counts |

The toad, the serpent's 26 segments and the stones are entities with a
`Transform` and a `Sprite`. The scene draws them and the table together.

## Art

`make_art.py` draws every image and writes the PNGs in `assets/`:

    uv run python -m examples.boitata.make_art
