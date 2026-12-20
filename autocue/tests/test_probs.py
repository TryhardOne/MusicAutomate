"""Tests of autocue.probs: file format, checks and the fold protocol of run_cv_probs."""

from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pytest
from test_dataset import bar_ms, make_folds, make_record, write_features

from autocue.dataset import Dataset, LockedTestError, TrackData, TrackInput
from autocue.folds import TEST_FOLD
from autocue.probs import (
    as_marginals,
    bar_index_of,
    check_probs,
    probs_path,
    read_probs,
    run_cv_probs,
    run_test_probs,
    write_probs,
)


@pytest.fixture
def cv_dataset(tmp_path: Path) -> Dataset:
    """25 CV tracks (5 per fold) and 3 locked-test tracks, all with features."""
    records, fold_of = [], {}
    for i in range(28):
        tid = f"t{i:02d}"
        records.append(make_record(tid, [(bar_ms(16), ""), (bar_ms(70 + i), "last 32")]))
        fold_of[tid] = TEST_FOLD if i >= 25 else i % 5
    features_dir = tmp_path / "features"
    for record in records:
        write_features(features_dir, record)
    return Dataset(records, make_folds(fold_of), features_dir=features_dir)


class _SpyModel:
    """Puts all unnamed-cue mass on row 16 and records what it was shown."""

    def __init__(self, fold: int, log: dict) -> None:
        self.fold, self.log = fold, log

    def fit(self, train: Sequence[TrackData]) -> None:
        self.log.setdefault("fit", {})[self.fold] = {t.track_id for t in train}

    def predict_proba(self, track: TrackInput) -> np.ndarray:
        assert not hasattr(track, "y_cue")
        self.log.setdefault("predict", {}).setdefault(self.fold, set()).add(track.track_id)
        p = np.zeros((track.n_bars, 4))
        p[16, 0] = 1.5  # run_cv_probs clips this to a valid probability
        return p


def test_as_marginals_clips_and_rescales_rows() -> None:
    p = as_marginals(np.array([[0.2, 0.1, 0.0, 0.0], [0.9, 0.9, 0.0, 0.2], [-0.5, 2.0, 0.0, 0.0]]))
    assert p.dtype == np.float32
    np.testing.assert_allclose(p[0], [0.2, 0.1, 0.0, 0.0], atol=1e-6)
    np.testing.assert_allclose(p[1], np.array([0.9, 0.9, 0.0, 0.2]) / 2.0, atol=1e-6)
    np.testing.assert_allclose(p[2], [0.0, 1.0, 0.0, 0.0], atol=1e-6)


def test_write_read_roundtrip(tmp_path: Path) -> None:
    path = probs_path("exp", 3, tmp_path)
    assert path == tmp_path / "exp" / "probs" / "fold3.npz"
    assert probs_path("exp", TEST_FOLD, tmp_path).name == "test.npz"
    probs = {"a": np.full((5, 4), 0.1), "b": np.zeros((7, 4))}
    write_probs(path, probs)
    back = read_probs(path)
    assert set(back) == {"a", "b"} and back["a"].dtype == np.float32 and back["b"].shape == (7, 4)
    assert not list(path.parent.glob("*.tmp"))


def test_check_probs_rejects_bad_files(cv_dataset: Dataset) -> None:
    tid = cv_dataset.ids(0)[0]
    n = len(bar_index_of(tid, cv_dataset))
    good = np.full((n, 4), 0.2, dtype=np.float32)
    check_probs({tid: good}, cv_dataset, 0)
    with pytest.raises(ValueError, match="belongs to fold"):
        check_probs({tid: good}, cv_dataset, 1)
    with pytest.raises(ValueError, match="shape"):
        check_probs({tid: good[:-1]}, cv_dataset, 0)
    with pytest.raises(ValueError, match="at most 1"):
        check_probs({tid: good * 2}, cv_dataset, 0)
    with pytest.raises(ValueError, match="not a track with a fold"):
        check_probs({"nope": good}, cv_dataset, 0)
    test_id = cv_dataset.ids(TEST_FOLD, final=True)[0]
    with pytest.raises(LockedTestError):
        check_probs({test_id: good}, cv_dataset, TEST_FOLD)
    check_probs({test_id: good}, cv_dataset, TEST_FOLD, final=True)


def test_run_cv_probs_respects_the_protocol(cv_dataset: Dataset, tmp_path: Path) -> None:
    log: dict = {}
    out = run_cv_probs("spy", lambda f: _SpyModel(f, log), cv_dataset, out_dir=tmp_path, log=lambda _: None)
    assert out == tmp_path / "spy" / "probs"
    test_ids = set(cv_dataset.ids(TEST_FOLD, final=True))
    for fold in range(5):
        heldout = set(cv_dataset.ids(fold))
        assert log["predict"][fold] == heldout
        assert not log["fit"][fold] & heldout and not log["fit"][fold] & test_ids
        assert len(log["fit"][fold]) == 20
        probs = read_probs(probs_path("spy", fold, tmp_path))
        assert set(probs) == heldout
        assert all(p[16, 0] == 1.0 and p.sum() == 1.0 for p in probs.values())
    # A second run resumes from the files without fitting again.
    log.clear()
    run_cv_probs("spy", lambda f: _SpyModel(f, log), cv_dataset, out_dir=tmp_path, log=lambda _: None)
    assert not log


def test_run_cv_probs_rejects_the_test_fold(cv_dataset: Dataset, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="CV folds only"):
        run_cv_probs("spy", lambda f: _SpyModel(f, {}), cv_dataset, folds=[TEST_FOLD], out_dir=tmp_path)


def test_run_test_probs_needs_final(cv_dataset: Dataset, tmp_path: Path) -> None:
    log: dict = {}
    with pytest.raises(LockedTestError):
        run_test_probs("spy", lambda f: _SpyModel(f, log), cv_dataset, out_dir=tmp_path)
    path, model = run_test_probs(
        "spy", lambda f: _SpyModel(f, log), cv_dataset, final=True, out_dir=tmp_path, log=lambda _: None
    )
    assert isinstance(model, _SpyModel)
    assert log["fit"][TEST_FOLD] == set(cv_dataset.cv_ids())
    assert set(read_probs(path)) == set(cv_dataset.ids(TEST_FOLD, final=True))
