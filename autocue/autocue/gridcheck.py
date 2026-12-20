"""Grid check: does Serato's beat grid stay on the audio's beat over the whole track (read-only).

    result = check_grid(y, grid, header_lag)   # decoded signal, Grid, header_lag_s(mp3_header(path))
    result = check_file(path)                  # one MP3: BeatGrid tag, decode, check_grid
    result.as_dict()                           # {"state": ..., "confidence": ..., "from_bar": ...}

python -m autocue.gridcheck FILE... prints one JSON line per file (path, state, confidence,
from_bar); it only reads.

Verdict (contract autocue-ma/1, section 9): state "ok" (checked, the grid stays on the
audio), "abweichung" (from bar from_bar on, counted from 0, the grid lies persistently at
least FLAG_MS beside the audio; only with confidence "hoch" or "mittel") or "unbekannt"
(not judgeable, weak evidence only, or the check failed). No amount in milliseconds leaves
this module: the 16th-note folding reports offsets beyond half a sixteenth one sixteenth
too small. "ok" means "nothing found": a shift by a whole beat or bar, quiet intros and an
offset close to a whole sixteenth can go unnoticed.

Known limits (the template's logic is kept and not re-tuned except where noted; measured on
synthetic drums unless a real library is named):
- from_bar is never below 0: a deviation that already holds before the first grid marker is
  reported from bar 0.
- from_bar comes late: the block at a jump already carries the offset but is not confirmed,
  because the pattern correlation spans XC_HALF blocks on each side, and OVER_RUN confirmed
  blocks must hold. For jumps at bars 60-63 from_bar was one to two bars after the jump
  (tests/test_gridcheck.py), so cues up to two bars before from_bar may already be off.
- False alarm: when a new dominant 150-2500 Hz transient off the 16th-note lattice replaces
  the beat element of the start (synthetic: a kick sample cut off hard 0.3 s after the beat,
  clap dropped), the grid can be right and the verdict still "abweichung" with "mittel". The
  landmark refutation misses it once the old kick peak falls below PEAK_MIN of the block's
  highest peak.
- Not reported: an offset that later returns to the old level (the template's kind
  "temporary_offset") gives "unbekannt" - the one deliberate departure from the template.
  In the library used for tuning (2026-12-04) the hand-checked entries of this kind
  were false alarms: one sound layer about 15 ms late in a quiet break, grid right before
  and after. Nobody checked the other files of this kind (all "ok" or "unbekannt" anyway).
  A real error that the fits classify this way is not reported either; real errors of
  that library that hold only in one section are classified as a jump and as a wrong tempo
  and are still reported.
- Measured on real music (same library, every reported entry re-measured by hand): nearly
  all entries the template reported with "hoch"/"mittel" were real; single ones could not be
  decided or were the false alarm above (now "unbekannt"). "mittel" often means real but small
  (some only one to two dozen bars long at just over 20 ms).

Port of the grid scan of 2026-12-04 (measurement template: scan/gridscan.py,
scan/track_phase.py, scan/analyze.py; not part of this folder) with the same steps and the same
thresholds; nothing was re-tuned (the
only difference in the verdict is the "temporary_offset" rule above). Every
threshold was set by hand on about 30 tracks of one library (hard electronic music) on
2026-12-04 and is untested on other music. Steps:
  1. Profiles: for blocks of BLOCK_BEATS grid beats, the mean 150-2500 Hz (BINS_MID bins)
     and < 150 Hz (BINS_LOW bins) onset envelope at grid beat + phase, phase in [-0.5, 0.5)
     beat, on Serato's timeline (decoded time + header lag; the flux minus FLUX_PEAK_LEAD_S);
     block level in dB from the signal. Stored as float16/float32 as the template did.
  2. Phase path: Viterbi over the profile folded onto the 16th-note lattice, unwrapped.
  3. Strong blocks (clear beat, loud part of the track), persistent offsets relative to the
     first REF_BLOCKS strong blocks (Serato anchors its grid at the start).
  4. Confirmation by a cross-correlation of the unfolded two-band pattern with the start,
     whole-16th re-assignment, refutation where the start's landmarks did not move.
  5. Model fits (constant, linear, step, hinge, two steps) give the kind of deviation;
     sustained error, kind, pattern correlation and confirmed share give flag and confidence.
"""

import argparse
import logging
import math
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np
from numpy.typing import NDArray

from autocue.audio import SR, decode, mp3_header
from autocue.features import FLUX_PEAK_LEAD_S, FrameFeatures, frame_features, header_lag_s
from autocue.grid import BEATS_PER_BAR, Grid
from autocue.serato_tags import BEATGRID, parse_beatgrid, read_geobs
from autocue.surrogates import json_text

# Every value below: set by hand on about 30 tracks of one library, 2026-12-04 (measurement
# template, not part of this folder: its notes and the file:line given). Not re-tuned.
# gridscan.py
BLOCK_BEATS = 8  # gridscan.py:31 B: beats per block (2 bars)
BINS_MID = 192  # gridscan.py:32 NB: phase bins per beat, 150-2500 Hz
BINS_LOW = 48  # gridscan.py:33 NB0: phase bins per beat, < 150 Hz
EDGE_MARGIN_S = 0.4  # gridscan.py:73: blocks keep this distance from both ends of the audio
SILENT_BLOCK_DB = -120.0  # gridscan.py:89: level of a block without samples
# track_phase.py
LAM_PER_MS = 0.012  # track_phase.py:14: path cost per ms of phase movement between blocks
JUMP_COST = 0.9  # track_phase.py:15: cap of that cost, so real jumps stay possible
REL_FRAC = 0.6  # track_phase.py:18: path height >= this fraction of the block's best height
PATH_FOLD = 4  # analyze.py:236 fold=4: profile folded onto the 16th-note lattice
PATH_SMOOTH = 1  # analyze.py:236 smooth=1: blocks summed on each side (track_phase.py default 2 unused)
# analyze.py
LOUD_DB = 8.0  # analyze.py:28: strong blocks lie within this of the track's loud level
REF_BLOCKS = 8  # analyze.py:29: first strong blocks that form the reference
MIN_STRONG = 12  # analyze.py:30: strong (and confirmed) blocks needed to judge a track
FLAG_MS = 20.0  # analyze.py:31: sustained deviation to flag
LOW_MS = 13.0  # analyze.py:32: borderline from here
AUDIBLE_MS = 30.0  # analyze.py:33: needed for confidence "high"
NEAR_BLOCKS = 3  # analyze.py:34: neighbours for persistence lie within this many blocks
AGREE_MS = 6.0  # analyze.py:35: lattice and pattern shift agree (mod one 16th) within this
K_CORR = 0.75  # analyze.py:36: pattern correlation to accept a whole-16th re-assignment
PAIR_SPLIT_MS = 6.0  # analyze.py:48: two values further apart than this are not averaged
SUSTAIN_RUN = 4  # analyze.py:52: consecutive strong blocks for a sustained value
LOUD_PERCENTILE = 90  # analyze.py:243: loud level = this percentile of the block levels ...
LOUD_FLOOR_DB = -60.0  # analyze.py:243: ... above this level
ZTHR_MIN = 0.12  # analyze.py:245: strong blocks need a path height of at least
ZTHR_REL = 0.4  # analyze.py:245: ... max(ZTHR_MIN, ZTHR_REL * median height of the loud blocks)
MIN_RMS_DB = -40.0  # analyze.py:246: strong blocks are louder than this
XC_HALF = 2  # analyze.py:145: strong blocks on each side in the pattern correlation
XC_GOOD = 0.4  # analyze.py:278: pattern correlation of a usable block
FLIP_CONTEXT = 4  # analyze.py:315-316: blocks before/after for the lattice change
FLIP_STEADY = 3  # analyze.py:318-319: blocks a new whole-16th part must hold
FLIP_MIN_MS = 8.0  # analyze.py:320: lattice change that allows a new whole-16th part
LANDMARKS = 3  # analyze.py:342: strongest reference peaks used as landmarks ...
LANDMARK_MIN = 0.4  # analyze.py:342: ... with at least this share of the highest
PEAK_MIN = 0.3  # analyze.py:352: block peaks with at least this share of the highest
LANDMARK_TOL_MS = 5.0  # analyze.py:359: a landmark is found within this distance
REDUCE_MIN_MS = 1.0  # analyze.py:367: lattice-only reading differs by more than this
FIT_TOL_MIN_MS = 3.5  # analyze.py:387: model fit tolerance max(FIT_TOL_MIN_MS, ...
FIT_TOL_REL = 0.12  # analyze.py:387: ... FIT_TOL_REL * range)
DRIFT_SPAN_FRAC = 0.7  # analyze.py:395: a drift covers this share of the range
STEP_LEVEL_MS = 6.0  # analyze.py:411, 417: level change counted as a step
LIVE_MIN_STEPS = 3  # analyze.py:418: steps that make a track "live_or_variable_tempo"
LIVE_RESID_FRAC = 0.25  # analyze.py:418: ... or a linear residual above this share of the range
OVER_RUN = 3  # analyze.py:223: consecutive confirmed blocks over FLAG_MS for from_bar
QUIET_MID_DB = -3.0  # analyze.py:479: a temporary offset this much quieter is a breakdown
HIGH_CORR = 0.7  # analyze.py:480: confidence "high": pattern correlation ...
HIGH_FRAC = 0.6  # analyze.py:480: ... and confirmed share
MEDIUM_CORR = 0.5  # analyze.py:482: confidence "medium": pattern correlation ...
MEDIUM_FRAC = 0.4  # analyze.py:482: ... and confirmed share

_EPS = 1e-12  # track_phase.py:40, analyze.py:64, gridscan.py:89

type State = Literal["ok", "abweichung", "unbekannt"]
type Confidence = Literal["hoch", "mittel"] | None

_CONFIDENCE = {"high": "hoch", "medium": "mittel"}
_NOT_JUDGED = ("no_blocks", "too_few_beats", "pattern_unmatched", "unconfirmed")

log = logging.getLogger("autocue.gridcheck")


@dataclass(frozen=True)
class GridCheck:
    """Verdict of the grid check (see the module docstring).

    reason: the template's label behind the verdict ("ok", "flagged:high", "flagged:low",
    "borderline", "too_few_beats", "no_grid", "error: <exception>", ...), for diagnosis
    only; it is not part of as_dict() and holds no amount.
    """

    state: State
    confidence: Confidence = None
    from_bar: int | None = None
    reason: str = ""

    def as_dict(self) -> dict[str, str | int | None]:
        return {"state": self.state, "confidence": self.confidence, "from_bar": self.from_bar}


def check_grid(y: NDArray[np.float32], grid: Grid, lag_s: float, *, frames: FrameFeatures | None = None, sr: int = SR) -> GridCheck:
    """Verdict for a decoded mono signal y at sr Hz and its Serato grid.

    lag_s: Serato time minus decoded time from the MP3 header (features.header_lag_s), as
    in the template; not the per-track estimate. frames: frame_features(y, sr) when already
    computed. Never raises: any error gives "unbekannt".
    """
    try:
        if frames is None:
            frames = frame_features(y, sr)
        profiles = _profiles(y, frames, grid, lag_s, sr)
        return _verdict(_analyze(profiles))
    except Exception as exc:  # noqa: BLE001 - the check must never stop a proposal
        log.debug("grid check failed", exc_info=True)
        return GridCheck("unbekannt", reason=f"error: {type(exc).__name__}")


def check_file(path: str | Path) -> GridCheck:
    """Verdict for one MP3 (read-only): its "Serato BeatGrid" tag, decoded audio and header lag."""
    try:
        raw = read_geobs(path).get(BEATGRID)
        beatgrid = parse_beatgrid(raw) if raw is not None else None
        if beatgrid is None or not beatgrid.positions_s:
            return GridCheck("unbekannt", reason="no_grid")
        grid = Grid.from_beatgrid(beatgrid)
        lag_s = header_lag_s(mp3_header(path))
        y = decode(path)
    except Exception as exc:  # noqa: BLE001
        log.debug("grid check of %s failed", path, exc_info=True)
        return GridCheck("unbekannt", reason=f"error: {type(exc).__name__}")
    return check_grid(y, grid, lag_s)


# --------------------------------------------------------------------------- 1. profiles (gridscan.py)


def _profiles(y: NDArray[np.float32], frames: FrameFeatures, grid: Grid, lag_s: float, sr: int) -> dict[str, np.ndarray]:
    """Beat-phase profiles per block (gridscan.py analyze(), without the file output)."""
    ft = frames.flux_times()
    env1 = frames.flux[:, 1].astype(np.float64)
    env0 = frames.flux[:, 0].astype(np.float64)
    duration_s = frames.audio_s + lag_s
    k_first = math.ceil(grid.beat_index(EDGE_MARGIN_S))
    k_last = math.floor(grid.beat_index(duration_s - EDGE_MARGIN_S)) - 1
    phi1 = (np.arange(BINS_MID) / BINS_MID) - 0.5
    phi0 = (np.arange(BINS_LOW) / BINS_LOW) - 0.5
    rows1, rows0, k0s, ts, spbs, rmss = [], [], [], [], [], []
    for k0 in range(k_first, k_last - BLOCK_BEATS + 2, BLOCK_BEATS):
        ks = np.arange(k0, k0 + BLOCK_BEATS, dtype=np.float64)
        bt = np.asarray(grid.beat_time(ks), dtype=np.float64)
        spb_each = np.asarray(grid.beat_time(ks + 1), dtype=np.float64) - bt
        at1 = bt[None, :] + phi1[:, None] * spb_each[None, :] - lag_s - FLUX_PEAK_LEAD_S
        at0 = bt[None, :] + phi0[:, None] * spb_each[None, :] - lag_s
        rows1.append(np.interp(at1, ft, env1).mean(axis=1))
        rows0.append(np.interp(at0, ft, env0).mean(axis=1))
        a, b = int(max(0.0, (bt[0] - lag_s) * sr)), int(max(0.0, (bt[-1] + spb_each[-1] - lag_s) * sr))
        seg = y[a:b]
        rmss.append(float(10 * np.log10(np.mean(seg.astype(np.float64) ** 2) + _EPS)) if seg.size else SILENT_BLOCK_DB)
        k0s.append(k0)
        ts.append(float((bt[0] + bt[-1] + spb_each[-1]) / 2))
        spbs.append(float(spb_each.mean()))
    # The template stored these dtypes (.npz) and calibrated its thresholds on them.
    return {
        "p1": np.asarray(rows1, np.float16), "p0": np.asarray(rows0, np.float16),
        "k0": np.asarray(k0s, np.int32), "t": np.asarray(ts, np.float32),
        "spb": np.asarray(spbs, np.float32), "rms": np.asarray(rmss, np.float32),
    }


# --------------------------------------------------------------------------- 2. phase path (track_phase.py)


def _phase_path(d: dict[str, np.ndarray], smooth: int = PATH_SMOOTH, fold: int = PATH_FOLD) -> dict[str, np.ndarray] | None:
    """Viterbi path over the 150-2500 Hz profile folded `fold` times per beat (track_phase.phase_path)."""
    p = d["p1"].astype(np.float64)
    if p.ndim != 2 or p.shape[0] < 3:
        return None
    n, nb = p.shape
    period = 1.0 / fold
    if fold > 1:
        nb = nb // fold
        p = p.reshape(n, fold, nb).sum(axis=1)
    if smooth > 0:
        cz = np.cumsum(np.vstack([np.zeros((1, nb)), p]), axis=0)
        lo = np.clip(np.arange(n) - smooth, 0, n)
        hi = np.clip(np.arange(n) + smooth + 1, 0, n)
        ps = cz[hi] - cz[lo]
        ms = ps.mean(axis=1, keepdims=True)
        zs = np.where(ms > 0, ps / np.maximum(ms, _EPS) - 1.0, 0.0)
    else:
        mean = p.mean(axis=1, keepdims=True)
        zs = np.where(mean > 0, p / np.maximum(mean, _EPS) - 1.0, 0.0)
    spb_ms = d["spb"].astype(np.float64) * 1000.0
    j = np.arange(nb)
    diff = (j[None, :] - j[:, None] + nb // 2) % nb - nb // 2  # circular bin difference (to - from)
    score = zs[0].copy()
    back = np.zeros((n, nb), np.int32)
    for w in range(1, n):
        cost = np.minimum(LAM_PER_MS * np.abs(diff) * spb_ms[w] * period / nb, JUMP_COST)
        cand = score[:, None] - cost
        back[w] = np.argmax(cand, axis=0)
        score = cand[back[w], j] + zs[w]
    states = np.zeros(n, np.int64)
    states[-1] = int(np.argmax(score))
    for w in range(n - 1, 0, -1):
        states[w - 1] = back[w, states[w]]
    frac = np.zeros(n)
    for w in range(n):
        s = states[w]
        left, mid, right = zs[w, (s - 1) % nb], zs[w, s], zs[w, (s + 1) % nb]
        den = left - 2 * mid + right
        frac[w] = float(np.clip(0.5 * (left - right) / den if den < 0 else 0.0, -0.5, 0.5))
    # folded bin j holds phase j/(nb*fold) - 0.5 (mod period) of the unfolded profile
    phase = ((states + frac) / nb * period - 0.5 + period / 2) % period - period / 2
    steps = (np.diff(phase) + period / 2) % period - period / 2
    unwrapped = np.concatenate([[phase[0]], phase[0] + np.cumsum(steps)])
    return {
        "off_ms": unwrapped * spb_ms, "z": zs[np.arange(n), states], "zmax": zs.max(axis=1),
        "k0": d["k0"], "t": d["t"].astype(np.float64), "spb_ms": spb_ms, "rms": d["rms"],
    }


# --------------------------------------------------------------------------- 3.-5. analysis (analyze.py)


def _persistent(idx: np.ndarray, off: np.ndarray) -> np.ndarray:
    """Median of each strong block with its strong neighbours (if close)."""
    v = np.empty(len(idx))
    for i in range(len(idx)):
        vals = [off[i]]
        if i > 0 and idx[i] - idx[i - 1] <= NEAR_BLOCKS:
            vals.append(off[i - 1])
        if i + 1 < len(idx) and idx[i + 1] - idx[i] <= NEAR_BLOCKS:
            vals.append(off[i + 1])
        if len(vals) != 2:
            v[i] = np.median(vals)
        else:
            v[i] = vals[0] if abs(vals[0] - vals[1]) > PAIR_SPLIT_MS else np.mean(vals)
    return v


def _sustained(idx: np.ndarray, x: np.ndarray, run: int = SUSTAIN_RUN) -> float:
    """Largest value that |x| keeps over `run` consecutive strong blocks (gaps <= NEAR_BLOCKS)."""
    best = 0.0
    ax = np.abs(x)
    for i in range(len(x) - run + 1):
        if idx[i + run - 1] - idx[i] <= NEAR_BLOCKS * (run - 1):
            best = max(best, float(ax[i:i + run].min()))
    return best


def _zprof(profile: np.ndarray) -> np.ndarray:
    m = profile.mean(axis=-1, keepdims=True)
    return np.where(m > 0, profile / np.maximum(m, _EPS) - 1.0, 0.0)


def _local_maxima(zp: np.ndarray) -> list[tuple[float, float]]:
    """(phase in beats [-0.5, 0.5), height) of every local maximum of a circular profile."""
    nb = len(zp)
    out = []
    for i in np.nonzero((zp >= np.roll(zp, 1)) & (zp > np.roll(zp, -1)))[0]:
        left, c, right = zp[(i - 1) % nb], zp[i], zp[(i + 1) % nb]
        den = left - 2 * c + right
        f = 0.5 * (left - right) / den if den < 0 else 0.0
        out.append(((i + f) / nb - 0.5, float(c)))
    return out


def _joint(p1: np.ndarray, p0: np.ndarray) -> list[np.ndarray]:
    """z-normalised joint pattern of an unfolded 150-2500 Hz and < 150 Hz profile."""
    nb = len(p1)
    x0 = np.interp(np.arange(nb) * len(p0) / nb, np.arange(len(p0) + 1), np.concatenate([p0, p0[:1]]))
    out = []
    for x in (p1, x0):
        sd = x.std()
        out.append((x - x.mean()) / sd if sd > 0 else np.zeros_like(x))
    return out


def _xcorr_path(d: dict[str, np.ndarray], idx: np.ndarray, half: int = XC_HALF) -> tuple[np.ndarray, np.ndarray]:
    """Per strong block: circular shift (ms) of the joint pattern of its neighbourhood that best
    matches the reference pattern, and the normalised correlation there (positive = audio later)."""
    p1 = d["p1"].astype(np.float64)
    p0 = d["p0"].astype(np.float64)
    spb = d["spb"].astype(np.float64) * 1000.0
    ref = idx[:REF_BLOCKS]
    r1, r0 = _joint(p1[ref].sum(axis=0), p0[ref].sum(axis=0))
    f1, f0 = np.fft.rfft(r1), np.fft.rfft(r0)
    nb = len(r1)
    shifts = np.full(len(idx), np.nan)
    corr = np.full(len(idx), np.nan)
    for i in range(len(idx)):
        sel = idx[max(0, i - half): i + half + 1]
        a1, a0 = _joint(p1[sel].sum(axis=0), p0[sel].sum(axis=0))
        cc = np.fft.irfft(np.fft.rfft(a1) * np.conj(f1), nb) + np.fft.irfft(np.fft.rfft(a0) * np.conj(f0), nb)
        cc /= 2 * nb
        k = int(np.argmax(cc))
        left, c, right = cc[(k - 1) % nb], cc[k], cc[(k + 1) % nb]
        den = left - 2 * c + right
        f = 0.5 * (left - right) / den if den < 0 else 0.0
        shifts[i] = (((k + f) / nb + 0.5) % 1.0 - 0.5) * spb[idx[i]]
        corr[i] = c
    return shifts, corr


def _fit_models(t: np.ndarray, v: np.ndarray) -> dict[str, tuple[float, dict | None]]:
    """RMS residual and parameters of the linear, one-step, hinge and two-step fits (analyze.py fit_models)."""
    n = len(t)
    out: dict[str, tuple[float, dict | None]] = {}
    a = np.vstack([np.ones(n), t]).T
    c, *_ = np.linalg.lstsq(a, v, rcond=None)
    out["linear"] = (float(np.sqrt(np.mean((v - a @ c) ** 2))), {"slope_ms_per_s": float(c[1])})
    s1 = np.concatenate([[0.0], np.cumsum(v)])
    s2 = np.concatenate([[0.0], np.cumsum(v * v)])

    def sse(i, j):
        return s2[j] - s2[i] - (s1[j] - s1[i]) ** 2 / np.maximum(j - i, 1)

    def seg_mean(i, j):
        return float((s1[j] - s1[i]) / max(j - i, 1))

    best: tuple[float, dict | None] = (math.inf, None)
    if n >= 6:
        ks = np.arange(3, n - 2)
        tot = sse(np.zeros_like(ks), ks) + sse(ks, np.full_like(ks, n))
        k = int(ks[np.argmin(tot)])
        best = (float(np.sqrt(tot.min() / n)), {"at": k, "jump_ms": seg_mean(k, n) - seg_mean(0, k)})
    out["step"] = best
    best = (math.inf, None)
    for k in range(3, n - 3):
        b = np.vstack([np.ones(n), np.maximum(t - t[k], 0.0)]).T
        c2, *_ = np.linalg.lstsq(b, v, rcond=None)
        rr = float(np.sqrt(np.mean((v - b @ c2) ** 2)))
        if rr < best[0]:
            best = (rr, {"at": k})
    out["hinge"] = best
    best = (math.inf, None)
    if n >= 9:
        k1, k2 = np.meshgrid(np.arange(3, n - 2), np.arange(3, n - 2), indexing="ij")
        valid = k2 >= k1 + 3
        k1, k2 = k1[valid], k2[valid]
        if len(k1):
            tot = sse(np.zeros_like(k1), k1) + sse(k1, k2) + sse(k2, np.full_like(k2, n))
            j = int(np.argmin(tot))
            a1, a2 = int(k1[j]), int(k2[j])
            best = (float(np.sqrt(tot[j] / n)), {"at": (a1, a2), "levels": [seg_mean(0, a1), seg_mean(a1, a2), seg_mean(a2, n)]})
    out["two_steps"] = best
    return out


def _first_bar_over(bars: np.ndarray, e: np.ndarray, thr: float, run: int = OVER_RUN) -> float | None:
    """First block-centre bar from which |e| > thr holds for `run` consecutive confirmed blocks."""
    over = np.abs(e) > thr
    for i in range(len(e) - run + 1):
        if over[i:i + run].all():
            return float(bars[i])
    if run > 1 and len(e) >= 1 and over[-min(run, len(e)):].all() and len(e) < run:
        return float(bars[0])
    return None


def _analyze(d: dict[str, np.ndarray]) -> dict:
    """The template's per-track result (analyze.py analyze_track), reduced to what the verdict uses."""
    pp = _phase_path(d)
    if pp is None:
        return {"verdict": "no_blocks"}
    res: dict = {}
    rms = pp["rms"]
    loud = float(np.percentile(rms[rms > LOUD_FLOOR_DB], LOUD_PERCENTILE)) if (rms > LOUD_FLOOR_DB).any() else LOUD_FLOOR_DB
    zmed = float(np.median(pp["z"][rms >= loud - LOUD_DB])) if (rms >= loud - LOUD_DB).any() else 0.0
    zthr = max(ZTHR_MIN, ZTHR_REL * zmed)
    strong = (pp["z"] >= zthr) & (pp["z"] >= REL_FRAC * pp["zmax"]) & (rms >= loud - LOUD_DB) & (rms > MIN_RMS_DB)
    idx = np.nonzero(strong)[0]
    if len(idx) < MIN_STRONG:
        res["verdict"] = "too_few_beats"
        return res
    off = pp["off_ms"][idx]
    t = pp["t"][idx]
    bars = pp["k0"][idx] / 4.0 + 1.0  # block centre bar
    v = _persistent(idx, off)
    spb_ms = float(np.median(pp["spb_ms"]))
    e = v - float(np.median(v[:REF_BLOCKS]))
    res["lattice_sustained_err_ms"] = round(_sustained(idx, e), 2)
    xs, xc = _xcorr_path(d, idx)
    p16 = spb_ms / 4
    good = xc >= XC_GOOD
    res["xc_median_corr"] = round(float(np.median(xc)), 2)
    if good.sum() < MIN_STRONG:
        res["verdict"] = "pattern_unmatched"
        return res
    gi = np.nonzero(good)[0]
    xv = _persistent(idx[gi], xs[gi])
    xv = xv - np.median(xv[:REF_BLOCKS])
    dd = ((e[gi] - xv + p16 / 2) % p16) - p16 / 2  # lattice vs pattern, mod one 16th
    agree = np.abs(dd) <= AGREE_MS
    ci = gi[agree]  # confirmed strong blocks (positions in idx)
    if len(ci) < MIN_STRONG:
        res["verdict"] = "unconfirmed"
        return res
    # whole-16th part of the pattern shift; changed only where the lattice itself jumps
    ec = e[ci]
    xcc = xc[ci]
    kx = np.round((xv[agree] - ec) / p16).astype(int)
    kcur = int(np.median(kx[:REF_BLOCKS]))
    k_start = kcur
    kres = np.empty(len(ci), int)
    for j in range(len(ci)):
        if kx[j] != kcur:
            before = float(np.median(ec[max(0, j - FLIP_CONTEXT):j])) if j > 0 else float(ec[0])
            after = float(np.median(ec[j:j + FLIP_CONTEXT]))
            dlat = ((after - before + p16 / 2) % p16) - p16 / 2
            steady = j + FLIP_STEADY <= len(kx) and bool((kx[j:j + FLIP_STEADY] == kx[j]).all())
            strong_match = float(np.mean(xcc[j:j + FLIP_STEADY])) >= K_CORR
            if j > 0 and steady and (kx[j] == k_start or (abs(dlat) >= FLIP_MIN_MS and strong_match)):
                kcur = int(kx[j])
        kres[j] = kcur
    cv = ec + kres * p16
    cv = cv - np.median(cv[:REF_BLOCKS])
    res["confirmed_frac"] = round(len(ci) / len(idx), 2)
    # refutation: the reference landmarks (usually the kick) still sit where they were
    p1 = d["p1"].astype(np.float64)
    zref = _zprof(p1[idx[:REF_BLOCKS]].sum(axis=0))
    zrm = float(zref.max())
    lms = [(ph, h / zrm) for ph, h in sorted(_local_maxima(zref), key=lambda x: -x[1])[:LANDMARKS] if h >= LANDMARK_MIN * zrm]
    keep = np.ones(len(ci), bool)
    for j, i in enumerate(ci):
        if abs(cv[j]) < LOW_MS:
            continue
        b = idx[i]
        zp = _zprof(p1[max(0, b - 1): b + 2].sum(axis=0))
        sp = pp["spb_ms"][b]
        zmx = float(zp.max())
        peaks = [ph for ph, h in _local_maxima(zp) if h >= PEAK_MIN * zmx]

        def support(shift_ms: float) -> float:
            tot = 0.0
            for lm, w in lms:
                tgt = lm + shift_ms / sp
                if any(abs(((ph - tgt + 0.5) % 1.0) - 0.5) * sp <= LANDMARK_TOL_MS for ph in peaks):
                    tot += w
            return tot

        minimal = ((cv[j] + p16 / 2) % p16) - p16 / 2  # lattice-only reading
        s_none, s_min, s_res = support(0.0), support(minimal), support(cv[j])
        if s_none > 0 and s_none >= s_res and s_none >= s_min:
            keep[j] = False  # the landmarks did not move: arrangement or sound change
        elif abs(minimal - cv[j]) > REDUCE_MIN_MS and s_min >= s_res:
            cv[j] = minimal
    ci, cv = ci[keep], cv[keep]
    if len(ci) < MIN_STRONG:
        res["verdict"] = "unconfirmed"
        return res
    cb, ct = bars[ci], t[ci]
    res["confirmed_sustained_err_ms"] = round(_sustained(idx[ci], cv), 2)
    rng = round(float(cv.max() - cv.min()), 2)
    fits = _fit_models(ct, cv)
    tol = max(FIT_TOL_MIN_MS, FIT_TOL_REL * rng)
    span_s = float(ct[-1] - ct[0])
    lin_r, lin = fits["linear"]
    step_r, step = fits["step"]
    hinge_r, _ = fits["hinge"]
    two_r, two = fits["two_steps"]
    kind, quiet_temp = "stable", False
    if rng >= LOW_MS:
        if lin_r <= tol and abs(lin["slope_ms_per_s"]) * span_s >= DRIFT_SPAN_FRAC * rng:
            kind = "slow_drift_wrong_bpm"
        elif step_r <= tol and abs(step["jump_ms"]) >= LOW_MS:
            kind = "phase_jump"
        elif hinge_r <= tol:
            kind = "tempo_change"
        elif two_r <= tol:
            k1, k2 = two["at"]
            lv = two["levels"]
            kind = "phase_jumps" if abs(lv[2] - lv[0]) > STEP_LEVEL_MS else "temporary_offset"
            mid_rms = float(np.median(rms[idx[ci[k1:k2]]]))
            out_rms = float(np.median(np.concatenate([rms[idx[ci[:k1]]], rms[idx[ci[k2:]]]])))
            quiet_temp = kind == "temporary_offset" and round(mid_rms - out_rms, 1) <= QUIET_MID_DB
        else:
            jumps = int((np.abs(np.diff(cv)) > STEP_LEVEL_MS).sum())
            kind = "live_or_variable_tempo" if jumps >= LIVE_MIN_STEPS or lin_r > LIVE_RESID_FRAC * rng else "unclear"
    res["kind"], res["quiet_temp"] = kind, quiet_temp
    res["over20_from_bar"] = _first_bar_over(cb, cv, FLAG_MS)
    res["verdict"] = "judged"
    return res


def _flag(res: dict) -> tuple[str, str | None]:
    """flag and confidence as in analyze.py main() ("not_judged", "borderline", "flagged", "ok")."""
    if res["verdict"] in _NOT_JUDGED:
        if res["verdict"] == "unconfirmed" and res.get("lattice_sustained_err_ms", 0) >= FLAG_MS:
            return "borderline", "low"
        return "not_judged", None
    m = res["confirmed_sustained_err_ms"]
    kind = res["kind"]
    if m >= FLAG_MS and kind != "stable":
        corr = res["xc_median_corr"]
        cf = res["confirmed_frac"]
        quiet_temp = res["quiet_temp"]
        if m >= AUDIBLE_MS and corr >= HIGH_CORR and cf >= HIGH_FRAC and kind not in ("unclear",) and not quiet_temp:
            return "flagged", "high"
        if corr >= MEDIUM_CORR and cf >= MEDIUM_FRAC and not quiet_temp:
            return "flagged", "medium"
        return "flagged", "low"
    if m >= LOW_MS and kind != "stable":
        return "borderline", "low"
    return "ok", None


def _verdict(res: dict) -> GridCheck:
    flag, confidence = _flag(res)
    if flag == "ok":
        return GridCheck("ok", reason="ok")
    if flag == "flagged" and confidence in _CONFIDENCE:
        if res["kind"] == "temporary_offset":
            # Deliberate departure from the template: an offset that returns to the old level is not reported.
            # Both entries of this kind re-measured by hand in a real library (2026-12-04) were false alarms.
            return GridCheck("unbekannt", reason=f"flagged:{confidence}:temporary_offset")
        centre = res["over20_from_bar"]
        if centre is None:  # sustained >= FLAG_MS but never strictly over it for OVER_RUN blocks
            return GridCheck("unbekannt", reason=f"flagged:{confidence}:no_bar")
        # The template reports the centre bar of a two-bar block (first bar + 1); the block starts a bar earlier.
        # A block may begin before the first grid marker (audio ahead of the grid: centre below 1, seen at
        # -1.75 in a real library on 2026-12-04); that is "from the start", and the contract counts from 0.
        from_bar = max(0, math.floor(centre) - 1)
        return GridCheck("abweichung", _CONFIDENCE[confidence], from_bar, reason=f"flagged:{confidence}")
    if flag == "not_judged":
        return GridCheck("unbekannt", reason=res["verdict"])
    return GridCheck("unbekannt", reason=f"{flag}:{confidence}" if flag == "flagged" else flag)


# --------------------------------------------------------------------------- tool


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m autocue.gridcheck",
        description="Prüft nur lesend, ob das Serato-Raster über den ganzen Track auf dem Schlag bleibt; "
        "je Datei eine JSON-Zeile (path, state, confidence, from_bar; Takte ab 0).",
    )
    parser.add_argument("files", nargs="+", type=Path, metavar="DATEI", help="MP3-Datei(en)")
    args = parser.parse_args(argv)
    for path in args.files:
        line = {"path": os.fspath(path), **check_file(path).as_dict()}
        print(json_text(line), flush=True)  # a lone surrogate in a name as \udXXX (autocue.surrogates)
    return 0


if __name__ == "__main__":
    sys.exit(main())
