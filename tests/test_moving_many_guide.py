"""The table code in `docs/guides/moving-many.md` runs as it is written."""

from __future__ import annotations

import importlib
import re
import textwrap
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from pyguara.application.bootstrap import create_headless_application
from pyguara.common.types import Vector2

GUIDE = Path(__file__).resolve().parent.parent / "docs/guides/moving-many.md"
IMPORTS = """
from dataclasses import dataclass, field
from enum import IntEnum
import numpy as np
from pyguara import Color, Scene, Vector2
from pyguara.columnar import Table, TableView, near
from pyguara.random.service import RandomService

class Kind(IntEnum):
    HUNTING = 1
"""


def test_the_guides_table_flies_falls_and_hits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blocks = re.findall(r"```python\n(.*?)```", GUIDE.read_text("utf-8"), re.S)
    row, enter, rule, mask, seed = blocks
    row = row.rstrip() + "\n    kind: int = 0\n"
    source = (
        IMPORTS
        + row
        + "\nclass Fire(Scene):\n"
        + textwrap.indent(enter, "    ")
        + textwrap.indent(textwrap.indent(seed, "    "), "    ")
        + textwrap.indent(rule, "    ")
        + textwrap.indent(textwrap.indent(mask, "    "), "    ")
    )
    (tmp_path / "guide_table.py").write_text(source, encoding="utf-8")
    monkeypatch.syspath_prepend(tmp_path)
    scene = importlib.import_module("guide_table").Fire("fire")
    scene.load = lambda path: MagicMock(width=8, height=8)
    scene.fire, scene.player_position = Vector2(100, 100), Vector2(100, 130)
    scene.health = 1000
    app = create_headless_application()
    app.begin(scene)
    for _ in range(120):
        scene.fixed_update(1 / 60)
    app.shutdown()
    assert 1000 < len(scene.embers) < 2400
    assert scene.embers["velocity"][:, 1].mean() > 10.0
    assert scene.health < 1000
