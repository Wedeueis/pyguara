"""Particles that are aimed, delayed, faded or cut from a shared sheet."""

from __future__ import annotations

import math

import pytest

from pyguara.common.random import RandomStream
from pyguara.common.types import Rect, Vector2
from pyguara.graphics.backends.headless_renderer import HeadlessTexture
from pyguara.graphics.components.particles import (
    PARTICLE_PRESETS,
    Particle,
    ParticleSystem,
)
from pyguara.graphics.types import RenderBatch

SHEET = HeadlessTexture("sheet", 64, 64)
ORIGIN = Vector2(0, 0)


def _slots(pool: ParticleSystem) -> list[tuple[float, ...]]:
    """What each live particle holds: x, y, velocity x and y, life, rotation."""
    slots = [pool._native.slot(index) for index in range(pool._capacity)]
    return [slot[:6] for slot in slots if slot[6]]


def _only(pool: ParticleSystem) -> RenderBatch:
    (batch,) = pool.batches(1.0, ORIGIN)
    return batch


def _heading(slot: tuple[float, ...]) -> float:
    return math.degrees(math.atan2(slot[3], slot[2]))


class TestEmit:
    """The options of an emission."""

    def test_direction_is_the_middle_of_the_spread(self) -> None:
        pool = ParticleSystem(200, RandomStream(1))
        pool.emit(SHEET, ORIGIN, count=200, spread=40.0, direction=-90.0)
        headings = [_heading(slot) for slot in _slots(pool)]
        assert -110.01 <= min(headings) < -105
        assert -75 < max(headings) <= -69.99

    def test_without_a_direction_the_spread_starts_at_right(self) -> None:
        pool = ParticleSystem(200, RandomStream(1))
        pool.emit(SHEET, ORIGIN, count=200, spread=40.0)
        headings = [_heading(slot) for slot in _slots(pool)]
        assert min(headings) >= -0.01 and max(headings) <= 40.01

    def test_aligned_particles_point_the_way_they_fly(self) -> None:
        pool = ParticleSystem(20, RandomStream(1))
        pool.emit(SHEET, ORIGIN, count=20, spread=90.0, direction=0.0, aligned=True)
        for slot in _slots(pool):
            assert slot[5] == pytest.approx(_heading(slot), abs=0.01)

    def test_a_pair_gives_each_particle_a_life_of_its_own(self) -> None:
        pool = ParticleSystem(100, RandomStream(1))
        pool.emit(SHEET, ORIGIN, count=100, life=(0.5, 2.0))
        lives = [slot[4] for slot in _slots(pool)]
        assert 0.5 <= min(lives) < 0.7 and 1.8 < max(lives) <= 2.0

    def test_each_particle_picks_one_of_several_source_rects(self) -> None:
        left, right = Rect(0, 0, 32, 64), Rect(32, 0, 32, 64)
        pool = ParticleSystem(50, RandomStream(1))
        pool.emit(SHEET, ORIGIN, count=50, source_rect=[left, right])
        batch = _only(pool)
        assert batch.source_rects_enabled
        assert left in batch.source_rects and right in batch.source_rects
        assert all(rect in (left, right) for rect in batch.source_rects)

    def test_without_a_source_rect_the_batch_has_none(self) -> None:
        pool = ParticleSystem(5, RandomStream(1))
        pool.emit(SHEET, ORIGIN, count=5)
        batch = _only(pool)
        assert not batch.source_rects_enabled and batch.source_rects == []

    def test_an_unused_option_draws_nothing_from_the_stream(self) -> None:
        """A recorded game replays the same after the options were added."""
        rng, by_hand = RandomStream(5), RandomStream(5)
        ParticleSystem(10, rng).emit(SHEET, ORIGIN, count=10)
        for _ in range(30):
            by_hand.uniform(0, 1)
        assert rng.uniform(0, 1) == by_hand.uniform(0, 1)


class TestSpawn:
    """Particles with values of their own."""

    def test_a_delayed_particle_is_not_drawn_or_moved_until_its_time(self) -> None:
        pool = ParticleSystem(4)
        pool.spawn(SHEET, [Particle(ORIGIN, Vector2(100, 0), delay=0.5)])
        pool.update(0.4)
        assert pool.live_count == 1
        assert pool.batches(1.0, ORIGIN) == []
        assert _slots(pool)[0][:2] == (0.0, 0.0)

    def test_the_rest_of_the_tick_a_delay_ends_in_is_not_lost(self) -> None:
        pool = ParticleSystem(4)
        pool.spawn(SHEET, [Particle(ORIGIN, Vector2(100, 0), delay=0.5)])
        pool.update(0.4)
        pool.update(0.3)
        x, _, _, _, life, _ = _slots(pool)[0]
        assert x == pytest.approx(20.0, abs=1e-3)
        assert life == pytest.approx(0.8, abs=1e-5)

    @pytest.mark.parametrize("ticks", [1, 7, 60])
    def test_drag_slows_as_much_at_any_frame_rate(self, ticks: int) -> None:
        pool = ParticleSystem(4)
        pool.spawn(SHEET, [Particle(ORIGIN, Vector2(100, 0), life=5.0, drag=0.75)])
        for _ in range(ticks):
            pool.update(1.0 / ticks)
        assert _slots(pool)[0][2] == pytest.approx(25.0, abs=0.01)

    def test_a_particle_grows_to_its_last_scale(self) -> None:
        pool = ParticleSystem(4)
        particle = Particle(
            ORIGIN, life=2.0, scale=Vector2(1, 1), scale_end=Vector2(3, 0)
        )
        pool.spawn(SHEET, [particle])
        pool.update(1.0)
        assert _only(pool).scales == [pytest.approx((2.0, 0.5))]

    @pytest.mark.parametrize(
        ("age", "alpha"), [(0.0, 0), (0.1, 100), (0.5, 200), (0.75, 100)]
    )
    def test_fades_scale_the_alpha(self, age: float, alpha: int) -> None:
        pool = ParticleSystem(4)
        particle = Particle(
            ORIGIN, color_start=(10, 20, 30, 200), fade_in=0.2, fade_out=0.5
        )
        pool.spawn(SHEET, [particle])
        pool.update(age)
        assert _only(pool).colors == [(10, 20, 30, alpha)]

    def test_a_color_without_an_end_stays(self) -> None:
        pool = ParticleSystem(4)
        pool.spawn(SHEET, [Particle(ORIGIN, color_start=(1, 2, 3, 4))])
        pool.update(0.9)
        assert _only(pool).colors == [(1, 2, 3, 4)]

    def test_particles_of_one_texture_share_a_batch(self) -> None:
        part = Rect(8, 8, 16, 16)
        pool = ParticleSystem(4)
        pool.spawn(SHEET, [Particle(ORIGIN), Particle(ORIGIN, source_rect=part)])
        batch = _only(pool)
        assert batch.source_rects == [None, part]
        assert batch.centered

    def test_each_texture_keeps_its_own_parts(self) -> None:
        part, other = Rect(8, 8, 16, 16), HeadlessTexture("other", 64, 64)
        pool = ParticleSystem(4)
        pool.spawn(SHEET, [Particle(ORIGIN, source_rect=part)])
        pool.spawn(other, [Particle(ORIGIN), Particle(ORIGIN, source_rect=part)])
        first, second = pool.batches(1.0, ORIGIN)
        assert (first.texture, first.source_rects) == (SHEET, [part])
        assert (second.texture, second.source_rects) == (other, [None, part])

    @pytest.mark.parametrize("rate", [20, 144])
    def test_drag_and_a_pull_land_in_one_place_at_any_frame_rate(
        self, rate: int
    ) -> None:
        after = []
        for ticks in (60, rate):
            pool = ParticleSystem(1)
            pull = Vector2(0, 300)
            pool.spawn(
                SHEET,
                [Particle(ORIGIN, Vector2(100, 0), 5.0, acceleration=pull, drag=0.6)],
            )
            for _ in range(ticks):
                pool.update(1.0 / ticks)
            after.append(_slots(pool)[0][:4])
        assert after[1] == pytest.approx(after[0], abs=0.05)

    @pytest.mark.parametrize("drag", [-0.1, 1.5, math.nan])
    def test_a_drag_that_is_no_share_is_refused(self, drag: float) -> None:
        pool = ParticleSystem(4)
        with pytest.raises(ValueError, match="drag must be from 0 to 1"):
            pool.spawn(SHEET, [Particle(ORIGIN), Particle(ORIGIN, drag=drag)])
        assert pool.live_count == 0

    def test_what_does_not_fit_is_dropped(self) -> None:
        pool = ParticleSystem(3)
        assert pool.spawn(SHEET, [Particle(ORIGIN)] * 5) == 3
        assert pool.spawn(SHEET, [Particle(ORIGIN)]) == 0

    def test_the_newest_is_drawn_last_after_the_pool_wraps(self) -> None:
        pool = ParticleSystem(4)
        short = [Particle(Vector2(x, 0), life=0.1) for x in (0, 1)]
        pool.spawn(SHEET, [*short, Particle(Vector2(2, 0)), Particle(Vector2(3, 0))])
        pool.update(0.2)
        pool.spawn(SHEET, [Particle(Vector2(4, 0))])
        assert [x for x, _ in _only(pool).destinations] == [2, 3, 4]

    def test_clear_removes_all_and_forgets_the_textures(self) -> None:
        pool = ParticleSystem(4)
        pool.spawn(SHEET, [Particle(ORIGIN, source_rect=Rect(0, 0, 8, 8))])
        pool.clear()
        assert pool.live_count == 0
        assert pool._textures == [] and pool._rects == [None]
        pool.spawn(HeadlessTexture("other", 8, 8), [Particle(ORIGIN)])
        assert _only(pool).texture.path == "other"

    def test_the_native_pool_refuses_columns_of_another_length(self) -> None:
        pool = ParticleSystem(4)
        with pytest.raises(ValueError, match="rects has 2 entries for 1 particles"):
            pool._native.spawn(0, [(0.0,) * 18], [1, 1])

    def test_a_source_rect_nobody_named_is_refused(self) -> None:
        pool = ParticleSystem(4)
        pool._native.spawn(0, [(1.0,) * 18], [3])
        pool._native.update(1.5)
        with pytest.raises(ValueError, match="source rect 3, and there are 1"):
            pool.batches(1.0, ORIGIN)


@pytest.mark.parametrize(
    ("name", "down"), [("fire", -1), ("smoke", -1), ("sparks", -1), ("rain", 1)]
)
def test_a_preset_sets_off_the_way_its_name_says(name: str, down: int) -> None:
    """Fire and smoke drifted right and down: the spread began at right."""
    pool = ParticleSystem(500, RandomStream(3))
    pool.emit_preset(name, SHEET, ORIGIN)
    slots = _slots(pool)
    assert len(slots) == PARTICLE_PRESETS[name].count
    across = sum(slot[2] for slot in slots) / len(slots)
    along = sum(slot[3] for slot in slots) / len(slots) * down
    assert along > 0
    assert abs(across) < along
