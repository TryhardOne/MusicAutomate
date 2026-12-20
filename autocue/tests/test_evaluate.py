"""Tests of autocue.evaluate: matching, tolerances, report fields, OOF protocol and guards."""

import json
from collections.abc import Sequence
from pathlib import Path

import pytest
from test_dataset import bar_ms, make_folds, make_record, write_features

from autocue import evaluate as evaluate_module
from autocue.dataset import Dataset, LockedTestError, TrackData, TrackInput
from autocue.evaluate import (
    OofRow,
    PredCue,
    compare_reports,
    evaluate,
    evaluate_locked_test,
    evaluate_oof,
    match,
    read_oof,
    run_cv,
    run_final,
    score_track,
    write_oof,
)
from autocue.folds import TEST_FOLD


def test_match_two_predictions_near_one_true_cue() -> None:
    assert match([1000, 1030], [1020], 60) == [(1, 0)]


def test_match_is_optimal_not_greedy() -> None:
    # Greedy nearest-first would pair 50 with 40 and leave 0 and 100 unmatched.
    assert sorted(match([0, 50], [40, 100], 60)) == [(0, 0), (1, 1)]


def test_match_empty_sides() -> None:
    assert match([], [1000], 60) == []
    assert match([1000], [], 60) == []


def test_match_tolerance_boundary_and_per_true_tolerance() -> None:
    assert match([1060], [1000], 60) == [(0, 0)]
    assert match([1060.5], [1000], 60) == []
    assert match([1100, 5100], [1000, 5000], [60, 200]) == [(1, 1)]


def test_off_bar_cue_is_an_unreachable_miss() -> None:
    record = make_record("x", [(bar_ms(16), ""), (bar_ms(16) + 500, "")])  # the second cue sits one beat late
    perfect_on_bars = {"x": [(bar_ms(16), "")]}
    report = evaluate(perfect_on_bars, [record], n_boot=0)
    assert report["exact"]["precision"] == 1.0 and report["exact"]["recall"] == 0.5
    assert report["recall_ceiling"] == 0.5 and report["n_true_reachable"] == 1
    # Predicting the off-bar cue's real position does not reach it: that prediction is off the bar lines.
    report = evaluate({"x": [(bar_ms(16), ""), (bar_ms(16) + 500, "")]}, [record], n_boot=0)
    assert report["exact"]["hits"] == 1 and report["n_pred_off_bar"] == 1


def test_hits_need_the_bar_line_of_the_true_cue() -> None:
    record = make_record("x", [(bar_ms(16) + 40, ""), (bar_ms(32), ""), (bar_ms(48), "")])
    preds = [
        PredCue(bar_ms(16) + 40),  # the true cue's real position, 40 ms after the bar line: a hit
        PredCue(bar_ms(32) + 70),  # 70 ms from the bar line, although close to the cue: not on a bar line
        PredCue(bar_ms(48) - 1),  # on the bar line
        PredCue(bar_ms(48) + 1),  # a second prediction on the same bar line: a false positive
    ]
    report = evaluate({"x": preds}, [record], n_boot=0)
    assert report["exact"]["hits"] == 2 and report["n_pred_off_bar"] == 1
    assert report["exact"]["precision"] == 0.5


def test_recall_never_exceeds_the_ceiling() -> None:
    """An oracle that predicts every true position reaches exactly the reachable cues."""
    cues = [
        (bar_ms(8), ""),
        (bar_ms(16) + 30, ""),  # on the bar line within 60 ms
        (bar_ms(24) + 500, ""),  # one beat late: off the bar lines
        (bar_ms(40), ""),
        (bar_ms(40), "last 32"),  # the same position twice: one bar, one possible hit
        (bar_ms(125), ""),  # after the last bar of the track (bars 0..119)
    ]
    record = make_record("x", cues)
    report = evaluate({"x": cues}, [record], n_boot=0)
    assert report["n_true_reachable"] == 3 and report["exact"]["hits"] == 3
    assert report["exact"]["recall"] == report["recall_ceiling"] == 0.5
    one_per_position = [cue for cue in cues if cue != (bar_ms(40), "")]
    report = evaluate({"x": one_per_position}, [record], n_boot=0)
    assert report["exact"]["hits"] == 3
    assert report["recall_per_true_class"]["last32"]["recall_named"] == 1.0  # the named duplicate is the one kept


def test_bar_ranges_decide_what_is_inside_the_track() -> None:
    record = make_record("x", [(bar_ms(16), ""), (bar_ms(119), "")])
    preds = {"x": [(bar_ms(16), ""), (bar_ms(119), "")]}
    assert evaluate(preds, [record], n_boot=0)["exact"]["hits"] == 2
    report = evaluate(preds, [record], bar_ranges={"x": (0, 118)}, n_boot=0)
    assert report["exact"]["hits"] == 1 and report["n_true_reachable"] == 1


def test_evaluate_refuses_locked_test_tracks_without_final() -> None:
    record = make_record("x", [(bar_ms(16), "")])
    with pytest.raises(LockedTestError):
        evaluate({"x": [(bar_ms(16), "")]}, [record], fold_of={"x": TEST_FOLD}, n_boot=0)
    assert evaluate({"x": [(bar_ms(16), "")]}, [record], fold_of={"x": TEST_FOLD}, final=True, n_boot=0)["exact"]["f1"] == 1.0


def test_empty_prediction_and_empty_truth() -> None:
    record = make_record("x", [(bar_ms(16), "")])
    report = evaluate({"x": []}, [record], n_boot=0)
    assert report["exact"]["hits"] == 0 and report["exact"]["precision"] is None and report["exact"]["f1"] == 0.0
    assert report["count_diff"] == {"-1": 1}
    empty = make_record("e", [])
    empty.usable = True  # a track with a grid and no cues: only reachable through evaluate's contract
    report = evaluate({"e": []}, [empty], n_boot=0)
    assert report["mean_track_f1"]["exact"] == 1.0 and report["exact"]["recall"] is None
    assert report["perfect_tracks"]["positions"] == 1.0


def test_unusable_or_unknown_tracks_are_rejected() -> None:
    record = make_record("x", [])
    with pytest.raises(ValueError):
        evaluate({"x": []}, [record], n_boot=0)
    with pytest.raises(KeyError):
        evaluate({"nope": []}, [record], n_boot=0)


@pytest.mark.parametrize(("shift_bars", "exact", "pm1", "pm4"), [(0, 1.0, 1.0, 1.0), (1, 0.0, 1.0, 1.0), (4, 0.0, 0.0, 1.0), (-1, 0.0, 1.0, 1.0), (5, 0.0, 0.0, 0.0)])
def test_bar_tolerances(shift_bars: int, exact: float, pm1: float, pm4: float) -> None:
    bars = [16, 48, 80]
    record = make_record("x", [(bar_ms(b), "") for b in bars])
    report = evaluate({"x": [(bar_ms(b + shift_bars), "") for b in bars]}, [record], n_boot=0)
    assert (report["exact"]["f1"], report["pm1bar"]["f1"], report["pm4bar"]["f1"]) == (exact, pm1, pm4)


def test_bar_tolerance_uses_the_local_bar_length() -> None:
    # 16 bars at 120 bpm (2 s per bar), then 150 bpm (1.6 s per bar).
    record = make_record("x", [(4_500.0, ""), (45_300.0, "")], bpm=150.0, markers=([0.5, 32.5], [64]))
    assert all(c.on_bar for c in record.cues)
    one_bar_late = {"x": [(6_500.0, ""), (46_900.0, "")]}
    assert evaluate(one_bar_late, [record], n_boot=0)["pm1bar"]["hits"] == 2
    too_late_for_fast_bars = {"x": [(6_500.0, ""), (45_300.0 + 1_900.0, "")]}
    assert evaluate(too_late_for_fast_bars, [record], n_boot=0)["pm1bar"]["hits"] == 1


def test_class_metrics_names_and_fp_offsets() -> None:
    record = make_record("x", [(bar_ms(16), ""), (bar_ms(48), ""), (bar_ms(80), "last 32"), (bar_ms(96), "last 16")])
    preds = [
        PredCue(bar_ms(16)),  # hit, unnamed: name correct
        PredCue(bar_ms(56)),  # false positive 8 bars after the cue at 48
        PredCue(bar_ms(80), "last 32"),  # hit with the right name
        PredCue(bar_ms(96), "last 24"),  # hit with the wrong name
    ]
    report = evaluate({"x": preds}, [record], n_boot=0)
    assert report["exact"]["hits"] == 3
    per_true = report["recall_per_true_class"]
    assert per_true["none"]["n"] == 2 and per_true["none"]["recall"] == 0.5
    assert per_true["last16"]["recall"] == 1.0 and per_true["last16"]["recall_named"] == 0.0
    per_pred = report["precision_per_pred_class"]
    assert per_pred["none"]["n"] == 2 and per_pred["none"]["precision"] == 0.5
    assert per_pred["last24"]["precision"] == 1.0 and per_pred["last24"]["precision_named"] == 0.0
    assert report["name_accuracy"]["correct"] == 2 and report["name_accuracy"]["n_hits"] == 3
    assert report["name_accuracy"]["confusion"]["last16"]["last24"] == 1
    assert report["fp_bar_offset"] == {"8": 1}
    assert report["perfect_tracks"]["positions"] == 0.0


def test_score_track_signed_offsets_and_clip() -> None:
    record = make_record("x", [(bar_ms(40), "")])
    score = score_track(record, [PredCue(bar_ms(36)), PredCue(bar_ms(40)), PredCue(bar_ms(110))])
    assert score.fp_offsets == [-4, 70]
    report = evaluate({"x": [PredCue(bar_ms(36)), PredCue(bar_ms(110))]}, [record], n_boot=0)
    assert report["fp_bar_offset"] == {"-4": 1, ">64": 1}


def test_per_cluster_and_perfect_share() -> None:
    a = make_record("a", [(bar_ms(16), "")], cluster="techno")
    b = make_record("b", [(bar_ms(16), "")], cluster="house")
    report = evaluate({"a": [(bar_ms(16), "")], "b": [(bar_ms(20), "")]}, [a, b], n_boot=200)
    assert report["per_cluster"]["techno"]["f1"] == 1.0 and report["per_cluster"]["house"]["f1"] == 0.0
    assert report["perfect_tracks"]["positions"] == 0.5
    lo, hi = report["f1_ci95"]
    assert 0.0 <= lo <= report["exact"]["f1"] <= hi <= 1.0


# ---------------------------------------------------------------- protocol


@pytest.fixture
def cv_dataset(tmp_path: Path) -> Dataset:
    """25 CV tracks (5 per fold) and 3 locked-test tracks, all with features."""
    records, fold_of = [], {}
    for i in range(28):
        tid = f"t{i:02d}"
        bars = [8 + (i % 3) * 8, 32 + (i % 2) * 16, 70 + i]
        records.append(make_record(tid, [(bar_ms(b), "last 32" if b == bars[-1] else "") for b in bars]))
        fold_of[tid] = TEST_FOLD if i >= 25 else i % 5
    features_dir = tmp_path / "features"
    for record in records:
        write_features(features_dir, record)
    return Dataset(records, make_folds(fold_of), features_dir=features_dir)


def _truth_rows(dataset: Dataset, ids: Sequence[str], shift_bars: int = 0) -> list[OofRow]:
    rows = []
    for tid in ids:
        record = dataset.record(tid, final=True)
        grid = record.beat_grid()
        cues = [
            PredCue(round(float(grid.bar_time(c.bar + shift_bars)) * 1000), c.name, c.bar + shift_bars, 1.0)
            for c in record.cues
        ]
        rows.append(OofRow(tid, dataset.fold_of(tid), cues))
    return rows


def test_end_to_end_perfect_and_shifted_predictor(cv_dataset: Dataset, tmp_path: Path) -> None:
    perfect = tmp_path / "perfect" / "oof.jsonl"
    write_oof(perfect, _truth_rows(cv_dataset, cv_dataset.cv_ids()))
    report = evaluate_oof(perfect, cv_dataset, report_dir=tmp_path / "reports")
    assert report["exact"]["f1"] == report["mean_track_f1"]["exact"] == 1.0
    assert report["coverage"]["share"] == 1.0 and report["name_accuracy"]["accuracy"] == 1.0
    assert report["perfect_tracks"]["positions_and_names"] == 1.0
    assert set(report["per_fold"]) == {"0", "1", "2", "3", "4"}

    shifted = tmp_path / "shifted" / "oof.jsonl"
    write_oof(shifted, _truth_rows(cv_dataset, cv_dataset.cv_ids(), shift_bars=1))
    report = evaluate_oof(shifted, cv_dataset, report_dir=tmp_path / "reports")
    assert report["exact"]["f1"] == 0.0 and report["pm1bar"]["f1"] == 1.0
    assert report["fp_bar_offset"] == {"1": report["n_pred"]}
    text = (tmp_path / "reports" / "shifted_cv.txt").read_text(encoding="utf-8")
    assert "Exakt (±60 ms)" in text and "F1 0,000" in text
    saved = json.loads((tmp_path / "reports" / "shifted_cv.json").read_text(encoding="utf-8"))
    assert saved["pm1bar"]["f1"] == 1.0


def test_oof_guards(cv_dataset: Dataset, tmp_path: Path) -> None:
    path = tmp_path / "x" / "oof.jsonl"
    test_ids = cv_dataset.ids(TEST_FOLD, final=True)
    write_oof(path, _truth_rows(cv_dataset, test_ids))
    with pytest.raises(LockedTestError):
        evaluate_oof(path, cv_dataset, report_dir=None)
    write_oof(path, _truth_rows(cv_dataset, cv_dataset.cv_ids()[:2] + test_ids[:1]))
    with pytest.raises(LockedTestError):
        evaluate_oof(path, cv_dataset, report_dir=None)
    ledger = tmp_path / "ledger.jsonl"
    with pytest.raises(ValueError, match="locked-test predictions only"):
        evaluate_locked_test([path], cv_dataset, final=True, ledger=ledger, report_dir=None)
    assert not ledger.exists()  # a refused file does not use up the locked test set
    rows = _truth_rows(cv_dataset, cv_dataset.cv_ids()[:2])
    write_oof(path, rows + rows[:1])
    with pytest.raises(ValueError, match="more than once"):
        evaluate_oof(path, cv_dataset, report_dir=None)
    rows[0].fold = (rows[0].fold + 1) % 5
    write_oof(path, rows)
    with pytest.raises(ValueError, match="folds.json says"):
        evaluate_oof(path, cv_dataset, report_dir=None)


def test_partial_coverage_and_subset(cv_dataset: Dataset, tmp_path: Path) -> None:
    path = tmp_path / "part" / "oof.jsonl"
    ids = cv_dataset.cv_ids()
    write_oof(path, _truth_rows(cv_dataset, ids[:10]))
    report = evaluate_oof(path, cv_dataset, report_dir=None)
    assert report["coverage"] == {"scored": 10, "expected": 25, "share": 0.4}
    report = evaluate_oof(path, cv_dataset, track_ids=ids[:5], report_dir=None)
    assert report["coverage"]["scored"] == 5 and report["coverage"]["expected"] == 5


def _spy(log: dict, bar: int = 32) -> type:
    """A model class predicting `bar` everywhere that records what it was shown in log.

    The log lives in the closure, not on the instance: run_cv fingerprints instance state.
    """

    class Spy:
        def __init__(self, fold: int) -> None:
            self.fold, self.bar = fold, bar

        def fit(self, train: Sequence[TrackData]) -> None:
            log.setdefault("fit", {})[self.fold] = {t.track_id for t in train}

        def predict(self, track: TrackInput) -> list[PredCue]:
            assert not hasattr(track, "y_cue")
            log.setdefault("predict", {}).setdefault(self.fold, set()).add(track.track_id)
            return [PredCue(track.pos_ms(self.bar), "", self.bar, 1.0)]

    return Spy


QUIET = lambda _: None  # noqa: E731


def test_run_cv_respects_the_protocol(cv_dataset: Dataset, tmp_path: Path) -> None:
    log: dict = {}
    oof = run_cv("spy", _spy(log), cv_dataset, out_dir=tmp_path, log=QUIET)
    test_ids = set(cv_dataset.ids(TEST_FOLD, final=True))
    for fold in range(5):
        heldout = set(cv_dataset.ids(fold))
        assert log["predict"][fold] == heldout
        assert not log["fit"][fold] & heldout and not log["fit"][fold] & test_ids
        assert len(log["fit"][fold]) == 20
    rows = read_oof(oof)
    assert len(rows) == 25 and all(r.fold == cv_dataset.fold_of(r.track_id) for r in rows)
    run_info = json.loads((oof.parent / "run.json").read_text(encoding="utf-8"))
    assert run_info["coverage"]["0"]["predicted"] == 5
    # A second run resumes from the part files without fitting again.
    log.clear()
    run_cv("spy", _spy(log), cv_dataset, out_dir=tmp_path, log=QUIET)
    assert "fit" not in log and len(read_oof(oof)) == 25


def test_run_cv_skips_tracks_without_features(cv_dataset: Dataset, tmp_path: Path) -> None:
    missing = cv_dataset.ids(0)[0]
    (cv_dataset.features_dir / f"{missing}.npz").unlink()
    oof = run_cv("spy", _spy({}), cv_dataset, out_dir=tmp_path, log=QUIET)
    assert missing not in {r.track_id for r in read_oof(oof)}
    report = evaluate_oof(oof, cv_dataset, report_dir=None)
    assert report["coverage"]["scored"] == 24


def test_resume_recomputes_the_folds_of_a_changed_model(cv_dataset: Dataset, tmp_path: Path) -> None:
    run_cv("m", _spy({}, bar=16), cv_dataset, out_dir=tmp_path, log=QUIET)
    oof = run_cv("m", _spy({}, bar=48), cv_dataset, out_dir=tmp_path, log=QUIET)
    assert {c.bar for r in read_oof(oof) for c in r.cues} == {48}


def test_resume_recomputes_folds_once_missing_features_exist(cv_dataset: Dataset, tmp_path: Path) -> None:
    missing = cv_dataset.ids(0)[0]
    path = cv_dataset.features_dir / f"{missing}.npz"
    saved = path.read_bytes()
    path.unlink()
    run_cv("m", _spy({}), cv_dataset, out_dir=tmp_path, log=QUIET)
    path.write_bytes(saved)
    messages: list[str] = []
    oof = run_cv("m", _spy({}), cv_dataset, out_dir=tmp_path, log=messages.append)
    assert missing in {r.track_id for r in read_oof(oof)}
    assert sum("neu berechnet" in m for m in messages) == 5  # fold 0 gained a track, the others a training track
    report = evaluate_oof(oof, cv_dataset, report_dir=None)
    assert report["coverage"]["share"] == 1.0


def test_locked_test_runs_once(cv_dataset: Dataset, tmp_path: Path) -> None:
    make = _spy({})
    with pytest.raises(LockedTestError):
        run_final("spy", make, cv_dataset, out_dir=tmp_path)
    test_path = run_final("spy", make, cv_dataset, final=True, out_dir=tmp_path)
    assert {r.track_id for r in read_oof(test_path)} == set(cv_dataset.ids(TEST_FOLD, final=True))
    ledger = tmp_path / "ledger.jsonl"
    with pytest.raises(LockedTestError):
        evaluate_locked_test([test_path], cv_dataset, ledger=ledger, report_dir=None)
    reports = evaluate_locked_test([test_path], cv_dataset, final=True, ledger=ledger, report_dir=tmp_path / "rep")
    assert reports[0]["split"] == "locked_test" and (tmp_path / "rep" / "spy_locked_test.txt").exists()
    with pytest.raises(LockedTestError, match="already evaluated"):
        evaluate_locked_test([test_path], cv_dataset, final=True, ledger=ledger, report_dir=None)
    evaluate_locked_test([test_path], cv_dataset, final=True, allow_repeat=True, ledger=ledger, report_dir=None)
    entries = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()]
    assert [e["event"] for e in entries] == ["start", "result", "start", "result"]
    assert [e["repeat"] for e in entries if e["event"] == "start"] == [False, True]
    assert entries[1]["results"][0]["n_tracks"] == 3


def test_a_crashed_locked_test_run_counts_as_a_use(cv_dataset: Dataset, tmp_path: Path, monkeypatch) -> None:
    test_path = run_final("spy", _spy({}), cv_dataset, final=True, out_dir=tmp_path)
    ledger = tmp_path / "ledger.jsonl"

    def crash(*_args, **_kwargs):
        raise MemoryError("Absturz beim Auswerten")

    monkeypatch.setattr(evaluate_module, "_score_rows", crash)
    with pytest.raises(MemoryError):
        evaluate_locked_test([test_path], cv_dataset, final=True, ledger=ledger, report_dir=None)
    monkeypatch.undo()
    with pytest.raises(LockedTestError, match="already evaluated"):
        evaluate_locked_test([test_path], cv_dataset, final=True, ledger=ledger, report_dir=None)


def test_compare_reports(cv_dataset: Dataset, tmp_path: Path) -> None:
    perfect, shifted = tmp_path / "p" / "oof.jsonl", tmp_path / "s" / "oof.jsonl"
    write_oof(perfect, _truth_rows(cv_dataset, cv_dataset.cv_ids()))
    write_oof(shifted, _truth_rows(cv_dataset, cv_dataset.cv_ids()[:12], shift_bars=1))
    good = evaluate_oof(perfect, cv_dataset, report_dir=None)
    bad = evaluate_oof(shifted, cv_dataset, report_dir=None)
    result = compare_reports(bad, good, n_boot=200)
    assert result["n_tracks"] == 12 and result["delta"] == 1.0 and result["p_other_better"] == 1.0
    assert compare_reports(good, good, n_boot=50)["delta"] == 0.0
