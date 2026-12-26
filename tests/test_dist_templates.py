"""The store distribution templates, and the two traps they exist for.

Both failures are silent: the upload succeeds and the damage shows on
a player's machine.

1. `steam_appid.txt` reaching a depot. It overrides the App ID Steam
   supplies, so a customer who launches the executable directly plays
   with no client attached.
2. An itch.io channel name that names no platform. The upload is
   tagged for nothing and offered to nobody.
"""

from __future__ import annotations

from pathlib import Path

import click
import pytest
import yaml
from click.testing import CliRunner, Result
from PIL import Image

from pyguara.cli import main
from pyguara.cli.dist import (
    _ITCH_PLATFORM_TOKENS,
    _STEAM_APPID_FILE,
    _default_itch_channel,
    _itch_platform_of,
    write_icons,
)


@pytest.fixture
def built_game(tmp_path: Path) -> Path:
    """A stand-in for a `pyguara build` output directory."""
    content = tmp_path / "MyGame"
    content.mkdir()
    (content / "MyGame").write_text("not really an executable")
    return content


@pytest.fixture
def source_icon(tmp_path: Path) -> Path:
    """A square source image big enough for every `.ico` size."""
    path = tmp_path / "logo.png"
    Image.new("RGBA", (512, 512), (200, 60, 30, 255)).save(path)
    return path


class TestIcons:
    def test_it_writes_one_icon_per_platform(
        self, source_icon: Path, tmp_path: Path
    ) -> None:
        """PyInstaller converts nothing: Windows needs `.ico` or it fails."""
        written = write_icons(source_icon, tmp_path / "icons")

        assert written["windows"].suffix == ".ico"
        assert written["macos"].suffix == ".icns"
        assert written["linux"].suffix == ".png"
        for path in written.values():
            assert path.is_file()

    def test_the_ico_carries_every_size(
        self, source_icon: Path, tmp_path: Path
    ) -> None:
        """Windows picks a size out of the file; one entry is not enough.

        A single 256px entry renders as a blurry title bar icon and a
        blurry taskbar one, which is the usual symptom of a `.ico`
        written by something that only had one size to give.
        """
        written = write_icons(source_icon, tmp_path / "icons")

        with Image.open(written["windows"]) as icon:
            sizes = {size[0] for size in icon.ico.sizes()}

        assert {16, 32, 48, 256} <= sizes

    def test_a_small_source_writes_only_the_sizes_it_has(self, tmp_path: Path) -> None:
        """Upscaling a 32px logo to 256 looks worse than not offering it."""
        small = tmp_path / "small.png"
        Image.new("RGBA", (32, 32), (0, 0, 0, 255)).save(small)

        written = write_icons(small, tmp_path / "icons")

        with Image.open(written["windows"]) as icon:
            sizes = {size[0] for size in icon.ico.sizes()}

        assert sizes <= {16, 32}

    def test_a_non_square_source_is_converted_but_warned_about(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Declining would be worse: every store stretches it anyway."""
        oblong = tmp_path / "oblong.png"
        Image.new("RGBA", (512, 256), (0, 0, 0, 255)).save(oblong)

        with caplog.at_level("WARNING"):
            written = write_icons(oblong, tmp_path / "icons")

        assert written["windows"].is_file()
        assert "not square" in caplog.text

    def test_something_that_is_not_an_image_is_refused(self, tmp_path: Path) -> None:
        """Named, rather than a stack trace from inside Pillow."""
        text = tmp_path / "notanicon.png"
        text.write_text("this is not a png")

        with pytest.raises(click.ClickException, match="could not be read"):
            write_icons(text, tmp_path / "icons")


class TestSteamScripts:
    def _generate(self, content: Path, out: Path, *extra: str) -> None:
        result = CliRunner().invoke(
            main,
            [
                "dist",
                "steam",
                "--app-id",
                "480",
                "--depot-id",
                "481",
                "--content",
                str(content),
                "--out",
                str(out),
                *extra,
            ],
        )
        assert result.exit_code == 0, result.output

    def test_it_writes_the_whole_script_set(
        self, built_game: Path, tmp_path: Path
    ) -> None:
        out = tmp_path / "steam"
        self._generate(built_game, out)

        assert (out / "scripts" / "app_build_480.vdf").is_file()
        assert (out / "scripts" / "depot_build_481.vdf").is_file()
        assert (out / "upload.sh").is_file()
        assert (out / "upload.bat").is_file()
        assert (out / "README.md").is_file()

    def test_the_app_script_points_at_the_depot_script(
        self, built_game: Path, tmp_path: Path
    ) -> None:
        """A build that lists no depot uploads nothing, successfully."""
        out = tmp_path / "steam"
        self._generate(built_game, out)

        app = (out / "scripts" / "app_build_480.vdf").read_text()

        assert '"AppID"' in app
        assert '"480"' in app
        assert "depot_build_481.vdf" in app

    def test_both_scripts_agree_on_the_content_root(
        self, built_game: Path, tmp_path: Path
    ) -> None:
        """Two roots that disagree upload a subset and report success."""
        out = tmp_path / "steam"
        self._generate(built_game, out)

        app = (out / "scripts" / "app_build_480.vdf").read_text()
        depot = (out / "scripts" / "depot_build_481.vdf").read_text()
        root = str(Path("..") / ".." / built_game.name)

        assert f'"ContentRoot"\t"{root}"' in app
        assert f'"ContentRoot"\t"{root}"' in depot

    def test_the_appid_file_is_kept_out_of_the_depot(
        self, built_game: Path, tmp_path: Path
    ) -> None:
        """The first trap, guarded twice over.

        `steam_appid.txt` is a development aid that bypasses the Steam
        client, so it is written *outside* the content root and the depot
        script also excludes it by name. Either alone would do; both,
        because someone will copy it next to the executable to test
        locally and then upload that directory.
        """
        out = tmp_path / "steam"
        self._generate(built_game, out)

        assert (out / "dev" / _STEAM_APPID_FILE).read_text().strip() == "480"
        assert not (built_game / _STEAM_APPID_FILE).exists()

        depot = (out / "scripts" / "depot_build_481.vdf").read_text()
        assert f'"FileExclusion"\t"{_STEAM_APPID_FILE}"' in depot

    def test_it_does_not_go_live_unless_asked(
        self, built_game: Path, tmp_path: Path
    ) -> None:
        """`SetLive` naming a branch publishes the moment it finishes."""
        out = tmp_path / "steam"
        self._generate(built_game, out)

        app = (out / "scripts" / "app_build_480.vdf").read_text()

        assert '"SetLive"\t""' in app
        assert '"Preview"\t"1"' in app

    def test_a_branch_and_no_preview_are_passed_through(
        self, built_game: Path, tmp_path: Path
    ) -> None:
        out = tmp_path / "steam"
        self._generate(built_game, out, "--branch", "beta", "--no-preview")

        app = (out / "scripts" / "app_build_480.vdf").read_text()

        assert '"SetLive"\t"beta"' in app
        assert '"Preview"\t"0"' in app

    @pytest.mark.parametrize(
        ("flag", "value"),
        [("--app-id", "my-game"), ("--depot-id", "481a")],
    )
    def test_an_id_that_is_not_digits_is_refused(
        self, built_game: Path, tmp_path: Path, flag: str, value: str
    ) -> None:
        """Steamworks IDs are numeric; a name here fails inside steamcmd."""
        args = [
            "dist",
            "steam",
            "--app-id",
            "480",
            "--depot-id",
            "481",
            "--content",
            str(built_game),
            "--out",
            str(tmp_path / "steam"),
        ]
        args[args.index(flag) + 1] = value

        result = CliRunner().invoke(main, args)

        assert result.exit_code != 0
        assert "must be digits" in result.output


class TestItchScript:
    def _invoke(self, content: Path, out: Path, *extra: str):
        return CliRunner().invoke(
            main,
            [
                "dist",
                "itch",
                "--target",
                "studio/my-game",
                "--content",
                str(content),
                "--out",
                str(out),
                *extra,
            ],
        )

    def test_it_writes_a_push_script(self, built_game: Path, tmp_path: Path) -> None:
        out = tmp_path / "itch"
        result = self._invoke(built_game, out, "--channel", "windows")

        assert result.exit_code == 0, result.output
        script = (out / "push.sh").read_text()
        assert "butler push" in script
        assert "studio/my-game:windows" in script

    def test_the_version_reaches_butler(self, built_game: Path, tmp_path: Path) -> None:
        out = tmp_path / "itch"
        self._invoke(built_game, out, "--channel", "linux", "--version", "0.4.1")

        assert "--userversion 0.4.1" in (out / "push.sh").read_text()

    def test_a_channel_naming_no_platform_is_refused(
        self, built_game: Path, tmp_path: Path
    ) -> None:
        """The second trap: itch.io tags from the channel name alone.

        `release-candidate` is a perfectly sensible-looking channel that
        names no platform, so the upload would be tagged for none and
        offered to no player -- while butler reports success.
        """
        result = self._invoke(
            built_game, tmp_path / "itch", "--channel", "release-candidate"
        )

        assert result.exit_code != 0
        assert "names no platform" in result.output
        # The convention here: an error names the alternative.
        assert "win" in result.output
        assert "linux" in result.output

    def test_a_target_that_is_not_user_slash_game_is_refused(
        self, built_game: Path, tmp_path: Path
    ) -> None:
        result = CliRunner().invoke(
            main,
            [
                "dist",
                "itch",
                "--target",
                "my-game",
                "--content",
                str(built_game),
                "--out",
                str(tmp_path / "itch"),
            ],
        )

        assert result.exit_code != 0
        assert "user/game" in result.output

    @pytest.mark.parametrize(
        ("channel", "platform"),
        [
            ("windows", "windows"),
            ("win64-beta", "windows"),
            ("osx-universal", "macos"),
            ("mac", "macos"),
            ("linux-stable", "linux"),
            ("android", "android"),
        ],
    )
    def test_the_platform_is_read_out_of_the_channel_name(
        self, channel: str, platform: str
    ) -> None:
        assert _itch_platform_of(channel) == platform

    def test_a_multi_platform_channel_is_accepted(self) -> None:
        """butler's own documented example is `win-linux-mac-stable`."""
        assert _itch_platform_of("win-linux-mac-stable") is not None

    def test_the_host_default_names_a_platform(self) -> None:
        """Otherwise the default channel would hit the refusal above."""
        assert _itch_platform_of(_default_itch_channel()) is not None

    def test_every_token_the_error_offers_actually_works(self) -> None:
        """An error that names an alternative has to mean it."""
        for tokens in _ITCH_PLATFORM_TOKENS.values():
            for token in tokens:
                assert _itch_platform_of(token) is not None


def test_the_group_is_registered_on_the_cli() -> None:
    """A command nothing reaches is the same as a command that is absent."""
    result = CliRunner().invoke(main, ["dist", "--help"])

    assert result.exit_code == 0
    for subcommand in ("icons", "itch", "steam"):
        assert subcommand in result.output


class TestSteamApi:
    """`--steam-api`: Valve's library beside the game, for online play."""

    def _invoke(self, content: Path, out: Path, *extra: str):
        return CliRunner().invoke(
            main,
            [
                "dist",
                "steam",
                "--app-id",
                "480",
                "--depot-id",
                "481",
                "--content",
                str(content),
                "--out",
                str(out),
                *extra,
            ],
        )

    @pytest.mark.parametrize(
        "name", ["steam_api64.dll", "libsteam_api.so", "libsteam_api.dylib"]
    )
    def test_it_is_copied_beside_the_game(
        self, built_game: Path, tmp_path: Path, name: str
    ) -> None:
        library = tmp_path / "sdk" / name
        library.parent.mkdir()
        library.write_bytes(b"valve")

        result = self._invoke(
            built_game, tmp_path / "steam", "--steam-api", str(library)
        )

        assert result.exit_code == 0, result.output
        assert (built_game / name).read_bytes() == b"valve"
        assert "Note:" not in result.output

    def test_a_file_that_is_not_steam_api_is_refused(
        self, built_game: Path, tmp_path: Path
    ) -> None:
        wrong = tmp_path / "steam_api.dll"
        wrong.write_bytes(b"32-bit")

        result = self._invoke(built_game, tmp_path / "steam", "--steam-api", str(wrong))

        assert result.exit_code != 0
        assert "steam_api64.dll" in result.output
        assert not (built_game / "steam_api.dll").exists()

    def test_a_game_without_it_gets_a_note(
        self, built_game: Path, tmp_path: Path
    ) -> None:
        result = self._invoke(built_game, tmp_path / "steam")

        assert result.exit_code == 0
        assert "has no steam_api" in result.output

    def test_one_already_beside_the_game_needs_no_note(
        self, built_game: Path, tmp_path: Path
    ) -> None:
        (built_game / "steam_api64.dll").write_bytes(b"valve")

        result = self._invoke(built_game, tmp_path / "steam")

        assert "Note:" not in result.output


class TestTheGitHubWorkflow:
    @pytest.fixture
    def project(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        monkeypatch.chdir(tmp_path)
        (tmp_path / "my_game").mkdir()
        return tmp_path

    def _write(self, *arguments: str) -> Result:
        return CliRunner().invoke(main, ["dist", "github", *arguments])

    def test_it_builds_on_each_system_and_keeps_the_program_runnable(
        self, project: Path
    ) -> None:
        (project / "pyproject.toml").touch()
        options = ("--", "--pack", "--company", "Studio X")
        result = self._write("my_game", "--name", "MyGame", *options)
        assert result.exit_code == 0, result.output

        text = (project / ".github/workflows/build-game.yml").read_text()
        job = yaml.safe_load(text)["jobs"]["build"]
        systems = {row["system"] for row in job["strategy"]["matrix"]["include"]}
        assert systems == {"windows", "macos", "linux"}
        steps = [step.get("run", "") for step in job["steps"]]
        assert 'python -m pip install . "pyguara[build]"' in steps
        assert (
            "pyguara build my_game --name MyGame --pack --company 'Studio X'\n"
        ) in steps
        assert any("tar -czf packed/MyGame-${{ matrix.system }}" in s for s in steps)

    def test_it_replaces_a_workflow_only_when_told(self, project: Path) -> None:
        assert self._write("my_game", "--name", "A").exit_code == 0
        again = self._write("my_game", "--name", "B")
        assert again.exit_code == 1 and "--force" in again.output
        assert self._write("my_game", "--name", "B", "--force").exit_code == 0

    @pytest.mark.parametrize(
        ("arguments", "said"),
        [
            (("gone", "--name", "A"), "from the"),
            (("my_game", "--name", "My Game"), "goes in file names"),
            (("my_game", "--name", "A", "--", "a\nb"), "line break"),
            (("my_game", "--name", "A", "--", "${{ secrets.X }}"), "line break"),
        ],
    )
    def test_what_would_not_work_is_refused(
        self, project: Path, arguments: tuple[str, ...], said: str
    ) -> None:
        result = self._write(*arguments)
        assert result.exit_code == 1
        assert said in " ".join(result.output.split())
        assert not (project / ".github").exists()
