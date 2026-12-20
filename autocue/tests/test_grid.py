import numpy as np
import pytest

from autocue.grid import Grid
from autocue.serato_tags import BEATGRID, BeatGrid, parse_beatgrid

SINGLE = Grid((0.1,), (), 150.0)  # 0.4 s per beat, 1.6 s per bar
# 16 beats at 0.625 s, 32 beats at 0.296875 s, then 140 bpm.
MULTI = Grid((0.5, 10.5, 20.0), (16, 32), 140.0)


def test_single_marker_beat_times():
    assert SINGLE.beat_time(0) == pytest.approx(0.1)
    assert SINGLE.beat_time(4) == pytest.approx(1.7)
    assert SINGLE.beat_time(-4) == pytest.approx(-1.5)
    assert SINGLE.beat_time(0.5) == pytest.approx(0.3)
    assert SINGLE.bar_time(10) == pytest.approx(16.1)
    assert isinstance(SINGLE.beat_time(3), float)


def test_multi_marker_knots_and_tempi():
    assert np.allclose(MULTI.beat_time(MULTI.marker_beats), [0.5, 10.5, 20.0])
    assert np.allclose(MULTI.marker_beats, [0, 16, 48])
    assert MULTI.beat_time(8) == pytest.approx(0.5 + 8 * 0.625)
    assert MULTI.beat_time(16 + 8) == pytest.approx(10.5 + 8 * 0.296875)
    assert MULTI.beat_time(48 + 7) == pytest.approx(20.0 + 7 * 60 / 140)


def test_before_first_marker_uses_first_segment_tempo():
    assert MULTI.beat_time(-4) == pytest.approx(0.5 - 4 * 0.625)
    assert MULTI.beat_index(0.0) == pytest.approx(-0.8)


@pytest.mark.parametrize("grid", [SINGLE, MULTI])
def test_round_trip_and_monotonic(grid):
    k = np.linspace(-40, 400, 20001)
    t = grid.beat_time(k)
    assert np.all(np.diff(t) > 0)
    assert np.allclose(grid.beat_index(t), k, atol=1e-9)
    seconds = np.linspace(-5, 200, 5001)
    assert np.allclose(grid.beat_time(grid.beat_index(seconds)), seconds, atol=1e-9)


def test_array_shapes_are_preserved():
    k = np.arange(12).reshape(3, 4)
    assert MULTI.beat_time(k).shape == (3, 4)
    bars, deltas = MULTI.nearest_bar(np.zeros((2, 5)))
    assert bars.shape == deltas.shape == (2, 5)
    assert bars.dtype == np.int64


def test_nearest_bar_scalar_and_sign():
    bar, delta = SINGLE.nearest_bar(16.1 + 0.03)
    assert (bar, delta) == (10, pytest.approx(0.03))
    bar, delta = SINGLE.nearest_bar(16.1 - 0.7)
    assert (bar, delta) == (10, pytest.approx(-0.7))
    bar, _ = SINGLE.nearest_bar(-1.5)
    assert bar == -1
    assert isinstance(bar, int)


def test_nearest_bar_is_closest_in_time_across_tempo_change():
    # Bar 4 ends the slow segment at 10.5 s; bars are 2.5 s before and 1.1875 s after it.
    t = np.linspace(0, 30, 3001)
    bars, deltas = MULTI.nearest_bar(t)
    candidates = np.arange(-2, 30)
    brute = candidates[np.argmin(np.abs(t[:, None] - MULTI.bar_time(candidates)[None, :]), axis=1)]
    assert np.array_equal(bars, brute)
    assert np.allclose(deltas, t - MULTI.bar_time(bars))


@pytest.mark.parametrize("grid", [SINGLE, MULTI, Grid((1.6,), (), 150.0)])
@pytest.mark.parametrize("duration", [0.05, 1.6, 17.7, 61.3])
def test_bar_range_matches_brute_force(grid, duration):
    candidates = np.arange(-50, 100)
    times = grid.bar_time(candidates)
    inside = candidates[(times >= 0) & (times < duration)]
    first, last = grid.bar_range(duration)
    if inside.size:
        assert (first, last) == (inside[0], inside[-1])
    else:
        assert last < first


def test_bar_range_includes_bar_exactly_at_zero():
    assert Grid((1.6,), (), 150.0).bar_range(3.3) == (-1, 1)


@pytest.mark.parametrize(
    "args",
    [((), (), 120.0), ((0.0, 1.0), (), 120.0), ((0.0, 1.0), (0,), 120.0), ((1.0, 0.5), (4,), 120.0), ((0.0,), (), 0.0)],
)
def test_invalid_grids_rejected(args):
    with pytest.raises(ValueError):
        Grid(*args)


def test_from_beatgrid():
    assert Grid.from_beatgrid(BeatGrid((0.5, 10.5, 20.0), (16, 32), 140.0)) == MULTI
    with pytest.raises(ValueError):
        Grid.from_beatgrid(BeatGrid((), (), None))


@pytest.mark.library
def test_real_multi_marker_grids(library_geobs, library_reference):
    grids = [parse_beatgrid(g[BEATGRID]) for g in library_geobs.values() if BEATGRID in g]
    multi = [bg for bg in grids if len(bg.positions_s) > 1]
    assert len(multi) == library_reference["library"]["multi_marker_grids"]
    for bg in multi:
        assert all(b % 4 == 0 for b in bg.beats_to_next)  # every marker is a downbeat
        grid = Grid.from_beatgrid(bg)
        assert np.allclose(grid.beat_time(grid.marker_beats), bg.positions_s, atol=1e-9)
        k = np.linspace(-16, grid.marker_beats[-1] + 64, 4001)
        t = grid.beat_time(k)
        assert np.all(np.diff(t) > 0)
        assert np.allclose(grid.beat_index(t), k, atol=1e-6)
        first, last = grid.bar_range(t[-1])
        assert grid.bar_time(first) >= 0 > grid.bar_time(first - 1)
        assert grid.bar_time(last) < t[-1] <= grid.bar_time(last + 1)
