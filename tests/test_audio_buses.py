"""Buses, distance and settings, on both audio backends alike."""

from __future__ import annotations

import json
import math
import struct
import time
import wave
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

pygame = pytest.importorskip("pygame")

from pyguara.application.bootstrap import create_headless_application  # noqa: E402
from pyguara.audio.audio_source_system import AudioSourceSystem  # noqa: E402
from pyguara.audio.audio_system import (  # noqa: E402
    IAudioSystem,
    apply_audio_settings,
)
from pyguara.audio.backends.native.loaders import NativeSoundLoader  # noqa: E402
from pyguara.audio.backends.native.native_audio import (  # noqa: E402
    NativeAudioSystem,
)
from pyguara.audio.backends.pygame.loaders import PygameSoundLoader  # noqa: E402
from pyguara.audio.backends.pygame.pygame_audio import (  # noqa: E402
    PygameAudioSystem,
)
from pyguara.audio.components import AudioListener, AudioSource, play  # noqa: E402
from pyguara.audio.manager import AudioManager  # noqa: E402
from pyguara.audio.types import (  # noqa: E402
    AudioBusType,
    SoundHandle,
    SpatialAudioConfig,
)
from pyguara.common.components import Transform  # noqa: E402
from pyguara.common.types import Vector2  # noqa: E402
from pyguara.config.manager import ConfigManager  # noqa: E402
from pyguara.config.types import AudioConfig  # noqa: E402
from pyguara.ecs.manager import EntityManager  # noqa: E402
from pyguara.resources.meta import AudioMeta  # noqa: E402
from pyguara.resources.types import AudioClip  # noqa: E402

RATE = 44100
HERE = Vector2(0, 0)


def _tone(path: Path, seconds: float) -> Path:
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(
            b"".join(
                struct.pack("<h", round(9000 * math.sin(i / 10)))
                for i in range(int(seconds * RATE))
            )
        )
    return path


class Bench:
    """One backend, with ways to see what each of its sounds is doing."""

    def __init__(self, system: Any, loader: Any, folder: Path) -> None:
        self.system = system
        self.loader = loader
        self.folder = folder

    def clip(self, seconds: float = 2.0) -> AudioClip:
        loaded: AudioClip = self.loader.load(
            str(_tone(self.folder / f"{seconds}.wav", seconds))
        )
        return loaded

    def volume(self, sound: SoundHandle) -> float:
        """The louder side's gain."""
        if isinstance(self.system, NativeAudioSystem):
            playing = self.system._playing[sound]
            bus = self.system._bus_gain(playing.info.bus)
            return bus * playing.gain * playing.attenuation
        channel = pygame.mixer.Channel(self.system._playing_sounds[sound].channel_id)
        return float(channel.get_volume())

    def wait(self, seconds: float) -> None:
        if isinstance(self.system, NativeAudioSystem):
            self.system.mixer.render(int(seconds * RATE))
        else:
            time.sleep(seconds + 0.1)

    def ends(self, sound: SoundHandle) -> bool:
        """Whether a sound of 0.1 s is over once there was time for it."""
        self.wait(0.15)
        return not self.system.is_sound_active(sound)


@pytest.fixture(params=["native", "pygame"])
def bench(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Bench]:
    if request.param == "native":
        native = NativeAudioSystem(frequency=RATE, output="offline")
        made = Bench(native, NativeSoundLoader(native.mixer), tmp_path)
    else:
        made = Bench(PygameAudioSystem(), PygameSoundLoader(), tmp_path)
    yield made
    made.system.shutdown()


class TestPausing:
    def test_pausing_effects_leaves_voices_talking(self, bench: Bench) -> None:
        clip = bench.clip(0.1)
        effect = bench.system.play_sfx(clip)
        line = bench.system.play_sfx(clip, bus=AudioBusType.VOICE)
        bench.system.pause_sfx()
        assert bench.ends(line)
        assert not bench.ends(effect)
        bench.system.resume_sfx()
        assert bench.ends(effect)

    def test_the_master_bus_holds_everything_and_gives_back_what_it_took(
        self, bench: Bench
    ) -> None:
        clip = bench.clip(0.1)
        effect = bench.system.play_sfx(clip)
        line = bench.system.play_sfx(clip, bus=AudioBusType.VOICE)
        bench.system.pause_bus(AudioBusType.VOICE)
        bench.system.pause_bus(AudioBusType.MASTER)
        assert bench.system.is_bus_paused(AudioBusType.SFX)
        assert not bench.ends(effect)

        bench.system.resume_bus(AudioBusType.MASTER)
        assert bench.ends(effect)
        assert not bench.ends(line), "it was paused by itself too"
        bench.system.resume_bus(AudioBusType.VOICE)
        assert bench.ends(line)

    def test_what_starts_on_a_paused_bus_waits(self, bench: Bench) -> None:
        bench.system.pause_sfx()
        late = bench.system.play_sfx(bench.clip(0.1))
        assert not bench.ends(late)
        bench.system.resume_sfx()
        assert bench.ends(late)

    def test_the_manager_passes_it_on(self, bench: Bench) -> None:
        manager = AudioManager(bench.system)
        manager.pause_bus(AudioBusType.MASTER)
        assert bench.system.is_bus_paused(AudioBusType.MUSIC)
        manager.resume_bus(AudioBusType.MASTER)
        assert not bench.system.is_bus_paused(AudioBusType.MUSIC)


class TestVolumes:
    @pytest.mark.parametrize(
        ("bus", "read"),
        [
            (AudioBusType.MASTER, "get_master_volume"),
            (AudioBusType.SFX, "get_sfx_volume"),
            (AudioBusType.MUSIC, "get_music_volume"),
        ],
    )
    def test_a_bus_and_its_shorthand_are_one_volume(
        self, bench: Bench, bus: AudioBusType, read: str
    ) -> None:
        bench.system.set_bus_volume(bus, 0.25)
        assert getattr(bench.system, read)() == 0.25

    def test_a_bus_reaches_what_is_already_playing(self, bench: Bench) -> None:
        sound = bench.system.play_sfx(bench.clip(), volume=0.8)
        bench.system.set_sfx_volume(0.5)
        assert bench.volume(sound) == pytest.approx(0.4, abs=0.01)
        bench.system.set_bus_muted(AudioBusType.MASTER, True)
        assert bench.volume(sound) == 0.0

    @pytest.mark.parametrize("volume", [math.nan, math.inf, -math.inf])
    def test_a_volume_that_is_no_number_is_refused(
        self, bench: Bench, volume: float
    ) -> None:
        with pytest.raises(ValueError, match="finite"):
            bench.system.set_master_volume(volume)
        with pytest.raises(ValueError, match="finite"):
            bench.system.play_sfx(bench.clip(), volume=volume)
        assert bench.system.get_master_volume() == 1.0
        assert bench.system.get_active_sound_count() == 0

    def test_moving_a_sound_keeps_its_own_loudness(self, bench: Bench) -> None:
        """Its sidecar's gain stays, and the distance counts once."""
        clip = bench.clip()
        clip.import_meta = AudioMeta(volume_db=-6.0)
        bench.system.set_spatial_config(
            SpatialAudioConfig(
                reference_distance=100, max_distance=1000, pan_strength=0
            )
        )
        sound = bench.system.play_sfx_at_position(clip, Vector2(200, 0), HERE)
        assert bench.volume(sound) == pytest.approx(0.501 * 0.5, abs=0.02)

        bench.system.set_sound_mix(sound, 0.5, 0.0)
        assert bench.volume(sound) == pytest.approx(0.501 * 0.5, abs=0.02)
        bench.system.set_sound_mix(sound, 1.0, 0.0)
        assert bench.volume(sound) == pytest.approx(0.501, abs=0.02)


class TestDistance:
    @pytest.fixture
    def scene(self, bench: Bench) -> Callable[..., Any]:
        """Put a source some way from the listener and play it."""
        entities = EntityManager()
        listener = entities.create_entity("ears")
        listener.add_component(AudioListener())
        listener.add_component(Transform(position=HERE))
        clip = bench.clip()

        class Resources:
            def load(self, *_: Any) -> AudioClip:
                return clip

        system = AudioSourceSystem(entities, bench.system, Resources())  # type: ignore[arg-type]

        def place(x: float, **settings: Any) -> tuple[AudioSource, Any, Any]:
            entity = entities.create_entity()
            entity.add_component(Transform(position=Vector2(x, 0)))
            source = AudioSource(clip_path="s.wav", **settings)
            entity.add_component(source)
            play(source)
            return source, entity.get_component(Transform), system

        return place

    def test_a_source_starts_at_the_loudness_it_goes_on_at(
        self, bench: Bench, scene: Callable[..., Any]
    ) -> None:
        source, _, system = scene(80.0, max_distance=100.0, loop=True)
        started: list[float] = []
        real = bench.system.set_sound_mix

        def mix(sound: SoundHandle, attenuation: float, pan: float) -> None:
            started.append(bench.volume(sound))
            real(sound, attenuation, pan)

        bench.system.set_sound_mix = mix
        system.update(0.016)
        assert started == [pytest.approx(bench.volume(source._handle), abs=0.01)]

    @pytest.mark.parametrize("x", [150.0, 5000.0])
    def test_its_own_range_decides_whether_it_is_heard(
        self, scene: Callable[..., Any], x: float
    ) -> None:
        near, _, system = scene(x, max_distance=100.0)
        far, _, _ = scene(x, max_distance=10_000.0)
        system.update(0.016)
        assert near._handle is None
        assert far._handle is not None

    def test_a_one_shot_out_of_earshot_is_over(
        self, bench: Bench, scene: Callable[..., Any]
    ) -> None:
        """Walking up to it later does not set it off."""
        source, place, system = scene(5000.0)
        system.update(0.016)
        assert source.is_playing is False
        place.position = Vector2(10, 0)
        system.update(0.016)
        assert bench.system.get_active_sound_count() == 0

    def test_a_loop_out_of_earshot_is_heard_on_the_way_in(
        self, scene: Callable[..., Any]
    ) -> None:
        source, place, system = scene(5000.0, loop=True)
        system.update(0.016)
        assert source.is_playing and source._handle is None
        place.position = Vector2(10, 0)
        system.update(0.016)
        assert source._handle is not None

    def test_the_audio_systems_configuration_is_followed(
        self, bench: Bench, scene: Callable[..., Any]
    ) -> None:
        source, _, system = scene(400.0, loop=True)
        system.update(0.016)
        bench.system.set_spatial_config(SpatialAudioConfig(reference_distance=450))
        system.update(0.016)
        assert bench.volume(source._handle) == pytest.approx(1.0, abs=0.01)


class TestSettings:
    def test_the_configuration_is_applied_whole_or_by_the_setting(
        self, bench: Bench
    ) -> None:
        settings = AudioConfig(
            master_volume=0.5, sfx_volume=0.25, music_volume=0.75, muted=True
        )
        apply_audio_settings(bench.system, settings, "sfx_volume")
        assert bench.system.get_sfx_volume() == 0.25
        assert bench.system.get_master_volume() == 1.0

        apply_audio_settings(bench.system, settings)
        assert bench.system.get_master_volume() == 0.5
        assert bench.system.get_music_volume() == 0.75
        assert bench.system.is_bus_muted(AudioBusType.MASTER)

    def test_a_game_starts_at_its_settings_and_follows_a_change(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        settings = {"master_volume": 0.5, "sfx_volume": 0.3, "muted": True}
        (tmp_path / "config").mkdir()
        (tmp_path / "config" / "game_config.json").write_text(
            json.dumps({"audio": settings}), encoding="utf-8"
        )
        monkeypatch.chdir(tmp_path)
        application = create_headless_application()
        try:
            container = application.container
            system = container.get(IAudioSystem)  # type: ignore[type-abstract]
            assert system.get_master_volume() == 0.5
            assert system.get_sfx_volume() == 0.3
            assert system.get_music_volume() == AudioConfig().music_volume
            assert system.is_bus_muted(AudioBusType.MASTER)

            system.set_sfx_volume(0.9)
            config = container.get(ConfigManager)
            assert config.update_setting("audio", "muted", False)
            assert config.update_setting("audio", "music_volume", 0.1)
            assert not system.is_bus_muted(AudioBusType.MASTER)
            assert system.get_music_volume() == 0.1
            assert system.get_sfx_volume() == 0.9, "the game's own, left alone"
        finally:
            application.shutdown()


def test_every_sound_is_looked_up_once_a_frame(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    system = NativeAudioSystem(output="offline")
    clip = NativeSoundLoader(system.mixer).load(str(_tone(tmp_path / "a.wav", 0.1)))
    sounds = [system.play_sfx(clip, loops=-1 if n % 2 else 0) for n in range(20)]
    calls: list[str] = []

    class Counted:
        def __init__(self, mixer: Any) -> None:
            self._mixer = mixer

        def __getattr__(self, name: str) -> Any:
            calls.append(name)
            return getattr(self._mixer, name)

    system.mixer.render(RATE)
    monkeypatch.setattr(system, "mixer", Counted(system.mixer))
    system.update()
    assert calls == ["playing"]
    assert set(system._playing) == set(sounds[1::2])
    system.shutdown()


@pytest.mark.parametrize("count", [0, -1, 100_000])
def test_a_number_of_channels_the_mixer_has_not_is_refused(count: int) -> None:
    with pytest.raises(ValueError, match="num_channels"):
        NativeAudioSystem(output="offline", num_channels=count)
