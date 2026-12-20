"""Tests of autocue.decode: the decoding rules, tuning and the cross-fitted CV run."""

import json
from pathlib import Path

import numpy as np
import pytest
from test_dataset import bar_ms, make_folds, make_record, write_features

from autocue.dataset import Dataset, LockedTestError
from autocue.decode import (
    LAST16,
    LAST24,
    LAST32,
    PARAMS_FILE,
    UNNAMED,
    DecodeParams,
    Sample,
    decode_cues,
    decode_cv,
    decode_rows,
    decode_test,
    load_final_params,
    micro_f1,
    tune,
)
from autocue.evaluate import read_oof
from autocue.folds import TEST_FOLD
from autocue.probs import bar_index_of, probs_path, write_probs

N_BARS = 120


def _probs(entries: dict[tuple[int, int], float], n: int = N_BARS) -> np.ndarray:
    p = np.zeros((n, 4), dtype=np.float32)
    for (row, cls), value in entries.items():
        p[row, cls] = value
    return p


def test_anchor_places_last24_and_last16_relative_to_last32() -> None:
    p = _probs({(80, LAST32): 0.9, (88, LAST24): 0.8, (96, LAST16): 0.7, (40, LAST24): 0.95})
    assert decode_rows(p, DecodeParams(joint=0.0)) == [(80, LAST32), (88, LAST24), (96, LAST16)]


def test_named_thresholds() -> None:
    p = _probs({(80, LAST32): 0.9, (88, LAST24): 0.35, (96, LAST16): 0.45})
    assert decode_rows(p, DecodeParams(t_last24=0.4, t_last16=0.4)) == [(80, LAST32), (96, LAST16)]
    assert decode_rows(p, DecodeParams(t_last32=0.95)) == [(96, LAST16)]  # no anchor: free placement


def test_joint_evidence_moves_the_anchor() -> None:
    p = _probs({(72, LAST32): 0.45, (80, LAST32): 0.40, (88, LAST24): 0.6, (96, LAST16): 0.6})
    assert decode_rows(p, DecodeParams(joint=0.0))[0] == (72, LAST32)
    assert decode_rows(p, DecodeParams(joint=0.5)) == [(80, LAST32), (88, LAST24), (96, LAST16)]


def test_anchor_near_the_end_ignores_rows_beyond_the_track() -> None:
    p = _probs({(110, LAST32): 0.9})
    assert decode_rows(p) == [(110, LAST32)]


def test_unnamed_cues_respect_threshold_gap_and_named_cues() -> None:
    p = _probs({(16, UNNAMED): 0.9, (18, UNNAMED): 0.8, (32, UNNAMED): 0.5, (48, UNNAMED): 0.2,
                (80, LAST32): 0.9, (82, UNNAMED): 0.7})
    params = DecodeParams(t_cue=0.3, min_gap=4)
    assert decode_rows(p, params) == [(16, UNNAMED), (32, UNNAMED), (80, LAST32)]
    assert decode_rows(p, DecodeParams(t_cue=0.3, min_gap=1)) == [
        (16, UNNAMED), (18, UNNAMED), (32, UNNAMED), (80, LAST32), (82, UNNAMED)
    ]
    assert (48, UNNAMED) in decode_rows(p, DecodeParams(t_cue=0.2, min_gap=4))


def test_max_cues_keeps_named_cues_and_the_best_unnamed() -> None:
    entries = {(row, UNNAMED): 0.5 + row / 1000 for row in range(0, 80, 8)}
    entries[(100, LAST32)] = 0.9
    rows = decode_rows(_probs(entries), DecodeParams(max_cues=4))
    assert rows == [(56, UNNAMED), (64, UNNAMED), (72, UNNAMED), (100, LAST32)]


def test_empty_and_all_zero_tracks() -> None:
    assert decode_rows(np.zeros((0, 4), dtype=np.float32)) == []
    assert decode_rows(np.zeros((50, 4), dtype=np.float32)) == []


def test_decode_cues_sit_on_bar_lines_with_names() -> None:
    record = make_record("x", [(bar_ms(16), "")])
    bar_index = np.arange(-2, 118)
    p = _probs({(18, UNNAMED): 0.9, (82, LAST32): 0.8, (90, LAST24): 0.7})
    cues = decode_cues(record.beat_grid(), bar_index, p)
    assert [(c.bar, c.name) for c in cues] == [(16, ""), (80, "last 32"), (88, "last 24")]
    assert [c.pos_ms for c in cues] == [round(bar_ms(16)), round(bar_ms(80)), round(bar_ms(88))]
    assert cues[1].score == pytest.approx(0.8)


def test_tune_finds_the_threshold_between_noise_and_cues() -> None:
    rng = np.random.default_rng(0)
    samples = []
    for _ in range(40):
        p = np.zeros((N_BARS, 4), dtype=np.float32)
        p[:, UNNAMED] = rng.uniform(0.0, 0.22, N_BARS)  # noise below every true cue
        true_rows = {16, 48, 80}
        p[16, UNNAMED], p[48, UNNAMED] = 0.27, 0.5
        p[80, LAST32] = 0.22
        samples.append(Sample(p, frozenset(true_rows), 3))
    start = DecodeParams()
    assert micro_f1(samples, start) < 1.0
    tuned = tune(samples, start)
    assert micro_f1(samples, tuned) == 1.0
    assert tuned.t_cue == 0.25 and tuned.t_last32 <= 0.2


def test_micro_f1_counts_unreachable_cues_as_misses() -> None:
    p = _probs({(16, UNNAMED): 0.9})
    assert micro_f1([Sample(p, frozenset({16}), 1)], DecodeParams()) == 1.0
    assert micro_f1([Sample(p, frozenset({16}), 2)], DecodeParams()) == pytest.approx(2 / 3)
    assert micro_f1([], DecodeParams()) == 0.0


@pytest.fixture
def cv_dataset(tmp_path: Path) -> Dataset:
    """25 CV tracks (5 per fold) and 3 locked-test tracks: two unnamed cues, last 32 and last 24."""
    records, fold_of = [], {}
    for i in range(28):
        tid = f"t{i:02d}"
        end = 70 + i
        cues = [(bar_ms(8 + (i % 3) * 8), ""), (bar_ms(40), ""), (bar_ms(end), "last 32"), (bar_ms(end + 8), "last 24")]
        records.append(make_record(tid, cues))
        fold_of[tid] = TEST_FOLD if i >= 25 else i % 5
    features_dir = tmp_path / "features"
    for record in records:
        write_features(features_dir, record)
    return Dataset(records, make_folds(fold_of), features_dir=features_dir)


def _oracle_probs(dataset: Dataset, tid: str, level: float = 0.9, noise: float = 0.0) -> np.ndarray:
    final = dataset.fold_of(tid) == TEST_FOLD
    bar_index = bar_index_of(tid, dataset, final=final)
    p = np.full((len(bar_index), 4), 0.0, dtype=np.float32)
    p[:, UNNAMED] = noise
    for cue in dataset.record(tid, final=final).cues:
        row = cue.bar - int(bar_index[0])
        p[row] = 0.0
        p[row, ("none", "last32", "last24", "last16").index(cue.cls)] = level
    return p


def _write_cv_probs(dataset: Dataset, out_dir: Path, name: str = "oracle", **kwargs: float) -> None:
    for fold in range(5):
        write_probs(probs_path(name, fold, out_dir), {tid: _oracle_probs(dataset, tid, **kwargs) for tid in dataset.ids(fold)})


def test_decode_cv_end_to_end(cv_dataset: Dataset, tmp_path: Path) -> None:
    out = tmp_path / "experiments"
    _write_cv_probs(cv_dataset, out, level=0.65, noise=0.32)
    report = decode_cv("oracle", cv_dataset, out_dir=out, report_dir=tmp_path / "reports", log=lambda _: None)
    assert report["exact"]["f1"] == 1.0 and report["name_accuracy"]["accuracy"] == 1.0
    assert report["coverage"]["share"] == 1.0
    rows = read_oof(out / "oracle" / "oof.jsonl")
    assert len(rows) == 25 and all(len(r.cues) == 4 for r in rows)
    stored = json.loads((out / "oracle" / PARAMS_FILE).read_text(encoding="utf-8"))
    assert set(stored["folds"]) == {"0", "1", "2", "3", "4"}
    assert load_final_params("oracle", out).t_cue >= 0.35  # the default 0.30 would pick the noise
    assert (tmp_path / "reports" / "oracle_cv.txt").exists()


def test_decode_cv_is_cross_fitted(cv_dataset: Dataset, tmp_path: Path) -> None:
    """Parameters for fold 0 must not change when only the labels of fold 0 change."""
    out = tmp_path / "experiments"
    _write_cv_probs(cv_dataset, out, level=0.65, noise=0.32)
    decode_cv("oracle", cv_dataset, out_dir=out, report_dir=None, log=lambda _: None)
    before = json.loads((out / "oracle" / PARAMS_FILE).read_text(encoding="utf-8"))

    def relabel(folds: set[int]) -> dict:
        """Tuned parameters after moving the cues of the given folds onto the noise bars 0, 4, .. 28."""
        ids = cv_dataset.cv_ids() + cv_dataset.ids(TEST_FOLD, final=True)
        records = [
            make_record(tid, [(bar_ms(4 * k), "") for k in range(8)])
            if cv_dataset.fold_of(tid) in folds
            else cv_dataset.record(tid, final=True)
            for tid in ids
        ]
        relabelled = Dataset(records, cv_dataset.folds, features_dir=cv_dataset.features_dir)
        decode_cv("oracle", relabelled, out_dir=out, report_dir=None, log=lambda _: None)
        return json.loads((out / "oracle" / PARAMS_FILE).read_text(encoding="utf-8"))

    assert relabel({0})["folds"]["0"] == before["folds"]["0"]
    # Control: the same change in the other folds does move the parameters used for fold 0.
    assert relabel({1, 2, 3, 4})["folds"]["0"] != before["folds"]["0"]


def test_decode_cv_rejects_locked_test_tracks(cv_dataset: Dataset, tmp_path: Path) -> None:
    out = tmp_path / "experiments"
    _write_cv_probs(cv_dataset, out)
    test_id = cv_dataset.ids(TEST_FOLD, final=True)[0]
    probs = {tid: _oracle_probs(cv_dataset, tid) for tid in cv_dataset.ids(0)}
    probs[test_id] = _oracle_probs(cv_dataset, test_id)
    write_probs(probs_path("oracle", 0, out), probs)
    with pytest.raises(ValueError, match="belongs to fold"):
        decode_cv("oracle", cv_dataset, out_dir=out, report_dir=None, log=lambda _: None)


def test_decode_test_needs_final_and_uses_stored_params(cv_dataset: Dataset, tmp_path: Path) -> None:
    out = tmp_path / "experiments"
    _write_cv_probs(cv_dataset, out)
    decode_cv("oracle", cv_dataset, out_dir=out, report_dir=None, log=lambda _: None)
    test_ids = cv_dataset.ids(TEST_FOLD, final=True)
    write_probs(probs_path("oracle", TEST_FOLD, out), {tid: _oracle_probs(cv_dataset, tid) for tid in test_ids})
    with pytest.raises(LockedTestError):
        decode_test("oracle", cv_dataset, out_dir=out)
    path = decode_test("oracle", cv_dataset, final=True, out_dir=out)
    rows = read_oof(path)
    assert {r.track_id for r in rows} == set(test_ids) and all(r.fold == TEST_FOLD for r in rows)
    for row in rows:
        assert [c.bar for c in row.cues] == sorted(c.bar for c in cv_dataset.record(row.track_id, final=True).cues)


def test_joint_anchor_is_the_only_last32_candidate() -> None:
    """A weaker p32 with strong partners wins the joint score; it fails t_last32, so no anchor is
    set although row 40 passes alone, and last24 / last16 go to their own best rows (rule 1)."""
    p = np.zeros((60, 4))
    p[40, LAST32], p[30, LAST32] = 0.35, 0.25
    p[38, LAST24] = p[46, LAST16] = 0.45
    params = DecodeParams(t_cue=0.9, t_last32=0.3, joint=0.5, t_last24=0.4, t_last16=0.4)
    assert decode_rows(p, params) == [(38, LAST24), (46, LAST16)]
    assert decode_rows(p, DecodeParams(t_cue=0.9, t_last32=0.3, joint=0.0)) == [(40, LAST32)]
