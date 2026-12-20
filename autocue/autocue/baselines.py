"""Two reference models every learned model has to beat, run through the same CV protocol.

prior    No audio. Learns on the training folds how many cues a track gets and where they
         sit, in bars from the grid start (bar 0 = first Serato marker) and in bars before
         the track's last bar, then places the most likely bars.
novelty  A Mixed-In-Key-like detector: multi-scale before/after contrast of the bar
         features, the highest peaks with a minimum spacing, plus a "last 32" cue counted
         back 32 bars from the detected musical end (where the audio drops for good).

Every parameter (count, spacing, weights, thresholds, normalisation) is chosen on the
training folds only: the prior with an inner CV over the training folds, the novelty
detector directly on them (its few discrete parameters are not fitted to positions).
Tuning scores bar sets, which equals the 60 ms metric for predictions on bar lines.

    python -m autocue.baselines prior      # CV run, report to data/reports/prior_cv.*
    python -m autocue.baselines novelty    # needs the feature cache; uses what exists
"""

import argparse
import itertools
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from autocue.dataset import CLASS_CUE_NAME, CLASS_ID, Dataset, Features, TrackData, TrackInput
from autocue.evaluate import PredCue, compare_reports, evaluate_oof, run_cv, summary_text
from autocue.library import CUE_CLASSES
from autocue.paths import EXPERIMENTS_DIR, LOGS_DIR, REPORTS_DIR

START_MIN = -64  # smallest bar offset from bar 0 the prior keeps
N_OFFSETS = 1536
LAST32 = CLASS_ID["last32"]
LAST32_BARS = 32


# ---------------------------------------------------------------- shared helpers


def pick_bars(bars: NDArray[np.integer], scores: NDArray[np.floating], k: int, min_gap: int,
              allowed: NDArray[np.bool_] | None = None) -> list[int]:
    """Greedy top-k bars by score, each at least min_gap bars from every bar picked before.

    The result is in pick order, so the picks for a smaller k are a prefix of it.
    """
    order = np.argsort(-scores, kind="stable")
    if allowed is not None:
        order = order[allowed[order]]
    chosen: list[int] = []
    for i in order:
        bar = int(bars[i])
        if all(abs(bar - c) >= min_gap for c in chosen):
            chosen.append(bar)
            if len(chosen) == k:
                break
    return chosen


@dataclass
class _Tally:
    """Micro counts of a parameter combination during tuning."""

    hits: int = 0
    n_pred: int = 0
    n_true: int = 0

    @property
    def f1(self) -> float:
        total = self.n_pred + self.n_true
        return 2 * self.hits / total if total else 0.0


def _best[P](tallies: dict[P, _Tally]) -> P:
    """Parameter set with the highest micro F1; the first in insertion order wins ties."""
    return max(tallies, key=lambda p: tallies[p].f1)


# ---------------------------------------------------------------- prior (no audio)


@dataclass(frozen=True)
class PriorParams:
    k: int
    min_gap: int
    w_end: float
    shrink: float


PRIOR_K = (3, 4, 5, 6, 7)
PRIOR_GAPS = (4, 8, 16)
PRIOR_W_END = (0.3, 0.5, 0.7)
PRIOR_SHRINK = (20.0, 200.0)


@dataclass
class PositionPrior:
    """Expected cues per track at each bar offset, per genre cluster, plus cue names by end offset."""

    start: dict[str, NDArray[np.float64]]
    end: dict[str, NDArray[np.float64]]
    name_post: NDArray[np.float64]  # [class, end offset] -> P(class | cue at that offset)

    @classmethod
    def fit(cls, tracks: Sequence[TrackData], shrink: float) -> "PositionPrior":
        start_counts: dict[str, NDArray[np.float64]] = {}
        end_counts: dict[str, NDArray[np.float64]] = {}
        n_tracks: dict[str, int] = {}
        names = np.zeros((len(CUE_CLASSES), N_OFFSETS))
        for track in tracks:
            cluster = track.input.genre_cluster
            s, e = _offsets(track.input, track.cue_bars)
            for counts, idx in ((start_counts, s), (end_counts, e)):
                arr = counts.setdefault(cluster, np.zeros(N_OFFSETS))
                np.add.at(arr, idx[(idx >= 0) & (idx < N_OFFSETS)], 1.0)
            n_tracks[cluster] = n_tracks.get(cluster, 0) + 1
            labels = track.y_name[track.y_cue == 1]
            ok = e < N_OFFSETS
            np.add.at(names, (labels[ok], e[ok]), 1.0)
        total = max(sum(n_tracks.values()), 1)

        def shrunk(counts: dict[str, NDArray[np.float64]]) -> dict[str, NDArray[np.float64]]:
            pooled = sum(counts.values(), np.zeros(N_OFFSETS)) / total
            out = {c: (counts[c] + shrink * pooled) / (n_tracks[c] + shrink) for c in counts}
            out[""] = pooled
            return out

        class_share = (names.sum(axis=1) + 1.0) / (names.sum() + len(CUE_CLASSES))
        name_post = (names + class_share[:, None]) / (names.sum(axis=0) + 1.0)[None, :]
        return cls(shrunk(start_counts), shrunk(end_counts), name_post)

    def scores(self, track: TrackInput, w_end: float) -> NDArray[np.float64]:
        s, e = _offsets(track, track.bar_index)
        start = self.start.get(track.genre_cluster, self.start[""])
        end = self.end.get(track.genre_cluster, self.end[""])
        return (1.0 - w_end) * _lookup(start, s) + w_end * _lookup(end, e)

    def names(self, track: TrackInput, bars: Sequence[int]) -> list[str]:
        """Cue name per bar: the most likely class at its end offset, each countdown name at most once."""
        _, e = _offsets(track, np.asarray(bars, dtype=np.int64))
        post = self.name_post[:, np.clip(e, 0, N_OFFSETS - 1)]
        classes = np.argmax(post, axis=0)
        for cls_id in range(1, len(CUE_CLASSES)):
            rows = np.flatnonzero(classes == cls_id)
            for row in rows[np.argsort(-post[cls_id, rows])][1:]:
                classes[row] = 0
        return [CLASS_CUE_NAME[c] for c in classes]


def _offsets(track: TrackInput, bars: NDArray[np.integer]) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
    """Histogram index of each bar counted from bar 0, and its distance before the last bar."""
    bars = np.asarray(bars, dtype=np.int64)
    return bars - START_MIN, int(track.bar_index[-1]) - bars


def _lookup(hist: NDArray[np.float64], idx: NDArray[np.int64]) -> NDArray[np.float64]:
    valid = (idx >= 0) & (idx < N_OFFSETS)
    return np.where(valid, hist[np.clip(idx, 0, N_OFFSETS - 1)], 0.0)


class PriorModel:
    """Audio-free baseline (see module docstring); parameters chosen by inner CV over the training folds."""

    def __init__(self) -> None:
        self.params: PriorParams | None = None
        self.prior: PositionPrior | None = None

    def fit(self, train: Sequence[TrackData]) -> None:
        inner_folds = sorted({t.fold for t in train})
        if len(inner_folds) < 2:
            raise ValueError("the prior's inner CV needs training tracks from at least two folds")
        tallies: dict[PriorParams, _Tally] = {
            PriorParams(k, gap, w, shrink): _Tally()
            for shrink, w, gap, k in itertools.product(PRIOR_SHRINK, PRIOR_W_END, PRIOR_GAPS, PRIOR_K)
        }
        for inner in inner_folds:
            fit_part = [t for t in train if t.fold != inner]
            val_part = [t for t in train if t.fold == inner]
            for shrink in PRIOR_SHRINK:
                prior = PositionPrior.fit(fit_part, shrink)
                for track, w in itertools.product(val_part, PRIOR_W_END):
                    scores = prior.scores(track.input, w)
                    for gap in PRIOR_GAPS:
                        picks = pick_bars(track.input.bar_index, scores, max(PRIOR_K), gap)
                        _tally_prefixes(tallies, picks, track, PRIOR_K, lambda k: PriorParams(k, gap, w, shrink))
        self.params = _best(tallies)
        self.prior = PositionPrior.fit(train, self.params.shrink)

    def predict(self, track: TrackInput) -> list[PredCue]:
        scores = self.prior.scores(track, self.params.w_end)
        bars = sorted(pick_bars(track.bar_index, scores, self.params.k, self.params.min_gap))
        row = {int(b): i for i, b in enumerate(track.bar_index)}
        return [
            PredCue(track.pos_ms(b), name, b, round(float(scores[row[b]]), 4))
            for b, name in zip(bars, self.prior.names(track, bars))
        ]


def _tally_prefixes(tallies: dict, picks: list[int], track: TrackData, ks: Sequence[int],
                    params_for_k: Callable[[int], object], extra: int | None = None) -> None:
    """Count the first k picks (plus an optional extra bar) against the track's truth for each k."""
    truth = set(track.cue_bars.tolist())
    for k in ks:
        chosen = set(picks[:k]) | ({extra} if extra is not None else set())
        tally = tallies[params_for_k(k)]
        tally.hits += len(chosen & truth)
        tally.n_pred += len(chosen)
        tally.n_true += len(track.cues)


# ---------------------------------------------------------------- novelty (MIK-like)


@dataclass(frozen=True)
class NoveltyParams:
    scales: tuple[int, ...]
    phrase_bonus: float
    min_gap: int
    min_start: int
    skip_outro: bool
    k: int
    end_drop_db: float
    last32_shift: int


NOVELTY_SCALES = ((2, 4, 8), (4, 8, 16), (2, 4, 8, 16))
NOVELTY_PHRASE_BONUS = (0.0, 0.5, 1.0)
NOVELTY_GAPS = (4, 8, 16)
NOVELTY_MIN_START = (4, 8)
NOVELTY_SKIP_OUTRO = (False, True)
NOVELTY_K = (2, 3, 4, 5, 6, 7)
END_DROP_DB = (3.0, 6.0, 9.0, 12.0, 18.0, 24.0)
MAX_SHIFT = 8
PHRASE_BARS = 8


def bar_descriptors(features: Features) -> NDArray[np.float32]:
    """Per bar: mean mel level per band (dB) and mean onset strength per flux band."""
    mel = features.mel_mean.astype(np.float32).mean(axis=1)
    flux = features.flux.astype(np.float32).mean(axis=1)
    return np.concatenate([mel, flux], axis=1)


def bar_loudness_db(features: Features) -> NDArray[np.float64]:
    """Mean mel power of each bar in dB."""
    power = np.power(10.0, features.mel_mean.astype(np.float64) / 10.0)
    return 10.0 * np.log10(power.mean(axis=(1, 2)) + 1e-10)


def contrast(x: NDArray[np.floating], w: int) -> NDArray[np.float64]:
    """Distance between the mean of the w bars after and the w bars before each bar line.

    Windows are cut at the track edges; a cut window scales the value by sqrt(len / w).
    """
    n, dims = x.shape
    csum = np.vstack([np.zeros((1, dims)), np.cumsum(x, axis=0, dtype=np.float64)])
    i = np.arange(n)
    lo, hi = np.maximum(i - w, 0), np.minimum(i + w, n)
    n_before, n_after = i - lo, hi - i
    before = (csum[i] - csum[lo]) / np.maximum(n_before, 1)[:, None]
    after = (csum[hi] - csum[i]) / np.maximum(n_after, 1)[:, None]
    dist = np.linalg.norm(after - before, axis=1) / np.sqrt(dims)
    dist *= np.sqrt(np.minimum(n_before, n_after) / w)
    return dist


def novelty_curve(x: NDArray[np.floating], bars: NDArray[np.integer], scales: Sequence[int],
                  phrase_bonus: float) -> NDArray[np.float64]:
    """Sum of the per-scale contrasts (each divided by its median), boosted on 8-bar phrase lines."""
    curve = np.zeros(len(x))
    for w in scales:
        c = contrast(x, w)
        curve += c / (np.median(c) + 1e-9)
    return curve * (1.0 + phrase_bonus * (np.asarray(bars) % PHRASE_BARS == 0))


def local_maxima(curve: NDArray[np.floating]) -> NDArray[np.bool_]:
    padded = np.concatenate([[-np.inf], curve, [-np.inf]])
    return (curve >= padded[:-2]) & (curve >= padded[2:])


def musical_end_bar(loudness_db: NDArray[np.floating], bars: NDArray[np.integer], drop_db: float) -> int:
    """Bar line after the last bar whose loudness is within drop_db of the loud level (90th percentile)."""
    loud = np.flatnonzero(loudness_db >= np.percentile(loudness_db, 90) - drop_db)
    return int(bars[loud[-1]]) + 1


class NoveltyModel:
    """MIK-like detector (see module docstring); every choice is made on the training tracks."""

    def __init__(self) -> None:
        self.params: NoveltyParams | None = None
        self.scale: NDArray[np.float64] | None = None

    def fit(self, train: Sequence[TrackData]) -> None:
        train = [t for t in train if t.input.features is not None]
        if not train:
            raise ValueError("the novelty baseline needs training tracks with features")
        self.scale = np.median(np.stack([bar_descriptors(t.input.features).std(axis=0) for t in train]), axis=0)
        self.scale = np.maximum(self.scale, 1e-3)
        drop_db, shift = _fit_end_rule(train)
        prepared = [self._prepare(t.input, drop_db, shift) for t in train]
        tallies: dict[NoveltyParams, _Tally] = {}
        for scales, bonus, gap, start, skip, k in itertools.product(
            NOVELTY_SCALES, NOVELTY_PHRASE_BONUS, NOVELTY_GAPS, NOVELTY_MIN_START, NOVELTY_SKIP_OUTRO, NOVELTY_K
        ):
            tallies[NoveltyParams(scales, bonus, gap, start, skip, k, drop_db, shift)] = _Tally()
        for track, (curves, last32) in zip(train, prepared):
            for scales, bonus in itertools.product(NOVELTY_SCALES, NOVELTY_PHRASE_BONUS):
                curve = curves(scales, bonus)
                for gap, start, skip in itertools.product(NOVELTY_GAPS, NOVELTY_MIN_START, NOVELTY_SKIP_OUTRO):
                    picks = self._picks(track.input.bar_index, curve, max(NOVELTY_K), gap, start, skip, last32)
                    _tally_prefixes(
                        tallies, picks, track, NOVELTY_K,
                        lambda k: NoveltyParams(scales, bonus, gap, start, skip, k, drop_db, shift), extra=last32,
                    )
        self.params = _best(tallies)

    def predict(self, track: TrackInput) -> list[PredCue]:
        p = self.params
        curves, last32 = self._prepare(track, p.end_drop_db, p.last32_shift)
        curve = curves(p.scales, p.phrase_bonus)
        picks = self._picks(track.bar_index, curve, p.k, p.min_gap, p.min_start, p.skip_outro, last32)
        row = {int(b): i for i, b in enumerate(track.bar_index)}
        cues = {b: PredCue(track.pos_ms(b), "", b, round(float(curve[row[b]]), 4)) for b in picks}
        if last32 is not None:
            cues[last32] = PredCue(track.pos_ms(last32), CLASS_CUE_NAME[LAST32], last32, None)
        return [cues[b] for b in sorted(cues)]

    def _prepare(
        self, track: TrackInput, drop_db: float, shift: int
    ) -> tuple[Callable[[tuple[int, ...], float], NDArray[np.float64]], int | None]:
        """A cached novelty-curve factory over the normalised descriptors and the last-32 bar (None outside)."""
        feats = track.features
        x = bar_descriptors(feats)
        x = (x - np.median(x, axis=0)) / self.scale
        cache: dict = {}

        def curves(scales: tuple[int, ...], bonus: float) -> NDArray[np.float64]:
            if (scales, bonus) not in cache:
                cache[scales, bonus] = novelty_curve(x, track.bar_index, scales, bonus)
            return cache[scales, bonus]

        last32 = musical_end_bar(bar_loudness_db(feats), track.bar_index, drop_db) - LAST32_BARS + shift
        inside = track.bar_index[0] <= last32 <= track.bar_index[-1]
        return curves, last32 if inside else None

    @staticmethod
    def _picks(bars: NDArray[np.integer], curve: NDArray[np.floating], k: int, gap: int, min_start: int,
               skip_outro: bool, last32: int | None) -> list[int]:
        allowed = local_maxima(curve) & (bars >= min_start)
        if skip_outro and last32 is not None:
            allowed &= bars < last32
        return pick_bars(bars, curve, k, gap, allowed)


def _fit_end_rule(train: Sequence[TrackData]) -> tuple[float, int]:
    """Loudness drop and bar shift whose last-32 rule hits most training last-32 cues exactly."""
    targets = []
    for t in train:
        bars = t.input.bar_index[t.y_name == LAST32]
        if len(bars):
            targets.append((t, int(bars[0])))
    best: tuple[int, float, int] = (-1, END_DROP_DB[0], 0)
    for drop_db in END_DROP_DB:
        residuals = np.array([
            bar - (musical_end_bar(bar_loudness_db(t.input.features), t.input.bar_index, drop_db) - LAST32_BARS)
            for t, bar in targets
        ], dtype=np.int64)
        residuals = residuals[np.abs(residuals) <= MAX_SHIFT]
        if residuals.size == 0:
            continue
        values, counts = np.unique(residuals, return_counts=True)
        shift = int(values[np.lexsort((np.abs(values), -counts))[0]])
        hits = int(counts[values == shift][0])
        if hits > best[0]:
            best = (hits, drop_db, shift)
    return best[1], best[2]


# ---------------------------------------------------------------- CLI


MODELS: dict[str, tuple[Callable[[], object], bool]] = {"prior": (PriorModel, False), "novelty": (NoveltyModel, True)}


def _logger(path: Path) -> Callable[[str], None]:
    path.parent.mkdir(parents=True, exist_ok=True)

    def log(message: str) -> None:
        print(message, flush=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(message + "\n")

    return log


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Baseline über die Kreuzvalidierung laufen lassen und auswerten.")
    parser.add_argument("model", choices=sorted(MODELS), help="prior (ohne Audio) oder novelty (MIK-artig)")
    parser.add_argument("--neu", action="store_true", help="fertige Folds nicht übernehmen, alles neu rechnen")
    args = parser.parse_args(argv)
    factory, needs_features = MODELS[args.model]
    dataset = Dataset()
    cached = sum(dataset.has_features(t) for t in dataset.cv_ids())
    if needs_features and not cached:
        parser.error(f"Kein Feature-Cache in {dataset.features_dir.as_posix()}: erst python -m autocue.features ausführen")
    log = _logger(LOGS_DIR / f"baseline_{args.model}.log")
    log(f"Baseline {args.model}: {len(dataset.cv_ids())} CV-Tracks, davon {cached} mit Feature-Cache")
    oof = run_cv(args.model, lambda _fold: factory(), dataset, features=needs_features, resume=not args.neu, log=log)
    report = evaluate_oof(oof, dataset, name=args.model)
    log(summary_text(report))
    prior_oof = EXPERIMENTS_DIR / "prior" / "oof.jsonl"
    if args.model != "prior" and prior_oof.exists():
        scored = [row[0] for row in report["tracks"]]
        prior_report = evaluate_oof(prior_oof, dataset, name="prior", track_ids=scored, report_dir=None)
        comparison = compare_reports(prior_report, report)
        (REPORTS_DIR / f"{args.model}_vs_prior.json").write_text(json.dumps(comparison, indent=1), encoding="utf-8")
        log(
            f"Vergleich mit prior auf denselben {comparison['n_tracks']} Tracks: F1 {comparison['f1_base']:.3f} →"
            f" {comparison['f1_other']:.3f} (Differenz {comparison['delta']:+.3f}, 95-%-KI"
            f" {comparison['delta_ci95'][0]:+.3f} bis {comparison['delta_ci95'][1]:+.3f})".replace(".", ",")
        )


if __name__ == "__main__":
    main()
