"""Music is decoded as it is heard, and stops being decoded when it is not."""

from __future__ import annotations

import os
import struct
import sys
import time
import wave
import zipfile
from collections.abc import Iterator
from io import BytesIO
from pathlib import Path

import numpy as np
import pytest

from pyguara import assets
from pyguara.audio.backends.native.native_audio import NativeAudioSystem
from pyguara.audio.types import AudioBusType

RATE = 48_000


def _ramp(frames: int, rate: int = RATE, first: int = 1) -> bytes:
    """A mono WAV whose every sample says where it is."""
    out = BytesIO()
    with wave.open(out, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(rate)
        samples = (np.arange(frames) + first) % 30_000
        file.writeframes(samples.astype("<i2").tobytes())
    return out.getvalue()


@pytest.fixture
def system() -> Iterator[NativeAudioSystem]:
    audio = NativeAudioSystem(frequency=RATE, output="offline")
    yield audio
    audio.shutdown()


@pytest.fixture(autouse=True)
def _no_packs() -> Iterator[None]:
    yield
    assets.unmount_all()


def _decoded(system: NativeAudioSystem) -> None:
    deadline = time.perf_counter() + 5
    while system.mixer.music_decoding:
        assert time.perf_counter() < deadline, "the music never started"
        time.sleep(0.001)


def _heard(system: NativeAudioSystem, frames: int) -> np.ndarray:
    mixed = np.frombuffer(system.mixer.render(frames), dtype="<f4")
    return np.round(mixed[::2] * 32768).astype(int)


def test_every_frame_of_a_long_track_is_heard_in_order_and_round_again(
    system: NativeAudioSystem, tmp_path: Path
) -> None:
    """Rendered far faster than it is played, and longer than is ever kept."""
    frames = RATE * 7 + 123
    path = tmp_path / "long.wav"
    path.write_bytes(_ramp(frames))
    system.play_music(str(path), fade_ms=0)
    _decoded(system)

    heard = np.concatenate([_heard(system, 9_999) for _ in range(80)])

    expected = (np.arange(len(heard)) % frames + 1) % 30_000
    assert np.array_equal(heard, expected)
    assert system.mixer.music_missed == 0


def test_a_track_at_another_rate_is_what_decoding_it_whole_gives(
    system: NativeAudioSystem, tmp_path: Path
) -> None:
    from pyguara.native import require_extension

    path = tmp_path / "other.wav"
    path.write_bytes(_ramp(22_050 * 2, rate=22_050))
    module = require_extension("the music tests")
    pcm, rate, channels = module.decode_audio(str(path))
    whole = np.frombuffer(
        module.resample_pcm(pcm, rate, channels, RATE, 1), dtype="<i2"
    )
    system.play_music(str(path), loop=False, fade_ms=0)
    _decoded(system)
    heard = _heard(system, len(whole) + 10)
    assert np.array_equal(heard[: len(whole)], whole)
    assert not heard[len(whole) :].any()
    assert not system.is_music_playing()


@pytest.mark.parametrize("packing", [zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED])
def test_a_packed_track_is_heard_as_a_loose_one(
    system: NativeAudioSystem, tmp_path: Path, packing: int
) -> None:
    pack = tmp_path / "game.pak"
    with zipfile.ZipFile(pack, "w") as archive:
        archive.writestr("music/first.txt", "something before it")
        info = zipfile.ZipInfo("music/track.wav")
        info.compress_type = packing
        info.extra = struct.pack("<HH4s", 0xCAFE, 4, b"more")
        archive.writestr(info, _ramp(4_000))
    root = tmp_path / "gone"
    assets.mount_pack(pack, root=root)
    path = root / "music" / "track.wav"

    where = assets.region(path)

    if packing == zipfile.ZIP_STORED:
        assert where is not None
        file, start, size = where
        with open(file, "rb") as held:
            held.seek(start)
            assert held.read(size) == assets.read_bytes(path)
    else:
        assert where is None
    system.play_music(str(path), loop=False, fade_ms=0)
    _decoded(system)
    assert np.array_equal(_heard(system, 4_000), np.arange(4_000) + 1)


def test_a_file_that_is_nowhere_is_reported_and_leaves_the_music(
    system: NativeAudioSystem, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with pytest.raises(FileNotFoundError, match="no such asset"):
        assets.region(tmp_path / "gone.ogg")
    path = tmp_path / "here.wav"
    path.write_bytes(_ramp(4_000))
    system.play_music(str(path), fade_ms=0)
    _decoded(system)

    system.play_music_layers([str(path), str(tmp_path / "gone.ogg")], [1.0, 1.0])

    assert "Failed to play music" in caplog.text
    assert system.is_music_playing()


def test_music_that_is_held_is_not_waited_for(
    system: NativeAudioSystem, tmp_path: Path
) -> None:
    path = tmp_path / "held.wav"
    path.write_bytes(_ramp(4_000))
    system.pause_bus(AudioBusType.MUSIC)
    system.play_music(str(path), fade_ms=0)
    _decoded(system)
    assert not _heard(system, RATE * 3).any()
    system.resume_bus(AudioBusType.MUSIC)
    assert _heard(system, 3).tolist() == [1, 2, 3]


def _decoding_threads() -> set[str]:
    found = set()
    for task in os.listdir("/proc/self/task"):
        try:
            with open(f"/proc/self/task/{task}/comm", encoding="utf-8") as comm:
                if comm.read().strip() == "pyguara-music":
                    found.add(task)
        except FileNotFoundError:  # it ended while we looked
            continue
    return found


@pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="counts threads through /proc"
)
def test_no_track_goes_on_decoding_once_it_is_not_wanted(tmp_path: Path) -> None:
    def settles_at(count: int) -> bool:
        deadline = time.perf_counter() + 5
        while len(_decoding_threads() - before) != count:
            if time.perf_counter() > deadline:
                return False
            time.sleep(0.002)
        return True

    path = tmp_path / "long.wav"
    path.write_bytes(_ramp(RATE * 20))
    system = NativeAudioSystem(frequency=RATE, output="offline")
    before = _decoding_threads()
    for _ in range(50):
        system.play_music(str(path), fade_ms=10, crossfade=True)
    _decoded(system)
    # One that was ready before the next was asked for has started, and is
    # decoded until it has faded out.
    _heard(system, RATE)
    system.is_music_playing()
    assert settles_at(1), "each took the place of the last"

    system.play_music(str(path), fade_ms=10, crossfade=True)
    _decoded(system)
    _heard(system, RATE)
    system.is_music_playing()
    assert settles_at(1), "the old one has faded out"

    for _ in range(20):
        system.play_music(str(path), fade_ms=10, crossfade=True)
    system.mixer.close()
    assert _decoding_threads() <= before, "closing waits for all of them"

    system.stop_music(fade_ms=0)
    assert settles_at(0)
    system.play_music(str(path))
    system.shutdown()
    assert settles_at(0)
