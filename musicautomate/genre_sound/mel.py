"""Log-Mel-Spektrogramm wie MAESTs Merkmals-Extraktor, aber eigener Code und auf dem Rechengeraet.

Referenz: feature_extraction_maest.py der festen Modell-Revision (Test gegen
tests/data/genre_mel_reference.npz). Die Referenz rechnet in numpy und braucht je Fenster rund
eine Sekunde; torch.stft auf der Karte erledigt drei Fenster in Millisekunden.
"""

from __future__ import annotations

import math

import numpy as np
import torch

from musicautomate.genre_sound import SAMPLE_RATE, WINDOW_S

N_FFT = 512
HOP = 256
N_MELS = 96
FRAMES = 1876
WINDOW_SAMPLES = int(SAMPLE_RATE * WINDOW_S)
MEAN = 2.06755686098554
STD = 1.268292820667291
MEL_FLOOR = 1e-30

_filters: dict[str, torch.Tensor] = {}
_windows: dict[str, torch.Tensor] = {}


def _hz_to_mel(f: np.ndarray) -> np.ndarray:
    f = np.asarray(f, dtype=np.float64)
    mel = 3.0 * f / 200.0
    logstep = 27.0 / math.log(6.4)
    high = f >= 1000.0
    return np.where(high, 15.0 + np.log(np.maximum(f, 1e-10) / 1000.0) * logstep, mel)


def _mel_to_hz(m: np.ndarray) -> np.ndarray:
    m = np.asarray(m, dtype=np.float64)
    f = 200.0 * m / 3.0
    logstep = math.log(6.4) / 27.0
    return np.where(m >= 15.0, 1000.0 * np.exp(logstep * (m - 15.0)), f)


def mel_filter_bank() -> np.ndarray:
    """(257, 96) Dreiecksfilter, Slaney-Skala und -Normierung (wie librosa/transformers)."""
    fft_freqs = np.linspace(0, SAMPLE_RATE // 2, N_FFT // 2 + 1)
    mels = np.linspace(_hz_to_mel(0.0), _hz_to_mel(SAMPLE_RATE / 2), N_MELS + 2)
    edges = _mel_to_hz(mels)
    diff = np.diff(edges)
    slopes = edges[None, :] - fft_freqs[:, None]
    down = -slopes[:, :-2] / diff[:-1]
    up = slopes[:, 2:] / diff[1:]
    bank = np.maximum(0.0, np.minimum(down, up))
    bank *= (2.0 / (edges[2:N_MELS + 2] - edges[:N_MELS]))[None, :]
    return bank


def _cached(device: torch.device) -> tuple[torch.Tensor, torch.Tensor]:
    key = str(device)
    if key not in _filters:
        _filters[key] = torch.tensor(mel_filter_bank(), dtype=torch.float32, device=device)
        _windows[key] = torch.hann_window(N_FFT, periodic=True, dtype=torch.float32, device=device)
    return _filters[key], _windows[key]


def log_mel(waves: torch.Tensor) -> torch.Tensor:
    """(b, n) Mono-16-kHz-Fenster -> (b, 1876, 96) normierte Log-Mel-Werte, auf dem Geraet von waves.

    Kuerzere Fenster werden mit Stille aufgefuellt: ihr Log-Mel ist 0 wie das Polster der Referenz.
    """
    waves = waves.to(torch.float32)
    if waves.shape[-1] < WINDOW_SAMPLES:
        waves = torch.nn.functional.pad(waves, (0, WINDOW_SAMPLES - waves.shape[-1]))
    waves = waves[..., :WINDOW_SAMPLES]
    bank, window = _cached(waves.device)
    spec = torch.stft(waves, n_fft=N_FFT, hop_length=HOP, window=window, center=True, pad_mode="constant",
                      return_complex=True)
    power = spec.real ** 2 + spec.imag ** 2  # (b, 257, frames)
    mel = torch.matmul(power.transpose(1, 2), bank).clamp_min(MEL_FLOOR)  # (b, frames, 96)
    mel = torch.log10(1.0 + mel * 10000.0)
    mel = mel[:, :FRAMES]
    if mel.shape[1] < FRAMES:
        mel = torch.nn.functional.pad(mel, (0, 0, 0, FRAMES - mel.shape[1]))
    return (mel - MEAN) / (2.0 * STD)
