"""What a file, the environment, a profile and code may put in a setting."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from pyguara.common.codec import decode
from pyguara.common.types import Color
from pyguara.config.manager import ConfigManager
from pyguara.config.types import GameConfig, RenderingBackend
from pyguara.log import get_logger
from pyguara.log.types import LogLevel


def _saved(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


class TestTheEnvironmentIsForOneLaunch:
    def test_a_first_run_from_shipped_settings_does_not_save_it(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        shipped, mine = tmp_path / "shipped.json", tmp_path / "mine.json"
        shipped.write_text(json.dumps({"display": {"title": "Shipped"}}))
        monkeypatch.setenv("PYGUARA_BACKEND", "pygame")
        manager = ConfigManager(file_path=mine, defaults_path=shipped)

        assert manager.load()

        assert manager.config.display.backend is RenderingBackend.PYGAME
        assert _saved(mine)["display"]["backend"] == "wgpu"
        assert _saved(mine)["display"]["title"] == "Shipped"

    def test_saving_an_options_menu_does_not_save_it_either(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        path = tmp_path / "c.json"
        path.write_text(json.dumps({"audio": {"sfx_volume": 0.25}}))
        monkeypatch.setenv("PYGUARA_AUDIO_SFX_VOLUME", "0")
        monkeypatch.setenv("PYGUARA_AUDIO_MUTED", "true")
        manager = ConfigManager(file_path=path)
        manager.load()
        manager.update_setting("audio", "music_volume", 0.1)
        manager.update_setting("audio", "muted", True)
        manager.save()

        audio = _saved(path)["audio"]
        assert (audio["sfx_volume"], audio["music_volume"]) == (0.25, 0.1)
        assert audio["muted"] is True  # the player's own choice now
        assert manager.config.audio.sfx_volume == 0

    def test_nor_does_one_under_a_profile(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        path = tmp_path / "c.json"
        path.write_text(json.dumps({"audio": {"sfx_volume": 0.25}}))
        monkeypatch.setenv("PYGUARA_AUDIO_SFX_VOLUME", "0")
        manager = ConfigManager(file_path=path)
        manager.load()
        manager.push_profile("loud", {"audio": {"sfx_volume": 1.0}})
        manager.save()

        assert _saved(path)["audio"]["sfx_volume"] == 0.25

    @pytest.mark.parametrize(("raw", "seed"), [("7", 7), ("none", None)])
    def test_a_setting_that_may_be_none_can_be_set(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        raw: str,
        seed: int | None,
    ) -> None:
        path = tmp_path / "c.json"
        path.write_text(json.dumps({"debug": {"rng_seed": 3}}))
        monkeypatch.setenv("PYGUARA_DEBUG_RNG_SEED", raw)
        manager = ConfigManager(file_path=path)
        manager.load()

        assert manager.config.debug.rng_seed == seed


class TestAValueFromAFile:
    def test_a_bad_enum_keeps_the_settings_own_default(self) -> None:
        """Not the enum's first member, which for a log level is DEBUG."""
        config = GameConfig.from_dict(
            {"debug": {"log_level": "LOUD"}, "display": {"backend": "vulkan"}}
        )

        assert config.debug.log_level is LogLevel.INFO
        assert config.display.backend is RenderingBackend.WGPU

    def test_a_value_of_another_type_keeps_the_default(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING):
            config = GameConfig.from_dict(
                {"display": {"fps_target": "fast", "screen_width": 800.0}}
            )

        assert config.display.fps_target == 60
        assert config.display.screen_width == 800
        assert "display.fps_target" in caplog.text

    @pytest.mark.parametrize(
        ("declared", "value", "read"),
        [
            (int | None, None, None),
            (int | None, 4, 4),
            (float, 1, 1),
            (LogLevel, "debug", LogLevel.DEBUG),
            (Color, {"r": 1, "g": 2, "b": 3, "a": 4}, Color(1, 2, 3, 4)),
            (list[int], [1], [1]),
        ],
    )
    def test_a_value_is_read_as_its_declared_type(
        self, declared: object, value: object, read: object
    ) -> None:
        assert decode(value, declared) == read

    @pytest.mark.parametrize(
        ("declared", "value"),
        [(int, True), (bool, 1), (int, 1.5), (int, None), (str, 3), (Color, "red")],
    )
    def test_one_that_is_not_that_type_is_refused(
        self, declared: object, value: object
    ) -> None:
        with pytest.raises(ValueError, match="expected"):
            decode(value, declared)


@dataclass
class LookConfig:
    fog: Color = field(default_factory=lambda: Color(1, 1, 1))

    @property
    def is_foggy(self) -> bool:
        return self.fog.a > 0


class TestAProfileFromAFile:
    def test_it_may_name_enums_and_colours_as_a_section_does(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "c.json"
        layer = {
            "debug": {"log_level": "ERROR"},
            "look": {"fog": {"r": 9, "g": 8, "b": 7, "a": 255}},
        }
        path.write_text(json.dumps({"profiles": {"night": layer}}))
        manager = ConfigManager(file_path=path)
        manager.register_section("look", LookConfig)
        manager.load()

        assert manager.push_profile("night")
        assert manager.config.debug.log_level is LogLevel.ERROR
        assert manager.section(LookConfig).fog == Color(9, 8, 7)
        manager.save()
        assert _saved(path)["profiles"] == {"night": layer}

    def test_a_property_is_not_a_setting(self, tmp_path: Path) -> None:
        manager = ConfigManager(
            file_path=tmp_path / "c.json", logger=get_logger("test.overrides")
        )

        assert not manager.update_setting("physics", "fixed_dt", 0.5)
        assert not manager.push_profile("p", {"physics": {"fixed_dt": 0.5}})
        assert manager.check_setting("physics", "fixed_dt", 0.5) is not None


def test_what_a_game_configures_outlives_a_profile(tmp_path: Path) -> None:
    manager = ConfigManager(file_path=tmp_path / "c.json")
    manager.load()

    def configure(config: GameConfig) -> None:
        config.display.title = "My Game"

    manager.adjust(configure)
    manager.push_profile("loud", {"audio": {"sfx_volume": 1.0}})
    assert manager.config.display.title == "My Game"
    manager.pop_profile()
    assert manager.config.display.title == "My Game"


def test_no_frame_cap_is_a_choice(tmp_path: Path) -> None:
    manager = ConfigManager(file_path=tmp_path / "c.json")

    assert manager.update_setting("display", "fps_target", 0)
    assert manager.validate() == []
    assert not manager.update_setting("display", "fps_target", -1)


def test_the_environment_wins_over_what_a_game_configures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "c.json"
    path.write_text(json.dumps({"display": {"screen_width": 700}}))
    monkeypatch.setenv("PYGUARA_DISPLAY_SCREEN_WIDTH", "960")
    monkeypatch.setenv("PYGUARA_DISPLAY_FULLSCREEN", "true")
    manager = ConfigManager(file_path=path)
    manager.load()

    def configure(config: GameConfig) -> None:
        config.display.screen_width = 1280
        config.display.screen_height = 720

    manager.adjust(configure)

    display = manager.config.display
    assert (display.screen_width, display.screen_height) == (960, 720)
    assert display.fullscreen
    manager.save()
    saved = _saved(path)["display"]
    assert (saved["screen_width"], saved["fullscreen"]) == (1280, False)
