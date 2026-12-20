"""Decoder: per-bar class probabilities (autocue.probs) -> the cues of a track.

RULES (from the library: "last 24" sits 8 bars after "last 32" in 98 % of the tracks that
have both, "last 16" 16 bars after it in 99 %; two cues are closer than 4 bars in 0.3 % of
all neighbouring pairs)
1. Anchor: the "last 32" bar a maximises p32[a] + joint * (p24[a + 8] + p16[a + 16]). It is
   set when p32[a] >= t_last32. Only that bar is tested: when it fails, no "last 32" is set,
   even if another bar has p32 >= t_last32 (falling back to the best p32 bar changed the CV
   exact F1 by -0.0003 to +0.0001 across gbm, crnn, structnet, endcue and the ensemble).
2. "last 24" is set on a + 8 when p24 there is >= t_last24, "last 16" on a + 16 when p16
   there is >= t_last16. Without an anchor each of the two may be set on its own best bar.
3. Unnamed cues: bars in descending order of p0 while p0 >= t_cue, each at least min_gap
   bars away from every cue already chosen, until max_cues cues are set.

END RULE (DecodeParams.end_rule; set by hand, never tuned)
- "model" (default, so every CV and evaluation number stays as it is): rules 1-3 as above.
- "never": decoded exactly as "model", then "last 24" and "last 16" are left out. "last 32"
  and the unnamed cues are the same as with "model": the bars of the dropped cues still keep
  unnamed cues min_gap away and their slots stay empty, so no unnamed cue takes the place of
  a dropped end cue.
- "always": both are set whenever "last 32" is set, on a + 8 and a + 16 when that bar is
  inside the track, whatever their probability; without "last 32" neither is set. The
  unnamed cues fill the remaining slots (max_cues counts the forced cues).
- "cluster": "always" for the genre clusters in end_rule_clusters, "model" for all others;
  needs the track's cluster (decode_track passes it).

TUNING AND PROTOCOL
The few parameters are tuned by coordinate descent on micro F1 over bar positions (equal to
the 60 ms metric for predictions on bar lines). decode_cv is cross-fitted: the parameters
used for CV fold f are tuned on the out-of-fold probabilities and labels of the other folds
only. Those out-of-fold probabilities come from models that were trained with fold f's labels,
a second-order path that cross-fitting does not close; it is bounded by the whole advantage of
tuning in-sample, 0.0006 to 0.0015 exact F1 for gbm, crnn, structnet and the ensemble. The
parameters tuned on all CV folds ("final") are stored for the locked test set and for
production. decode_test reads them and never looks at locked-test labels.
"""

import argparse
import json
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from autocue.dataset import CLASS_CUE_NAME, CLASS_ID, Dataset, LockedTestError, TrackInput, bar_labels, default_dataset
from autocue.evaluate import OofRow, PredCue, evaluate_oof, summary_text, write_oof
from autocue.folds import CV_FOLDS, TEST_FOLD
from autocue.grid import Grid
from autocue.library import GENRE_CLUSTERS
from autocue.paths import EXPERIMENTS_DIR, REPORTS_DIR
from autocue.probs import bar_index_of, check_probs, probs_path, read_probs

UNNAMED, LAST32, LAST24, LAST16 = (CLASS_ID[c] for c in ("none", "last32", "last24", "last16"))
LAST24_OFFSET = 8  # bars after the "last 32" cue
LAST16_OFFSET = 16
MAX_CUES = 8
PARAMS_FILE = "decode_params.json"
DEFAULTS_FILE = "decode_defaults.json"  # in autocue/resources (load_default_params)
TUNE_SWEEPS = 2
END_RULES = ("model", "never", "always", "cluster")  # see END RULE
END_RULE_CLUSTER_NAMES = (*GENRE_CLUSTERS, "other")  # what end_rule_clusters may list


@dataclass(frozen=True)
class DecodeParams:
    t_cue: float = 0.30
    min_gap: int = 4
    t_last32: float = 0.30
    t_last24: float = 0.40
    t_last16: float = 0.40
    joint: float = 0.5
    max_cues: int = MAX_CUES
    end_rule: str = "model"
    end_rule_clusters: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        # JSON (production.json, decode_params.json) gives the clusters back as a list.
        object.__setattr__(self, "end_rule_clusters", tuple(self.end_rule_clusters))
        if self.end_rule not in END_RULES:
            raise ValueError(f"end_rule must be one of {END_RULES}, got {self.end_rule!r}")
        if unknown := sorted(set(self.end_rule_clusters) - set(END_RULE_CLUSTER_NAMES)):
            raise ValueError(f"end_rule_clusters: unknown genre clusters {unknown}, known are {END_RULE_CLUSTER_NAMES}")


# Coordinate descent visits the fields in this order.
PARAM_GRID: dict[str, tuple[float, ...]] = {
    "t_last32": (0.02, 0.05, 0.10, 0.15, 0.20, 0.25, 0.30, 0.40, 0.50),
    "joint": (0.0, 0.5, 1.0, 1.5, 2.0),
    "t_last24": (0.10, 0.15, 0.20, 0.25, 0.30, 0.40, 0.50, 0.60),
    "t_last16": (0.10, 0.15, 0.20, 0.25, 0.30, 0.40, 0.50, 0.60),
    "min_gap": (1, 2, 4, 8),
    "t_cue": (0.10, 0.15, 0.20, 0.25, 0.30, 0.35, 0.40, 0.45, 0.50, 0.60),
}


@dataclass(frozen=True)
class Sample:
    """One labelled track for tuning: probabilities, the rows that carry a cue, the number of true
    cues and the genre cluster (only end_rule "cluster" reads it)."""

    probs: NDArray[np.float32]
    true_rows: frozenset[int]
    n_true: int
    cluster: str | None = None


def effective_end_rule(params: DecodeParams, cluster: str | None = None) -> str:
    """The end rule for a track of this genre cluster: "model", "never" or "always" (see END RULE)."""
    if params.end_rule != "cluster":
        return params.end_rule
    if cluster is None:
        raise ValueError("end_rule 'cluster' needs the genre cluster of the track")
    return "always" if cluster in params.end_rule_clusters else "model"


def decode_rows(
    p: NDArray[np.floating], params: DecodeParams = DecodeParams(), *, cluster: str | None = None
) -> list[tuple[int, int]]:
    """(row, class id) of the chosen cues, sorted by row; cluster is the track's genre cluster."""
    rule = effective_end_rule(params, cluster)
    picks = _named_rows(p, params, always=rule == "always")
    taken = [row for row, _ in picks]
    score = p[:, UNNAMED]
    candidates = np.flatnonzero(score >= params.t_cue)
    for row in candidates[np.argsort(-score[candidates], kind="stable")].tolist():
        if len(picks) >= params.max_cues:
            break
        if all(abs(row - other) >= params.min_gap for other in taken):
            picks.append((row, UNNAMED))
            taken.append(row)
    if rule == "never":  # after the unnamed cues: they come out exactly as with "model"
        picks = [(row, cls) for row, cls in picks if cls not in (LAST24, LAST16)]
    return sorted(picks)


def decode_cues(
    grid: Grid,
    bar_index: NDArray[np.integer],
    p: NDArray[np.floating],
    params: DecodeParams = DecodeParams(),
    *,
    cluster: str | None = None,
) -> list[PredCue]:
    """Cues at the bar lines of the chosen rows; score is the probability of the assigned class."""
    cues = []
    for row, cls in decode_rows(p, params, cluster=cluster):
        bar = int(bar_index[row])
        pos_ms = round(float(grid.bar_time(bar)) * 1000.0)
        cues.append(PredCue(pos_ms, CLASS_CUE_NAME[cls], bar, round(float(p[row, cls]), 4)))
    return cues


def decode_track(track: TrackInput, p: NDArray[np.floating], params: DecodeParams = DecodeParams()) -> list[PredCue]:
    if p.shape[0] != track.n_bars:
        raise ValueError(f"{track.track_id}: {p.shape[0]} probability rows for {track.n_bars} bars")
    return decode_cues(track.grid, track.bar_index, p, params, cluster=track.genre_cluster)


def micro_f1(samples: Sequence[Sample], params: DecodeParams) -> float:
    """Micro F1 over bar positions; a true cue that is on no bar row can never be hit."""
    hits = n_pred = n_true = 0
    for sample in samples:
        rows = decode_rows(sample.probs, params, cluster=sample.cluster)
        hits += sum(row in sample.true_rows for row, _ in rows)
        n_pred += len(rows)
        n_true += sample.n_true
    return 2.0 * hits / (n_pred + n_true) if n_pred + n_true else 0.0


def tune(samples: Sequence[Sample], start: DecodeParams = DecodeParams(), sweeps: int = TUNE_SWEEPS) -> DecodeParams:
    """Coordinate descent over PARAM_GRID; a value replaces the current one only if it is strictly better."""
    params, best = start, micro_f1(samples, start)
    for _ in range(sweeps):
        improved = False
        for name, values in PARAM_GRID.items():
            for value in values:
                if value == getattr(params, name):
                    continue
                candidate = replace(params, **{name: value})
                score = micro_f1(samples, candidate)
                if score > best + 1e-9:
                    params, best, improved = candidate, score, True
        if not improved:
            break
    return params


def load_samples(probs: Mapping[str, NDArray[np.floating]], dataset: Dataset) -> list[Sample]:
    """Tuning samples of labelled CV tracks (the caller is responsible for the fold protocol)."""
    samples = []
    for tid, p in probs.items():
        record = dataset.record(tid)
        y_cue, _, _ = bar_labels(record.cues, bar_index_of(tid, dataset))
        true_rows = frozenset(np.flatnonzero(y_cue).tolist())
        samples.append(Sample(np.asarray(p, dtype=np.float32), true_rows, len(record.cues), record.genre_cluster))
    return samples


def decode_cv(
    name: str,
    dataset: Dataset | None = None,
    *,
    out_dir: Path = EXPERIMENTS_DIR,
    report_dir: Path | None = REPORTS_DIR,
    log: Callable[[str], None] = print,
) -> dict:
    """Cross-fitted decoding of experiments/<name>/probs/fold*.npz -> oof.jsonl, report, decode_params.json."""
    dataset = dataset or default_dataset()
    probs = {}
    for fold in CV_FOLDS:
        probs[fold] = read_probs(probs_path(name, fold, out_dir))
        check_probs(probs[fold], dataset, fold)
    samples = {fold: load_samples(probs[fold], dataset) for fold in CV_FOLDS}
    fold_params = {}
    rows = []
    for fold in CV_FOLDS:
        params = tune([s for other in CV_FOLDS if other != fold for s in samples[other]])
        fold_params[str(fold)] = asdict(params)
        log(f"Fold {fold}: Decoder-Parameter {asdict(params)}")
        for tid, p in probs[fold].items():
            record = dataset.record(tid)
            cues = decode_cues(record.beat_grid(), bar_index_of(tid, dataset), p, params, cluster=record.genre_cluster)
            rows.append(OofRow(tid, fold, cues))
    exp_dir = Path(out_dir) / name
    oof_path = exp_dir / "oof.jsonl"
    write_oof(oof_path, rows)
    final_params = tune([s for fold in CV_FOLDS for s in samples[fold]])
    (exp_dir / PARAMS_FILE).write_text(
        json.dumps({"folds": fold_params, "final": asdict(final_params)}, indent=1), encoding="utf-8"
    )
    return evaluate_oof(oof_path, dataset, name=name, report_dir=report_dir)


def load_default_params() -> DecodeParams:
    """The decoder parameters shipped with autocue (resources/decode_defaults.json, "params").

    They are the "final" values that decode_cv tuned for the factory model (its
    experiments/ensemble/decode_params.json lies in that model's data root, not in this folder);
    models built on other computers decode with them, untuned.
    """
    data = json.loads((Path(__file__).parent / "resources" / DEFAULTS_FILE).read_text(encoding="utf-8"))
    return DecodeParams(**data["params"])


def load_final_params(name: str, out_dir: Path = EXPERIMENTS_DIR) -> DecodeParams:
    """The parameters tuned on all CV folds by decode_cv (experiments/ below the data root)."""
    data = json.loads((Path(out_dir) / name / PARAMS_FILE).read_text(encoding="utf-8"))
    return DecodeParams(**data["final"])


def decode_test(name: str, dataset: Dataset | None = None, *, final: bool = False, out_dir: Path = EXPERIMENTS_DIR) -> Path:
    """Decode probs/test.npz with the stored final parameters into experiments/<name>/test.jsonl (not scored here)."""
    if not final:
        raise LockedTestError("decoding the locked test set needs final=True")
    dataset = dataset or default_dataset()
    probs = read_probs(probs_path(name, TEST_FOLD, out_dir))
    check_probs(probs, dataset, TEST_FOLD, final=True)
    params = load_final_params(name, out_dir)
    rows = []
    for tid, p in probs.items():
        record = dataset.record(tid, final=True)
        bar_index = bar_index_of(tid, dataset, final=True)
        rows.append(OofRow(tid, TEST_FOLD, decode_cues(record.beat_grid(), bar_index, p, params, cluster=record.genre_cluster)))
    path = Path(out_dir) / name / "test.jsonl"
    write_oof(path, rows)
    return path


def _named_rows(p: NDArray[np.floating], params: DecodeParams, *, always: bool = False) -> list[tuple[int, int]]:
    """Rules 1 and 2; always: "last 24" / "last 16" on every anchor, never without one (END RULE)."""
    n = p.shape[0]
    if n == 0:
        return []
    p32, p24, p16 = p[:, LAST32], p[:, LAST24], p[:, LAST16]
    support = np.zeros(n, dtype=np.float64)
    if n > LAST24_OFFSET:
        support[: n - LAST24_OFFSET] += p24[LAST24_OFFSET:]
    if n > LAST16_OFFSET:
        support[: n - LAST16_OFFSET] += p16[LAST16_OFFSET:]
    anchor = int(np.argmax(p32 + params.joint * support))
    picks = []
    if p32[anchor] >= params.t_last32:
        picks.append((anchor, LAST32))
        for column, offset, threshold in ((p24, LAST24_OFFSET, params.t_last24), (p16, LAST16_OFFSET, params.t_last16)):
            row = anchor + offset
            if row < n and (always or column[row] >= threshold):
                picks.append((row, LAST24 if column is p24 else LAST16))
    elif not always:
        for column, cls, threshold in ((p24, LAST24, params.t_last24), (p16, LAST16, params.t_last16)):
            row = int(np.argmax(column))
            if column[row] >= threshold and all(row != other for other, _ in picks):
                picks.append((row, cls))
    return picks


def main(argv: list[str] | None = None) -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # "±" and "–" in the summary, also in Git Bash on Windows
    parser = argparse.ArgumentParser(description="Wahrscheinlichkeiten eines Experiments zu Cues dekodieren und auswerten (CV).")
    parser.add_argument("name", help="Experimentname unter experiments/")
    args = parser.parse_args(argv)
    report = decode_cv(args.name)
    print(summary_text(report))


if __name__ == "__main__":
    main()
