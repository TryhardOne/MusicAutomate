"""Tests of autocue.baselines on synthetic tracks, through the real CV protocol."""

from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from test_dataset import bar_ms, make_folds, make_record, write_features

from autocue.baselines import (
    NoveltyModel,
    PriorModel,
    contrast,
    local_maxima,
    musical_end_bar,
    novelty_curve,
    pick_bars,
)
from autocue.dataset import Dataset, TrackData, TrackInput
from autocue.evaluate import PredCue, evaluate_oof, read_oof, run_cv
from autocue.folds import TEST_FOLD

QUIET = lambda _: None  # noqa: E731


def test_pick_bars_greedy_spacing_prefix_and_mask() -> None:
    bars = np.arange(0, 40)
    scores = np.zeros(40)
    scores[[10, 12, 20, 30, 31]] = [5, 4, 3, 2, 1]
    assert pick_bars(bars, scores, 3, 4) == [10, 20, 30]
    assert pick_bars(bars, scores, 2, 4) == [10, 20]
    assert pick_bars(bars, scores, 5, 1) == [10, 12, 20, 30, 31]
    allowed = np.ones(40, dtype=bool)
    allowed[10] = False
    assert pick_bars(bars, scores, 2, 4, allowed) == [12, 20]


def test_contrast_peaks_at_a_step_and_respects_edges() -> None:
    x = np.zeros((64, 2))
    x[24:] = 1.0
    c = contrast(x, 8)
    assert int(np.argmax(c)) == 24 and c[0] == 0.0
    curve = novelty_curve(x, np.arange(64), (4, 8), phrase_bonus=1.0)
    assert local_maxima(curve)[24]


def test_musical_end_bar() -> None:
    loudness = np.concatenate([np.full(100, -10.0), np.full(20, -80.0)])
    assert musical_end_bar(loudness, np.arange(-2, 118), drop_db=12.0) == 98


def _sectioned_levels(intro: int, n_bars: int = 120) -> np.ndarray:
    """Quiet intro, drop, breakdown, second drop, outro, silence; one level per bar."""
    levels = np.full(n_bars, -100.0)
    sections = [(0, -40.0), (intro, -10.0), (intro + 32, -30.0), (intro + 48, -10.0), (intro + 80, -20.0), (intro + 96, -100.0)]
    for (start, level), (end, _) in zip(sections, sections[1:] + [(n_bars, 0.0)]):
        levels[start:end] = level
    return levels


def _novelty_dataset(tmp_path: Path, n: int = 30, fold_for: Callable[[int], int] | None = None) -> Dataset:
    records, fold_of = [], {}
    for i in range(n):
        intro = (8, 16, 24)[i % 3]
        cues = [(bar_ms(intro), ""), (bar_ms(intro + 32), ""), (bar_ms(intro + 48), ""), (bar_ms(intro + 64), "last 32")]
        record = make_record(f"n{i:02d}", cues)
        write_features(tmp_path, record, _sectioned_levels(intro))
        records.append(record)
        fold_of[record.id] = fold_for(i) if fold_for else TEST_FOLD if i >= n - 3 else i % 5
    return Dataset(records, make_folds(fold_of), features_dir=tmp_path)


def test_novelty_finds_the_sections_and_the_last_32(tmp_path: Path) -> None:
    dataset = _novelty_dataset(tmp_path / "features")
    oof = run_cv("novelty", lambda _f: NoveltyModel(), dataset, out_dir=tmp_path / "exp", log=QUIET)
    report = evaluate_oof(oof, dataset, report_dir=None)
    assert report["exact"]["f1"] == 1.0
    assert report["recall_per_true_class"]["last32"]["recall_named"] == 1.0
    row = read_oof(oof)[0]
    assert [c.name for c in row.cues].count("last 32") == 1


def test_novelty_needs_features(tmp_path: Path) -> None:
    dataset = _novelty_dataset(tmp_path)
    with pytest.raises(ValueError, match="features"):
        NoveltyModel().fit(list(dataset.iter_tracks(dataset.cv_ids(), features=False)))


def _prior_dataset(tmp_path: Path, n: int = 40) -> Dataset:
    records, fold_of = [], {}
    for i in range(n):
        duration = (200.0, 240.0, 280.0, 320.0)[i % 4]
        last_bar = int((duration - 0.5) // 2.0)
        record = make_record(
            f"p{i:02d}", [(bar_ms(16), ""), (bar_ms(32), ""), (bar_ms(last_bar - 33), "last 32")], duration_s=duration
        )
        records.append(record)
        fold_of[record.id] = TEST_FOLD if i >= n - 4 else i % 5
    return Dataset(records, make_folds(fold_of), features_dir=tmp_path)


def test_prior_learns_start_and_end_anchored_positions(tmp_path: Path) -> None:
    dataset = _prior_dataset(tmp_path / "none")
    oof = run_cv("prior", lambda _f: PriorModel(), dataset, features=False, out_dir=tmp_path, log=QUIET)
    report = evaluate_oof(oof, dataset, report_dir=None)
    assert report["exact"]["f1"] == 1.0
    assert report["name_accuracy"]["accuracy"] == 1.0


class _Leaky:
    """A deliberately broken model that trains on every CV track, the held-out fold included."""

    def __init__(self, model: PriorModel | NoveltyModel, dataset: Dataset, features: bool) -> None:
        self.model, self.dataset, self.features = model, dataset, features

    def fit(self, _train: Sequence[TrackData]) -> None:
        self.model.fit(list(self.dataset.iter_tracks(self.dataset.cv_ids(), features=self.features)))

    def predict(self, track: TrackInput) -> list[PredCue]:
        return self.model.predict(track)


def _fold0_predictions(tmp_path: Path, model: type, features: bool, leaky: bool) -> list[list]:
    """Fold-0 predictions before and after shifting every fold-0 label by 4 bars."""
    # Fold 0 holds most CV tracks, so a model that sees its labels has to follow them.
    base = _novelty_dataset(tmp_path / "features", n=36, fold_for=lambda i: 0 if i < 24 else 1 + i % 4)
    altered = Dataset(
        [
            replace(r, cues=[replace(c, pos_ms=c.pos_ms + 8000, bar=c.bar + 4) for c in r.cues])
            if base.fold_of(r.id) == 0 else r
            for r in base.records.values()
        ],
        base.folds,
        features_dir=base.features_dir,
    )
    runs = []
    for name, dataset in (("base", base), ("altered", altered)):
        make = (lambda _f, ds=dataset: _Leaky(model(), ds, features)) if leaky else (lambda _f: model())
        oof = run_cv(f"{name}{leaky}", make, dataset, features=features, folds=[0], out_dir=tmp_path / "exp", log=QUIET)
        runs.append([(r.track_id, [(c.bar, c.name) for c in r.cues]) for r in read_oof(oof)])
    return runs


@pytest.mark.parametrize(("model", "features"), [(PriorModel, False), (NoveltyModel, True)])
def test_heldout_labels_cannot_change_heldout_predictions(tmp_path: Path, model: type, features: bool) -> None:
    """Rewriting every label of fold 0 leaves fold 0's predictions unchanged (no leakage) ..."""
    before, after = _fold0_predictions(tmp_path, model, features, leaky=False)
    assert before == after and len(before) == 24
    # ... while the same check catches a model that trains on the held-out fold.
    before, after = _fold0_predictions(tmp_path, model, features, leaky=True)
    assert before != after
