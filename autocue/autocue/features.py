"""Bar-synchronous audio features on Serato's timeline and their cache.

    feats = extract_track(record)        # one track, the cache is not touched
    arrays = load_features(track_id)     # cached arrays of data/cache/features/<id>.npz

python -m autocue.features fills the cache for every indexed MP3 with a beat grid.

Timeline: Serato places events lag_s later than the gapless ffmpeg decode, so Serato
time T is decoded time T - lag_s. The lag is measured per track by correlating the
150-2500 Hz onset envelope with the grid beats (the < 150 Hz envelope peaks 0-60 ms after
the transient depending on the kick sound and is not used for this). A weak or implausible
estimate falls back to the header model header_lag_s(), which reproduces the per-track
medians of every MP3 header type in the library. Each bar of the grid is cut into 16
sixteenth-note steps that start STEP_LEAD_S before their grid position, so a kick on the
beat lands inside its own step instead of straddling two.

Cache arrays per track (contract (5)):
    mel_mean  float16 [n_bars, 16, 32]  10*log10(mean power + 1e-10) per step and mel band
    mel_max   float16 [n_bars, 16, 32]  the same with the largest frame power of the step
    flux      float16 [n_bars, 16, 3]   largest log-compressed positive spectral flux of the
                                        step, summed over < 150 Hz, 150-2500 Hz, > 2500 Hz
    bar_index int32 [n_bars], bar_time float32 [n_bars] (Serato seconds of the bar line)
    lag_s, duration_s (end of the audio on Serato's timeline), sr, feature_version
Bars: every grid bar starting inside [0, duration_s); audio beyond both ends is silence.
Power is |STFT|^2 of the float signal (Hann window, unnormalised) through Slaney mel
filters; the flux is the half-wave rectified frame difference of log(1 + |STFT|).

MEL FILTERBANK. When librosa can be imported, the filterbank comes from librosa as it always
did. Without it (librosa is an optional extra: it pulls in numba and llvmlite for this one
matrix) the filterbank shipped in autocue/resources/mel_filterbank.npy is used: made with
librosa for SR, N_FFT, N_MELS, FMIN_HZ and FMAX_HZ (parameters, librosa version and sha256 in
mel_filterbank.json; tests/test_einrichten.py compares it with librosa where librosa is
installed). It serves only these parameters; any other sample rate needs librosa.
"""

import argparse
import ctypes
import json
import logging
import math
import multiprocessing
import os
import sys
import threading
import time
from collections.abc import Iterable
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from dataclasses import asdict, dataclass
from datetime import datetime
from functools import lru_cache
from pathlib import Path

import numpy as np
import scipy.fft
import scipy.signal
from numpy.typing import NDArray

from autocue.audio import SR, AudioError, Mp3Header, decode, mp3_header
from autocue.fitcontrol import ProgressCallback, TrackDone, TrainingStopped
from autocue.grid import BEATS_PER_BAR, Grid
from autocue.library import TrackRecord, load_index
from autocue.paths import FEATURES_DIR, INDEX_PATH, LOGS_DIR
from autocue.surrogates import json_text

try:  # with librosa the filterbank comes from it, as always; without, from the resource (MEL FILTERBANK)
    import librosa
except ImportError:
    librosa = None

FEATURE_VERSION = 1

N_FFT = 1024
HOP = 128
N_MELS = 32
FMIN_HZ = 30.0
FMAX_HZ = 11000.0
FLUX_SPLITS_HZ = (150.0, 2500.0)
STEPS_PER_BEAT = 4
STEPS_PER_BAR = STEPS_PER_BEAT * BEATS_PER_BAR
POWER_FLOOR = 1e-10
# Half the STFT window: frames are binned by their centre, and a frame already sees an
# onset once the leading half of its window reaches it. On the library this lead gives
# the largest share of kick onset energy in the first sixteenth of each beat.
STEP_LEAD_S = 0.023

LAG_SEARCH_S = 0.120
LAG_RESOLUTION_S = 0.001
LAG_BAND = 1  # flux band group used for the lag: 150-2500 Hz
# The log flux of a sharp transient peaks this long before the transient (synthetic
# calibration, the same for every band group); the lag refers to the transient itself.
FLUX_PEAK_LEAD_S = 0.014
# A per-track estimate is used when its correlation peak is at least this prominent and
# within LAG_MAX_DEVIATION_S of the header model, otherwise the header model is used.
LAG_MIN_STRENGTH = 0.5
LAG_MAX_DEVIATION_S = 0.015
# Serato time minus raw decoder time; fitted as the median over the tracks of one library.
SERATO_BASE_LAG_S = -0.0082

CACHE_ARRAYS = ("mel_mean", "mel_max", "flux", "bar_index", "bar_time", "lag_s", "duration_s", "sr", "feature_version")
MANIFEST_NAME = "manifest.jsonl"

_CHUNK_FRAMES = 4096

log = logging.getLogger("autocue.features")


# --------------------------------------------------------------------------- frame level


@dataclass(frozen=True)
class FrameFeatures:
    """Frame-level mel power [n, N_MELS] and band flux [n, 3] of a decoded signal.

    Frame f is centred at decoded time start_s + f * hop_s; flux frame f describes the
    change from frame f-1 to f and is placed half a hop earlier. Frames beyond both ends
    are silence (zero power, zero flux).
    """

    mel_power: NDArray[np.float32]
    flux: NDArray[np.float32]
    start_s: float
    hop_s: float
    audio_s: float

    def flux_times(self) -> NDArray[np.float64]:
        return self.start_s - self.hop_s / 2 + self.hop_s * np.arange(len(self.flux))


_RESOURCES = Path(__file__).resolve().parent / "resources"
MEL_FILTERBANK_FILE = _RESOURCES / "mel_filterbank.npy"  # see MEL FILTERBANK; its parameters in the .json


@lru_cache(maxsize=4)
def _mel_filterbank(sr: int) -> NDArray[np.float32]:
    if librosa is None:
        return shipped_mel_filterbank(sr)
    return librosa.filters.mel(sr=sr, n_fft=N_FFT, n_mels=N_MELS, fmin=FMIN_HZ, fmax=FMAX_HZ).astype(np.float32)


def shipped_mel_filterbank(sr: int) -> NDArray[np.float32]:
    """The filterbank of the resource (see MEL FILTERBANK); ValueError for parameters it was not made for."""
    meta = json.loads(MEL_FILTERBANK_FILE.with_suffix(".json").read_text(encoding="utf-8"))
    wanted = {"sr": sr, "n_fft": N_FFT, "n_mels": N_MELS, "fmin": FMIN_HZ, "fmax": FMAX_HZ}
    made = {key: meta.get(key) for key in wanted}
    if made != wanted:
        raise ValueError(
            f"Die mitgelieferte Mel-Filterbank gilt nur für {made} (sr {meta.get('sr')}), gebraucht wird {wanted} "
            "– dafür muss librosa installiert sein"
        )
    bank = np.load(MEL_FILTERBANK_FILE, allow_pickle=False)
    if bank.dtype != np.float32 or bank.shape != (N_MELS, N_FFT // 2 + 1):
        raise ValueError(f"{MEL_FILTERBANK_FILE} hat {bank.dtype} {bank.shape}, "
                         f"erwartet float32 {(N_MELS, N_FFT // 2 + 1)}")
    return bank


@lru_cache(maxsize=4)
def _flux_bands(sr: int) -> tuple[slice, slice, slice]:
    low, high = np.searchsorted(np.fft.rfftfreq(N_FFT, 1.0 / sr), FLUX_SPLITS_HZ)
    return slice(1, int(low)), slice(int(low), int(high)), slice(int(high), None)


def frame_features(y: NDArray[np.float32], sr: int = SR) -> FrameFeatures:
    """STFT frames (N_FFT window, HOP hop) of y padded by one window of silence per side."""
    padded = np.concatenate([np.zeros(N_FFT, np.float32), y.astype(np.float32, copy=False), np.zeros(N_FFT, np.float32)])
    frames = np.lib.stride_tricks.sliding_window_view(padded, N_FFT)[::HOP]
    window = scipy.signal.get_window("hann", N_FFT).astype(np.float32)
    mel_fb = _mel_filterbank(sr)
    bands = _flux_bands(sr)
    mel = np.empty((len(frames), N_MELS), np.float32)
    flux = np.empty((len(frames), len(bands)), np.float32)
    previous = np.zeros((1, N_FFT // 2 + 1), np.float32)
    for start in range(0, len(frames), _CHUNK_FRAMES):
        stop = min(start + _CHUNK_FRAMES, len(frames))
        spec = scipy.fft.rfft(frames[start:stop] * window, axis=1)
        power = spec.real**2 + spec.imag**2
        mel[start:stop] = power @ mel_fb.T
        log_mag = np.log1p(np.sqrt(power))
        rise = np.maximum(np.diff(log_mag, axis=0, prepend=previous), 0.0)
        for g, band in enumerate(bands):
            flux[start:stop, g] = rise[:, band].sum(axis=1)
        previous = log_mag[-1:]
    return FrameFeatures(mel, flux, -N_FFT / 2 / sr, HOP / sr, len(y) / sr)


# --------------------------------------------------------------------------- lag


@dataclass(frozen=True)
class LagEstimate:
    """Serato time minus decoded time that best puts the onsets on the grid beats.

    strength is the curve peak over the curve median minus one (0 = no peak); curve holds
    the mean onset envelope at the beats for every candidate lag in lags_s(). lag_s is NaN
    when the track has too few beats.
    """

    lag_s: float
    strength: float
    n_beats: int
    curve: NDArray[np.float64]

    @staticmethod
    def lags_s() -> NDArray[np.float64]:
        n = round(LAG_SEARCH_S / LAG_RESOLUTION_S)
        return np.arange(-n, n + 1) * LAG_RESOLUTION_S


def estimate_lag(frames: FrameFeatures, grid: Grid) -> LagEstimate:
    """Correlate the LAG_BAND onset envelope with the grid beats over +-LAG_SEARCH_S."""
    lags = LagEstimate.lags_s()
    margin = LAG_SEARCH_S + FLUX_PEAK_LEAD_S
    first = math.ceil(grid.beat_index(margin))
    last = math.floor(grid.beat_index(frames.audio_s - margin))
    if last - first < BEATS_PER_BAR:
        return LagEstimate(math.nan, 0.0, 0, np.zeros(len(lags)))
    beats = np.asarray(grid.beat_time(np.arange(first, last + 1)))
    peaks_at = beats[None, :] - lags[:, None] - FLUX_PEAK_LEAD_S
    curve = np.interp(peaks_at, frames.flux_times(), frames.flux[:, LAG_BAND]).mean(axis=1)
    peak = int(np.argmax(curve))
    median = float(np.median(curve))
    strength = float(curve[peak] / median - 1.0) if median > 0 else 0.0
    return LagEstimate(float(lags[peak] + _parabolic_offset(curve, peak) * LAG_RESOLUTION_S), strength, len(beats), curve)


def _parabolic_offset(curve: NDArray[np.float64], peak: int) -> float:
    if peak == 0 or peak == len(curve) - 1:
        return 0.0
    left, mid, right = curve[peak - 1:peak + 2]
    denominator = left - 2 * mid + right
    return float(0.5 * (left - right) / denominator) if denominator < 0 else 0.0


def header_lag_s(header: Mp3Header) -> float:
    """Lag predicted from the MP3 header alone: the samples ffmpeg drops plus Serato's base."""
    return SERATO_BASE_LAG_S + header.ffmpeg_dropped_samples / header.sample_rate


def applied_lag(estimate: LagEstimate, fallback_lag_s: float) -> tuple[float, str]:
    """The lag to use and its source: "track" (own estimate) or "header" (the fallback)."""
    trusted = (
        math.isfinite(estimate.lag_s)
        and estimate.strength >= LAG_MIN_STRENGTH
        and abs(estimate.lag_s - fallback_lag_s) <= LAG_MAX_DEVIATION_S
    )
    return (estimate.lag_s, "track") if trusted else (fallback_lag_s, "header")


# --------------------------------------------------------------------------- steps


@dataclass(frozen=True)
class StepFeatures:
    mel_mean: NDArray[np.float16]
    mel_max: NDArray[np.float16]
    flux: NDArray[np.float16]
    bar_index: NDArray[np.int32]
    bar_time: NDArray[np.float32]


def step_boundaries(grid: Grid, first_bar: int, n_bars: int) -> NDArray[np.float64]:
    """Serato start times of all steps of the bars plus the end of the last one."""
    beats = BEATS_PER_BAR * first_bar + np.arange(n_bars * STEPS_PER_BAR + 1) / STEPS_PER_BEAT
    return np.asarray(grid.beat_time(beats)) - STEP_LEAD_S


def step_features(frames: FrameFeatures, grid: Grid, lag_s: float, duration_s: float) -> StepFeatures:
    """Aggregate frames into the sixteenth-note steps of every bar starting in [0, duration_s)."""
    first, last = grid.bar_range(duration_s)
    if last < first:
        raise ValueError("kein Takt des Beatgrids liegt innerhalb der Audiodauer")
    n_bars = last - first + 1
    decoded = step_boundaries(grid, first, n_bars) - lag_s
    power_sum, power_max, counts = _reduce_steps(frames.mel_power, frames.start_s, frames.hop_s, decoded)
    _, flux_max, _ = _reduce_steps(frames.flux, frames.start_s - frames.hop_s / 2, frames.hop_s, decoded)
    mean_power = power_sum / np.maximum(counts, 1)[:, None]
    shape = (n_bars, STEPS_PER_BAR, -1)
    bar_index = np.arange(first, last + 1)
    return StepFeatures(
        mel_mean=_decibel(mean_power).reshape(shape),
        mel_max=_decibel(power_max).reshape(shape),
        flux=flux_max.astype(np.float16).reshape(shape),
        bar_index=bar_index.astype(np.int32),
        bar_time=np.asarray(grid.bar_time(bar_index), dtype=np.float32),
    )


def _reduce_steps(
    values: NDArray[np.float32], start_s: float, hop_s: float, boundaries_s: NDArray[np.float64]
) -> tuple[NDArray[np.float64], NDArray[np.float32], NDArray[np.int64]]:
    """Sum, maximum and count of the frames whose time falls into each [b_i, b_i+1).

    Frames outside the computed range are zero (silence). A step without any frame, which
    needs a tempo above 600 bpm, takes the values of the next frame.
    """
    first_frame = np.ceil((boundaries_s - start_s) / hop_s - 1e-9).astype(np.int64)
    pad_before = max(0, -int(first_frame[0]))
    pad_after = max(0, int(first_frame[-1]) + 1 - len(values))
    padded = np.pad(values, ((pad_before, pad_after), (0, 0)))
    starts = first_frame + pad_before
    sums = np.add.reduceat(padded.astype(np.float64), starts, axis=0)[:-1]
    maxima = np.maximum.reduceat(padded, starts, axis=0)[:-1]
    return sums, maxima, np.diff(starts)


def _decibel(power: NDArray) -> NDArray[np.float16]:
    return (10.0 * np.log10(power + POWER_FLOOR)).astype(np.float16)


# --------------------------------------------------------------------------- track


@dataclass(frozen=True)
class TrackFeatures:
    """Cacheable arrays of one track (arrays()) plus lag diagnostics that are not cached."""

    steps: StepFeatures
    lag_s: float
    duration_s: float
    sr: int
    lag: LagEstimate
    lag_source: str
    fallback_lag_s: float

    def arrays(self) -> dict[str, np.ndarray]:
        return {
            "mel_mean": self.steps.mel_mean,
            "mel_max": self.steps.mel_max,
            "flux": self.steps.flux,
            "bar_index": self.steps.bar_index,
            "bar_time": self.steps.bar_time,
            "lag_s": np.float64(self.lag_s),
            "duration_s": np.float64(self.duration_s),
            "sr": np.int32(self.sr),
            "feature_version": np.int32(FEATURE_VERSION),
        }


def features_from_signal(
    y: NDArray[np.float32], grid: Grid, fallback_lag_s: float, sr: int = SR, *, frames: FrameFeatures | None = None
) -> TrackFeatures:
    """Features of a decoded mono signal on the Serato timeline of grid.

    frames: frame_features(y, sr) when the caller already has them (predict keeps them for
    the grid check); computed here otherwise.
    """
    if frames is None:
        frames = frame_features(y, sr)
    estimate = estimate_lag(frames, grid)
    lag_s, source = applied_lag(estimate, fallback_lag_s)
    duration_s = frames.audio_s + lag_s
    steps = step_features(frames, grid, lag_s, duration_s)
    return TrackFeatures(steps, lag_s, duration_s, sr, estimate, source, fallback_lag_s)


def extract_features(path: str | Path, grid: Grid) -> TrackFeatures:
    """Decode an MP3 (read-only) and compute its features on the Serato timeline of grid."""
    return features_from_signal(decode(path), grid, header_lag_s(mp3_header(path)))


def extract_track(record: TrackRecord) -> TrackFeatures:
    """Features of an indexed track; ValueError when it has no usable beat grid."""
    grid = record.beat_grid()
    if grid is None:
        raise ValueError("Track hat kein Beatgrid mit Markern")
    return extract_features(record.path, grid)


# --------------------------------------------------------------------------- cache


def cache_path(track_id: str, cache_dir: Path = FEATURES_DIR) -> Path:
    return Path(cache_dir) / f"{track_id}.npz"


def save_features(features: TrackFeatures, path: Path) -> None:
    """Write the cache arrays atomically (temporary file, then rename)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("wb") as fh:
        np.savez(fh, **features.arrays())
    os.replace(tmp, path)


def load_features(track_id: str, cache_dir: Path = FEATURES_DIR) -> dict[str, np.ndarray]:
    """Cached arrays of a track; scalars come back as 0-d arrays.

    No locked-test guard: the cache holds every track with a grid. Models and statistics
    read features through autocue.dataset.Dataset, which keeps the locked test set out.
    """
    with np.load(cache_path(track_id, cache_dir)) as data:
        return {name: data[name] for name in CACHE_ARRAYS}


@dataclass
class ManifestEntry:
    """One processed track in <cache_dir>/manifest.jsonl (the last entry per id counts)."""

    id: str
    path: str
    size: int
    mtime: float
    feature_version: int
    ok: bool
    error: str | None = None
    n_bars: int | None = None
    lag_s: float | None = None
    lag_source: str | None = None
    lag_estimate_s: float | None = None
    lag_strength: float | None = None
    header_lag_s: float | None = None
    header_group: str | None = None
    encoder: str | None = None
    seconds: float | None = None

    def matches(self, record: TrackRecord) -> bool:
        return (self.ok, self.path, self.size, self.mtime, self.feature_version) == (
            True, record.path, record.size, record.mtime, FEATURE_VERSION,
        )


def load_manifest(cache_dir: Path = FEATURES_DIR) -> dict[str, ManifestEntry]:
    path = Path(cache_dir) / MANIFEST_NAME
    if not path.exists():
        return {}
    entries: dict[str, ManifestEntry] = {}
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                entry = ManifestEntry(**json.loads(line))
                entries[entry.id] = entry
    return entries


def pending_records(records: Iterable[TrackRecord], cache_dir: Path = FEATURES_DIR) -> list[TrackRecord]:
    """Records with a grid whose cache entry is missing or out of date."""
    manifest = load_manifest(cache_dir)
    return [
        r for r in records
        if r.has_grid and not (r.id in manifest and manifest[r.id].matches(r) and cache_path(r.id, cache_dir).exists())
    ]


def process_record(record: TrackRecord, cache_dir: Path) -> ManifestEntry:
    """Extract and cache one track; failures are reported in the entry, never raised."""
    started = time.perf_counter()
    entry = ManifestEntry(record.id, record.path, record.size, record.mtime, FEATURE_VERSION, ok=False)
    try:
        stat = os.stat(record.path)
        if (stat.st_size, stat.st_mtime) != (record.size, record.mtime):
            raise ValueError("Datei seit dem Index-Scan verändert, bitte python -m autocue.library ausführen")
        features = extract_track(record)
        header = mp3_header(record.path)
        save_features(features, cache_path(record.id, cache_dir))
    except (AudioError, OSError, ValueError) as exc:
        entry.error = f"{type(exc).__name__}: {exc}"
    else:
        entry.ok = True
        entry.n_bars = len(features.steps.bar_index)
        entry.lag_s = round(features.lag_s, 6)
        entry.lag_source = features.lag_source
        entry.lag_estimate_s = None if math.isnan(features.lag.lag_s) else round(features.lag.lag_s, 6)
        entry.lag_strength = round(features.lag.strength, 4)
        entry.header_lag_s = round(features.fallback_lag_s, 6)
        entry.header_group = header.group
        entry.encoder = header.encoder
    entry.seconds = round(time.perf_counter() - started, 3)
    return entry


# --------------------------------------------------------------------------- batch


THREADS_ENV = "AUTOCUE_THREADS"  # a limit set by the caller (MusicAutomate passes it on; --cpu sets 4)


def cpu_rule() -> int:
    """Most of the logical CPUs, leaving a quarter (at least two) for interactive use."""
    cpus = os.cpu_count() or 4
    return max(1, cpus - max(2, cpus // 4))


def default_workers() -> int:
    """cpu_rule(), at most AUTOCUE_THREADS when that is a positive whole number (it never raises the rule).

    The feature workers and the fit threads of a training run (fitcontrol.set_fit_threads) both
    come from here, so a limit of the caller holds for the whole run.
    """
    rule = cpu_rule()
    try:
        limit = int(os.environ.get(THREADS_ENV, "").strip())
    except ValueError:
        return rule
    return min(rule, limit) if limit > 0 else rule


def _init_worker() -> None:
    if sys.platform == "win32":
        below_normal = 0x00004000
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), below_normal)
    _end_with_parent()


def _end_with_parent() -> None:
    """End this worker as soon as the process that started the pool is gone.

    When that process dies hard (kill -9, taskkill /F: no shutdown of the pool), its workers
    would otherwise finish their track, write it into the cache and then wait for work forever,
    holding the parent's log open. A daemon thread waits on the parent's sentinel
    (multiprocessing.parent_process(): a process handle on Windows, a pipe on POSIX) and ends
    the worker with os._exit. A normal end of the pool never wakes it.
    """
    parent = multiprocessing.parent_process()
    if parent is None:
        return

    def watch() -> None:
        parent.join()
        os._exit(1)

    threading.Thread(target=watch, name="autocue-parent-watch", daemon=True).start()


_THREAD_VARS = ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMBA_NUM_THREADS")


def run_batch(
    records: list[TrackRecord],
    cache_dir: Path = FEATURES_DIR,
    workers: int | None = None,
    progress: ProgressCallback | None = None,
) -> list[ManifestEntry]:
    """Process records in worker processes and append every result to the manifest.

    The workers run with one thread each: the thread variables are 1 while the batch runs and
    get the caller's values back afterwards (a learning process fits its models after this).
    progress (autocue.fitcontrol) gets a TrackDone per finished track. When it raises
    TrainingStopped, the tracks still running finish and go into the manifest like every other
    result (with n workers at most n - 1 besides the reported one), no further track starts, the
    workers exit, and the exception propagates.
    """
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    workers = workers or default_workers()
    saved = {var: os.environ.get(var) for var in _THREAD_VARS}
    for var in _THREAD_VARS:
        os.environ[var] = "1"  # one thread per worker process; inherited by the workers
    results: list[ManifestEntry] = []
    started = time.perf_counter()
    try:
        with (
            (cache_dir / MANIFEST_NAME).open("a", encoding="utf-8", newline="\n") as manifest,
            ProcessPoolExecutor(max_workers=workers, initializer=_init_worker) as pool,
        ):

            def record(entry: ManifestEntry) -> None:
                manifest.write(json_text(asdict(entry)) + "\n")  # a lone surrogate in the path as \udXXX
                manifest.flush()
                results.append(entry)
                _log_progress(entry, len(results), len(records), started)

            queue = iter(records)
            # Without a callback two tracks per worker are handed out ahead, as before. With one,
            # only one per worker: the pool moves every submitted task into its call queue at
            # once, where cancel_futures no longer reaches it, so a stop would wait for all of them.
            ahead = workers if progress is not None else 2 * workers
            running = {pool.submit(process_record, r, cache_dir) for r in _take(queue, ahead)}
            stopped: TrainingStopped | None = None
            while running:
                done, running = wait(running, return_when=FIRST_COMPLETED)
                for future in done:
                    record(future.result())
                    if progress is not None and stopped is None:
                        try:
                            progress(TrackDone(len(results), len(records), results[-1].path, results[-1].ok))
                        except TrainingStopped as exc:
                            stopped = exc
                if stopped is not None:
                    pool.shutdown(wait=True, cancel_futures=True)
                    for future in running:
                        if not future.cancelled():
                            record(future.result())
                    raise stopped
                running |= {pool.submit(process_record, r, cache_dir) for r in _take(queue, len(done))}
    finally:
        for var, value in saved.items():
            if value is None:
                os.environ.pop(var, None)
            else:
                os.environ[var] = value
    return results


def _take(queue: Iterable[TrackRecord], n: int) -> list[TrackRecord]:
    return [record for _, record in zip(range(n), queue)]


def _log_progress(entry: ManifestEntry, done: int, total: int, started: float) -> None:
    if not entry.ok:
        log.warning("Fehler bei %s: %s", entry.path, entry.error)
    if done % 100 == 0 or done == total:
        elapsed = time.perf_counter() - started
        rate = done / elapsed if elapsed > 0 else 0.0
        eta = (total - done) / rate if rate > 0 else 0.0
        log.info("%d/%d Tracks, %.1f Tracks/s, Rest ca. %.0f s", done, total, rate, eta)


def _setup_logging(log_path: Path) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")
    for handler in (logging.FileHandler(log_path, encoding="utf-8"), logging.StreamHandler(sys.stdout)):
        handler.setFormatter(formatter)
        log.addHandler(handler)
    log.setLevel(logging.INFO)


def _directory_size(path: Path) -> int:
    return sum(p.stat().st_size for p in path.glob("*.npz"))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Audio-Features aller Tracks mit Beatgrid berechnen und cachen.")
    parser.add_argument("--index", type=Path, default=INDEX_PATH, help="Track-Index (JSONL)")
    parser.add_argument("--cache", type=Path, default=FEATURES_DIR, help="Cache-Verzeichnis")
    parser.add_argument("--workers", type=int, default=default_workers(), help="Anzahl Prozesse")
    parser.add_argument("--limit", type=int, default=None, help="höchstens so viele Tracks verarbeiten")
    parser.add_argument("--log", type=Path, default=None, help="Logdatei (Standard: data/logs/features_<Zeit>.log)")
    args = parser.parse_args(argv)
    _setup_logging(args.log or LOGS_DIR / f"features_{datetime.now():%Y%m%d-%H%M%S}.log")
    records = load_index(args.index)
    with_grid = [r for r in records if r.has_grid]
    pending = pending_records(with_grid, args.cache)
    todo = pending[: args.limit]
    log.info(
        "%d Tracks im Index, %d mit Beatgrid, %d aktuell im Cache, %d zu berechnen (%d Prozesse)",
        len(records), len(with_grid), len(with_grid) - len(pending), len(todo), args.workers,
    )
    started = time.perf_counter()
    results = run_batch(todo, args.cache, args.workers) if todo else []
    elapsed = time.perf_counter() - started
    failed = [e for e in results if not e.ok]
    log.info(
        "Fertig: %d berechnet, %d Fehler in %.0f s (%.2f Tracks/s); Cache %.0f MB",
        len(results) - len(failed), len(failed), elapsed, len(results) / elapsed if elapsed > 0 else 0.0,
        _directory_size(args.cache) / 1e6,
    )
    for entry in failed:
        log.info("Fehlgeschlagen: %s – %s", entry.path, entry.error)


if __name__ == "__main__":
    main()
