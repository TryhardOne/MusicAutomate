"""Tests of autocue.corrections (cue comparison, track status, labels, the pass) and autocue.scancache.

The comparison and classification tests are pure and table-driven: synthetic written cues
(LedgerCue in a WriteEntry) against synthetic current cues (CueRecord in a TrackRecord).
The pass tests build tagged MP3 copies under tmp_path with tests/serato_fixtures.py (the
"tool-written" cues are the file's cues plus matching ledger events) and a ledger under
tmp_path; caches and locks live in the test's state folder. No test touches the library.
"""

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path

import pytest

import serato_fixtures as sf
from autocue import audio_identity, corrections, dataset, library, locks, registry, scancache, state, tagwrite
from autocue.audio_identity import FileDigests, file_digests
from autocue.corrections import (
    ADDED,
    DELETED,
    LABEL_STATUSES,
    MOVED,
    NEVER_AGAIN,
    NUDGE_MS,
    NUDGED,
    RECOLOURED,
    RENAMED,
    RESLOTTED,
    SAME_MS,
    UNCHANGED,
    CueChange,
    Status,
    classify,
    compare_cues,
    label_equivalent,
    label_target,
    run_pass,
    target_fingerprint,
)
from autocue.grid import Grid
from autocue.ledger import (
    MARKER_DESCS,
    OBSERVED,
    PLANNED,
    RESTORED,
    WRITE_FAILED,
    WRITTEN,
    Event,
    GridInfo,
    Ledger,
    LedgerCue,
    LedgerJournal,
    ModelRef,
    WriteEntry,
    cue_fingerprint,
    marker_digests,
    track_data,
)
from autocue.library import CueRecord, GridMarkers, TrackRecord, cue_class, scan_library
from autocue.paths import PROJECT_ROOT
from autocue.scancache import ScanCache
from autocue.serato_tags import BEATGRID, MARKERS2, CueEntry, Markers2Layout, parse_beatgrid, parse_markers2
from autocue.serato_tags import read_geobs
from autocue.serato_tags import serialize_markers2
from autocue.state import MACHINE_ENV, MachineNotAllowed

MODEL = ModelRef("werk-20261116", "2026-11-16T02:00:00", "C:/autocue/models/production",
                 {"t_cue": 0.45, "end_rule": "never"})
DIGEST = (1000, "a" * 64)
OTHER_DIGEST = (1000, "b" * 64)
STRICT = (1128, "c" * 64)
WRITE_GRID_RAW = sf.GRID_RAW  # one marker at 0.05 s, 150 bpm: bar b at 0.05 + 1.6 b s
REGRID_RAW = sf.beatgrid_frame(first_s=0.05 + sf.BAR_S)  # Serato re-analysed: bar numbers shift by one
GRID = Grid.from_beatgrid(parse_beatgrid(WRITE_GRID_RAW))
COLOR = "cc0000"  # one colour for every synthetic cue, so a changed slot never looks recoloured

# ----------------------------------------------------------------------------- synthetic entries and records


def _ms(bar: int, offset: int = 0) -> int:
    """Position of bar on the write-time grid plus offset ms."""
    return sf.bar_ms(bar, WRITE_GRID_RAW) + offset


def _spec(cue: tuple) -> tuple[int, int, str, int, str]:
    """(slot, bar[, name[, offset ms[, colour]]]) -> all five fields."""
    defaults = (None, None, "", 0, COLOR)
    return (*cue, *defaults[len(cue):])


def _written(cues: list[tuple]) -> list[LedgerCue]:
    result = []
    for cue in cues:
        slot, bar, name, offset, color = _spec(cue)
        result.append(LedgerCue(slot, _ms(bar, offset), name, color, cue_class(name), bar=bar, score=0.9))
    return result


def _entry(
    cues: list[tuple],
    *,
    grid: GridInfo | None = None,
    tolerant: tuple | None = DIGEST,
    strict: tuple | None = STRICT,
    restored: bool = False,
    origin: str = "cli",
    path: str = "C:/Musik/Techno/A.mp3",
) -> WriteEntry:
    """A written WriteEntry built from events directly (no ledger file)."""
    grid = grid if grid is not None else GridInfo.from_frame(WRITE_GRID_RAW)
    track = track_data(path, strict=strict, tolerant=tolerant)
    planned = Event(1, 1, PLANNED, "p" * 32, "2026-11-21T10:17:18.395590+00:00", "STUDIOPC", origin, "r1", None, {
        "track": track, "grid": grid.to_dict(), "markers_before": {d: None for d in MARKER_DESCS},
        "markers_after": {d: "d" * 64 for d in MARKER_DESCS}, "cues": [c.to_dict() for c in _written(cues)],
        "model": MODEL.to_dict(), "backup_record": "C:/b/r.json",
    })
    written = Event(1, 2, WRITTEN, "w" * 32, planned.time, "STUDIOPC", origin, "r1", planned.id, {"file": None})
    undo = Event(1, 3, RESTORED, "u" * 32, planned.time, "STUDIOPC", origin, "r2", planned.id,
                 {"backup_record": "C:/b/r.json", "mode": "strict", "kept": []}) if restored else None
    return WriteEntry(planned, written, undo)


def _record(cues: list[tuple], *, grid_raw: bytes | None = WRITE_GRID_RAW, error: str | None = None) -> TrackRecord:
    """A TrackRecord whose cues sit at the write-time grid's bar positions (plus offsets), bars on grid_raw."""
    grid = Grid.from_beatgrid(parse_beatgrid(grid_raw)) if grid_raw is not None else None
    records = []
    for cue in cues:
        slot, bar, name, offset, color = _spec(cue)
        pos = _ms(bar, offset)
        records.append(CueRecord(slot, pos, name, color, cue_class(name),
                                 bar=int(grid.nearest_bar(pos / 1000)[0]) if grid else None))
    beatgrid = parse_beatgrid(grid_raw) if grid_raw is not None else None
    markers = GridMarkers(list(beatgrid.positions_s), list(beatgrid.beats_to_next), beatgrid.bpm) if beatgrid else None
    return TrackRecord(
        id="abc", path="C:/Musik/Techno/A.mp3", rel_path="Techno/A.mp3", genre_folder="Techno", genre_cluster="techno",
        tcon=None, bpm_tag=None, duration_s=300.0, size=1, mtime=0.0, grid=markers, has_markers2=True,
        has_markers_v1=True, has_grid=grid is not None, usable=grid is not None and bool(records), cues=records,
        error=error,
    )


def _digests(tolerant: tuple = DIGEST, strict: tuple = STRICT) -> FileDigests:
    return FileDigests("C:/Musik/Techno/A.mp3", 2000, 1, 128, strict, tolerant)


BASE = [(0, 16), (1, 64), (2, 96, "last 32")]

# id, current cues, grid now, status, label, grid_changed, the non-"unchanged" change kinds
CASES = [
    ("identisch", BASE, WRITE_GRID_RAW, Status.UNVERAENDERT, False, False, []),
    ("1-ms-neu-kodiert", [(0, 16, "", 1), (1, 64, "", -1), (2, 96, "last 32")], WRITE_GRID_RAW,
     Status.UNVERAENDERT, False, False, []),
    ("30-ms-geschubst", [(0, 16), (1, 64, "", 30), (2, 96, "last 32")], WRITE_GRID_RAW,
     Status.UNVERAENDERT, False, False, [NUDGED]),
    ("ein-takt-verschoben", [(0, 16), (1, 65), (2, 96, "last 32")], WRITE_GRID_RAW,
     Status.KORRIGIERT, True, False, [MOVED]),
    ("einer-geloescht", [(0, 16), (2, 96, "last 32")], WRITE_GRID_RAW, Status.KORRIGIERT, True, False, [DELETED]),
    ("einer-dazu", [*BASE, (3, 80)], WRITE_GRID_RAW, Status.KORRIGIERT, True, False, [ADDED]),
    ("umbenannt-neue-klasse", [(0, 16, "last 32"), (1, 64), (2, 96, "last 32")], WRITE_GRID_RAW,
     Status.KORRIGIERT, True, False, [RENAMED]),
    ("umbenannt-gleiche-klasse", [(0, 16), (1, 64), (2, 96, "LAST 32!")], WRITE_GRID_RAW,
     Status.UNVERAENDERT, False, False, [RENAMED]),
    ("umgefaerbt", [(0, 16, "", 0, "00cc00"), (1, 64), (2, 96, "last 32")], WRITE_GRID_RAW,
     Status.UNVERAENDERT, False, False, [RECOLOURED]),
    ("slots-getauscht", [(1, 16), (0, 64), (2, 96, "last 32")], WRITE_GRID_RAW,
     Status.UNVERAENDERT, False, False, [RESLOTTED, RESLOTTED]),
    ("alle-geloescht", [], WRITE_GRID_RAW, Status.ENTFERNT, False, False, [DELETED, DELETED, DELETED]),
    ("alle-ersetzt", [(0, 8), (1, 40), (2, 100, "last 32")], WRITE_GRID_RAW,
     Status.EIGENE_CUES, True, False, [MOVED, MOVED, MOVED]),
    ("andere-slots-ersetzt", [(5, 8), (6, 40, "last 16")], WRITE_GRID_RAW,
     Status.EIGENE_CUES, True, False, [ADDED, ADDED, DELETED, DELETED, DELETED]),
    ("grid-neu-gleiche-ms", BASE, REGRID_RAW, Status.GRID_GEAENDERT, False, True, []),
    ("grid-neu-plus-verschoben", [(0, 16), (1, 66), (2, 96, "last 32")], REGRID_RAW,
     Status.KORRIGIERT, True, True, [MOVED]),
    # 200 ms off its bar line: training no longer learns bar 64 from it, so the target changed
    ("im-selben-takt-weggezogen", [(0, 16), (1, 64, "", 200), (2, 96, "last 32")], WRITE_GRID_RAW,
     Status.KORRIGIERT, True, False, [MOVED]),
    # a second cue on bar 16, a cue one beat after bar 40: changes, but the same training target
    ("zweiter-cue-im-selben-takt", [*BASE, (3, 16, "", 10)], WRITE_GRID_RAW, Status.KORRIGIERT, False, False,
     [ADDED]),
    ("cue-neben-der-taktlinie", [*BASE, (3, 40, "", 400)], WRITE_GRID_RAW, Status.KORRIGIERT, False, False, [ADDED]),
    ("geschubst-und-umbenannt", [(0, 16, "last 16", 20), (1, 64), (2, 96, "last 32")], WRITE_GRID_RAW,
     Status.KORRIGIERT, True, False, [NUDGED, RENAMED]),
    ("ohne-grid-verschoben", [(0, 16), (1, 65), (2, 96, "last 32")], None, Status.KORRIGIERT, False, True, [MOVED]),
]


@pytest.mark.parametrize(("case", "current", "grid_now", "status", "label", "grid_changed", "kinds"), CASES,
                         ids=[case[0] for case in CASES])
def test_classify_table(case, current, grid_now, status, label, grid_changed, kinds):
    entry = _entry(BASE)
    diff = classify(entry, _record(current, grid_raw=grid_now), _digests())
    assert (diff.status, diff.label, diff.grid_changed) == (status, label, grid_changed), diff.reason_de
    assert sorted(c.kind for c in diff.changes if c.kind != UNCHANGED) == sorted(kinds)
    assert diff.ref == entry.id and diff.path == entry.path and diff.model == "werk-20261116"
    assert diff.written == entry.planned.time and diff.origin == "cli"
    assert diff.fingerprint_now == cue_fingerprint((c.pos_ms, c.name) for c in diff.cues_now)
    assert len(diff.cues_now) == len(current)
    if grid_now is None:
        assert diff.label_fingerprint_now is None
    else:  # the fingerprint the training manifests use (registry.label_fingerprint of the scan record)
        record = _record(current, grid_raw=grid_now)
        assert diff.label_fingerprint_now == registry.label_fingerprint(record)
    if diff.label:  # a label has a label status and another training target on the grid now
        assert diff.status in LABEL_STATUSES
        grid = Grid.from_beatgrid(parse_beatgrid(grid_now))
        assert not label_equivalent(entry.cues, diff.cues_now, grid, duration_s=300.0)
        assert diff.label_fingerprint_now != target_fingerprint(label_target(entry.cues, grid, duration_s=300.0))


def test_a_cue_moved_by_one_bar_reports_from_and_to():
    diff = classify(_entry(BASE), _record([(0, 16), (1, 65), (2, 96, "last 32")]), _digests())
    (moved,) = [c for c in diff.changes if c.kind == MOVED]
    assert moved == CueChange(MOVED, slot_before=1, slot_after=1, bar_before=64, bar_after=65, ms_before=_ms(64),
                              ms_after=_ms(65), cls_before="none", cls_after="none")
    assert moved.to_dict() == {"kind": "moved", "slot_before": 1, "slot_after": 1, "bar_before": 64, "bar_after": 65,
                               "ms_before": _ms(64), "ms_after": _ms(65), "cls_before": "none", "cls_after": "none"}
    assert diff.reason_de == "von dir geändert: 1 verschoben"
    track = diff.to_dict()
    assert track["status"] == "korrigiert" and track["label"] is True and track["changes"] == [moved.to_dict()]
    assert set(track) == {"path", "ref", "written", "model", "origin", "status", "label", "grid_changed", "reason",
                          "changes"}


def test_a_regrid_is_compared_in_ms_only():
    diff = classify(_entry(BASE), _record(BASE, grid_raw=REGRID_RAW), _digests())
    assert diff.status == Status.GRID_GEAENDERT and not diff.label
    unchanged = [c for c in diff.changes if c.kind == UNCHANGED]
    assert [(c.bar_before, c.bar_after) for c in unchanged] == [(16, 15), (64, 63), (96, 95)]
    assert [c.bar for c in diff.cues_now] == [15, 63, 95]  # the bars of the grid now


def test_unchanged_reasons_name_the_small_changes():
    nudged = classify(_entry(BASE), _record([(0, 16, "", 30), (1, 64), (2, 96, "last 32")]), _digests())
    assert nudged.reason_de == "unverändert (nur leicht verschoben)"
    same_bar = classify(_entry(BASE), _record([*BASE, (3, 16, "", 10)]), _digests())
    assert same_bar.reason_de == "von dir geändert: 1 neu – kein Lernbeispiel (dieselben Takte und Cue-Arten)"
    no_grid = classify(_entry(BASE), _record([(0, 16), (1, 65), (2, 96, "last 32")], grid_raw=None), _digests())
    assert no_grid.reason_de.endswith("kein Lernbeispiel (kein Beatgrid)")


# ----------------------------------------------------------------------------- statuses before the cue rules


def test_audio_replaced_comes_before_restored_and_the_cue_rules():
    entry = _entry(BASE, restored=True)
    diff = classify(entry, _record([(0, 30)]), _digests(tolerant=OTHER_DIGEST))
    assert diff.status == Status.AUDIO_ERSETZT and not diff.label and diff.changes == ()
    assert [c.pos_ms for c in diff.cues_now] == [_ms(30)]
    # an ID3v1 rewrite changes only the strict digest
    assert classify(_entry(BASE), _record(BASE), _digests(strict=(1, "e" * 64))).status == Status.UNVERAENDERT
    # without a tolerant digest the strict one decides
    no_tolerant = _entry(BASE, tolerant=None)
    assert classify(no_tolerant, _record(BASE), _digests()).status == Status.UNVERAENDERT
    assert classify(no_tolerant, _record(BASE), _digests(strict=(1, "e" * 64))).status == Status.AUDIO_ERSETZT


def test_missing_and_unreadable_files():
    gone = classify(_entry(BASE), None, None)
    assert gone.status == Status.FEHLT and not gone.label and gone.cues_now == () and gone.changes == ()
    assert gone.fingerprint_now == cue_fingerprint([])
    broken = classify(_entry(BASE), _record(BASE, error="markers2: Markers2 header missing"), _digests())
    assert broken.status == Status.NICHT_LESBAR and "markers2" in broken.reason_de and not broken.label
    assert classify(_entry(BASE), _record(BASE), None).status == Status.NICHT_LESBAR
    assert classify(_entry(BASE), None, None, path="C:/neu.mp3").path == "C:/neu.mp3"


@pytest.mark.parametrize("current", [BASE, [(0, 16), (1, 65)], []], ids=["gleich", "geaendert", "leer"])
def test_a_restored_entry_is_zurueckgenommen_whatever_the_cues(current):
    diff = classify(_entry(BASE, restored=True), _record(current), _digests())
    assert diff.status == Status.ZURUECKGENOMMEN and not diff.label
    assert diff.status in NEVER_AGAIN


def test_own_grid_entries_are_judged_only_on_a_serato_grid():
    own = GridInfo.from_frame(WRITE_GRID_RAW, source="own", estimator="owngrid/1", confidence=0.8)
    entry = _entry(BASE, grid=own)
    for current in (BASE, [(0, 16), (1, 65), (2, 96, "last 32")], []):
        diff = classify(entry, _record(current, grid_raw=None), _digests())
        assert diff.status == Status.WARTET_AUF_SERATO_GRID and not diff.label
    same = classify(entry, _record(BASE), _digests())
    assert same.status == Status.GRID_GEAENDERT and same.grid_changed  # an own grid never is Serato's
    moved = classify(entry, _record([(0, 16), (1, 66), (2, 96, "last 32")]), _digests())
    assert moved.status == Status.KORRIGIERT and moved.label


def test_an_unknown_write_grid_compares_in_ms():
    unknown = GridInfo("serato", None, None, None, None, 0, evidence="unknown")
    entry = _entry(BASE, grid=unknown)
    assert entry.grid.grid() is None
    nudged = classify(entry, _record([(0, 16, "", 30), (1, 64), (2, 96, "last 32")]), _digests())
    assert nudged.status == Status.UNVERAENDERT and not nudged.grid_changed
    moved = classify(entry, _record([(0, 16), (1, 65), (2, 96, "last 32")]), _digests())
    assert moved.status == Status.KORRIGIERT and moved.label


def test_status_sets():
    assert LABEL_STATUSES == {Status.KORRIGIERT, Status.EIGENE_CUES}
    assert NEVER_AGAIN == {Status.ENTFERNT, Status.ZURUECKGENOMMEN}
    assert [s.value for s in corrections.COUNTED] == [
        "unveraendert", "korrigiert", "eigene_cues", "entfernt", "zurueckgenommen", "grid_geaendert",
        "audio_ersetzt", "fehlt", "nicht_lesbar"]
    assert SAME_MS == 1 and NUDGE_MS == 60


# ----------------------------------------------------------------------------- compare_cues and label_equivalent


def _current_ms(cues: list[tuple[int, int, str]]) -> list[CueRecord]:
    """CueRecords at raw positions (slot, ms, name) without a grid."""
    return [CueRecord(slot, ms, name, COLOR, cue_class(name)) for slot, ms, name in cues]


def _written_ms(cues: list[tuple[int, int, str]]) -> list[LedgerCue]:
    return [LedgerCue(slot, ms, name, COLOR, cue_class(name)) for slot, ms, name in cues]


def test_matching_maximises_pairs_before_closeness():
    # greedy by distance would pair 1055 with 1050 and leave 1000 alone
    changes = compare_cues(_written_ms([(0, 1000, ""), (1, 1055, "")]), _current_ms([(5, 1050, ""), (6, 1110, "")]),
                           grid_written=None, grid_now=None)
    assert [(c.kind, c.ms_before, c.ms_after) for c in changes if c.kind == NUDGED] == [
        (NUDGED, 1000, 1050), (NUDGED, 1055, 1110)]
    assert not [c for c in changes if c.kind in (DELETED, ADDED, MOVED)]


def test_matching_takes_the_closer_cue_and_leaves_the_other_added():
    changes = compare_cues(_written_ms([(0, 5000, "")]), _current_ms([(0, 5050, ""), (3, 5004, "")]),
                           grid_written=GRID, grid_now=GRID)
    assert [c.kind for c in changes] == [NUDGED, RESLOTTED, ADDED]
    assert (changes[0].ms_after, changes[2].ms_after, changes[2].slot_after) == (5004, 5050, 0)


def test_deleted_and_added_carry_only_their_side():
    changes = compare_cues(_written_ms([(0, 1000, "last 24")]), _current_ms([(1, 9000, "x")]), grid_written=GRID,
                           grid_now=GRID)
    deleted, added = changes
    assert deleted.to_dict() == {"kind": "deleted", "slot_before": 0, "bar_before": 1, "ms_before": 1000,
                                 "cls_before": "last24", "name_before": "last 24"}
    assert added.to_dict() == {"kind": "added", "slot_after": 1, "bar_after": 6, "ms_after": 9000,
                               "cls_after": "none", "name_after": "x"}


def test_unchanged_needs_the_same_bar_when_the_grid_is_the_same():
    # 30 ms around a bar line (20 ms before bar 10 -> 10 ms after it): the same nearest bar, nudged
    written = _written_ms([(0, _ms(10, -20), "")])
    current = _current_ms([(0, _ms(10, 10), "")])
    same = compare_cues(written, current, grid_written=GRID, grid_now=GRID)
    assert [c.kind for c in same] == [NUDGED]
    # 20 ms across the middle between bar 9 and bar 10 (800 ms): another bar, so not the same cue
    across = compare_cues(_written_ms([(0, _ms(10, -810), "")]), _current_ms([(0, _ms(10, -790), "")]),
                          grid_written=GRID, grid_now=GRID)
    assert [(c.kind, c.bar_before, c.bar_after) for c in across] == [(MOVED, 9, 10)]
    by_ms = compare_cues(_written_ms([(0, _ms(10, -810), "")]), _current_ms([(0, _ms(10, -790), "")]),
                         grid_written=None, grid_now=GRID)
    assert [c.kind for c in by_ms] == [NUDGED]  # without the same grid on both sides only ms count


@pytest.mark.parametrize(("kind", "cls_before", "cls_after", "relevant"), [
    (UNCHANGED, "none", "none", False), (NUDGED, "none", "none", False), (MOVED, "none", "none", True),
    (DELETED, "none", None, True), (ADDED, None, "last32", True), (RENAMED, "none", "last32", True),
    (RENAMED, "last32", "last32", False), (RECOLOURED, "none", "none", False), (RESLOTTED, "none", "none", False),
])
def test_label_relevant_changes(kind, cls_before, cls_after, relevant):
    assert CueChange(kind, cls_before=cls_before, cls_after=cls_after).label_relevant is relevant


@pytest.mark.parametrize(("a", "b", "with_grid", "without_grid"), [
    (BASE, BASE, True, True),
    (BASE, [(2, 96, "last 32"), (1, 64), (0, 16)], True, True),  # order and slots do not count
    (BASE, [(5, 16, "", 0, "00ff00"), (6, 64, "", 0, "123456"), (7, 96, "LAST 32!")], True, True),  # colours, names
    (BASE, [(0, 16, "", 30), (1, 64), (2, 96, "last 32")], True, True),  # nudged, still on the bar line
    (BASE, [(0, 16, "", 61), (1, 64), (2, 96, "last 32")], False, False),  # beyond HIT_TOL_MS: bar 16 is lost
    (BASE, [(0, 16, "", 300), (1, 64), (2, 96, "last 32")], False, False),
    (BASE, [(0, 17), (1, 64), (2, 96, "last 32")], False, False),
    (BASE, [(0, 16, "last 32"), (1, 64), (2, 96, "last 32")], False, False),  # class change
    (BASE, [(0, 16), (1, 64)], False, False),
    ([(0, 16)], [(0, 16), (1, 16, "", 10)], True, False),  # one cue per bar is learned
    (BASE, [*BASE, (3, 40, "", 400)], True, False),  # a cue one beat after a bar line is not learned
    ([(0, 16)], [(0, 16), (1, 16, "last 32", 10)], False, False),  # a named cue wins its bar in training
])
def test_label_equivalent_is_symmetric_and_compares_the_training_target(a, b, with_grid, without_grid):
    a, b = _written(a), _written(b)
    assert label_equivalent(a, b, GRID) is with_grid
    assert label_equivalent(b, a, GRID) is with_grid
    assert (label_target(a, GRID) == label_target(b, GRID)) is with_grid
    assert label_equivalent(a, b, None) is without_grid
    assert label_equivalent(b, a, None) is without_grid


def test_label_target_is_the_rule_of_the_training_labels():
    """The same {bar: class} as dataset.label_cues on the index's CueRecords of these cues."""
    cues = _written([(0, 16), (1, 64, "", 200), (2, 96, "last 32"), (3, 96, "", 5), (4, 40, "", 400), (5, 190)])
    records = _record([(0, 16), (1, 64, "", 200), (2, 96, "last 32"), (3, 96, "", 5), (4, 40, "", 400), (5, 190)])
    scanned = [library._cue_record(CueEntry(c.slot, c.pos_ms, (0, 0, 0), c.name), GRID) for c in records.cues]
    first, last = GRID.bar_range(300.0)
    kept, _ = dataset.label_cues(scanned, first, last)
    assert label_target(cues, GRID, duration_s=300.0) == {bar: scanned[i].cls for bar, i in kept.items()}
    assert label_target(cues, GRID, duration_s=300.0) == {16: "none", 96: "last32"}  # bar 190 is after the end
    assert label_target(cues, GRID) == {16: "none", 96: "last32", 190: "none"}  # no duration: every bar


@pytest.mark.parametrize("pairs", [
    [(16, "none"), (64, "none"), (96, "last32")],  # (bar, class), as a guard written from the bar view would pass
    [(_ms(16), "none")],  # (pos_ms, class)
], ids=["takt-paare", "ms-paare"])
def test_label_equivalent_refuses_bare_pairs(pairs):
    """Pairs leave open whether they hold bars or ms (bar numbers read as ms would always look equal)."""
    with pytest.raises(TypeError, match="Cue-Objekte"):
        label_equivalent(pairs, pairs, GRID)
    with pytest.raises(TypeError, match="Cue-Objekte"):
        label_equivalent(_written(BASE), pairs, None)
    with pytest.raises(TypeError, match="Cue-Objekte"):
        label_target(pairs, GRID)


def test_target_fingerprint_is_the_registry_label_fingerprint():
    record = _record([(0, 16), (1, 64, "", 200), (2, 96, "last 32")])
    target = label_target(record.cues, GRID, duration_s=record.duration_s)
    assert target == {16: "none", 96: "last32"}
    assert target_fingerprint(target) == registry.label_fingerprint(record)
    assert target_fingerprint(target) == cue_fingerprint([(96, "last32"), (16, "none")])


# ----------------------------------------------------------------------------- the pass over files

SECONDS = 20  # 12 bars of the 150 bpm test grid
TOOL_CUES = [(2, ""), (6, ""), (9, "last 32")]  # (bar, name) autocue "wrote", slots 0..2


@contextmanager
def _write_lock() -> Iterator[None]:
    if locks.write_lock_held():
        yield
        return
    with locks.write_lock(purpose="test"):
        yield


def _file_cues(cues: list[tuple[int, str]]) -> list[tuple[int, str]]:
    return [(sf.bar_ms(bar), name) for bar, name in cues]


class Library:
    """A tmp library (tmp_path/Library) with tool-written tracks, a ledger and caches."""

    def __init__(self, tmp_path: Path, serato_mp3) -> None:
        self.tmp_path = tmp_path
        self.root = tmp_path / "Library"
        self.make = serato_mp3
        self.ledger = Ledger(tmp_path / "ledger.jsonl")

    def tool_track(self, rel: str, cues: list[tuple[int, str]] = TOOL_CUES, *, origin: str = "cli",
                   outcome: str | None = WRITTEN, under: str = "Library", **options) -> tuple[Path, Event]:
        """A tagged copy holding cues, plus the planned + outcome events autocue's write would have left."""
        path = self.make(f"{under}/{rel}", seconds=SECONDS, cues=_file_cues(cues), **options)
        return path, self.record_write(path, cues, origin=origin, outcome=outcome)

    def record_write(self, path: Path, cues: list[tuple[int, str]], *, origin: str = "cli",
                     outcome: str | None = WRITTEN) -> Event:
        geobs = read_geobs(path)
        digests = file_digests(path)
        written = [LedgerCue(slot, sf.bar_ms(bar), name, bytes(sf.DEFAULT_CUE_COLORS[slot]).hex(), cue_class(name),
                             bar=bar, score=0.9) for slot, (bar, name) in enumerate(cues)]
        with _write_lock():
            planned = self.ledger.append(
                PLANNED, origin=origin, run="r1",
                track=track_data(path, strict=digests.strict, tolerant=digests.tolerant, library_root=self.root),
                grid=GridInfo.from_frame(geobs[BEATGRID]).to_dict(),
                markers_before={desc: None for desc in MARKER_DESCS}, markers_after=marker_digests(geobs),
                cues=[cue.to_dict() for cue in written], model=MODEL.to_dict(),
                proposal={"features_source": "audio", "genre_cluster": "techno"},
                backup_record=str(self.tmp_path / "backups" / f"{path.stem}.json"),
            )
            if outcome == WRITTEN:
                self.ledger.append(WRITTEN, origin=origin, run="r1", ref=planned.id, file=None, verified="read_back")
            elif outcome == WRITE_FAILED:
                self.ledger.append(WRITE_FAILED, origin=origin, run="r1", ref=planned.id, error="x",
                                   file_unchanged=True)  # outcome None: the writer died before appending one
        return planned

    def run(self, **options) -> corrections.PassResult:
        options.setdefault("library_root", self.root)
        return run_pass(self.ledger, **options)

    def mp3s(self) -> list[Path]:
        return sorted(self.tmp_path.rglob("*.mp3"))


@pytest.fixture
def lib(tmp_path, serato_mp3) -> Library:
    return Library(tmp_path, serato_mp3)


def _observed(ledger: Ledger) -> list[Event]:
    return [event for event in ledger.events() if event.event == OBSERVED]


def test_the_pass_observes_once_and_again_only_after_a_change(lib):
    a, planned_a = lib.tool_track("Techno/A.mp3")
    b, planned_b = lib.tool_track("House/B.mp3", id3v1=True)
    first = lib.run()
    assert [(d.ref, d.status, d.label) for d in first.diffs] == [
        (planned_a.id, Status.UNVERAENDERT, False), (planned_b.id, Status.UNVERAENDERT, False)]
    assert first.counts[Status.UNVERAENDERT] == 2 and sum(first.counts.values()) == 2
    assert set(first.counts) == set(corrections.COUNTED) and first.labels == {"korrigiert": 0, "eigene_cues": 0}
    assert not first.provisional and not first.serato_running and first.moved == [] and first.ambiguous == []
    observed = _observed(lib.ledger)
    assert observed == first.events and [e.ref for e in observed] == [planned_a.id, planned_b.id]
    data = observed[0].data
    assert observed[0].origin == "durchgang"
    assert data["status"] == "unveraendert" and data["label"] is False and data["provisional"] is False
    assert data["path"] == str(a.resolve()) and data["changes"] == [] and len(data["cues_now"]) == 3
    assert data["cues_fingerprint"] == cue_fingerprint((sf.bar_ms(bar), name) for bar, name in TOOL_CUES)
    assert "fingerprint" not in data  # two fingerprints, two names: cues (ms, name) and label (bar, class)
    assert data["label_fingerprint"] == target_fingerprint({bar: cue_class(name) for bar, name in TOOL_CUES})

    before = lib.ledger.path.read_bytes()
    assert lib.run().events == [] and lib.ledger.path.read_bytes() == before  # nothing changed: nothing appended

    sf.set_markers(a, _file_cues([(2, ""), (7, ""), (9, "last 32")]))  # the user moved one cue by a bar
    third = lib.run()
    assert [(d.status, d.label) for d in third.diffs] == [(Status.KORRIGIERT, True), (Status.UNVERAENDERT, False)]
    assert third.labels == {"korrigiert": 1, "eigene_cues": 0}
    (event,) = third.events
    assert event.ref == planned_a.id and event.data["status"] == "korrigiert" and event.data["label"] is True
    assert event.data["changes"] == [{"kind": "moved", "slot_before": 1, "slot_after": 1, "bar_before": 6,
                                      "bar_after": 7, "ms_before": sf.bar_ms(6), "ms_after": sf.bar_ms(7),
                                      "cls_before": "none", "cls_after": "none"}]
    assert lib.run().events == []
    assert Ledger(lib.ledger.path).entries()[planned_a.id].last_observed == event


def test_the_pass_records_the_outcome_of_a_write_whose_writer_died(lib):
    """planned without outcome, the file holds the written frames: the pass appends "written" once, so the
    entry no longer depends on the file (which may hold the old cues again later)."""
    path, planned = lib.tool_track("Techno/A.mp3", outcome=None)
    assert lib.ledger.entries()[planned.id].outcome is None
    dry = lib.run(append=False)
    assert dry.events == [] and [e.event for e in lib.ledger.events()] == [PLANNED]
    result = lib.run()
    written = result.events[0]
    assert (written.event, written.ref, written.run) == (WRITTEN, planned.id, "r1")
    stat = path.stat()
    assert written.data == {"file": {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}, "verified": "file",
                            "resolved_from_file": True}
    assert [e.event for e in result.events] == [WRITTEN, OBSERVED]
    sf.set_markers(path, [])  # the file no longer shows the write: the entry stays written
    entry = Ledger(lib.ledger.path).entries()[planned.id]
    assert entry.outcome == written and entry.status == "written"
    assert [e.event for e in lib.run().events] == [OBSERVED]  # entfernt now, no second outcome


def _resave(path: Path, how: str) -> None:
    """What Serato (or the user) may do to a file without touching a cue."""
    cues = _file_cues(TOOL_CUES)
    if how == "farbe":
        sf.set_markers(path, cues, color=sf.PINK)
    elif how == "loop":
        sf.set_markers(path, cues, sf.LOOP)
    elif how == "bpmlock":
        sf.set_markers(path, cues, bpmlock=sf.BPMLOCK_ON)
    elif how == "layout":
        raw = read_geobs(path)[MARKERS2]
        sf.set_geobs(path, {MARKERS2: serialize_markers2(parse_markers2(raw), Markers2Layout(padded_b64=True))})
    elif how == "id3v1":
        sf.set_id3v1(path, title="von Serato neu geschrieben")


@pytest.mark.parametrize("how", ["farbe", "loop", "bpmlock", "layout", "id3v1"])
def test_marker_bytes_never_count_as_a_change(lib, how):
    path, planned = lib.tool_track("Techno/A.mp3", id3v1=True)
    lib.run()
    markers, strict = marker_digests(read_geobs(path)), file_digests(path).strict
    _resave(path, how)
    if how == "id3v1":
        assert file_digests(path).strict != strict and marker_digests(read_geobs(path)) == markers
    else:
        assert marker_digests(read_geobs(path)) != planned.data["markers_after"]  # the bytes did change
    result = lib.run()
    (diff,) = result.diffs
    assert (diff.status, diff.label, diff.grid_changed) == (Status.UNVERAENDERT, False, False)
    assert [c.kind for c in diff.changes] == [UNCHANGED] * 3
    assert result.events == []  # same status, label and cues: no new observation


def test_the_pass_only_reads_music_files_and_reuses_its_caches(lib, monkeypatch):
    lib.tool_track("Techno/A.mp3")
    b, _ = lib.tool_track("House/B.mp3")
    gone, _ = lib.tool_track("Dance/C.mp3")
    gone.unlink()
    sf.set_markers(b, [])
    lib.make("Library/Techno/hand.mp3", seconds=SECONDS, cues=[(sf.bar_ms(3), "")])  # not tool-written
    snapshot = sf.snapshot(lib.mp3s())
    first = lib.run()
    assert [d.status for d in first.diffs] == [Status.UNVERAENDERT, Status.ENTFERNT, Status.FEHLT]
    assert sf.snapshot(lib.mp3s()) == snapshot
    assert state.scan_cache_path().is_file() and state.digest_cache_path().is_file()

    scans = ScanCache(library_root=lib.root)
    monkeypatch.setattr(audio_identity, "file_digests", lambda path: pytest.fail(f"digest computed again: {path}"))
    second = lib.run(scans=scans)
    assert scans.scanned == 0 and scans.hits == 2
    assert [d.status for d in second.diffs] == [d.status for d in first.diffs]
    assert sf.snapshot(lib.mp3s()) == snapshot


def test_a_moved_file_is_followed_with_a_unique_digest(lib):
    old, planned = lib.tool_track("Techno/A.mp3")
    new = lib.root / "House" / "A (neu).mp3"
    new.parent.mkdir(parents=True, exist_ok=True)
    os.replace(old, new)
    lib.make("Library/Techno/anders.mp3", seconds=SECONDS + 1)  # other audio: no candidate

    dry = lib.run(append=False)
    (diff,) = dry.diffs
    assert diff.path == str(new) and diff.status == Status.UNVERAENDERT
    assert dry.moved == [(str(old.resolve()), str(new))] and dry.events == []
    assert not [e for e in lib.ledger.events() if e.event in ("moved", OBSERVED)]

    result = lib.run()
    moved, observed = result.events
    assert moved.event == "moved" and moved.ref == planned.id and moved.data["to_path"] == str(new)
    assert observed.event == OBSERVED and observed.data["path"] == str(new)
    assert result.diffs[0].path == str(new) and result.moved == dry.moved
    assert lib.ledger.entries()[planned.id].path == str(new)
    assert lib.run().events == []


def test_two_candidates_leave_the_entry_missing_and_ambiguous(lib):
    old, planned = lib.tool_track("Techno/A.mp3")
    for folder in ("House", "Dance"):
        (lib.root / folder).mkdir(parents=True, exist_ok=True)
        shutil.copyfile(old, lib.root / folder / "A.mp3")
    old.unlink()
    result = lib.run()
    (diff,) = result.diffs
    assert diff.status == Status.FEHLT and not diff.label and "2 Dateien mit demselben Audio" in diff.reason_de
    assert result.ambiguous == [str(old.resolve())] and result.moved == []
    assert [e.event for e in result.events] == [OBSERVED]


def test_a_duplicate_without_the_tool_cues_never_inherits_the_entry(lib):
    """Fixed bug: Tech House/A.mp3, a copy with the same audio and no cues, was there all along; when the
    tool-cued House/A.mp3 was deleted, the entry followed the copy and classified it entfernt (never cued again)."""
    old, planned = lib.tool_track("House/A.mp3")
    duplicate = lib.make("Library/Tech House/A.mp3", seconds=SECONDS)  # same silent audio, no cues
    assert file_digests(duplicate).tolerant == file_digests(old).tolerant
    old.unlink()
    result = lib.run()
    (diff,) = result.diffs
    assert diff.status == Status.FEHLT and diff.path == str(old.resolve())
    assert "trägt die Cues von autocue nicht" in diff.reason_de
    assert result.moved == [] and result.ambiguous == [str(old.resolve())]
    assert not [e for e in lib.ledger.events() if e.event == "moved"]
    assert lib.ledger.entry_for_path(duplicate) is None


def test_a_moved_file_whose_cues_the_user_changed_is_still_followed(lib):
    old, planned = lib.tool_track("Techno/A.mp3")
    lib.run()  # observed with the tool's cues
    new = lib.root / "House" / "A.mp3"
    new.parent.mkdir(parents=True, exist_ok=True)
    os.replace(old, new)
    sf.set_markers(new, _file_cues([(2, ""), (7, ""), (9, "last 32")]))  # one cue moved by a bar, two survive
    result = lib.run()
    assert result.moved == [(str(old.resolve()), str(new))]
    assert [(d.path, d.status, d.label) for d in result.diffs] == [(str(new), Status.KORRIGIERT, True)]

    # replaced all cues, observed, then moved again: the observation knows the cues it carries now
    sf.set_markers(new, _file_cues([(1, ""), (5, "")]))
    assert [d.status for d in lib.run().diffs] == [Status.EIGENE_CUES]
    newer = lib.root / "Dance" / "A.mp3"
    newer.parent.mkdir(parents=True, exist_ok=True)
    os.replace(new, newer)
    result = lib.run()
    assert result.moved == [(str(new), str(newer))] and [d.status for d in result.diffs] == [Status.EIGENE_CUES]


def test_a_renamed_file_is_followed_when_new_audio_took_its_name(lib):
    """Fixed bug: Techno/A.mp3 renamed to 'A (alt).mp3' and a new song saved as Techno/A.mp3; the entry was
    closed as audio_ersetzt and the renamed file, which still carries the tool's cues, was never followed."""
    old, planned = lib.tool_track("Techno/A.mp3")
    renamed = old.with_name("A (alt).mp3")
    os.replace(old, renamed)
    lib.make("Library/Techno/A.mp3", seconds=SECONDS + 1)  # other audio under the old name
    dry = lib.run(append=False)
    assert dry.moved == [(str(old.resolve()), str(renamed))]
    assert [(d.path, d.status) for d in dry.diffs] == [(str(renamed), Status.UNVERAENDERT)]
    result = lib.run()
    assert [e.event for e in result.events] == ["moved", OBSERVED]
    assert lib.ledger.entries()[planned.id].path == str(renamed)
    assert lib.ledger.entry_for_path(old) is None  # the new song has no tool provenance

    # without a renamed copy the entry still closes as audio_ersetzt
    other, _ = lib.tool_track("House/B.mp3")
    other.unlink()
    lib.make("Library/House/B.mp3", seconds=SECONDS + 2)
    statuses = {d.path: d.status for d in lib.run().diffs}
    assert statuses[str(other.resolve())] == Status.AUDIO_ERSETZT


def test_serato_running_makes_the_pass_provisional(lib):
    old, planned = lib.tool_track("Techno/A.mp3")
    new = lib.root / "House" / "A.mp3"
    new.parent.mkdir(parents=True, exist_ok=True)
    os.replace(old, new)
    result = lib.run(serato_running=True)
    assert result.provisional and result.serato_running
    (event,) = result.events  # the observation, but no moved event while Serato runs
    assert event.event == OBSERVED and event.data["provisional"] is True and event.data["serato_running"] is True
    assert result.diffs[0].path == str(new)
    assert lib.run(serato_running=True).events == []
    confirmed = lib.run()
    assert [e.event for e in confirmed.events] == ["moved", OBSERVED]
    assert confirmed.events[1].data["provisional"] is False


def test_demo_failed_and_superseded_entries(lib):
    demo, demo_planned = lib.tool_track("vergleich/D.mp3", origin="demo", under="demo")
    lib.tool_track("Techno/F.mp3", outcome=WRITE_FAILED)
    path, older = lib.tool_track("Techno/A.mp3", [(2, ""), (4, "")])
    sf.set_markers(path, _file_cues(TOOL_CUES))  # rewritten later (--ersetzen) with the tool's new cues
    newer = lib.record_write(path, TOOL_CUES)
    result = lib.run()
    assert [(d.ref, d.status) for d in result.diffs] == [(newer.id, Status.UNVERAENDERT)]
    with_demo = lib.run(include_demo=True)
    assert [(d.ref, d.status) for d in with_demo.diffs] == [(demo_planned.id, Status.UNVERAENDERT),
                                                           (newer.id, Status.UNVERAENDERT)]
    assert not lib.ledger.entries()[demo_planned.id].can_claim_library(lib.root)


def test_restored_replaced_and_unreadable_files(lib):
    restored, planned = lib.tool_track("Techno/R.mp3")
    sf.set_markers(restored, [])
    with _write_lock():
        lib.ledger.append(RESTORED, origin="cli", ref=planned.id, backup_record="x.json", mode="strict", kept=[])
    replaced, _ = lib.tool_track("Techno/E.mp3")
    sf.flip_audio_byte(replaced)
    broken, _ = lib.tool_track("Techno/K.mp3")
    sf.set_geobs(broken, {MARKERS2: b"\x01\x01kaputt"})
    result = lib.run()
    assert [d.status for d in result.diffs] == [Status.ZURUECKGENOMMEN, Status.AUDIO_ERSETZT, Status.NICHT_LESBAR]
    assert not any(d.label for d in result.diffs)
    assert lib.run().events == []


def test_append_false_needs_neither_machine_nor_lock(lib, monkeypatch):
    lib.tool_track("Techno/A.mp3")
    before = lib.ledger.path.read_bytes()
    monkeypatch.setenv(MACHINE_ENV, "LAPTOP")
    monkeypatch.setattr(locks, "write_lock", lambda **kwargs: pytest.fail("the write lock was taken"))
    result = lib.run(append=False)
    assert [d.status for d in result.diffs] == [Status.UNVERAENDERT] and result.events == []
    with pytest.raises(MachineNotAllowed):
        lib.run()
    assert lib.ledger.path.read_bytes() == before


HOLDER = """
import sys, time
from autocue import locks
lock = locks.write_lock(purpose="anderer Durchgang").acquire()
print("gesperrt", flush=True)
time.sleep(60)
"""


def test_a_busy_write_lock_stops_the_appends(lib, monkeypatch):
    lib.tool_track("Techno/A.mp3")
    before = lib.ledger.path.read_bytes()
    monkeypatch.setattr(corrections, "LOCK_TIMEOUT_S", 0.3)
    child = subprocess.Popen([sys.executable, "-c", HOLDER], cwd=PROJECT_ROOT, stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == "gesperrt"
        with pytest.raises(locks.LockBusyError) as caught:
            lib.run()
        assert caught.value.holder["purpose"] == "anderer Durchgang"
        assert lib.ledger.path.read_bytes() == before
        assert lib.run(append=False).diffs[0].status == Status.UNVERAENDERT
    finally:
        child.kill()
        child.wait(timeout=30)
        child.stdout.close()
    monkeypatch.setattr(corrections, "LOCK_TIMEOUT_S", 10.0)  # Windows may release a killed holder's lock late
    assert [e.event for e in lib.run().events] == [OBSERVED]


def test_cues_written_by_tagwrite_through_the_journal(lib, tmp_path):
    path = lib.make("Library/Techno/J.mp3", seconds=SECONDS, id3v1=True)
    plan = tagwrite.plan_write(path, [(sf.bar_ms(2), ""), (sf.bar_ms(6), ""), (sf.bar_ms(9), "last 32")],
                               expected_grid=GRID)
    with _write_lock():
        journal = LedgerJournal(lib.ledger, run="r1", origin="cli", model=MODEL, library_root=lib.root)
        journal.bind(path, cues_meta=[{"pos_ms": sf.bar_ms(b), "bar": b, "score": 0.8} for b in (2, 6, 9)],
                     features_source="audio", genre_cluster="techno")
        planned_id = journal.planned(plan, tmp_path / "backups" / "j.json")
        tagwrite.apply_write(plan, tmp_path / "backups")
        journal.written(planned_id, path)
    assert lib.run().diffs[0].status == Status.UNVERAENDERT
    _resave(path, "layout")
    _resave(path, "id3v1")
    assert lib.run().diffs[0].status == Status.UNVERAENDERT
    sf.set_markers(path, [])
    gone = lib.run()
    assert gone.diffs[0].status == Status.ENTFERNT and not gone.diffs[0].label
    assert gone.events[0].data["changes"][0]["kind"] == DELETED


# ----------------------------------------------------------------------------- ScanCache


@pytest.fixture
def counted_scans(monkeypatch) -> list[Path]:
    """Every path scancache scans with library.scan_track."""
    scanned: list[Path] = []
    real = scancache.scan_track

    def scan(path: Path, root: Path) -> TrackRecord:
        scanned.append(path)
        return real(path, root)

    monkeypatch.setattr(scancache, "scan_track", scan)
    return scanned


def test_scan_cache_rescans_only_after_a_change_and_survives_a_save(lib, counted_scans, state_dir):
    path, _ = lib.tool_track("Techno/A.mp3")
    scans = ScanCache(library_root=lib.root)
    assert scans.path == state_dir / "cache" / "scan.jsonl"
    first = scans.record(path)
    assert asdict(first) == asdict(scan_library(lib.root, out_path=None)[0])
    assert asdict(scans.record(path)) == asdict(first) and len(counted_scans) == 1 and scans.hits == 1
    scans.save()
    again = ScanCache(library_root=lib.root)
    assert asdict(again.record(path)) == asdict(first) and len(counted_scans) == 1
    sf.set_markers(path, _file_cues([(3, "")]))
    changed = again.record(path)
    assert len(counted_scans) == 2 and [c.bar for c in changed.cues] == [3]


def test_scan_cache_hands_out_copies(lib):
    path, _ = lib.tool_track("Techno/A.mp3")
    scans = ScanCache(library_root=lib.root)
    positions = list(scans.record(path).grid.positions_s)
    record = scans.record(path)
    record.cues.clear()
    record.grid.positions_s.append(99.0)
    assert len(scans.record(path).cues) == 3 and scans.record(path).grid.positions_s == positions


def test_scan_cache_does_not_remember_errors(lib, counted_scans):
    path, _ = lib.tool_track("Techno/A.mp3")
    sf.set_geobs(path, {MARKERS2: b"\x01\x01kaputt"})
    scans = ScanCache(library_root=lib.root)
    assert scans.record(path).error and scans.record(path).error and len(counted_scans) == 2
    scans.save()
    assert not scans.path.exists()


def test_scan_cache_outside_the_library_and_scan_all(lib, tmp_path):
    inside, _ = lib.tool_track("Techno/A.mp3")
    lib.make("Library/House/B.mp3", seconds=SECONDS)
    outside = lib.make("Downloads/neu/X.mp3", seconds=SECONDS)
    scans = ScanCache(library_root=lib.root)
    record = scans.record(outside)
    assert (record.rel_path, record.genre_folder) == ("neu/X.mp3", "neu")
    assert scans.root_for(inside.resolve()) == lib.root.resolve()
    records = scans.scan_all()
    assert [asdict(r) for r in records] == [asdict(r) for r in scan_library(lib.root, out_path=None)]
    assert [r.rel_path for r in scans.scan_all(tmp_path / "Downloads")] == ["neu/X.mp3"]


def test_scan_cache_ignores_broken_lines(lib, counted_scans, tmp_path):
    path, _ = lib.tool_track("Techno/A.mp3")
    cache = tmp_path / "scan.jsonl"
    scans = ScanCache(cache, library_root=lib.root)
    scans.record(path)
    scans.save()
    (line,) = cache.read_text(encoding="utf-8").splitlines()
    assert json.loads(line)["v"] == scancache.SCAN_CACHE_VERSION
    cache.write_text(f"kaputt\n{line[:-20]}\n{line}\n{{}}\n", encoding="utf-8")
    again = ScanCache(cache, library_root=lib.root)
    again.record(path)
    assert len(counted_scans) == 1 and again.hits == 1  # only the good line counts
    damaged = json.loads(line)
    damaged["record"] = {"kaputt": 1}  # an envelope that fits, a record that does not
    cache.write_text(json.dumps(damaged) + "\n", encoding="utf-8")
    assert ScanCache(cache, library_root=lib.root).record(path).rel_path == "Techno/A.mp3"
    assert len(counted_scans) == 2
