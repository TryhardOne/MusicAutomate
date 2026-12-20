"""The backfill against the backup records of a reference library's write runs (reads the library, writes nothing there).

The pinned values lie in the reference file of the local library (besitzer.lokal.referenz.json,
key "backfill"; untracked, fixture library_reference): the runs with their number of records,
where each run's model and grid come from (the unchanged production.json or the run log; the
index, named by its evidence string, or the run CSV), the file names of the restored tracks and
of the tracks whose ID3v1 tag Serato re-saved. Every other record still carries exactly the
written marker frames. Skipped without the reference file, when data/backups no longer holds
exactly these run folders with these numbers of records, or without the library.

Only the test's state folder (AUTOCUE_STATE_DIR) and a ledger under tmp_path are written.
"""

from collections import Counter
from pathlib import Path

import pytest

import serato_fixtures as sf
from autocue import backfill, corrections, paths
from autocue.backfill import (
    FILE_MARKERS_AFTER,
    FILE_MARKERS_BEFORE,
    GRID_CSV,
    GRID_UNKNOWN,
    MODEL_PRODUCTION,
    MODEL_RUN_LOG,
    ORIGIN_BACKFILL,
    TOLERANT_RESAVE,
    TOLERANT_STRICT,
)
from autocue.corrections import Status
from autocue.ledger import ORIGIN_DEMO, RESTORED, Ledger
from autocue.paths import BACKUPS_DIR

pytestmark = pytest.mark.library

MODELS = {"production": MODEL_PRODUCTION, "run_log": MODEL_RUN_LOG}


def _nonzero(counts: dict) -> dict:
    return {key: n for key, n in counts.items() if n}


@pytest.fixture(scope="module")
def ref(library_reference) -> dict:
    """The "backfill" part of the reference file, with RUNS = {run folder: number of records}."""
    part = library_reference["backfill"]
    return part | {"RUNS": {run: item["records"] for run, item in part["runs"].items()}}


@pytest.fixture(scope="module")
def record_files(library_root, ref) -> list[Path]:
    """The records of the write runs in the reference file; skips when data/backups changed since."""
    folders = {p.name: sorted(p.glob("*.json")) for p in BACKUPS_DIR.iterdir() if p.is_dir()} \
        if BACKUPS_DIR.is_dir() else {}
    if {name: len(files) for name, files in folders.items()} != ref["RUNS"]:
        pytest.skip("data/backups no longer holds exactly the runs of the reference file")
    return [file for name in sorted(folders) for file in folders[name]]


def _track_paths(record_files: list[Path]) -> list[Path]:
    return [Path(backfill.load_record(file, origin=ORIGIN_BACKFILL, run=file.parent.name).path) for file in record_files]


def test_dry_run_against_the_real_records(record_files, state_dir, ref):
    total, runs = sum(ref["RUNS"].values()), ref["runs"]
    restored, resaved = ref["restored"], ref["resaved"]
    tracks = _track_paths(record_files)
    assert len(set(map(str, tracks))) == total and all(path.is_file() for path in tracks)
    before = sf.snapshot(tracks)
    report = backfill.import_backup_records(Ledger(), dry_run=True)
    assert report.problems == [] and report.events == [] and report.skipped == 0
    library = [item for item in report.records if item.origin == ORIGIN_BACKFILL]
    demo = [item for item in report.records if item.origin == ORIGIN_DEMO]
    assert len(library) == total and report.imported == len(report.records)
    assert Counter(item.run for item in library) == ref["RUNS"]
    assert Counter(item.file_state for item in library) == _nonzero(
        {FILE_MARKERS_AFTER: total - len(restored), FILE_MARKERS_BEFORE: len(restored)})
    assert [Path(item.path).name for item in library if item.restored] == restored
    grid = {"index": ref["index_evidence"], "csv": GRID_CSV}
    expected_grid = Counter()
    for item in runs.values():
        expected_grid[grid[item["grid"]]] += item["records"]
    assert Counter(item.evidence["grid"] for item in library) == expected_grid
    assert not any(item.evidence["grid"] == GRID_UNKNOWN for item in report.records)
    assert Counter((item.run, item.evidence["model"]) for item in library) == {
        (run, MODELS[item["model"]]): item["records"] for run, item in runs.items()
    }
    assert Counter(item.evidence["tolerant"] for item in library) == _nonzero(
        {TOLERANT_STRICT: total - len(resaved), TOLERANT_RESAVE: len(resaved)})
    assert [Path(item.path).name for item in library if item.evidence["tolerant"] == TOLERANT_RESAVE] == resaved
    assert all(not paths.is_inside(item.path, paths.LIBRARY_ROOT) for item in demo)
    assert not state_dir.exists()  # not even a cache
    assert sf.snapshot(tracks) == before  # nothing written: sizes, mtimes and bytes as before


def test_real_import_into_a_temporary_ledger_then_the_pass(record_files, tmp_path, ref):
    total, restored = sum(ref["RUNS"].values()), ref["restored"]
    tracks = _track_paths(record_files)
    before = {path: (path.stat().st_size, path.stat().st_mtime_ns) for path in tracks}
    ledger, report = backfill.import_into(tmp_path / "ledger.jsonl")
    assert report.problems == [] and report.restored == len(restored) and report.missing == 0
    entries = list(ledger.entries().values())
    library = [entry for entry in entries if entry.origin == ORIGIN_BACKFILL]
    assert len(library) == total and all(entry.can_claim_library() for entry in library)
    assert all(entry.model.version == "werk-20261116" and entry.model.decode["end_rule"] == "model"
               for entry in library)
    assert [Path(e.data["track"]["path"]).name for e in ledger.events() if e.event == RESTORED] == restored
    assert all(not entry.can_claim_library() for entry in entries if entry.origin == ORIGIN_DEMO)
    again = backfill.import_backup_records(ledger)
    assert again.events == [] and again.skipped == len(entries)
    result = corrections.run_pass(ledger, append=False)
    assert _nonzero(result.counts) == _nonzero({Status.UNVERAENDERT: total - len(restored),
                                                Status.ZURUECKGENOMMEN: len(restored)})
    assert result.labels == {"korrigiert": 0, "eigene_cues": 0} and result.moved == [] and result.ambiguous == []
    assert [Path(d.path).name for d in result.diffs if d.status == Status.ZURUECKGENOMMEN] == restored
    assert {path: (path.stat().st_size, path.stat().st_mtime_ns) for path in tracks} == before
