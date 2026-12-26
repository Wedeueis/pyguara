#!/usr/bin/env python3
"""Sprite Atlas Generator CLI Tool.

Pack multiple sprite images into texture atlas pages. Generate both the packed images and JSON metadata for runtime loading.

Usage:
    pyguara atlas -i assets/sprites/ -o atlas.png -m atlas.json
    python -m pyguara.cli.atlas_generator --input assets/sprites/ --output atlas.png
"""

from __future__ import annotations

import hashlib
import json
import math
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import TYPE_CHECKING, Any

import click

from pyguara import __version__
from pyguara.cli._pillow import pillow_image
from pyguara.cli.packing import PACKERS, skyline_pack_turning
from pyguara.resources.meta import SpritesheetMeta, TextureMeta

if TYPE_CHECKING:
    from PIL import Image


@dataclass(frozen=True, slots=True)
class SpriteDetails:
    """What a sprite's `.meta` sidecar adds to its region.

    Attributes:
        pivot: Pixels from the source image's top-left, or None.
        nine_slice: `(left, top, right, bottom)` insets, or None.
    """

    pivot: tuple[float, float] | None = None
    nine_slice: tuple[int, int, int, int] | None = None


@dataclass
class SpriteSet:
    """The sprites read from a folder, ready to pack.

    Attributes:
        images: (name, image) for each sprite, and each spritesheet frame.
        details: Pivots and nine-slices, by sprite name, where a sidecar
            gave them.
        sequences: Each spritesheet's frame names, in order, by its name.
    """

    images: list[tuple[str, Image.Image]] = field(default_factory=list)
    details: dict[str, SpriteDetails] = field(default_factory=dict)
    sequences: dict[str, list[str]] = field(default_factory=dict)


class PackedSprite:
    """Represents a sprite that has been packed into the atlas."""

    def __init__(
        self,
        name: str,
        image: Image.Image,
        x: int,
        y: int,
        width: int,
        height: int,
        page: int = 0,
        offset: tuple[int, int] = (0, 0),
        original_size: tuple[int, int] | None = None,
        rotated: bool = False,
    ):
        """Initialize packed sprite data.

        Args:
            name (str): Sprite identifier (filename without extension).
            image (Image.Image): The image as it goes on the page: trimmed if
                trimming is on, and turned if `rotated`.
            x (int): X position in its page.
            y (int): Y position in its page.
            width (int): Its width on the page.
            height (int): Its height on the page.
            page: Which page it is on.
            offset: Where the trimmed image sat in the source image.
            original_size: The source image's size. None means untrimmed.
            rotated: Whether the image was turned a quarter clockwise.
        """
        self.name = name
        self.image = image
        self.x = x
        self.y = y
        self.width = width
        self.height = height
        self.page = page
        self.offset = offset
        self.original_size = original_size or (
            (height, width) if rotated else (width, height)
        )
        self.rotated = rotated


FITS = ("fixed", "tight", "pot")
"""How a page is sized once packed: the full `--size`, cropped to what it
holds, or cropped and rounded up to a power of two."""


class AtlasGenerator:
    """Packs sprites into atlas pages, and writes them with their metadata.

    Sprites go on the first page with room, by the chosen packer, and onto
    a new page once none has room.
    """

    def __init__(
        self,
        atlas_size: int = 2048,
        padding: int = 2,
        *,
        atlas_height: int | None = None,
        trim: bool = False,
        fit: str = "fixed",
        recursive: bool = True,
        packer: str = "skyline",
        extrude: int = 1,
        rotate: bool = False,
    ):
        """Initialize the atlas generator.

        Args:
            atlas_size (int): Maximum page width, and height unless
                `atlas_height` is given.
            padding (int): Padding between sprites to prevent bleeding.
            atlas_height: Maximum page height, for a page that is not square.
            trim: Cut each sprite's transparent border off before packing.
            fit: One of `FITS`.
            recursive: Walk subfolders, naming each sprite by its path.
            packer: A name in `PACKERS`: `skyline` packs mixed sizes
                densest, `shelf` lays plain rows.
            extrude: How many pixels of the padding around a sprite repeat
                its edge, so that a scaled or turned sprite blends with its
                own colour there and not with empty space. No more than
                `padding` is used.
            rotate: Let the skyline packer turn a sprite a quarter clockwise
                where it fits better. Only a sprite or a table draws it.

        Raises:
            ValueError: If a size is not positive, padding or `extrude` is
                negative, `fit` is not one of `FITS`, `packer` is unknown, or
                `rotate` is asked of another packer than `skyline`.
        """
        if atlas_size <= 0 or (atlas_height is not None and atlas_height <= 0):
            raise ValueError("an atlas page must be at least 1x1 pixel")
        if padding < 0:
            raise ValueError(f"padding cannot be negative, got {padding}")
        if extrude < 0:
            raise ValueError(f"extrude cannot be negative, got {extrude}")
        if fit not in FITS:
            raise ValueError(f"fit must be one of {', '.join(FITS)}, not {fit!r}")
        if packer not in PACKERS:
            raise ValueError(
                f"packer must be one of {', '.join(PACKERS)}, not {packer!r}"
            )
        if rotate and packer != "skyline":
            raise ValueError(f"only the skyline packer can rotate, not {packer!r}")
        self.atlas_size = atlas_size
        self.atlas_height = atlas_height if atlas_height is not None else atlas_size
        self.padding = padding
        self.trim = trim
        self.fit = fit
        self.recursive = recursive
        self.packer = packer
        self.extrude = min(extrude, padding)
        self.rotate = rotate

    def load_images(
        self,
        input_path: Path,
        exclude: set[Path] | None = None,
    ) -> list[tuple[str, Image.Image]]:
        """Load the images `load_sprites` reads, without their details.

        Raises:
            ValueError: As `load_sprites` raises it.
        """
        return self.load_sprites(input_path, exclude).images

    def load_sprites(
        self,
        input_path: Path,
        exclude: set[Path] | None = None,
    ) -> SpriteSet:
        """Load all images from a directory, and its subfolders if `recursive`.

        A sprite is named by its path below `input_path`, without the
        extension and with `/` between folders: `enemies/goblin`. Files and
        folders whose names start with a dot are skipped. A `.meta` sidecar
        (`goblin.png.meta`) can give a pivot and nine-slice insets, or cut
        a spritesheet into frames named `goblin/0`, `goblin/1` and so on.

        Args:
            input_path (Path): Directory containing sprite images.
            exclude (Optional[Set[Path]]): Resolved paths to skip (e.g. the
                atlas the caller is about to write into this same directory).

        Returns:
            The images, their details and the spritesheets' frame sequences.

        Raises:
            ValueError: If no images found, the path is invalid, two files
                share a name (``hero.png`` and ``hero.jpg`` would both claim the
                region name ``hero`` and silently overwrite each other), or a
                sidecar is malformed.
        """
        if not input_path.exists():
            raise ValueError(f"Input path does not exist: {input_path}")

        if not input_path.is_dir():
            raise ValueError(f"Input path is not a directory: {input_path}")

        pillow = pillow_image()
        excluded = exclude or set()
        loaded = SpriteSet()
        images = loaded.images
        stems: dict[str, list[str]] = {}
        supported_formats = {".png", ".jpg", ".jpeg", ".bmp", ".tga"}

        candidates = input_path.rglob("*") if self.recursive else input_path.iterdir()
        for file_path in sorted(candidates):
            relative = file_path.relative_to(input_path)
            if any(part.startswith(".") for part in relative.parts):
                continue
            if file_path.suffix.lower() not in supported_formats:
                continue
            if not file_path.is_file():
                continue
            if file_path.resolve() in excluded:
                continue
            try:
                # Closed here, not when the image is collected: Pillow
                # reads lazily, and an open file cannot be replaced or
                # deleted on Windows. `convert` returns a loaded copy even
                # when the mode already matches.
                with pillow.open(file_path) as opened:
                    img: Image.Image = opened.convert("RGBA")
            except Exception as e:
                print(f"Warning: Failed to load {file_path}: {e}")
                continue
            name = relative.with_suffix("").as_posix()
            stems.setdefault(name, []).append(relative.as_posix())
            meta = _read_sidecar(file_path)
            if isinstance(meta, SpritesheetMeta):
                frames = _frames(img, meta, file_path)
                details = _details(
                    meta, (meta.frame_width, meta.frame_height), file_path
                )
                names = [f"{name}/{index}" for index in range(len(frames))]
                loaded.sequences[name] = names
                images.extend(zip(names, frames, strict=True))
                if details != SpriteDetails():
                    loaded.details.update(dict.fromkeys(names, details))
            else:
                images.append((name, img))
                if meta is not None:
                    details = _details(meta, img.size, file_path)
                    if details != SpriteDetails():
                        loaded.details[name] = details

        collisions = {stem: files for stem, files in stems.items() if len(files) > 1}
        if collisions:
            detail = "; ".join(
                f"{stem!r} <- {', '.join(sorted(files))}"
                for stem, files in sorted(collisions.items())
            )
            raise ValueError(
                f"Multiple files map to the same atlas region name in "
                f"{input_path}: {detail}. Rename or remove the duplicates."
            )

        if not images:
            raise ValueError(f"No valid images found in {input_path}")

        return loaded

    def pack(
        self, images: list[tuple[str, Image.Image]]
    ) -> tuple[Image.Image, dict[str, Any]]:
        """Pack images into a one-page atlas.

        Args:
            images (List[Tuple[str, Image.Image]]): List of (name, image) tuples.

        Returns:
            Tuple[Image.Image, Dict[str, Any]]: The atlas image and metadata dict.

        Raises:
            ValueError: If two sprites share a name, a sprite does not fit a
                page in either dimension, or the sprites need several pages.
        """
        pages, metadata = self.pack_pages(images)
        if len(pages) > 1:
            raise ValueError(
                f"Atlas size {self.atlas_size}x{self.atlas_height} is too small "
                f"to fit all sprites on one page: they need {len(pages)}. "
                f"Increase --size, or write metadata (-m) to get several pages."
            )
        return pages[0], metadata

    def pack_pages(
        self,
        images: list[tuple[str, Image.Image]],
        details: dict[str, SpriteDetails] | None = None,
        sequences: dict[str, list[str]] | None = None,
    ) -> tuple[list[Image.Image], dict[str, Any]]:
        """Pack images into as many pages as they need.

        A sprite with nine-slice insets is never trimmed or turned, since its
        insets are measured from its edges.

        Args:
            images: List of (name, image) tuples.
            details: Pivots and nine-slices by sprite name, for the metadata.
            sequences: Frame names by spritesheet name, for the metadata.

        Returns:
            The page images, and the metadata. Each region names its page;
            `pages` lists each page's size, and `generate()` adds its file.

        Raises:
            ValueError: If two sprites share a name, or a sprite does not fit
                a page in either dimension.
        """
        names = [name for name, _ in images]
        dupes = sorted({n for n in names if names.count(n) > 1})
        if dupes:
            raise ValueError(
                f"Duplicate sprite name(s) passed to pack(): {', '.join(dupes)}. "
                f"Region names must be unique."
            )

        if not images:
            raise ValueError("there are no sprites to pack")
        details = details or {}
        sources = [
            (
                *(
                    _trimmed(img)
                    if self.trim
                    and details.get(name, SpriteDetails()).nine_slice is None
                    else (img, (0, 0))
                ),
                name,
                img.size,
            )
            for name, img in images
        ]
        # The order each packer does best with; the name breaks ties so the
        # layout does not depend on the input order.
        if self.packer == "shelf":
            sources.sort(key=lambda source: (-source[0].height, source[2]))
        elif self.rotate:
            sources.sort(
                key=lambda source: (
                    -max(source[0].size),
                    -min(source[0].size),
                    source[2],
                )
            )
        else:
            sources.sort(
                key=lambda source: (-source[0].height, -source[0].width, source[2])
            )

        padded: list[tuple[int, int]] = []
        may_turn: list[bool] = []
        for img, _offset, name, _size in sources:
            width = img.width + self.padding * 2
            height = img.height + self.padding * 2
            turns = (
                self.rotate and details.get(name, SpriteDetails()).nine_slice is None
            )
            if (width > self.atlas_size or height > self.atlas_height) and not (
                turns and height <= self.atlas_size and width <= self.atlas_height
            ):
                # Both dimensions: a sprite wider than the atlas would
                # otherwise be clipped by Image.paste while its metadata kept
                # the full width.
                raise ValueError(
                    f"Atlas size {self.atlas_size}x{self.atlas_height} "
                    f"is too small to fit all sprites "
                    f"(sprite {name!r} needs {width}x{height}px including "
                    f"padding). Try increasing --size or reducing sprite count."
                )
            padded.append((width, height))
            may_turn.append(turns)

        page_size = (self.atlas_size, self.atlas_height)
        if self.rotate:
            placed = skyline_pack_turning(padded, may_turn, *page_size)
        else:
            placed = [
                (placement, False)
                for placement in PACKERS[self.packer](padded, *page_size)
            ]
        packed_sprites = []
        for (img, offset, name, original_size), ((page, x, y), turned) in zip(
            sources, placed, strict=True
        ):
            if turned:
                # Pillow counts its angles the other way round.
                img = img.transpose(pillow_image().Transpose.ROTATE_270)
            packed_sprites.append(
                PackedSprite(
                    name,
                    img,
                    x + self.padding,
                    y + self.padding,
                    img.width,
                    img.height,
                    page=page,
                    offset=offset,
                    original_size=original_size,
                    rotated=turned,
                )
            )
        page = max(sprite.page for sprite in packed_sprites)

        sizes = [self._page_size(packed_sprites, index) for index in range(page + 1)]
        new = pillow_image().new
        pages = [new("RGBA", size, (0, 0, 0, 0)) for size in sizes]
        for sprite in packed_sprites:
            # Copied, not blended with the empty page, which would darken
            # and thin whatever is half transparent.
            pages[sprite.page].paste(
                _extruded(sprite.image, self.extrude),
                (sprite.x - self.extrude, sprite.y - self.extrude),
            )

        metadata = {
            "atlas_size": list(sizes[0]),
            "padding": self.padding,
            "sprite_count": len(packed_sprites),
            "pages": [{"size": list(size)} for size in sizes],
            "regions": {
                sprite.name: {
                    "x": sprite.x,
                    "y": sprite.y,
                    "width": sprite.width,
                    "height": sprite.height,
                    "original_size": list(sprite.original_size),
                    "offset": list(sprite.offset),
                    "page": sprite.page,
                    **({"rotated": True} if sprite.rotated else {}),
                    **_detail_fields(details.get(sprite.name)),
                }
                for sprite in sorted(packed_sprites, key=lambda s: s.name)
            },
        }
        if sequences:
            metadata["sequences"] = {
                name: sequences[name] for name in sorted(sequences)
            }

        return pages, metadata

    def _page_size(self, sprites: list[PackedSprite], page: int) -> tuple[int, int]:
        """Return the size page `page` is written at, given `fit`."""
        if self.fit == "fixed":
            return self.atlas_size, self.atlas_height
        on_page = [sprite for sprite in sprites if sprite.page == page]
        width = max(sprite.x + sprite.width + self.padding for sprite in on_page)
        height = max(sprite.y + sprite.height + self.padding for sprite in on_page)
        if self.fit == "pot":
            width = min(_power_of_two(width), self.atlas_size)
            height = min(_power_of_two(height), self.atlas_height)
        return width, height

    def source_hash(
        self, input_path: Path, output_path: Path, metadata_path: Path | None
    ) -> str:
        """A hash of every input file's bytes and of this generator's settings.

        Two builds with the same hash write the same atlas, so a build whose
        metadata already holds it can be skipped. File times are left out,
        so a fresh checkout of unchanged sprites hashes the same.
        """
        digest = hashlib.sha256()
        digest.update(f"{__version__}|{sorted(vars(self).items())!r}".encode())
        for path in _source_files(
            input_path, output_path, metadata_path, recursive=self.recursive
        ):
            digest.update(path.relative_to(input_path).as_posix().encode() + b"\0")
            digest.update(hashlib.sha256(path.read_bytes()).digest())
        return digest.hexdigest()

    def generate_if_changed(
        self, input_path: Path, output_path: Path, metadata_path: Path
    ) -> bool:
        """Generate the atlas unless the last build was from the same inputs.

        The last build is the one `metadata_path` records, and it counts only
        while all its pages are still there.

        Returns:
            True if it built, False if it skipped.

        Raises:
            ValueError: As `generate()` raises it.
        """
        current = self.source_hash(input_path, output_path, metadata_path)
        if _built_from(current, output_path, metadata_path):
            print(f"Atlas is up to date: {output_path}")
            return False
        self.generate(input_path, output_path, metadata_path)
        recorded = json.loads(metadata_path.read_text(encoding="utf-8"))
        recorded["source_hash"] = current
        metadata_path.write_text(json.dumps(recorded, indent=2), encoding="utf-8")
        return True

    def generate(
        self,
        input_path: Path,
        output_path: Path,
        metadata_path: Path | None = None,
    ) -> None:
        """Generate atlas from input directory.

        A second page and later are written beside `output_path` as
        `<name>_1.png`, `<name>_2.png` and so on, and need `metadata_path`,
        since only the metadata says which page holds a sprite.

        Args:
            input_path (Path): Directory containing sprite images.
            output_path (Path): Path for output atlas image.
            metadata_path (Optional[Path]): Path for JSON metadata file.

        Raises:
            ValueError: If the sprites need several pages and there is no
                `metadata_path`, or `pack_pages()` refuses them.
        """
        # Never re-ingest our own output when it is written back into the
        # input directory (a common -i/-o overlap), including the extra pages
        # a previous run wrote.
        previous_pages = _previous_pages(output_path, metadata_path)
        exclude = {output_path.resolve(), *(p.resolve() for p in previous_pages)}
        if metadata_path is not None:
            exclude.add(metadata_path.resolve())

        print(f"Loading images from: {input_path}")
        sprites = self.load_sprites(input_path, exclude=exclude)
        images = sprites.images
        print(f"Loaded {len(images)} images")

        print("Packing atlas...")
        if metadata_path is None:
            atlas_image, metadata = self.pack(images)
            page_images = [atlas_image]
        else:
            page_images, metadata = self.pack_pages(
                images, sprites.details, sprites.sequences
            )

        page_paths = [output_path] + [
            output_path.with_name(f"{output_path.stem}_{index}.png")
            for index in range(1, len(page_images))
        ]
        for entry, path in zip(metadata["pages"], page_paths, strict=True):
            entry["image"] = path.name

        # Create output directory if needed
        output_path.parent.mkdir(parents=True, exist_ok=True)

        for image, path in zip(page_images, page_paths, strict=True):
            print(f"Saving atlas page to: {path}")
            image.save(path, "PNG")
        # A page the previous run wrote and this one did not would be
        # mistaken for a sprite by the next run.
        for stale in set(previous_pages) - set(page_paths):
            stale.unlink(missing_ok=True)

        # Save metadata if requested
        if metadata_path:
            metadata_path.parent.mkdir(parents=True, exist_ok=True)
            print(f"Saving metadata to: {metadata_path}")
            with open(metadata_path, "w", encoding="utf-8") as f:
                json.dump(metadata, f, indent=2)

        print(
            f"Atlas generation complete: {metadata['sprite_count']} sprites "
            f"packed on {len(page_images)} page(s)"
        )


SIDECAR_TYPES: dict[str, type[TextureMeta]] = {
    "texture": TextureMeta,
    "spritesheet": SpritesheetMeta,
}


def _read_sidecar(image_path: Path) -> TextureMeta | None:
    """Read `image_path`'s `.meta` sidecar, or None if it has none.

    Raises:
        ValueError: If the sidecar is not JSON, names a type other than
            texture or spritesheet, or has a field the type does not.
    """
    sidecar = image_path.with_name(image_path.name + ".meta")
    if not sidecar.is_file():
        return None
    try:
        data = json.loads(sidecar.read_text(encoding="utf-8"))
    except ValueError as e:
        raise ValueError(f"{sidecar}: not valid JSON: {e}") from e
    if not isinstance(data, dict):
        raise ValueError(f"{sidecar}: expected a JSON object")
    kind = data.pop("type", "texture")
    meta_type = SIDECAR_TYPES.get(kind)
    if meta_type is None:
        raise ValueError(
            f"{sidecar}: type must be one of {', '.join(SIDECAR_TYPES)}, not {kind!r}"
        )
    unknown = sorted(set(data) - {f.name for f in fields(meta_type)})
    if unknown:
        raise ValueError(f"{sidecar}: unknown field(s) for {kind}: {unknown}")
    return meta_type(**data)


def _details(
    meta: TextureMeta, size: tuple[int, int], source: Path | None = None
) -> SpriteDetails:
    """Check a sidecar's pivot and nine-slice against the sprite's size.

    Raises:
        ValueError: If the pivot is not two finite numbers, or the insets
            are not four non-negative integers that fit the sprite.
    """
    where = f"{source}.meta: " if source is not None else ""
    pivot = None
    raw_pivot: object = meta.pivot
    if raw_pivot is not None:
        if (
            not isinstance(raw_pivot, list)
            or len(raw_pivot) != 2
            or not all(
                isinstance(v, int | float)
                and not isinstance(v, bool)
                and math.isfinite(v)
                for v in raw_pivot
            )
        ):
            raise ValueError(
                f"{where}pivot must be [x, y] in pixels, got {raw_pivot!r}"
            )
        pivot = (float(raw_pivot[0]), float(raw_pivot[1]))
    insets = None
    raw_insets: object = meta.nine_slice
    if raw_insets is not None:
        if (
            not isinstance(raw_insets, list)
            or len(raw_insets) != 4
            or not all(
                isinstance(v, int) and not isinstance(v, bool) for v in raw_insets
            )
            or min(raw_insets) < 0
        ):
            raise ValueError(
                f"{where}nine_slice must be [left, top, right, bottom] in "
                f"pixels, got {raw_insets!r}"
            )
        left, top, right, bottom = (int(v) for v in raw_insets)
        if left + right > size[0] or top + bottom > size[1]:
            raise ValueError(
                f"{where}nine_slice {raw_insets} does not fit a "
                f"{size[0]}x{size[1]} sprite"
            )
        insets = (left, top, right, bottom)
    return SpriteDetails(pivot=pivot, nine_slice=insets)


def _frames(
    sheet: Image.Image, meta: SpritesheetMeta, source: Path
) -> list[Image.Image]:
    """Cut a sheet into its frames, row by row, as `SpriteSheet` does.

    Raises:
        ValueError: If the grid's numbers are out of range, no frame fits
            the sheet, or `frame_count` is more than the grid holds.
    """
    if meta.frame_width <= 0 or meta.frame_height <= 0:
        raise ValueError(f"{source}.meta: frame_width and frame_height must be above 0")
    if meta.margin < 0 or meta.spacing < 0 or meta.frame_count < 0:
        raise ValueError(
            f"{source}.meta: margin, spacing and frame_count cannot be negative"
        )
    stride_x = meta.frame_width + meta.spacing
    stride_y = meta.frame_height + meta.spacing
    cols = max(0, (sheet.width - 2 * meta.margin + meta.spacing) // stride_x)
    rows = max(0, (sheet.height - 2 * meta.margin + meta.spacing) // stride_y)
    cells = cols * rows
    if cells == 0:
        raise ValueError(
            f"{source}: no {meta.frame_width}x{meta.frame_height} frame fits a "
            f"{sheet.width}x{sheet.height} sheet"
        )
    if meta.frame_count > cells:
        raise ValueError(
            f"{source}.meta: frame_count {meta.frame_count} is more than the "
            f"{cells} frames the grid holds"
        )
    count = meta.frame_count or cells
    frames = []
    for index in range(count):
        left = meta.margin + (index % cols) * stride_x
        top = meta.margin + (index // cols) * stride_y
        frames.append(
            sheet.crop((left, top, left + meta.frame_width, top + meta.frame_height))
        )
    return frames


def _detail_fields(details: SpriteDetails | None) -> dict[str, Any]:
    """The metadata fields a sprite's details add, none when it has none."""
    if details is None:
        return {}
    extra: dict[str, Any] = {}
    if details.pivot is not None:
        extra["pivot"] = list(details.pivot)
    if details.nine_slice is not None:
        extra["nine_slice"] = list(details.nine_slice)
    return extra


def _source_files(
    input_path: Path,
    output_path: Path,
    metadata_path: Path | None,
    *,
    recursive: bool = True,
) -> list[Path]:
    """Every file under `input_path` a build could read, outputs left out.

    Wider than the images a build packs: a sidecar or a file that is about
    to become an image counts too, so a watch sees every edit.
    """
    outputs = {
        output_path.resolve(),
        *(p.resolve() for p in _previous_pages(output_path, metadata_path)),
    }
    if metadata_path is not None:
        outputs.add(metadata_path.resolve())
    return sorted(
        path
        for path in (input_path.rglob("*") if recursive else input_path.iterdir())
        if path.is_file()
        and not any(part.startswith(".") for part in path.relative_to(input_path).parts)
        and path.resolve() not in outputs
    )


def _built_from(source_hash: str, output_path: Path, metadata_path: Path) -> bool:
    """Whether `metadata_path` records a build from `source_hash` whose pages remain."""
    try:
        recorded = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(recorded, dict) or recorded.get("source_hash") != source_hash:
        return False
    pages = recorded.get("pages", [])
    names = [entry.get("image") for entry in pages if isinstance(entry, dict)]
    return bool(names) and all(
        isinstance(name, str) and output_path.with_name(name).is_file()
        for name in names
    )


def _snapshot(
    input_path: Path,
    output_path: Path,
    metadata_path: Path | None,
    *,
    recursive: bool = True,
) -> list[tuple[str, int, int]]:
    """Each input file's path, modification time and size: cheap to compare."""
    snapshot = []
    for path in _source_files(
        input_path, output_path, metadata_path, recursive=recursive
    ):
        try:
            stat = path.stat()
        except OSError:
            continue
        snapshot.append((path.as_posix(), stat.st_mtime_ns, stat.st_size))
    return snapshot


def watch_atlas(
    generator: AtlasGenerator,
    input_path: Path,
    output_path: Path,
    metadata_path: Path,
    *,
    interval: float = 0.5,
    should_stop: Callable[[], bool] = lambda: False,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Build the atlas, then rebuild it whenever a file under `input_path` changes.

    A change is acted on once the folder has held still for one `interval`,
    so a save that writes several files rebuilds once. A failed build is
    reported and the watch goes on, since the next save may fix it.

    Returns:
        How many builds ran, skipped ones not counted.
    """

    def look() -> list[tuple[str, int, int]]:
        return _snapshot(
            input_path, output_path, metadata_path, recursive=generator.recursive
        )

    builds = 0

    def build() -> None:
        nonlocal builds
        try:
            if generator.generate_if_changed(input_path, output_path, metadata_path):
                builds += 1
        except Exception as e:
            print(f"Error: {e}", file=sys.stderr)

    build()
    seen = look()
    while not should_stop():
        sleep(interval)
        current = look()
        if current == seen:
            continue
        # Wait for the folder to hold still before building.
        while not should_stop():
            sleep(interval)
            settled = look()
            if settled == current:
                break
            current = settled
        build()
        seen = look()
    return builds


def _extruded(image: Image.Image, border: int) -> Image.Image:
    """Return `image` with its edge pixels repeated `border` pixels outwards."""
    if border == 0:
        return image
    width, height = image.size
    result: Image.Image = pillow_image().new(
        "RGBA", (width + 2 * border, height + 2 * border)
    )
    result.paste(image, (border, border))
    # The columns first, so that the rows carry the corners with them.
    for source, target in ((0, 0), (width - 1, border + width)):
        edge = image.crop((source, 0, source + 1, height))
        result.paste(edge.resize((border, height)), (target, border))
    for source, target in ((border, 0), (border + height - 1, border + height)):
        edge = result.crop((0, source, result.width, source + 1))
        result.paste(edge.resize((result.width, border)), (0, target))
    return result


def _trimmed(image: Image.Image) -> tuple[Image.Image, tuple[int, int]]:
    """Cut `image`'s fully transparent border off, keeping where it was.

    A wholly transparent image keeps one transparent pixel, so it still has
    a region to look up.
    """
    box = image.getchannel("A").getbbox()
    if box is None:
        return image.crop((0, 0, 1, 1)), (0, 0)
    return image.crop(box), (box[0], box[1])


def _power_of_two(value: int) -> int:
    return 1 << max(value - 1, 0).bit_length()


def _previous_pages(output_path: Path, metadata_path: Path | None) -> list[Path]:
    """Return the extra pages an earlier run recorded in `metadata_path`."""
    if metadata_path is None or not metadata_path.is_file():
        return []
    try:
        previous = json.loads(metadata_path.read_text(encoding="utf-8"))
        entries = previous.get("pages", [])[1:]
        names = [entry["image"] for entry in entries]
    except (ValueError, TypeError, KeyError, AttributeError):
        return []
    return [
        output_path.with_name(name)
        for name in names
        if isinstance(name, str) and name == Path(name).name
    ]


def _parse_size(
    _ctx: click.Context, _param: click.Parameter, value: str
) -> tuple[int, int]:
    width, _, height = value.lower().partition("x")
    try:
        size = (int(width), int(height or width))
    except ValueError:
        raise click.BadParameter(
            f"expected a size such as 2048 or 2048x1024, not {value!r}"
        ) from None
    if min(size) <= 0:
        raise click.BadParameter(f"a page must be at least 1x1, not {value!r}")
    return size


@click.command()
@click.option(
    "-i",
    "--input",
    "input_dir",
    type=click.Path(exists=True, file_okay=False, dir_okay=True, path_type=Path),
    required=True,
    help="Input directory containing sprite images",
)
@click.option(
    "-o",
    "--output",
    type=click.Path(file_okay=True, dir_okay=False, path_type=Path),
    required=True,
    help="Output path for atlas image (PNG)",
)
@click.option(
    "-m",
    "--metadata",
    type=click.Path(file_okay=True, dir_okay=False, path_type=Path),
    default=None,
    help="Output path for JSON metadata (optional)",
)
@click.option(
    "-s",
    "--size",
    default="2048",
    callback=_parse_size,
    help="Largest page: 2048 for a square, or 2048x1024 (default: 2048)",
)
@click.option(
    "-p",
    "--padding",
    type=int,
    default=2,
    help="Padding between sprites (default: 2)",
)
@click.option(
    "--extrude",
    type=click.IntRange(min=0),
    default=1,
    help="Pixels of the padding that repeat a sprite's edge, against seams "
    "when it is scaled or turned; at most --padding (default: 1)",
)
@click.option(
    "--trim/--no-trim",
    default=False,
    help="Cut each sprite's transparent border off, recording the offset",
)
@click.option(
    "--fit",
    type=click.Choice(FITS),
    default="fixed",
    help="Page size: the full --size, tight to what it holds, or tight "
    "rounded up to a power of two (default: fixed)",
)
@click.option(
    "--recursive/--flat",
    default=True,
    help="Take sprites from subfolders too, named by path such as "
    "enemies/goblin (default: recursive)",
)
@click.option(
    "--packer",
    type=click.Choice(list(PACKERS)),
    default="skyline",
    help="skyline packs mixed sizes densest; shelf lays plain rows, as "
    "older versions did (default: skyline)",
)
@click.option(
    "--rotate/--no-rotate",
    default=False,
    help="Turn a sprite on its side where that packs denser. For atlases "
    "that only sprites and tables draw from",
)
@click.option(
    "--incremental",
    is_flag=True,
    help="Skip the build when the sprites and settings match the last one, "
    "as recorded in -m",
)
@click.option(
    "--watch",
    is_flag=True,
    help="Build, then rebuild whenever a file under -i changes, until Ctrl+C. Needs -m",
)
def atlas(
    input_dir: Path,
    output: Path,
    metadata: Path | None,
    size: tuple[int, int],
    padding: int,
    extrude: int,
    trim: bool,
    fit: str,
    recursive: bool,
    packer: str,
    rotate: bool,
    incremental: bool,
    watch: bool,
) -> None:  # noqa: D301  (\b is Click's no-wrap marker; r""" would defeat it)
    """Generate a sprite atlas from multiple images.

    Pack sprites from INPUT directory into a texture atlas. Sprites that overflow a page go on the next,
    which needs metadata (-m) to say which page holds each sprite.

    \b
    Examples:
      # Basic usage
      pyguara atlas -i assets/sprites/ -o atlas.png
      # With metadata
      pyguara atlas -i assets/sprites/ -o atlas.png -m atlas.json
      # Custom size and padding
      pyguara atlas -i assets/sprites/ -o atlas.png -s 4096 -p 4
      # Trimmed, on 1024x512 pages cropped to a power of two
      pyguara atlas -i sprites/ -o atlas.png -m atlas.json -s 1024x512 \\
        --trim --fit pot
    """
    try:
        generator = AtlasGenerator(
            atlas_size=size[0],
            padding=padding,
            atlas_height=size[1],
            trim=trim,
            fit=fit,
            recursive=recursive,
            packer=packer,
            extrude=extrude,
            rotate=rotate,
        )
        if (incremental or watch) and metadata is None:
            raise click.UsageError("--incremental and --watch need -m")
        if watch:
            assert metadata is not None
            click.echo(f"Watching {input_dir}; Ctrl+C to stop")
            try:
                watch_atlas(generator, input_dir, output, metadata)
            except KeyboardInterrupt:
                return
        elif incremental:
            assert metadata is not None
            generator.generate_if_changed(input_dir, output, metadata)
        else:
            generator.generate(
                input_path=input_dir,
                output_path=output,
                metadata_path=metadata,
            )
    except click.UsageError:
        raise
    except Exception as e:
        click.echo(click.style(f"Error: {e}", fg="red"), err=True)
        raise SystemExit(1) from e


def main() -> None:
    """Entry point for ``python -m pyguara.cli.atlas_generator``.

    Delegates to the :func:`atlas` Click command, so the module-level
    invocation and ``pyguara atlas`` share one option surface.
    """
    atlas.main(prog_name="pyguara.cli.atlas_generator")


if __name__ == "__main__":
    main()
