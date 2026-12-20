"""A small synthetic library for the tests of the training run (`import lernlauf_audio`).

Every track is the groove of tests/gridcheck_audio.py (kick, clap, hi-hat at 140 bpm on the
grid gridcheck_audio.GRID) with one breakdown: no drums, only a quiet pad, in bars
breakdown[0] .. breakdown[1] - 1. The hot cues follow a fixed rule a model can learn from the
audio: one on the first bar of the breakdown, one on the drop (the first bar after it) and one
eight bars after the drop. The tags carry the Serato grid of gridcheck_audio.GRID, so the cues
sit on its bar lines.

    specs = rule_tracks(10)                                   # 10 tracks, breakdowns at varying bars
    paths = write_library(tmp_path / "Library", specs, cache)  # tagged MP3s under Techno/
Rendering costs a decode-sized numpy run and one ffmpeg call per track; cache (a folder) keeps
the rendered MP3 audio by spec, so a test session renders each track once.
"""

import shutil
from dataclasses import dataclass
from pathlib import Path

import gridcheck_audio as ga
import serato_fixtures as sf

BARS = 40  # bars of a track (68.6 s at 140 bpm)
GRID_FRAME = sf.beatgrid_frame(ga.GRID.positions_s[0], ga.GRID.bpm)


@dataclass(frozen=True)
class TrackSpec:
    """One track: file name below the genre folder, breakdown bars (first, end) and whether it has cues."""

    name: str
    breakdown: tuple[int, int]
    cued: bool = True
    bars: int = BARS

    @property
    def cue_bars(self) -> tuple[int, ...]:
        return (self.breakdown[0], self.breakdown[1], self.breakdown[1] + 8)


def cue_ms(bar: int) -> int:
    """Serato position (ms) of the bar line of bar on the test grid."""
    return sf.bar_ms(bar, GRID_FRAME)


def rule_tracks(n: int, *, prefix: str = "Artist", cued: bool = True) -> list[TrackSpec]:
    """n tracks with distinct names and breakdowns of 4 or 8 bars starting at bar 8, 12, 16 or 20."""
    starts, lengths = (8, 12, 16, 20), (4, 8)
    return [
        TrackSpec(f"{prefix}{i} - Title{i}.mp3", (starts[i % 4], starts[i % 4] + lengths[(i // 4) % 2]), cued)
        for i in range(n)
    ]


def new_tracks() -> list[TrackSpec]:
    """Two uncued tracks: breakdowns as in rule_tracks, but longer, so no audio is a copy of a rule track's."""
    return [TrackSpec("Neu0 - Title0.mp3", (8, 12), cued=False, bars=48),
            TrackSpec("Neu1 - Title1.mp3", (12, 16), cued=False, bars=44)]


def rendered(spec: TrackSpec, cache: Path) -> Path:
    """The untagged MP3 of the spec's audio, rendered once into cache."""
    path = Path(cache) / f"groove_{spec.bars}_{spec.breakdown[0]}_{spec.breakdown[1]}.mp3"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        duration_s = float(ga.GRID.bar_time(spec.bars)) + 0.3
        tmp = path.with_name(path.stem + ".part.mp3")
        ga.to_mp3(ga.render(ga.GRID, ga.LAG_S, duration_s, silent_bars=spec.breakdown), tmp)
        shutil.move(tmp, path)
    return path


def write_track(spec: TrackSpec, target: Path, cache: Path, *, cues: list[tuple[int, str]] | None = None) -> Path:
    """A tagged copy of the spec's audio at target: Serato grid, the rule's cues (or cues given as (ms, name))."""
    if cues is None:
        cues = [(cue_ms(bar), "") for bar in spec.cue_bars] if spec.cued else []
    return sf.write_tagged(rendered(spec, cache), target, cues=cues, beatgrid=GRID_FRAME)


def write_library(root: Path, specs: list[TrackSpec], cache: Path, *, folder: str = "Techno") -> dict[str, Path]:
    """Tagged MP3s root/folder/<name> for the specs, by name."""
    return {spec.name: write_track(spec, Path(root) / folder / spec.name, cache) for spec in specs}
