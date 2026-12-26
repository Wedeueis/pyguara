"""Reads the atlases `pyguara atlas` packs."""

import json
import math
import os
from collections.abc import Callable
from typing import Any

from pyguara import assets
from pyguara.common.types import Rect
from pyguara.log import get_logger
from pyguara.resources.atlas import Atlas, AtlasRegion
from pyguara.resources.exceptions import InvalidMetadataError, ResourceLoadError
from pyguara.resources.types import Texture

logger = get_logger(__name__)


class AtlasLoader:
    """Builds an `Atlas` from its region map and its page images."""

    def __init__(self, load_page: Callable[[str], Texture]) -> None:
        """Create a loader.

        Args:
            load_page: Loads one page's image.
        """
        self._load_page = load_page

    def load(self, atlas_path: str, metadata_path: str) -> Atlas:
        """Read an atlas's region map and load its pages.

        Args:
            atlas_path: The first page's image.
            metadata_path: The region map.

        Raises:
            InvalidMetadataError: If the region map is missing or malformed.
            ResourceLoadError: If a page fails to load.
        """
        # Check metadata file exists first (fail fast)
        if not assets.is_file(metadata_path):
            raise InvalidMetadataError(metadata_path, "File not found")

        # Load and parse the metadata JSON with detailed error reporting
        try:
            metadata = json.loads(assets.read_text(metadata_path))
        except json.JSONDecodeError as e:
            raise InvalidMetadataError(
                metadata_path,
                f"JSON parsing failed: {e.msg}",
                line=e.lineno,
                column=e.colno,
            ) from e

        # Validate metadata structure
        if "regions" not in metadata:
            raise InvalidMetadataError(
                metadata_path,
                "Missing required 'regions' key",
            )

        page_paths = _atlas_page_paths(atlas_path, metadata_path, metadata)

        # Parse regions from metadata with detailed error reporting
        regions: dict[str, AtlasRegion] = {}
        for name, region_data in metadata["regions"].items():
            try:
                region = AtlasRegion(
                    name=name,
                    rect=Rect(
                        region_data["x"],
                        region_data["y"],
                        region_data["width"],
                        region_data["height"],
                    ),
                    original_size=_int_pair(region_data["original_size"]),
                    offset=_int_pair(region_data.get("offset", (0, 0))),
                    page=int(region_data.get("page", 0)),
                    pivot=_optional_pivot(region_data.get("pivot")),
                    nine_slice=_optional_insets(region_data.get("nine_slice")),
                    rotated=_flag(region_data.get("rotated", False)),
                )
            except KeyError as e:
                raise InvalidMetadataError(
                    metadata_path,
                    f"Region '{name}' is missing required field: {e}",
                ) from e
            except (TypeError, ValueError) as e:
                raise InvalidMetadataError(
                    metadata_path,
                    f"Region '{name}' has invalid data: {e}",
                ) from e
            if not 0 <= region.page < len(page_paths):
                raise InvalidMetadataError(
                    metadata_path,
                    f"Region '{name}' is on page {region.page}, but the atlas "
                    f"has {len(page_paths)}",
                )
            regions[name] = region

        # Load the page textures using existing infrastructure
        pages: list[Texture] = []
        for page_path in page_paths:
            try:
                pages.append(self._load_page(page_path))
            except Exception as e:
                raise ResourceLoadError(page_path, str(e)) from e

        sequences = metadata.get("sequences", {})
        if not isinstance(sequences, dict) or not all(
            isinstance(frames, list) and all(isinstance(f, str) for f in frames)
            for frames in sequences.values()
        ):
            raise InvalidMetadataError(
                metadata_path, "'sequences' must map names to lists of region names"
            )
        try:
            atlas = Atlas(
                texture=pages[0],
                regions=regions,
                pages=pages,
                path=metadata_path,
                sequences=sequences,
            )
        except ValueError as e:
            raise InvalidMetadataError(metadata_path, str(e)) from e

        logger.debug("Loaded atlas '%s' with %d regions", atlas_path, len(regions))

        return atlas


def _int_pair(value: Any) -> tuple[int, int]:
    """Read a two-number list from atlas metadata, as integers."""
    first, second = value
    return int(first), int(second)


def _flag(value: Any) -> bool:
    """Read a region's `rotated`.

    Raises:
        ValueError: If it is not true or false.
    """
    if not isinstance(value, bool):
        raise ValueError(f"rotated must be true or false, got {value!r}")
    return value


def _optional_pivot(value: Any) -> tuple[float, float] | None:
    """Read a region's pivot: two finite numbers, or None when absent.

    Raises:
        ValueError: If it is present and not two finite numbers.
    """
    if value is None:
        return None
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError(f"pivot must be [x, y], got {value!r}")
    x, y = (float(v) for v in value)
    if not (math.isfinite(x) and math.isfinite(y)):
        raise ValueError(f"pivot must be finite, got {value!r}")
    return (x, y)


def _optional_insets(value: Any) -> tuple[int, int, int, int] | None:
    """Read a region's nine-slice insets: four non-negative ints, or None.

    Raises:
        ValueError: If it is present and not four non-negative integers.
    """
    if value is None:
        return None
    if (
        not isinstance(value, list)
        or len(value) != 4
        or not all(isinstance(v, int) and not isinstance(v, bool) for v in value)
        or min(value) < 0
    ):
        raise ValueError(
            f"nine_slice must be [left, top, right, bottom] in pixels, got {value!r}"
        )
    left, top, right, bottom = value
    return (left, top, right, bottom)


def _atlas_page_paths(
    atlas_path: str, metadata_path: str, metadata: dict[str, Any]
) -> list[str]:
    """Return every page's image path, `atlas_path` first.

    A later page's file is named in the metadata and lives beside
    `atlas_path`. A name that could reach anywhere else is refused.

    Raises:
        InvalidMetadataError: If `pages` is malformed or names a path.
    """
    pages = metadata.get("pages")
    if pages is None:
        return [atlas_path]
    if not isinstance(pages, list) or not pages:
        raise InvalidMetadataError(metadata_path, "'pages' must be a non-empty list")
    folder = os.path.dirname(atlas_path)
    paths = [atlas_path]
    for index, page in enumerate(pages[1:], start=1):
        image = page.get("image") if isinstance(page, dict) else None
        if (
            not isinstance(image, str)
            or not image
            or image != os.path.basename(image)
            or "/" in image
            or "\\" in image
            or image in (".", "..")
        ):
            raise InvalidMetadataError(
                metadata_path,
                f"Page {index} must name an image file beside the atlas, not {image!r}",
            )
        paths.append(os.path.join(folder, image))
    return paths
