"""Drei 30-s-Fenster je Track lesen: 16 kHz mono, nur lesend.

Bei MP3s ohne Laengenangabe (Xing/Info-Kopf) schaetzt libsndfile die Laenge aus der Dateigroesse und
rechnet ein eingebettetes Cover mit: bei 9 MB Cover 431 s statt 197 s. Ein Fenster laege dann hinter dem
Ende. Liefert ein Fenster weniger als erwartet, wird die echte Laenge durch Lesen bis zum Ende bestimmt
und die Fenster daraus neu gelegt. Zu kurz geschaetzt wird so nicht (16.12.2026: 182 solche MP3s der
Library gegen ihre gezaehlten Rahmen geprueft, keine zu kurz).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np

from musicautomate.genre_sound import CENTERS, SAMPLE_RATE, WINDOW_S

MARGIN_S = 1.0  # Rand um das Fenster: die FFT-Umrechnung franst an den Enden aus
SHORT_SLACK_S = 1.0  # so viel darf am Ende fehlen (die Laenge im MP3-Kopf ist nicht auf den Rahmen genau)
SCAN_BLOCK_S = 20  # Blockgroesse beim Bestimmen der echten Laenge


class Unreadable(Exception):
    """Track nicht lesbar (Text deutsch, ohne Pfad)."""


def resample(x: np.ndarray, sr_in: int, sr_out: int) -> np.ndarray:
    """Umrechnung per FFT ueber das ganze Stueck (so entstanden die gemessenen Merkmale)."""
    if sr_in == sr_out or len(x) == 0:
        return x.astype(np.float32, copy=False)
    n_out = int(round(len(x) * sr_out / sr_in))
    spec = np.fft.rfft(x)
    bins = n_out // 2 + 1
    if bins <= len(spec):
        spec = spec[:bins]
    else:
        spec = np.concatenate([spec, np.zeros(bins - len(spec), dtype=spec.dtype)])
    return (np.fft.irfft(spec, n_out) * (n_out / len(x))).astype(np.float32)


def _default_opener(path: str) -> Any:
    import soundfile

    return soundfile.SoundFile(path, "r")


def _real_length(f: Any, sr: int) -> int:
    """Rahmen, die sich wirklich lesen lassen (einmal bis zum Ende, ohne etwas zu behalten)."""
    f.seek(0)
    total = 0
    while got := len(f.read(SCAN_BLOCK_S * sr, dtype="float32", always_2d=True)):
        total += got
    return total


def _windows(f: Any, n: int, sr: int) -> list[np.ndarray] | None:
    """Die drei Fenster bei n Rahmen Laenge; None, wenn eines davon zu wenig liefert."""
    margin = int(MARGIN_S * sr)
    length = int(WINDOW_S * sr)
    slack = int(SHORT_SLACK_S * sr)
    windows = []
    for center in CENTERS:
        start = int(center * n) - length // 2 - margin
        start = max(0, min(start, max(0, n - length - 2 * margin)))
        want = min(length + 2 * margin, n - start)
        f.seek(start)
        data = f.read(length + 2 * margin, dtype="float32", always_2d=True)
        if len(data) < max(1, want - slack):
            return None
        mono = resample(data.mean(axis=1), sr, SAMPLE_RATE)
        m = int(MARGIN_S * SAMPLE_RATE)
        target = int(WINDOW_S * SAMPLE_RATE)
        mono = mono[m:m + target] if len(mono) > target + m else mono[:target]
        windows.append(np.ascontiguousarray(mono, dtype=np.float32))
    return windows


def load_windows(path: str, *, opener: Callable[[str], Any] | None = None) -> list[np.ndarray]:
    """Drei Fenster (je bis 480 000 Werte); Unreadable, wenn die Datei kein Audio liefert."""
    try:
        with (opener or _default_opener)(path) as f:
            sr, n = int(f.samplerate), int(f.frames)
            if sr <= 0 or n <= 0:
                raise Unreadable("leer")
            windows = _windows(f, n, sr)
            if windows is None:
                n = _real_length(f, sr)
                windows = _windows(f, n, sr) if n > 0 else None
    except (Unreadable, MemoryError):
        raise
    except Exception as exc:  # noqa: BLE001 - soundfile/libsndfile, OSError, kaputte Kopfdaten
        raise Unreadable(f"{type(exc).__name__}: {exc}".splitlines()[0][:200]) from None
    if windows is None:
        raise Unreadable("leer")
    return windows
