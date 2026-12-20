"""Tests of autocue.models.gbm on small synthetic tracks (builders from test_dataset)."""

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from test_dataset import bar_ms, make_folds, make_record, write_features

import autocue.models.gbm as gbm
from autocue.dataset import Dataset, TrackData
from autocue.models.gbm import GbmConfig, GbmModel, _class_probs, _inner_groups, bar_features, stage2_features

FAST = GbmConfig(max_iter=30, stage2_max_iter=15, min_samples_leaf=5, max_leaf_nodes=15, neg_rate=1.0)
N_TRAIN = 12


def _levels(drop: int, n: int = 120, end: int = 100) -> np.ndarray:
    """Quiet intro, loud from bar drop, a breakdown of 8 bars at drop + 32, quiet outro from bar end."""
    levels = np.full(n, -45.0)
    levels[drop:end] = -12.0
    levels[drop + 32 : drop + 40] = -30.0
    return levels


def _track_record(tid: str, drop: int, **kwargs):
    return make_record(tid, [(bar_ms(drop), ""), (bar_ms(drop + 40), ""), (bar_ms(68), "last 32")], **kwargs)


@pytest.fixture
def train_set(tmp_path: Path) -> tuple[Dataset, list[TrackData]]:
    records, fold_of = [], {}
    features_dir = tmp_path / "features"
    for i in range(N_TRAIN):
        tid = f"t{i:02d}"
        drop = 8 + 4 * (i % 4)
        records.append(_track_record(tid, drop))
        write_features(features_dir, records[-1], _levels(drop))
        fold_of[tid] = i % 4
    dataset = Dataset(records, make_folds(fold_of), features_dir=features_dir)
    return dataset, list(dataset.iter_tracks(dataset.cv_ids()))


@pytest.fixture
def fitted(train_set: tuple[Dataset, list[TrackData]]) -> GbmModel:
    model = GbmModel(FAST, seed=0)
    model.fit(train_set[1])
    return model


def _single(tmp_path: Path, record, levels: np.ndarray | None = None) -> Dataset:
    write_features(tmp_path / "single", record, levels)
    return Dataset([record], make_folds({}), features_dir=tmp_path / "single")


def test_predict_proba_shape_and_range(fitted: GbmModel, train_set: tuple[Dataset, list[TrackData]]) -> None:
    track = train_set[1][0].input
    p = fitted.predict_proba(track)
    assert p.shape == (track.n_bars, 4) and p.dtype == np.float32
    assert np.all(np.isfinite(p)) and p.min() >= 0.0 and p.sum(axis=1).max() <= 1.0 + 1e-5


def test_save_load_gives_the_same_probabilities(fitted: GbmModel, train_set, tmp_path: Path) -> None:
    path = tmp_path / "model" / "gbm.joblib"
    fitted.save(path)
    loaded = GbmModel.load(path)
    assert loaded.config == fitted.config and loaded.feature_names == fitted.feature_names
    for track in train_set[1][:3]:
        np.testing.assert_array_equal(loaded.predict_proba(track.input), fitted.predict_proba(track.input))


def test_learns_the_drop_and_last32(fitted: GbmModel, tmp_path: Path) -> None:
    """An unseen track with its drop at bar 20: the drop and the last-32 bar get the highest scores."""
    dataset = _single(tmp_path, _track_record("new", 20), _levels(20))
    track = dataset.load_input("new")
    p = fitted.predict_proba(track)
    assert int(track.bar_index[np.argmax(p[:, 0])]) in (20, 60)
    assert int(track.bar_index[np.argmax(p[:, 1])]) == 68


def test_fit_is_reproducible(train_set) -> None:
    a, b = GbmModel(FAST, seed=3), GbmModel(FAST, seed=3)
    a.fit(train_set[1])
    b.fit(train_set[1])
    track = train_set[1][5].input
    np.testing.assert_array_equal(a.predict_proba(track), b.predict_proba(track))


@pytest.mark.parametrize(
    "kwargs",
    [
        {"duration_s": 3.0},  # one bar
        {"duration_s": 7.0},  # a handful of bars
        {"first_marker_s": 9.0},  # bars -4 .. -1 before the first marker
        {"markers": ([0.5, 64.5], [64]), "bpm": 128.0},  # multi-marker grid, tempo change
    ],
)
def test_unusual_tracks_work(fitted: GbmModel, tmp_path: Path, kwargs: dict) -> None:
    record = make_record("odd", [], **kwargs)
    track = _single(tmp_path, record).load_input("odd")
    p = fitted.predict_proba(track)
    assert p.shape == (track.n_bars, 4) and np.all(np.isfinite(p)) and p.sum(axis=1).max() <= 1.0 + 1e-5
    if "first_marker_s" in kwargs:
        assert track.bar_index[0] < 0


def test_predict_proba_does_not_depend_on_labels(fitted: GbmModel, tmp_path: Path) -> None:
    with_cues = _track_record("x", 12)
    without = make_record("x", [])
    a = Dataset([with_cues], make_folds({"x": 0}), features_dir=tmp_path / "a")
    b = Dataset([without], make_folds({}), features_dir=tmp_path / "b")
    write_features(a.features_dir, with_cues, _levels(12))
    write_features(b.features_dir, without, _levels(12))
    np.testing.assert_array_equal(
        fitted.predict_proba(a.load_track("x").input), fitted.predict_proba(b.load_input("x"))
    )


def test_feature_matrices_are_finite_or_missing(train_set) -> None:
    track = train_set[1][0].input
    names, x = bar_features(track)
    assert x.shape == (track.n_bars, len(names)) and len(set(names)) == len(names)
    assert not np.isinf(x).any()
    p1 = np.full((track.n_bars, 4), 0.05, dtype=np.float32)
    names2, x2 = stage2_features(p1, x, names)
    own = [j for j, name in enumerate(names2) if name.startswith("p1_")]
    assert x2.shape == (track.n_bars, len(names2)) and np.all(np.isfinite(x2[:, own]))


def test_stage1_only_and_tiny_training_sets(train_set) -> None:
    model = GbmModel(GbmConfig(max_iter=5, stage2=False, min_samples_leaf=2, neg_rate=1.0))
    model.fit(train_set[1][:1])
    assert model.stage2 is None and model.predict_proba(train_set[1][1].input).shape[1] == 4
    with pytest.raises(ValueError, match="zwei Trainingstracks"):
        GbmModel(FAST).fit([TrackData(train_set[1][0].input, 0, (), train_set[1][0].y_cue, train_set[1][0].y_name, ())])


def test_stage2_input_matches_training_per_model(fitted: GbmModel, train_set) -> None:
    """Default: stage 2 on each stage-1 model's probabilities (what it saw in training), outputs
    averaged; stage2_per_model=False: once on the mean of the stage-1 models."""
    assert fitted.config.stage2_per_model
    track = train_set[1][0].input
    _, x = bar_features(track)
    p1 = [_class_probs(m, x) for m in fitted.stage1]
    assert len(p1) == 2

    def stage2(p: np.ndarray) -> np.ndarray:
        return _class_probs(fitted.stage2, stage2_features(p, x, fitted.feature_names)[1])

    np.testing.assert_allclose(fitted.predict_proba(track), np.mean([stage2(p) for p in p1], axis=0), atol=1e-6)
    on_mean = GbmModel(replace(FAST, stage2_per_model=False), seed=0)
    on_mean.feature_names, on_mean.stage1, on_mean.stage2 = fitted.feature_names, fitted.stage1, fitted.stage2
    np.testing.assert_array_equal(on_mean.predict_proba(track), stage2(np.mean(p1, axis=0)))


def test_fit_and_predict_cap_the_threads(train_set, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []
    real = gbm.threadpool_limits

    def spy(limits: int):
        calls.append(limits)
        return real(limits)

    monkeypatch.setattr(gbm, "threadpool_limits", spy)
    model = GbmModel(replace(FAST, stage2=False))
    model.fit(train_set[1])
    model.predict_proba(train_set[1][0].input)
    assert calls == [gbm.N_THREADS, gbm.N_THREADS]


def test_inner_groups_of_the_production_layout() -> None:
    """All five CV folds (production fit): two groups, every fold whole inside one of them."""
    tracks = [SimpleNamespace(fold=f) for f in (0, 1, 2, 3, 4) * 3]
    groups = _inner_groups(tracks, 2)
    by_fold = {f: {int(g) for t, g in zip(tracks, groups) if t.fold == f} for f in range(5)}
    assert all(len(g) == 1 for g in by_fold.values())
    assert {f for f, g in by_fold.items() if g == {0}} == {0, 2, 4}
    assert {f for f, g in by_fold.items() if g == {1}} == {1, 3}
