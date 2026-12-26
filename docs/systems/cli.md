# Command-Line Tools

`pyguara.cli` is the offline toolbox — things you run from a shell against a
project on disk, never from inside a running game. It installs one console
script:

```toml
[project.scripts]
pyguara = "pyguara.cli:main"
```

`main` is a [Click](https://click.palletsprojects.com/) group of
sub-commands:

| Command | What it does |
|---------|--------------|
| `pyguara new`    | Create a project that runs: one scene, an entry point, an assets folder. |
| `pyguara run`    | Run a game from its source, with settings for that launch. |
| `pyguara doctor` | Check that this machine can run, build and develop a game. |
| `pyguara build`  | Package a game into a standalone executable (wraps PyInstaller). |
| `pyguara dist`   | Generate per-store upload scripts, platform icons and a CI build for each system. |
| `pyguara atlas`  | Pack a folder of sprites into atlas pages + JSON metadata, optionally trimmed. |
| `pyguara sounds` | Build placeholder sound effects from a JSON recipe file, one `.wav` each. |
| `pyguara i18n`   | `check` a game's locale files against the source language. See [Localisation](localisation.md#checking-the-files). |
| `pyguara studio` | Studio's agent surface: `ops`, `mcp` and `instructions`. See [Studio](studio.md) and [Agent Integration](../guides/agent-integration.md). |

```bash
pyguara --help
pyguara --version
pyguara build --help
pyguara atlas --help
```

`build` and `atlas` exit non-zero on failure (`1` for a usage/tool error, the
PyInstaller exit code for a failed build), so they compose in scripts and CI.

---

## `pyguara new`

```bash
pyguara new my-game
cd my-game
python -m my_game
```

Creates `my-game/` and writes into it:

| File | What it is |
| --- | --- |
| `my_game/__main__.py` | The entry point: the window's title and size, then `pyguara.run(MainScene, app_name=...)` |
| `my_game/scenes.py` | One scene: a hero to move with WASD or the arrow keys, and a crate to push |
| `pyproject.toml` | The project, depending on the engine version that created it, with a `my-game` script |
| `assets/` | The hero's and the crate's pictures; the place for textures, sounds, fonts and data |
| `README.md`, `.gitignore` | How to run it, and what not to commit |
| `AGENTS.md` and its shims | What `pyguara studio instructions` writes; `--no-instructions` leaves them out |

The package is the name in lower case with hyphens as underscores. A name
that could not be imported is refused, as is one that would shadow `pyguara`
or a standard library module. So is a target directory that already has
something in it; `--directory` puts the project somewhere other than `./NAME`.

No file edits `sys.path`: `python -m my_game` runs from the project folder,
and `pip install -e .` adds a `my-game` command. The scene finds `assets/` from
its own file, so either runs from anywhere. `app_name` decides the folder in the
player's data directory where settings, saves, logs and crash reports go. Without
one, `config/`, `saves/` and `logs/` are relative to the working directory.

---

## `pyguara run`

```bash
pyguara run                                  # main.py, or the one package here
pyguara run my_game --size 960x540 --reload
pyguara run main.py --mute --seed 7 -- --level 3
```

Starts a game as `python -m my_game` or `python main.py` would, and gives it
settings for this launch only. They go through the environment
([Environment overrides](../core/configuration.md#environment-overrides)), so
they win over the game's file and its `configure`, and are never saved. What
follows `--` is the game's own.

| Option | What it sets |
|--------|--------------|
| `--backend` | `display.backend`: `wgpu` or `pygame` |
| `--size WxH` | `display.screen_width` and `screen_height` |
| `--fullscreen`, `--windowed` | `display.fullscreen` |
| `--mute` | `audio.muted` |
| `--seed N` | `debug.rng_seed` |
| `--log-level` | `debug.log_level` |
| `--profile` | `debug.enable_profiler`, the [frame profiler](../core/application.md#the-frame-profiler) |
| `--reload` | `debug.hot_reload`: assets and systems are [loaded again](dev.md) when their files change |
| `--set section.setting=value` | Any other setting, as often as needed |
| `--record-assets FILE` | Nothing: it lists what the game reads. See [below](#checking-the-assets) |

---

## `pyguara doctor`

```text
$ pyguara doctor
ok  Python             3.12.10 on Linux-6.8.0-x86_64-with-glibc2.39
ok  PyGuara            0.9.0 in /home/me/my-game/.venv/lib/python3.12/site-packages/pyguara
ok  Native extension   .../pyguara/pyguara_core_rs.abi3.so
ok  Graphics adapter   Vulkan: NVIDIA GeForce RTX 3050
ok  Desktop            WAYLAND_DISPLAY=wayland-0
--  Sound              games run silent: ALSA could not open "default"
--  PyInstaller        for pyguara build
                       -> pip install "pyguara[build]"
```

It opens the graphics adapter and the sound card, and looks for each extra and,
in a checkout of the engine, for the Rust toolchain. `--` is something only some
games or commands want. `!!` is something no game runs without, and then the
command exits with 1.

---

## `pyguara build`

Compiles a game and its assets into a distributable bundle. It takes the
script, or the package's folder:

```bash
# what `pyguara new` made, from the project's folder: dist/my_game/
pyguara build my_game

# onedir bundle (default) into dist/
pyguara build examples/guara_falcao/main.py --output dist/guara_falcao

# one self-contained file, custom name and icon
pyguara build examples/true_coral/main.py --onefile --name TrueCoral \
    --icon examples/true_coral/assets/icon.ico
```

### How it runs

`build` shells out to PyInstaller **through the current interpreter** —
`python -m PyInstaller …`, not a bare `pyinstaller` on `PATH` — so it works
inside a `uv`/venv install where the console script may not be exported.
`import PyInstaller` failing prints an install hint and exits `1`; you need
the `build` extra:

```bash
uv sync --extra build      # or: pip install -e .[build]
```

### Asset bundling

With no `-a/--assets`, `build` looks next to the entry script, or next to the
package, for a folder named `assets`, `resources`, or `data` (capitalised or
not) and bundles the first it finds, and `locales` if there is one. Pass `-a` one
or more times to be explicit.

A folder keeps its place in the project: one at `data/levels` beside the
script is at `data/levels` in the bundle, so a path the code builds from
`Path(__file__)` is right in both. A folder from outside the project goes in under
its own name.

A default set of hidden imports (the native extension, `numpy`, `PIL`,
`msgpack`, and `pygame` where it is installed) is always passed so the frozen
build finds the engine's backends; add project-specific ones with
`--hidden-import`. `pyguara.studio` is left out; `--with-studio` keeps it.

### Checking the assets

A file the bundle leaves out is an error only when the game asks for it, which
may be hours in. So play with recording on, and commit the list:

```bash
pyguara run --record-assets assets.txt
pyguara build my_game --check-assets assets.txt
```

Each recorded run adds the assets it read to the list, and drops those that no
longer exist. The build then stops, before it does any work, if one of them
would not be where the game looks for it. Capital letters count, as they do on
a player's Linux and in a pack. The list names what was read through
`pyguara.assets` and the engine's loaders; a plain `open()` is not seen.

Recording also warns of files read by a path relative to the working directory.
A built game is not started in the project's folder, so those will be missing
whatever the bundle holds.

### What the build knows about itself

```python
info = pyguara.build_info()      # None when run from source
if info is not None:
    label.set_text(f"v{info}")   # v1.4.0 (3f2a91c)
```

`build_info()` gives the `name`, `version`, `commit`, whether tracked files were
`modified` since it, the time it was `built` and the `engine` version. The
version is `--game-version`, else `[project].version` in the nearest
`pyproject.toml`. A crash report has it too. `SOURCE_DATE_EPOCH` fixes the time,
for a build that must come out the same twice.

### One file, and its start

`--onefile` unpacks the whole bundle into a temporary folder at **every**
start, so the player waits with nothing on the screen: 0.6 s for an empty game on
the machine in [Performance](../guides/performance.md#starting-a-built-game), and
more with more assets or a virus scanner. Prefer the default folder where a store
or an installer delivers the game. Where it must be one file, show something:

```bash
pyguara build my_game --onefile --splash assets/title.png
```

The picture is up while the bundle unpacks and the engine starts, and the
application closes it once the first frame is drawn. PyInstaller draws it with
Tk, so the Python that builds needs Tk as a library: one from python.org has it,
Debian and Ubuntu have it in `python3-tk`, and one that uv installed does not. On
macOS there is no splash, and the option is ignored with a note.

### Asset packs

`--pack` bakes the asset folders (auto-detected or given with `-a`) into one
file, `<name>.pak`, and bundles that instead of the folders. An install then
holds one asset file rather than hundreds:

```bash
pyguara build main.py --pack
```

- Each folder keeps its place inside the pack (`assets/sprites/hero.png`),
  the path `--add-data` would have given the loose file. Paths the game's
  code builds, such as `Path(__file__).parent / "assets" / ...`, find it
  unchanged.
- **The frozen game mounts every `.pak` in its bundle on its first asset
  read**, through `pyguara.assets`. There is nothing to call. Run from
  source, nothing is mounted and the loose files are read.
- Already-compressed files (PNG, JPEG, OGG, MP3, FLAC) are stored as they
  are; everything else is deflated. Hidden files and `__pycache__` are left
  out; `.meta` sidecars are kept.
- The pack is reproducible: the same folders bake to the same bytes.
- A game's own file reads must go through `pyguara.assets` too
  (`assets.read_text(path)` rather than `open(path)`), or they will not find
  packed files. See `docs/systems/resources.md`, "Packed assets".

### Crash reports

A build is `--windowed` by default, so it has no console: an unhandled
exception closes the window and the player sees nothing else. A game started
with `pyguara.run(..., app_name=...)`, as one made by `pyguara new` is, has a
crash reporter. One that builds its own application installs it first thing in
the entry script, so a failure at startup is caught too:

```python
from pyguara.crash import install_crash_reporter

install_crash_reporter("Guara & Falcao")
app = create_application()
```

A crash then writes `crash-<date>-<time>-<pid>.txt` under `crashes/` in
the player's data directory: `~/.local/share/<game>` on Linux, under
`%LOCALAPPDATA%` on Windows, `~/Library/Application Support/<game>` on
macOS. It holds the traceback, the pyguara and Python versions, the
platform, whether the build is frozen, the native extension, the renderer and
the GPU, and anything the game added with `pyguara.crash.note(key, value)`,
such as the level. The newest 20 are kept. Where there is a console, the
report's path is printed and the traceback still follows.

Where there is none -- a frozen build not started from a terminal -- the
player is also shown a dialog with the error's message and the report's
path: a message box on Windows, an alert through `osascript` on macOS,
and `zenity` or `kdialog` on Linux when either is installed (otherwise
nothing is shown). `install_crash_reporter(..., dialog=True)` or `False`
overrides that.

Ctrl+C is not a crash, and an exception in a background thread, which does not
end the program, is not reported. A report contains paths from the player's
machine, home directory included, so it is theirs to send.

### A machine with no usable GPU

The default renderer stops at startup with `NoGraphicsAdapterError`,
which the reporter shows the player as above. The engine never switches
renderer by itself, because the software renderer has no lighting or
post-processing. A game that accepts the difference turns on the
fallback, and ships the software renderer by building in an environment
with the `pyguara[pygame]` extra installed (`pyguara build` bundles
pygame whenever it is importable):

```python
def configure(config: GameConfig) -> None:
    config.display.software_fallback = True
```

or `"software_fallback": true` under `display` in the config file. With
it on and no GPU, the game starts on `pygame`, logs a warning, and notes
the switch in any later crash report.

### Options

| Option | Default | Notes |
|--------|---------|-------|
| `-o, --output` | `dist/` | Bundle destination. |
| `-n, --name` | the script's or package's | Executable / bundle name. |
| `--onefile / --onedir` | `--onedir` | Single file vs. a directory. |
| `--windowed / --console` | `--windowed` | Hide the OS console on launch. |
| `--icon` | — | Any format Pillow reads; converted to the host's. |
| `--bundle-id` | — | macOS bundle identifier, e.g. `com.studio.game`. |
| `--game-version` | `pyproject.toml`'s | The game's version: `pyguara.build_info()`, and the Windows file details. |
| `--company` | — | Company name in the Windows file details. |
| `--copyright` | — | Copyright line in the Windows file details. |
| `-a, --assets` | auto-detect | Repeatable. Asset directories to bundle. |
| `--add-data` | — | Repeatable. Raw `src<sep>dst` PyInstaller spec; a relative `src` is read from the current folder. |
| `--hidden-import` | — | Repeatable. Extra modules to force-include. |
| `--clean` | off | Wipe the PyInstaller cache first. |
| `--debug` | off | `--debug=all`. |
| `--pack` | off | Bake the asset folders into one `<name>.pak` instead of bundling them loose. |
| `--check-assets` | — | Refuse a build without an asset on this list. |
| `--splash` | — | A picture to show until the first frame. Not on macOS. |
| `--with-studio` | off | Keep `pyguara.studio` in the build. |
| `--dry-run` | off | Print the PyInstaller command and stop. Writes nothing. |

### Windows file details

A Windows `.exe` carries a version resource, which Explorer shows on the
file's Details tab and Task Manager uses for its name: product name,
description, file and product version, company and copyright. `pyguara
build` writes it from `--name`, the version and the two optional flags.
The version is `--game-version`, else `[project].version` in the nearest
`pyproject.toml` above the entry script, which a `pyguara new` project
has. With neither, the build says so and the `.exe` has no details;
`--company` or `--copyright` with no version is an error rather than
dropped. Windows stores four 16-bit numbers, taken from the release part
(`1.4.0rc2` is 1.4.0.0); the text fields keep the whole string.

Everything a build writes besides the bundle goes in
`<output>/.pyguara-build`: PyInstaller's work files and `.spec`, the pack,
the converted icon and the version resource. It is deleted after a
successful build, and kept after a failed one, for PyInstaller's logs,
until the next. Nothing else in `--output` is deleted. The reported `Output:` path
points at the executable — for `--onedir` that is
`<output>/<name>/<name>[.exe]`, one level inside the bundle directory.

### Icons

`--icon` takes **any image Pillow can read**, and converts it to the format
the host toolchain needs — `.ico` on Windows, `.icns` on macOS, `.png`
elsewhere — into the PyInstaller work directory, not the shipped bundle.
This matters because PyInstaller converts nothing and **fails** on
Windows given a `.png`, so a project with one `logo.png` could not be
built there. Pass an already-correct file and it is used untouched.

PyInstaller cannot cross-compile, so "the host" and "the target" are the
same thing: a Windows `.exe` is built on Windows.
[`pyguara dist github`](#pyguara-dist-github) has GitHub do it on each system.
`pyguara dist icons`
writes all three formats at once if you want them committed.

Use `--dry-run` to see exactly what would be executed without needing
PyInstaller installed:

```bash
pyguara build main.py --onefile --dry-run
```

---

## `pyguara dist`

Generates the per-store scripts that take a built game to players. It
**writes files and never uploads**: that needs `steamcmd` or `butler`, a
store account, and for Steam a Steam Guard code, none of which belongs
inside a game engine.

```bash
pyguara dist icons logo.png --out build/icons
pyguara dist steam --app-id 480 --depot-id 481 --content dist/MyGame
pyguara dist itch --target studio/my-game --content dist/MyGame --version 0.1.0
pyguara dist github my_game --name MyGame -- --pack
```

### `pyguara dist icons`

Writes `icon.ico` (multi-size: 16, 32, 48, 64, 128, 256 — Windows picks
one per context, and a single-size file is a blurry taskbar icon),
`icon.icns` and `icon.png` from one source image. Sizes larger than the
source are skipped rather than upscaled.

### `pyguara dist steam`

Writes a content-builder script set into `--out` (default `dist/steam/`):

| file | what it is |
| --- | --- |
| `scripts/app_build_<appid>.vdf` | the build: which depots, which branch |
| `scripts/depot_build_<depotid>.vdf` | the depot: which files go in it |
| `upload.sh` / `upload.bat` | `steamcmd +run_app_build` around the above |
| `dev/steam_appid.txt` | **development only** — see below |
| `README.md` | the manual steps, including Steam Guard |

Two defaults are deliberate. `Preview` is `1`, because a wrong
`ContentRoot` produces a completely successful build of the wrong files
and the only sign is the file list. `SetLive` is **empty**, because naming
a branch there publishes to customers the moment the upload finishes.
`--no-preview` and `--branch` change them. `--description` is what Steamworks
shows for the build, and `--build-output` is where `steamcmd` keeps its logs.

A game with online play over Steam needs Valve's `steam_api` library beside its
executable, which the engine cannot ship. `--steam-api` copies it there, from the
Steamworks SDK's `redistributable_bin`.

**`steam_appid.txt` is never put in the content root**, and the depot
script excludes it by name as well. It overrides the App ID Steam supplies
*and* makes `SteamAPI_RestartAppIfNecessary` return false, so a customer
who launches the executable directly plays with no Steam client attached —
no overlay, no achievements, no cloud saves, and no error. Copy it next to
the executable while testing locally only.

A value that holds a double quote or a line break is refused: the
scripts' format has no way to write either inside a string. Backslashes
are written as they are, as Steam reads them.

One known uncertainty, stated in the generated README too: the depot
script's root key is `DepotBuildConfig`, which is what the SDK's bundled
samples and working upload pipelines use, while Valve's documentation page
spells the same block `DepotBuild`. If `steamcmd` rejects the file, diff
it against `sdk/tools/ContentBuilder/scripts` and trust those.

### `pyguara dist itch`

Writes `push.sh` wrapping `butler push <dir> user/game:channel`. Every
value is quoted for the shell, so a space or a `$` in a folder or a version
is only a character; a line break is refused.

The channel name is not cosmetic: itch.io reads it to decide which
platform an upload is for, and one naming no platform is tagged for none
and offered to nobody — while butler reports success. So a channel that
matches none of `win`, `windows`, `mac`, `osx`, `linux`, `android` is
**refused**, with the list in the error. Several in one name is fine, as
butler's own example `win-linux-mac-stable` shows. With no `--channel`,
the host platform's name is used.

### `pyguara dist github`

Writes `.github/workflows/build-game.yml`, which builds the game on Windows, macOS
and Linux when a tag such as `v1.0.0` is pushed, or by hand, and leaves a
download for each. Run it in the project's folder. What follows `--` goes to
`pyguara build`.

- It installs the project from its `pyproject.toml`, else `requirements.txt`, with
  `pyguara[build]`.
- The macOS and Linux downloads are `.tar.gz`: GitHub's own archives lose the
  permission that makes the program runnable.
- Linux builds on Ubuntu 22.04, so the game runs on that and anything newer.
- The macOS build is for Apple silicon, and unsigned: macOS warns the player until
  you sign it with an Apple developer account.

The file is yours to edit. `--force` writes over it.

---

## `pyguara atlas`

Packs every image in a directory into atlas pages, and writes JSON metadata
the engine's `ResourceManager.load_atlas` reads back. Sprites are sorted
tallest first and packed with a skyline: each drops to where its top lands
lowest, then leftmost, on the first page with room.

```bash
pyguara atlas -i assets/sprites/ -o build/atlas.png -m build/atlas.json
pyguara atlas -i assets/sprites/ -o build/atlas.png -s 4096 -p 4
pyguara atlas -i assets/sprites/ -o build/atlas.png -m build/atlas.json \
  -s 2048x1024 --trim --fit pot
```

Supported inputs: `.png`, `.jpg`, `.jpeg`, `.bmp`, `.tga` (non-`RGBA` images
are converted). Subfolders are included, and a sprite is named by its
path below `-i` without the extension: `enemies/goblin.png` is the region
`enemies/goblin`. `--flat` takes only the top folder. Files and folders
whose names start with a dot are skipped.

### Options

| Option | Default | Notes |
|--------|---------|-------|
| `-i, --input` | *(required)* | Directory of source sprites. |
| `-o, --output` | *(required)* | Atlas PNG path. |
| `-m, --metadata` | — | JSON metadata path. Omit to skip. |
| `-s, --size` | `2048` | Largest page: `2048` is square, `2048x1024` is not. |
| `-p, --padding` | `2` | Gutter around each sprite. |
| `--extrude` | `1` | How much of the gutter repeats the sprite's edge pixels, against the seams a scaled or turned sprite shows when it blends with empty space. Never more than `--padding`; `0` leaves the gutter transparent. |
| `--trim` | off | Cut each sprite's fully transparent border off before packing. |
| `--recursive/--flat` | recursive | Include subfolders, naming sprites by path. |
| `--packer` | `skyline` | `skyline` packs mixed sizes densest; `shelf` lays rows as tall as their first sprite, as older versions did. Measured in `docs/guides/performance.md`. |
| `--rotate` | off | Turn a sprite on its side where that packs denser. See below. |
| `--incremental` | off | Skip the build when nothing it reads has changed since the one `-m` records. Needs `-m`. |
| `--watch` | off | Build, then rebuild on every change under `-i` until Ctrl+C. Needs `-m`. |
| `--fit` | `fixed` | Page size: `fixed` is the full `--size`, `tight` crops to what the page holds, `pot` crops and rounds each side up to a power of two, never past `--size`. |

### Trimming

With `--trim`, a sprite that is mostly transparent border takes only its
opaque part's room. The region's `width` and `height` are the kept part,
`original_size` is the source image, and `offset` is where the kept part
sat in it. A wholly transparent image keeps one transparent pixel. At run
time `AtlasRegion.trimmed` says whether a region was cut, and
`AtlasRegion.center_offset` is what to add to a centred draw position so
the region lands where the whole image would have. Off by default, because
trimming changes each region's size, and code that draws a region at its
rect's size would draw it smaller. A `Sprite` showing `Atlas.image(name)` does
all of this itself.

### Rotating

With `--rotate`, the skyline may lay a sprite on its side, turned a quarter
clockwise. Its region then has `rotated`, and its `width` and `height` are
those of the area on the page; `AtlasRegion.size` is the sprite's own. A
`Sprite` or a `TableView` turns it back, so nothing else changes for them.

Anything else that draws a region by its `rect`, such as a widget, would show
it lying down. That is why it is off by default: keep a UI's images in an
atlas of their own. A nine-slice sprite is never turned. `--packer shelf`
cannot rotate.

### Pivots, nine-slices and spritesheets

A sprite's `.meta` sidecar (`hero.png.meta`, the file the resource loaders
read) adds to its region:

```json
{ "pivot": [8, 22] }
{ "nine_slice": [4, 6, 4, 6] }
{ "type": "spritesheet", "frame_width": 16, "frame_height": 16,
  "margin": 0, "spacing": 1, "frame_count": 6, "pivot": [8, 15] }
```

- `pivot` is in pixels from the source image's top-left, so it holds with
  or without `--trim`.
- `nine_slice` is `[left, top, right, bottom]`. A nine-slice sprite is
  never trimmed or turned, since its insets are measured from its edges.
- A spritesheet is cut row by row, as `SpriteSheet.slice_grid` cuts it, and
  each frame is a region of its own: `goblin/walk/0`, `goblin/walk/1` and so
  on. `sequences` in the metadata lists them in order, and
  `Atlas.frames("goblin/walk")` returns them. Its `pivot` and `nine_slice`
  apply to each frame.

A sidecar that is not JSON, names a type other than `texture` or
`spritesheet`, has a field its type does not, or gives a pivot, insets or
grid that cannot apply, stops the build with the file named.

### Rebuilding only on change

`--incremental` hashes the bytes of every file under `-i` (sidecars too),
the generator's settings and the engine version, and records the hash in
the metadata as `source_hash`. The next run with the same hash, and every
page still on disk, prints "Atlas is up to date" and writes nothing.
File times are not hashed, so a fresh checkout of the same sprites skips
too, which is what a game's `Makefile` or CI step wants.

`--watch` builds that way, then polls `-i` twice a second and rebuilds once
the folder has held still for a poll, so a save that writes several files
rebuilds once. It sees added and deleted files as well as edited ones. A
build that fails, say from a name collision mid-rename, is reported and
the watch carries on; the next save that fixes it rebuilds. The atlas's own
output is never a change, even written inside `-i`.

```bash
pyguara atlas -i assets/sprites -o build/atlas.png -m build/atlas.json --watch
```

### Pages

Sprites that overflow a page go on the next one. Page 0 is the `-o` file,
and later pages sit beside it as `atlas_1.png`, `atlas_2.png` and so on.
Several pages need `-m`, since only the metadata says which page holds a
sprite. Without it, an overflow is an error. `load_atlas(path, metadata)`
loads every page: `Atlas.pages` lists them, page 0 is `Atlas.texture`, and
`Atlas.texture_of(name)` is the one a region is on. Rerunning into the
sprite folder ingests none of the previous run's pages, and deletes a page
the new run no longer needs.

### Metadata shape

```json
{
  "atlas_size": [2048, 2048],
  "padding": 2,
  "sprite_count": 3,
  "pages": [
    { "image": "atlas.png", "size": [2048, 2048] },
    { "image": "atlas_1.png", "size": [2048, 2048] }
  ],
  "regions": {
    "player": { "x": 2, "y": 2, "width": 40, "height": 58,
                "original_size": [64, 64], "offset": [12, 6], "page": 0,
                "pivot": [32.0, 60.0] }
  },
  "sequences": { "goblin/walk": ["goblin/walk/0", "goblin/walk/1"] }
}
```

A region's name is the source's path below `-i`, **without extension**,
with `/` between folders on every platform. `pivot`, `nine_slice` and
`sequences` appear only when a sidecar gave them, and `rotated` only on a
region that is. `sprite_count` always equals
`len(regions)`. `atlas_size` is page 0's size. Metadata
without `pages`, `offset` or `page`, as older versions wrote it, loads as
one untrimmed page. A page `image` must be a bare file name; a path is
refused, since the metadata travels with the game's assets.

### Failures are loud

The generator refuses ambiguous or impossible input rather than producing a
subtly wrong atlas:

- **Name collision.** `hero.png` and `hero.jpg` in the same folder both want
  the region name `hero`. This raises `ValueError` naming the offending
  files — rename or remove one.
- **Sprite doesn't fit.** A sprite larger than `--size` in *either*
  dimension (plus padding) raises, because no page could hold it. Increase
  `--size` or shrink the sprite.
- **Output inside the input.** `generate()` excludes the resolved `-o`/`-m`
  paths from its own scan, so re-running with the atlas written back into the
  sprite folder does not ingest the previous atlas. Still cleaner to keep
  build output in its own directory.

### Two ways to invoke it

`pyguara atlas …` and `python -m pyguara.cli.atlas_generator …` run the same
Click command with the same options — the module entry point delegates
straight to it.

---

## `pyguara sounds`

Builds placeholder sound effects, so a game has audio to wire up before
it has real assets.

```bash
pyguara sounds data/sounds.json assets/audio/
pyguara sounds data/sounds.json assets/audio/ --seed 7
```

`RECIPES` is a JSON object mapping each sound's name to its recipe: a tree
of tones, noise and envelopes, in the format `pyguara.audio.placeholder`
documents. Every recipe is checked before anything is written, and a bad
one fails the command without leaving a partial set behind. `--seed` is
shared by every sound; change it to reroll their noise.

---

## `pyguara studio`

| Command | What it does |
| --- | --- |
| `pyguara studio ops` | Serves Studio's operations as JSON lines on stdin and stdout |
| `pyguara studio mcp` | Serves the same over the Model Context Protocol; needs the `studio` extra |
| `pyguara studio instructions` | Writes `AGENTS.md` and the files that import it |

`ops` and `mcp` share their options: `--project` (the folder to work in),
`--scene` (a save to open), `--register` (a module with the game's own
components), `--mode` (`auto`, `ask` or `plan`) and `--journal`.
`instructions` takes `--check`, `--dry-run`, `--no-shims` and `--summary`. See
[Studio](studio.md#the-servers) and
[Agent Integration](../guides/agent-integration.md).
