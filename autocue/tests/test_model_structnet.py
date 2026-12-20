"""Tests of autocue.models.structnet on small synthetic tracks (builders from test_dataset)."""

from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
import torch
from test_dataset import bar_ms, make_folds, make_record, write_features

import autocue.models.structnet as structnet
from autocue.dataset import Dataset, TrackInput
from autocue.models.structnet import DEFAULT_CONFIG, StructNetModel, prepare

TINY = replace(DEFAULT_CONFIG, d_model=16, n_heads=2, n_layers=1, n_seeds=2, max_epochs=60, patience=60, lr=1e-2, dropout=0.0, feat_dropout=0.0, input_noise=0.0)


def _levels(n_bars: int, drop_bar: int) -> list[float]:
    """Quiet until drop_bar, loud afterwards: the drop is the obvious cue."""
    return [-50.0 if b < drop_bar else -20.0 for b in range(n_bars)]


@pytest.fixture
def drop_dataset(tmp_path: Path) -> Dataset:
    """20 CV tracks with an unnamed cue on a loud drop whose bar varies, 2 un-cued tracks without a fold."""
    records, fold_of, levels = [], {}, {}
    for i in range(20):
        tid = f"t{i:02d}"
        drop = 16 + 8 * (i % 6)
        records.append(make_record(tid, [(bar_ms(drop), "")]))
        fold_of[tid] = i % 5
        levels[tid] = _levels(120, drop)
    records.append(make_record("new", [], duration_s=240.0))
    levels["new"] = _levels(120, 40)
    records.append(make_record("short", [], duration_s=7.0, first_marker_s=3.0))
    features_dir = tmp_path / "features"
    for record in records:
        write_features(features_dir, record, levels.get(record.id))
    return Dataset(records, make_folds(fold_of), features_dir=features_dir)


@pytest.fixture
def fitted(drop_dataset: Dataset) -> StructNetModel:
    model = StructNetModel(TINY, seed=0)
    model.fit(list(drop_dataset.iter_tracks(drop_dataset.cv_ids())))
    return model


def test_predict_proba_has_contract_shape_and_range(fitted: StructNetModel, drop_dataset: Dataset) -> None:
    for tid in ("t03", "new"):
        track = drop_dataset.load_input(tid)
        p = fitted.predict_proba(track)
        assert p.shape == (track.n_bars, 4)
        assert p.dtype == np.float32
        assert np.all(np.isfinite(p)) and p.min() >= 0.0
        assert p.sum(axis=1).max() <= 1.0 + 1e-5


def test_fit_learns_the_drop(fitted: StructNetModel, drop_dataset: Dataset) -> None:
    track = drop_dataset.load_input("new")
    p = fitted.predict_proba(track)
    drop_row = int(np.flatnonzero(track.bar_index == 40)[0])
    assert int(np.argmax(p[:, 0])) == drop_row


def test_save_load_gives_the_same_probabilities(fitted: StructNetModel, drop_dataset: Dataset, tmp_path: Path) -> None:
    path = tmp_path / "model" / "structnet.pt"
    fitted.save(path)
    loaded = StructNetModel.load(path)
    assert loaded.config == fitted.config
    track = drop_dataset.load_input("t07")
    np.testing.assert_allclose(loaded.predict_proba(track), fitted.predict_proba(track), atol=1e-5)


def test_short_track_and_negative_first_bar(fitted: StructNetModel, drop_dataset: Dataset) -> None:
    track = drop_dataset.load_input("short")
    assert track.bar_index[0] < 0 and track.n_bars <= 3
    p = fitted.predict_proba(track)
    assert p.shape == (track.n_bars, 4) and np.all(np.isfinite(p))


def test_single_bar_track(fitted: StructNetModel, drop_dataset: Dataset) -> None:
    full = drop_dataset.load_input("new")
    feats = full.features
    one = replace(feats, **{k: getattr(feats, k)[:1] for k in ("mel_mean", "mel_max", "flux", "bar_index", "bar_time")})
    track = TrackInput("one-bar", "hardcore", full.grid, 2.0, full.bar_index[:1], full.bar_time[:1], one)
    p = fitted.predict_proba(track)
    assert p.shape == (1, 4) and np.all(np.isfinite(p))


def test_multi_marker_grid_track(fitted: StructNetModel, tmp_path: Path) -> None:
    record = make_record("mm", [], markers=([0.5, 64.5], [128]), bpm=128.0, duration_s=200.0)
    write_features(tmp_path, record)
    track = Dataset([record], make_folds({}), features_dir=tmp_path).load_input("mm")
    p = fitted.predict_proba(track)
    assert p.shape == (track.n_bars, 4) and np.all(np.isfinite(p))


def test_prediction_does_not_depend_on_labels(fitted: StructNetModel, drop_dataset: Dataset) -> None:
    track = drop_dataset.load_track("t05")
    relabelled = replace(track, y_cue=np.zeros_like(track.y_cue), y_name=np.zeros_like(track.y_name))
    np.testing.assert_array_equal(fitted.predict_proba(track.input), fitted.predict_proba(relabelled.input))
    np.testing.assert_array_equal(prepare(track.input).x, prepare(drop_dataset.load_input("t05")).x)


def test_fit_is_reproducible_for_a_fixed_seed(drop_dataset: Dataset) -> None:
    train = list(drop_dataset.iter_tracks(drop_dataset.cv_ids()))
    config = replace(TINY, max_epochs=3, n_seeds=1)
    a, b = StructNetModel(config, seed=1), StructNetModel(config, seed=1)
    a.fit(train)
    b.fit(train)
    track = drop_dataset.load_input("t02")
    np.testing.assert_allclose(a.predict_proba(track), b.predict_proba(track), atol=1e-4)


def test_predict_without_fit_or_features_raises(drop_dataset: Dataset) -> None:
    with pytest.raises(RuntimeError):
        StructNetModel(TINY).predict_proba(drop_dataset.load_input("t01"))
    with pytest.raises(ValueError):
        prepare(drop_dataset.load_input("t01", features=False))


def test_prepare_cache_sees_genre_and_grid(drop_dataset: Dataset) -> None:
    """Same track id with another genre or a grid shifted by whole bars: no stale cached inputs."""
    track = drop_dataset.load_input("t03")
    base = prepare(track, keep=True)
    other_genre = replace(track, genre_cluster="house" if track.genre_cluster != "house" else "techno")
    shifted = replace(track, bar_index=track.bar_index + 4)
    for changed in (other_genre, shifted):
        assert not np.array_equal(prepare(changed).x, base.x)
        np.testing.assert_array_equal(prepare(changed).x, structnet._prepare(changed).x)
    assert prepare(track) is base


def test_prediction_does_not_grow_the_cache(fitted: StructNetModel, drop_dataset: Dataset) -> None:
    size = len(structnet._PREP_CACHE)
    fitted.predict_proba(drop_dataset.load_input("new"))
    assert len(structnet._PREP_CACHE) == size


@pytest.mark.skipif(not torch.cuda.is_available(), reason="braucht CUDA zum Trainieren")
def test_cuda_trained_model_loads_without_cuda(
    fitted: StructNetModel, drop_dataset: Dataset, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A model trained on the GPU is usable on a machine without CUDA (map_location cpu)."""
    assert fitted.device.type == "cuda"
    track = drop_dataset.load_input("new")
    fitted.save(tmp_path / "model.pt")
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    loaded = StructNetModel.load(tmp_path / "model.pt")
    assert loaded.device.type == "cpu"
    np.testing.assert_allclose(loaded.predict_proba(track), fitted.predict_proba(track), atol=1e-3)
