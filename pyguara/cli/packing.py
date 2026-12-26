"""Rectangle packers for `pyguara atlas`.

Each takes the rectangles to place, in the order to place them, and the
page size, and returns where each went as (page, x, y). The rectangles
already include any padding. A rectangle larger than a page is the
caller's to refuse before calling.
"""

from __future__ import annotations

from collections.abc import Callable

Placement = tuple[int, int, int]
"""Where a rectangle went: (page, x, y)."""

Packer = Callable[[list[tuple[int, int]], int, int], list[Placement]]


def shelf_pack(
    sizes: list[tuple[int, int]], page_width: int, page_height: int
) -> list[Placement]:
    """Lay rectangles left to right in rows, a row as tall as its first.

    Each rectangle goes on the first row with room for it, else a new row,
    else a new page. Fast, and wasteful when heights vary.
    """
    placements: list[Placement] = []
    rows: list[list[int]] = []  # [y, height, next free x]
    page = 0
    next_y = 0
    for width, height in sizes:
        row = next(
            (r for r in rows if r[2] + width <= page_width and height <= r[1]), None
        )
        if row is None:
            if next_y + height > page_height:
                page += 1
                rows = []
                next_y = 0
            row = [next_y, height, 0]
            rows.append(row)
            next_y += height
        placements.append((page, row[2], row[0]))
        row[2] += width
    return placements


def skyline_pack(
    sizes: list[tuple[int, int]], page_width: int, page_height: int
) -> list[Placement]:
    """Drop each rectangle where its top lands lowest, then leftmost.

    A page's packed outline is kept as a skyline of flat segments, and a
    rectangle rests on the highest segment it spans. Each goes on the first
    page with room. Denser than shelves on mixed sizes, and it packs
    downwards from the top, so a page cropped to what it holds stays small.

    Raises:
        ValueError: If a rectangle is larger than a page.
    """
    upright = [False] * len(sizes)
    placed = skyline_pack_turning(sizes, upright, page_width, page_height)
    return [placement for placement, _ in placed]


def skyline_pack_turning(
    sizes: list[tuple[int, int]],
    may_turn: list[bool],
    page_width: int,
    page_height: int,
) -> list[tuple[Placement, bool]]:
    """Pack as `skyline_pack` does, laying a rectangle on its side where that is lower.

    Args:
        sizes: The rectangles, in the order to place them.
        may_turn: For each, whether it may be turned a quarter.
        page_width: The width of a page.
        page_height: The height of a page.

    Returns:
        Where each went, and whether it is turned: a turned one takes its
        height across the page and its width down.

    Raises:
        ValueError: If a rectangle is larger than a page either way.
    """
    pages: list[list[list[int]]] = []  # per page: segments [x, y, width]
    placed: list[tuple[Placement, bool]] = []
    for (width, height), turns in zip(sizes, may_turn, strict=True):
        ways = [(width, height, False)]
        if turns and width != height:
            ways.append((height, width, True))
        for page in range(len(pages) + 1):
            if page == len(pages):
                pages.append([[0, 0, page_width]])
            spots = [
                (spot[1] + tall, spot[1], spot[0], wide, turned)
                for wide, tall, turned in ways
                if (
                    spot := _lowest_spot(
                        pages[page], wide, tall, page_width, page_height
                    )
                )
                is not None
            ]
            if spots:
                break
        else:
            raise ValueError(
                f"a {width}x{height} rectangle cannot fit a "
                f"{page_width}x{page_height} page"
            )
        bottom, y, x, wide, turned = min(spots)
        _raise_skyline(pages[page], x, bottom, wide)
        placed.append(((page, x, y), turned))
    return placed


def _lowest_spot(
    skyline: list[list[int]], width: int, height: int, page_width: int, page_height: int
) -> tuple[int, int] | None:
    """The segment start where a rectangle's top lands lowest, then leftmost."""
    best: tuple[int, int] | None = None
    for index, (x, _, _) in enumerate(skyline):
        if x + width > page_width:
            break
        # The rectangle rests on the highest segment under its width.
        y, covered, under = 0, 0, index
        while covered < width:
            y = max(y, skyline[under][1])
            covered += skyline[under][2]
            under += 1
        if y + height > page_height:
            continue
        if best is None or (y, x) < (best[1], best[0]):
            best = (x, y)
    return best


def _raise_skyline(skyline: list[list[int]], x: int, top: int, width: int) -> None:
    """Raise the skyline to `top` over [x, x + width), merging flat neighbours."""
    end = x + width
    kept: list[list[int]] = []
    for seg_x, seg_y, seg_width in skyline:
        seg_end = seg_x + seg_width
        if seg_end <= x or seg_x >= end:
            kept.append([seg_x, seg_y, seg_width])
            continue
        if seg_x < x:
            kept.append([seg_x, seg_y, x - seg_x])
        if seg_end > end:
            kept.append([end, seg_y, seg_end - end])
    kept.append([x, top, width])
    kept.sort(key=lambda segment: segment[0])
    merged: list[list[int]] = []
    for segment in kept:
        if merged and merged[-1][1] == segment[1]:
            merged[-1][2] += segment[2]
        else:
            merged.append(segment)
    skyline[:] = merged


PACKERS: dict[str, Packer] = {"skyline": skyline_pack, "shelf": shelf_pack}
"""The packers `pyguara atlas --packer` offers, by name."""
