"""What it costs to have many scripted sequences running at once."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from pyguara.scripting.coroutines import CoroutineManager
from tests.performance.conftest import measure


def _forever() -> Iterator[None]:
    while True:
        yield


def _update_of(count: int) -> float:
    manager = CoroutineManager()
    for _ in range(count):
        manager.start_coroutine(_forever())  # type: ignore[arg-type]
    return measure(lambda: manager.update(1 / 60))


@pytest.mark.performance
def test_an_update_grows_with_the_sequences_and_not_their_square() -> None:
    """Sixteen times as many cost about sixteen times as much, not 256."""
    assert _update_of(1600) < _update_of(100) * 40
