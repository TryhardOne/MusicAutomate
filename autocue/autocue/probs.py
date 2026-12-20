"""Per-bar class probabilities: the interface between cue models and the decoder.

A probability model turns one track into an array p of shape [n_bars, 4], aligned with the
bar rows of the feature cache (Features.bar_index). Column c is the probability that the bar
carries a cue of class c, in dataset.CLASS_ID order: 0 unnamed cue, 1 "last 32", 2 "last 24",
3 "last 16". The columns are marginals of mutually exclusive events, so a row sums to at
most 1; the remainder is "no cue on this bar".

FILES
experiments/<name>/probs/fold<f>.npz holds one float32 array per held-out track of CV fold f
(key = track id); probs/test.npz holds the locked test set. autocue.decode turns these files
into cues and scores them.

PROTOCOL
run_cv_probs produces the fold files under the protocol of autocue.evaluate: for fold f a
fresh model's fit() receives the TrackData of the other CV folds only, and predict_proba()
receives one TrackInput (no labels) of fold f. Anything a model tunes (early stopping,
normalisation, hyperparameters) therefore has to come from a split inside its training
tracks. run_test_probs fits on all CV folds and predicts the locked test set; it needs
final=True and belongs to the single final run.
"""

import os
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

from autocue.dataset import Dataset, LockedTestError, TrackData, TrackInput
from autocue.folds import CV_FOLDS, TEST_FOLD
from autocue.library import CUE_CLASSES
from autocue.paths import EXPERIMENTS_DIR

N_PROB_CLASSES = len(CUE_CLASSES)
PROBS_SUBDIR = "probs"
ROW_SUM_SLACK = 1e-3

type Probs = dict[str, NDArray[np.float32]]


class ProbModel(Protocol):
    """What run_cv_probs / run_test_probs drive."""

    def fit(self, train: Sequence[TrackData]) -> None: ...

    def predict_proba(self, track: TrackInput) -> NDArray[np.floating]: ...


def probs_path(name: str, fold: int, out_dir: Path = EXPERIMENTS_DIR) -> Path:
    """experiments/<name>/probs/fold<f>.npz, or probs/test.npz for the locked test set."""
    stem = "test" if fold == TEST_FOLD else f"fold{fold}"
    return Path(out_dir) / name / PROBS_SUBDIR / f"{stem}.npz"


def as_marginals(p: NDArray[np.floating]) -> NDArray[np.float32]:
    """Clip to [0, 1] and scale down rows that sum to more than 1 (e.g. independent sigmoids)."""
    p = np.clip(np.asarray(p, dtype=np.float64), 0.0, 1.0)
    total = p.sum(axis=1, keepdims=True)
    return (p / np.maximum(total, 1.0)).astype(np.float32)


def write_probs(path: Path, probs: Mapping[str, NDArray[np.floating]]) -> None:
    """Write one float32 array per track id, replacing the file atomically."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("wb") as fh:
        np.savez_compressed(fh, **{tid: np.asarray(p, dtype=np.float32) for tid, p in probs.items()})
    os.replace(tmp, path)


def read_probs(path: Path) -> Probs:
    with np.load(Path(path)) as npz:
        return {tid: npz[tid] for tid in npz.files}


def check_probs(probs: Mapping[str, NDArray[np.floating]], dataset: Dataset, fold: int, *, final: bool = False) -> None:
    """Raise unless every array belongs to a track of fold and has the contract's shape and range."""
    if fold == TEST_FOLD and not final:
        raise LockedTestError("probabilities of the locked test set are only handled with final=True")
    for tid, p in probs.items():
        if not dataset.has_fold(tid):
            raise ValueError(f"{tid} is not a track with a fold")
        if dataset.fold_of(tid) != fold:
            raise ValueError(f"{tid} belongs to fold {dataset.fold_of(tid)}, not {fold}")
        n_bars = len(bar_index_of(tid, dataset, final=final))
        if p.shape != (n_bars, N_PROB_CLASSES):
            raise ValueError(f"{tid}: probabilities have shape {p.shape}, expected {(n_bars, N_PROB_CLASSES)}")
        if not np.all(np.isfinite(p)) or p.min() < 0.0 or p.sum(axis=1).max() > 1.0 + ROW_SUM_SLACK:
            raise ValueError(f"{tid}: probabilities must be finite, >= 0 and sum to at most 1 per bar (see as_marginals)")


def bar_index_of(track_id: str, dataset: Dataset, *, final: bool = False) -> NDArray[np.int64]:
    """Bar numbers of the probability rows of a track: the bar range of its feature cache file."""
    first, last = dataset.bar_range(track_id, final=final)
    return np.arange(first, last + 1, dtype=np.int64)


def run_cv_probs(
    name: str,
    make_model: Callable[[int], ProbModel],
    dataset: Dataset,
    *,
    folds: Sequence[int] = CV_FOLDS,
    out_dir: Path = EXPERIMENTS_DIR,
    resume: bool = True,
    log: Callable[[str], None] = print,
) -> Path:
    """Fit on the other CV folds, predict each held-out fold, write experiments/<name>/probs/fold<f>.npz.

    make_model(f) returns a fresh model for held-out fold f. Only tracks with a feature cache
    file take part. resume=True skips folds whose file exists. Returns the probs directory.
    """
    for fold in folds:
        if fold not in CV_FOLDS:
            raise ValueError(f"run_cv_probs handles CV folds only, got {fold}")
        path = probs_path(name, fold, out_dir)
        if resume and path.exists():
            log(f"Fold {fold}: bereits vorhanden, übersprungen ({path.name})")
            continue
        heldout = [tid for tid in dataset.ids(fold) if dataset.has_features(tid)]
        train_ids = dataset.train_ids(fold)
        if set(train_ids) & set(heldout):
            raise RuntimeError(f"fold {fold}: training and held-out tracks overlap")
        train = list(dataset.iter_tracks(train_ids))
        log(f"Fold {fold}: trainiere auf {len(train)} Tracks …")
        model = make_model(fold)
        model.fit(train)
        probs = {tid: as_marginals(model.predict_proba(dataset.load_input(tid))) for tid in heldout}
        check_probs(probs, dataset, fold)
        write_probs(path, probs)
        log(f"Fold {fold}: Wahrscheinlichkeiten für {len(probs)} Tracks geschrieben")
    return probs_path(name, CV_FOLDS[0], out_dir).parent


def run_test_probs(
    name: str,
    make_model: Callable[[int], ProbModel],
    dataset: Dataset,
    *,
    final: bool = False,
    out_dir: Path = EXPERIMENTS_DIR,
    log: Callable[[str], None] = print,
) -> tuple[Path, ProbModel]:
    """Fit on all CV folds and predict the locked test set into probs/test.npz; returns (path, model)."""
    if not final:
        raise LockedTestError("predicting the locked test set needs final=True")
    train = list(dataset.iter_tracks(dataset.cv_ids()))
    log(f"Finaler Lauf: trainiere auf {len(train)} Tracks …")
    model = make_model(TEST_FOLD)
    model.fit(train)
    test_ids = [tid for tid in dataset.ids(TEST_FOLD, final=True) if dataset.has_features(tid)]
    probs = {tid: as_marginals(model.predict_proba(dataset.load_input(tid, final=True))) for tid in test_ids}
    check_probs(probs, dataset, TEST_FOLD, final=True)
    path = probs_path(name, TEST_FOLD, out_dir)
    write_probs(path, probs)
    return path, model
