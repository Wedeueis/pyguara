"""Tests for `RandomStream` and `RandomService` (pyguara/common/random.py,
pyguara/random/service.py)."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from pyguara.common.random import RandomStream, weighted_choice
from pyguara.random.service import RandomService

# ========== RandomStream ==========


def test_stream_is_deterministic_given_seed() -> None:
    a = RandomStream(42)
    b = RandomStream(42)

    sequence_a = [a.random() for _ in range(10)]
    sequence_b = [b.random() for _ in range(10)]

    assert sequence_a == sequence_b


def test_stream_get_state_restore_state_resumes_mid_sequence() -> None:
    original = RandomStream(7)
    for _ in range(5):
        original.random()

    snapshot = original.get_state()
    expected_tail = [original.randint(0, 1000) for _ in range(5)]

    resumed = RandomStream()
    resumed.restore_state(snapshot)
    actual_tail = [resumed.randint(0, 1000) for _ in range(5)]

    assert actual_tail == expected_tail


def test_stream_restore_state_accepts_json_round_tripped_state() -> None:
    original = RandomStream(7)
    for _ in range(3):
        original.uniform(0, 1)

    round_tripped = json.loads(json.dumps(original.get_state()))
    expected_tail = [original.uniform(0, 1) for _ in range(5)]

    resumed = RandomStream()
    resumed.restore_state(round_tripped)
    actual_tail = [resumed.uniform(0, 1) for _ in range(5)]

    assert actual_tail == expected_tail


# ========== RandomService ==========


def test_service_derives_stable_named_streams_across_instances() -> None:
    a = RandomService(root_seed=123)
    b = RandomService(root_seed=123)

    sequence_a = [a.stream("enemy_ai").random() for _ in range(5)]
    sequence_b = [b.stream("enemy_ai").random() for _ in range(5)]

    assert sequence_a == sequence_b


def test_service_named_stream_derivation_ignores_string_hash_salting() -> None:
    """Guards against a `hash(name)`-based derivation: `str` hashing is
    salted per process via `PYTHONHASHSEED` unless disabled, which would
    make the same named stream diverge across runs."""
    script = (
        "from pyguara.random.service import RandomService; "
        "s = RandomService(root_seed=123).stream('enemy_ai'); "
        "print([s.random() for _ in range(5)])"
    )

    def run_with_hash_seed(hash_seed: str) -> str:
        result = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            env={"PYTHONHASHSEED": hash_seed, "PATH": os.environ["PATH"]},
            check=True,
        )
        return result.stdout.strip()

    assert run_with_hash_seed("0") == run_with_hash_seed("1")


def test_service_distinct_names_produce_distinct_streams() -> None:
    service = RandomService(root_seed=1)

    sequence_a = [service.stream("a").random() for _ in range(5)]
    sequence_b = [service.stream("b").random() for _ in range(5)]

    assert sequence_a != sequence_b


def test_service_get_state_restore_state_round_trip() -> None:
    original = RandomService(root_seed=99)
    original.stream("a").random()
    original.stream("b").random()

    snapshot = json.loads(json.dumps(original.get_state()))
    expected_a = [original.stream("a").random() for _ in range(3)]
    expected_b = [original.stream("b").random() for _ in range(3)]

    restored = RandomService(root_seed=0)
    restored.restore_state(snapshot)
    actual_a = [restored.stream("a").random() for _ in range(3)]
    actual_b = [restored.stream("b").random() for _ in range(3)]

    assert actual_a == expected_a
    assert actual_b == expected_b

    # A name never touched before the snapshot is still lazily re-derivable,
    # and matches a fresh same-seed service exactly.
    fresh = RandomService(root_seed=99)
    assert restored.stream("c").random() == fresh.stream("c").random()


def test_service_default_root_seed_is_present_and_int() -> None:
    service = RandomService()

    assert isinstance(service.root_seed, int)


class TestReseed:
    """`reseed()` exists for replay: a recording stores the root seed it ran
    under, and playback has to put the service back on it before the first
    frame or the recorded inputs drive a world making different choices.

    `restore_state()` could do it, but
    `restore_state({"root_seed": s, "streams": {}})` to mean "start again
    from s" reads like a snapshot restore and is not one.
    """

    def test_reseeding_reproduces_a_fresh_service_on_that_seed(self) -> None:
        """The property replay depends on: same seed, same draws."""
        pristine = RandomService(root_seed=99)
        reference = [pristine.stream("loot").randint(0, 10_000) for _ in range(5)]

        service = RandomService(root_seed=1)
        service.stream("loot").randint(0, 10_000)  # draw first, as a run would
        service.reseed(99)

        assert [
            service.stream("loot").randint(0, 10_000) for _ in range(5)
        ] == reference

    def test_reseeding_reports_the_new_root(self) -> None:
        service = RandomService(root_seed=1)

        service.reseed(7)

        assert service.root_seed == 7

    def test_reseeding_discards_streams_rather_than_continuing_them(self) -> None:
        """A stream left mid-sequence would continue rather than reproduce."""
        service = RandomService(root_seed=5)
        first = [service.stream("loot").random() for _ in range(3)]

        service.reseed(5)  # the *same* seed

        assert [service.stream("loot").random() for _ in range(3)] == first

    def test_a_stream_somebody_holds_is_reseeded_with_the_rest(self) -> None:
        """A system keeps the stream it asked for once, such as the audio's."""
        service = RandomService(root_seed=5)
        held = service.stream("loot")
        held.random()

        service.reseed(7)

        assert service.stream("loot") is held
        assert held.random() == RandomService(7).stream("loot").random()

    def test_a_stream_somebody_holds_is_restored_with_the_rest(self) -> None:
        """Those of the snapshot where they were, and a later one unused."""
        service = RandomService(root_seed=5)
        held = service.stream("loot")
        held.random()
        state = json.loads(json.dumps(service.get_state()))
        expected = held.random()
        later = service.stream("later")
        first_of_later = later.random()

        service.restore_state(state)

        assert held.random() == expected
        assert later.random() == first_of_later

    def test_a_bad_snapshot_changes_nothing(self) -> None:
        """Half a restore would be neither run."""
        service = RandomService(root_seed=5)
        held = service.stream("loot")
        state = service.get_state()
        with pytest.raises((TypeError, ValueError)):
            service.restore_state(
                {"root_seed": 9, "streams": {"loot": held.get_state(), "x": [1]}}
            )

        assert service.get_state() == state


class _Rolls(RandomStream):
    """A stream whose `uniform` is what the test says."""

    def __init__(self, share: float) -> None:
        super().__init__(0)
        self.share = share

    def uniform(self, a: float, b: float) -> float:
        return a + (b - a) * self.share


def test_a_weight_of_zero_is_never_picked() -> None:
    """Not even by a roll of exactly 0, or one that rounds to the total."""
    choices = [("never", 0.0), ("low", 1.0), ("high", 1.0), ("last", 0.0)]
    assert weighted_choice(_Rolls(0.0), choices) == "low"
    assert weighted_choice(_Rolls(0.5), choices) == "high"
    assert weighted_choice(_Rolls(1.0), choices) == "high"


@pytest.mark.parametrize("weight", [-1.0, float("nan"), float("inf")])
def test_a_weight_that_means_nothing_is_refused(weight: float) -> None:
    """It used to skew the others, or always pick the last."""
    with pytest.raises(ValueError, match="'b'"):
        weighted_choice(RandomStream(1), [("a", 5.0), ("b", weight)])
