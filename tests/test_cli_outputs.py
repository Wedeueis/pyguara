"""What the `atlas`, `dist` and `build` commands write, and what they leave alone."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner
from PIL import Image

from pyguara.cli.atlas_generator import AtlasGenerator, watch_atlas
from pyguara.cli.build import build
from pyguara.cli.dist import dist

RED = (255, 0, 0, 255)
BLUE = (0, 0, 255, 255)
CLEAR = (0, 0, 0, 0)


# --- atlas --------------------------------------------------------------


def test_the_other_commands_work_without_pillow(tmp_path: Path) -> None:
    (tmp_path / "sprites").mkdir()
    Image.new("RGBA", (4, 4), RED).save(tmp_path / "sprites" / "a.png")
    script = (
        "import sys\n"
        "sys.modules['PIL'] = None\n"
        "from click.testing import CliRunner\n"
        "from pyguara.cli import main\n"
        "assert CliRunner().invoke(main, ['--help']).exit_code == 0\n"
        "result = CliRunner().invoke(main, sys.argv[1:])\n"
        "print(result.output)\n"
        "sys.exit(result.exit_code)\n"
    )
    atlas = ["atlas", "-i", str(tmp_path / "sprites"), "-o", str(tmp_path / "o.png")]
    completed = subprocess.run(
        [sys.executable, "-c", script, *atlas],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 1, completed.stderr
    assert "needs Pillow" in completed.stdout


def test_packing_nothing_says_so() -> None:
    with pytest.raises(ValueError, match="no sprites"):
        AtlasGenerator().pack_pages([])


def _packed(image: Image.Image, **options: Any) -> tuple[Image.Image, int, int]:
    page, metadata = AtlasGenerator(atlas_size=32, **options).pack([("s", image)])
    region = metadata["regions"]["s"]
    return page, region["x"], region["y"]


def test_a_sprites_edge_is_repeated_into_its_padding() -> None:
    image = Image.new("RGBA", (4, 2), RED)
    for x in (2, 3):
        for y in (0, 1):
            image.putpixel((x, y), BLUE)
    page, x, y = _packed(image, padding=2, extrude=1)

    around = {
        (x - 1, y): RED,
        (x + 4, y + 1): BLUE,
        (x, y - 1): RED,
        (x + 3, y + 2): BLUE,
        (x - 1, y - 1): RED,
        (x + 4, y + 2): BLUE,
        (x - 2, y): CLEAR,
        (x + 5, y): CLEAR,
    }
    assert {at: page.getpixel(at) for at in around} == around


def test_no_more_than_the_padding_is_drawn_on() -> None:
    page, x, y = _packed(Image.new("RGBA", (2, 2), RED), padding=1, extrude=9)
    assert page.getpixel((x - 1, y)) == RED
    page, _, _ = _packed(Image.new("RGBA", (2, 2), RED), padding=0, extrude=9)
    assert page.getchannel("A").getbbox() == (0, 0, 2, 2)
    page, x, y = _packed(Image.new("RGBA", (2, 2), RED), padding=2, extrude=0)
    assert page.getpixel((x - 1, y)) == CLEAR


def test_a_half_transparent_pixel_is_copied_as_it_is() -> None:
    ghost = (200, 100, 50, 128)
    page, x, y = _packed(Image.new("RGBA", (2, 2), ghost))
    assert page.getpixel((x, y)) == ghost


def test_flat_ignores_what_changes_in_a_subfolder(tmp_path: Path) -> None:
    sprites = tmp_path / "sprites"
    (sprites / "old").mkdir(parents=True)
    Image.new("RGBA", (4, 4), RED).save(sprites / "a.png")
    out, meta = tmp_path / "o.png", tmp_path / "o.json"

    for recursive, rebuilt in ((False, False), (True, True)):
        generator = AtlasGenerator(atlas_size=64, recursive=recursive)
        generator.generate_if_changed(sprites, out, meta)
        Image.new("RGBA", (6, 6), BLUE).save(sprites / "old" / f"{recursive}.png")
        assert generator.generate_if_changed(sprites, out, meta) is rebuilt


def test_a_flat_watch_does_not_wake_for_a_subfolder(tmp_path: Path) -> None:
    sprites = tmp_path / "sprites"
    (sprites / "old").mkdir(parents=True)
    Image.new("RGBA", (4, 4), RED).save(sprites / "a.png")
    slept: list[float] = []

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        Image.new("RGBA", (6, 6), BLUE).save(sprites / "old" / f"{len(slept) // 3}.png")

    builds = watch_atlas(
        AtlasGenerator(atlas_size=64, recursive=False),
        sprites,
        tmp_path / "o.png",
        tmp_path / "o.json",
        should_stop=lambda: len(slept) >= 9,
        sleep=sleep,
    )
    assert builds == 1


# --- dist ---------------------------------------------------------------


def _itch(tmp_path: Path, content: Path, *extra: str) -> Any:
    out = tmp_path / "itch"
    arguments = ["itch", "--content", str(content), "-o", str(out)]
    if "--target" not in extra:
        arguments += ["--target", "studio/game"]
    return CliRunner().invoke(dist, [*arguments, *extra]), out / "push.sh"


@pytest.mark.skipif(sys.platform == "win32", reason="runs a POSIX shell")
def test_the_push_script_passes_every_value_as_one_word(tmp_path: Path) -> None:
    content = tmp_path / "My $(touch pwned) `Game`"
    content.mkdir()
    version = "1.0; touch pwned"
    target = "studio/$(touch pwned)"
    result, script = _itch(
        tmp_path, content, "--version", version, "--target", target,
        "--channel", 'win"; touch pwned; "',
    )  # fmt: skip
    assert result.exit_code == 0, result.output

    tools = tmp_path / "bin"
    tools.mkdir()
    butler = tools / "butler"
    butler.write_text('#!/bin/sh\nfor a in "$@"; do echo "[$a]"; done\n', "utf-8")
    butler.chmod(0o755)
    completed = subprocess.run(
        ["bash", str(script)],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env={**os.environ, "PATH": f"{tools}:{os.environ['PATH']}"},
        timeout=30,
        check=True,
    )
    push, folder, destination, flag, number = completed.stdout.splitlines()
    assert (push, flag, number) == ("[push]", "[--userversion]", f"[{version}]")
    assert Path(folder[1:-1]).resolve() == content
    assert destination == f'[{target}:win"; touch pwned; "]'
    assert not list(tmp_path.rglob("pwned"))


@pytest.mark.parametrize(
    "extra",
    [
        ("--version", "1.0\ntouch pwned"),
        ("--channel", "win\ntouch pwned"),
        ("--target", "studio/game\ntouch pwned"),
    ],
)
def test_a_line_break_in_the_push_script_is_refused(
    tmp_path: Path, extra: tuple[str, str]
) -> None:
    result, script = _itch(tmp_path, tmp_path, *extra)
    assert result.exit_code == 1
    assert extra[0] in result.output
    assert not script.exists()


def _steam(tmp_path: Path, *extra: str) -> Any:
    content = tmp_path / "Game"
    content.mkdir(exist_ok=True)
    return CliRunner().invoke(
        dist,
        [
            "steam",
            "--app-id",
            "480",
            "--depot-id",
            "481",
            "--content",
            str(content),
            "-o",
            str(tmp_path / "steam"),
            *extra,
        ],  # fmt: skip
    )


@pytest.mark.parametrize(
    "extra",
    [
        ("--description", 'x"\n"SetLive" "default'),
        ("--description", 'the "big" one'),
        ("--branch", 'beta" "x'),
        ("--build-output", 'out"put'),
    ],
)
def test_a_value_that_would_end_its_string_is_refused(
    tmp_path: Path, extra: tuple[str, str]
) -> None:
    """The content script's format has no way to escape a quote."""
    result = _steam(tmp_path, *extra)
    assert result.exit_code == 1
    assert extra[0] in result.output
    assert not (tmp_path / "steam" / "scripts").exists()


def test_a_backslash_is_written_as_it_is(tmp_path: Path) -> None:
    result = _steam(tmp_path, "--description", r"build\1")
    assert result.exit_code == 0, result.output
    script = (tmp_path / "steam" / "scripts" / "app_build_480.vdf").read_text("utf-8")
    assert '"Desc"\t\t"build\\1"' in script


def test_a_digit_that_is_not_ascii_is_not_an_id(tmp_path: Path) -> None:
    result = _steam(tmp_path, "--app-id", "٤٨٠")
    assert result.exit_code == 1


# --- build --------------------------------------------------------------


@pytest.fixture
def game(tmp_path: Path) -> Path:
    folder = tmp_path / "game"
    (folder / "assets").mkdir(parents=True)
    (folder / "assets" / "a.txt").write_text("a", encoding="utf-8")
    (folder / "main.py").write_text("", encoding="utf-8")
    Image.new("RGBA", (32, 32), RED).save(folder / "logo.jpg.bmp")
    (folder / "pyproject.toml").write_text('[project]\nversion = "1.2.0"\n', "utf-8")
    return folder


def _tree(folder: Path) -> list[str]:
    return sorted(str(path.relative_to(folder)) for path in folder.rglob("*"))


def test_a_dry_run_writes_nothing(game: Path, tmp_path: Path) -> None:
    before = _tree(tmp_path)
    result = CliRunner().invoke(
        build,
        [
            str(game / "main.py"),
            "-o",
            str(tmp_path / "out"),
            "--dry-run",
            "--pack",
            "--icon",
            str(game / "logo.jpg.bmp"),
            "--name",
            "G",
        ],  # fmt: skip
    )
    assert result.exit_code == 0, result.output
    assert "--icon" in result.output and "G.pak" in result.output
    assert _tree(tmp_path) == before


def test_a_build_deletes_only_its_own_files(
    game: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "out"
    (out / "build").mkdir(parents=True)
    (out / "build" / "keep.txt").write_text("mine", encoding="utf-8")
    (out / "main.spec").write_text("mine", encoding="utf-8")
    seen: list[list[str]] = []

    def run(args: list[str], check: bool) -> None:
        seen.append(args)
        pack = next(a for a in args if a.endswith(".pak" + os.pathsep + "."))
        assert Path(pack.rpartition(os.pathsep)[0]).is_file()
        for option in ("--workpath", "--specpath"):
            folder = Path(args[args.index(option) + 1])
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "main.spec").write_text("generated", encoding="utf-8")

    monkeypatch.setattr("pyguara.cli.build._check_pyinstaller", lambda: True)
    monkeypatch.setattr("pyguara.cli.build._commit", lambda folder: (None, False))
    monkeypatch.setattr("pyguara.cli.build.subprocess.run", run)
    monkeypatch.chdir(game)
    result = CliRunner().invoke(
        build, ["main.py", "-o", str(out), "--pack", "--add-data",
                f"assets/a.txt{os.pathsep}extra"],
    )  # fmt: skip

    assert result.exit_code == 0, result.output
    assert _tree(out) == ["build", os.path.join("build", "keep.txt"), "main.spec"]
    assert (out / "main.spec").read_text(encoding="utf-8") == "mine"
    assert f"{game / 'assets' / 'a.txt'}{os.pathsep}extra" in seen[0]


def test_a_build_that_cannot_start_writes_nothing(
    game: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("pyguara.cli.build._check_pyinstaller", lambda: False)
    before = _tree(tmp_path)
    result = CliRunner().invoke(
        build, [str(game / "main.py"), "-o", str(tmp_path / "out"), "--pack"]
    )
    assert result.exit_code == 1
    assert _tree(tmp_path) == before
