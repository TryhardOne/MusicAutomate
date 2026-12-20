"""Tests of autocue.models.crnn on synthetic tracks (builders from test_dataset)."""

from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
import torch
from test_dataset import bar_ms, make_folds, make_record, write_features

from autocue.dataset import Dataset
from autocue.models.crnn import CrnnConfig, CrnnModel, _FoldModel, model_path, parse_overrides, track_arrays

TINY = CrnnConfig(
    channels=(8,), bar_dim=16, model_dim=32, hidden=16, layers=1, dropout=0.0, augment=False,
    epochs=3, lr=1e-2, batch_bars=4096, members=2,
)


def _jump_levels(jump: int, n: int = 120) -> np.ndarray:
    return np.where(np.arange(n) < jump, -40.0, -10.0)


@pytest.fixture
def jump_dataset(tmp_path: Path) -> Dataset:
    """25 CV tracks whose only cue is the bar where the music gets loud (bar 20 + 4i)."""
    records, fold_of = [], {}
    features_dir = tmp_path / "features"
    for i in range(25):
        tid = f"j{i:02d}"
        jump = 20 + 4 * (i % 12)
        record = make_record(tid, [(bar_ms(jump), "")])
        write_features(features_dir, record, _jump_levels(jump))
        records.append(record)
        fold_of[tid] = i % 5
    return Dataset(records, make_folds(fold_of), features_dir=features_dir)


@pytest.fixture
def tiny_model(jump_dataset: Dataset) -> CrnnModel:
    model = CrnnModel(TINY, seed=1)
    model.fit(list(jump_dataset.iter_tracks(jump_dataset.train_ids(4))))
    return model


def test_predict_proba_shape_and_range(tiny_model: CrnnModel, jump_dataset: Dataset) -> None:
    track = jump_dataset.load_input(jump_dataset.ids(4)[0])
    p = tiny_model.predict_proba(track)
    assert p.shape == (track.n_bars, 4) and p.dtype == np.float32
    assert np.all(np.isfinite(p)) and p.min() >= 0.0 and p.sum(axis=1).max() <= 1.0 + 1e-5
    # each member early-stops on its own inner fold of the training tracks (folds 0..3 here)
    assert [h["val_fold"] for h in tiny_model.history] == [0, 1] and len(tiny_model.nets) == 2


def test_save_load_gives_the_same_probabilities(tiny_model: CrnnModel, jump_dataset: Dataset, tmp_path: Path) -> None:
    track = jump_dataset.load_input(jump_dataset.ids(4)[0])
    path = tmp_path / "model.pt"
    tiny_model.save(path)
    loaded = CrnnModel.load(path)
    assert loaded.config == TINY and loaded.seed == 1
    np.testing.assert_allclose(loaded.predict_proba(track), tiny_model.predict_proba(track), atol=1e-5)


def test_fit_learns_the_loud_bar(jump_dataset: Dataset, tmp_path: Path) -> None:
    model = CrnnModel(replace(TINY, epochs=30, batch_bars=256, cue_weight=10.0, members=1), seed=0)
    model.fit(list(jump_dataset.iter_tracks(jump_dataset.train_ids(4))))
    record = make_record("new", [])
    write_features(tmp_path / "new", record, _jump_levels(44))
    track = Dataset([record], make_folds({}), features_dir=tmp_path / "new").load_input("new")
    p = model.predict_proba(track)
    assert int(np.argmax(p[:, 0])) == 44
    assert p[44, 0] > 0.5 > np.delete(p[:, 0], 44).max()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"duration_s": 3.0},  # two bars
        {"duration_s": 1.0},  # one bar
        {"first_marker_s": 9.0},  # starts at bar -2
        {"markers": ([0.5, 100.5], [200]), "bpm": 140.0},  # multi-marker grid
    ],
)
def test_unusual_tracks_can_be_predicted(tiny_model: CrnnModel, tmp_path: Path, kwargs: dict) -> None:
    record = make_record("odd", [], **kwargs)
    write_features(tmp_path, record)
    track = Dataset([record], make_folds({}), features_dir=tmp_path).load_input("odd")
    p = tiny_model.predict_proba(track)
    assert p.shape == (track.n_bars, 4) and np.all(np.isfinite(p)) and p.sum(axis=1).max() <= 1.0 + 1e-5


def test_negative_bars_get_valid_position_features(tmp_path: Path) -> None:
    record = make_record("neg", [], first_marker_s=9.0)
    write_features(tmp_path, record)
    track = Dataset([record], make_folds({}), features_dir=tmp_path).load_input("neg")
    arrays = track_arrays(track)
    assert track.bar_index[0] < 0
    assert arrays.mods.min() >= 0 and arrays.mods[:, 3].max() < 32
    assert np.all(np.isfinite(arrays.position)) and np.all(np.isfinite(arrays.pictures.astype(np.float32)))


def test_predictions_do_not_depend_on_labels(tiny_model: CrnnModel, tmp_path: Path) -> None:
    probs = []
    for cues in ([(bar_ms(16), "")], [(bar_ms(40), "last 32"), (bar_ms(48), "last 24")]):
        record = make_record("x", cues)
        write_features(tmp_path / str(len(cues)), record, _jump_levels(30))
        dataset = Dataset([record], make_folds({"x": 0}), features_dir=tmp_path / str(len(cues)))
        probs.append(tiny_model.predict_proba(dataset.load_input("x")))
        np.testing.assert_array_equal(probs[-1], tiny_model.predict_proba(dataset.load_track("x").input))
    np.testing.assert_array_equal(probs[0], probs[1])


def test_untrained_model_refuses_to_predict(jump_dataset: Dataset) -> None:
    with pytest.raises(RuntimeError, match="nicht trainiert"):
        CrnnModel(TINY).predict_proba(jump_dataset.load_input("j00"))


def test_parse_overrides() -> None:
    config = parse_overrides(["hidden=96", "channels=16,32", "use_gru=false", "dropout=0.1"])
    assert config.hidden == 96 and config.channels == (16, 32) and not config.use_gru and config.dropout == 0.1
    with pytest.raises(ValueError, match="unbekannte Einstellung"):
        parse_overrides(["nope=1"])


def test_cli_fold_model_saves_after_fit(jump_dataset: Dataset, tmp_path: Path) -> None:
    path = model_path("exp", 4, tmp_path)
    wrapped = _FoldModel(CrnnModel(replace(TINY, members=1)), path)
    wrapped.fit(list(jump_dataset.iter_tracks(jump_dataset.train_ids(4))))
    track = jump_dataset.load_input("j04")
    assert path == tmp_path / "exp" / "models" / "fold4.pt"
    np.testing.assert_allclose(CrnnModel.load(path).predict_proba(track), wrapped.predict_proba(track), atol=1e-5)


def test_single_training_fold_keeps_the_last_epoch(jump_dataset: Dataset) -> None:
    model = CrnnModel(replace(TINY, members=1))
    model.fit(list(jump_dataset.iter_fold(0)))
    assert model.history[0]["best_epoch"] == TINY.epochs and np.isnan(model.history[0]["val_loss"])


@pytest.mark.skipif(not torch.cuda.is_available(), reason="braucht CUDA zum Trainieren")
def test_cuda_trained_model_loads_without_cuda(
    tiny_model: CrnnModel, jump_dataset: Dataset, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A model trained on the GPU is usable on a machine without CUDA (map_location cpu)."""
    assert tiny_model.device.type == "cuda"
    track = jump_dataset.load_input(jump_dataset.ids(4)[0])
    tiny_model.save(tmp_path / "model.pt")
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    loaded = CrnnModel.load(tmp_path / "model.pt")
    assert loaded.device.type == "cpu"
    np.testing.assert_allclose(loaded.predict_proba(track), tiny_model.predict_proba(track), atol=1e-3)
