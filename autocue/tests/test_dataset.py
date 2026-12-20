"""Tests of autocue.dataset; the synthetic builders here are shared by the other harness tests."""

from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pytest

from autocue.dataset import (
    CLASS_ID,
    Dataset,
    LockedTestError,
    bar_labels,
    features_path,
    read_features,
)
from autocue.folds import TEST_FOLD, FoldAssignment, load_folds
from autocue.grid import Grid
from autocue.library import GridMarkers, TrackRecord, _cue_record, load_index
from autocue.paths import FEATURES_DIR, FOLDS_PATH, INDEX_PATH
from autocue.serato_tags import CueEntry

BPM = 120.0  # 2 s per bar
FIRST_MARKER_S = 0.5
DURATION_S = 240.0  # bars 0..119


def bar_ms(bar: float, bpm: float = BPM, first_marker_s: float = FIRST_MARKER_S) -> float:
    return (first_marker_s + bar * 4 * 60.0 / bpm) * 1000.0


def make_record(
    tid: str,
    cues: Sequence[tuple[float, str]] = (),
    *,
    cluster: str = "techno",
    rel_path: str | None = None,
    bpm: float = BPM,
    first_marker_s: float = FIRST_MARKER_S,
    duration_s: float = DURATION_S,
    markers: tuple[list[float], list[int]] | None = None,
) -> TrackRecord:
    """A usable synthetic index record; cues are (position ms, name), fields as the library scan sets them.

    markers=(positions_s, beats_to_next) gives a multi-marker grid whose terminal tempo is bpm.
    """
    positions, beats = markers or ([first_marker_s], [])
    grid = Grid(tuple(positions), tuple(beats), bpm)
    cue_records = [
        _cue_record(CueEntry(slot, round(pos), b"\xcc\x00\x00", name), grid) for slot, (pos, name) in enumerate(cues)
    ]
    return TrackRecord(
        id=tid,
        path=f"/lib/{rel_path or tid}.mp3",
        rel_path=rel_path or f"Techno/Artist {tid} - Title {tid}.mp3",
        genre_folder=(rel_path or "Techno/").split("/")[0],
        genre_cluster=cluster,
        tcon=None,
        bpm_tag=bpm,
        duration_s=duration_s,
        size=0,
        mtime=0.0,
        grid=GridMarkers(list(positions), list(beats), bpm),
        has_markers2=True,
        has_markers_v1=True,
        has_grid=True,
        usable=bool(cue_records),
        cues=cue_records,
    )


def make_folds(fold_of: dict[str, int]) -> FoldAssignment:
    return FoldAssignment(folds=dict(fold_of), groups={tid: f"group-{tid}" for tid in fold_of})


def write_features(
    features_dir: Path, record: TrackRecord, levels_db: Sequence[float] | None = None, *, bar_time_shift_s: float = 0.0
) -> Path:
    """A feature cache file following contract (5); levels_db sets a flat mel level per bar."""
    grid = record.beat_grid()
    first, last = grid.bar_range(record.duration_s)
    bar_index = np.arange(first, last + 1, dtype=np.int32)
    n = len(bar_index)
    levels = np.full(n, -30.0) if levels_db is None else np.asarray(levels_db, dtype=np.float64)
    mel_mean = np.broadcast_to(levels[:, None, None], (n, 16, 32)).astype(np.float16)
    flux = np.broadcast_to(np.clip(levels + 60.0, 0, None)[:, None, None] / 10.0, (n, 16, 3)).astype(np.float16)
    path = features_path(record.id, features_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez(
        path,
        mel_mean=mel_mean,
        mel_max=(mel_mean + 3).astype(np.float16),
        flux=flux,
        bar_index=bar_index,
        bar_time=(grid.bar_time(bar_index) + bar_time_shift_s).astype(np.float32),
        lag_s=np.float32(0.0),
        duration_s=np.float32(record.duration_s),
        sr=np.int32(22050),
        feature_version=np.int32(1),
    )
    return path


@pytest.fixture
def small_dataset(tmp_path: Path) -> Dataset:
    records = [
        make_record("a", [(bar_ms(16), ""), (bar_ms(32), ""), (bar_ms(80), "last 32")]),
        make_record("b", [(bar_ms(8), ""), (bar_ms(40) + 500, "")]),
        make_record("c", [(bar_ms(24), "last 16")]),
        make_record("t", [(bar_ms(16), "")]),
    ]
    folds = make_folds({"a": 0, "b": 1, "c": 2, "t": TEST_FOLD})
    for record in records:
        write_features(tmp_path, record)
    return Dataset(records, folds, features_dir=tmp_path)


def test_bar_labels_mark_on_bar_cues_and_list_the_rest() -> None:
    record = make_record(
        "x",
        [(bar_ms(16), ""), (bar_ms(32) + 20, "last 32"), (bar_ms(40) + 500, ""), (bar_ms(130), ""), (bar_ms(16), "last 16")],
    )
    y_cue, y_name, unreachable = bar_labels(record.cues, np.arange(0, 120))
    assert np.flatnonzero(y_cue).tolist() == [16, 32]
    assert y_name[32] == CLASS_ID["last32"]
    assert y_name[16] == CLASS_ID["last16"]  # a named cue wins over an unnamed one on the same bar
    reasons = {(u.cue.slot, u.reason) for u in unreachable}
    assert reasons == {(0, "duplicate_bar"), (2, "off_bar"), (3, "outside")}


def test_two_cues_on_one_bar_give_one_label_and_one_duplicate() -> None:
    record = make_record("x", [(bar_ms(16), ""), (bar_ms(40), ""), (bar_ms(40), "")])  # like Nelson - Stay
    y_cue, _, unreachable = bar_labels(record.cues, np.arange(0, 120))
    assert np.flatnonzero(y_cue).tolist() == [16, 40]
    assert [(u.cue.slot, u.reason) for u in unreachable] == [(2, "duplicate_bar")]


def test_bar_labels_respect_negative_first_bar() -> None:
    record = make_record("x", [(bar_ms(-2), ""), (bar_ms(3), "")])
    y_cue, _, unreachable = bar_labels(record.cues, np.arange(-4, 10))
    assert np.flatnonzero(y_cue).tolist() == [2, 7]
    assert not unreachable


def test_read_features_roundtrip_and_shape_check(tmp_path: Path) -> None:
    record = make_record("x", [(bar_ms(16), "")])
    path = write_features(tmp_path, record)
    feats = read_features(path)
    assert feats.n_bars == 120 and feats.mel_mean.shape == (120, 16, 32) and feats.sr == 22050
    with np.load(path) as npz:
        arrays = dict(npz)
    arrays["flux"] = arrays["flux"][:, :, :2]
    np.savez(path, **arrays)
    with pytest.raises(ValueError, match="flux"):
        read_features(path)


def test_load_track_combines_features_and_labels(small_dataset: Dataset) -> None:
    track = small_dataset.load_track("a")
    assert track.fold == 0 and track.input.features is not None
    assert track.cue_bars.tolist() == [16, 32, 80]
    assert track.y_name[track.input.bar_index == 80][0] == CLASS_ID["last32"]
    b = small_dataset.load_track("b")
    assert [u.reason for u in b.unreachable] == ["off_bar"] and b.cue_bars.tolist() == [8]


def test_locked_test_guard(small_dataset: Dataset) -> None:
    with pytest.raises(LockedTestError):
        small_dataset.ids(TEST_FOLD)
    with pytest.raises(LockedTestError):
        small_dataset.load_track("t")
    with pytest.raises(LockedTestError):
        small_dataset.load_input("t", features=False)
    with pytest.raises(LockedTestError):
        list(small_dataset.iter_tracks(["a", "t"]))
    assert small_dataset.ids(TEST_FOLD, final=True) == ["t"]
    assert small_dataset.load_track("t", final=True).fold == TEST_FOLD


def test_locked_test_records_and_features_need_final(small_dataset: Dataset) -> None:
    assert set(small_dataset.records) == {"a", "b", "c"}
    for access in (small_dataset.record, small_dataset.load_features, small_dataset.bar_range):
        with pytest.raises(LockedTestError):
            access("t")
    assert small_dataset.record("t", final=True).cues[0].bar == 16
    assert small_dataset.load_features("t", final=True).n_bars == 120


def test_bars_without_features_follow_the_cached_duration(tmp_path: Path) -> None:
    """The decoded duration in the cache wins over the index's mutagen estimate in both paths."""
    record = make_record("x", [(bar_ms(16), "")])  # index: 240 s, bars 0..119
    write_features(tmp_path, make_record("x", [(bar_ms(16), "")], duration_s=241.6))  # decoded: bars 0..120
    dataset = Dataset([record], make_folds({"x": 0}), features_dir=tmp_path)
    without, with_features = dataset.load_input("x", features=False), dataset.load_input("x")
    assert without.bar_index.tolist() == with_features.bar_index.tolist() == list(range(121))
    assert without.duration_s == pytest.approx(241.6) and dataset.bar_range("x") == (0, 120)
    features_path("x", tmp_path).unlink()
    assert dataset.load_input("x", features=False).bar_index[-1] == 119


def test_unlabelled_tracks_can_be_predicted(tmp_path: Path) -> None:
    """A track with a grid but no cue has no fold; it is still a valid prediction input."""
    record = make_record("u", [])
    write_features(tmp_path, record)
    dataset = Dataset([record], make_folds({}), features_dir=tmp_path)
    assert not dataset.has_fold("u") and dataset.load_input("u").n_bars == 120


def test_split_helpers_never_return_test_tracks(small_dataset: Dataset) -> None:
    assert small_dataset.cv_ids() == ["a", "b", "c"]
    assert small_dataset.train_ids(heldout=1) == ["a", "c"]
    with pytest.raises(ValueError):
        small_dataset.train_ids(heldout=TEST_FOLD)


def test_iter_tracks_skips_missing_features(small_dataset: Dataset) -> None:
    features_path("c", small_dataset.features_dir).unlink()
    assert [t.track_id for t in small_dataset.iter_tracks(small_dataset.cv_ids())] == ["a", "b"]
    assert [t.track_id for t in small_dataset.iter_tracks(small_dataset.cv_ids(), features=False)] == ["a", "b", "c"]


def test_input_without_features_uses_grid_bars(small_dataset: Dataset) -> None:
    track = small_dataset.load_input("a", features=False)
    assert track.features is None
    assert track.bar_index[0] == 0 and track.bar_index[-1] == 119
    assert track.pos_ms(16) == round(bar_ms(16))


def test_bar_time_drift_is_rejected(tmp_path: Path) -> None:
    record = make_record("x", [(bar_ms(16), "")])
    write_features(tmp_path, record, bar_time_shift_s=0.01)
    dataset = Dataset([record], make_folds({"x": 0}), features_dir=tmp_path)
    with pytest.raises(ValueError, match="differs from the grid"):
        dataset.load_input("x")


def test_unassigned_and_stale_tracks_are_reported(tmp_path: Path) -> None:
    records = [make_record("a", [(bar_ms(16), "")]), make_record("new", [(bar_ms(16), "")])]
    dataset = Dataset(records, make_folds({"a": 0, "gone": 1}), features_dir=tmp_path)
    assert dataset.unassigned_ids == ["new"] and dataset.stale_ids == ["gone"]
    with pytest.raises(KeyError):
        dataset.load_track("new")


@pytest.mark.library
def test_real_cache_files_match_the_index() -> None:
    """Every cached feature file present now agrees with the index grid and yields its on_bar labels."""
    if not FOLDS_PATH.exists() or not INDEX_PATH.exists():
        pytest.skip("index or folds.json missing")
    cached = sorted(FEATURES_DIR.glob("*.npz"))[:200] if FEATURES_DIR.is_dir() else []
    if not cached:
        pytest.skip("feature cache is empty")
    dataset = Dataset(load_index(), load_folds())
    checked = 0
    for path in cached:
        tid = path.stem
        if not dataset.has_fold(tid) or dataset.fold_of(tid) == TEST_FOLD:
            continue  # un-cued tracks have features but no fold
        track = dataset.load_track(tid)
        first, last = int(track.input.bar_index[0]), int(track.input.bar_index[-1])
        expected = sorted({c.bar for c in track.cues if c.on_bar and abs(c.delta_ms) <= 60 and first <= c.bar <= last})
        assert track.cue_bars.tolist() == expected
        assert (first, last) == dataset.bar_range(tid) == tuple(dataset.load_input(tid, features=False).bar_index[[0, -1]])
        checked += 1
    assert checked > 0
