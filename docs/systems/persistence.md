# Persistence

`pyguara.persistence` is the save/load layer: it turns an object graph into
a durable file on disk and back, verifies it has not been corrupted, and
migrates old save files forward as your schema changes.

```python
from pyguara.persistence import PersistenceManager

pm = self.container.get(PersistenceManager)   # in a scene

pm.save_data("slot_1", {"level": 3, "hp": 100})
state = pm.load_data("slot_1")            # -> {"level": 3, "hp": 100} or None
```

The bootstrap wires a `PersistenceManager` backed by a `FileStorageBackend`
rooted at `./saves` and a `MigrationManager` at `current_version=1`. With an
`app_name`, `pyguara.run` saves to the per-user data directory instead, which is
where `user_data_path(app_name)` points: `~/.local/share` on Linux,
`%LOCALAPPDATA%` on Windows, `~/Library/Application Support` on macOS.

`list_saves()`, `exists(key)` and `delete(key)` do what they say, and
`read_metadata(key)` reads a save's date and version without its payload, for a
load menu.

## `save_data` / `load_data`

| | |
| --- | --- |
| `save_data(key, data, save_version=None, compress=False, fmt=JSON)` | Serialize, checksum, and write one blob. Returns `True` only if the bytes reached storage. |
| `load_data(key, verify_integrity=True)` | Read, verify, deserialize, migrate. Returns the object, or `None` if there is none to give. |
| `load(key, verify_integrity=True)` | The same, as a `LoadResult` whose `status` says why there is none: `MISSING`, `CORRUPT`, `TOO_NEW`, `NOT_MIGRATED` or `TOO_LARGE`. |

`data` may be any graph of what JSON holds, plus:

| Saved | Read back as |
| --- | --- |
| `Vector2`, `Color`, `Rect`, `set`, `frozenset` | Itself |
| A tuple | A list |
| An enum member | Its value |
| A dataclass | A dict of its fields, with the class's name under `"__type__"` |

A `dict` is the only top-level shape that migrations apply to.

- **`fmt`** — `SerializationFormat.JSON` (default, human-readable) or
  `MSGPACK` (compact, the same types). There is no pickle format: loading
  one runs whatever code the file names.
- **`compress`** — gzip the payload before writing. Transparent on load
  (the header records it).
- **`save_version`** — the schema version stamped into the file, read back
  by the migration step. The migration manager's current one by default.

A save is limited to 256 MiB, on disk and decompressed, so a small crafted
file cannot fill the player's memory. `FileStorageBackend(max_bytes=...)` and
`PersistenceManager(max_payload_bytes=...)` set the two limits; what is over
them is neither written nor read.

`load_data` never raises for a bad file: a missing key, a truncated blob, a
failed checksum, or a failed migration all log and return `None`. A damaged
save is replaced by its backup, once the backup has been read and upgraded;
a good save this build cannot use is left where it is.

A `load()` that came from the backup is `RECOVERED`, and one that came from the
save itself is `LOADED`. Both are `ok`.

## A run and a profile

Some of what a game saves ends with a run, and some never does.
`MultiScopePersistence` keeps the two apart, each a `PersistenceManager` with a
folder and a migration version of its own:

```python
from pyguara.persistence import MultiScopePersistence

scopes = MultiScopePersistence.from_directories("saves", ("run", "meta"))
scopes.store("meta").save_data("unlocks", unlocks)

run = scopes.begin_run()          # the scope named "run", unless told another
run.save("floor", floor)
run.end()                         # the run is over: its saves are deleted
```

## Saving during play

`save_data` serializes and fsyncs on the calling thread, so calling it from gameplay
stalls a frame. `QuickSaver` does that work on a worker thread and writes only the
newest value per key, at most once per `min_interval`:

```python
saver = QuickSaver(pm, min_interval=1.0)
saver.request("character", character_as_plain_data())   # each time something changes
saver.flush()                                           # at the end of a run
saver.close()                                           # at shutdown
```

**Hand over a value you won't mutate.** It is serialized later on another thread, so a
live object could be saved half-updated. A crash loses at most the last `min_interval`,
and storage writes atomically, so it can't corrupt a save. A write that fails keeps
its value and is retried with a growing delay; `flush()` tries each value once and
returns `False` if any failed.

| Save size | `save_data` on the main thread | `request` | Worst frame with quick saves |
| ---: | ---: | ---: | ---: |
| 4 KB | 4.2 ms | about 5 us | 1.5 ms |
| 74 KB | 14.8 ms | about 4 us | 5.3 ms |
| 1.5 MB | 356 ms | about 3 us | 6.6 ms |

Worst frame is against 0.5 ms with no saves, writing as often as every 50 ms, in WSL2 on an
SSD. Windows is unmeasured. The remaining stall is the GIL, since the JSON encoder holds it
while serializing, so **keep quick-saved data small**, and prefer several small keys to one
large one.

## On-disk format

Each key is stored as **one file** — `saves/<key>.save` for the file
backend — laid out as a single-line JSON metadata header, a newline, then
the payload bytes:

```
{"version":"0.5.0","timestamp":"2026-09-08T17:02:37+00:00","data_type":"dict","checksum":"87f0…","save_version":1,"format":"json","compressed":false}
{
  "level": 3,
  "hp": 100
}
```

Metadata and payload share one file so there is no window in which they can
disagree — the write either lands whole or not at all. The `checksum` is an
SHA-256 of the payload bytes exactly as written (after compression, if any);
`load_data(verify_integrity=False)` skips the comparison.

## Storage backends

`PersistenceManager` talks to a `StorageBackend` — a plain key → blob
store:

```python
class StorageBackend(Protocol):
    def save(self, key: str, blob: bytes) -> bool: ...
    def load(self, key: str) -> bytes | None: ...
    def delete(self, key: str) -> bool: ...
    def list_keys(self) -> list[str]: ...
```

`FileStorageBackend(base_path="saves")` is the built-in implementation. It
writes atomically (temp file, `fsync`, `os.replace`, then an `fsync` of the
directory) and sweeps orphaned `.tmp_*` files left by a crashed write on
startup.

**Keys must be filesystem-safe as given** — letters, digits, `_` and `-`.
A key containing a space, a dot, or a path separator is rejected with
`ValueError` rather than silently rewritten: `"slot 1"` and `"slot/1"` would
otherwise both collapse onto `slot1` and overwrite each other. A scope of
`MultiScopePersistence.from_directories` and the names given to
`user_data_path` must each name one directory, for the same reason.

## Migrations

When a loaded save's `save_version` is older than the
`MigrationManager`'s `current_version`, `load_data` walks the registered
migrations in order and applies each one before returning.

```python
from pyguara.persistence import register_migration

@register_migration(from_version=1, to_version=2, description="hp -> health")
def _v1_to_v2(data: dict) -> dict:
    data["health"] = data.pop("hp")
    return data
```

A migration function takes the data `dict`, mutates and returns it. The
`MigrationManager` threads one copy of the data through the whole chain
(`1 → 2 → 3 → …`), so a migration sees the output of the previous step and
a failed one leaves the caller's data as it was.

- Register via `@register_migration` (collected in the global registry,
  which the bootstrap drains into the manager) or
  `MigrationManager.register(Migration(...))` directly.
- `to_version` must be greater than `from_version`, both `>= 1`, and no two
  migrations may share a `from_version`.
- The chain must be **contiguous** from the save's version to
  `current_version` — a gap raises `ValueError` (caught by `load_data`,
  logged, returns `None`).
- **No downgrades.** Loading a save whose version is *newer* than
  `current_version` fails rather than guessing.
- A migration that raises is wrapped in `MigrationError` with the failing
  step; the partly-migrated data is discarded.

`MigrationManager.needs_migration(v)` and `has_migration_path(v)` let you
check ahead of a load.

## Scenes

`SceneSerializer` (`pyguara.scene`) is the higher-level entry point for
saving a whole scene's entities and components; it serializes each entity to
a dict and hands the result to `PersistenceManager.save_data`. See
[Scenes](../core/scenes.md) for that layer.
