"""Engineered bar features + gradient boosting (scikit-learn HistGradientBoostingClassifier).

STAGE 1 describes every bar with 292 numbers computed from the feature cache alone:
- rhythm descriptors per bar: band levels, kick (low-band flux on the four beats against
  the off-beat steps), sub pump, off-beat bass, hi-hats, snare / clap on beats 2 and 4, a
  downbeat hit (crash), step spread, brightness and fill measures (pattern change against
  the previous bar and the bar four bars earlier);
- per-track normalisation: each descriptor as a robust z-score of its track, levels also
  in dB below the track's loud level;
- signed before/after contrasts of every descriptor over 1, 2, 4, 8 and 16 bars, a
  multi-dimensional novelty curve, its rank inside the track and local-maximum flags;
- context: key descriptors of the bars at +-1, 2, 4, 8, 16 and 32;
- position: bar index (mod 4, 8, 16, 32), rows from both ends, distance to the first and
  last loud bar and kick bar, and the track's own dominant phrase phase mod 8 / 16 / 32;
- segments: kick and loudness runs (length before and after, how many runs precede),
  how many earlier and later bars show a transition at least as strong (first drop
  against second drop) and whether the coming four bars were heard before (repetition).
Classes are mutually exclusive (no cue, unnamed cue, last32, last24, last16), so one
5-way classifier is fitted; most no-cue bars are dropped at random for speed and the kept
ones are weighted up, which keeps the probabilities calibrated in expectation.

STAGE 2 (optional) sees the stage-1 probabilities of the neighbouring bars (offsets up to
32 bars, window maxima, expected cue count before and after, ranks inside the track) next
to the position features and refits the same classifier. Its training inputs are
out-of-fold: inside fit() stage 1 is cross-fitted over groups of the training tracks' CV
folds (TrackData.fold), so stage 2 never learns from overconfident in-sample
probabilities. At prediction time stage 2 runs on each cross-fitted stage-1 model's
probabilities, as in training, and its outputs are averaged (stage2_per_model). Running it
once on the mean of the stage-1 models, which is flatter than anything stage 2 saw in
training, scored 0.772 (experiment gbm_s2); per model 0.777 (paired +0.0044, 95 % CI
+0.0014 to +0.0072). The experiments and reports named here lie in the author's data root
(experiments/, data/reports/), not in this folder.

    python -m autocue.models.gbm [--name gbm] [--folds 0 1 2 3 4] [--neu]

CV exact F1 of the default configuration: 0.777 (stage 1 alone: 0.769; data/reports/gbm_cv.txt).
"""

import argparse
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

import joblib
import numpy as np
from numpy.typing import NDArray
from sklearn.ensemble import HistGradientBoostingClassifier
from threadpoolctl import threadpool_limits

from autocue.dataset import Dataset, Features, TrackData, TrackInput
from autocue.decode import decode_cv
from autocue.evaluate import summary_text
from autocue.folds import CV_FOLDS
from autocue.models import N_THREADS
from autocue.paths import LOGS_DIR
from autocue.probs import N_PROB_CLASSES, probs_path, run_cv_probs

GENRES = ("techno", "hardcore", "house", "dance", "other")
BEAT_STEPS = [0, 4, 8, 12]
OFFBEAT8_STEPS = [2, 6, 10, 14]
OFFBEAT16_STEPS = [s for s in range(16) if s % 4]
BACKBEAT_STEPS = [4, 12]
DOWNBEAT_STEPS = [0, 8]
# Mel band ranges (Slaney, 30 Hz .. 11 kHz): sub ~30-230 Hz, bass ~30-430 Hz, ...
BANDS = {"sub": (0, 1), "bass": (0, 3), "lowmid": (3, 10), "mid": (10, 19), "high": (19, 26), "air": (26, 32)}
LEVELS = ("level", *(f"level_{b}" for b in BANDS))
POWER_FLOOR = 1e-10
CONTRAST_SCALES = (1, 2, 4, 8, 16)
CONTEXT_SHIFTS = (-32, -16, -8, -4, -2, -1, 1, 2, 4, 8, 16, 32)
CONTEXT_KEYS = ("level", "kick", "level_bass", "high_flux")
SECTION_KEYS = ("level", "kick", "bass_offbeat", "high_flux")
REPEAT_KEYS = (*LEVELS, "kick", "hat_offbeat", "snare")
NOVELTY_SCALES = (2, 4, 8, 16)
PHASE_PERIODS = (8, 16, 32)
LOUD_DROPS_DB = (6.0, 12.0, 20.0)
LOUD_STATE_DB = 6.0
KICK_STATE_SHARE = 0.4  # kick present: kick descriptor above this share of its 95th percentile
STRONGER_SHARE = 0.8  # "at least as strong" transition: within this share of the bar's own
STRONGER_MIN_GAP = 4
REPEAT_MIN_GAP = 8
PAD = 32  # rows of padding (the track minimum, i.e. silence) beyond both ends
STAGE2_SHIFTS = (-32, -24, -16, -8, -4, -2, -1, 1, 2, 4, 8, 16, 24, 32)
STAGE2_WINDOWS = (8, 16, 32)
STAGE2_BASE_PREFIXES = ("pos_", "seg_", "genre", "nov_")


@dataclass(frozen=True)
class GbmConfig:
    max_iter: int = 300
    learning_rate: float = 0.08
    max_leaf_nodes: int = 63
    min_samples_leaf: int = 40
    l2_regularization: float = 1.0
    max_features: float = 0.5  # share of features each split considers
    neg_rate: float = 0.3  # share of no-cue bars kept for training (weighted by 1 / neg_rate)
    stage2: bool = True
    stage2_max_iter: int = 200
    stage2_learning_rate: float = 0.06
    inner_splits: int = 2  # cross-fit groups of the training tracks for stage-2 inputs
    # stage 2 on each cross-fitted stage-1 model's probabilities, outputs averaged (as in
    # training, where stage 2 sees one model's probabilities), instead of on their mean
    stage2_per_model: bool = True


# ---------------------------------------------------------------- stage-1 features


def _db(power: NDArray[np.floating]) -> NDArray[np.float64]:
    return 10.0 * np.log10(np.asarray(power, dtype=np.float64) + POWER_FLOOR)


def descriptors(features: Features) -> dict[str, NDArray[np.float64]]:
    """Per-bar rhythm and timbre descriptors (one value per bar row each)."""
    mel = features.mel_mean.astype(np.float32)
    power = np.power(10.0, mel / 10.0)
    flux = features.flux.astype(np.float32)
    d = {"level": _db(power.mean(axis=(1, 2)))}
    for name, (lo, hi) in BANDS.items():
        d[f"level_{name}"] = _db(power[:, :, lo:hi].mean(axis=(1, 2)))
    low_on_beat = flux[:, BEAT_STEPS, 0].mean(axis=1)
    d["kick"] = (low_on_beat - flux[:, OFFBEAT16_STEPS, 0].mean(axis=1)).astype(np.float64)
    d["kick_onset"] = low_on_beat.astype(np.float64)
    d["sub_pump"] = _db(power[:, BEAT_STEPS, 0:2].mean(axis=(1, 2))) - _db(power[:, OFFBEAT8_STEPS, 0:2].mean(axis=(1, 2)))
    d["bass_offbeat"] = _db(power[:, OFFBEAT8_STEPS, 0:3].mean(axis=(1, 2)))
    d["hat_offbeat"] = flux[:, OFFBEAT8_STEPS, 2].mean(axis=1).astype(np.float64)
    d["high_flux"] = flux[:, :, 2].mean(axis=1).astype(np.float64)
    d["mid_flux"] = flux[:, :, 1].mean(axis=1).astype(np.float64)
    d["snare"] = (flux[:, BACKBEAT_STEPS, 1].mean(axis=1) - flux[:, DOWNBEAT_STEPS, 1].mean(axis=1)).astype(np.float64)
    d["downbeat_hit"] = (flux[:, 0, :].sum(axis=1) - flux.sum(axis=2).mean(axis=1)).astype(np.float64)
    d["step_spread"] = _db(power.mean(axis=2)).std(axis=1)
    d["peakiness"] = (features.mel_max.astype(np.float32) - mel).mean(axis=(1, 2)).astype(np.float64)
    spectrum = power.mean(axis=1)
    d["centroid"] = (spectrum * np.arange(spectrum.shape[1])).sum(axis=1) / (spectrum.sum(axis=1) + POWER_FLOOR)
    pattern = flux / (flux.mean(axis=(1, 2), keepdims=True) + 1e-3)
    for lag in (1, 4):
        change = np.zeros(len(pattern))
        if len(pattern) > lag:
            change[lag:] = np.abs(pattern[lag:] - pattern[:-lag]).mean(axis=(1, 2))
        d[f"fill_{lag}"] = change
    return d


def _robust_z(x: NDArray[np.float64]) -> NDArray[np.float64]:
    lo, med, hi = np.percentile(x, (10, 50, 90))
    return (x - med) / max(hi - lo, 1e-6)


def _pad(x: NDArray[np.float64]) -> NDArray[np.float64]:
    """x [n, k] with PAD rows of the column minimum (silence) on both sides."""
    fill = np.broadcast_to(x.min(axis=0), (PAD, x.shape[1]))
    return np.vstack([fill, x, fill])


def _window_means(padded: NDArray[np.float64], n: int, w: int) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Mean of the w rows before and of the w rows from each row on (padded input)."""
    csum = np.vstack([np.zeros((1, padded.shape[1])), np.cumsum(padded, axis=0)])
    i = np.arange(n) + PAD
    return (csum[i] - csum[i - w]) / w, (csum[i + w] - csum[i]) / w


def _shifted(padded: NDArray[np.float64], n: int, shift: int) -> NDArray[np.float64]:
    """Row i of the result is row i + shift of the unpadded array."""
    return padded[PAD + shift : PAD + shift + n]


def _rank(x: NDArray[np.float64]) -> NDArray[np.float64]:
    """Share of the track's bars below each value (0 .. 1)."""
    return np.argsort(np.argsort(x, kind="stable"), kind="stable") / max(len(x) - 1, 1)


def _is_local_max(x: NDArray[np.float64], radius: int) -> NDArray[np.float64]:
    padded = np.concatenate([np.full(radius, -np.inf), x, np.full(radius, -np.inf)])
    windows = np.lib.stride_tricks.sliding_window_view(padded, 2 * radius + 1)
    return (x >= windows.max(axis=1)).astype(np.float64)


def _runs(state: NDArray[np.bool_]) -> dict[str, NDArray[np.float64]]:
    """Run-length view of a boolean state per bar."""
    n = len(state)
    start = np.ones(n, dtype=bool)
    start[1:] = state[1:] != state[:-1]
    run_id = np.cumsum(start) - 1
    starts = np.flatnonzero(start)
    ends = np.append(starts[1:], n)
    rows = np.arange(n)
    onsets = start & state
    return {
        "on": state.astype(np.float64),
        "since": (rows - starts[run_id]).astype(np.float64),
        "until": (ends[run_id] - rows).astype(np.float64),
        "onset": onsets.astype(np.float64),
        "offset": (start & ~state & (rows > 0)).astype(np.float64),
        "onsets_before": (np.cumsum(onsets) - onsets).astype(np.float64),
        "onsets_total": np.full(n, float(onsets.sum())),
    }


def _stronger_counts(s: NDArray[np.float64]) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Earlier / later bars (at least STRONGER_MIN_GAP away) whose s reaches STRONGER_SHARE of the bar's s."""
    rows = np.arange(len(s))
    reach = s[None, :] >= STRONGER_SHARE * s[:, None]
    gap = rows[None, :] - rows[:, None]
    return (reach & (gap <= -STRONGER_MIN_GAP)).sum(axis=1).astype(np.float64), (
        reach & (gap >= STRONGER_MIN_GAP)
    ).sum(axis=1).astype(np.float64)


def _repetition(blocks: NDArray[np.float64]) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Smallest distance of each 4-bar block to an earlier / a later block REPEAT_MIN_GAP or more bars away."""
    dist = np.sqrt(((blocks[:, None, :] - blocks[None, :, :]) ** 2).mean(axis=2))
    rows = np.arange(len(blocks))
    gap = rows[None, :] - rows[:, None]
    earlier = np.where(gap <= -REPEAT_MIN_GAP, dist, np.inf).min(axis=1, initial=np.inf)
    later = np.where(gap >= REPEAT_MIN_GAP, dist, np.inf).min(axis=1, initial=np.inf)
    return np.where(np.isfinite(earlier), earlier, np.nan), np.where(np.isfinite(later), later, np.nan)


def _first_last(mask: NDArray[np.bool_], n: int) -> tuple[int, int]:
    hits = np.flatnonzero(mask)
    return (int(hits[0]), int(hits[-1])) if len(hits) else (0, n - 1)


def bar_features(track: TrackInput) -> tuple[list[str], NDArray[np.float32]]:
    """Feature names and the stage-1 matrix [n_bars, n_features] of a track (no labels involved)."""
    if track.features is None:
        raise ValueError(f"{track.track_id}: keine Features im Cache, keine Vorhersage möglich")
    n = track.n_bars
    cols: dict[str, NDArray[np.float64]] = {}
    desc = descriptors(track.features)
    names = list(desc)
    z = np.stack([_robust_z(desc[k]) for k in names], axis=1)
    zi = {k: i for i, k in enumerate(names)}
    for k in names:
        cols[f"z_{k}"] = z[:, zi[k]]
    for k in LEVELS:
        cols[f"loud_{k}"] = desc[k] - np.percentile(desc[k], 95)
    padded = _pad(z)
    means = {w: _window_means(padded, n, w) for w in sorted({*CONTRAST_SCALES, *NOVELTY_SCALES})}
    for w in CONTRAST_SCALES:
        before, after = means[w]
        for k in names:
            cols[f"c{w}_{k}"] = after[:, zi[k]] - before[:, zi[k]]
    for w in (4, 16):
        before, after = means[w]
        for k in SECTION_KEYS:
            cols[f"before{w}_{k}"] = before[:, zi[k]]
            cols[f"after{w}_{k}"] = after[:, zi[k]]
    novelty = {}
    for w in NOVELTY_SCALES:
        before, after = means[w]
        novelty[w] = np.sqrt(((after - before) ** 2).mean(axis=1))
        cols[f"nov_{w}"] = novelty[w]
    for w in (4, 8):
        cols[f"nov_rank{w}"] = _rank(novelty[w])
        for radius in (2, 4):
            cols[f"nov_max{w}_r{radius}"] = _is_local_max(novelty[w], radius)
    context = np.stack(
        [z[:, zi[k]] for k in CONTEXT_KEYS] + [cols["c4_level"], cols["c4_kick"], novelty[4]], axis=1
    )
    context_names = [*CONTEXT_KEYS, "c4_level", "c4_kick", "nov4"]
    context_padded = _pad(context)
    for shift in CONTEXT_SHIFTS:
        shifted = _shifted(context_padded, n, shift)
        for j, k in enumerate(context_names):
            cols[f"ctx{shift:+d}_{k}"] = shifted[:, j]
    _position(track, desc, novelty[4], cols)
    _segments(desc, cols)
    blocks = means[4][1][:, [zi[k] for k in REPEAT_KEYS]]
    cols["seg_repeat_earlier"], cols["seg_repeat_later"] = _repetition(blocks)
    genre = GENRES.index(track.genre_cluster) if track.genre_cluster in GENRES else np.nan
    cols["genre"] = np.full(n, genre)
    return list(cols), np.stack(list(cols.values()), axis=1).astype(np.float32)


def _position(track: TrackInput, desc: dict, novelty4: NDArray[np.float64], cols: dict) -> None:
    n = track.n_bars
    bars = track.bar_index.astype(np.int64)
    rows = np.arange(n, dtype=np.float64)
    cols["pos_bar"] = bars.astype(np.float64)
    for m in (4, 8, 16, 32):
        cols[f"pos_mod{m}"] = (bars % m).astype(np.float64)
    cols["pos_row"] = rows
    cols["pos_to_end"] = n - 1 - rows
    cols["pos_rel"] = rows / max(n - 1, 1)
    cols["pos_n_bars"] = np.full(n, float(n))
    bar_s = np.asarray(track.grid.bar_time(bars + 1), dtype=np.float64) - np.asarray(track.grid.bar_time(bars))
    cols["pos_bpm"] = 240.0 / np.maximum(bar_s, 1e-3)
    level = desc["level"]
    loud_ref = np.percentile(level, 90)
    for drop in LOUD_DROPS_DB:
        first, last = _first_last(level >= loud_ref - drop, n)
        cols[f"pos_from_loud{drop:.0f}"] = rows - first
        cols[f"pos_to_loud{drop:.0f}"] = last - rows
    first, last = _first_last(_kick_state(desc["kick"]), n)
    cols["pos_from_kick"] = rows - first
    cols["pos_to_kick"] = last - rows
    for m in PHASE_PERIODS:
        score = np.bincount(bars % m, weights=novelty4, minlength=m) / np.maximum(np.bincount(bars % m, minlength=m), 1)
        phase = int(np.argmax(score))
        cols[f"pos_phase{m}"] = ((bars - phase) % m).astype(np.float64)
        cols[f"pos_phase{m}_strength"] = np.full(n, score[phase] / (novelty4.mean() + 1e-9))


def _kick_state(kick: NDArray[np.float64]) -> NDArray[np.bool_]:
    return kick > KICK_STATE_SHARE * max(np.percentile(kick, 95), 1e-6)


def _segments(desc: dict, cols: dict) -> None:
    level = desc["level"]
    states = {"kick": _kick_state(desc["kick"]), "loud": level >= np.percentile(level, 90) - LOUD_STATE_DB}
    for name, state in states.items():
        for key, values in _runs(state).items():
            cols[f"seg_{name}_{key}"] = values
    for key in ("c4_kick", "c4_level", "nov_8"):
        earlier, later = _stronger_counts(cols[key])
        cols[f"seg_stronger_before_{key}"] = earlier
        cols[f"seg_stronger_after_{key}"] = later
    earlier, later = _stronger_counts(-cols["c4_level"])
    cols["seg_stronger_before_drop_level"] = earlier
    cols["seg_stronger_after_drop_level"] = later


# ---------------------------------------------------------------- stage-2 features


def stage2_features(p1: NDArray[np.floating], base: NDArray[np.float32], base_names: Sequence[str]) -> tuple[list[str], NDArray[np.float32]]:
    """Stage-1 probabilities of the bar and its surroundings next to the position / segment features."""
    n = len(p1)
    p = np.asarray(p1, dtype=np.float64)
    any_cue = p.sum(axis=1)
    cols: dict[str, NDArray[np.float64]] = {f"p1_{c}": p[:, c] for c in range(N_PROB_CLASSES)}
    cols["p1_any"] = any_cue
    padded = np.concatenate([np.zeros(PAD), any_cue, np.zeros(PAD)])
    named = np.vstack([np.zeros((PAD, N_PROB_CLASSES)), p, np.zeros((PAD, N_PROB_CLASSES))])
    for shift in STAGE2_SHIFTS:
        cols[f"p1_any{shift:+d}"] = padded[PAD + shift : PAD + shift + n]
    for shift in (-16, -8, 8, 16):
        for c in (1, 2, 3):
            cols[f"p1_{c}{shift:+d}"] = named[PAD + shift : PAD + shift + n, c]
    rows = np.arange(n)
    for w in STAGE2_WINDOWS:  # w <= PAD
        windows = np.lib.stride_tricks.sliding_window_view(padded, w).max(axis=1)
        cols[f"p1_max_before{w}"] = windows[PAD + rows - w]
        cols[f"p1_max_after{w}"] = windows[PAD + rows + 1]
    csum = np.cumsum(any_cue)
    cols["p1_sum_before"] = csum - any_cue
    cols["p1_sum_after"] = csum[-1] - csum
    cols["p1_rank_any"] = _rank(any_cue)
    cols["p1_rank_32"] = _rank(p[:, 1])
    cols["p1_rel_max"] = any_cue / (any_cue.max() + 1e-9)
    cols["p1_order_any"] = (n - 1) - np.argsort(np.argsort(any_cue, kind="stable"), kind="stable").astype(np.float64)
    keep = [j for j, name in enumerate(base_names) if name.startswith(STAGE2_BASE_PREFIXES)]
    names = list(cols) + [base_names[j] for j in keep]
    matrix = np.hstack([np.stack(list(cols.values()), axis=1), base[:, keep].astype(np.float64)])
    return names, matrix.astype(np.float32)


# ---------------------------------------------------------------- model


def labels(track: TrackData) -> NDArray[np.int64]:
    """0 no cue, 1 unnamed cue, 2 last32, 3 last24, 4 last16 per bar row."""
    return np.where(track.y_cue == 1, 1 + track.y_name.astype(np.int64), 0)


def _class_probs(model: HistGradientBoostingClassifier, x: NDArray[np.float32]) -> NDArray[np.float32]:
    """[n, 4] marginals of the cue classes (missing training classes stay 0)."""
    raw = model.predict_proba(x)
    out = np.zeros((len(x), N_PROB_CLASSES), dtype=np.float32)
    for j, cls in enumerate(model.classes_):
        if cls > 0:
            out[:, cls - 1] = raw[:, j]
    return out


class GbmModel:
    """Two-stage gradient boosting cue model (see module docstring); implements autocue.probs.ProbModel."""

    def __init__(self, config: GbmConfig = GbmConfig(), seed: int = 0) -> None:
        self.config = config
        self.seed = seed
        self.feature_names: list[str] = []
        self.stage1: list[HistGradientBoostingClassifier] = []  # one model, or the cross-fitted ones (averaged)
        self.stage2: HistGradientBoostingClassifier | None = None

    def fit(self, train: Sequence[TrackData]) -> None:
        with threadpool_limits(N_THREADS):
            self._fit(train)

    def _fit(self, train: Sequence[TrackData]) -> None:
        train = [t for t in train if t.input.features is not None]
        if not train:
            raise ValueError("keine Trainingstracks mit Features")
        feats = [bar_features(t.input) for t in train]
        self.feature_names = feats[0][0]
        xs = [x for _, x in feats]
        ys = [labels(t) for t in train]
        cfg = self.config
        self.stage2 = None
        if not cfg.stage2:
            self.stage1 = [self._fit_classifier(np.vstack(xs), np.concatenate(ys), cfg.max_iter, cfg.learning_rate, self.seed)]
            return
        # Cross-fitted stage 1: each model predicts the tracks it was not trained on (stage-2
        # inputs); at prediction time the models are averaged.
        groups = _inner_groups(train, cfg.inner_splits)
        oof: list[NDArray[np.float32] | None] = [None] * len(train)
        self.stage1 = []
        for g, group in enumerate(np.unique(groups)):
            inside = np.flatnonzero(groups != group)
            model = self._fit_classifier(
                np.vstack([xs[i] for i in inside]),
                np.concatenate([ys[i] for i in inside]),
                cfg.max_iter,
                cfg.learning_rate,
                self.seed + g,
            )
            self.stage1.append(model)
            for i in np.flatnonzero(groups == group):
                oof[i] = _class_probs(model, xs[i])
        second = [stage2_features(p, x, self.feature_names) for p, x in zip(oof, xs)]
        self.stage2 = self._fit_classifier(
            np.vstack([x for _, x in second]),
            np.concatenate(ys),
            self.config.stage2_max_iter,
            self.config.stage2_learning_rate,
            self.seed + 100,
        )

    def predict_proba(self, track: TrackInput) -> NDArray[np.float32]:
        if not self.stage1:
            raise RuntimeError("GbmModel ist nicht trainiert: erst fit() oder load()")
        _, x = bar_features(track)
        with threadpool_limits(N_THREADS):
            ps = [_class_probs(model, x) for model in self.stage1]
            if self.stage2 is None:
                return np.mean(ps, axis=0)
            if not self.config.stage2_per_model:
                ps = [np.mean(ps, axis=0)]
            return np.mean([_class_probs(self.stage2, stage2_features(p, x, self.feature_names)[1]) for p in ps], axis=0)

    def save(self, path: Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(
            {
                "config": asdict(self.config),
                "seed": self.seed,
                "feature_names": self.feature_names,
                "stage1": self.stage1,
                "stage2": self.stage2,
            },
            path,
        )

    @classmethod
    def load(cls, path: Path) -> "GbmModel":
        state = joblib.load(Path(path))
        model = cls(GbmConfig(**state["config"]), state["seed"])
        model.feature_names = state["feature_names"]
        model.stage1 = state["stage1"]
        model.stage2 = state["stage2"]
        return model

    def _fit_classifier(
        self, x: NDArray[np.float32], y: NDArray[np.int64], max_iter: int, learning_rate: float, seed: int
    ) -> HistGradientBoostingClassifier:
        cfg = self.config
        rng = np.random.default_rng(seed)
        keep = (y > 0) | (rng.random(len(y)) < cfg.neg_rate)
        weight = np.where(y[keep] > 0, 1.0, 1.0 / cfg.neg_rate)
        model = HistGradientBoostingClassifier(
            max_iter=max_iter,
            learning_rate=learning_rate,
            max_leaf_nodes=cfg.max_leaf_nodes,
            min_samples_leaf=cfg.min_samples_leaf,
            l2_regularization=cfg.l2_regularization,
            max_features=cfg.max_features,
            early_stopping=False,
            random_state=seed,
        )
        model.fit(x[keep], y[keep], sample_weight=weight)
        return model


def _inner_groups(train: Sequence[TrackData], splits: int) -> NDArray[np.int64]:
    """Cross-fit group per training track: its CV fold when there are several, else its index."""
    folds = np.array([t.fold for t in train])
    if len(np.unique(folds)) >= 2:
        return np.unique(folds, return_inverse=True)[1] % max(splits, 2)
    if len(train) < 2:
        raise ValueError("Stufe 2 braucht mindestens zwei Trainingstracks")
    return np.arange(len(train)) % min(max(splits, 2), len(train))


# ---------------------------------------------------------------- CLI


def _logger(path: Path) -> Callable[[str], None]:
    path.parent.mkdir(parents=True, exist_ok=True)

    def log(message: str) -> None:
        print(message, flush=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(message + "\n")

    return log


def run(name: str, config: GbmConfig, folds: Sequence[int], *, resume: bool, log: Callable[[str], None]) -> dict | None:
    """CV probabilities for the folds, then the cross-fitted decoding once all five fold files exist."""
    dataset = Dataset()
    start = time.time()
    run_cv_probs(name, lambda fold: GbmModel(config), dataset, folds=folds, resume=resume, log=log)
    log(f"Wahrscheinlichkeiten fertig nach {time.time() - start:.0f} s")
    if not all(probs_path(name, fold).exists() for fold in CV_FOLDS):
        log("Nicht alle fünf Folds vorhanden: Dekodierung und Auswertung übersprungen")
        return None
    return decode_cv(name, dataset, log=log)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Gradient-Boosting-Cue-Modell über die Kreuzvalidierung laufen lassen und auswerten.")
    parser.add_argument("--name", default="gbm", help="Experimentname unter experiments/ (Standard: gbm)")
    parser.add_argument("--folds", type=int, nargs="+", default=list(CV_FOLDS), help="nur diese CV-Folds rechnen")
    parser.add_argument("--neu", action="store_true", help="fertige Folds nicht übernehmen, alles neu rechnen")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    log = _logger(LOGS_DIR / f"{args.name}.log")
    log(f"Modell {args.name}: Konfiguration {asdict(GbmConfig())}")
    report = run(args.name, GbmConfig(), args.folds, resume=not args.neu, log=log)
    if report is not None:
        log(summary_text(report))


if __name__ == "__main__":
    main()
