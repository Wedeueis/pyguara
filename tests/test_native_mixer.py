"""The native mixer's own surface: what it refuses, and how it lets go."""

from __future__ import annotations

import gc
import math
import os
import struct
import sys
import threading
import time
import wave
from collections.abc import Iterator
from io import BytesIO
from typing import Any

import numpy as np
import pytest

from pyguara import native

RATE = 44100


@pytest.fixture
def mixer() -> Iterator[Any]:
    made = native.require_extension("the mixer tests").NativeMixer(RATE, "offline")
    yield made
    made.close()


def _clip(mixer: Any, frames: int = 4410, value: int = 8192) -> Any:
    return mixer.clip(struct.pack("<h", value) * frames, RATE, 1)


def _wav(frames: int, value: int = 8192) -> bytes:
    out = BytesIO()
    with wave.open(out, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(RATE)
        file.writeframes(struct.pack("<h", value) * frames)
    return out.getvalue()


def _left(mixer: Any, frames: int) -> np.ndarray:
    return np.frombuffer(mixer.render(frames), dtype="<f4")[::2]


def _play_music(mixer: Any, *data: bytes, **options: Any) -> None:
    sources = [(f"{index}.wav", held) for index, held in enumerate(data)]
    mixer.play_music(sources, [1.0] * len(data), **options)


def _decoded(mixer: Any) -> None:
    deadline = time.perf_counter() + 5
    while mixer.music_decoding:
        assert time.perf_counter() < deadline, "the music never decoded"
        time.sleep(0.002)


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_a_gain_that_is_no_number_is_refused_and_the_mix_goes_on(
    mixer: Any, bad: float
) -> None:
    clip = _clip(mixer)
    voice = mixer.play(clip, 1.0, 1.0)
    for refused in (
        lambda: mixer.play(clip, bad, 1.0),
        lambda: mixer.play(clip, 1.0, bad),
        lambda: mixer.set_gains(voice, 1.0, bad),
        lambda: mixer.set_music_gain(bad),
        lambda: _play_music(mixer, _wav(64), gain=bad),
        lambda: mixer.play_music([("m.wav", _wav(64))], [bad]),
    ):
        with pytest.raises(ValueError, match="finite"):
            refused()
    assert np.all(_left(mixer, 256) == 0.25)


def test_a_duck_of_no_depth_leaves_the_music_free(mixer: Any) -> None:
    _play_music(mixer, _wav(RATE))
    _decoded(mixer)
    flat, deep = _clip(mixer, 100, 0), _clip(mixer, 100, 0)
    mixer.duck_music(mixer.play(deep, 1.0, 1.0), 0.9, 0, 1)
    mixer.duck_music(mixer.play(flat, 1.0, 1.0), 0.0, 0, 0)
    _left(mixer, 2048)
    assert mixer.music_duck == 0.0
    assert _left(mixer, 64)[-1] == pytest.approx(0.25, abs=1e-4)


def test_music_starts_at_the_volume_set_while_it_decoded(mixer: Any) -> None:
    _play_music(mixer, _wav(RATE * 20), gain=1.0)
    mixer.set_music_gain(0.5)
    _decoded(mixer)
    assert _left(mixer, 64)[-1] == pytest.approx(0.125, abs=1e-4)


def test_music_that_fails_to_decode_leaves_the_old_tracks_layers(mixer: Any) -> None:
    _play_music(mixer, *[_wav(RATE)] * 2)
    _decoded(mixer)
    _play_music(mixer, b"not audio", crossfade=True)
    _decoded(mixer)
    assert mixer.music_layer_count == 2
    mixer.set_music_layer_level(1, 0.0)
    assert _left(mixer, 64)[-1] == pytest.approx(0.25, abs=1e-4)


def test_a_track_has_a_most_layers(mixer: Any) -> None:
    with pytest.raises(ValueError, match="at most 32 layers"):
        _play_music(mixer, *[b""] * 33)


def test_a_high_pitch_stays_inside_a_short_loop(mixer: Any) -> None:
    ramp = struct.pack("<64h", *(100 * n for n in range(64)))
    clip = mixer.clip(ramp, RATE, 1)
    mixer.play(clip, 1.0, 1.0, pitch=9.0, loops=-1, loop_start=10.0, loop_end=12.0)
    heard = _left(mixer, 500)[2:] * 32768
    assert heard.min() >= 999 and heard.max() <= 1200


@pytest.mark.parametrize("pitch", [0.0, -1.0, 1025.0, math.nan, math.inf])
def test_a_pitch_a_cursor_cannot_follow_is_refused(mixer: Any, pitch: float) -> None:
    with pytest.raises(ValueError, match="pitch"):
        mixer.play(_clip(mixer), 1.0, 1.0, pitch=pitch)


def test_a_group_there_is_none_of_is_refused(mixer: Any) -> None:
    for call in (
        lambda: mixer.pause(4),
        lambda: mixer.resume(4),
        lambda: mixer.play(_clip(mixer), 1.0, 1.0, group=4),
    ):
        with pytest.raises(ValueError, match="4 groups"):
            call()


def test_there_is_a_most_voices_and_ended_ones_make_room(mixer: Any) -> None:
    clip = _clip(mixer, 64)
    voices = [mixer.play(clip, 0.0, 0.0) for _ in range(mixer.max_voices)]
    assert None not in voices
    assert mixer.play(clip, 1.0, 1.0) is None
    mixer.render(65)
    assert mixer.voice_count == 0
    assert mixer.play(clip, 1.0, 1.0) is not None


def test_a_closed_mixer_does_nothing(mixer: Any) -> None:
    clip = _clip(mixer)
    voice = mixer.play(clip, 1.0, 1.0)
    mixer.close()
    mixer.close()
    assert mixer.output == "closed"
    assert mixer.play(clip, 1.0, 1.0) is None
    assert not mixer.is_playing(voice)
    _play_music(mixer, _wav(64))
    assert not mixer.music_playing
    with pytest.raises(RuntimeError, match="offline"):
        mixer.render(8)


def test_closing_while_a_track_decodes_forgets_it(mixer: Any) -> None:
    _play_music(mixer, _wav(RATE * 20))
    mixer.close()
    time.sleep(0.3)
    assert not mixer.music_playing


def test_the_silent_clock_ends_with_its_mixer_closed_or_not() -> None:
    module = native.require_extension("the mixer tests")

    def clocks() -> set[str]:
        if not sys.platform.startswith("linux"):
            pytest.skip("counts threads through /proc")
        found = set()
        for task in os.listdir("/proc/self/task"):
            try:
                with open(f"/proc/self/task/{task}/comm", encoding="utf-8") as comm:
                    if comm.read().strip() == "pyguara-silent":
                        found.add(task)
            except FileNotFoundError:  # it ended while we looked
                continue
        return found

    def settles_at(count: int) -> bool:
        # A thread names itself once it runs, and leaves the list once it is
        # gone: both a moment after the call that asked for it.
        deadline = time.perf_counter() + 5
        while len(clocks() - before) != count and time.perf_counter() < deadline:
            time.sleep(0.001)
        return len(clocks() - before) == count

    # Another test's may still be there, and end at any time.
    before = clocks()
    closed = module.NativeMixer(RATE, "silent")
    dropped = module.NativeMixer(RATE, "silent")
    assert settles_at(2)
    closed.close()
    del dropped
    gc.collect()
    assert settles_at(0)


def test_the_silent_clock_keeps_time() -> None:
    module = native.require_extension("the mixer tests")
    mixer = module.NativeMixer(RATE, "silent")
    voice = mixer.play(_clip(mixer, RATE // 2), 1.0, 1.0)
    started = time.perf_counter()
    while mixer.is_playing(voice):
        assert time.perf_counter() - started < 5
        time.sleep(0.002)
    assert time.perf_counter() - started > 0.45
    mixer.close()


def test_a_game_that_hammers_a_playing_mixer_loses_nothing() -> None:
    """Far more than the queue holds, with tracks landing from other threads."""
    module = native.require_extension("the mixer tests")
    mixer = module.NativeMixer(RATE, "silent")
    clip = _clip(mixer, 64, 0)
    held = [mixer.play(clip, 0.0, 0.0, loops=-1) for _ in range(200)]
    for turn in range(200):
        for voice in held:
            mixer.set_gains(voice, turn / 200, 0.0)
        if turn % 20 == 0:
            _play_music(mixer, _wav(2000), crossfade=True, fade_ms=5)
        mixer.stop(mixer.play(clip, 0.0, 0.0))
    assert sorted(mixer.playing()) == sorted(held)
    mixer.stop_effects()
    mixer.stop_music()
    assert mixer.voice_count == 0 and not mixer.music_playing
    mixer.close()


def test_music_asked_for_is_in_the_next_frames_rendered(mixer: Any) -> None:
    """However long it takes to decode: nothing else is late offline."""
    _play_music(mixer, _wav(RATE * 20))
    assert (_left(mixer, 256) > 0).all()


def test_a_track_that_has_ended_has_no_layers(mixer: Any) -> None:
    _play_music(mixer, *[_wav(100)] * 2, looping=False)
    assert mixer.music_layer_count == 2
    _left(mixer, 4096)
    assert not mixer.music_playing and mixer.music_layer_count == 0
    # A game that follows the action with the music does not have to ask.
    mixer.set_music_layer_level(1, 0.5)


def test_rendering_lets_other_threads_run(mixer: Any) -> None:
    turns: list[float] = []
    stop = threading.Event()

    def note_the_time() -> None:
        while not stop.is_set():
            turns.append(time.perf_counter())
            time.sleep(0.001)

    _play_music(mixer, _wav(RATE * 2))
    other = threading.Thread(target=note_the_time, daemon=True)
    other.start()
    began = time.perf_counter()
    mixer.render(RATE * 120)
    ended = time.perf_counter()
    stop.set()
    other.join()
    inside = [turn for turn in turns if began < turn < ended]
    assert len(inside) > 5
