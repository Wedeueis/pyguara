"""Asset import metadata system.

This module provides a `.meta` file sidecar system for defining import
settings on assets. Meta files allow customization of how assets are
loaded without modifying the original files.

Example:
    For `hero.png`, create `hero.png.meta`:
    ```json
    {
        "type": "texture",
        "filter": "nearest",
        "mipmaps": false,
        "premultiply_alpha": true
    }
    ```

    For `bgm.ogg`, create `bgm.ogg.meta`:
    ```json
    {
        "type": "audio",
        "stream": true,
        "volume_db": -3.0
    }
    ```
"""

import io
import json
import threading
from dataclasses import asdict, dataclass
from enum import Enum
from pathlib import Path
from typing import Any, TypeVar

from pyguara import assets
from pyguara.log import get_logger

logger = get_logger(__name__)


class TextureFilter(Enum):
    """Texture filtering mode for scaling."""

    NEAREST = "nearest"  # Pixelated (good for pixel art)
    LINEAR = "linear"  # Smooth (good for HD textures)


class AudioLoadMode(Enum):
    """How audio should be loaded."""

    LOAD = "load"  # Load entire file into memory (SFX)
    STREAM = "stream"  # Stream from disk (Music)


@dataclass
class AssetMeta:
    """Base class for asset import metadata.

    All meta types inherit from this and add their specific settings.

    Not an ABC: it declares no abstract members, so inheriting from ABC made it
    look non-instantiable while leaving it perfectly instantiable.
    """

    # Meta file version for future compatibility
    version: int = 1

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary for serialization."""
        return asdict(self)

    @classmethod
    def get_type_name(cls) -> str:
        """Get the type identifier for this meta class."""
        return cls.__name__.replace("Meta", "").lower()


@dataclass
class TextureMeta(AssetMeta):
    """Import settings for texture assets.

    Attributes:
        filter: Texture filtering mode (nearest for pixel art, linear for HD).
        mipmaps: Whether to generate mipmaps for distance rendering.
        premultiply_alpha: Pre-multiply RGB by alpha for correct blending.
        srgb: Whether the texture is in sRGB color space.
        wrap_s: Horizontal texture wrapping (repeat, clamp, mirror).
        wrap_t: Vertical texture wrapping (repeat, clamp, mirror).
        pivot: The point a sprite is placed and turned by, in pixels from
            the image's (or a frame's) top-left, or None for its centre.
        nine_slice: The `[left, top, right, bottom]` insets that stay
            unstretched when the sprite is drawn as a nine-patch, or None.
    """

    filter: str = "nearest"
    mipmaps: bool = False
    premultiply_alpha: bool = False
    srgb: bool = True
    wrap_s: str = "clamp"
    wrap_t: str = "clamp"
    pivot: list[float] | None = None
    nine_slice: list[int] | None = None

    def get_filter_mode(self) -> TextureFilter:
        """Get the filter mode as enum."""
        return TextureFilter(self.filter)


@dataclass
class AudioMeta(AssetMeta):
    """Import settings for audio assets.

    Attributes:
        load_mode: Whether to load entirely or stream from disk.
        volume_db: Volume adjustment in decibels (0 = original).
        loop_start: Loop start point in seconds (for seamless music loops).
        loop_end: Loop end point in seconds (None = end of file).
        normalize: Whether to normalize volume to peak at 0dB.
    """

    load_mode: str = "load"
    volume_db: float = 0.0
    loop_start: float | None = None
    loop_end: float | None = None
    normalize: bool = False

    def get_load_mode(self) -> AudioLoadMode:
        """Get the load mode as enum."""
        return AudioLoadMode(self.load_mode)

    def get_volume_multiplier(self) -> float:
        """Convert dB to linear volume multiplier."""
        # dB to linear: 10^(dB/20)
        return 10 ** (self.volume_db / 20.0)


@dataclass
class SpritesheetMeta(TextureMeta):
    """Import settings for a spritesheet: a texture cut into a grid of frames.

    Being a `TextureMeta`, its texture settings apply to the sheet, and its
    `pivot` and `nine_slice` to each frame.

    Attributes:
        frame_width: Width of each frame in pixels.
        frame_height: Height of each frame in pixels.
        margin: Margin around the spritesheet in pixels.
        spacing: Spacing between frames in pixels.
        frame_count: How many frames the grid holds, row by row; 0 for every
            cell.
    """

    frame_width: int = 32
    frame_height: int = 32
    margin: int = 0
    spacing: int = 0
    frame_count: int = 0


# Registry of meta types by name
META_TYPES: dict[str, type[AssetMeta]] = {
    "texture": TextureMeta,
    "audio": AudioMeta,
    "spritesheet": SpritesheetMeta,
}

# Default meta types by file extension
EXTENSION_TO_META_TYPE: dict[str, str] = {
    ".png": "texture",
    ".jpg": "texture",
    ".jpeg": "texture",
    ".bmp": "texture",
    ".tga": "texture",
    ".gif": "texture",
    ".wav": "audio",
    ".ogg": "audio",
    ".mp3": "audio",
    ".flac": "audio",
}

M = TypeVar("M", bound=AssetMeta)


class MetaLoader:
    """Loads and manages asset metadata from `.meta` files."""

    def __init__(self) -> None:
        """Initialize the meta loader."""
        self._cache: dict[str, AssetMeta] = {}
        # mtime of the `.meta` file each cache entry was parsed from, so a
        # file changed on disk (hot reload) is re-read instead of served stale.
        self._cache_mtime: dict[str, object] = {}
        # A decode reads its sidecar on the thread that decodes.
        self._lock = threading.Lock()

    def get_meta_path(self, asset_path: str) -> Path:
        """Get the `.meta` file path for an asset.

        Args:
            asset_path: Path to the asset file.

        Returns:
            Path to the corresponding `.meta` file.
        """
        return Path(f"{asset_path}.meta")

    def has_meta(self, asset_path: str) -> bool:
        """Check if an asset has a `.meta` file.

        Args:
            asset_path: Path to the asset file.

        Returns:
            True if a `.meta` file exists.
        """
        return assets.is_file(self.get_meta_path(asset_path))

    def load_meta(
        self, asset_path: str, expected_type: type[M] | None = None
    ) -> AssetMeta | None:
        """Load metadata for an asset.

        If no `.meta` file exists, returns None (use defaults).
        If a `.meta` file exists but is invalid, logs a warning and returns None.

        Args:
            asset_path: Path to the asset file.
            expected_type: Optional expected meta type for validation.

        Returns:
            The loaded AssetMeta, or None if no meta file exists.
        """
        with self._lock:
            return self._load_meta(asset_path, expected_type)

    def _load_meta(
        self, asset_path: str, expected_type: type[M] | None
    ) -> AssetMeta | None:
        meta_path = self.get_meta_path(asset_path)
        # A loose file's modification time, or its pack's: either changes
        # when the file could have.
        current_mtime = assets.stamp(meta_path)

        # Serve from cache only if the file is unchanged since it was parsed.
        if (
            asset_path in self._cache
            and self._cache_mtime.get(asset_path) == current_mtime
        ):
            cached = self._cache[asset_path]
            self._warn_on_type_mismatch(meta_path, cached, expected_type)
            return cached

        if current_mtime is None:
            # No readable `.meta` file. Drop any stale cache entry.
            self._cache.pop(asset_path, None)
            self._cache_mtime.pop(asset_path, None)
            return None

        try:
            with (
                assets.open(meta_path) as raw,
                io.TextIOWrapper(raw, encoding="utf-8") as f,
            ):
                data = json.load(f)
        except json.JSONDecodeError as e:
            logger.warning("Invalid JSON in meta file '%s': %s", meta_path, e.msg)
            return None
        except (OSError, UnicodeDecodeError) as e:
            logger.warning("Failed to read meta file '%s': %s", meta_path, e)
            return None

        if not isinstance(data, dict):
            logger.warning(
                "Meta file '%s' must hold an object, not %s",
                meta_path,
                type(data).__name__,
            )
            return None

        # Determine meta type
        type_name = data.pop("type", None)
        if type_name is None:
            # Infer from file extension
            ext = Path(asset_path).suffix.lower()
            type_name = EXTENSION_TO_META_TYPE.get(ext)

        if type_name is None:
            logger.warning(
                "Cannot determine meta type for '%s' - no 'type' field and unknown extension",
                asset_path,
            )
            return None

        meta_class = META_TYPES.get(type_name) if isinstance(type_name, str) else None
        if meta_class is None:
            logger.warning("Unknown meta type '%s' in '%s'", type_name, meta_path)
            return None

        # Create meta object, ignoring unknown fields
        try:
            # Filter to only known fields
            valid_fields = {
                k: v for k, v in data.items() if k in meta_class.__dataclass_fields__
            }
            meta = meta_class(**valid_fields)
        except (TypeError, ValueError) as e:
            logger.warning("Invalid data in meta file '%s': %s", meta_path, e)
            return None

        self._warn_on_type_mismatch(meta_path, meta, expected_type)

        # Cache and return
        self._cache[asset_path] = meta
        self._cache_mtime[asset_path] = current_mtime
        logger.debug("Loaded meta for '%s': %s", asset_path, type_name)
        return meta

    @staticmethod
    def _warn_on_type_mismatch(
        meta_path: Path, meta: AssetMeta, expected_type: type[AssetMeta] | None
    ) -> None:
        """Log a warning if a loaded meta is not the caller's expected type.

        Runs on every load_meta() call, including cache hits, so the warning
        is not silently swallowed once an entry is cached.
        """
        if expected_type is not None and not isinstance(meta, expected_type):
            logger.warning(
                "Meta file '%s' has type '%s', expected '%s'",
                meta_path,
                type(meta).get_type_name(),
                expected_type.get_type_name(),
            )

    def invalidate(self, asset_path: str) -> None:
        """Drop the cached metadata for one asset.

        The next load_meta() for this path re-reads the `.meta` file. Called
        by ResourceManager.reload() so import settings changed on disk take
        effect.

        Args:
            asset_path: Path to the asset file (not the `.meta` file).
        """
        with self._lock:
            self._cache.pop(asset_path, None)
            self._cache_mtime.pop(asset_path, None)

    def get_or_default(self, asset_path: str, meta_type: type[M]) -> M:
        """Get metadata for an asset, returning defaults if no meta file.

        Args:
            asset_path: Path to the asset file.
            meta_type: The meta type class to use.

        Returns:
            The loaded meta or a default instance.
        """
        meta = self.load_meta(asset_path, meta_type)
        if meta is not None and isinstance(meta, meta_type):
            return meta
        return meta_type()

    def save_meta(self, asset_path: str, meta: AssetMeta) -> bool:
        """Save metadata to a `.meta` file.

        Args:
            asset_path: Path to the asset file.
            meta: The metadata to save.

        Returns:
            True if saved successfully, False otherwise.
        """
        meta_path = self.get_meta_path(asset_path)

        try:
            data = meta.to_dict()
            data["type"] = meta.get_type_name()

            with open(meta_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)

            # Update cache, pinning it to the file we just wrote so a
            # subsequent load_meta() does not treat it as stale.
            with self._lock:
                self._cache[asset_path] = meta
                stamp = assets.stamp(meta_path)
                if stamp is None:
                    self._cache_mtime.pop(asset_path, None)
                else:
                    self._cache_mtime[asset_path] = stamp
            logger.debug("Saved meta for '%s'", asset_path)
            return True

        except OSError as e:
            logger.error("Failed to save meta file '%s': %s", meta_path, e)
            return False

    def clear_cache(self) -> None:
        """Clear the metadata cache."""
        with self._lock:
            self._cache.clear()
            self._cache_mtime.clear()


# Global meta loader instance
_meta_loader: MetaLoader | None = None


def get_meta_loader() -> MetaLoader:
    """Get the global meta loader instance."""
    global _meta_loader
    if _meta_loader is None:
        _meta_loader = MetaLoader()
    return _meta_loader
