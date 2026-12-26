# Resource Management

The `ResourceManager` (`pyguara.resources`) is the central asset hub: one
cache, one place that knows how to turn a file path into a typed engine
object.

```python
from pyguara.resources import ResourceManager, Texture

manager = self.container.get(ResourceManager)   # in a scene
hero = manager.load("assets/chars/hero.png", Texture)
```

## Loading and caching

`load(path_or_name, resource_type)` resolves the path, returns the cached
instance on a hit, or runs the registered loader on a miss and caches the
result. It is type-safe: asking for a `Texture` when the file loaded as an
`AudioClip` raises `TypeError` immediately (on the miss *and* on a later
cache hit with a mismatched type).

Loaders are registered per extension (the **Strategy pattern**). The
bootstrap wires:

| Loader | Extensions | Produces |
| --- | --- | --- |
| `JsonLoader` | `.json`, `.manifest`, `.config` | `DataResource` |
| `PygameImageLoader` (pygame backend) / `NativeImageLoader` (wgpu, decoded in Rust) | `.png`, `.jpg`, `.jpeg`, `.bmp`, `.tga` | `Texture` (`PygameTexture` / `ImageTexture`) |
| `NativeSoundLoader` (native mixer, the default) / `PygameSoundLoader` (`audio.backend: pygame`) | `.wav`, `.ogg`, `.mp3`, and `.flac` on the native mixer | `AudioClip` |
| `PrefabLoader` | `.prefab`, `.prefab.json`, `.prefab.yaml`, `.prefab.yml` | `PrefabData` (see [Prefabs](prefabs.md)) |
| `TilemapLoader` | `.tmx`, `.ldtk` | `Tilemap` (see [Tilemaps](../graphics/tilemaps.md)) |
| `FontLoader` | `.ttf`, `.otf` | `Font` (see [Fonts](#fonts)) |
| `TextLoader` | `.vert`, `.frag`, `.geom`, `.comp`, `.glsl` | `TextResource` |
| `BlobLoader` | `.bin`, `.dat` | `BlobResource` |

Registering a second loader for an extension logs a warning and wins.

## Naming: `index_directory`

`index_directory(root)` scans a tree and lets you load an asset by its bare
name instead of its full path:

```python
manager.index_directory("assets")
hero = manager.load("hero", Texture)          # -> assets/chars/hero.png
```

Both the stem (`hero`) and the full filename (`hero.png`) are indexed. A name
two files have is **ambiguous** and names neither: `hero.png` for
`chars/hero.png` and `fx/hero.png`, or `hero` for `hero.png` and `hero.wav`.
A warning gives both paths, and loading it raises `AmbiguousResourceError`,
which lists every file that has it. Load one of them by its path.

A path has one cache key however it is spelled: `./assets//hero.png` is
`assets/hero.png`, with forward slashes on every platform. A relative and an
absolute path to the same file are two keys, so use one kind throughout.

## Lifecycle: reference counting

A `load()` is a cache *get*, not a claim. The resource enters the cache
**unpinned** (reference count 0), and a repeated `load()` of the same asset
does not change that.

| Call | Effect |
| --- | --- |
| `acquire(name)` | +1. Pin the resource so `unload_unused()` cannot evict it. |
| `release(name)` | −1. Must balance an `acquire()`. Dropping to 0 evicts immediately. Releasing something at 0 raises `ValueError`. |
| `unload_unused()` | Evict every resource at count 0. Call it between scenes. Returns the count freed. |
| `unload(name, force=True)` | Evict now, whatever the count. |
| `unload(name)` | Decrement like `release()`, but tolerant: a no-op if the name is unknown. |

`acquire()` / `release()` on an unloaded name raise `KeyError`.

A scene does not need any of it. `Scene.load()` holds what it loads until the
scene exits, together with what that loaded, such as a map's images:

```python
def on_enter(self) -> None:
    hero = self.load("assets/chars/hero.png")            # a Texture
    level = self.load("assets/levels/cave.tmx", Tilemap)
```

What the next scene also loads this way is kept, not read again. An asset
loaded straight from the `ResourceManager`, by a prefab or by an
`AudioSource`, stays cached until `unload_unused()`.

## Dependencies

A resource loaded while another is loading is that one's **dependency**:
an atlas depends on its page textures, and a loader that calls `load()`
for the files it names depends on each of them. The manager records this
by itself.

- **A dependency stays cached while a dependent is.** `release()` to 0,
  `unload()`, `unload_unused()` and the cache budget all leave it alone.
  `unload(name, force=True)` does not.
- **Evicting the dependent frees it.** `unload_unused()` then takes a
  dependency whose last dependent it evicted, in the same call.
- **Reloading a dependency rebuilds its dependents**, each after
  everything it depends on. See below.
- **A resource that depends on itself**, directly or through others,
  raises `ResourceLoadError` naming the chain.

`dependencies_of(name)` and `dependents_of(name)` read the graph. For a
resource put together in code rather than by a loader, `build(key, type,
builder)` caches the `Resource` `builder` returns, records what it loads as
dependencies, and runs it again when one of them reloads:

```python
level = resources.build(
    "level:cave",
    LevelData,
    lambda: LevelData(resources.load("cave.png", Texture), ...),
)
```

## Cache budget

`unload_unused()` is all-or-nothing and manual, so a long run that visits
many floors accumulates every texture it touches until something calls it. A budget makes the ceiling a property of the manager instead of a
thing every scene must remember:

```python
manager.set_cache_budget(256 * 1024 * 1024)   # None is unbounded (the default)
```

Enforced after every load, least-recently-used first. A cache **hit** counts
as use, so a texture you keep drawing stays.

Three rules decide what gets evicted:

- **A pinned resource is never evicted**, whatever the budget says.
  `acquire()` means "I am using this"; a cache that evicted it anyway would
  hand the next `load()` a second instance while the first is still being
  drawn. A budget smaller than what is pinned is therefore exceeded, and said
  so in the log once rather than every frame.
- **The resource just loaded is never evicted** to make room for itself.
- **A resource of unknown size is left alone,** unless it is what keeps
  something with a size: an atlas goes, and then its pages do. Evicting
  anything else of unknown size frees an unknown amount, which is not a step
  towards a target.

### `size_bytes`, and what "unknown" means

The budget counts `Resource.size_bytes`, an **estimate**: the real figure
lives in a backend's allocator and often on the GPU, where Python cannot see
it.

| Resource | Estimate |
| --- | --- |
| `Texture` | `width × height × 4` — every backend here uploads RGBA |
| `BlobResource` | exactly `len(data)` |
| `TextResource` | the *encoded* length, not `len(text)` |
| anything else | `0`, meaning **unknown** |

Zero means unknown, not free. A resource that cannot estimate is neither
counted towards the budget nor evicted to satisfy it, so the figure
undercounts rather than guessing. In practice it is a texture budget, which is
where the memory is. Override `size_bytes` on a resource that can do better.

`set_cache_budget(0)` keeps nothing unpinned — a real thing to want between
levels.

## Loading without a hitch: `load_async`, `preload`

```python
batch = resources.preload([("town.png", Texture), ("town.ogg", AudioClip)])
# each frame, which the application's own loop does with `pump()`
bar.value = batch.progress
```

- `load_async(name, type)` returns a `LoadRequest` at once and reads nothing.
  Watch its `state`; `resource` or `error` is set at the end. `preload`
  queues several and returns a `LoadBatch`.
- `pump(budget_ms)`, called once a frame by the application, uploads what has
  been decoded. It finishes at least one load if any is ready, then stops
  starting more once the budget is spent.
- A loader with a separate decode that releases the GIL, such as the image
  loader, decodes on a worker thread, where its `.meta` is read too.
- Asking twice for a resource that is still loading reads it once, and a
  `load()` in the meantime is the one everybody gets.
- `wait_for(batch)` blocks until a batch is done.

## Hot reload: `reload`

`reload(name)` re-runs the loader for a cached resource, re-reading its
`.meta` sidecar too, and swaps the new instance into the cache. The
reference count is preserved. Then it reloads every cached resource that
depends on it, in `dependents_of(name)` order. If one fails, whatever
reloaded before it stays reloaded.

Callers that already hold the **previous** instance keep that stale object —
`reload()` swaps the cache entry, it does not mutate the old object. Call
`load()` again after a reload to pick up the new one. This is what the
asset hot-reload loop in [Dev Tools](dev.md) does; it fires
`ResourceReloaded` for the dependents it rebuilt too.

## `.meta` sidecar import settings

An asset `hero.png` can carry a sibling `hero.png.meta` (JSON) describing how
to import it. A meta-aware loader receives the parsed settings; the resolved
object is also attached to the resource as `resource.import_meta` for systems
that need it after load.

```json
{ "type": "texture", "filter": "nearest", "premultiply_alpha": true }
```

`type` may be omitted when the extension implies it (`.png` → `texture`,
`.ogg` → `audio`). Unknown fields are ignored; a file that is not a JSON
object logs a warning and is treated as "no meta". With asset hot reload on,
editing, adding or deleting a sidecar reloads its asset. The `MetaLoader` caches by path and re-reads
when the file's mtime changes; `MetaLoader.invalidate(path)` forces a re-read
and `save_meta()` writes one back.

| Meta type | Fields | What currently consumes it |
| --- | --- | --- |
| `TextureMeta` | `filter`, `premultiply_alpha`, `srgb`, `mipmaps`, `wrap_s`, `wrap_t`, `pivot`, `nine_slice` | Both image loaders apply `premultiply_alpha`, and both carry `filter` on the texture, which the wgpu renderer honours (nearest ↔ linear) and the pygame renderer cannot. `mipmaps`/`wrap_*` are not applied yet. `pyguara atlas` copies `pivot` and `nine_slice` into the sprite's region. |
| `AudioMeta` | `volume_db`, `load_mode`, `loop_start`, `loop_end`, `normalize` | The audio system applies `volume_db` as a per-asset gain per play. `load_mode: stream` warns (clips are always fully decoded — use `play_music`). `loop_start` and `loop_end` apply on the native mixer; see [Audio](audio.md#optional-capabilities). `normalize` is not applied yet. |
| `SpritesheetMeta` | everything `TextureMeta` has, and `frame_width`, `frame_height`, `margin`, `spacing`, `frame_count` | It is a `TextureMeta`, so the image loaders apply its texture settings to the sheet. `SpriteSheet.slice_from_meta(meta)` reads the grid; `pyguara atlas` packs each frame as its own region. |

## Atlases

`load_atlas(texture_path, json_path)` loads a packed-sprite texture plus a
JSON region map and returns an `Atlas`, cached under `json_path`. A second
call returns the same atlas. The atlas depends on its page textures, so
they stay loaded while it is cached, and reloading a page rebuilds it.

Unlike `load()`, each call pins the atlas; drop each with `unload(json_path)`. A malformed
region map raises `InvalidMetadataError` with line/column info.

What a sprite's sidecar gave `pyguara atlas` comes back on its region:
`AtlasRegion.pivot` (pixels from the source image's top-left),
`AtlasRegion.nine_slice` and its `nine_patch` as `NinePatchMetrics`, ready
for a `NinePatchSprite` whose `source_rect` is the region's `rect`. A
spritesheet's frames are regions of their own, and `atlas.frames(name)`
returns them in order.

`atlas.image(name)` is a packed image as a texture, for a `Sprite`, and
`atlas.images(name)` is a spritesheet's frames, for an `AnimationClip`:

```python
atlas = resources.load_atlas("assets/chars.png", "assets/chars.json")
hero = atlas.image("hero")
sprite = Sprite(texture=hero, anchor=hero.anchor)     # the pivot, or the centre
walk = AnimationClip("walk", atlas.images("goblin/walk"), frame_rate=12)
```

Either has the size of the image before packing, so a trimmed one is placed,
turned and flipped as the whole image would be. Sprites that follow one another
in the draw order and share a page are drawn in one batch.

Only sprites draw them. A widget takes the page and the region instead:
`atlas.texture_of(name)` with the region's `rect` as `source_rect`. That holds
for an atlas packed without `--rotate`: a region that is `rotated` lies on its
side there. A `Swarm` needs whole textures.

A saved scene names the image, not its place on the page, so packing the atlas
again does not break it. Load the atlas before the scene: a sprite whose atlas
is not loaded is left out, with a warning.

## Files the engine does not interpret

Not every asset is a texture, a sound or a parsed document. A shader is a
string; a packed table is a pile of bytes. They load through `ResourceManager`
too, with its index, cache, reference counting and hot reload:

```python
shader = manager.load("flash.wgsl", TextResource).text
table = manager.load("loot.bin", BlobResource).data
```

Both are registered by bootstrap. `TextLoader` claims shaders
(`.wgsl`, `.vert`, `.frag`, `.geom`, `.comp`, `.glsl`); `BlobLoader` claims `.bin`
and `.dat`. Neither claims `.txt` or `.md` — a game's prose is
content a game loads on purpose, and claiming those engine-wide would make the
choice for it:

```python
manager.register_loader(TextLoader(extensions=(".txt", ".md")))
```

Neither claims an extension a real loader owns, either: a blob loader claiming
`.png` would quietly win the registration race and hand a texture request a
pile of bytes.

## Strict data files

`JsonLoader` hands back whatever a file holds, and `DataResource.to_object`
ignores what it does not know. A game with many data files wants the opposite: a
mistake that stops it at startup and says where it is. `DataSection` reads one
object field by field, from a folder or a pack:

```python
from pyguara.resources import DataSection

with DataSection.open("data/sword.json") as section:
    sword = Sword(
        power=section.whole("power", 1),
        kind=section.text("kind", {"blade", "blunt"}),
        tint=section.color("tint"),
    )
```

Anything wrong raises `DataError`, naming the file, the field and, for a
misspelling, the likely word:

```text
data/sword.json: kind is 'blad', but can only be: blade, blunt; did you mean 'blade'?
data/sword.json: powr isn't a known field; did you mean 'power'?
```

- **Every field is required**, and leaving the `with` rejects one nothing read.
  Ask `has(key)` or `optional_section(key)` for a field that may be left out.
- `section`, `sections` and `named_sections` read nested objects. Their unread
  fields are rejected as the outer `with` ends, or sooner in a `with` of their own.
- `fields(allowed)` checks field names that the content chooses, such as the
  elements in `{"fire": 2, "ice": 1}`.
- The sections inside a subclass are of that subclass, so a game can add readers
  for its own kinds of value.

## Fonts

A `.ttf` or `.otf` loads as a `Font`, through `FontLoader`, which bootstrap
registers. Every renderer's text calls take it:

```python
title = manager.load("fonts/Inter-Bold.ttf", Font)
ui.draw_text("Wave 12", Vector2(16, 16), Color(255, 255, 255), 32, font=title)
width, height = ui.get_text_size("Wave 12", 32, font=title)
```

The resource is the file's bytes, checked to be a font when it loads. Each
renderer builds its own face at each size it is asked for and caches it
against the `Font`, so one resource works on wgpu, pygame and headless alike.
Characters the face lacks are drawn from the engine's fallback faces
(`pyguara.graphics.fonts.set_fallback_fonts`), as they are for the default
face.

A `Font` is one face. Passing `bold=` or `italic=` with it raises
`ValueError`: load the bold file as its own `Font`. The renderers would fake
a missing style differently, so neither does. A `.ttc` collection is not
claimed, since the pygame renderer opens only its first face.

A UI theme names the faces its widgets draw in; see
[the design system](ui-design-system.md#fonts).

## Packed assets: `pyguara.assets`

Every engine loader reads files through `pyguara.assets`, never `open()`, so
a shipped game can keep its assets in one pack (a ZIP) instead of hundreds of
loose files:

```python
from pyguara import assets

assets.mount_pack("Reclaimer.pak", root=game_dir)
```

- **A path keeps its meaning.** The pack holds paths relative to `root`. A
  path asked for, absolute or relative to the working directory, is looked
  up in the pack only if it lies under that root. So `load("assets/hero.png")`,
  the folder index and `.meta` files work the same, loose or packed, and
  `index_directory()` lists packed files under the paths they would have on
  disk.
- **Packs are consulted before the disk**, the last mounted first. A file in
  no pack is read from disk, so a development checkout needs no pack at all,
  and a patch pack can override files in a base pack.
- **Packs are read-only.** Saves, settings and logs are written to disk.
- **Music streams.** The native mixer reads a track from where it lies, in a
  pack too if it is stored there uncompressed. Pygame's music player streams a
  loose track, and reads a packed one into memory first.
- **What goes through it:** every `ResourceManager` loader (images on both
  renderers, sounds, JSON, text, blobs), `.meta` files, the folder index,
  atlases, prefabs, sprite sheets, Tiled and LDtk maps, themes, music,
  locale files (`pyguara.i18n` and `pyguara i18n check`) and fallback fonts.

`assets.region(path)` says where a file's bytes lie on disk, inside a pack or
not, for something that streams a file rather than reads it.

A loader of your own should read with `assets.read_bytes(path)`,
`assets.read_text(path)` or `assets.open(path)`. One that calls `open()`
itself still works for loose files, but not packed ones.

## Introspection

`get_cache_stats()` returns `{"resource_count", "total_references",
"total_bytes", "budget_bytes", "resources": {path: {"type", "ref_count",
"size_bytes"}}}` — useful for a debug overlay or a leak check between scenes.

`cached(path)` returns a resource if it is loaded and None if it is not,
without loading it.
