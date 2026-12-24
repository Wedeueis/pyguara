"""Every demo the pygame backend draws, the wgpu backend draws the same.

`test_wgpu_pixels.py` holds the renderer to pygame one call at a time.
This does it over whole frames of real games: each demo is rendered on
both backends and every pixel must be within 2/255.

Each render pins the clock (see `_demo_frame.py`) and the hash seed.
The pygame frame is rendered twice, and a demo whose two pygame frames
differ fails as unreproducible.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.integration.test_demos_render import DEMOS_THAT_DRAW
from tests.integration.test_wgpu_graph_demos import GRAPH_DEMOS

# The demos that run on pygame. Those built on the render graph choose wgpu
# themselves, so both runs here would draw on wgpu and agree trivially; they
# are held to their golden frames in `test_wgpu_graph_demos.py` instead.
PYGAME_DEMOS = sorted(set(DEMOS_THAT_DRAW) - set(GRAPH_DEMOS))

_SCRIPT = Path(__file__).with_name("_demo_frame.py")

# Two renderers blending in floats and in bytes round differently by one.
TOLERANCE = 2

# Pixels a demo's text may differ by, beyond `TOLERANCE`. Both renderers draw
# the bundled face, both hinting it (FreeType on pygame, skrifa on wgpu), but
# their rasterisers shade glyph edges a little differently (see
# `test_wgpu_pixels.TestText`). Measured 2026-11-12, plus a quarter:
# net_horde 2113, tilemap_authoring 266, ui_scene_graph 89, vinagre_matilha
# 1845 -- a third of what they were before hinting; correicao 604, measured
# 2026-11-24 over its ground colour, where every glyph edge shows (over
# black, most of that shading was too dark to count). Every other demo is held
# to zero, so a budget hides nothing but text, and a demo gaining text fails
# loudly rather than quietly earning one.
TEXT_BUDGET = {
    "boitata": 740,
    "correicao": 755,
    "net_horde": 2650,
    "tilemap_authoring": 340,
    "ui_scene_graph": 115,
    "vinagre_matilha": 2310,
}

# Pixels a demo's turned sprites may differ by. pygame's `rotate` resamples
# the image and the GPU samples it, so a sprite at an angle that is not a
# quarter turn never matches exactly (`test_wgpu_pixels` holds the two
# within a bound, and to the same direction). Measured 2026-11-23, plus a
# quarter: correicao 80, its calango; physics_integration 766, its ramp and
# tumbling crates (2026-12-22). Kept apart from `TEXT_BUDGET` so
# neither budget hides the other's kind of difference.
ROTATED_SPRITE_BUDGET = {
    "correicao": 100,
    "physics_integration": 960,
}

# Pixels that hundreds of glows between two pixels may differ by. Both
# renderers put a sprite on the nearer one, and break a tie, or what `f32`
# rounds to one, differently: a few glows sit one pixel over. Where many
# overlap, adding them in bytes and in floats drifts apart by three or four.
# Measured 2026-12-22 at 776 for boitata's 1,700 glows, and doubled, since
# which of them are near a tie is chance.
GLOW_BUDGET = {"boitata": 1550}


def _frame(demo: str, backend: str, out: Path) -> tuple[int, int, bytes]:
    """Render `demo` on `backend` in a fresh interpreter and read its frame."""
    completed = subprocess.run(  # noqa: S603 - our own interpreter and script
        [sys.executable, str(_SCRIPT), demo, str(out)],
        capture_output=True,
        text=True,
        timeout=300,
        env={
            **os.environ,
            "SDL_VIDEODRIVER": "dummy",
            "PYGUARA_WINDOW": "offscreen",
            "SDL_AUDIODRIVER": "dummy",
            "PYGUARA_BACKEND": backend,
            "PYTHONHASHSEED": "0",
        },
        check=False,
    )
    if completed.returncode != 0:
        tail = completed.stderr[-3000:]
        if backend == "wgpu" and "graphics device could not be opened" in tail:
            pytest.skip(f"no graphics adapter for wgpu: {tail.splitlines()[-1]}")
        raise AssertionError(f"{demo} on {backend} failed:\n{tail}")
    data = out.read_bytes()
    width = int.from_bytes(data[:4], "little")
    height = int.from_bytes(data[4:8], "little")
    return width, height, data[8:]


def _differing(first: bytes, second: bytes) -> int:
    """Count pixels whose channels differ by more than `TOLERANCE`."""
    import numpy as np

    a = np.frombuffer(first, dtype=np.uint8).reshape(-1, 3).astype(np.int16)
    b = np.frombuffer(second, dtype=np.uint8).reshape(-1, 3).astype(np.int16)
    return int((np.abs(a - b).max(axis=1) > TOLERANCE).sum())


@pytest.mark.integration
@pytest.mark.parametrize("demo", PYGAME_DEMOS)
def test_the_demo_draws_the_same_frame_on_wgpu(demo: str, tmp_path: Path) -> None:
    """The wgpu frame matches the pygame frame of the same demo."""
    reference = _frame(demo, "pygame", tmp_path / "pygame.rgb")
    again = _frame(demo, "pygame", tmp_path / "pygame-again.rgb")
    assert _differing(reference[2], again[2]) == 0, (
        f"{demo} draws a different frame each run on pygame alone, so a "
        f"difference on wgpu could not be told from it"
    )

    drawn = _frame(demo, "wgpu", tmp_path / "wgpu.rgb")
    assert drawn[:2] == reference[:2], "the frames are not the same size"
    differing = _differing(reference[2], drawn[2])
    allowed = sum(
        budget.get(demo, 0)
        for budget in (TEXT_BUDGET, ROTATED_SPRITE_BUDGET, GLOW_BUDGET)
    )
    assert differing <= allowed, (
        f"{demo}: {differing} pixels differ from the pygame frame, against "
        f"{allowed} allowed for its text and sprites. Reproduce with "
        f"tests/integration/_demo_frame.py on each backend"
    )
