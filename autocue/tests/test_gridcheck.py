"""Grid check (autocue.gridcheck) on synthetic grooves (tests/gridcheck_audio.py).

The thresholds were set by hand on real music of one library; these tests only show that
the port reaches the expected verdicts on clean synthetic drums and pins the known limits.
"""

import json
import os
from pathlib import Path

import numpy as np
import pytest

import gridcheck_audio as ga
import serato_fixtures
from autocue import gridcheck as gc
from autocue.audio import mp3_header
from autocue.features import FLUX_PEAK_LEAD_S, frame_features, header_lag_s
from autocue.paths import PROJECT_ROOT

DURATION_S = 180.0  # 3 min = 105 bars at 140 bpm, about 52 two-bar blocks


def check(y: np.ndarray) -> gc.GridCheck:
    return gc.check_grid(y, ga.GRID, ga.LAG_S)


# --------------------------------------------------------------------------- thresholds

# Every threshold named in the notes of the measurement template, with its value there.
# Not listed: REL_Z 0.25 (track_phase.py:17) - the template's path through analyze.py never uses it
# (analyze.py:245 takes its own threshold), so the module has no such constant.
HINWEISE = [
    ("LOUD_DB", 8.0), ("REF_BLOCKS", 8), ("MIN_STRONG", 12), ("FLAG_MS", 20.0), ("LOW_MS", 13.0),
    ("AUDIBLE_MS", 30.0), ("NEAR_BLOCKS", 3), ("AGREE_MS", 6.0), ("K_CORR", 0.75),
    ("LAM_PER_MS", 0.012), ("JUMP_COST", 0.9), ("REL_FRAC", 0.6),
    ("BINS_MID", 192), ("BINS_LOW", 48), ("BLOCK_BEATS", 8),
]
# Numbers written inline in the template code (file:line of the template).
INLINE = [
    ("PATH_FOLD", 4),  # analyze.py:236 fold=4
    ("PATH_SMOOTH", 1),  # analyze.py:236 smooth=1 (the template notes name the default SMOOTH 2 of track_phase.py:16)
    ("EDGE_MARGIN_S", 0.4),  # gridscan.py:73
    ("SILENT_BLOCK_DB", -120.0),  # gridscan.py:89
    ("LOUD_FLOOR_DB", -60.0), ("LOUD_PERCENTILE", 90),  # analyze.py:243
    ("ZTHR_MIN", 0.12), ("ZTHR_REL", 0.4),  # analyze.py:245
    ("MIN_RMS_DB", -40.0),  # analyze.py:246
    ("PAIR_SPLIT_MS", 6.0),  # analyze.py:48
    ("SUSTAIN_RUN", 4),  # analyze.py:52
    ("OVER_RUN", 3),  # analyze.py:223
    ("XC_HALF", 2),  # analyze.py:145
    ("XC_GOOD", 0.4),  # analyze.py:278
    ("FLIP_CONTEXT", 4), ("FLIP_STEADY", 3), ("FLIP_MIN_MS", 8.0),  # analyze.py:315-320
    ("LANDMARKS", 3), ("LANDMARK_MIN", 0.4),  # analyze.py:342
    ("PEAK_MIN", 0.3),  # analyze.py:352
    ("LANDMARK_TOL_MS", 5.0),  # analyze.py:359
    ("REDUCE_MIN_MS", 1.0),  # analyze.py:367
    ("FIT_TOL_MIN_MS", 3.5), ("FIT_TOL_REL", 0.12),  # analyze.py:387
    ("DRIFT_SPAN_FRAC", 0.7),  # analyze.py:395
    ("STEP_LEVEL_MS", 6.0),  # analyze.py:411, 417
    ("LIVE_MIN_STEPS", 3), ("LIVE_RESID_FRAC", 0.25),  # analyze.py:418
    ("QUIET_MID_DB", -3.0),  # analyze.py:479
    ("HIGH_CORR", 0.7), ("HIGH_FRAC", 0.6),  # analyze.py:480
    ("MEDIUM_CORR", 0.5), ("MEDIUM_FRAC", 0.4),  # analyze.py:482
]


@pytest.mark.parametrize(("name", "value"), HINWEISE + INLINE, ids=[n for n, _ in HINWEISE + INLINE])
def test_every_template_threshold_has_the_template_value(name, value):
    assert getattr(gc, name) == value
    assert type(getattr(gc, name)) is type(value)


def test_time_axis_uses_the_flux_peak_lead_of_features():
    assert FLUX_PEAK_LEAD_S == 0.014  # the template notes: minus FLUX_PEAK_LEAD_S (14 ms)


# --------------------------------------------------------------------------- verdicts


def test_stable_grid_is_ok():
    result = check(ga.render(ga.GRID, ga.LAG_S, DURATION_S))
    assert (result.state, result.confidence, result.from_bar) == ("ok", None, None)


@pytest.mark.parametrize("by_s", [0.040, -0.035])
def test_phase_jump_is_flagged_from_about_the_jump_bar(by_s):
    result = check(ga.render(ga.GRID, ga.LAG_S, DURATION_S, offset_s=ga.jump_at(bar=60, by_s=by_s)))
    assert result.state == "abweichung"
    assert result.confidence in ("hoch", "mittel")
    assert abs(result.from_bar - 60) <= 2


@pytest.mark.parametrize("bar", [60, 61, 62, 63])
def test_from_bar_lies_up_to_two_bars_after_the_jump(bar):
    """Pins the documented lag of from_bar: the block at the jump already carries the offset
    but is not confirmed, because the pattern correlation spans XC_HALF blocks on each side."""
    result = check(ga.render(ga.GRID, ga.LAG_S, DURATION_S, offset_s=ga.jump_at(bar=bar, by_s=0.04)))
    assert result.state == "abweichung"
    assert bar <= result.from_bar <= bar + 2


@pytest.mark.parametrize(("centre", "from_bar"), [(-1.75, 0), (0.25, 0), (1.0, 0), (1.25, 0), (2.5, 1), (89.5, 88)])
def test_from_bar_is_never_negative(centre, from_bar):
    """A deviation that already holds before the first grid marker is reported "from bar 0".

    Real case (2026-12-04): the template's block centre
    was -1.75 (the audio starts some bars before the first marker), the port answered from_bar -3 -
    MusicAutomate would have shown "ab Takt -2". The contract counts from_bar from 0.
    """
    res = {"verdict": "judged", "confirmed_sustained_err_ms": 60.0, "kind": "live_or_variable_tempo",
           "xc_median_corr": 0.9, "confirmed_frac": 0.9, "quiet_temp": False, "over20_from_bar": centre}
    result = gc._verdict(res)
    assert (result.state, result.confidence, result.from_bar) == ("abweichung", "hoch", from_bar)


@pytest.mark.parametrize(
    ("kind", "sustained_ms", "state", "confidence", "reason"),
    [
        ("temporary_offset", 60.0, "unbekannt", None, "flagged:high:temporary_offset"),
        ("temporary_offset", 25.0, "unbekannt", None, "flagged:medium:temporary_offset"),
        ("phase_jumps", 60.0, "abweichung", "hoch", "flagged:high"),
        ("phase_jumps", 25.0, "abweichung", "mittel", "flagged:medium"),
    ],
)
def test_temporary_offset_is_not_reported(kind, sustained_ms, state, confidence, reason):
    """An offset that later returns to the old level is not reported as a deviation.

    Real cases (re-measured by hand on 2026-12-04): both entries of the template's kind
    "temporary_offset" that were checked were false alarms (one medium, one low): one sound
    layer sat about 15 ms late in a quiet break while the grid was right before and after. Deliberate departure from the
    template; a deviation in several steps (kind "phase_jumps") is still reported.
    """
    res = {"verdict": "judged", "confirmed_sustained_err_ms": sustained_ms, "kind": kind,
           "xc_median_corr": 0.9, "confirmed_frac": 0.9, "quiet_temp": False, "over20_from_bar": 69.5}
    result = gc._verdict(res)
    assert (result.state, result.confidence, result.reason) == (state, confidence, reason)
    assert result.from_bar == (None if state == "unbekannt" else 68)


def test_slightly_wrong_tempo_is_flagged():
    # audio 0.05 bpm faster than the grid: about 45 ms ahead after 3 minutes
    result = check(ga.render(ga.GRID, ga.LAG_S, DURATION_S, offset_s=ga.tempo_off(140.05 / 140.0)))
    assert result.state == "abweichung"
    assert result.confidence in ("hoch", "mittel")
    assert 0 < result.from_bar < 105


def test_kick_change_without_shift_is_not_flagged():
    result = check(ga.render(ga.GRID, ga.LAG_S, DURATION_S, kick_variant_from_bar=50))
    assert result.state != "abweichung"


def test_kick_change_with_soft_attack_and_without_clap_is_not_flagged():
    # The new clickless kick is the only element left in the 150-2500 Hz band; its slow
    # attack alone does not read as a shift (the false alarm below needs the hard cut).
    y = ga.render(ga.GRID, ga.LAG_S, DURATION_S, kick_variant_from_bar=50, kick_variant=2, clap_until_bar=50)
    assert check(y).state != "abweichung"


def test_breakdown_without_beats_is_not_flagged():
    result = check(ga.render(ga.GRID, ga.LAG_S, DURATION_S, silent_bars=(40, 56)))
    assert result.state != "abweichung"


def test_too_short_track_is_unknown():
    result = check(ga.render(ga.GRID, ga.LAG_S, 30.0))
    assert (result.state, result.confidence, result.from_bar) == ("unbekannt", None, None)
    assert result.reason == "too_few_beats"


SPB_S = 60.0 / ga.GRID.bpm


@pytest.mark.parametrize(
    "by_s",
    [
        SPB_S,  # the template notes: beat-phase profiles cannot see a shift by a whole beat
        SPB_S / 4 - 0.007,  # the template notes: 7 ms short of a whole sixteenth reads as -7 ms
    ],
    ids=["ganzer_schlag", "fast_ein_sechzehntel"],
)
def test_known_limits_go_undetected(by_s):
    """Pins the documented blind spots: "ok" means "nothing found", not "proven right"."""
    result = check(ga.render(ga.GRID, ga.LAG_S, DURATION_S, offset_s=ga.jump_at(bar=60, by_s=by_s)))
    assert result.state == "ok"


def test_known_false_alarm_new_transient_off_the_sixteenth_lattice():
    """Pins a documented false alarm (gridcheck docstring): from bar 50 the kick is replaced by
    one cut off hard 0.3 s after the beat (a click 128 ms before the next beat, 21 ms off the
    16th-note lattice) and the clap stops. The grid stays right, yet the template's logic reads
    a phase jump with medium confidence; the old kick peak falls below PEAK_MIN, so the
    landmark refutation does not fire."""
    y = ga.render(ga.GRID, ga.LAG_S, 300.0, kick_variant_from_bar=50, kick_variant=3, clap_until_bar=50)
    result = check(y)
    assert (result.state, result.confidence) == ("abweichung", "mittel")


def test_given_frame_features_are_used_as_they_are():
    y = ga.render(ga.GRID, ga.LAG_S, DURATION_S, offset_s=ga.jump_at(bar=60, by_s=0.04))
    assert gc.check_grid(y, ga.GRID, ga.LAG_S, frames=frame_features(y)) == check(y)


# --------------------------------------------------------------------------- never in the way


def test_result_has_no_milliseconds():
    result = check(ga.render(ga.GRID, ga.LAG_S, DURATION_S, offset_s=ga.jump_at(bar=60, by_s=0.04)))
    assert result.as_dict() == {"state": "abweichung", "confidence": result.confidence, "from_bar": result.from_bar}
    assert isinstance(result.from_bar, int) and not isinstance(result.from_bar, bool)
    assert "ms" not in result.reason


def test_an_error_inside_the_check_gives_unknown(monkeypatch):
    def broken(*args, **kwargs):
        raise FloatingPointError("kaputt")

    monkeypatch.setattr(gc, "_phase_path", broken)
    result = check(ga.render(ga.GRID, ga.LAG_S, 60.0))
    assert (result.state, result.confidence, result.from_bar) == ("unbekannt", None, None)
    assert result.reason == "error: FloatingPointError"


def test_unusable_input_gives_unknown():
    assert gc.check_grid(np.zeros(0, np.float32), ga.GRID, ga.LAG_S).state == "unbekannt"
    assert gc.check_grid(None, ga.GRID, ga.LAG_S).state == "unbekannt"  # type: ignore[arg-type]
    assert gc.check_grid(ga.render(ga.GRID, ga.LAG_S, 60.0), None, ga.LAG_S).state == "unbekannt"  # type: ignore[arg-type]


# --------------------------------------------------------------------------- files and the tool


def tagged_mp3(tmp_path: Path, name: str, y: np.ndarray, *, beatgrid: bool = True) -> Path:
    """A Serato-tagged MP3 of y whose grid is ga.GRID moved to the file's own header lag."""
    (tmp_path / "src").mkdir(exist_ok=True)
    source = ga.to_mp3(y, tmp_path / "src" / f"{name}.mp3")
    lag = header_lag_s(mp3_header(source))
    # The groove was rendered for ga.LAG_S; Serato places it lag later than the decoded audio.
    frame = serato_fixtures.beatgrid_frame(ga.GRID.positions_s[0] - ga.LAG_S + lag, ga.GRID.bpm) if beatgrid else None
    return serato_fixtures.write_tagged(source, tmp_path / "Library" / f"{name}.mp3", beatgrid=frame)


def _tree(root: Path) -> dict[str, tuple[int, int]]:
    return {p.relative_to(root).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns) for p in root.rglob("*") if p.is_file()}


def test_check_file_and_the_tool_only_read(tmp_path, capsys):
    jump = tagged_mp3(tmp_path, "jump", ga.render(ga.GRID, ga.LAG_S, DURATION_S, offset_s=ga.jump_at(bar=60, by_s=0.04)))
    stable = tagged_mp3(tmp_path, "stable", ga.render(ga.GRID, ga.LAG_S, DURATION_S))
    no_grid = tagged_mp3(tmp_path, "nogrid", ga.render(ga.GRID, ga.LAG_S, 60.0), beatgrid=False)
    missing = tmp_path / "Library" / "fehlt.mp3"
    files = [jump, stable, no_grid, missing]
    library_before, code_before = _tree(tmp_path / "Library"), _tree(PROJECT_ROOT)
    contents = {p: p.read_bytes() for p in files[:3]}

    assert gc.check_file(jump).state == "abweichung"
    assert gc.main([os.fspath(p) for p in files]) == 0

    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [line["path"] for line in lines] == [os.fspath(p) for p in files]
    assert all(set(line) == {"path", "state", "confidence", "from_bar"} for line in lines)
    assert lines[0]["state"] == "abweichung" and abs(lines[0]["from_bar"] - 60) <= 2
    assert lines[1] == {"path": os.fspath(stable), "state": "ok", "confidence": None, "from_bar": None}
    assert lines[2]["state"] == lines[3]["state"] == "unbekannt"
    assert _tree(tmp_path / "Library") == library_before
    assert _tree(PROJECT_ROOT) == code_before
    assert all(p.read_bytes() == data for p, data in contents.items())


def test_tool_without_files_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as exc:
        gc.main([])
    assert exc.value.code == 2
