"""Scoring of cue predictions and the protocol that produces them.

METRIC THAT COUNTS
Ground truth is every CUE entry of a track at its real position in milliseconds, including
the few cues no model can reach (they are misses). A predicted cue is a hit only when it
sits on a bar line of the grid (within 60 ms, like a reachable true cue) and a true cue on
that same bar line lies within 60 ms of it; at most one hit per bar line. A true cue is
reachable exactly when autocue.dataset labels it (on a bar line within 60 ms, its bar inside
the track, first cue on that bar), so recall never exceeds recall_ceiling. Headline: micro
precision / recall / F1 over all tracks. The looser "±1 bar" and "±4 bars" figures match
predictions and true cues one-to-one in time with a window of 60 ms plus 1 or 4 bar lengths
at the true cue; they exist only for comparison with the March 2026 prototype and never
decide anything.

PROTOCOL (every model, baselines included)
- Tracks are split by data/folds.json (autocue.folds): fold -1 is the LOCKED TEST SET,
  folds 0..4 are for cross-validation.
- For CV fold f, nothing is fitted, tuned, early-stopped, normalised or thresholded with
  fold f: those choices use only the other CV folds (an inner validation split inside them
  is fine). run_cv enforces this structurally: a model's fit() receives the TrackData of
  the other folds only, and predict() receives one TrackInput (no labels) of fold f.
- Out-of-fold predictions go to experiments/<name>/oof.jsonl, one line per track:
  {"track_id", "fold", "cues": [{"bar", "pos_ms", "name", "score"}]}. evaluate_oof scores
  such a file and writes data/reports/<name>_cv.json plus a German summary (.txt); it never
  scores locked-test rows.
- Model selection compares CV reports only. The locked test set is predicted once
  (run_final, final=True) and evaluated exactly once at the very end
  (evaluate_locked_test, final=True), which records the use in
  data/reports/locked_test_ledger.jsonl before scoring and refuses a second run unless
  allow_repeat=True.

    python -m autocue.evaluate experiments/<name>/oof.jsonl   # score a CV prediction file
"""

import argparse
import hashlib
import inspect
import json
import math
import os
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol

import numpy as np
from scipy.optimize import linear_sum_assignment

from autocue import dataset as dataset_module
from autocue.dataset import HIT_TOL_MS, Dataset, LockedTestError, TrackData, TrackInput, label_cues
from autocue.folds import CV_FOLDS, TEST_FOLD
from autocue.grid import BEATS_PER_BAR, Grid
from autocue.library import CUE_CLASSES, TrackRecord, cue_class
from autocue.paths import EXPERIMENTS_DIR, REPORTS_DIR

LOCKED_TEST_LEDGER = REPORTS_DIR / "locked_test_ledger.jsonl"

EXACT_TOL_MS = HIT_TOL_MS
PRED_ON_BAR_TOL_MS = HIT_TOL_MS  # a prediction is on a bar line under the same rule as a true cue
LOOSE_TOLERANCES: dict[str, int] = {"pm1bar": 1, "pm4bar": 4}  # bars on top of 60 ms
TOLERANCES = ("exact", *LOOSE_TOLERANCES)
FP_OFFSET_CLIP = 64  # |offset| above this lands in one overflow bucket per sign
N_BOOTSTRAP = 1000


@dataclass(frozen=True)
class PredCue:
    """One predicted cue; bar and score are informational, pos_ms and name are scored."""

    pos_ms: float
    name: str = ""
    bar: int | None = None
    score: float | None = None


type Predictions = Mapping[str, Sequence[PredCue | tuple[float, str]]]


class CueModel(Protocol):
    """What run_cv / run_final drive: fit on training tracks, then predict one track at a time."""

    def fit(self, train: Sequence[TrackData]) -> None: ...

    def predict(self, track: TrackInput) -> list[PredCue]: ...


@dataclass
class TrackScore:
    """Per-track matching outcome."""

    track_id: str
    cluster: str
    n_pred: int
    n_pred_off_bar: int
    n_true: int
    n_reachable: int
    hits: dict[str, int]
    true_cls: list[str]
    true_match_cls: list[str | None]  # class of the exactly matched prediction per true cue, None = missed
    pred_cls: list[str]
    pred_hit: list[bool]
    fp_offsets: list[int] = field(default_factory=list)  # signed bars, false positive minus nearest true cue

    @property
    def name_pairs(self) -> list[tuple[str, str]]:
        """(true class, predicted class) of every exact hit."""
        return [(t, p) for t, p in zip(self.true_cls, self.true_match_cls) if p is not None]


@dataclass
class OofRow:
    track_id: str
    fold: int
    cues: list[PredCue]


def match(pred_ms: Sequence[float], true_ms: Sequence[float], tol_ms: float | Sequence[float]) -> list[tuple[int, int]]:
    """Optimal one-to-one matching: (pred index, true index) pairs with |pred - true| <= tol.

    tol_ms is one value or one per true cue. The assignment maximises the number of pairs,
    then minimises the summed distance relative to each tolerance.
    """
    pred = np.asarray(pred_ms, dtype=np.float64)
    true = np.asarray(true_ms, dtype=np.float64)
    if pred.size == 0 or true.size == 0:
        return []
    tol = np.broadcast_to(np.asarray(tol_ms, dtype=np.float64), true.shape)
    dist = np.abs(pred[:, None] - true[None, :])
    feasible = dist <= tol[None, :]
    # An infeasible pair costs more than any set of feasible ones (each costs at most 1).
    cost = np.where(feasible, dist / np.maximum(tol[None, :], 1e-9), min(pred.size, true.size) + 1.0)
    rows, cols = linear_sum_assignment(cost)
    return [(int(i), int(j)) for i, j in zip(rows, cols) if feasible[i, j]]


def score_track(record: TrackRecord, preds: Sequence[PredCue], bar_range: tuple[int, int] | None = None) -> TrackScore:
    """Match one track's predictions against all of its true cues at every tolerance.

    bar_range is the track's first and last bar (Dataset.bar_range); without it the bars
    follow from the index duration.
    """
    grid = record.beat_grid()
    if grid is None or not record.usable:
        raise ValueError(f"{record.id} is not a usable track")
    first, last = bar_range if bar_range is not None else grid.bar_range(record.duration_s)
    true_ms = np.array([c.pos_ms for c in record.cues], dtype=np.float64)
    pred_ms = np.array([p.pos_ms for p in preds], dtype=np.float64)
    reachable, _ = label_cues(record.cues, first, last)
    pred_bar, on_bar = _bar_lines(grid, pred_ms)
    exact_pairs = _same_bar_pairs(pred_ms, pred_bar, on_bar, true_ms, reachable)
    hits = {"exact": len(exact_pairs)}
    bar_ms = _bar_length_ms(grid, true_ms)
    for label, bars in LOOSE_TOLERANCES.items():
        hits[label] = len(match(pred_ms, true_ms, EXACT_TOL_MS + bars * bar_ms))
    pred_cls = [cue_class(p.name) for p in preds]
    true_match_cls: list[str | None] = [None] * len(record.cues)
    for i, j in exact_pairs:
        true_match_cls[j] = pred_cls[i]
    matched_pred = {i for i, _ in exact_pairs}
    fp_offsets = []
    if true_ms.size:
        true_beats = np.atleast_1d(grid.beat_index(true_ms / 1000.0))
        for i in sorted(set(range(len(preds))) - matched_pred):
            nearest = int(np.argmin(np.abs(true_ms - pred_ms[i])))
            offset = (grid.beat_index(pred_ms[i] / 1000.0) - true_beats[nearest]) / BEATS_PER_BAR
            fp_offsets.append(int(round(offset)))
    return TrackScore(
        track_id=record.id,
        cluster=record.genre_cluster,
        n_pred=len(preds),
        n_pred_off_bar=int(np.sum(~on_bar)),
        n_true=len(record.cues),
        n_reachable=len(reachable),
        hits=hits,
        true_cls=[c.cls for c in record.cues],
        true_match_cls=true_match_cls,
        pred_cls=pred_cls,
        pred_hit=[i in matched_pred for i in range(len(preds))],
        fp_offsets=fp_offsets,
    )


def _bar_lines(grid: Grid, pred_ms: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Nearest bar of each prediction and whether the prediction sits on that bar line."""
    if pred_ms.size == 0:
        return np.zeros(0, dtype=np.int64), np.zeros(0, dtype=bool)
    bar, delta_s = grid.nearest_bar(pred_ms / 1000.0)
    return np.atleast_1d(bar), np.abs(np.atleast_1d(delta_s)) * 1000.0 <= PRED_ON_BAR_TOL_MS


def _same_bar_pairs(
    pred_ms: np.ndarray, pred_bar: np.ndarray, on_bar: np.ndarray, true_ms: np.ndarray, reachable: dict[int, int]
) -> list[tuple[int, int]]:
    """(pred index, true index) hits: per reachable bar the closest on-bar prediction within 60 ms."""
    best: dict[int, tuple[float, int]] = {}
    for i in np.flatnonzero(on_bar):
        bar = int(pred_bar[i])
        if bar in reachable:
            distance = abs(pred_ms[i] - true_ms[reachable[bar]])
            if distance <= EXACT_TOL_MS and distance < best.get(bar, (math.inf, -1))[0]:
                best[bar] = (distance, int(i))
    return [(i, reachable[bar]) for bar, (_, i) in sorted(best.items())]


def evaluate(
    predictions: Predictions,
    index: Mapping[str, TrackRecord] | Iterable[TrackRecord],
    *,
    bar_ranges: Mapping[str, tuple[int, int]] | None = None,
    fold_of: Mapping[str, int] | None = None,
    final: bool = False,
    n_boot: int = N_BOOTSTRAP,
    seed: int = 0,
) -> dict:
    """Score predictions (track_id -> cues) against the index; returns the report dict.

    The scored tracks are exactly the keys of predictions (an empty list is a valid
    prediction). Each must be a usable track of index; pass Dataset.records, which holds no
    locked-test track. bar_ranges (track id -> first, last bar) defaults to the bars of the
    index duration. A track that fold_of puts into the locked test set needs final=True.
    """
    records = index if isinstance(index, Mapping) else {r.id: r for r in index}
    unknown = [tid for tid in predictions if tid not in records]
    if unknown:
        raise KeyError(f"predictions for {len(unknown)} tracks not in the index, e.g. {unknown[:3]}")
    if fold_of is not None and not final and any(fold_of.get(tid) == TEST_FOLD for tid in predictions):
        raise LockedTestError("predictions for locked-test tracks are scored only by evaluate_locked_test")
    ranges = bar_ranges or {}
    scores = [
        score_track(records[tid], _as_pred_cues(predictions[tid]), ranges.get(tid)) for tid in sorted(predictions)
    ]
    return build_report(scores, fold_of=fold_of, n_boot=n_boot, seed=seed)


def build_report(
    scores: Sequence[TrackScore], *, fold_of: Mapping[str, int] | None = None, n_boot: int = N_BOOTSTRAP, seed: int = 0
) -> dict:
    """Aggregate per-track scores into the report (see evaluate)."""
    n_pred = sum(s.n_pred for s in scores)
    n_true = sum(s.n_true for s in scores)
    report: dict = {
        "n_tracks": len(scores),
        "n_pred": n_pred,
        "n_pred_off_bar": sum(s.n_pred_off_bar for s in scores),
        "n_true": n_true,
        "n_true_reachable": sum(s.n_reachable for s in scores),
        "recall_ceiling": _ratio(sum(s.n_reachable for s in scores), n_true),
    }
    for label in TOLERANCES:
        report[label] = _prf(sum(s.hits[label] for s in scores), n_pred, n_true)
    report["mean_track_f1"] = {
        label: _mean([_f1(s.hits[label], s.n_pred, s.n_true) for s in scores]) for label in TOLERANCES
    }
    report["f1_ci95"] = _bootstrap_ci(scores, n_boot, seed)
    report["per_cluster"] = {
        cluster: {"n_tracks": len(group), **_prf(*_totals(group))}
        for cluster, group in sorted(_group_by(scores, lambda s: s.cluster).items())
    }
    if fold_of is not None:
        report["per_fold"] = {
            str(fold): {"n_tracks": len(group), **_prf(*_totals(group))}
            for fold, group in sorted(_group_by(scores, lambda s: fold_of[s.track_id]).items())
        }
    report["recall_per_true_class"] = _per_true_class(scores)
    report["precision_per_pred_class"] = _per_pred_class(scores)
    pairs = [pair for s in scores for pair in s.name_pairs]
    report["name_accuracy"] = {
        "n_hits": len(pairs),
        "correct": sum(t == p for t, p in pairs),
        "accuracy": _ratio(sum(t == p for t, p in pairs), len(pairs)),
        "confusion": {t: {p: sum(1 for pair in pairs if pair == (t, p)) for p in CUE_CLASSES} for t in CUE_CLASSES},
    }
    report["count_diff"] = {str(k): v for k, v in sorted(Counter(s.n_pred - s.n_true for s in scores).items())}
    perfect = [s for s in scores if s.hits["exact"] == s.n_true == s.n_pred]
    report["perfect_tracks"] = {
        "positions": _ratio(len(perfect), len(scores)),
        "positions_and_names": _ratio(sum(all(t == p for t, p in s.name_pairs) for s in perfect), len(scores)),
    }
    report["fp_bar_offset"] = _offset_histogram(o for s in scores for o in s.fp_offsets)
    report["tracks_over_8_predictions"] = sum(s.n_pred > 8 for s in scores)
    report["tracks"] = [
        [s.track_id, None if fold_of is None else fold_of[s.track_id], s.cluster, s.n_pred, s.n_true]
        + [s.hits[label] for label in TOLERANCES]
        for s in scores
    ]
    report["tracks_columns"] = ["track_id", "fold", "cluster", "n_pred", "n_true", *(f"hits_{t}" for t in TOLERANCES)]
    return report


def compare_reports(base: dict, other: dict, n_boot: int = N_BOOTSTRAP, seed: int = 0) -> dict:
    """Paired bootstrap of the exact micro F1 difference (other - base) on their common tracks."""
    col = {name: i for i, name in enumerate(base["tracks_columns"])}
    rows_a = {r[0]: r for r in base["tracks"]}
    rows_b = {r[0]: r for r in other["tracks"]}
    common = sorted(rows_a.keys() & rows_b.keys())
    if not common:
        raise ValueError("the two reports share no tracks")

    def arrays(rows: dict) -> np.ndarray:
        return np.array([[rows[t][col["hits_exact"]], rows[t][col["n_pred"]], rows[t][col["n_true"]]] for t in common])

    a, b = arrays(rows_a), arrays(rows_b)
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(common), size=(n_boot, len(common)))
    delta = _micro_f1(b[idx].sum(axis=1)) - _micro_f1(a[idx].sum(axis=1))
    return {
        "n_tracks": len(common),
        "f1_base": float(_micro_f1(a.sum(axis=0))),
        "f1_other": float(_micro_f1(b.sum(axis=0))),
        "delta": float(_micro_f1(b.sum(axis=0)) - _micro_f1(a.sum(axis=0))),
        "delta_ci95": [float(np.percentile(delta, 2.5)), float(np.percentile(delta, 97.5))],
        "p_other_better": float(np.mean(delta > 0)),
    }


# ---------------------------------------------------------------- OOF files and the protocol


def write_oof(path: Path, rows: Iterable[OofRow]) -> None:
    """Write prediction rows as JSON lines, replacing the file atomically."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            cues = [{"bar": c.bar, "pos_ms": c.pos_ms, "name": c.name, "score": c.score} for c in row.cues]
            fh.write(json.dumps({"track_id": row.track_id, "fold": row.fold, "cues": cues}, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def read_oof(path: Path) -> list[OofRow]:
    rows = []
    with Path(path).open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                data = json.loads(line)
                cues = [PredCue(c["pos_ms"], c.get("name") or "", c.get("bar"), c.get("score")) for c in data["cues"]]
                rows.append(OofRow(data["track_id"], int(data["fold"]), cues))
    return rows


def evaluate_oof(
    path: Path,
    dataset: Dataset,
    *,
    name: str | None = None,
    track_ids: Iterable[str] | None = None,
    report_dir: Path | None = REPORTS_DIR,
    n_boot: int = N_BOOTSTRAP,
) -> dict:
    """Score a CV prediction file against the index and the folds; write JSON + German text report.

    Rows must carry the track's fold from folds.json and appear once each. A file with any
    locked-test row is refused (LockedTestError): only evaluate_locked_test scores those.
    track_ids restricts scoring to a subset (e.g. to compare with a model of lower coverage).
    report_dir=None skips writing.
    """
    path = Path(path)
    rows = _checked_rows(path, dataset)
    if any(r.fold == TEST_FOLD for r in rows):
        raise LockedTestError(f"{path} holds locked-test predictions; only evaluate_locked_test may score them")
    expected = dataset.cv_ids()
    if track_ids is not None:
        subset = set(track_ids)
        rows = [r for r in rows if r.track_id in subset]
        expected = [t for t in expected if t in subset]
    return _score_rows(rows, dataset, path, "cv", expected, name, report_dir, n_boot, final=False)


def _checked_rows(path: Path, dataset: Dataset) -> list[OofRow]:
    rows = read_oof(path)
    seen = Counter(r.track_id for r in rows)
    if dupes := [t for t, n in seen.items() if n > 1]:
        raise ValueError(f"{path}: {len(dupes)} tracks appear more than once, e.g. {dupes[:3]}")
    for row in rows:
        if row.fold != dataset.fold_of(row.track_id):
            raise ValueError(f"{path}: {row.track_id} has fold {row.fold}, folds.json says {dataset.fold_of(row.track_id)}")
    return rows


def _score_rows(
    rows: list[OofRow],
    dataset: Dataset,
    path: Path,
    split: str,
    expected: Sequence[str],
    name: str | None,
    report_dir: Path | None,
    n_boot: int,
    *,
    final: bool,
) -> dict:
    ids = [r.track_id for r in rows]
    report = evaluate(
        {r.track_id: r.cues for r in rows},
        {tid: dataset.record(tid, final=final) for tid in ids},
        bar_ranges={tid: dataset.bar_range(tid, final=final) for tid in ids},
        fold_of={r.track_id: r.fold for r in rows},
        final=final,
        n_boot=n_boot,
    )
    name = name or path.parent.name
    report = {
        "name": name,
        "split": split,
        "source": path.as_posix(),
        "created": datetime.now().isoformat(timespec="seconds"),
        "coverage": {"scored": len(rows), "expected": len(expected), "share": _ratio(len(rows), len(expected))},
        **report,
    }
    if report_dir is not None:
        write_report(report, Path(report_dir) / f"{name}_{split}")
    return report


def write_report(report: dict, stem: Path) -> None:
    """stem.json (full report) and stem.txt (German summary)."""
    stem.parent.mkdir(parents=True, exist_ok=True)
    stem.with_suffix(".json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    stem.with_suffix(".txt").write_text(summary_text(report), encoding="utf-8")


def evaluate_locked_test(
    paths: Sequence[Path],
    dataset: Dataset,
    *,
    final: bool = False,
    allow_repeat: bool = False,
    ledger: Path = LOCKED_TEST_LEDGER,
    report_dir: Path | None = REPORTS_DIR,
) -> list[dict]:
    """The one final evaluation: score every given test.jsonl and record the use in the ledger.

    The files are checked first; the ledger entry is appended before anything is scored or
    written, so a run that fails halfway also counts as a use.
    """
    if not final:
        raise LockedTestError("the locked test set is evaluated only with final=True, once, at the very end")
    ledger = Path(ledger)
    used_before = ledger.exists() and bool(ledger.read_text(encoding="utf-8").strip())
    if used_before and not allow_repeat:
        raise LockedTestError(f"the locked test set was already evaluated (see {ledger}); allow_repeat=True overrides")
    loaded = [(Path(p), _checked_rows(Path(p), dataset)) for p in paths]
    for path, rows in loaded:
        if {r.fold for r in rows} != {TEST_FOLD}:
            raise ValueError(f"{path} must hold locked-test predictions only")
    _append_ledger(ledger, {"event": "start", "repeat": used_before, "sources": [p.as_posix() for p, _ in loaded]})
    expected = dataset.ids(TEST_FOLD, final=True)
    reports = [_score_rows(rows, dataset, p, "locked_test", expected, None, report_dir, N_BOOTSTRAP, final=True)
               for p, rows in loaded]
    results = [{"source": r["source"], "f1": r["exact"]["f1"], "n_tracks": r["n_tracks"]} for r in reports]
    _append_ledger(ledger, {"event": "result", "results": results})
    return reports


def _append_ledger(ledger: Path, entry: dict) -> None:
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with ledger.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"time": datetime.now().isoformat(timespec="seconds"), **entry}, ensure_ascii=False) + "\n")
        fh.flush()
        os.fsync(fh.fileno())


def run_cv(
    name: str,
    make_model: Callable[[int], CueModel],
    dataset: Dataset,
    *,
    features: bool = True,
    folds: Sequence[int] = CV_FOLDS,
    out_dir: Path = EXPERIMENTS_DIR,
    resume: bool = True,
    log: Callable[[str], None] = print,
) -> Path:
    """Fit on the other CV folds, predict each held-out fold, write experiments/<name>/oof.jsonl.

    make_model(f) returns a fresh model for held-out fold f. With features=True only tracks
    with a feature cache file take part (coverage goes to run.json). Each fold is written to
    its own part file as soon as it is done. resume=True reuses a part file only when its
    fold fingerprint (model class, constructor state and source, dataset code, training and
    held-out records) matches the current run and the file covers every held-out track
    that takes part now; otherwise the fold is computed again.
    """
    exp_dir = Path(out_dir) / name
    exp_dir.mkdir(parents=True, exist_ok=True)
    run_path = exp_dir / "run.json"
    previous = json.loads(run_path.read_text(encoding="utf-8"))["coverage"] if resume and run_path.exists() else {}
    coverage = {}
    for fold in folds:
        part = exp_dir / f"oof_fold{fold}.jsonl"
        heldout = dataset.ids(fold)
        train_ids = dataset.train_ids(fold)
        if set(train_ids) & set(heldout):
            raise RuntimeError(f"fold {fold}: training and held-out tracks overlap")
        take_part = [tid for tid in heldout if not features or dataset.has_features(tid)]
        train_part = [tid for tid in train_ids if not features or dataset.has_features(tid)]
        model = make_model(fold)
        fingerprint = _fold_fingerprint(model, dataset, features, train_part, take_part)
        old = previous.get(str(fold), {})
        if resume and part.exists():
            if old.get("fingerprint") == fingerprint and [r.track_id for r in read_oof(part)] == take_part:
                log(f"Fold {fold}: bereits vorhanden und aktuell, übersprungen ({part.name})")
                coverage[str(fold)] = old
                continue
            log(f"Fold {fold}: vorhandene Vorhersagen passen nicht zum aktuellen Lauf"
                " (Modell, Code, Daten oder Feature-Abdeckung geändert) – wird neu berechnet")
        train = list(dataset.iter_tracks(train_part, features=features))
        log(f"Fold {fold}: trainiere auf {len(train)} Tracks …")
        model.fit(train)
        rows = [OofRow(tid, fold, list(model.predict(dataset.load_input(tid, features=features)))) for tid in take_part]
        write_oof(part, rows)
        params = getattr(model, "params", None)
        coverage[str(fold)] = {
            "train": len(train),
            "train_ids": len(train_ids),
            "heldout": len(heldout),
            "predicted": len(rows),
            "params": asdict(params) if is_dataclass(params) else None,
            "fingerprint": fingerprint,
        }
        log(f"Fold {fold}: {len(rows)} von {len(heldout)} Tracks vorhergesagt; Parameter {coverage[str(fold)]['params']}")
    combined = [row for fold in folds for row in read_oof(exp_dir / f"oof_fold{fold}.jsonl")]
    write_oof(exp_dir / "oof.jsonl", combined)
    run_path.write_text(
        json.dumps({"name": name, "features": features, "folds": list(folds), "coverage": coverage}, indent=1),
        encoding="utf-8",
    )
    return exp_dir / "oof.jsonl"


def _fold_fingerprint(
    model: CueModel, dataset: Dataset, features: bool, train_ids: Sequence[str], heldout_ids: Sequence[str]
) -> str:
    """Hash of everything a fold's out-of-fold predictions depend on (see run_cv)."""
    digest = hashlib.sha256()
    model_type = type(model)
    for source in (inspect.getsourcefile(model_type), inspect.getsourcefile(dataset_module)):
        digest.update(Path(source).read_bytes())
    digest.update(f"{model_type.__module__}.{model_type.__qualname__}|{vars(model)!r}|{features}".encode())
    for group in (train_ids, heldout_ids):
        digest.update(b"|")
        for tid in group:
            digest.update(dataset.records[tid].to_json().encode())
            if features:
                stat = os.stat(dataset_module.features_path(tid, dataset.features_dir))
                digest.update(f"{stat.st_size}:{stat.st_mtime_ns}".encode())
    return digest.hexdigest()[:20]


def run_final(
    name: str,
    make_model: Callable[[int], CueModel],
    dataset: Dataset,
    *,
    final: bool = False,
    features: bool = True,
    out_dir: Path = EXPERIMENTS_DIR,
) -> Path:
    """Fit on all CV folds and predict the locked test set into experiments/<name>/test.jsonl."""
    if not final:
        raise LockedTestError("predicting the locked test set needs final=True")
    model = make_model(TEST_FOLD)
    model.fit(list(dataset.iter_tracks(dataset.cv_ids(), features=features)))
    rows = [
        OofRow(tid, TEST_FOLD, list(model.predict(dataset.load_input(tid, final=True, features=features))))
        for tid in dataset.ids(TEST_FOLD, final=True)
        if not features or dataset.has_features(tid)
    ]
    path = Path(out_dir) / name / "test.jsonl"
    write_oof(path, rows)
    return path


# ---------------------------------------------------------------- German summary


def summary_text(report: dict) -> str:
    """Short German summary of a report."""
    split = "Locked-Test-Set" if report.get("split") == "locked_test" else "Kreuzvalidierung (Out-of-Fold)"
    lines = [f"Auswertung: {report.get('name', '?')} – {split}"]
    if cov := report.get("coverage"):
        lines.append(f"Tracks: {cov['scored']} von {cov['expected']} (Abdeckung {_pct(cov['share'])})")
    lines.append(
        f"Cues: {report['n_pred']} vorhergesagt, {report['n_true']} echt"
        f" (davon auf Taktlinie erreichbar: {report['n_true_reachable']}, Recall-Obergrenze {_pct(report['recall_ceiling'])})"
    )
    labels = {"exact": "Exakt (±60 ms)", "pm1bar": "±1 Takt (nur Vergleich)", "pm4bar": "±4 Takte (nur Vergleich)"}
    for key, label in labels.items():
        m = report[key]
        ci = f" (95-%-KI {_num(report['f1_ci95'][0])}–{_num(report['f1_ci95'][1])})" if key == "exact" else ""
        lines.append(f"{label}: Precision {_num(m['precision'])} | Recall {_num(m['recall'])} | F1 {_num(m['f1'])}{ci}")
    lines.append(f"Mittlerer F1 pro Track (exakt): {_num(report['mean_track_f1']['exact'])}")
    if per_fold := report.get("per_fold"):
        lines.append("F1 pro Fold: " + ", ".join(f"{f}: {_num(m['f1'])}" for f, m in per_fold.items()))
    lines.append(
        "F1 pro Genre-Cluster: "
        + ", ".join(f"{c} {_num(m['f1'])} (n={m['n_tracks']})" for c, m in report["per_cluster"].items())
    )
    lines.append(
        "Recall pro echter Klasse (Position / mit Name): "
        + ", ".join(
            f"{c} {_num(m['recall'])}/{_num(m['recall_named'])} (n={m['n']})"
            for c, m in report["recall_per_true_class"].items()
        )
    )
    lines.append(
        "Precision pro vorhergesagter Klasse (Position / mit Name): "
        + ", ".join(
            f"{c} {_num(m['precision'])}/{_num(m['precision_named'])} (n={m['n']})"
            for c, m in report["precision_per_pred_class"].items()
        )
    )
    acc = report["name_accuracy"]
    lines.append(f"Namensgenauigkeit auf exakten Treffern: {_pct(acc['accuracy'])} ({acc['correct']} von {acc['n_hits']})")
    lines.append(
        "Anzahl vorhergesagt minus echt: " + ", ".join(f"{k}: {v}" for k, v in report["count_diff"].items())
    )
    perfect = report["perfect_tracks"]
    lines.append(
        f"Perfekte Tracks: {_pct(perfect['positions'])} (Positionen), {_pct(perfect['positions_and_names'])} (mit Namen)"
    )
    if report["tracks_over_8_predictions"]:
        lines.append(f"Achtung: {report['tracks_over_8_predictions']} Tracks mit mehr als 8 Cues (Serato hat 8 Slots)")
    if report["n_pred_off_bar"]:
        lines.append(f"Achtung: {report['n_pred_off_bar']} vorhergesagte Cues liegen nicht auf einer Taktlinie (zählen als falsch)")
    top = sorted(report["fp_bar_offset"].items(), key=lambda kv: -kv[1])[:8]
    lines.append("Häufigster Versatz falscher Cues zum nächsten echten Cue (Takte): " + ", ".join(f"{k}: {v}" for k, v in top))
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- helpers


def _as_pred_cues(cues: Sequence[PredCue | tuple[float, str]]) -> list[PredCue]:
    return [c if isinstance(c, PredCue) else PredCue(float(c[0]), c[1]) for c in cues]


def _bar_length_ms(grid: Grid, t_ms: np.ndarray) -> np.ndarray:
    """Length of the bar containing each time, in ms."""
    if t_ms.size == 0:
        return t_ms
    bar = np.floor(np.atleast_1d(grid.beat_index(t_ms / 1000.0)) / BEATS_PER_BAR)
    return (np.atleast_1d(grid.bar_time(bar + 1)) - np.atleast_1d(grid.bar_time(bar))) * 1000.0


def _f1(hits: int, n_pred: int, n_true: int) -> float:
    return 2 * hits / (n_pred + n_true) if n_pred + n_true else 1.0


def _micro_f1(totals: np.ndarray) -> np.ndarray:
    """F1 from [..., (hits, n_pred, n_true)] sums."""
    denom = totals[..., 1] + totals[..., 2]
    return np.where(denom > 0, 2 * totals[..., 0] / np.maximum(denom, 1), 1.0)


def _prf(hits: int, n_pred: int, n_true: int) -> dict:
    return {
        "hits": hits,
        "precision": _ratio(hits, n_pred),
        "recall": _ratio(hits, n_true),
        "f1": _f1(hits, n_pred, n_true),
    }


def _totals(scores: Sequence[TrackScore]) -> tuple[int, int, int]:
    return sum(s.hits["exact"] for s in scores), sum(s.n_pred for s in scores), sum(s.n_true for s in scores)


def _bootstrap_ci(scores: Sequence[TrackScore], n_boot: int, seed: int) -> list[float | None]:
    if not scores or n_boot <= 0:
        return [None, None]
    totals = np.array([[s.hits["exact"], s.n_pred, s.n_true] for s in scores])
    idx = np.random.default_rng(seed).integers(0, len(scores), size=(n_boot, len(scores)))
    f1 = _micro_f1(totals[idx].sum(axis=1))
    return [float(np.percentile(f1, 2.5)), float(np.percentile(f1, 97.5))]


def _per_true_class(scores: Sequence[TrackScore]) -> dict:
    out = {}
    for cls in CUE_CLASSES:
        matches = [p for s in scores for t, p in zip(s.true_cls, s.true_match_cls) if t == cls]
        hits = sum(p is not None for p in matches)
        named = sum(p == cls for p in matches)
        out[cls] = {"n": len(matches), "hits": hits, "recall": _ratio(hits, len(matches)), "recall_named": _ratio(named, len(matches))}
    return out


def _per_pred_class(scores: Sequence[TrackScore]) -> dict:
    out = {}
    for cls in CUE_CLASSES:
        n = sum(c == cls for s in scores for c in s.pred_cls)
        hits = sum(hit for s in scores for c, hit in zip(s.pred_cls, s.pred_hit) if c == cls)
        named = sum(t == p == cls for s in scores for t, p in s.name_pairs)
        out[cls] = {"n": n, "hits": hits, "precision": _ratio(hits, n), "precision_named": _ratio(named, n)}
    return out


def _offset_histogram(offsets: Iterable[int]) -> dict[str, int]:
    counts = Counter(
        f"<-{FP_OFFSET_CLIP}" if o < -FP_OFFSET_CLIP else f">{FP_OFFSET_CLIP}" if o > FP_OFFSET_CLIP else str(o)
        for o in offsets
    )
    return dict(sorted(counts.items(), key=lambda kv: _offset_sort_key(kv[0])))


def _offset_sort_key(key: str) -> float:
    if key.startswith("<"):
        return -math.inf
    if key.startswith(">"):
        return math.inf
    return float(key)


def _group_by[T](items: Iterable[T], key: Callable[[T], object]) -> dict:
    groups: dict = defaultdict(list)
    for item in items:
        groups[key(item)].append(item)
    return groups


def _ratio(part: float, whole: float) -> float | None:
    return part / whole if whole else None


def _mean(values: Sequence[float]) -> float | None:
    return float(np.mean(values)) if values else None


def _num(value: float | None) -> str:
    return "–" if value is None else f"{value:.3f}".replace(".", ",")


def _pct(value: float | None) -> str:
    return "–" if value is None else f"{100 * value:.1f}".replace(".", ",") + " %"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Out-of-Fold-Vorhersagen (Kreuzvalidierung) auswerten.")
    parser.add_argument("oof", type=Path, help="Vorhersagedatei, z. B. experiments/<name>/oof.jsonl")
    parser.add_argument("--name", default=None, help="Name des Berichts (Standard: Ordnername)")
    args = parser.parse_args(argv)
    report = evaluate_oof(args.oof, Dataset(), name=args.name)
    print(summary_text(report), end="")
    print(f"Bericht geschrieben: {(REPORTS_DIR / (report['name'] + '_cv')).as_posix()}.json/.txt")


if __name__ == "__main__":
    main()
