# PyGuara

A code-first 2D game engine. Games are written in Python 3.12+; the
renderer, window, input, audio and the hot paths are a Rust extension
that ships inside the package.

[![CI](https://github.com/Wedeueis/pyguara/actions/workflows/ci.yml/badge.svg)](https://github.com/Wedeueis/pyguara/actions/workflows/ci.yml)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![License](https://img.shields.io/github/license/Wedeueis/pyguara)](LICENSE)

> **Status: alpha, 0.9.0.** It runs a real game in development, and its
> APIs still change between versions.

## What it is

Most Python game libraries give you a window and a loop and leave the
engine to you. PyGuara is the engine: an Entity-Component-System world,
scenes, a fixed-step loop, and the subsystems a 2D game needs, each
behind a protocol so a backend can be replaced without touching game
code.

It is built for desktop games: Windows, Linux and macOS. There is no
web, mobile or console target.

## What is in it

| | |
| --- | --- |
| **Core** | ECS with indexed, deterministically ordered queries; components are data-only and the engine enforces it. Scenes with their own world. A fixed-step loop with interpolated rendering. An event bus and a service container |
| **Rendering** | A GPU renderer on [wgpu](https://wgpu.rs) (DX12, Metal, Vulkan, GL): sprite batching, a render graph, 2D lights that cast soft shadows, post-processing, sprite materials in WGSL. A software renderer on pygame-ce is kept as the reference the GPU one is tested against |
| **Platform** | Window and input on winit, gamepads on gilrs, image decoding and hinted text in Rust. The wgpu path runs without pygame |
| **Audio** | A native mixer: buses, pitch, sample-exact loop regions, streamed music with fades |
| **Physics** | Rigid bodies with box, circle, capsule and polygon shapes, joints, triggers and queries on Rapier, a world per scene, plus a swept character mover that walks slopes |
| **Gameplay** | State machines, behaviour trees, steering, flocking, A*, flow fields and navmesh. Tweens, animation state machines, coroutines. Tilemaps from Tiled and LDtk, drawn, solid and reloaded as you edit them. Prefabs, save files, replays, localisation |
| **UI** | Mouse, keyboard and gamepad navigation, sharp at any window size. A layout engine, a widget set, a declarative builder, themes, rich text |
| **Kits** | Building blocks to copy and change: action combat, top-down and platformer movement, projectiles, loot, progression, procedural generation |
| **Multiplayer** | Opt-in. An encrypted transport on a Rust thread, replication, client prediction, and hosting through Steam's relay |
| **Tooling** | PyGuara Studio, an editor over a running game, with the same operations exposed to coding agents. `pyguara run` with hot reload, `pyguara build` for a standalone executable with packed assets, `pyguara dist` for Steam and itch layouts, crash reports, an Aseprite importer |

**Measured, not claimed.** Every performance number, including the cases
where native code is slower, is in
[docs/guides/performance.md](docs/guides/performance.md).

## Install

```bash
pip install pyguara
```

Python 3.12 or newer. The wheels for Linux (x86_64, aarch64), macOS
(x86_64, arm64) and Windows (x64) carry the compiled extension, so no
toolchain is needed.

### A new project

```bash
pyguara new my-game
cd my-game
python -m my_game
```

`pyguara new` writes a package with one scene to walk around in, an entry
point, a `pyproject.toml`, an assets folder and an `AGENTS.md` for coding
agents.

### From source

To work on the engine or run the demos. You need
[uv](https://docs.astral.sh/uv/) and a stable Rust toolchain
([rustup](https://rustup.rs)), because the install compiles the extension.

```bash
git clone https://github.com/Wedeueis/pyguara
cd pyguara
uv sync
```

On Linux, gamepad support also needs udev's headers:

```bash
sudo apt install libudev-dev pkg-config
```

Under WSLg the window opens on X11, because WSLg's Wayland draws the
window's frame as a garbage band. X11 keyboard input needs
`sudo apt install libxkbcommon-x11-0`. Without it the window stays on
Wayland and the log says so. `PYGUARA_WINDOW_SYSTEM=x11` or `wayland`
chooses the window system on any Linux.

## A first scene

```python
from pyguara import (
    BodyType,
    Collider,
    Color,
    RigidBody,
    Scene,
    Transform,
    Vector2,
    run,
)


class Game(Scene):
    def on_enter(self) -> None:
        self.use_physics(gravity=Vector2(0, 900))
        floor = self.entity_manager.create_entity("floor")
        floor.add_component(Transform(position=Vector2(400, 560), rotation=0.05))
        floor.add_component(RigidBody(body_type=BodyType.STATIC))
        floor.add_component(Collider.box(760, 40))

        self.ball = self.entity_manager.create_entity("ball")
        self.ball.add_component(Transform(position=Vector2(120, 80)))
        self.ball.add_component(RigidBody())
        self.ball.add_component(Collider.circle(24))

    def render(self, world_renderer, ui_renderer) -> None:
        world_renderer.clear(Color(20, 24, 32))
        super().render(world_renderer, ui_renderer)  # sprites, maps and lights
        ball = self.ball.get_component(Transform)
        world_renderer.draw_circle(ball.position, 24, Color(240, 180, 60))
        world_renderer.draw_line(
            Vector2(20, 520), Vector2(780, 558), Color(120, 130, 150), 4
        )


run(Game)
```

Save it as a file and run it with `python your_file.py`. Give an entity a
`Sprite` instead and nothing needs drawing by hand: it is drawn where its body
is, turned with it, lit, and smooth at any refresh rate.
[examples/lantern](examples/lantern/scenes.py) is a small whole game that way.

## See it run

`examples/` holds a small game, seven tutorial modules, nine larger demos and
a networking demo.
[examples/README.md](examples/README.md) lists them.

```bash
make run DEMO=lantern            # a crypt, a lantern and its shadows
make run DEMO=guara_falcao       # a platformer
make run DEMO=correicao          # 10,000 ants
make run DEMO=boitata            # 10,000 embers, each with rules of its own
uv run python tools/studio_demo.py   # a demo with Studio attached
```

## Good to know before you start

- **It needs a GPU by default.** The default renderer is wgpu; on a
  machine with no usable GPU, startup stops and says so. Set
  `display.backend` to `pygame` for the software renderer, which runs
  anywhere but has no lighting or post-processing, or
  `display.software_fallback` to use it only where there is no GPU.
  pygame is not installed by default: `pip install 'pyguara[pygame]'`.
- **Where it has been run.** CI runs the whole suite on Linux and Windows
  for every pull request, and on macOS and Python 3.13 for every merge, the
  wgpu renderer included, on a software GPU where there is no real one. The
  wgpu renderer, native audio, gamepads and Steam have been run by hand on
  Windows; two players over Steam have not yet
  ([#402](https://github.com/Wedeueis/pyguara/issues/402)). Nobody has played
  a game on macOS yet.
- **Not here:** skeletal animation, 3D, visual scripting, and a tile editor.
  Maps come from Tiled or LDtk.

[The roadmap](project/backlog/active/engine_completion_roadmap.md) says
what is left and in what order.

## Documentation

- [Onboarding](docs/guides/ONBOARDING.md) and
  [Zero to Hero](docs/guides/zero_to_hero.md), a tutorial through the
  modules in `examples/`
- [Architecture](docs/core/architecture.md), then the pages under
  `docs/core/` and `docs/systems/`
- [Rendering](docs/graphics/rendering.md),
  [Networking](docs/systems/networking.md),
  [Studio](docs/systems/studio.md)
- [Decision records](docs/adr/): why the engine is shaped the way it is

`make docs-serve` builds the site locally.

## Working on the engine

```bash
uv sync --all-extras
uv run pytest && uv run ruff check . && uv run mypy
```

`--all-extras` adds the test and lint tools, which a plain `uv sync` does
not install. All three checks must pass. `make native` rebuilds the Rust extension after an
edit. [AGENTS.md](AGENTS.md) has the rules for contributors, human or
otherwise.

## License

MIT. See [LICENSE](LICENSE).

Developed by **Wedeueis Braz**.
