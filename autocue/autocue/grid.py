"""Beat grid math on Serato's timeline.

A Grid maps a beat index k (0 = first marker; negative and fractional allowed) to seconds
and back. Between markers the map is linear; before the first marker it continues with
the first segment's tempo, after the last marker with the terminal bpm. Bar b starts at
beat 4*b, the first marker being the downbeat of bar 0. Segment beat counts are multiples
of 4 in every multi-marker grid of the library, so each marker is a downbeat as well.

Every method accepts a scalar or a numpy array and returns the same shape (Python
scalars for scalar input).
"""

import math
from dataclasses import dataclass, field

import numpy as np
from numpy.typing import ArrayLike, NDArray

from autocue.serato_tags import BeatGrid

BEATS_PER_BAR = 4

type FloatOrArray = float | NDArray[np.float64]
type IntOrArray = int | NDArray[np.int64]


@dataclass(frozen=True)
class Grid:
    """Piecewise-linear beat grid built from Serato markers (see module docstring)."""

    positions_s: tuple[float, ...]
    beats_to_next: tuple[int, ...]
    bpm: float
    _times: NDArray[np.float64] = field(init=False, repr=False, compare=False)
    _beats: NDArray[np.float64] = field(init=False, repr=False, compare=False)
    _sec_per_beat: NDArray[np.float64] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not self.positions_s:
            raise ValueError("grid needs at least one marker")
        if len(self.beats_to_next) != len(self.positions_s) - 1:
            raise ValueError("beats_to_next needs one value per non-terminal marker")
        if any(b <= 0 for b in self.beats_to_next):
            raise ValueError("beats between markers must be positive")
        if not (math.isfinite(self.bpm) and self.bpm > 0):
            raise ValueError(f"invalid bpm {self.bpm}")
        times = np.asarray(self.positions_s, dtype=np.float64)
        if np.any(np.diff(times) <= 0):
            raise ValueError("marker positions must increase")
        segment_beats = np.asarray(self.beats_to_next, dtype=np.float64)
        object.__setattr__(self, "_times", times)
        object.__setattr__(self, "_beats", np.concatenate(([0.0], np.cumsum(segment_beats))))
        object.__setattr__(self, "_sec_per_beat", np.append(np.diff(times) / segment_beats, 60.0 / self.bpm))

    @classmethod
    def from_beatgrid(cls, grid: BeatGrid) -> "Grid":
        """Grid of a parsed "Serato BeatGrid" frame; ValueError when it has no markers."""
        if grid.bpm is None:
            raise ValueError("beat grid has no markers")
        return cls(grid.positions_s, grid.beats_to_next, grid.bpm)

    @property
    def marker_beats(self) -> NDArray[np.float64]:
        """Beat index of every marker (0 for the first)."""
        return self._beats.copy()

    def beat_time(self, k: ArrayLike) -> FloatOrArray:
        """Seconds at beat index k."""
        k = np.asarray(k, dtype=np.float64)
        seg = _segment(self._beats, k)
        return _scalar_or_array(self._times[seg] + (k - self._beats[seg]) * self._sec_per_beat[seg])

    def beat_index(self, t: ArrayLike) -> FloatOrArray:
        """Fractional beat index at t seconds (inverse of beat_time)."""
        t = np.asarray(t, dtype=np.float64)
        seg = _segment(self._times, t)
        return _scalar_or_array(self._beats[seg] + (t - self._times[seg]) / self._sec_per_beat[seg])

    def bar_time(self, b: ArrayLike) -> FloatOrArray:
        """Seconds at which bar b starts (bar b = beat 4*b; fractional b allowed)."""
        return self.beat_time(np.asarray(b, dtype=np.float64) * BEATS_PER_BAR)

    def nearest_bar(self, t: ArrayLike) -> tuple[IntOrArray, FloatOrArray]:
        """Bar line closest in time to t and the signed distance t - bar_time(bar) in seconds."""
        t = np.asarray(t, dtype=np.float64)
        lower = np.floor(np.asarray(self.beat_index(t)) / BEATS_PER_BAR)
        later_is_closer = self.bar_time(lower + 1) - t < t - self.bar_time(lower)
        bar = np.where(later_is_closer, lower + 1, lower)
        delta = t - self.bar_time(bar)
        return _scalar_or_array(bar.astype(np.int64)), _scalar_or_array(np.asarray(delta))

    def bar_range(self, duration_s: float) -> tuple[int, int]:
        """First and last bar starting inside [0, duration_s); last < first when there is none."""
        first = math.ceil(self.beat_index(0.0) / BEATS_PER_BAR)
        # The two corrections absorb float rounding when a bar starts exactly at a bound.
        while self.bar_time(first - 1) >= 0.0:
            first -= 1
        while self.bar_time(first) < 0.0:
            first += 1
        last = math.ceil(self.beat_index(duration_s) / BEATS_PER_BAR) - 1
        while self.bar_time(last + 1) < duration_s:
            last += 1
        while self.bar_time(last) >= duration_s:
            last -= 1
        return first, last


def _segment(knots: NDArray[np.float64], x: NDArray[np.float64]) -> NDArray[np.intp]:
    """Index of the grid segment that holds x; outside the knots the outer segments extend."""
    return np.clip(np.searchsorted(knots, x, side="right") - 1, 0, len(knots) - 1)


def _scalar_or_array(values: np.ndarray) -> int | float | np.ndarray:
    return values.item() if values.ndim == 0 else values
