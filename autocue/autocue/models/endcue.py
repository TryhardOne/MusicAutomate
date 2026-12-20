"""Specialist for the end-anchored cues "last 32", "last 24" and "last 16" (probability columns 1..3).

    model = EndCueModel()                  # default (best CV) configuration
    model.fit(train)                       # Sequence[TrackData] of the training folds
    p = model.predict_proba(track_input)   # [n_bars, 4]; column 0 (unnamed cues) stays 0
    model.save(path); EndCueModel.load(path)

python -m autocue.models.endcue [--name NAME] [--folds 0 1 2 3 4] [--neu] runs the cross-validation
of the default configuration (run_cv_probs + decode_cv) and prints the German summary.

THE RULE (measured on the CV folds): "last 32" counts back from the end of the music, not of
the file. The best single definition of that end is the bar after the last bar whose mean
power is within 10 dB of the loudest bar of the track: it lies exactly 32 bars after
"last 32" in 70 % of the tracks and 31..33 bars in 91 %. One bar more means the last loud
bar is a final hit (few loud sixteenths, a strong first one; 29 % of hardcore), one bar less
a fade the DJ still counts as music. The end of the file gives exactly 32 in 3 % only.
"last 24" / "last 16" sit 8 / 16 bars after "last 32"; whether they exist depends mostly on
the genre (techno 3 % / 7 %, house 61 % / 54 %). These analyses pooled all CV tracks, the
held-out folds included, and fixed design constants (LOUD_DROP_DB, END_DETAIL_BARS): a soft,
design-level reuse that fold-level CV does not capture. The endcue variants differ by at most
0.006 exact F1, so its effect is small; the locked test set is the clean check.

MODEL
1. Candidates: every bar starting 4..128 bars before the end of the file (config.candidate_tail).
2. "last 32": a gradient-boosting scorer over end-relative features (distance to several
   end-of-music estimates and to the file end, position in the grid and in the track's own
   phrase phase) and the audio around the candidate (loudness, low band, kick and high band
   before / after it, 8, 16 and 32 bars later, and per-bar level / step structure on the
   bars of config.detail_bars). Its logits are turned into a softmax over the candidates of
   the track; the temperature is fitted on an inner split by track (the last training fold
   in TrackData.fold), and the softmax is scaled by the share of labelled training tracks
   whose "last 32" is a candidate.
3. "last 24" / "last 16": two binary scorers trained on the true "last 32" bars give the
   probability that the cue exists 8 / 16 bars after a given anchor. The marginal of row
   a + 8 is P(last32 = a) * P(last24 | a), likewise for a + 16, so a row sums to at most 1.
"""

import argparse
import sys
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

import joblib
import numpy as np
from numpy.typing import NDArray
from scipy.optimize import minimize_scalar
from scipy.special import logsumexp
from sklearn.ensemble import HistGradientBoostingClassifier
from threadpoolctl import threadpool_limits

from autocue.dataset import CLASS_ID, TrackData, TrackInput, default_dataset
from autocue.folds import CV_FOLDS
from autocue.models import N_THREADS
from autocue.probs import N_PROB_CLASSES, probs_path, run_cv_probs

LAST32, LAST24, LAST16 = (CLASS_ID[c] for c in ("last32", "last24", "last16"))
OFFSETS = {LAST24: 8, LAST16: 16}  # bars after "last 32"
CLUSTERS = ("techno", "hardcore", "house", "dance", "other")
LOUD_DROP_DB = (6.0, 10.0, 15.0, 20.0)  # end of music: last bar within this of the loudest bar
LOW_DROP_DB = (10.0, 15.0)
KICK_SHARE = (0.3,)  # end of music: last bar whose kick strength exceeds this share of its 95th percentile
CONTRAST_WIDTHS = (1, 2, 4, 8, 16)
LOOKAHEAD = (8, 16, 32)  # audio contrasts also at these bars after the candidate
END_DETAIL_BARS = (30, 31, 32, 33, 34)  # bars after the candidate around the presumed end of the music
ANCHOR_DETAIL_BARS = (7, 8, 9, 15, 16, 17)  # bars after the candidate around "last 24" / "last 16"
FILL_DROP_DB = 10.0
EPS = 1e-10


@dataclass(frozen=True)
class EndCueConfig:
    candidate_tail: tuple[int, int] = (4, 128)  # candidates start 4..128 bars before the file end
    max_iter: int = 300
    learning_rate: float = 0.05
    max_leaf_nodes: int = 31
    min_samples_leaf: int = 20
    l2_regularization: float = 1.0
    exist_max_iter: int = 150
    calibrate: bool = True  # fit the softmax temperature on an inner split
    # bars after the candidate with per-bar level and step features: around the presumed end of the music
    # (fades, final hits) and around "last 24" / "last 16"
    detail_bars: tuple[int, ...] = END_DETAIL_BARS + ANCHOR_DETAIL_BARS
    phrase: bool = True  # candidate position relative to the track's dominant phrase phase


DEFAULT_CONFIG = EndCueConfig()


class EndCueModel:
    """autocue.probs.ProbModel for the last-N cues (see module docstring)."""

    def __init__(self, config: EndCueConfig = DEFAULT_CONFIG, seed: int = 0) -> None:
        self.config = config
        self.seed = seed
        self.scorer: HistGradientBoostingClassifier | None = None
        self.exist: dict[int, HistGradientBoostingClassifier | float] = {}
        self.temperature = 1.0
        self.coverage = 1.0

    # ------------------------------------------------------------ training

    def fit(self, train: Sequence[TrackData]) -> None:
        examples = [_Example.of(t, self.config) for t in train]
        examples = [e for e in examples if e.x.shape[0]]
        with threadpool_limits(N_THREADS):
            if self.config.calibrate:
                self.temperature = self._inner_temperature(examples)
            self.scorer = self._fit_scorer(examples)
            for cls in OFFSETS:
                self.exist[cls] = self._fit_exist(examples, cls)
        labelled = [e for e in examples if e.has_last32]
        self.coverage = sum(e.target is not None for e in labelled) / max(len(labelled), 1)

    def _fit_scorer(self, examples: Sequence["_Example"]) -> HistGradientBoostingClassifier:
        x = np.concatenate([e.x for e in examples])
        y = np.concatenate([e.y32 for e in examples])
        model = HistGradientBoostingClassifier(
            max_iter=self.config.max_iter,
            learning_rate=self.config.learning_rate,
            max_leaf_nodes=self.config.max_leaf_nodes,
            min_samples_leaf=self.config.min_samples_leaf,
            l2_regularization=self.config.l2_regularization,
            early_stopping=False,
            random_state=self.seed,
        )
        return model.fit(x, y)

    def _inner_temperature(self, examples: Sequence["_Example"]) -> float:
        """Softmax temperature that maximises the likelihood of the true candidate on an inner held-out fold."""
        folds = sorted({e.fold for e in examples})
        if len(folds) < 2:
            return 1.0
        inner = folds[-1]
        scorer = self._fit_scorer([e for e in examples if e.fold != inner])
        held = [e for e in examples if e.fold == inner and e.target is not None]
        logits = [_logit(scorer, e.x) for e in held]

        def nll(log_t: float) -> float:
            t = np.exp(log_t)
            return -sum(z[e.target] / t - logsumexp(z / t) for z, e in zip(logits, held, strict=True))

        return float(np.exp(minimize_scalar(nll, bounds=(-3.0, 3.0), method="bounded").x)) if held else 1.0

    def _fit_exist(self, examples: Sequence["_Example"], cls: int) -> HistGradientBoostingClassifier | float:
        """Scorer of P(cls exists | "last 32" on a candidate); a constant when training shows one outcome only."""
        anchored = [e for e in examples if e.target is not None]
        y = np.array([e.has_after(cls) for e in anchored], dtype=np.int8)
        if len(np.unique(y)) < 2:
            return float(y.mean()) if len(y) else 0.0
        x = np.stack([e.x[e.target] for e in anchored])
        model = HistGradientBoostingClassifier(
            max_iter=self.config.exist_max_iter,
            learning_rate=self.config.learning_rate,
            max_leaf_nodes=15,
            min_samples_leaf=20,
            l2_regularization=self.config.l2_regularization,
            early_stopping=False,
            random_state=self.seed,
        )
        return model.fit(x, y)

    # ------------------------------------------------------------ prediction

    def predict_proba(self, track: TrackInput) -> NDArray[np.float32]:
        if self.scorer is None:
            raise RuntimeError("EndCueModel ist nicht trainiert: erst fit() oder load()")
        n = track.n_bars
        p = np.zeros((n, N_PROB_CLASSES), dtype=np.float64)
        rows, x = candidate_features(track, self.config)
        if not len(rows):
            return p.astype(np.float32)
        with threadpool_limits(N_THREADS):
            z = _logit(self.scorer, x) / self.temperature
            p32 = self.coverage * np.exp(z - logsumexp(z))
            p[rows, LAST32] = p32
            for cls, offset in OFFSETS.items():
                exist = self.exist[cls]
                q = np.full(len(rows), exist) if isinstance(exist, float) else exist.predict_proba(x)[:, 1]
                inside = rows + offset < n
                p[rows[inside] + offset, cls] = p32[inside] * q[inside]
        return p.astype(np.float32)

    # ------------------------------------------------------------ persistence

    def save(self, path: Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        state = {
            "config": asdict(self.config),
            "seed": self.seed,
            "scorer": self.scorer,
            "exist": self.exist,
            "temperature": self.temperature,
            "coverage": self.coverage,
        }
        joblib.dump(state, path)

    @classmethod
    def load(cls, path: Path) -> "EndCueModel":
        state = joblib.load(Path(path))
        config = {k: tuple(v) if isinstance(v, list) else v for k, v in state["config"].items()}
        model = cls(EndCueConfig(**config), state["seed"])
        model.scorer, model.exist = state["scorer"], state["exist"]
        model.temperature, model.coverage = state["temperature"], state["coverage"]
        return model


@dataclass(frozen=True)
class _Example:
    """Candidate features of one training track and where its last-N cues are."""

    x: NDArray[np.float32]
    y32: NDArray[np.int8]
    target: int | None  # candidate index of the true "last 32", None when it is no candidate
    has_last32: bool
    fold: int
    named_rows: dict[int, int]  # class id -> row of the first cue of that class

    @classmethod
    def of(cls, track: TrackData, config: EndCueConfig) -> "_Example":
        rows, x = candidate_features(track.input, config)
        named = {}
        for cls_id in (LAST32, *OFFSETS):
            hit = np.flatnonzero((track.y_cue == 1) & (track.y_name == cls_id))
            if len(hit):
                named[cls_id] = int(hit[0])
        y32 = (rows == named[LAST32]).astype(np.int8) if LAST32 in named else np.zeros(len(rows), dtype=np.int8)
        target = int(np.flatnonzero(y32)[0]) if y32.any() else None
        return cls(x, y32, target, LAST32 in named, track.fold, named)

    def has_after(self, cls_id: int) -> bool:
        """Whether the track has cls_id exactly OFFSETS[cls_id] bars after its "last 32"."""
        return self.named_rows.get(cls_id) == self.named_rows[LAST32] + OFFSETS[cls_id]


def _logit(model: HistGradientBoostingClassifier, x: NDArray[np.float32]) -> NDArray[np.float64]:
    return np.asarray(model.decision_function(x), dtype=np.float64)


# ---------------------------------------------------------------- features


def bar_series(track: TrackInput) -> dict[str, NDArray[np.float64]]:
    """Per-bar loudness (dB below the loudest bar) and onset strength series of a track."""
    f = track.features
    if f is None:
        raise ValueError(f"{track.track_id}: keine Features im Cache, keine Vorhersage möglich")
    power = 10.0 ** (f.mel_mean.astype(np.float64) / 10.0)
    flux = f.flux.astype(np.float64)

    def level(lo: int, hi: int) -> NDArray[np.float64]:
        db = 10.0 * np.log10(power[:, :, lo:hi].mean(axis=(1, 2)) + EPS)
        return db - db.max()

    def scaled(x: NDArray[np.float64]) -> NDArray[np.float64]:
        return x / max(float(np.percentile(x, 95)), EPS)

    return {
        "tot": level(0, 32),
        "low": level(0, 2),
        "mid": level(2, 16),
        "high": level(16, 32),
        "kick": scaled(np.maximum(flux[:, ::4, 0].mean(axis=1) - flux[:, :, 0].mean(axis=1), 0.0)),
        "hiflux": scaled(flux[:, :, 2].mean(axis=1)),
    }


def step_series(track: TrackInput) -> dict[str, NDArray[np.float64]]:
    """Per-bar step structure: share of loud sixteenths and how much the first one stands out."""
    power = 10.0 ** (track.features.mel_mean.astype(np.float64) / 10.0)
    step_db = 10.0 * np.log10(power.mean(axis=2) + EPS)
    loud = step_db > float(np.percentile(step_db, 99)) - FILL_DROP_DB
    return {"fill": loud.mean(axis=1), "hit": step_db[:, 0] - step_db[:, 1:].mean(axis=1)}


def music_ends(series: dict[str, NDArray[np.float64]]) -> NDArray[np.float64]:
    """End-of-music estimates (row after the last bar above a level) and the file end."""
    n = len(series["tot"])

    def after_last(mask: NDArray[np.bool_]) -> float:
        hit = np.flatnonzero(mask)
        return float(hit[-1] + 1) if len(hit) else float(n)

    ends = [after_last(series["tot"] > -drop) for drop in LOUD_DROP_DB]
    ends += [after_last(series["low"] > -drop) for drop in LOW_DROP_DB]
    ends += [after_last(series["kick"] > share) for share in KICK_SHARE]
    return np.array([*ends, float(n)])


def music_start(series: dict[str, NDArray[np.float64]]) -> int:
    """First bar within 10 dB of the loudest bar (phrase reference at the start of the music)."""
    return int(np.argmax(series["tot"] > -10.0))


def phrase_phase(series: dict[str, NDArray[np.float64]], period: int) -> int:
    """Row phase (mod period) at which the bar-to-bar loudness and low-band steps of the track are largest."""
    jumps = sum(np.abs(np.diff(series[name], prepend=series[name][0])) for name in ("tot", "low"))
    return int(np.argmax([jumps[phase::period].mean() if len(jumps[phase::period]) else 0.0 for phase in range(period)]))


def contrast(x: NDArray[np.float64], w: int) -> NDArray[np.float64]:
    """Mean of the w bars from each row on minus the mean of the w bars before it (edge-clipped)."""
    n = len(x)
    c = np.concatenate([[0.0], np.cumsum(x)])
    idx = np.arange(n)
    hi, lo = np.minimum(idx + w, n), np.maximum(idx - w, 0)
    after = (c[hi] - c[idx]) / np.maximum(hi - idx, 1)
    before = np.where(idx > lo, (c[idx] - c[lo]) / np.maximum(idx - lo, 1), x[0])
    return after - before


def window_mean(x: NDArray[np.float64], start: NDArray[np.int64], length: int) -> NDArray[np.float64]:
    """Mean of x over [start, start + length) clipped to the track; the last value past the end."""
    n = len(x)
    c = np.concatenate([[0.0], np.cumsum(x)])
    lo = np.clip(start, 0, n - 1)
    hi = np.clip(start + length, lo + 1, n)
    return (c[hi] - c[lo]) / (hi - lo)


def candidate_rows(n_bars: int, config: EndCueConfig) -> NDArray[np.int64]:
    near, far = config.candidate_tail
    return np.arange(max(n_bars - far, 0), max(n_bars - near + 1, 0), dtype=np.int64)


def candidate_features(track: TrackInput, config: EndCueConfig) -> tuple[NDArray[np.int64], NDArray[np.float32]]:
    """Candidate rows of a track and their feature matrix (no labels involved)."""
    n = track.n_bars
    rows = candidate_rows(n, config)
    if not len(rows):
        return rows, np.zeros((0, 0), dtype=np.float32)
    series = bar_series(track)
    ends = music_ends(series)
    start = music_start(series)
    bars = track.bar_index[rows]
    bar_s = float(np.median(np.diff(track.bar_time))) if n > 1 else 2.0
    cols: list[NDArray[np.float64]] = [
        n - rows.astype(np.float64),
        *(end - rows for end in ends),
        *((ends[1] - rows) % m for m in (4, 8, 16)),
        *(bars % m for m in (4, 8, 16, 32)),
        *((rows - start) % m for m in (4, 8, 16, 32)),
        rows - start,
        np.full(len(rows), float(n)),
        np.full(len(rows), 240.0 / bar_s),
        np.full(len(rows), float(CLUSTERS.index(track.genre_cluster)) if track.genre_cluster in CLUSTERS else -1.0),
    ]
    for name, s in series.items():
        cols.append(s[rows])
        for w in CONTRAST_WIDTHS:
            cols.append(contrast(s, w)[rows])
        for ahead in LOOKAHEAD:
            shifted = np.minimum(rows + ahead, n - 1)
            cols.append(np.where(rows + ahead < n, contrast(s, 4)[shifted], 0.0))
            cols.append(window_mean(s, rows + ahead - 8, 8) - window_mean(s, rows, 8))
        cols.append(window_mean(s, rows, 32) - window_mean(s, rows - 32, 32))
    if config.phrase:
        cols += [(rows - phrase_phase(series, m)) % m for m in (4, 8, 16, 32)]
    if config.detail_bars:
        detail = {"tot": series["tot"], "low": series["low"], "kick": series["kick"], **step_series(track)}
        for k in config.detail_bars:
            inside = rows + k < n
            at = np.minimum(rows + k, n - 1)
            cols += [np.where(inside, s[at], np.nan) for s in detail.values()]
    # rank of the 4-bar loudness and low-band jump among the candidates of the track
    for name in ("tot", "low"):
        jump = contrast(series[name], 4)[rows]
        cols.append(np.argsort(np.argsort(jump)) / max(len(rows) - 1, 1))
    return rows, np.stack(cols, axis=1).astype(np.float32)


# ---------------------------------------------------------------- CLI


def main(argv: list[str] | None = None) -> None:
    from autocue.decode import decode_cv
    from autocue.evaluate import summary_text

    parser = argparse.ArgumentParser(description="End-Cue-Spezialist (last 32 / 24 / 16): Kreuzvalidierung und Auswertung.")
    parser.add_argument("--name", default="endcue", help="Experimentname unter experiments/ (Standard: endcue)")
    parser.add_argument("--folds", type=int, nargs="+", default=list(CV_FOLDS), help="CV-Folds (Standard: alle)")
    parser.add_argument("--neu", action="store_true", help="vorhandene Fold-Dateien neu berechnen")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    dataset = default_dataset()
    t0 = time.time()
    run_cv_probs(args.name, lambda fold: EndCueModel(), dataset, folds=args.folds, resume=not args.neu)
    print(f"Wahrscheinlichkeiten in {time.time() - t0:.0f} s berechnet")
    if all(probs_path(args.name, fold).exists() for fold in CV_FOLDS):
        print(summary_text(decode_cv(args.name, dataset)))
    else:
        print("Auswertung übersprungen: sie braucht die Wahrscheinlichkeiten aller fünf Folds")


if __name__ == "__main__":
    main()
