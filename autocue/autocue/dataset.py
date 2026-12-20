"""Model inputs and labels: cached bar features plus per-bar cue labels, split by folds.

    ds = Dataset()                          # data/index.jsonl + data/folds.json + feature cache
    ds.train_ids(heldout=2)                 # CV tracks of every fold except 2
    for track in ds.iter_fold(2): ...       # TrackData: inputs, labels, unreachable cues
    ds.load_input(track_id)                 # what a model may see when predicting (no labels)

Labels cover the bars of the track (TrackInput.bar_index): y_cue is 1 on the bar of every
reachable cue, y_name the class of that cue (0 none, 1 last32, 2 last24, 3 last16). A cue
is reachable when it is on a bar line (on_bar and at most HIT_TOL_MS from it), its bar is
one of the track's bars, and it is the first cue on that bar (a named cue is preferred).
The others are listed in TrackData.unreachable with the reason; under the headline metric
they are misses for every model. autocue.evaluate counts reachability with the same rule.

The bars of a track are the grid bars starting inside the audio on Serato's timeline. The
feature cache holds the decoded duration; without a cache file the index's mutagen
estimate is used.

LOCKED TEST SET: tracks of fold -1 can only be listed, read or loaded with final=True.
Dataset.records leaves them out. Training, tuning, normalisation and model selection never
pass final=True; only the one final run does (autocue.evaluate). Do not glob FEATURES_DIR
for statistics: it holds locked-test files too.
"""

import functools
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from autocue.folds import CV_FOLDS, TEST_FOLD, FoldAssignment, load_folds
from autocue.grid import Grid
from autocue.library import CUE_CLASSES, CueRecord, TrackRecord, load_index
from autocue.paths import FEATURES_DIR

STEPS_PER_BAR = 16
N_MELS = 32
N_FLUX_BANDS = 3
FEATURE_ARRAYS = ("mel_mean", "mel_max", "flux", "bar_index", "bar_time")
FEATURE_SCALARS = ("lag_s", "duration_s", "sr", "feature_version")
CLASS_ID = {cls: i for i, cls in enumerate(CUE_CLASSES)}
CLASS_CUE_NAME = ("", "last 32", "last 24", "last 16")  # cue name written for each class id
BAR_TIME_TOLERANCE_S = 0.002
HIT_TOL_MS = 60.0  # a hit lies at most this far from the true cue, on the same bar line


class LockedTestError(RuntimeError):
    """A locked-test track was requested without final=True."""


@dataclass(frozen=True)
class Features:
    """One feature cache file."""

    mel_mean: NDArray[np.float16]
    mel_max: NDArray[np.float16]
    flux: NDArray[np.float16]
    bar_index: NDArray[np.int32]
    bar_time: NDArray[np.float32]
    lag_s: float
    duration_s: float
    sr: int
    feature_version: int | str

    @property
    def n_bars(self) -> int:
        return len(self.bar_index)


@dataclass(frozen=True)
class TrackInput:
    """Everything a model may use to predict one track: grid, bars, features, genre cluster."""

    track_id: str
    genre_cluster: str
    grid: Grid
    duration_s: float
    bar_index: NDArray[np.int64]
    bar_time: NDArray[np.float64]
    features: Features | None

    @property
    def n_bars(self) -> int:
        return len(self.bar_index)

    def pos_ms(self, bar: int) -> int:
        """Cue position (Serato milliseconds) of the bar line of bar."""
        return round(float(self.grid.bar_time(bar)) * 1000.0)


@dataclass(frozen=True)
class UnreachableCue:
    cue: CueRecord
    reason: str  # "off_bar" (not on a bar line), "outside" (bar not covered), "duplicate_bar"


@dataclass(frozen=True)
class TrackData:
    """A training / evaluation example: inputs plus labels per bar row."""

    input: TrackInput
    fold: int
    cues: tuple[CueRecord, ...]
    y_cue: NDArray[np.int8]
    y_name: NDArray[np.int8]
    unreachable: tuple[UnreachableCue, ...]

    @property
    def track_id(self) -> str:
        return self.input.track_id

    @property
    def cue_bars(self) -> NDArray[np.int64]:
        """Bars that carry a label (y_cue == 1)."""
        return self.input.bar_index[self.y_cue == 1]


def features_path(track_id: str, features_dir: Path = FEATURES_DIR) -> Path:
    return Path(features_dir) / f"{track_id}.npz"


def read_features(path: Path) -> Features:
    """Read and shape-check one feature cache file (no locked-test guard: use Dataset.load_features)."""
    with np.load(path) as npz:
        arrays = {name: npz[name] for name in FEATURE_ARRAYS}
        scalars = {name: npz[name].item() for name in FEATURE_SCALARS}
    features = Features(**arrays, **scalars)
    n = features.n_bars
    expected = {
        "mel_mean": (n, STEPS_PER_BAR, N_MELS),
        "mel_max": (n, STEPS_PER_BAR, N_MELS),
        "flux": (n, STEPS_PER_BAR, N_FLUX_BANDS),
        "bar_time": (n,),
    }
    for name, shape in expected.items():
        if getattr(features, name).shape != shape:
            raise ValueError(f"{path.stem}: {name} has shape {getattr(features, name).shape}, expected {shape}")
    if n == 0 or np.any(np.diff(features.bar_index) != 1):
        raise ValueError(f"{path.stem}: bar_index is empty or not contiguous")
    return features


def label_cues(cues: Sequence[CueRecord], first_bar: int, last_bar: int) -> tuple[dict[int, int], list[UnreachableCue]]:
    """Reachable bar -> index of its cue in cues, and the unreachable cues (see module docstring)."""
    by_bar: dict[int, list[int]] = {}
    unreachable: list[UnreachableCue] = []
    for i in sorted(range(len(cues)), key=lambda i: cues[i].slot):
        cue = cues[i]
        if not cue.on_bar or abs(cue.delta_ms) > HIT_TOL_MS:
            unreachable.append(UnreachableCue(cue, "off_bar"))
        elif not first_bar <= cue.bar <= last_bar:
            unreachable.append(UnreachableCue(cue, "outside"))
        else:
            by_bar.setdefault(cue.bar, []).append(i)
    kept: dict[int, int] = {}
    for bar, indices in by_bar.items():
        kept[bar] = next((i for i in indices if cues[i].cls != "none"), indices[0])
        unreachable += [UnreachableCue(cues[i], "duplicate_bar") for i in indices if i != kept[bar]]
    return kept, unreachable


def bar_labels(
    cues: Sequence[CueRecord], bar_index: NDArray[np.integer]
) -> tuple[NDArray[np.int8], NDArray[np.int8], tuple[UnreachableCue, ...]]:
    """y_cue, y_name per bar row and the cues no bar row can represent."""
    n = len(bar_index)
    first = int(bar_index[0]) if n else 0
    kept, unreachable = label_cues(cues, first, first + n - 1)
    y_cue = np.zeros(n, dtype=np.int8)
    y_name = np.zeros(n, dtype=np.int8)
    for bar, i in kept.items():
        y_cue[bar - first] = 1
        y_name[bar - first] = CLASS_ID[cues[i].cls]
    return y_cue, y_name, tuple(unreachable)


class Dataset:
    """Index + folds + feature cache, with the locked-test guard (see module docstring).

    records: every index record except those of the locked test set.
    """

    def __init__(
        self,
        records: Iterable[TrackRecord] | None = None,
        folds: FoldAssignment | None = None,
        features_dir: Path = FEATURES_DIR,
    ) -> None:
        all_records = {r.id: r for r in (load_index() if records is None else records)}
        self.folds = load_folds() if folds is None else folds
        self.features_dir = Path(features_dir)
        self._fold = {tid: f for tid, f in self.folds.folds.items() if tid in all_records}
        self._all_records = all_records
        self.records: Mapping[str, TrackRecord] = {
            tid: r for tid, r in all_records.items() if self._fold.get(tid) != TEST_FOLD
        }
        self.stale_ids = sorted(set(self.folds.folds) - set(self._fold))
        self.unassigned_ids = sorted(tid for tid, r in all_records.items() if r.usable and tid not in self._fold)

    def fold_of(self, track_id: str) -> int:
        """Fold of a track; KeyError for tracks without a fold."""
        return self._fold[track_id]

    def has_fold(self, track_id: str) -> bool:
        return track_id in self._fold

    def record(self, track_id: str, *, final: bool = False) -> TrackRecord:
        """The index record of a track; locked-test records need final=True."""
        self._guard(track_id, final)
        return self._all_records[track_id]

    def ids(self, fold: int, *, final: bool = False) -> list[str]:
        """Sorted track ids of one fold; the locked test fold needs final=True."""
        if fold == TEST_FOLD and not final:
            raise LockedTestError("the locked test set is only available with final=True")
        return sorted(tid for tid, f in self._fold.items() if f == fold)

    def cv_ids(self) -> list[str]:
        """All tracks of the CV folds 0..4."""
        return sorted(tid for tid, f in self._fold.items() if f in CV_FOLDS)

    def train_ids(self, heldout: int) -> list[str]:
        """CV tracks of every fold except heldout (never the locked test set)."""
        if heldout not in CV_FOLDS:
            raise ValueError(f"heldout must be a CV fold, got {heldout}")
        return sorted(tid for tid, f in self._fold.items() if f in CV_FOLDS and f != heldout)

    def has_features(self, track_id: str) -> bool:
        return features_path(track_id, self.features_dir).is_file()

    def load_features(self, track_id: str, *, final: bool = False) -> Features:
        """The cached features of a track; locked-test tracks need final=True."""
        self._guard(track_id, final)
        return read_features(features_path(track_id, self.features_dir))

    def bar_range(self, track_id: str, *, final: bool = False) -> tuple[int, int]:
        """First and last bar of the track (from the feature cache when it has the track)."""
        return self._timeline(track_id, final)[1:]

    def load_input(self, track_id: str, *, final: bool = False, features: bool = True) -> TrackInput:
        """Prediction-time view of a track; without features only the bars and the grid."""
        record = self.record(track_id, final=final)
        grid = record.beat_grid()
        if grid is None:
            raise ValueError(f"{track_id} has no usable beat grid")
        if features:
            feats = self.load_features(track_id, final=final)
            bar_index = feats.bar_index.astype(np.int64)
            bar_time = feats.bar_time.astype(np.float64)
            drift = np.max(np.abs(bar_time - grid.bar_time(bar_index)))
            if drift > BAR_TIME_TOLERANCE_S:
                raise ValueError(f"{track_id}: cached bar_time differs from the grid by {drift * 1000:.1f} ms")
            duration_s = feats.duration_s
        else:
            feats = None
            duration_s, first, last = self._timeline(track_id, final)
            bar_index = np.arange(first, last + 1, dtype=np.int64)
            bar_time = np.atleast_1d(np.asarray(grid.bar_time(bar_index), dtype=np.float64))
        return TrackInput(track_id, record.genre_cluster, grid, duration_s, bar_index, bar_time, feats)

    def load_track(self, track_id: str, *, final: bool = False, features: bool = True) -> TrackData:
        """Inputs plus labels of one track; KeyError for a track without a fold."""
        fold = self.fold_of(track_id)
        track_input = self.load_input(track_id, final=final, features=features)
        cues = tuple(self._all_records[track_id].cues)
        y_cue, y_name, unreachable = bar_labels(cues, track_input.bar_index)
        return TrackData(track_input, fold, cues, y_cue, y_name, unreachable)

    def iter_tracks(
        self, track_ids: Iterable[str], *, final: bool = False, features: bool = True
    ) -> Iterator[TrackData]:
        """TrackData for each id; with features=True tracks without a cache file are skipped."""
        for tid in track_ids:
            if features and not self.has_features(tid):
                continue
            yield self.load_track(tid, final=final, features=features)

    def iter_fold(self, fold: int, *, final: bool = False, features: bool = True) -> Iterator[TrackData]:
        return self.iter_tracks(self.ids(fold, final=final), final=final, features=features)

    def _timeline(self, track_id: str, final: bool) -> tuple[float, int, int]:
        """Serato duration and bar range: decoded audio (cache) or mutagen's estimate (index)."""
        record = self.record(track_id, final=final)
        path = features_path(track_id, self.features_dir)
        if path.is_file():
            with np.load(path) as npz:
                bar_index = npz["bar_index"]
                return float(npz["duration_s"]), int(bar_index[0]), int(bar_index[-1])
        grid = record.beat_grid()
        if grid is None:
            raise ValueError(f"{track_id} has no usable beat grid")
        return float(record.duration_s), *grid.bar_range(record.duration_s)

    def _guard(self, track_id: str, final: bool) -> None:
        if self._fold.get(track_id) == TEST_FOLD and not final:
            raise LockedTestError(f"{track_id} belongs to the locked test set; pass final=True only in the final run")


@functools.cache
def default_dataset() -> Dataset:
    """The project's Dataset (data/index.jsonl, data/folds.json, data/cache/features)."""
    return Dataset()


def load_track(track_id: str, *, final: bool = False, features: bool = True) -> TrackData:
    """Features plus labels of one track from the project's default Dataset."""
    return default_dataset().load_track(track_id, final=final, features=features)
