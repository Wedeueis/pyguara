"""Sprite atlas (texture packing) data structures for optimized rendering.

A sprite atlas combines multiple small textures into a few large ones,
so sprites drawn from one texture batch together instead of breaking the
batch per image. `pyguara atlas` builds one; `ResourceManager.load_atlas`
reads it back.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, final

from pyguara.common.ninepatch import NinePatchMetrics
from pyguara.common.types import Rect, Vector2
from pyguara.resources.types import Resource, Texture


@dataclass
class AtlasRegion:
    """Represents a sub-region within a sprite atlas.

    A trimmed region is smaller than its source image: the transparent
    border was cut off when packing. `offset` is where the kept part sat in
    the source, so drawing at `offset` inside an `original_size` box puts
    every pixel where the untrimmed image had it.

    A `rotated` region lies on its page turned a quarter clockwise.

    Attributes:
        name (str): Unique identifier for this region (typically filename without extension).
        rect (Rect): Position and size within its page's texture, as it lies
            there; `size` is the image's.
        original_size (tuple[int, int]): The source image's size before trimming.
        offset (tuple[int, int]): Where `rect`'s top-left sat in the source image.
        page (int): Which of the atlas's textures holds the region.
        pivot: The point the sprite is placed and turned by, in pixels from
            the source image's top-left, or None for its centre.
        nine_slice: The `(left, top, right, bottom)` insets kept unstretched
            when drawn as a nine-patch, or None.
        rotated: Whether the image is turned a quarter clockwise on its page.
    """

    name: str
    rect: Rect
    original_size: tuple[int, int]
    offset: tuple[int, int] = (0, 0)
    page: int = 0
    pivot: tuple[float, float] | None = None
    nine_slice: tuple[int, int, int, int] | None = None
    rotated: bool = False

    def __post_init__(self) -> None:
        """Refuse a nine-slice on its side.

        Raises:
            ValueError: If the region is rotated and has nine-slice insets.
        """
        if self.rotated and self.nine_slice is not None:
            raise ValueError(f"nine-slice region {self.name!r} cannot be rotated")

    @property
    def size(self) -> tuple[float, float]:
        """The kept part's width and height, the right way up."""
        if self.rotated:
            return (self.rect.height, self.rect.width)
        return (self.rect.width, self.rect.height)

    @property
    def nine_patch(self) -> NinePatchMetrics | None:
        """The nine-slice insets as `NinePatchMetrics`, or None."""
        if self.nine_slice is None:
            return None
        left, top, right, bottom = self.nine_slice
        return NinePatchMetrics(left=left, right=right, top=top, bottom=bottom)

    @property
    def trimmed(self) -> bool:
        """Whether packing cut a transparent border off the source image."""
        return self.size != tuple(self.original_size)

    @property
    def center_offset(self) -> Vector2:
        """How far the region's centre is from the source image's centre.

        A renderer draws a sprite centred on its position, so add this to the
        position to draw a trimmed region exactly where the whole image was.
        """
        width, height = self.original_size
        kept_width, kept_height = self.size
        return Vector2(
            self.offset[0] + kept_width / 2 - width / 2,
            self.offset[1] + kept_height / 2 - height / 2,
        )


@final
class AtlasTexture(Texture):
    """One image of an atlas, for a `Sprite` or an `AnimationClip`.

    It stands for the image as it was before packing: `width` and `height`
    are the source's, so a trimmed one is placed, turned and flipped as the
    whole image would be. Sprites showing images of one page are drawn in one
    batch.

    Only the render system draws it. For anything else that draws a texture,
    a widget or a `RenderBatch`, use `sheet` with the `rect` of a region that
    is not `rotated`.

    Attributes:
        sheet: The page's texture.
        region: Where in it the image is.
    """

    def __init__(self, sheet: Texture, region: AtlasRegion, path: str = "") -> None:
        """Name the image at `region` of `sheet`.

        Args:
            sheet: The page's texture.
            region: Where in it the image is.
            path: What a scene file records it as; `Atlas.image` gives it.
        """
        super().__init__(path)
        self.sheet = sheet
        self.region = region
        self.trim_offset = region.center_offset if region.trimmed else None

    @property
    def width(self) -> int:
        """The source image's width in pixels."""
        return self.region.original_size[0]

    @property
    def height(self) -> int:
        """The source image's height in pixels."""
        return self.region.original_size[1]

    @property
    def anchor(self) -> Vector2:
        """The region's pivot as a `Sprite.anchor`, or the centre without one."""
        if self.region.pivot is None:
            return Vector2(0.5, 0.5)
        x, y = self.region.pivot
        return Vector2(x / self.width, y / self.height)

    @property
    def size_bytes(self) -> int:
        """Zero: the page counts its own memory."""
        return 0

    @property
    def native_handle(self) -> Any:
        """There is none.

        Raises:
            TypeError: Always. Handing back the page's would draw all of it.
        """
        raise TypeError(
            f"{self.region.name!r} is an image of an atlas, which only a Sprite "
            f"draws. Here, use its `sheet` with `region.rect` as the source rect"
        )


class Atlas(Resource):
    """A collection of packed sprites within one or more textures.

    Provides fast lookup of sprite regions by name. An atlas too big for one
    texture has several pages, and each region names its own. Its pages are
    resources of their own, so its size counts nothing.

    Attributes:
        pages (list[Texture]): The packed textures, page 0 first.
        regions (Dict[str, AtlasRegion]): Mapping of sprite names to their regions.
        sequences: Each spritesheet's frame regions, in order, by its name.
    """

    def __init__(
        self,
        texture: Texture,
        regions: dict[str, AtlasRegion],
        pages: list[Texture] | None = None,
        path: str = "",
        sequences: dict[str, list[str]] | None = None,
    ):
        """Initialize the atlas.

        Args:
            texture (Texture): The first page's texture.
            regions (Dict[str, AtlasRegion]): Mapping of sprite names to regions.
            pages: Every page's texture, `texture` first. None means one page.
            path: The region map it was read from, if any.
            sequences: Frame region names by spritesheet name.

        Raises:
            ValueError: If `pages` does not start with `texture`, a region
                names a page the atlas does not have, or a sequence names a
                region it does not have.
        """
        super().__init__(path)
        self.pages = [texture] if pages is None else list(pages)
        if not self.pages or self.pages[0] is not texture:
            raise ValueError("an atlas's pages must start with its texture")
        for region in regions.values():
            if not 0 <= region.page < len(self.pages):
                raise ValueError(
                    f"region {region.name!r} is on page {region.page}, but the "
                    f"atlas has {len(self.pages)}"
                )
        self.regions = regions
        self.sequences = dict(sequences or {})
        for sequence, frames in self.sequences.items():
            missing = [frame for frame in frames if frame not in regions]
            if missing:
                raise ValueError(
                    f"sequence {sequence!r} names regions the atlas lacks: {missing}"
                )

    def frames(self, name: str) -> list[AtlasRegion]:
        """The frame regions of the spritesheet `name`, in order.

        Raises:
            KeyError: If the atlas has no spritesheet of that name.
        """
        if name not in self.sequences:
            raise KeyError(f"the atlas has no frame sequence {name!r}")
        return [self.regions[frame] for frame in self.sequences[name]]

    def image(self, name: str) -> AtlasTexture:
        """The packed image `name`, to show on a `Sprite`.

        Raises:
            KeyError: If the atlas has no region of that name.
        """
        region = self.regions.get(name)
        if region is None:
            hint = (
                "; it is a sequence, see `images()`" if name in self.sequences else ""
            )
            raise KeyError(f"the atlas has no region {name!r}{hint}")
        return AtlasTexture(
            self.pages[region.page], region, f"{self.path}#{name}" if self.path else ""
        )

    def images(self, sequence: str) -> list[Texture]:
        """The frames of the spritesheet `sequence`, for an `AnimationClip`.

        Raises:
            KeyError: If the atlas has no spritesheet of that name.
        """
        return [self.image(region.name) for region in self.frames(sequence)]

    @property
    def native_handle(self) -> Any:
        """The atlas itself: the backend objects are its pages'."""
        return self

    @property
    def texture(self) -> Texture:
        """The first page's texture, the only one of a one-page atlas."""
        return self.pages[0]

    def texture_of(self, name: str) -> Texture | None:
        """Return the texture the region `name` is on, or None if there is none."""
        region = self.regions.get(name)
        return self.pages[region.page] if region else None

    def get_region(self, name: str) -> AtlasRegion | None:
        """Get a sprite region by name.

        Args:
            name (str): The sprite name to look up.

        Returns:
            Optional[AtlasRegion]: The region if found, None otherwise.
        """
        return self.regions.get(name)

    def get_rect(self, name: str) -> Rect | None:
        """Get the rectangle for a sprite region.

        Args:
            name (str): The sprite name to look up.

        Returns:
            Optional[Rect]: The region's rect if found, None otherwise.
        """
        region = self.get_region(name)
        return region.rect if region else None

    def has_region(self, name: str) -> bool:
        """Check if the atlas contains a sprite region.

        Args:
            name (str): The sprite name to check.

        Returns:
            bool: True if the region exists, False otherwise.
        """
        return name in self.regions

    def list_regions(self) -> list[str]:
        """Get a list of all sprite names in this atlas.

        Returns:
            list[str]: List of sprite region names.
        """
        return list(self.regions.keys())

    @property
    def region_count(self) -> int:
        """Get the number of sprites packed in this atlas.

        Returns:
            int: Number of regions.
        """
        return len(self.regions)
