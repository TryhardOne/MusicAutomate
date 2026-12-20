"""Tests of autocue.backfill and the "ledger-import" command on synthetic backup records.

Every track is a tagged copy of a silent MP3 under tmp_path (tests/serato_fixtures.py). The
writes "from before the ledger" are made by today's tagwrite.apply_write into those copies
(outside the library at that moment, so without a journal) and their records turned into
format /2, as the tool wrote them until 2026-11-21. Run CSVs, run logs, the index and the
factory production.json are fakes under tmp_path; the ledger lies in the test's state folder.
Nothing here reads or writes the music library.
"""

import base64
import csv
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pytest

import serato_fixtures as sf
from autocue import backfill, cli, corrections, paths, registry, state, tagwrite
from autocue.audio_identity import file_digests
from autocue.backfill import (
    ACTION_COMPLETED,
    ACTION_ERROR,
    ACTION_NEW,
    ACTION_PRESENT,
    FILE_CUES_BEFORE,
    FILE_MARKERS_AFTER,
    FILE_MARKERS_BEFORE,
    FILE_MISSING,
    GRID_CSV,
    GRID_ON_BAR,
    GRID_RECORD,
    GRID_UNKNOWN,
    MODEL_PRODUCTION,
    MODEL_RUN_LOG,
    MODEL_UNKNOWN,
    ORIGIN_BACKFILL,
    RESTORE_BEFORE_LEDGER,
    TOLERANT_CHANGED,
    TOLERANT_MISSING,
    TOLERANT_RECORD,
    TOLERANT_RESAVE,
    TOLERANT_STRICT,
    import_backup_records,
    import_mirror,
)
from autocue.corrections import Status
from autocue.ledger import (
    ENTRY_WRITTEN,
    ORIGIN_DEMO,
    PLANNED,
    RESTORED,
    WRITTEN,
    Ledger,
    LedgerCorrupt,
    LedgerError,
    marker_digests,
)
from autocue.library import scan_library, track_id, write_index
from autocue.paths import PROJECT_ROOT
from autocue.serato_tags import BEATGRID, read_geobs
from autocue.state import MACHINE_ENV, MachineNotAllowed

INDEX_EVIDENCE = "index_20261115_equal"
INDEX_TIME = datetime(2026, 11, 15, 21, 46).timestamp()  # the index is older than every write
PRODUCTION_TIME = datetime(2026, 11, 16, 1, 57, 44).timestamp()
CREATED = "2026-11-16T02:00:00"
DECODE = {"t_cue": 0.45, "min_gap": 2, "t_last32": 0.25, "t_last24": 0.3, "t_last16": 0.3, "joint": 0.5, "max_cues": 8}
RUN_INDEXED = "20261121-021252"  # CSV + run log; its tracks are in the index
RUN_NEW = "20261121-111714"  # CSV + run log; its tracks came after the index
RUN_NO_LOG = "20261121-020606"  # neither CSV nor run log
CUES = [(4, ""), (8, ""), (20, "last 32"), (28, "last 24"), (32, "last 16")]  # (bar, name) on the test grid
SCORES = [0.5364, 0.9552, 0.9683, 0.4756, 0.5416]


def _time_text(pos_ms: int) -> str:
    minutes, rest = divmod(pos_ms, 60_000)
    return f"{minutes}:{rest // 1000:02d}.{rest % 1000:03d}"  # as cli._time writes the CSV


@dataclass
class Written:
    """One tool write of the fake past: the file, its /2 record, its run and the written (bar, name) cues."""

    path: Path
    record: Path
    run: str
    cues: list[tuple[int, str]]
    origin: str = ORIGIN_BACKFILL


class World:
    """A tmp library with writes from before the ledger, their records, run CSVs/logs, an index and a factory model."""

    def __init__(self, tmp_path: Path, serato_mp3: Callable[..., Path], monkeypatch: pytest.MonkeyPatch) -> None:
        self.tmp = tmp_path
        self.make = serato_mp3
        self.monkeypatch = monkeypatch
        self.root = tmp_path / "Music" / "Library"  # its parent is the music folder (no --ergebnis there)
        self.backups = tmp_path / "backups"
        self.demo = tmp_path / "demo" / "_sicherung"
        self.logs = tmp_path / "logs"
        self.index = tmp_path / "index.jsonl"
        self.factory = tmp_path / "models" / "production"
        self.csv_rows: dict[str, list[list[str]]] = {}
        self.written: list[Written] = []
        self._seconds = 60
        self.factory.mkdir(parents=True)
        (self.factory / "production.json").write_text(json.dumps({
            "format": "autocue-production/1", "model_module": "x", "model_class": "y", "decode_params": DECODE,
            "meta": {"created": CREATED, "feature_version": 1},
        }), encoding="utf-8")
        os.utime(self.factory / "production.json", (PRODUCTION_TIME, PRODUCTION_TIME))
        monkeypatch.setattr(registry, "FACTORY_DIR", self.factory)
        self.csvs = {run: self.logs / f"{run}.csv" for run in (RUN_INDEXED, RUN_NEW)}
        self.csvs["neu"] = self.logs / "neu_schreiben.csv"

    def track(self, rel: str, *, under: Path | None = None, cues=(), **options) -> Path:
        """A tagged copy (Serato grid, optional own cues) with audio of its own length."""
        self._seconds += 1
        target = (under or self.root) / rel
        return self.make(str(target.relative_to(self.tmp)), seconds=self._seconds, cues=cues, **options)

    def write(self, path: Path, run: str, cues: list[tuple[int, str]] = CUES, *, csv_row: bool = True,
              origin: str = ORIGIN_BACKFILL, replace_existing: bool = False) -> Written:
        """The tool's write of the past: tagwrite into the file, the record turned into /2, a run CSV row per cue."""
        folder = (self.demo if origin == ORIGIN_DEMO else self.backups) / run
        plan = tagwrite.plan_write(path, [(sf.bar_ms(bar), name) for bar, name in cues],
                                   replace_existing=replace_existing)
        record = tagwrite.apply_write(plan, folder)
        data = json.loads(record.read_text(encoding="utf-8"))
        data["format"] = "autocue-tagwrite-backup/2"
        for key in ("run", "audio_tolerant", "beatgrid_b64"):
            del data[key]
        record.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        if csv_row and run in self.csvs:
            message = f"geschrieben und geprüft: {len(cues)} Cues (Sicherung {record.name})"
            for slot, ((bar, name), score) in enumerate(zip(cues, SCORES), 1):
                self.csv_rows.setdefault(run, []).append([
                    str(plan.path), "ok", str(slot), str(bar), _time_text(sf.bar_ms(bar)), name,
                    f"{score:.4f}".replace(".", ","), message,
                ])
        written = Written(Path(plan.path), record, run, list(cues), origin)
        self.written.append(written)
        return written

    def make_index(self) -> None:
        """data/index.jsonl of the library as it is now (call before the writes), dated 2026-11-15."""
        write_index(scan_library(self.root, out_path=None), self.index)
        os.utime(self.index, (INDEX_TIME, INDEX_TIME))

    def finish(self) -> None:
        """Write the run CSVs and logs; from now on the tmp library is THE library (paths.LIBRARY_ROOT)."""
        self.logs.mkdir(parents=True, exist_ok=True)
        for run, path in self.csvs.items():
            with path.open("w", encoding="utf-8-sig", newline="") as fh:
                writer = csv.writer(fh, delimiter=";")
                writer.writerow(("Pfad", "Status", "Cue", "Takt", "Zeit", "Name", "Score", "Meldung"))
                writer.writerow((str(self.root / "Techno" / "hand.mp3"), "hat_cues", "", "", "", "", "", "hat schon 3 Cues"))
                writer.writerows(self.csv_rows.get(run, []))
            folder = (self.demo if run == "neu" else self.backups) / run
            path.with_suffix(".txt").write_text(
                f"Modell: {self.factory} (erstellt 16.11.2026, 02:00 Uhr)\n"
                f"Cues werden geschrieben, Sicherungen nach {folder}\n"
                "3000 MP3-Dateien – aufgeführt werden Tracks mit Vorschlag oder Problem\n",
                encoding="utf-8",
            )
        for name, value in (("BACKUPS_DIR", self.backups), ("DEMO_DIR", self.demo), ("DEFAULT_RUN_CSVS", self.csvs),
                            ("INDEX_PATH", self.index)):
            self.monkeypatch.setattr(backfill, name, value)
        self.monkeypatch.setattr(paths, "LIBRARY_ROOT", self.root)

    def options(self) -> dict:
        return {"backups_dir": self.backups, "demo_dir": self.demo, "csvs": self.csvs, "index_path": self.index,
                "library_root": self.root}

    def import_(self, ledger: Ledger | None = None, **options) -> backfill.ImportReport:
        return import_backup_records(ledger if ledger is not None else self.ledger(), **{**self.options(), **options})

    def ledger(self) -> Ledger:
        return Ledger()  # the state folder's ledger (AUTOCUE_STATE_DIR of the test)

    def mp3s(self) -> list[Path]:
        return sorted(self.tmp.rglob("*.mp3"))


@pytest.fixture
def world(tmp_path, serato_mp3, monkeypatch) -> World:
    return World(tmp_path, serato_mp3, monkeypatch)


@pytest.fixture
def basic(world) -> World:
    """Four writes: in the index with CSV, after the index with CSV, and two of a run without CSV or log."""
    a = world.track("Techno/A.mp3")
    c = world.track("House/C.mp3")
    world.make_index()
    b = world.track("Hardcore/B.mp3")
    d = world.track("Dance/D.mp3")
    world.track("Techno/hand.mp3", cues=[(sf.bar_ms(2), "")])  # cued by hand: no record
    world.write(a, RUN_INDEXED)
    world.write(b, RUN_NEW)
    world.write(c, RUN_NO_LOG)
    world.write(d, RUN_NO_LOG)
    world.finish()
    return world


def _planned(ledger: Ledger) -> dict[str, dict]:
    """Planned event data by file name of the track."""
    return {Path(e.data["track"]["path"]).name: e for e in ledger.events() if e.event == PLANNED}


# ----------------------------------------------------------------------------- the mapping


def test_every_record_becomes_a_planned_and_written_pair_with_its_evidence(basic):
    ledger = basic.ledger()
    report = basic.import_(ledger)
    assert (report.imported, report.skipped, report.completed, report.restored, report.missing) == (4, 0, 0, 0, 0)
    assert report.problems == [] and report.notes == []
    events = ledger.events()
    assert [e.event for e in events] == [PLANNED, WRITTEN] * 4
    assert [e.origin for e in events] == [ORIGIN_BACKFILL] * 8
    for planned, written in zip(events[::2], events[1::2]):
        assert written.ref == planned.id and written.run == planned.run
        assert written.data == {"file": None, "verified": "backfill", "written_at": planned.data["backfill"]["created"],
                                "evidence": "file"}
    planned = _planned(ledger)
    expected = {  # grid, model, tolerant evidence
        "A.mp3": (INDEX_EVIDENCE, MODEL_RUN_LOG, RUN_INDEXED),
        "B.mp3": (GRID_CSV, MODEL_RUN_LOG, RUN_NEW),
        "C.mp3": (INDEX_EVIDENCE, MODEL_PRODUCTION, RUN_NO_LOG),
        "D.mp3": (GRID_ON_BAR, MODEL_PRODUCTION, RUN_NO_LOG),
    }
    for written in basic.written:
        event = planned[written.path.name]
        data = event.data
        grid_evidence, model_evidence, run = expected[written.path.name]
        record = json.loads(written.record.read_text(encoding="utf-8"))
        assert event.run == run
        digests = file_digests(written.path)
        assert data["track"] == {
            "path": str(written.path), "rel_path": written.path.relative_to(basic.root).as_posix(),
            "track_id": track_id(written.path.relative_to(basic.root).as_posix()),
            "genre_folder": written.path.parent.name,
            "audio": record["audio"], "audio_tolerant": {"size": digests.tolerant[0], "sha256": digests.tolerant[1]},
        }
        old = {desc: tagwrite._from_b64(record["frames"][desc]["old"]) for desc in tagwrite.MARKER_FRAMES}
        new = {desc: tagwrite._from_b64(record["frames"][desc]["new"]) for desc in tagwrite.MARKER_FRAMES}
        assert data["markers_before"] == marker_digests(old) and data["markers_after"] == marker_digests(new)
        assert data["backup_record"] == str(written.record)
        with_csv = run in basic.csvs
        assert data["cues"] == [
            {"slot": slot, "pos_ms": sf.bar_ms(bar), "bar": bar, "name": name, "cls": cls,
             "color": bytes(sf.DEFAULT_CUE_COLORS[slot]).hex(), "score": SCORES[slot] if with_csv else None}
            for slot, ((bar, name), cls) in enumerate(zip(CUES, ("none", "none", "last32", "last24", "last16")))
        ]
        assert data["grid"]["source"] == "serato" and data["grid"]["evidence"] == grid_evidence
        assert data["grid"]["frame_b64"] == record_grid_b64(written.path)
        assert data["model"] == {
            "version": "werk-20261116", "created": CREATED, "path": str(basic.factory.resolve()),
            "decode": {**DECODE, "end_rule": "model", "end_rule_clusters": []},
            "evidence": model_evidence,
        }
        assert data["proposal"] == {"features_source": None,
                                    "genre_cluster": {"Techno": "techno", "Hardcore": "hardcore", "House": "house",
                                                      "Dance": "dance"}[written.path.parent.name]}
        assert data["backfill"] == {
            "record_format": "autocue-tagwrite-backup/2", "created": record["created"],
            "grid_evidence": grid_evidence, "model_evidence": model_evidence,
            "tolerant_evidence": TOLERANT_STRICT, "file_state": FILE_MARKERS_AFTER, "written_evidence": "file",
            "csv": str(basic.csvs[run]) if with_csv else None,
            "run_log": str(basic.csvs[run].with_suffix(".txt")) if with_csv else None,
            "index": str(basic.index) if grid_evidence == INDEX_EVIDENCE else None,
        }
    entries = ledger.entries()
    assert all(entry.status == ENTRY_WRITTEN and entry.restored is None for entry in entries.values())
    assert report.evidence == {
        f"grid:{INDEX_EVIDENCE}": 2, f"grid:{GRID_CSV}": 1, f"grid:{GRID_ON_BAR}": 1,
        f"model:{MODEL_RUN_LOG}": 2, f"model:{MODEL_PRODUCTION}": 2, f"tolerant:{TOLERANT_STRICT}": 4,
        f"file:{FILE_MARKERS_AFTER}": 4, "written:file": 4, f"origin:{ORIGIN_BACKFILL}": 4,
    }
    assert [item.action for item in report.records] == [ACTION_NEW] * 4
    result = corrections.run_pass(ledger, library_root=basic.root, append=False)
    assert result.counts[Status.UNVERAENDERT] == 4 and sum(result.counts.values()) == 4


def record_grid_b64(path: Path) -> str:
    return base64.b64encode(read_geobs(path)[BEATGRID]).decode("ascii")


def test_a_second_import_adds_nothing(basic):
    ledger = basic.ledger()
    basic.import_(ledger)
    before = ledger.path.read_bytes()
    again = basic.import_(ledger)
    assert (again.imported, again.skipped, again.completed, again.restored) == (0, 4, 0, 0)
    assert again.events == [] and ledger.appended == 8
    assert [item.action for item in again.records] == [ACTION_PRESENT] * 4
    assert all(item.entry and item.evidence["grid"] for item in again.records)
    assert ledger.path.read_bytes() == before


def test_records_are_imported_in_the_order_they_were_written(world):
    a = world.track("Techno/A.mp3")
    first = world.write(a, RUN_NO_LOG, cues=[(4, "")])
    tagwrite.restore(first.record)
    second = world.write(a, RUN_NEW, cues=[(8, ""), (16, "")])  # written again later, in another run
    world.finish()
    ledger = world.ledger()
    report = world.import_(ledger)
    assert report.imported == 2 and report.restored == 0  # the first write's frames are not in the file
    planned = [e for e in ledger.events() if e.event == PLANNED]
    assert [e.run for e in planned] == [RUN_NO_LOG, RUN_NEW]
    assert [e.data["backfill"]["file_state"] for e in planned] == ["changed", FILE_MARKERS_AFTER]
    assert ledger.entry_for_path(a).backup_record == str(second.record)


# ----------------------------------------------------------------------------- the state of the file


def test_a_record_whose_file_holds_the_old_frames_gets_restored(basic):
    a = basic.written[0]
    tagwrite.restore(a.record)  # the undo of that time: it recorded nothing
    ledger = basic.ledger()
    report = basic.import_(ledger)
    assert report.imported == 4 and report.restored == 1
    events = ledger.events()
    restored = [e for e in events if e.event == RESTORED]
    entry = ledger.entry_for_path(a.path)
    assert len(restored) == 1 and restored[0].ref == entry.id and restored[0].run == RUN_INDEXED
    assert restored[0].data == {"backup_record": str(a.record), "mode": RESTORE_BEFORE_LEDGER, "kept": [],
                                "track": {"path": str(a.path)}, "evidence": FILE_MARKERS_BEFORE}
    assert entry.status == ENTRY_WRITTEN and entry.outcome.data["evidence"] == "run_log"  # the run CSV says written
    assert entry.planned.data["backfill"]["file_state"] == FILE_MARKERS_BEFORE
    result = corrections.run_pass(ledger, library_root=basic.root, append=False)
    status = {Path(d.path).name: d.status for d in result.diffs}
    assert status == {"A.mp3": Status.ZURUECKGENOMMEN, "B.mp3": Status.UNVERAENDERT, "C.mp3": Status.UNVERAENDERT,
                      "D.mp3": Status.UNVERAENDERT}


def test_old_cues_back_after_a_serato_resave_count_as_restored(world):
    path = world.track("Techno/A.mp3", cues=[(sf.bar_ms(2), "")])  # hand cues before the write
    written = world.write(path, RUN_NO_LOG, replace_existing=True)
    tagwrite.restore(written.record)
    sf.set_markers(path, [(sf.bar_ms(2), "")], sf.LOOP)  # Serato re-saved: other bytes, the same old cue
    world.finish()
    ledger = world.ledger()
    report = world.import_(ledger)
    assert report.restored == 1
    assert ledger.entry_for_path(path).restored.data["evidence"] == FILE_CUES_BEFORE


def test_a_missing_file_is_imported_and_the_pass_reports_it_missing(basic):
    c = basic.written[2]
    c.path.unlink()
    ledger = basic.ledger()
    report = basic.import_(ledger)
    assert report.imported == 4 and report.missing == 1 and report.problems == []
    entry = ledger.entry_for_path(c.path)
    data = entry.planned.data
    assert data["track"]["audio_tolerant"] is None and data["track"]["audio"] is not None
    assert data["grid"] is None
    assert {k: data["backfill"][k] for k in ("file_state", "grid_evidence", "tolerant_evidence", "written_evidence")} == {
        "file_state": FILE_MISSING, "grid_evidence": GRID_UNKNOWN, "tolerant_evidence": TOLERANT_MISSING,
        "written_evidence": "record"}
    assert [cue["bar"] for cue in data["cues"]] == [None] * len(CUES)
    result = corrections.run_pass(ledger, library_root=basic.root, append=False)
    status = {Path(d.path).name: d.status for d in result.diffs}
    assert status["C.mp3"] == Status.FEHLT and result.moved == []


def test_serato_rewriting_the_id3v1_tag_keeps_the_entry(world):
    path = world.track("Techno/Acid.mp3", id3v1=True)
    world.write(path, RUN_NO_LOG)
    sf.set_id3v1(path, title="von Serato neu")  # same size, other bytes after the audio
    world.finish()
    ledger = world.ledger()
    world.import_(ledger)
    entry = ledger.entry_for_path(path)
    assert entry.planned.data["backfill"]["tolerant_evidence"] == TOLERANT_RESAVE
    assert entry.audio_tolerant == file_digests(path).tolerant and entry.audio != file_digests(path).strict
    result = corrections.run_pass(ledger, library_root=world.root, append=False)
    assert [d.status for d in result.diffs] == [Status.UNVERAENDERT]


def test_audio_of_another_size_gets_no_tolerant_digest(world):
    path = world.track("Techno/A.mp3")
    world.write(path, RUN_NO_LOG)
    sf.set_ape(path, {"Artist": "anders"})  # a /2 record cannot prove this is still the same song
    world.finish()
    ledger = world.ledger()
    world.import_(ledger)
    entry = ledger.entry_for_path(path)
    assert entry.audio_tolerant is None and entry.planned.data["backfill"]["tolerant_evidence"] == TOLERANT_CHANGED
    result = corrections.run_pass(ledger, library_root=world.root, append=False)
    assert [d.status for d in result.diffs] == [Status.AUDIO_ERSETZT]


# ----------------------------------------------------------------------------- grid evidence


def _set_csv_bar(world: World, run: str, slot: int, bar: int) -> None:
    for row in world.csv_rows[run]:
        if row[2] == str(slot + 1):
            row[3] = str(bar)


@pytest.mark.parametrize("change", ["csv_bar", "regrid", "off_bar"])
def test_a_grid_that_does_not_fit_stays_unknown(world, change):
    path = world.track("Techno/A.mp3")
    world.make_index()
    world.write(path, RUN_INDEXED)
    if change == "csv_bar":
        _set_csv_bar(world, RUN_INDEXED, 1, 9)  # the CSV names another bar than the grid now
    elif change == "regrid":
        sf.set_beatgrid(path, sf.beatgrid_frame(first_s=0.05 + sf.BAR_S))  # re-analysed: every bar shifts by one
    else:
        sf.set_beatgrid(path, sf.beatgrid_frame(bpm=151.0))  # the cues are off the bar lines now
    world.finish()
    ledger = world.ledger()
    report = world.import_(ledger)
    data = ledger.entry_for_path(path).planned.data
    assert data["grid"] is None and data["backfill"]["grid_evidence"] == GRID_UNKNOWN
    assert report.evidence[f"grid:{GRID_UNKNOWN}"] == 1
    expected_bars = [4, 9, 20, 28, 32] if change == "csv_bar" else [bar for bar, _ in CUES]
    assert [cue["bar"] for cue in data["cues"]] == expected_bars  # the bars the run CSV names
    assert [cue["score"] for cue in data["cues"]] == SCORES


def test_a_csv_that_is_not_the_records_cues_is_ignored(world):
    path = world.track("Techno/A.mp3")
    world.write(path, RUN_NEW)
    world.csv_rows[RUN_NEW].pop()  # one cue row missing
    world.finish()
    ledger = world.ledger()
    report = world.import_(ledger)
    data = ledger.entry_for_path(path).planned.data
    assert data["backfill"]["grid_evidence"] == GRID_ON_BAR and data["backfill"]["csv"] is None
    assert [cue["score"] for cue in data["cues"]] == [None] * len(CUES)
    assert [cue["bar"] for cue in data["cues"]] == [bar for bar, _ in CUES]  # from the grid
    assert len(report.notes) == 1 and "Lauf-CSV passt nicht" in report.notes[0] and report.problems == []


def test_an_index_younger_than_the_write_is_no_evidence(world):
    path = world.track("Techno/A.mp3")
    world.write(path, RUN_NO_LOG)
    write_index(scan_library(world.root, out_path=None), world.index)  # indexed after the write
    world.finish()
    ledger = world.ledger()
    world.import_(ledger)
    assert ledger.entry_for_path(path).planned.data["backfill"]["grid_evidence"] == GRID_ON_BAR


# ----------------------------------------------------------------------------- model evidence


def test_a_run_log_naming_another_model_minute_gives_an_unknown_model(world):
    path = world.track("Techno/A.mp3")
    world.write(path, RUN_NEW)
    world.finish()
    log = world.csvs[RUN_NEW].with_suffix(".txt")
    log.write_text(log.read_text(encoding="utf-8").replace("02:00 Uhr", "02:01 Uhr"), encoding="utf-8")
    ledger = world.ledger()
    world.import_(ledger)
    model = ledger.entry_for_path(path).model
    assert (model.version, model.evidence, model.decode) == ("unbekannt", MODEL_UNKNOWN, None)


def test_a_production_json_younger_than_the_write_gives_an_unknown_model(world):
    path = world.track("Techno/A.mp3")
    world.write(path, RUN_NO_LOG)
    world.finish()
    os.utime(world.factory / "production.json")  # changed after the write
    ledger = world.ledger()
    world.import_(ledger)
    assert ledger.entry_for_path(path).model.evidence == MODEL_UNKNOWN


# ----------------------------------------------------------------------------- demo, /3, problems


def test_demo_records_never_claim_library_files(world):
    original = world.track("Techno/Original.mp3", cues=[(sf.bar_ms(3), "")])  # hand-cued library original
    copy = world.tmp / "demo" / "neu" / "Techno" / "Original.mp3"
    copy.parent.mkdir(parents=True)
    shutil.copyfile(original, copy)
    sf.set_markers(copy)  # the demo copy without cues, same audio
    world.write(copy, "neu", origin=ORIGIN_DEMO)
    world.finish()
    ledger = world.ledger()
    report = world.import_(ledger)
    assert report.evidence[f"origin:{ORIGIN_DEMO}"] == 1
    entry = ledger.entry_for_path(copy)
    assert entry.origin == ORIGIN_DEMO and entry.planned.run == "neu" and entry.is_demo
    assert entry.model.evidence == MODEL_RUN_LOG and entry.planned.data["backfill"]["grid_evidence"] == GRID_CSV
    assert not entry.can_claim_library(world.root) and entry.planned.data["track"]["rel_path"] is None
    tolerant = file_digests(original).tolerant
    assert entry.audio_tolerant == tolerant and ledger.entries_by_tolerant(tolerant, library_root=world.root) == []
    copy.unlink()
    result = corrections.run_pass(ledger, library_root=world.root, include_demo=True, append=False)
    assert [d.status for d in result.diffs] == [Status.FEHLT] and result.moved == []
    assert world.import_(Ledger(world.tmp / "no_demo.jsonl"), include_demo=False).imported == 0


def test_a_v3_record_without_a_planned_event_brings_its_own_grid_and_digest(world):
    path = world.track("Techno/A.mp3")
    plan = tagwrite.plan_write(path, [(sf.bar_ms(bar), name) for bar, name in CUES])
    record = tagwrite.apply_write(plan, world.backups / "20261122-101500", run="20261122-101500")
    world.finish()
    ledger = world.ledger()
    world.import_(ledger)
    entry = ledger.entry_for_path(path)
    data = json.loads(record.read_text(encoding="utf-8"))
    assert entry.planned.run == "20261122-101500"
    assert entry.planned.data["backfill"]["record_format"] == "autocue-tagwrite-backup/3"
    assert entry.planned.data["backfill"]["grid_evidence"] == GRID_RECORD
    assert entry.planned.data["backfill"]["tolerant_evidence"] == TOLERANT_RECORD
    assert entry.planned.data["track"]["audio_tolerant"] == data["audio_tolerant"]
    assert entry.grid.frame_b64 == data["beatgrid_b64"]


def test_a_v3_record_of_a_write_that_never_happened_is_not_imported(world):
    """Fixed bug: a /3 record without planned event (the run died between the record and the planned
    append) was imported as written + undone, so the track counted as "zurueckgenommen" for ever."""
    path = world.track("Techno/A.mp3")
    old = world.track("Techno/B.mp3")
    original, mtime = path.read_bytes(), path.stat().st_mtime_ns
    plan = tagwrite.plan_write(path, [(sf.bar_ms(bar), name) for bar, name in CUES])
    record = tagwrite.apply_write(plan, world.backups / "20261122-101500", run="20261122-101500")
    path.write_bytes(original)  # the file was never replaced: as before the write
    os.utime(path, ns=(mtime, mtime))
    world.write(old, RUN_NEW)  # a /2 record of the same import is entered as usual
    world.finish()
    ledger = world.ledger()
    report = world.import_(ledger)
    assert (report.imported, report.never, report.restored) == (1, 1, 0)
    results = {Path(item.record).name: item for item in report.records}
    assert results[record.name].action == backfill.ACTION_NEVER and results[record.name].entry is None
    assert any("nie ausgeführt" in note for note in report.notes)
    assert ledger.entry_for_path(path) is None and ledger.entry_for_path(old) is not None
    assert world.import_(ledger).never == 1 and len(ledger.entries()) == 1  # again: still left out


def test_demo_dir_none_means_no_demo_records(world):
    """Fixed bug: demo_dir=None meant "the real demo/_sicherung" instead of "no demo"."""
    original = world.track("Techno/O.mp3")
    copy = world.track("vergleich/O.mp3", under=world.tmp / "demo")
    shutil.copyfile(original, copy)
    world.write(copy, "neu", origin=ORIGIN_DEMO)
    world.write(original, RUN_NEW)
    world.finish()  # backfill.DEMO_DIR is the test's demo folder now
    options = {key: value for key, value in world.options().items() if key != "demo_dir"}
    none = import_backup_records(Ledger(world.tmp / "ohne.jsonl"), demo_dir=None, **options)
    assert none.imported == 1 and none.evidence[f"origin:{ORIGIN_DEMO}"] == 0
    default = import_backup_records(Ledger(world.tmp / "mit.jsonl"), **options)
    assert default.imported == 2 and default.evidence[f"origin:{ORIGIN_DEMO}"] == 1


def test_unimported_records_lists_the_v2_records_the_ledger_lacks(basic, tmp_path):
    """The guard of the CLI (fixed bug: never-twice before the import): /2 records not in the ledger."""
    ledger = basic.ledger()
    pending = backfill.unimported_records(ledger, basic.backups)
    assert sorted(pending) == sorted(written.record for written in basic.written)
    (basic.backups / RUN_NEW / "notiz.json").write_text('{"kein": "Record"}', encoding="utf-8")
    basic.import_(ledger)
    assert backfill.unimported_records(ledger, basic.backups) == []
    assert backfill.unimported_records(ledger, tmp_path / "gibt-es-nicht") == []


def test_an_unreadable_record_is_a_problem_and_the_others_are_imported(basic):
    (basic.backups / RUN_NEW / "notiz.json").write_text('{"kein": "Record"}', encoding="utf-8")
    (basic.backups / RUN_NEW / "kaputt.json").write_text("{", encoding="utf-8")
    report = basic.import_()
    assert report.imported == 4 and len(report.problems) == 2
    assert [item.action for item in report.records].count(ACTION_ERROR) == 2


def test_a_file_that_cannot_be_read_is_not_imported(basic, monkeypatch):
    locked = {basic.written[1].path}

    def locked_read_geobs(path):
        if Path(path) in locked:
            raise OSError(13, "gesperrt")
        return read_geobs(path)

    monkeypatch.setattr(backfill, "read_geobs", locked_read_geobs)
    report = basic.import_()
    assert report.imported == 3 and len(report.problems) == 1 and "B.mp3" in report.problems[0]
    locked.clear()  # Serato let go of the file
    again = basic.import_()
    assert (again.imported, again.skipped) == (1, 3)  # the next run takes it


# ----------------------------------------------------------------------------- interrupted imports, dry runs, gate


def test_an_interrupted_import_is_completed_from_the_planned_events(basic):
    tagwrite.restore(basic.written[0].record)
    full = basic.ledger()
    basic.import_(full)
    partial = Ledger(basic.tmp / "partial.jsonl")
    lines = full.path.read_bytes().splitlines(keepends=True)
    partial.path.write_bytes(b"".join(line for line in lines if b'"event":"planned"' in line))
    report = basic.import_(partial)
    assert (report.imported, report.skipped, report.completed, report.restored) == (0, 0, 4, 1)
    assert [item.action for item in report.records] == [ACTION_COMPLETED] * 4
    assert sorted(e.event for e in partial.events()) == sorted(e.event for e in full.events())
    restored = [e for e in partial.events() if e.event == RESTORED]
    assert restored[0].data == [e for e in full.events() if e.event == RESTORED][0].data
    assert basic.import_(partial).events == []


def test_a_dry_run_writes_nothing_and_works_on_every_computer(basic, state_dir, monkeypatch):
    monkeypatch.setenv(MACHINE_ENV, "LAPTOP")
    before = sf.snapshot(basic.mp3s())
    report = basic.import_(dry_run=True)
    assert (report.imported, report.dry_run, report.events) == (4, True, [])
    assert report.evidence[f"grid:{INDEX_EVIDENCE}"] == 2
    assert not state_dir.exists()
    assert sf.snapshot(basic.mp3s()) == before


def test_a_real_import_needs_the_machine_gate(basic, state_dir, monkeypatch):
    monkeypatch.setenv(MACHINE_ENV, "LAPTOP")
    with pytest.raises(MachineNotAllowed):
        basic.import_()
    assert not state_dir.exists()


def test_the_import_reads_music_files_only(basic):
    before = sf.snapshot(basic.mp3s())
    basic.import_()
    assert sf.snapshot(basic.mp3s()) == before


def test_import_into_builds_a_ledger_at_a_given_path(basic, tmp_path):
    ledger, report = backfill.import_into(tmp_path / "x" / "ledger.jsonl", **basic.options())
    assert report.imported == 4 and ledger.path.is_file() and ledger.mirror is None


# ----------------------------------------------------------------------------- the mirror


def test_a_lost_ledger_comes_back_from_its_mirror(basic, tmp_path):
    ledger = basic.ledger()
    basic.import_(ledger)
    ledger.mirror_now()
    mirror = ledger.mirror
    assert mirror.read_bytes() == ledger.path.read_bytes()
    ledger.path.unlink()
    assert backfill.lost_ledger_mirror(Ledger()) == mirror
    dry = import_mirror(Ledger(), mirror, dry_run=True)
    assert (dry.action, dry.events) == (backfill.MIRROR_TAKEN, 8) and not Ledger().path.exists()
    taken = import_mirror(Ledger(), mirror)
    assert (taken.action, taken.events, taken.mirror_events) == (backfill.MIRROR_TAKEN, 8, 8)
    assert Ledger().path.read_bytes() == mirror.read_bytes()
    assert import_mirror(Ledger(), mirror).action == backfill.MIRROR_CONTAINED
    assert backfill.lost_ledger_mirror(Ledger()) is None


def test_a_mirror_with_more_events_extends_the_ledger(basic, tmp_path):
    ledger = basic.ledger()
    basic.import_(ledger)
    full = ledger.path.read_bytes()
    source = tmp_path / "spiegel.jsonl"
    source.write_bytes(full)
    lines = full.splitlines(keepends=True)
    ledger.path.write_bytes(b"".join(lines[:3]))  # the ledger lost its last events
    report = import_mirror(Ledger(), source)
    assert (report.action, report.events) == (backfill.MIRROR_EXTENDED, 5)
    assert Ledger().path.read_bytes() == full


def test_a_foreign_or_damaged_mirror_is_refused(basic, tmp_path):
    ledger = basic.ledger()
    basic.import_(ledger)
    other_ledger, _ = backfill.import_into(tmp_path / "other.jsonl", **basic.options())
    before = ledger.path.read_bytes()
    with pytest.raises(LedgerError, match="gehört nicht zu diesem Ledger"):
        import_mirror(Ledger(), other_ledger.path)
    damaged = tmp_path / "kaputt.jsonl"
    lines = before.splitlines(keepends=True)
    damaged.write_bytes(lines[0] + b"kaputt\n" + b"".join(lines[1:]))
    with pytest.raises(LedgerCorrupt):
        import_mirror(Ledger(), damaged)
    torn = tmp_path / "abgerissen.jsonl"
    torn.write_bytes(before + b'{"v":1,"se')
    with pytest.raises(LedgerCorrupt, match="unvollständigen"):
        import_mirror(Ledger(), torn)
    assert ledger.path.read_bytes() == before


# ----------------------------------------------------------------------------- the command


@pytest.fixture
def run_import(capsys) -> Callable[..., tuple[int, str, str]]:
    """cli.main(["ledger-import", ...]) in-process: (exit code, stdout, stderr)."""

    def run(*args: str) -> tuple[int, str, str]:
        code = cli.main(["ledger-import", *args], serato_check=lambda: ["Serato DJ Pro.exe"])  # Serato may run
        out, err = capsys.readouterr()
        return code, out, err

    return run


def test_command_dry_run_json(basic, run_import, state_dir):
    code, out, err = run_import("--trocken", "--json")
    assert code == 0
    document = json.loads(out)
    assert out.count("\n") == 1
    assert {k: document[k] for k in ("schema", "format", "reason", "exit", "dry_run", "imported", "skipped")} == {
        "schema": "autocue-ma/1", "format": "autocue-ledger-import/1", "reason": "ok", "exit": 0, "dry_run": True,
        "imported": 4, "skipped": 0}
    assert document["counts"] == {"neu": 4, "vorhanden": 0, "ergaenzt": 0, "nie_geschrieben": 0, "fehler": 0}
    assert document["never_written"] == 0
    assert document["host"] == "STUDIOPC" and document["state_dir"] == str(state_dir) and document["mirror"] is None
    assert document["evidence"][f"grid:{INDEX_EVIDENCE}"] == 2
    assert [item["action"] for item in document["records"]] == ["neu"] * 4
    assert set(document["records"][0]) == {"record", "run", "origin", "path", "action", "entry", "file_state",
                                           "restored", "grid_evidence", "model_evidence", "tolerant_evidence",
                                           "written_evidence", "message"}
    progress = [json.loads(line) for line in err.splitlines() if line.startswith('{"event":')]
    assert [p["n"] for p in progress if p["event"] == "progress"] == [1, 2, 3, 4]
    assert [p["status"] for p in progress if p["event"] == "track"] == ["neu"] * 4
    assert not state_dir.exists()


def test_command_imports_once_and_mirrors(basic, run_import, state_dir, tmp_path):
    code, out, err = run_import()
    assert code == 0 and err == ""
    assert out.splitlines() == [
        f"Ledger: {state.ledger_path()}",
        "Sicherungen gefunden: 4 (4 aus früheren Schreibläufen)",
        "Eingetragen: 4 Schreibvorgänge (schon im Ledger: 0)",
        "  Dateien heute: 4 mit den geschriebenen Cues",
        "  Beatgrid belegt: 2 wie im Index vom 15.11.2026, 1 durch die Takte der Lauf-CSV, 1 nur durch die Taktlinien",
        "  Modell belegt: 2 durch das Lauf-Protokoll, 2 durch die seither unveränderte production.json",
        "  Audio: 4 unverändert seit dem Schreiben",
    ]
    ledger = state.ledger_path().read_bytes()
    assert state.mirror_path().read_bytes() == ledger
    assert state.mirror_path().parent == state_dir / "ledger_mirror"  # never the project's mirror under pytest
    result = tmp_path / "ergebnis.json"
    code, out, err = run_import("--ergebnis", str(result))
    assert code == 0 and "Eingetragen: 0 Schreibvorgänge (schon im Ledger: 4)" in out
    document = json.loads(result.read_text(encoding="utf-8"))
    assert (document["imported"], document["skipped"], document["counts"]["vorhanden"]) == (0, 4, 4)
    assert state.ledger_path().read_bytes() == ledger


def test_command_dry_run_shows_the_restored_and_missing_ones(basic, run_import):
    tagwrite.restore(basic.written[0].record)
    basic.written[2].path.unlink()
    code, out, _ = run_import("--trocken")
    assert code == 0
    assert out.splitlines()[0] == "Probelauf: es wird nichts eingetragen (eintragen: ohne --trocken)."
    assert "  Dateien heute: 2 mit den geschriebenen Cues, 1 zurückgenommen, 1 fehlen" in out.splitlines()
    assert "Würde eintragen: 4 Schreibvorgänge (schon im Ledger: 0)" in out.splitlines()


def test_command_exit_codes_machine_and_problems(basic, run_import, monkeypatch, tmp_path):
    monkeypatch.setenv(MACHINE_ENV, "LAPTOP")
    result = tmp_path / "ergebnis.json"
    code, _, err = run_import("--ergebnis", str(result))
    assert code == 7 and "LAPTOP" in err and "nicht eingerichtet" in err
    assert json.loads(result.read_text(encoding="utf-8"))["reason"] == "maschine_nicht_freigegeben"
    assert run_import("--trocken")[0] == 0
    monkeypatch.setenv(MACHINE_ENV, "STUDIOPC")
    (basic.backups / RUN_NEW / "kaputt.json").write_text("{", encoding="utf-8")
    code, out, _ = run_import("--ergebnis", str(result))
    document = json.loads(result.read_text(encoding="utf-8"))
    assert code == 1 and document["reason"] == "fehler" and document["exit"] == 1
    assert document["imported"] == 4 and len(document["problems"]) == 1 and "Nicht eingetragen (1):" in out


def test_command_corrupt_ledger_is_exit_6(basic, run_import, tmp_path):
    assert run_import()[0] == 0
    path = state.ledger_path()
    lines = path.read_bytes().splitlines(keepends=True)
    path.write_bytes(lines[0] + b"kaputt\n" + b"".join(lines[1:]))
    result = tmp_path / "ergebnis.json"
    code, _, err = run_import("--trocken", "--ergebnis", str(result))
    assert code == 6 and "beschädigt" in err
    assert json.loads(result.read_text(encoding="utf-8"))["reason"] == "ledger_fehler"


CHILD = """
import time
from autocue import locks
lock = locks.write_lock(purpose="kindprozess").acquire()
print("gesperrt", flush=True)
time.sleep(60)
"""


def test_command_busy_write_lock_is_exit_5(basic, run_import, monkeypatch):
    monkeypatch.setattr(backfill, "LOCK_TIMEOUT_S", 0.0)
    child = subprocess.Popen([sys.executable, "-c", CHILD], cwd=PROJECT_ROOT, stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == "gesperrt"
        code, _, err = run_import()
        assert code == 5 and "kindprozess" in err
        assert not state.ledger_path().exists()
        assert run_import("--trocken")[0] == 0  # a dry run takes no lock
    finally:
        child.kill()
        child.wait(timeout=30)
        child.stdout.close()


def test_command_lost_ledger_needs_the_mirror_first(basic, run_import, tmp_path):
    assert run_import()[0] == 0
    mirror = state.mirror_path()
    state.ledger_path().unlink()
    code, _, err = run_import()
    assert code == 6 and "--aus-spiegel" in err and not state.ledger_path().exists()
    code, out, err = run_import("--trocken")
    assert code == 0 and "Warnung: Das Ledger ist leer oder fehlt" in err
    code, out, _ = run_import("--aus-spiegel", "--trocken")
    assert code == 0 and f"Spiegel {mirror}: 8 Einträge würden übernommen" in out
    assert "Würde eintragen: 0 Schreibvorgänge (schon im Ledger: 4)" in out and not state.ledger_path().exists()
    result = tmp_path / "ergebnis.json"
    code, out, _ = run_import("--aus-spiegel", "--ergebnis", str(result))
    assert code == 0 and state.ledger_path().read_bytes() == mirror.read_bytes()
    document = json.loads(result.read_text(encoding="utf-8"))
    assert document["mirror"] == {"source": str(mirror), "action": "uebernommen", "events": 8, "mirror_events": 8}
    assert document["imported"] == 0
    code, out, _ = run_import("--aus-spiegel", str(mirror))
    assert code == 0 and "schon ganz im Ledger" in out
    code, _, err = run_import("--aus-spiegel", str(tmp_path / "fehlt.jsonl"))
    assert code == 2 and "Spiegel nicht gefunden" in err


def test_command_after_the_mirror_imports_the_records_it_lacks(basic, run_import, tmp_path):
    """A mirror from before the last write run: the ledger comes back, then the newer record is imported."""
    late = basic.written.pop()
    hidden = tmp_path / "versteckt.json"
    os.replace(late.record, hidden)
    assert run_import()[0] == 0
    state.ledger_path().unlink()
    os.replace(hidden, late.record)
    code, out, _ = run_import("--aus-spiegel")
    assert code == 0 and "Eingetragen: 1 Schreibvorgang (schon im Ledger: 3)" in out
    assert len(Ledger().entries()) == 4
