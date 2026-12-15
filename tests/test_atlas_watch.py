"""`pyguara atlas --incremental` skips an unchanged build; `--watch` rebuilds on change."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from click.testing import CliRunner
from PIL import Image

from pyguara.cli.atlas_generator import AtlasGenerator, atlas, watch_atlas


def _sprite(path: Path, color: tuple[int, int, int, int], size: int = 8) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", (size, size), color).save(path)


@pytest.fixture
def paths(tmp_path: Path) -> tuple[Path, Path, Path]:
    sprites = tmp_path / "sprites"
    _sprite(sprites / "a.png", (255, 0, 0, 255))
    _sprite(sprites / "b.png", (0, 255, 0, 255))
    return sprites, tmp_path / "out" / "atlas.png", tmp_path / "out" / "atlas.json"


def test_an_unchanged_build_is_skipped(paths: tuple[Path, Path, Path]) -> None:
    sprites, out, meta = paths
    generator = AtlasGenerator(64)
    assert generator.generate_if_changed(sprites, out, meta)
    assert "source_hash" in json.loads(meta.read_text())
    assert not generator.generate_if_changed(sprites, out, meta)


def test_new_file_times_alone_do_not_rebuild(paths: tuple[Path, Path, Path]) -> None:
    sprites, out, meta = paths
    generator = AtlasGenerator(64)
    generator.generate_if_changed(sprites, out, meta)
    os.utime(sprites / "a.png", (1, 1))
    assert not generator.generate_if_changed(sprites, out, meta)


@pytest.mark.parametrize(
    "change",
    [
        "edit a sprite",
        "add a sprite",
        "remove a sprite",
        "add a sidecar",
        "lose a page",
        "other settings",
    ],
)
def test_a_real_change_rebuilds(paths: tuple[Path, Path, Path], change: str) -> None:
    sprites, out, meta = paths
    AtlasGenerator(64).generate_if_changed(sprites, out, meta)
    generator = AtlasGenerator(64)
    if change == "edit a sprite":
        _sprite(sprites / "a.png", (0, 0, 255, 255))
    elif change == "add a sprite":
        _sprite(sprites / "ui" / "c.png", (9, 9, 9, 255))
    elif change == "remove a sprite":
        (sprites / "b.png").unlink()
    elif change == "add a sidecar":
        (sprites / "a.png.meta").write_text('{"filter": "linear"}')
    elif change == "lose a page":
        out.unlink()
    else:
        generator = AtlasGenerator(64, padding=4)
    assert generator.generate_if_changed(sprites, out, meta)


def test_outputs_inside_the_input_do_not_count(tmp_path: Path) -> None:
    sprites = tmp_path / "sprites"
    _sprite(sprites / "a.png", (255, 0, 0, 255))
    out, meta = sprites / "atlas.png", sprites / "atlas.json"
    generator = AtlasGenerator(64)
    assert generator.generate_if_changed(sprites, out, meta)
    assert not generator.generate_if_changed(sprites, out, meta)


def test_the_watch_rebuilds_once_per_settled_change(
    paths: tuple[Path, Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    sprites, out, meta = paths
    ticks = 0

    def sleep(_seconds: float) -> None:
        nonlocal ticks
        ticks += 1
        if ticks == 2:  # a save that writes two files across two polls
            _sprite(sprites / "a.png", (0, 0, 255, 255))
        elif ticks == 3:
            _sprite(sprites / "d.png", (1, 2, 3, 255))
        elif ticks == 8:  # a.jpg collides with a.png: reported, watch goes on
            Image.new("RGB", (8, 8)).save(sprites / "a.jpg")
        elif ticks == 12:  # back as it was built, so nothing to rebuild
            (sprites / "a.jpg").unlink()

    builds = watch_atlas(
        AtlasGenerator(64),
        sprites,
        out,
        meta,
        should_stop=lambda: ticks >= 16,
        sleep=sleep,
    )

    assert builds == 2, "the first build and one for the settled edit"
    assert sorted(json.loads(meta.read_text())["regions"]) == ["a", "b", "d"]
    assert "Multiple files map" in capsys.readouterr().err


def test_the_cli_needs_metadata_for_either(paths: tuple[Path, Path, Path]) -> None:
    sprites, out, _meta = paths
    for flag in ("--incremental", "--watch"):
        result = CliRunner().invoke(atlas, ["-i", str(sprites), "-o", str(out), flag])
        assert result.exit_code == 2
        assert "need -m" in result.output


def test_the_cli_reports_an_up_to_date_atlas(paths: tuple[Path, Path, Path]) -> None:
    sprites, out, meta = paths
    args = [
        "-i",
        str(sprites),
        "-o",
        str(out),
        "-m",
        str(meta),
        "-s",
        "64",
        "--incremental",
    ]
    assert CliRunner().invoke(atlas, args).exit_code == 0
    result = CliRunner().invoke(atlas, args)
    assert result.exit_code == 0
    assert "up to date" in result.output
