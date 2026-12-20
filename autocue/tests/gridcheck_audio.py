"""Synthetic dance tracks for the grid check tests (`import gridcheck_audio`).

A track is a four-on-the-floor groove rendered with numpy at autocue.audio.SR: a kick on
every beat, a clap on beats 2 and 4 and a hi-hat on every off-beat, on a faint noise
floor. Beat k sounds at the decoded time grid.beat_time(k) - lag_s + offset_s(k), so the
grid is right where offset_s is 0. Nothing here reads or writes files except to_mp3, which
writes only the path it is given.

    y = render(GRID, LAG_S, 180.0)                                     # grid matches the audio
    y = render(GRID, LAG_S, 180.0, offset_s=jump_at(bar=40, by_s=0.04))  # phase jump at bar 40
"""

import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from numpy.typing import NDArray

from autocue.audio import SR
from autocue.grid import BEATS_PER_BAR, Grid

GRID = Grid((0.25,), (), 140.0)  # one marker, 140 bpm: 0.4286 s per beat, 1.714 s per bar
LAG_S = 0.043  # Serato time minus decoded time, as in tests/test_features.py

type Offset = Callable[[NDArray[np.float64]], NDArray[np.float64]]


def kick(variant: int = 0) -> NDArray[np.float32]:
    """A kick drum: pitch-swept sine body plus a noise click (variant 1: other tone, softer attack).

    Variants 2 and 3: a clickless kick with a 15 ms linear attack, 0.3 s long; variant 2 fades
    out over its last 30 ms, variant 3 is cut off hard, which adds a broadband click 0.3 s
    after every beat (the sample of the known false alarm in tests/test_gridcheck.py).
    """
    t = np.arange(int(0.25 * SR)) / SR
    if variant == 0:
        freq = 50 + 130 * np.exp(-t / 0.015)
        body = np.sin(2 * np.pi * np.cumsum(freq) / SR) * np.exp(-t / 0.08)
        click = np.random.default_rng(10).standard_normal(len(t)) * np.exp(-t / 0.002) * 0.3
        return (0.5 * (body + click)).astype(np.float32)
    if variant == 1:
        freq = 42 + 90 * np.exp(-t / 0.03)
        body = np.sin(2 * np.pi * np.cumsum(freq) / SR) * np.exp(-t / 0.15) * np.minimum(t / 0.004, 1.0)
        click = np.random.default_rng(11).standard_normal(len(t)) * np.exp(-t / 0.006) * 0.15
        return (0.55 * (body + click)).astype(np.float32)
    t = np.arange(int(0.3 * SR)) / SR
    freq = 45 + 60 * np.exp(-t / 0.04)
    body = np.sin(2 * np.pi * np.cumsum(freq) / SR) * np.exp(-t / 0.2) * np.minimum(t / 0.015, 1.0)
    if variant == 2:
        body *= np.clip((0.3 - t) / 0.03, 0.0, 1.0)
    return (0.6 * body).astype(np.float32)


def clap() -> NDArray[np.float32]:
    """A clap: band-limited noise burst (mostly 600-2500 Hz) with a short decay."""
    t = np.arange(int(0.12 * SR)) / SR
    noise = np.random.default_rng(12).standard_normal(len(t))
    spectrum = np.fft.rfft(noise)
    freqs = np.fft.rfftfreq(len(t), 1 / SR)
    spectrum[(freqs < 600) | (freqs > 2500)] = 0
    return (0.25 * np.fft.irfft(spectrum, len(t)) / np.abs(np.fft.irfft(spectrum, len(t))).max() * np.exp(-t / 0.03)).astype(np.float32)


def hat() -> NDArray[np.float32]:
    """A closed hi-hat: high-passed noise (above 5 kHz) with a very short decay."""
    t = np.arange(int(0.05 * SR)) / SR
    noise = np.random.default_rng(13).standard_normal(len(t))
    spectrum = np.fft.rfft(noise)
    spectrum[np.fft.rfftfreq(len(t), 1 / SR) < 5000] = 0
    sig = np.fft.irfft(spectrum, len(t))
    return (0.08 * sig / np.abs(sig).max() * np.exp(-t / 0.01)).astype(np.float32)


def no_offset(k: NDArray[np.float64]) -> NDArray[np.float64]:
    return np.zeros_like(k)


def jump_at(bar: int, by_s: float) -> Offset:
    """The audio moves by by_s seconds against the grid from bar `bar` on (beat 4*bar)."""
    return lambda k: np.where(k >= bar * BEATS_PER_BAR, by_s, 0.0)


def tempo_off(factor: float, grid: Grid = GRID) -> Offset:
    """The audio plays at grid tempo * factor, starting together with the grid at beat 0."""
    spb = 60.0 / grid.bpm
    return lambda k: k * spb / factor - k * spb


def render(
    grid: Grid,
    lag_s: float,
    duration_s: float,
    *,
    offset_s: Offset = no_offset,
    silent_bars: tuple[int, int] | None = None,
    kick_variant_from_bar: int | None = None,
    kick_variant: int = 1,
    clap_until_bar: int | None = None,
) -> NDArray[np.float32]:
    """Decoded mono signal of the groove (see the module docstring).

    silent_bars (first, end): a breakdown without any drum in bars first..end-1, held by a
    quiet pad chord. kick_variant_from_bar: kick(kick_variant) from that bar on (same timing).
    clap_until_bar: no clap from that bar on.
    """
    n = int(duration_s * SR)
    y = np.random.default_rng(1).standard_normal(n).astype(np.float32) * 1e-4
    first = int(np.ceil(grid.beat_index(lag_s)))
    last = int(np.floor(grid.beat_index(duration_s + lag_s)))
    ks = np.arange(first, last + 1, dtype=np.float64)
    beat_s = np.asarray(grid.beat_time(ks)) - lag_s + offset_s(ks)
    spb = np.diff(np.append(beat_s, beat_s[-1] + 60.0 / grid.bpm))
    kicks = (kick(0), kick(kick_variant))
    clap_hit, hat_hit = clap(), hat()
    for k, t, step in zip(ks.astype(int), beat_s, spb):
        bar = k // BEATS_PER_BAR
        if silent_bars is not None and silent_bars[0] <= bar < silent_bars[1]:
            continue
        variant = 1 if kick_variant_from_bar is not None and bar >= kick_variant_from_bar else 0
        _add(y, kicks[variant], t)
        if k % 2 == 1 and (clap_until_bar is None or bar < clap_until_bar):
            _add(y, clap_hit, t)
        _add(y, hat_hit, t + step / 2)
    if silent_bars is not None:
        a = max(0, int((grid.bar_time(silent_bars[0]) - lag_s) * SR))
        b = min(n, int((grid.bar_time(silent_bars[1]) - lag_s) * SR))
        tt = np.arange(b - a) / SR
        y[a:b] += (0.01 * sum(np.sin(2 * np.pi * f * tt) for f in (220.0, 277.2, 329.6))).astype(np.float32)
    return y


def _add(y: NDArray[np.float32], hit: NDArray[np.float32], t: float) -> None:
    i = int(round(t * SR))
    if 0 <= i < len(y):
        m = min(len(hit), len(y) - i)
        y[i:i + m] += hit[:m]


def to_mp3(y: NDArray[np.float32], path: Path) -> Path:
    """Encode a signal to a LAME-tagged 44.1 kHz stereo MP3 without ID3 tag (skips without ffmpeg)."""
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not on PATH")
    wav = path.with_suffix(".wav")
    sf.write(wav, y, SR, subtype="FLOAT")
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(wav), "-ar", "44100", "-ac", "2", "-codec:a", "libmp3lame",
         "-b:a", "192k", "-id3v2_version", "0", "-write_xing", "1", str(path)],
        check=True,
    )
    wav.unlink()
    return path
