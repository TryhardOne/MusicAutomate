"""A small deterministic stand-in for the production model, used by test_predict and test_cli.

It is importable as a module (tests/ is on sys.path under pytest; the end-to-end check puts
it on PYTHONPATH), so production.json can name it like a real model class.
"""

import json
from pathlib import Path
from typing import Self

import numpy as np
from numpy.typing import NDArray

from autocue.dataset import TrackInput
from autocue.decode import DecodeParams
from autocue.predict import save_production

CLUSTER_GAIN = {"techno": 1.1, "house": 1.2, "hardcore": 1.3, "dance": 1.4, "other": 1.0}


class FakeCueModel:
    """Unnamed cues where the bar loudness rises, "last 32/24/16" around the biggest rise."""

    def __init__(self, gain: float = 1.0) -> None:
        self.gain = gain

    def predict_proba(self, track: TrackInput) -> NDArray[np.float32]:
        loudness = track.features.mel_mean.astype(np.float64).mean(axis=(1, 2))
        rise = np.diff(loudness, prepend=loudness[0])
        z = (rise - rise.mean()) / (rise.std() + 1e-9)
        gain = self.gain * CLUSTER_GAIN[track.genre_cluster]
        p = np.zeros((track.n_bars, 4))
        p[:, 0] = 0.5 / (1.0 + np.exp(-gain * z + 1.0)) + 0.3
        anchor = int(np.argmax(z)) - 16
        for column, offset in ((1, 0), (2, 8), (3, 16)):
            if 0 <= anchor + offset < track.n_bars:
                p[anchor + offset] = 0.0
                p[anchor + offset, column] = 0.9
        return p.astype(np.float32)

    def save(self, path: Path) -> None:
        path.mkdir(parents=True, exist_ok=True)
        (path / "fake.json").write_text(json.dumps({"gain": self.gain}), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> Self:
        return cls(**json.loads((path / "fake.json").read_text(encoding="utf-8")))


def write_production(path: Path, *, gain: float = 1.0, **meta) -> Path:
    """A production directory holding a FakeCueModel; returns the directory."""
    meta = {"recipe": "fake", "tracks": 0, "cv": {"f1": 0.5}, **meta}
    save_production(FakeCueModel(gain), DecodeParams(), meta, path)
    return path
