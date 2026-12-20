import os
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from autocue import features as F
from autocue.audio import SR, mp3_header
from autocue.grid import Grid
from autocue.library import GridMarkers, TrackRecord, load_index
from autocue.paths import INDEX_PATH

SINGLE = Grid((0.3,), (), 150.0)
# 120 bpm for 4 bars, about 167 bpm for 8 bars, then 140 bpm.
MULTI = Grid((0.5, 8.5, 20.0), (16, 32), 140.0)
SILENT_DB = 10 * np.log10(F.POWER_FLOOR)


def kick(seed: int = 0) -> np.ndarray:
    """A short kick drum: pitch-swept sine body plus a noise click."""
    t = np.arange(int(0.2 * SR)) / SR
    freq = 50 + 130 * np.exp(-t / 0.015)
    body = np.sin(2 * np.pi * np.cumsum(freq) / SR) * np.exp(-t / 0.08)
    click = np.random.default_rng(seed).standard_normal(len(t)) * np.exp(-t / 0.002) * 0.3
    return (0.5 * (body + click)).astype(np.float32)


def render(onsets_s: np.ndarray, duration_s: float) -> np.ndarray:
    """Kicks at the given decoded times on a faint noise floor."""
    y = np.random.default_rng(1).standard_normal(int(duration_s * SR)).astype(np.float32) * 1e-4
    hit = kick()
    for t in onsets_s:
        i = int(round(t * SR))
        if 0 <= i < len(y):
            n = min(len(hit), len(y) - i)
            y[i:i + n] += hit[:n]
    return y


def kicks_on_grid(grid: Grid, lag_s: float, duration_s: float) -> np.ndarray:
    """Kicks on every grid beat, placed on the decoded timeline (Serato time - lag)."""
    first = int(np.ceil(grid.beat_index(0.0)))
    last = int(np.floor(grid.beat_index(duration_s)))
    return render(np.asarray(grid.beat_time(np.arange(first, last + 1))) - lag_s, duration_s)


def inner_bars(steps: F.StepFeatures, duration_s: float, lag_s: float) -> np.ndarray:
    """Rows of bars whose audio lies completely inside the signal."""
    next_bar = np.append(steps.bar_time[1:], np.inf)
    return np.where((steps.bar_time - lag_s > 0.1) & (next_bar - lag_s < duration_s - 0.1))[0]


@pytest.mark.parametrize("grid", [SINGLE, MULTI])
def test_kicks_land_in_the_first_sixteenth_of_each_beat(grid):
    lag, duration = 0.043, 30.0
    y = kicks_on_grid(grid, lag, duration)
    frames = F.frame_features(y)
    steps = F.step_features(frames, grid, lag, frames.audio_s + lag)
    rows = inner_bars(steps, duration, lag)
    assert len(rows) >= 8
    per_beat = (len(rows), F.BEATS_PER_BAR, F.STEPS_PER_BEAT)
    for band in range(3):
        flux = steps.flux[rows, :, band].astype(np.float64).reshape(per_beat)
        assert np.all(np.argmax(flux, axis=2) == 0), f"flux band {band}"
    low_mel = steps.mel_max[rows, :, :4].astype(np.float64).mean(axis=2).reshape(per_beat)
    assert np.all(low_mel[:, :, 0] > low_mel[:, :, 1:].max(axis=2) + 6.0)


def test_bar_lines_follow_the_grid_across_tempo_changes():
    lag = 0.02
    frames = F.frame_features(np.zeros(int(30 * SR), np.float32))
    steps = F.step_features(frames, MULTI, lag, frames.audio_s + lag)
    assert np.array_equal(steps.bar_index, np.arange(steps.bar_index[0], steps.bar_index[-1] + 1))
    assert np.allclose(steps.bar_time, MULTI.bar_time(steps.bar_index), atol=1e-5)
    boundaries = F.step_boundaries(MULTI, int(steps.bar_index[0]), len(steps.bar_index))
    assert np.allclose(boundaries[:-1:F.STEPS_PER_BAR], steps.bar_time.astype(np.float64) - F.STEP_LEAD_S, atol=1e-5)
    assert np.all(np.diff(boundaries) > 0)


@pytest.mark.parametrize("past_bar_6", [-0.005, 0.005, 0.8])
def test_bars_cover_every_bar_starting_inside_the_audio(past_bar_6):
    lag = 0.043
    duration = SINGLE.bar_time(6) + past_bar_6 - lag  # Serato end = bar 6 + past_bar_6
    frames = F.frame_features(np.zeros(round(duration * SR), np.float32))
    steps = F.step_features(frames, SINGLE, lag, frames.audio_s + lag)
    candidates = np.arange(-10, 100)
    starts = SINGLE.bar_time(candidates)
    expected = candidates[(starts >= 0) & (starts < frames.audio_s + lag)]
    assert np.array_equal(steps.bar_index, expected)
    assert (steps.bar_index[-1] == 6) == (past_bar_6 > 0)


def test_audio_beyond_the_end_is_silence():
    lag, duration = 0.043, 12.0
    y = kicks_on_grid(SINGLE, lag, duration)
    frames = F.frame_features(y)
    steps = F.step_features(frames, SINGLE, lag, frames.audio_s + lag)
    starts = F.step_boundaries(SINGLE, int(steps.bar_index[0]), len(steps.bar_index))[:-1] - lag
    after_end = starts.reshape(len(steps.bar_index), F.STEPS_PER_BAR) > duration + 0.05
    assert after_end.any()
    assert np.all(steps.mel_mean[after_end] == np.float16(SILENT_DB))
    assert np.all(steps.mel_max[after_end] == np.float16(SILENT_DB))
    assert np.all(steps.flux[after_end] == 0)


@pytest.mark.parametrize("true_lag", [-0.01, 0.0, 0.043, 0.1])
def test_lag_estimate_recovers_a_known_shift(true_lag):
    grid = Grid((0.25,), (), 128.0)
    y = kicks_on_grid(grid, true_lag, 40.0)
    feats = F.features_from_signal(y, grid, fallback_lag_s=true_lag + 0.006)
    assert feats.lag.lag_s == pytest.approx(true_lag, abs=0.0015)
    assert feats.lag.strength > F.LAG_MIN_STRENGTH
    assert feats.lag_source == "track"
    assert feats.lag_s == feats.lag.lag_s
    assert feats.duration_s == pytest.approx(40.0 + feats.lag_s)


def test_lag_far_from_header_model_falls_back():
    grid = Grid((0.25,), (), 128.0)
    y = kicks_on_grid(grid, 0.043, 40.0)
    feats = F.features_from_signal(y, grid, fallback_lag_s=0.043 + 2 * F.LAG_MAX_DEVIATION_S)
    assert feats.lag.lag_s == pytest.approx(0.043, abs=0.0015)
    assert (feats.lag_source, feats.lag_s) == ("header", feats.fallback_lag_s)


def test_signal_without_beats_falls_back():
    noise = np.random.default_rng(2).standard_normal(int(30 * SR)).astype(np.float32) * 0.1
    feats = F.features_from_signal(noise, SINGLE, fallback_lag_s=0.043)
    assert feats.lag.strength < F.LAG_MIN_STRENGTH
    assert (feats.lag_source, feats.lag_s) == ("header", 0.043)


def test_cache_arrays_match_the_contract():
    feats = F.features_from_signal(kicks_on_grid(SINGLE, 0.043, 20.0), SINGLE, fallback_lag_s=0.043)
    arrays = feats.arrays()
    assert tuple(arrays) == F.CACHE_ARRAYS
    n_bars = len(arrays["bar_index"])
    expected = {
        "mel_mean": ((n_bars, 16, 32), np.float16),
        "mel_max": ((n_bars, 16, 32), np.float16),
        "flux": ((n_bars, 16, 3), np.float16),
        "bar_index": ((n_bars,), np.int32),
        "bar_time": ((n_bars,), np.float32),
        "lag_s": ((), np.float64),
        "duration_s": ((), np.float64),
        "sr": ((), np.int32),
        "feature_version": ((), np.int32),
    }
    assert {k: (v.shape, v.dtype) for k, v in arrays.items()} == expected
    assert int(arrays["sr"]) == SR and int(arrays["feature_version"]) == F.FEATURE_VERSION
    assert np.all(np.isfinite(arrays["mel_mean"])) and np.all(arrays["mel_max"] >= arrays["mel_mean"])


def test_save_and_load_round_trip(tmp_path):
    feats = F.features_from_signal(kicks_on_grid(SINGLE, 0.043, 12.0), SINGLE, fallback_lag_s=0.043)
    path = F.cache_path("abc123", tmp_path)
    F.save_features(feats, path)
    assert [p.name for p in tmp_path.iterdir()] == ["abc123.npz"]
    loaded = F.load_features("abc123", tmp_path)
    for name, value in feats.arrays().items():
        assert loaded[name].dtype == value.dtype
        assert np.array_equal(loaded[name], value)


# --------------------------------------------------------------------------- MP3 + batch


def make_mp3(path: Path, onsets_s: np.ndarray, duration_s: float) -> Path:
    """Encode kicks at the given source times to a LAME-tagged MP3 at 44.1 kHz."""
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not on PATH")
    wav = path.with_suffix(".wav")
    y = render(onsets_s, duration_s)
    sf.write(wav, y, SR, subtype="FLOAT")
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(wav), "-ar", "44100", "-ac", "2", "-codec:a", "libmp3lame",
         "-b:a", "192k", str(path)],
        check=True,
    )
    wav.unlink()
    return path


def make_record(path: Path, grid: Grid) -> TrackRecord:
    stat = path.stat()
    return TrackRecord(
        id=path.stem, path=path.as_posix(), rel_path=path.name, genre_folder="", genre_cluster="other",
        tcon=None, bpm_tag=None, duration_s=None, size=stat.st_size, mtime=stat.st_mtime,
        grid=GridMarkers(list(grid.positions_s), list(grid.beats_to_next), grid.bpm),
        has_markers2=False, has_markers_v1=False, has_grid=True, usable=False,
    )


def test_mp3_end_to_end_lag_matches_the_header_model(tmp_path):
    source_grid = Grid((0.5,), (), 140.0)
    onsets = np.asarray(source_grid.beat_time(np.arange(0, 60)))
    path = make_mp3(tmp_path / "kicks.mp3", onsets, 30.0)
    expected = F.header_lag_s(mp3_header(path))
    assert expected == pytest.approx(F.SERATO_BASE_LAG_S + (1152 + 576 + 529) / 44100)
    # Serato would show the source beats `expected` seconds later.
    serato_grid = Grid((0.5 + expected,), (), 140.0)
    feats = F.extract_features(path, serato_grid)
    assert feats.lag.lag_s == pytest.approx(expected, abs=0.002)
    assert feats.lag_source == "track"


def test_batch_fills_cache_and_resumes(tmp_path, monkeypatch):
    for var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMBA_NUM_THREADS"):
        monkeypatch.setenv(var, os.environ.get(var, ""))  # run_batch sets them; restore afterwards
    onsets = np.asarray(Grid((0.3,), (), 150.0).beat_time(np.arange(0, 40)))
    grid = Grid((0.3 + F.SERATO_BASE_LAG_S + (1152 + 576 + 529) / 44100,), (), 150.0)
    records = [make_record(make_mp3(tmp_path / f"t{i}.mp3", onsets, 15.0), grid) for i in range(2)]
    cache = tmp_path / "cache"
    entries = F.run_batch(records, cache, workers=2)
    assert sorted(e.id for e in entries) == ["t0", "t1"]
    assert all(e.ok and e.lag_source == "track" and e.header_group == "lame" for e in entries), entries
    assert all(F.cache_path(r.id, cache).exists() for r in records)
    assert F.pending_records(records, cache) == []

    os.utime(records[0].path, (1_700_000_000, 1_700_000_000))
    changed = make_record(Path(records[0].path), grid)
    assert F.pending_records([changed, records[1]], cache) == [changed]

    stale = F.process_record(records[0], cache)  # index says the old mtime
    assert not stale.ok and "verändert" in stale.error
    manifest = F.load_manifest(cache)
    assert manifest["t1"].ok and manifest["t1"].n_bars == len(F.load_features("t1", cache)["bar_index"])


def test_track_without_grid_is_reported(tmp_path):
    path = make_mp3(tmp_path / "nogrid.mp3", np.array([1.0]), 3.0)
    record = make_record(path, SINGLE)
    record.has_grid = False
    entry = F.process_record(record, tmp_path)
    assert not entry.ok and "Beatgrid" in entry.error


# --------------------------------------------------------------------------- real library


@pytest.mark.library
def test_smoke_on_five_library_tracks(library_root):
    if not INDEX_PATH.exists():
        pytest.skip("data/index.jsonl missing")
    usable = sorted((r for r in load_index() if r.usable), key=lambda r: r.id)
    picks = [r for r in usable if len(r.grid.positions_s) == 1][:4] + [r for r in usable if len(r.grid.positions_s) > 1][:1]
    before = {r.path: os.stat(r.path).st_mtime_ns for r in picks}
    for record in picks:
        feats = F.extract_track(record)
        arrays = feats.arrays()
        n_bars = len(arrays["bar_index"])
        assert arrays["mel_mean"].shape == (n_bars, 16, 32) and n_bars > 32
        assert np.all(np.isfinite(arrays["mel_mean"])) and np.all(np.isfinite(arrays["flux"]))
        assert np.allclose(arrays["bar_time"], record.beat_grid().bar_time(arrays["bar_index"]), atol=1e-4)
        assert abs(feats.lag_s - feats.fallback_lag_s) <= F.LAG_MAX_DEVIATION_S
        assert -0.02 < feats.lag_s < 0.08
        cue_bars = [c.bar for c in record.cues if c.on_bar]
        assert all(arrays["bar_index"][0] <= b <= arrays["bar_index"][-1] for b in cue_bars)
    assert {r.path: os.stat(r.path).st_mtime_ns for r in picks} == before
