"""Tests of autocue.models.endcue on synthetic tracks whose music ends a known number of bars early."""

from pathlib import Path

import numpy as np
import pytest
from test_dataset import bar_ms, make_folds, make_record, write_features

from autocue.dataset import Dataset, TrackData
from autocue.library import TrackRecord
from autocue.models.endcue import EndCueConfig, EndCueModel, candidate_rows

FAST = EndCueConfig(max_iter=40, exist_max_iter=20)
N_TRACKS = 40


def _n_bars(record: TrackRecord) -> int:
    first, last = record.beat_grid().bar_range(record.duration_s)
    return last - first + 1


def _levels(n_bars: int, music_end_row: int) -> np.ndarray:
    """Loud music up to music_end_row, then a quiet tail."""
    levels = np.full(n_bars, -60.0)
    levels[:music_end_row] = -12.0
    levels[8:music_end_row:16] = -20.0  # a breakdown bar every 16 bars
    return levels


def _track(i: int, *, with_cues: bool = True, **kwargs) -> tuple[TrackRecord, int]:
    """A track whose music ends 4..12 bars before the file end; last 32 (and every second track a last 16)."""
    duration_s = 200.0 + 2.0 * (i % 13)
    record = make_record(f"t{i:02d}", duration_s=duration_s, **kwargs)
    n = _n_bars(record)
    end_row = n - 4 - (i % 9)
    first = record.beat_grid().bar_range(duration_s)[0]
    cues = [(bar_ms(10), ""), (bar_ms(first + end_row - 32), "last 32")]
    if i % 2:
        cues.append((bar_ms(first + end_row - 16), "last 16"))
    if with_cues:
        record = make_record(record.id, cues, duration_s=duration_s, **kwargs)
    return record, end_row


@pytest.fixture
def synthetic(tmp_path: Path) -> tuple[Dataset, dict[str, int]]:
    records, fold_of, end_rows = [], {}, {}
    for i in range(N_TRACKS):
        record, end_row = _track(i)
        records.append(record)
        fold_of[record.id] = i % 5
        end_rows[record.id] = end_row
        write_features(tmp_path, record, _levels(_n_bars(record), end_row))
    return Dataset(records, make_folds(fold_of), features_dir=tmp_path), end_rows


@pytest.fixture
def fitted(synthetic: tuple[Dataset, dict[str, int]]) -> tuple[EndCueModel, Dataset, dict[str, int]]:
    ds, end_rows = synthetic
    model = EndCueModel(FAST, seed=0)
    model.fit(list(ds.iter_tracks(ds.train_ids(0))))
    return model, ds, end_rows


def test_predict_proba_shape_and_range(fitted: tuple[EndCueModel, Dataset, dict[str, int]]) -> None:
    model, ds, _ = fitted
    for tid in ds.ids(0):
        track = ds.load_input(tid)
        p = model.predict_proba(track)
        assert p.shape == (track.n_bars, 4) and p.dtype == np.float32
        assert np.all(np.isfinite(p)) and p.min() >= 0.0 and p.sum(axis=1).max() <= 1.0 + 1e-6
        assert not p[:, 0].any()
        assert p[:, 1].sum() <= 1.0 + 1e-6


def test_learns_the_end_of_the_music(fitted: tuple[EndCueModel, Dataset, dict[str, int]]) -> None:
    """Held-out tracks: last 32 is the bar 32 before the music ends, last 16 16 bars after it."""
    model, ds, end_rows = fitted
    for tid in ds.ids(0):
        p = model.predict_proba(ds.load_input(tid))
        anchor = int(np.argmax(p[:, 1]))
        assert anchor == end_rows[tid] - 32
        assert p[anchor, 1] > 0.5
        assert p[anchor + 16, 3] > 0.05  # every second training track has a last 16
        assert not p[:, 2].any()  # no training track has a last 24
        assert np.count_nonzero(p[:, 1]) <= len(candidate_rows(len(p), FAST))


def test_save_load_roundtrip(fitted: tuple[EndCueModel, Dataset, dict[str, int]], tmp_path: Path) -> None:
    model, ds, _ = fitted
    path = tmp_path / "model" / "endcue.joblib"
    model.save(path)
    back = EndCueModel.load(path)
    assert back.config == model.config and back.seed == model.seed
    for tid in ds.ids(0):
        track = ds.load_input(tid)
        np.testing.assert_array_equal(back.predict_proba(track), model.predict_proba(track))


def test_fixed_seed_is_reproducible(synthetic: tuple[Dataset, dict[str, int]]) -> None:
    ds, _ = synthetic
    train = list(ds.iter_tracks(ds.train_ids(1)))
    a, b = EndCueModel(FAST, seed=3), EndCueModel(FAST, seed=3)
    a.fit(train)
    b.fit(train)
    track = ds.load_input(ds.ids(1)[0])
    np.testing.assert_array_equal(a.predict_proba(track), b.predict_proba(track))


def test_predictions_do_not_depend_on_labels(fitted: tuple[EndCueModel, Dataset, dict[str, int]], tmp_path: Path) -> None:
    """The same audio and grid with other cues (or none, as for an un-cued track) give the same output."""
    model, ds, end_rows = fitted
    tid = ds.ids(0)[0]
    i = int(tid[1:])
    record, _ = _track(i, with_cues=False)
    other_dir = tmp_path / "other"
    write_features(other_dir, record, _levels(ds.load_input(tid).n_bars, end_rows[tid]))
    uncued = Dataset([record], make_folds({}), features_dir=other_dir).load_input(tid)
    np.testing.assert_array_equal(model.predict_proba(uncued), model.predict_proba(ds.load_input(tid)))


@pytest.mark.parametrize("duration_s", [1.0, 7.0, 15.0, 70.0])
def test_short_tracks(fitted: tuple[EndCueModel, Dataset, dict[str, int]], tmp_path: Path, duration_s: float) -> None:
    model, _, _ = fitted
    record = make_record("short", [(bar_ms(0), "")], duration_s=duration_s)
    n = _n_bars(record)
    write_features(tmp_path, record, np.full(n, -12.0))
    track = Dataset([record], make_folds({}), features_dir=tmp_path).load_input("short")
    p = model.predict_proba(track)
    assert p.shape == (n, 4) and np.all(np.isfinite(p)) and p.sum(axis=1).max() <= 1.0 + 1e-6


def test_negative_bars_and_multi_marker_grids(fitted: tuple[EndCueModel, Dataset, dict[str, int]], tmp_path: Path) -> None:
    model, _, _ = fitted
    records = [
        make_record("late", [(bar_ms(5, first_marker_s=9.0), "")], first_marker_s=9.0),
        make_record("multi", [(bar_ms(5), "")], markers=([0.5, 16.5, 32.6], [32, 32]), bpm=118.0),
    ]
    for record in records:
        n = _n_bars(record)
        write_features(tmp_path, record, _levels(n, n - 6))
    ds = Dataset(records, make_folds({}), features_dir=tmp_path)
    late = ds.load_input("late")
    assert late.bar_index[0] < 0
    for track in (late, ds.load_input("multi")):
        p = model.predict_proba(track)
        assert p.shape == (track.n_bars, 4) and p.sum(axis=1).max() <= 1.0 + 1e-6
        assert int(np.argmax(p[:, 1])) == track.n_bars - 6 - 32


def test_unfitted_model_refuses_to_predict(synthetic: tuple[Dataset, dict[str, int]]) -> None:
    ds, _ = synthetic
    with pytest.raises(RuntimeError):
        EndCueModel().predict_proba(ds.load_input(ds.ids(0)[0]))


def test_training_tracks_without_last32_are_accepted(synthetic: tuple[Dataset, dict[str, int]]) -> None:
    ds, _ = synthetic
    train: list[TrackData] = list(ds.iter_tracks(ds.train_ids(0)))
    plain = [TrackData(t.input, t.fold, t.cues, t.y_cue, np.zeros_like(t.y_name), t.unreachable) for t in train[:5]]
    model = EndCueModel(FAST)
    model.fit(train + plain)
    assert 0.0 < model.coverage <= 1.0
