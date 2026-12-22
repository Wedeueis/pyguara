"""Sprites in subfolders are named by their path."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner
from PIL import Image

from pyguara.cli.atlas_generator import AtlasGenerator, atlas


def _sprite(path: Path, size: tuple[int, int] = (8, 8)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", size, (255, 0, 0, 255)).save(path)


@pytest.fixture
def sprites(tmp_path: Path) -> Path:
    root = tmp_path / "sprites"
    _sprite(root / "hero.png")
    _sprite(root / "enemies" / "goblin.png")
    _sprite(root / "enemies" / "bosses" / "dragon.png", (16, 16))
    _sprite(root / "ui" / "goblin.png")
    _sprite(root / ".cache" / "stale.png")
    return root


def test_subfolders_name_their_sprites_by_path(sprites: Path) -> None:
    names = [name for name, _ in AtlasGenerator().load_images(sprites)]
    assert names == ["enemies/bosses/dragon", "enemies/goblin", "hero", "ui/goblin"]


def test_flat_takes_only_the_top_folder(sprites: Path) -> None:
    names = [name for name, _ in AtlasGenerator(recursive=False).load_images(sprites)]
    assert names == ["hero"]


def test_one_name_from_two_files_in_a_subfolder_is_refused(sprites: Path) -> None:
    Image.new("RGB", (8, 8)).save(sprites / "enemies" / "goblin.jpg")
    with pytest.raises(ValueError, match="enemies/goblin"):
        AtlasGenerator().load_images(sprites)


def test_the_cli_writes_namespaced_regions_and_skips_its_own_output(
    sprites: Path,
) -> None:
    out = sprites / "build" / "atlas.png"
    meta = sprites / "build" / "atlas.json"
    args = ["-i", str(sprites), "-o", str(out), "-m", str(meta), "-s", "64"]
    runner = CliRunner()
    for _ in range(2):  # the second run must not pack the first run's atlas
        result = runner.invoke(atlas, args)
        assert result.exit_code == 0, result.output
    regions = json.loads(meta.read_text())["regions"]
    assert sorted(regions) == [
        "enemies/bosses/dragon",
        "enemies/goblin",
        "hero",
        "ui/goblin",
    ]

    result = runner.invoke(atlas, [*args, "--flat"])
    assert result.exit_code == 0, result.output
    assert sorted(json.loads(meta.read_text())["regions"]) == ["hero"]
