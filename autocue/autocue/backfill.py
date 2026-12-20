"""Backfill of the ledger: the tool writes from before the ledger existed, rebuilt from their backup records.

    report = import_backup_records(Ledger())                 # appends; a second run adds nothing
    report = import_backup_records(Ledger(), dry_run=True)   # what it would append; writes nothing
    ledger, report = import_into(tmp_path / "ledger.jsonl")  # a ledger of the real records (e.g. for tests)
    taken = import_mirror(Ledger(), state.mirror_path())     # a lost ledger back from its mirror

Music files are only read. The command is "autocue ledger-import" (autocue.commands.ledger_import).

SOURCES. Every backup record (tagwrite format /2 or /3) in backups_dir/<run>/*.json
(origin ORIGIN_BACKFILL) and, with include_demo and demo_dir not None, demo_dir/**/*.json (origin "demo": demo
entries never claim library files, see autocue.ledger). The run id is the name of the folder
holding the record (a /3 record names its run itself). Records are imported in the order of
their creation time. A file that is no backup record, or a record that cannot be read, is a
problem (ImportReport.problems) and is not imported.

EVENTS per record, with the record's run and origin: "planned" and "written" (ref = the
planned id) and, when the file holds the marker frames from before the write again (or,
after a Serato re-save, the cues from before it), "restored" with mode RESTORE_BEFORE_LEDGER
(undone by the undo of that time, which recorded nothing). Ledger.append stamps the time of
the import into the envelope; the time of the write is planned.backfill.created and
written.written_at (record.created).

THE PLANNED EVENT has the fields tagwrite's journal writes (autocue.ledger.LedgerJournal):
- track: path and audio (strict digest) from the record; audio_tolerant from the file now.
  tolerant_evidence: "strict_equal_since_write" (the strict digest still equals the
  record's), "after_serato_resave" (it differs at equal size while the file holds the
  tool's cues or the old ones: Serato rewrote the ID3v1 tag, as tagwrite's /2 rule accepts
  it), "record" (a /3 record carries it), "file_missing" or "audio_changed" (both None: the
  entry is then compared strictly and closes as audio_ersetzt, never claiming other audio).
- grid: the file's CURRENT "Serato BeatGrid" frame (GridInfo, source "serato"), accepted only
  when every written cue lies within ON_BAR_MS of its nearest bar line and the run CSV, if
  any, names the same bars. grid_evidence: "index_<date>_equal" (the index of that date,
  older than the write, holds the same grid: "index_20261115_equal" for data/index.jsonl),
  "csv_bars_equal", "on_bar_only", "record" (the planned BeatGrid of a /3 record) or
  "unknown" (grid null: no grid now, a cue off its bar line, or the CSV names other bars).
- cues: the record's cues with bar and score from the run CSV (data/logs/gesamtlauf.csv,
  lauf_70.csv; matched by the record name the CSV names, else by path, and only when its
  rows are exactly the record's cues); without a CSV the bar is the nearest bar of the
  accepted grid (None without one) and the score None.
- model: from the run log next to the CSV (same name, .txt): its "Modell: <dir> (erstellt
  …)" line must name a production folder whose production.json was created in that minute,
  and its "Sicherungen nach <dir>" line the record's folder. model_evidence "run_log";
  without a run log "production_json_unchanged" when the factory's production.json is older
  than the record; else "unknown" (ledger.UNKNOWN_MODEL). The version is the registry's
  name of the folder ("werk-20261116" for models/production, "extern-cv_only" for
  models/cv_only); decode = its decode_params with end_rule "model" (these runs proposed
  "last 24" / "last 16" as the model decided).
- proposal {"features_source": None, "genre_cluster"}, backup_record (the record's path) and
  backfill {record_format, created, grid_evidence, model_evidence, tolerant_evidence,
  file_state, written_evidence, csv, run_log, index}.
file_state: what the file holds now: "markers_after" (the written frames byte for byte),
"cues_after" (the written cues, Serato re-encoded the frames), "markers_before" /
"cues_before" (restored), "changed" (other cues: the user edited them) or "missing".
The written event: file None, verified "backfill", written_at, evidence "file" (the file
holds the written cues), "run_log" (the run CSV says written and verified) or "record".

NEVER WRITTEN. A /3 record (written by today's tagwrite) without a planned event can only
come from a write that never reached its file: tagwrite appends "planned" before it
replaces the file, so such a record is left over from a run killed between the two, or
one whose record could not be deleted again. When its file holds the cues from before
(file_state markers_before / cues_before) it is not imported (ACTION_NEVER, a note), so
the track does not count as undone. /2 records are always imported.

PENDING IMPORT. unimported_records lists the /2 records in BACKUPS_DIR the ledger does not
know; while there are any, the CLI refuses to write or undo (exit 6: "erst ledger-import").

IDEMPOTENT. A record whose file name already is the backup_record of a planned event
(ledger.entry_for_record) is not imported again. A backfilled entry that lacks its written
or restored event (an interrupted import) gets just those, decided from planned.backfill
without reading the file again; everything else is left alone, so a second run adds
nothing. All appends happen under the write lock (taken for LOCK_TIMEOUT_S unless this
process holds it) on a computer that passes the machine gate; dry_run needs neither.

MIRROR. import_mirror puts a lost ledger back from its mirror (data/ledger_mirror/<PC>.jsonl,
Ledger.mirror_now): byte for byte into an empty or missing ledger, or the mirror's further
events appended when the ledger is a byte prefix of the mirror; it refuses (LedgerError)
when the two differ otherwise. lost_ledger_mirror tells when a ledger is empty although its
mirror holds events (then the mirror has to come back first).
"""

import base64
import binascii
import csv
import json
import os
import re
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mutagen import MutagenError

from autocue import locks, paths, registry, state
from autocue.audio_identity import AudioDigest, DigestCache, FileDigests, digest_from_dict
from autocue.grid import Grid
from autocue.ledger import (
    ORIGIN_DEMO,
    PLANNED,
    RESTORED,
    UNKNOWN_MODEL,
    WRITTEN,
    Event,
    GridInfo,
    Ledger,
    LedgerCorrupt,
    LedgerError,
    ModelRef,
    WriteEntry,
    entry_for_record,
    ledger_cues,
    marker_digests,
    track_data,
)
from autocue.library import TrackRecord, genre_cluster, load_index
from autocue.paths import BACKUPS_DIR, DATA_ROOT, INDEX_PATH, LOGS_DIR
from autocue.serato_tags import BEATGRID, MARKERS2, MARKERS_V1, CueEntry, parse_beatgrid, parse_markers2, read_geobs

ORIGIN_BACKFILL = "backfill"
DEMO_DIR = DATA_ROOT / "demo" / "_sicherung"  # the data root holds what the old project folder held
DEMO_LOGS_DIR = DATA_ROOT / "demo" / "_protokoll"
# run id -> the CSV of that write run (its run log is the .txt next to it)
DEFAULT_RUN_CSVS: dict[str, Path] = {
    "20261121-021252": LOGS_DIR / "gesamtlauf.csv",
    "20261121-111714": LOGS_DIR / "lauf_70.csv",
    "neu": DEMO_LOGS_DIR / "neu_schreiben.csv",
    "vergleich": DEMO_LOGS_DIR / "vergleich_schreiben.csv",
}

RECORD_FORMATS = ("autocue-tagwrite-backup/2", "autocue-tagwrite-backup/3")
_FORMAT_V3 = RECORD_FORMATS[1]
RESTORE_BEFORE_LEDGER = "before_ledger"  # mode of the restored events of the backfill
ON_BAR_MS = 1  # a written cue this close to a bar line of the grid now lies on it
LOCK_TIMEOUT_S = 10.0  # how long an import waits for the write lock before LockBusyError

# grid_evidence (the index one is INDEX_EVIDENCE.format(date))
INDEX_EVIDENCE = "index_{}_equal"
GRID_CSV, GRID_ON_BAR, GRID_RECORD, GRID_UNKNOWN = "csv_bars_equal", "on_bar_only", "record", "unknown"
# model_evidence
MODEL_RUN_LOG, MODEL_PRODUCTION, MODEL_UNKNOWN = "run_log", "production_json_unchanged", "unknown"
# tolerant_evidence
TOLERANT_STRICT, TOLERANT_RESAVE, TOLERANT_RECORD = "strict_equal_since_write", "after_serato_resave", "record"
TOLERANT_MISSING, TOLERANT_CHANGED = "file_missing", "audio_changed"
# file_state
FILE_MARKERS_AFTER, FILE_CUES_AFTER = "markers_after", "cues_after"
FILE_MARKERS_BEFORE, FILE_CUES_BEFORE = "markers_before", "cues_before"
FILE_CHANGED, FILE_MISSING = "changed", "missing"
RESTORED_STATES = (FILE_MARKERS_BEFORE, FILE_CUES_BEFORE)
WRITTEN_STATES = (FILE_MARKERS_AFTER, FILE_CUES_AFTER)
# written evidence
WRITTEN_FILE, WRITTEN_RUN_LOG, WRITTEN_RECORD = "file", "run_log", "record"
VERIFIED_BACKFILL = "backfill"  # "verified" of the written events

# RecordResult.action
ACTION_NEW, ACTION_PRESENT, ACTION_COMPLETED, ACTION_ERROR = "neu", "vorhanden", "ergaenzt", "fehler"
ACTION_NEVER = "nie_geschrieben"  # a /3 record without planned event whose file holds the old cues
_DEFAULT = object()  # import_backup_records(demo_dir=...) not given: DEMO_DIR

_MARKER_FRAMES = (MARKERS_V1, MARKERS2)
_SICHERUNG = re.compile(r"Sicherung ([^\s()]+\.json)")
_MODEL_LINE = re.compile(
    r"^Modell: (?P<dir>.+?)(?: \(erstellt (?P<d>\d\d)\.(?P<m>\d\d)\.(?P<y>\d{4}), (?P<H>\d\d):(?P<M>\d\d) Uhr\))?$"
)
_BACKUP_LINE = re.compile(r"^Cues werden geschrieben, Sicherungen nach (?P<dir>.+)$")
_LOG_HEAD_LINES = 10


class RecordError(ValueError):
    """A backup record cannot be read (German message)."""


# --------------------------------------------------------------------------- results


@dataclass
class RecordResult:
    """What the import did (or, dry, would do) with one backup record.

    action: ACTION_NEW (imported), ACTION_PRESENT (already in the ledger), ACTION_COMPLETED
    (a backfilled entry got its missing written / restored event), ACTION_NEVER (a /3 record
    of a write that never reached its file: not imported, see NEVER WRITTEN) or ACTION_ERROR
    (message). evidence: grid, model, tolerant and written evidence of the entry.
    """

    record: str
    origin: str
    run: str | None
    path: str | None
    action: str
    entry: str | None = None
    file_state: str | None = None
    restored: bool = False
    evidence: dict[str, str | None] = field(default_factory=dict)
    message: str | None = None

    def to_dict(self) -> dict:
        return {
            "record": self.record, "run": self.run, "origin": self.origin, "path": self.path, "action": self.action,
            "entry": self.entry, "file_state": self.file_state, "restored": self.restored,
            "grid_evidence": self.evidence.get("grid"), "model_evidence": self.evidence.get("model"),
            "tolerant_evidence": self.evidence.get("tolerant"), "written_evidence": self.evidence.get("written"),
            "message": self.message,
        }


@dataclass
class ImportReport:
    """Result of import_backup_records.

    imported: records imported (dry: that would be); skipped: records already in the ledger;
    completed: backfilled entries that got a missing written / restored event; restored:
    restored events appended (dry: that would be); missing: imported records whose file is
    gone; never: /3 records left out because their write never happened (ACTION_NEVER, also
    a note). evidence counts the imported records per "grid:…", "model:…", "tolerant:…",
    "file:…", "written:…" and "origin:…". problems: German texts of records not imported;
    notes: German hints that did not stop a record (a run CSV that does not fit, an
    unreadable index). records: one RecordResult per record found; events: the appended events.
    """

    imported: int = 0
    skipped: int = 0
    restored: int = 0
    missing: int = 0
    evidence: Counter = field(default_factory=Counter)
    problems: list[str] = field(default_factory=list)
    completed: int = 0
    dry_run: bool = False
    records: list[RecordResult] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    never: int = 0


@dataclass(frozen=True)
class MirrorReport:
    """Result of import_mirror. action: MIRROR_TAKEN, MIRROR_EXTENDED, MIRROR_CONTAINED or MIRROR_EMPTY."""

    source: str
    action: str
    events: int  # events taken over from the mirror (dry: that would be)
    mirror_events: int  # events in the mirror

    def to_dict(self) -> dict:
        return {"source": self.source, "action": self.action, "events": self.events,
                "mirror_events": self.mirror_events}


MIRROR_TAKEN, MIRROR_EXTENDED, MIRROR_CONTAINED, MIRROR_EMPTY = "uebernommen", "ergaenzt", "schon_enthalten", "leer"


# --------------------------------------------------------------------------- backup records


@dataclass(frozen=True)
class BackupRecord:
    """The fields of a tagwrite backup record (/2 or /3) the backfill uses.

    file: the record file; path: the track as the record names it; old / new: both marker
    frames before / after the write (None for a missing frame); audio: strict digest at
    write time; audio_tolerant / beatgrid / record_run: only in /3 records.
    """

    file: Path
    origin: str
    run: str
    format: str
    created: str
    created_at: datetime
    path: str
    audio: AudioDigest
    old: dict[str, bytes | None]
    new: dict[str, bytes | None]
    cues: tuple[CueEntry, ...]
    audio_tolerant: AudioDigest | None = None
    beatgrid: bytes | None = None


def load_record(file: Path, *, origin: str, run: str) -> BackupRecord:
    """The record in file (RecordError with a German reason when it is none or cannot be read)."""
    try:
        data = json.loads(Path(file).read_text(encoding="utf-8"))
    except OSError as exc:
        raise RecordError(f"Sicherung nicht lesbar: {file} ({exc.strerror or exc})") from exc
    except ValueError as exc:  # JSON and UTF-8 errors
        raise RecordError(f"Sicherung unlesbar: {file} ({exc})") from exc
    if not isinstance(data, dict) or data.get("format") not in RECORD_FORMATS:
        raise RecordError(f"keine autocue-Sicherung: {file}")
    try:
        created = str(data["created"])
        created_at = datetime.fromisoformat(created)
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=UTC)
        frames = data["frames"]
        v3 = data["format"] == _FORMAT_V3
        record_run = data.get("run") if v3 else None
        if not isinstance(data["path"], str) or not data["path"]:
            raise TypeError("path fehlt")
        return BackupRecord(
            file=Path(file),
            origin=origin,
            run=record_run if isinstance(record_run, str) and record_run else run,
            format=data["format"],
            created=created,
            created_at=created_at,
            path=data["path"],
            audio=digest_from_dict(data["audio"]),
            old={desc: _from_b64(frames[desc]["old"]) for desc in _MARKER_FRAMES},
            new={desc: _from_b64(frames[desc]["new"]) for desc in _MARKER_FRAMES},
            cues=tuple(_record_cue(cue) for cue in data["cues"]),
            audio_tolerant=digest_from_dict(data["audio_tolerant"]) if v3 else None,
            beatgrid=_from_b64(data.get("beatgrid_b64")) if v3 else None,
        )
    except (ValueError, KeyError, TypeError, AttributeError, binascii.Error) as exc:
        raise RecordError(f"Sicherung unlesbar: {file} ({exc!r})") from exc


def _from_b64(text: str | None) -> bytes | None:
    return None if text is None else base64.b64decode(text, validate=True)


def _record_cue(data: Mapping[str, Any]) -> CueEntry:
    """A CUE entry of a record's "cues" list ({slot, pos_ms, name, color "rrggbb"}), as tagwrite reads it."""
    color = bytes.fromhex(data["color"])
    if len(color) != 3:
        raise ValueError(f"Cue-Farbe unerwartet: {data['color']!r}")
    if not isinstance(data["name"], str):
        raise TypeError(f"Cue-Name ist kein Text: {data['name']!r}")
    return CueEntry(int(data["slot"]), int(data["pos_ms"]), (color[0], color[1], color[2]), data["name"])


def find_records(backups_dir: Path, demo_dir: Path | None) -> list[tuple[str, str, Path]]:
    """(origin, run, record file) of every record file: backups_dir/<run>/*.json, then demo_dir/**/*.json."""
    found: list[tuple[str, str, Path]] = []
    if Path(backups_dir).is_dir():
        for folder in sorted(p for p in Path(backups_dir).iterdir() if p.is_dir()):
            found += [(ORIGIN_BACKFILL, folder.name, file) for file in sorted(folder.glob("*.json")) if file.is_file()]
    if demo_dir is not None and Path(demo_dir).is_dir():
        found += [(ORIGIN_DEMO, file.parent.name, file) for file in sorted(Path(demo_dir).rglob("*.json"))
                  if file.is_file()]
    return found


# --------------------------------------------------------------------------- run CSVs and logs


@dataclass(frozen=True)
class CsvCue:
    """One cue row of a run CSV: slot (0-based), bar, position, name, score, and whether it was written."""

    slot: int
    bar: int | None
    pos_ms: int | None
    name: str
    score: float | None
    written: bool


@dataclass(frozen=True)
class RunCsv:
    """The cue rows of a run CSV by record file name (case-folded) and by track path (case-folded)."""

    path: Path
    by_record: dict[str, list[CsvCue]]
    by_path: dict[str, list[CsvCue]]

    def rows_for(self, record: BackupRecord) -> list[CsvCue]:
        rows = self.by_record.get(os.path.normcase(record.file.name))
        if rows is None:
            rows = self.by_path.get(os.path.normcase(record.path), [])
        return sorted(rows, key=lambda row: row.slot)


def read_run_csv(path: Path) -> RunCsv:
    """The rows of a CSV of "vorschlag --csv" with status "ok" and a cue (OSError when it cannot be read)."""
    by_record: dict[str, list[CsvCue]] = {}
    by_path: dict[str, list[CsvCue]] = {}
    with Path(path).open(encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh, delimiter=";"):
            try:
                if row.get("Status") != "ok" or not row.get("Cue"):
                    continue
                message = row.get("Meldung") or ""
                cue = CsvCue(
                    slot=int(row["Cue"]) - 1,
                    bar=int(row["Takt"]) if row.get("Takt") else None,
                    pos_ms=_csv_ms(row.get("Zeit") or ""),
                    name=row.get("Name") or "",
                    score=float(row["Score"].replace(",", ".")) if row.get("Score") else None,
                    written="geschrieben" in message,
                )
            except (ValueError, KeyError, AttributeError):
                continue
            match = _SICHERUNG.search(message)
            if match:
                by_record.setdefault(os.path.normcase(match.group(1)), []).append(cue)
            by_path.setdefault(os.path.normcase(row.get("Pfad") or ""), []).append(cue)
    return RunCsv(Path(path), by_record, by_path)


def _csv_ms(text: str) -> int | None:
    """Milliseconds of a CSV time "m:ss.mmm" (also "h:mm:ss.mmm"); None when it is none."""
    try:
        seconds = 0.0
        for part in text.strip().split(":"):
            seconds = seconds * 60 + float(part)
    except ValueError:
        return None
    return round(seconds * 1000) if text.strip() else None


@dataclass(frozen=True)
class RunLog:
    """The head of a run log: the model folder and its creation minute, and the backup folder."""

    path: Path
    model_dir: Path | None
    model_minute: str | None  # "2026-11-16T02:00"
    backup_dir: str | None


def read_run_log(path: Path) -> RunLog | None:
    """The run log's "Modell:" and "Sicherungen nach" lines (None when the log cannot be read)."""
    try:
        with Path(path).open(encoding="utf-8", errors="replace") as fh:
            head = [fh.readline().rstrip("\r\n") for _ in range(_LOG_HEAD_LINES)]
    except OSError:
        return None
    model_dir = minute = backup_dir = None
    for line in head:
        if model_dir is None and (match := _MODEL_LINE.match(line)):
            folder = Path(match["dir"])
            model_dir = folder if folder.is_absolute() else DATA_ROOT / folder  # relative to the old project folder
            if match["y"]:
                minute = f"{match['y']}-{match['m']}-{match['d']}T{match['H']}:{match['M']}"
        elif backup_dir is None and (match := _BACKUP_LINE.match(line)):
            backup_dir = match["dir"].strip()
    return RunLog(Path(path), model_dir, minute, backup_dir)


# --------------------------------------------------------------------------- context of an import


@dataclass(frozen=True)
class _IndexInfo:
    records: dict[str, TrackRecord]
    evidence: str  # "index_<date>_equal"
    modified: datetime
    path: Path


class _Sources:
    """The run CSVs, run logs, index and models of one import, each read once."""

    def __init__(self, csvs: Mapping[str, Path], index_path: Path | None, notes: list[str]) -> None:
        self.csv_paths = dict(csvs)
        self.index_path = index_path
        self.notes = notes
        self._csvs: dict[str, RunCsv | None] = {}
        self._logs: dict[str, RunLog | None] = {}
        self._models: dict[str, tuple[ModelRef, str] | None] = {}
        self._productions: dict[str, dict | None] = {}
        self._index: _IndexInfo | None | bool = False  # False: not read yet

    def csv(self, run: str) -> RunCsv | None:
        if run not in self._csvs:
            path = self.csv_paths.get(run)
            found = None
            if path is not None and Path(path).is_file():
                try:
                    found = read_run_csv(Path(path))
                except (OSError, UnicodeDecodeError, csv.Error) as exc:
                    self.notes.append(f"Lauf-CSV nicht lesbar, ohne Takte und Scores: {path} ({exc})")
            self._csvs[run] = found
        return self._csvs[run]

    def log(self, run: str) -> RunLog | None:
        if run not in self._logs:
            path = self.csv_paths.get(run)
            self._logs[run] = read_run_log(Path(path).with_suffix(".txt")) if path is not None else None
        return self._logs[run]

    def index(self) -> _IndexInfo | None:
        if self._index is False:
            self._index = None
            path = self.index_path
            if path is not None and Path(path).is_file():
                try:
                    modified = datetime.fromtimestamp(Path(path).stat().st_mtime).astimezone()
                    records = {record.id: record for record in load_index(Path(path))}
                    self._index = _IndexInfo(records, INDEX_EVIDENCE.format(f"{modified:%Y%m%d}"), modified, Path(path))
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    self.notes.append(f"Index nicht lesbar, ohne Index-Beleg: {path} ({exc})")
        return self._index

    def production(self, directory: Path) -> dict | None:
        """{"created", "decode", "mtime"} of a production folder's production.json (None when unreadable)."""
        key = os.path.normcase(os.path.abspath(directory))
        if key not in self._productions:
            found = None
            file = Path(directory) / registry.PRODUCTION_FILE
            try:
                data = json.loads(file.read_text(encoding="utf-8"))
                params = data["decode_params"]
                found = {
                    "created": str(data["meta"]["created"]),
                    "decode": _decode(params),
                    "mtime": datetime.fromtimestamp(file.stat().st_mtime, UTC),
                }
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                found = None
            self._productions[key] = found
        return self._productions[key]

    def model(self, record: BackupRecord) -> tuple[ModelRef, str]:
        """(model, model_evidence) of the run that wrote record."""
        log = self.log(record.run)
        if log is not None and _same_name(log.backup_dir, record.file.parent.name):
            if record.run not in self._models:
                self._models[record.run] = self._model_of_log(log)
            return self._models[record.run] or (_unknown_model(), MODEL_UNKNOWN)
        factory = registry.factory_dir()
        production = self.production(factory)
        if production is not None and production["mtime"] < record.created_at:
            ref = ModelRef(registry.FACTORY_VERSION, production["created"], str(factory.resolve()),
                           production["decode"], MODEL_PRODUCTION)
            return ref, MODEL_PRODUCTION
        return _unknown_model(), MODEL_UNKNOWN

    def _model_of_log(self, log: RunLog) -> tuple[ModelRef, str] | None:
        if log.model_dir is None or log.model_minute is None:
            return None
        production = self.production(log.model_dir)
        if production is None or production["created"][:16] != log.model_minute:
            return None
        version = registry.version_of_dir(log.model_dir)
        return ModelRef(version, production["created"], str(log.model_dir.resolve()), production["decode"],
                        MODEL_RUN_LOG), MODEL_RUN_LOG


def _decode(params: Mapping[str, Any]) -> dict:
    """The decode parameters of a pre-ledger run: production.json's, with the end rule "model"."""
    decode = dict(params)
    decode["end_rule"] = "model"
    decode["end_rule_clusters"] = list(decode.get("end_rule_clusters") or [])
    return decode


def _unknown_model() -> ModelRef:
    return ModelRef(UNKNOWN_MODEL.version, None, None, None, MODEL_UNKNOWN)


def _same_name(folder: str | None, name: str) -> bool:
    return folder is not None and os.path.normcase(Path(folder.rstrip("\\/")).name) == os.path.normcase(name)


# --------------------------------------------------------------------------- one record


@dataclass
class _Plan:
    """The events of one record to import."""

    record: BackupRecord
    planned: dict  # data of the planned event
    written: dict  # data of the written event
    restored: dict | None  # data of the restored event, None without
    result: RecordResult


def plan_record(
    record: BackupRecord,
    sources: _Sources,
    digests: DigestCache,
    *,
    library_root: Path | None,
) -> _Plan:
    """The planned / written / restored data of record against its file now (reads only).

    Raises OSError / MutagenError / ValueError when the file exists but cannot be read.
    """
    path = Path(paths.plain_path(record.path))
    geobs: dict[str, bytes] | None = None
    file: FileDigests | None = None
    if os.path.exists(path):
        try:
            geobs = read_geobs(path)
            file = digests.digests(path)
        except FileNotFoundError:  # gone in the meantime
            geobs, file = None, None
    file_state = FILE_MISSING if geobs is None or file is None else _file_state(record, geobs)
    tolerant, tolerant_evidence = _tolerant(record, file, file_state)
    track = track_data(record.path, strict=record.audio, tolerant=tolerant, library_root=library_root)

    run_csv = sources.csv(record.run)
    rows = run_csv.rows_for(record) if run_csv is not None else []
    csv_rows = _matching_rows(record, rows)
    if rows and csv_rows is None:
        sources.notes.append(f"Lauf-CSV passt nicht zu {record.file.name}: ohne Takte und Scores aus der CSV")
    grid_info, grid_evidence = _grid(record, geobs, csv_rows, track, sources.index())
    cues_meta = [
        {"pos_ms": cue.position_ms, "bar": row.bar, "score": row.score}
        for cue, row in zip(sorted(record.cues, key=lambda c: c.index), csv_rows or ())
    ]
    grid = grid_info.grid() if grid_info is not None else None
    cues = ledger_cues(record.cues, cues_meta, grid)
    model, model_evidence = sources.model(record)
    if file_state in WRITTEN_STATES:
        written_evidence = WRITTEN_FILE
    elif csv_rows and all(row.written for row in csv_rows):
        written_evidence = WRITTEN_RUN_LOG
    else:
        written_evidence = WRITTEN_RECORD
    folder = track.get("genre_folder") or ""
    index = sources.index()
    backfill = {
        "record_format": record.format,
        "created": record.created,
        "grid_evidence": grid_evidence,
        "model_evidence": model_evidence,
        "tolerant_evidence": tolerant_evidence,
        "file_state": file_state,
        "written_evidence": written_evidence,
        "csv": _project_text(run_csv.path) if csv_rows else None,
        "run_log": _project_text(sources.log(record.run).path) if model_evidence == MODEL_RUN_LOG else None,
        "index": _project_text(index.path) if index is not None and grid_evidence == index.evidence else None,
    }
    planned = {
        "track": track,
        "grid": grid_info.to_dict() if grid_info is not None else None,
        "markers_before": marker_digests(record.old),
        "markers_after": marker_digests(record.new),
        "cues": [cue.to_dict() for cue in cues],
        "model": model.to_dict(),
        "proposal": {"features_source": None, "genre_cluster": genre_cluster(folder) if folder else None},
        "backup_record": str(Path(record.file).absolute()),
        "backfill": backfill,
    }
    restored = file_state in RESTORED_STATES
    result = RecordResult(
        record=str(record.file), origin=record.origin, run=record.run, path=track["path"], action=ACTION_NEW,
        file_state=file_state, restored=restored, evidence=_evidence_of(backfill),
    )
    return _Plan(record, planned, _written_data(backfill), _restored_data(planned) if restored else None, result)


def _file_state(record: BackupRecord, geobs: Mapping[str, bytes]) -> str:
    """What the file holds now compared with the record (see file_state in the module docstring)."""
    current = {desc: geobs.get(desc) for desc in _MARKER_FRAMES}
    if current == record.new:
        return FILE_MARKERS_AFTER
    if current == record.old:
        return FILE_MARKERS_BEFORE
    now = _m2_cues(current[MARKERS2])
    if now is not None and now == _sorted_cues(record.cues):
        return FILE_CUES_AFTER
    old = _m2_cues(record.old[MARKERS2])
    if now is not None and old and now == old:
        return FILE_CUES_BEFORE
    return FILE_CHANGED


def _m2_cues(frame: bytes | None) -> tuple[CueEntry, ...] | None:
    """The CUE entries of a Markers2 frame by slot (() without the frame, None when it cannot be parsed)."""
    if frame is None:
        return ()
    try:
        return _sorted_cues(entry for entry in parse_markers2(frame) if isinstance(entry, CueEntry))
    except ValueError:
        return None


def _sorted_cues(cues) -> tuple[CueEntry, ...]:
    return tuple(sorted(cues, key=lambda cue: (cue.index, cue.position_ms, cue.name)))


def _tolerant(record: BackupRecord, file: FileDigests | None, file_state: str) -> tuple[AudioDigest | None, str]:
    """The tolerant digest the entry gets and its evidence (see track in the module docstring)."""
    if record.audio_tolerant is not None:
        return record.audio_tolerant, TOLERANT_RECORD
    if file is None:
        return None, TOLERANT_MISSING
    if tuple(file.strict) == tuple(record.audio):
        return tuple(file.tolerant), TOLERANT_STRICT
    known_cues = file_state in WRITTEN_STATES or file_state in RESTORED_STATES
    if file.strict[0] == record.audio[0] and known_cues:
        return tuple(file.tolerant), TOLERANT_RESAVE
    return None, TOLERANT_CHANGED


def _matching_rows(record: BackupRecord, rows: Sequence[CsvCue]) -> list[CsvCue] | None:
    """rows when they are exactly the record's cues (slot and position within ON_BAR_MS), else None."""
    cues = sorted(record.cues, key=lambda cue: cue.index)
    if not rows or len(rows) != len(cues):
        return None
    for cue, row in zip(cues, rows):
        if row.slot != cue.index or row.pos_ms is None or abs(row.pos_ms - cue.position_ms) > ON_BAR_MS:
            return None
    return list(rows)


def _grid(
    record: BackupRecord,
    geobs: Mapping[str, bytes] | None,
    csv_rows: Sequence[CsvCue] | None,
    track: Mapping[str, Any],
    index: _IndexInfo | None,
) -> tuple[GridInfo | None, str]:
    """The grid of the entry and its evidence (see grid in the module docstring)."""
    if record.beatgrid is not None:
        try:
            return GridInfo.from_frame(record.beatgrid, evidence=GRID_RECORD), GRID_RECORD
        except ValueError:
            pass
    frame = (geobs or {}).get(BEATGRID)
    if frame is None:
        return None, GRID_UNKNOWN
    try:
        beatgrid = parse_beatgrid(frame)
        grid = Grid.from_beatgrid(beatgrid)
    except ValueError:  # malformed frame, or a grid without markers
        return None, GRID_UNKNOWN
    bars = []
    for cue in record.cues:
        bar, _ = grid.nearest_bar(cue.position_ms / 1000.0)
        if abs(round(float(grid.bar_time(bar)) * 1000.0) - cue.position_ms) > ON_BAR_MS:
            return None, GRID_UNKNOWN
        bars.append((cue.index, int(bar)))
    csv_equal = None
    if csv_rows:
        csv_equal = sorted(bars) == sorted((row.slot, row.bar) for row in csv_rows)
        if not csv_equal:
            return None, GRID_UNKNOWN
    evidence = GRID_ON_BAR
    if _index_grid_equal(index, track, beatgrid, record):
        evidence = index.evidence
    elif csv_equal:
        evidence = GRID_CSV
    return GridInfo.from_frame(frame, evidence=evidence), evidence


def _index_grid_equal(index: _IndexInfo | None, track: Mapping[str, Any], beatgrid, record: BackupRecord) -> bool:
    """True when the index, made before the write, holds the track with the same grid as now."""
    if index is None or not track.get("track_id") or index.modified >= record.created_at:
        return False
    old = index.records.get(track["track_id"])
    if old is None or old.grid is None or not old.has_grid:
        return False
    return (list(old.grid.positions_s), list(old.grid.beats_to_next), old.grid.bpm) == (
        list(beatgrid.positions_s), list(beatgrid.beats_to_next), beatgrid.bpm
    )


def _written_data(backfill: Mapping[str, Any]) -> dict:
    return {"file": None, "verified": VERIFIED_BACKFILL, "written_at": backfill.get("created"),
            "evidence": backfill.get("written_evidence")}


def _restored_data(planned: Mapping[str, Any]) -> dict:
    backfill = planned.get("backfill") or {}
    track = planned.get("track") or {}
    return {
        "backup_record": planned.get("backup_record"), "mode": RESTORE_BEFORE_LEDGER, "kept": [],
        "track": {"path": track.get("path")}, "evidence": backfill.get("file_state"),
    }


def _evidence_of(backfill: Mapping[str, Any]) -> dict[str, str | None]:
    return {
        "grid": backfill.get("grid_evidence"), "model": backfill.get("model_evidence"),
        "tolerant": backfill.get("tolerant_evidence"), "written": backfill.get("written_evidence"),
    }


def _project_text(path: Path) -> str:
    """path relative to the data root (the old project folder; POSIX), absolute when it lies elsewhere."""
    try:
        return Path(path).resolve().relative_to(DATA_ROOT.resolve()).as_posix()
    except ValueError:
        return str(path)


# --------------------------------------------------------------------------- the import


def import_backup_records(
    ledger: Ledger,
    *,
    backups_dir: Path | None = None,
    demo_dir: Path | None | Any = _DEFAULT,
    csvs: Mapping[str, Path] | None = None,
    index_path: Path | None = None,
    dry_run: bool = False,
    include_demo: bool = True,
    library_root: Path | None = None,
    digests: DigestCache | None = None,
    progress: Callable[[int, int, str], None] | None = None,
) -> ImportReport:
    """Import every backup record not in the ledger yet (see the module docstring); music files are only read.

    Defaults (read at call time): BACKUPS_DIR, DEMO_DIR (when demo_dir is not given; None
    means no demo records, and so does include_demo=False), DEFAULT_RUN_CSVS, INDEX_PATH of
    this module, paths.LIBRARY_ROOT, the digest cache of the state folder (saved unless
    dry_run). progress(n, total, path) is called per record. dry_run appends nothing and
    needs neither the machine gate nor the lock. Raises MachineNotAllowed, LockBusyError,
    LedgerError / LedgerCorrupt (nothing appended in the last two cases unless the error
    came mid-way).
    """
    backups_dir = Path(backups_dir if backups_dir is not None else BACKUPS_DIR)
    if demo_dir is _DEFAULT:
        demo_dir = DEMO_DIR
    demo_dir = Path(demo_dir) if include_demo and demo_dir is not None else None
    csvs = DEFAULT_RUN_CSVS if csvs is None else csvs
    index_path = INDEX_PATH if index_path is None else index_path
    root = library_root if library_root is not None else paths.LIBRARY_ROOT
    root = None if root is None else Path(root)  # None: no library, every record is outside it
    if not dry_run:
        state.require_machine()
    report = ImportReport(dry_run=dry_run)
    sources = _Sources(csvs, index_path, report.notes)
    cache = digests if digests is not None else DigestCache()

    records: list[BackupRecord] = []
    found = find_records(backups_dir, demo_dir)
    for origin, run, file in found:
        try:
            records.append(load_record(file, origin=origin, run=run))
        except RecordError as exc:
            report.problems.append(str(exc))
            report.records.append(RecordResult(str(file), origin, run, None, ACTION_ERROR, message=str(exc)))
    records.sort(key=lambda record: (record.created_at, str(record.file)))

    existing = ledger.entries(resolve=False)
    plans: list[_Plan] = []
    for n, record in enumerate(records, 1):
        if progress is not None:
            progress(n, len(records), record.path)
        if entry_for_record(existing.values(), record.file) is not None:
            continue  # decided below, under the lock
        try:
            plan = plan_record(record, sources, cache, library_root=root)
        except (OSError, MutagenError, ValueError) as exc:
            message = f"Datei nicht lesbar, Sicherung nicht eingetragen: {record.path} ({exc})"
            report.problems.append(message)
            report.records.append(RecordResult(str(record.file), record.origin, record.run, record.path,
                                               ACTION_ERROR, message=message))
            continue
        if _never_written(plan):
            message = (f"Schreibvorgang nie ausgeführt, nicht eingetragen: {record.path} "
                       f"(Sicherung {record.file.name} ohne Ledger-Eintrag, die Datei hat die Cues von vorher)")
            report.notes.append(message)
            report.never += 1
            plan.result.action, plan.result.message, plan.result.restored = ACTION_NEVER, message, False
            report.records.append(plan.result)
            continue
        plans.append(plan)
    planned_files = {os.path.normcase(str(plan.record.file)) for plan in plans}
    with nullcontext() if dry_run else _write_lock():
        fresh = existing if dry_run else ledger.entries(resolve=False)
        for record in records:
            if os.path.normcase(str(record.file)) in planned_files:
                continue
            entry = entry_for_record(fresh.values(), record.file)
            if entry is not None:
                _keep_or_complete(ledger, record, entry, report)
        for plan in plans:
            entry = None if dry_run else entry_for_record(fresh.values(), plan.record.file)
            if entry is not None:  # another import came first
                _keep_or_complete(ledger, plan.record, entry, report)
                continue
            _import(ledger, plan, report)
    if not dry_run:
        cache.save()
    order = {os.path.normcase(str(record.file)): n for n, record in enumerate(records)}
    report.records.sort(key=lambda item: order.get(os.path.normcase(item.record), -1))
    return report


def _never_written(plan: _Plan) -> bool:
    """True for a /3 record whose file holds the cues from before (see NEVER WRITTEN in the module docstring)."""
    return plan.record.format == _FORMAT_V3 and plan.result.file_state in RESTORED_STATES


def unimported_records(ledger: Ledger, backups_dir: Path | None = None) -> list[Path]:
    """The records of writes from before the ledger (format /2) in backups_dir/<run>/ the ledger does not know.

    Such a write is invisible to the never-twice rule until "ledger-import" entered it, so
    the CLI refuses to write or undo while this list is not empty. Records the ledger knows
    (matched by file name, as entry_for_record does) are not read; other files that are no
    /2 record are ignored. backups_dir None: BACKUPS_DIR.
    """
    backups_dir = Path(backups_dir if backups_dir is not None else BACKUPS_DIR)
    known = {_record_name(entry.backup_record) for entry in ledger.entries(resolve=False).values()
             if entry.backup_record}
    found = []
    for _, _, file in find_records(backups_dir, None):
        if _record_name(file) in known:
            continue
        try:
            data = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("format") == RECORD_FORMATS[0]:
            found.append(file)
    return found


def _record_name(path: str | os.PathLike) -> str:
    return os.path.normcase(os.path.basename(paths.plain_path(path)))


def _import(ledger: Ledger, plan: _Plan, report: ImportReport) -> None:
    """Append the events of plan (unless the report is a dry run) and count it."""
    record, result = plan.record, plan.result
    if not report.dry_run:
        planned = ledger.append(PLANNED, origin=record.origin, run=record.run, **plan.planned)
        report.events.append(planned)
        result.entry = planned.id
        report.events.append(ledger.append(WRITTEN, origin=record.origin, run=record.run, ref=planned.id,
                                           **plan.written))
        if plan.restored is not None:
            report.events.append(ledger.append(RESTORED, origin=record.origin, run=record.run, ref=planned.id,
                                               **plan.restored))
    report.imported += 1
    report.restored += plan.restored is not None
    report.missing += result.file_state == FILE_MISSING
    for kind, value in result.evidence.items():
        report.evidence[f"{kind}:{value}"] += 1
    report.evidence[f"file:{result.file_state}"] += 1
    report.evidence[f"origin:{record.origin}"] += 1
    report.records.append(result)


def _keep_or_complete(ledger: Ledger, record: BackupRecord, entry: WriteEntry, report: ImportReport) -> None:
    """A record already in the ledger: add a backfilled entry's missing written / restored event, else nothing."""
    backfill = entry.planned.data.get("backfill")
    result = RecordResult(str(record.file), record.origin, record.run, entry.path, ACTION_PRESENT, entry=entry.id,
                          restored=entry.restored is not None)
    if isinstance(backfill, Mapping):
        result.file_state = backfill.get("file_state")
        result.evidence = _evidence_of(backfill)
    ours = isinstance(backfill, Mapping) and entry.origin in (ORIGIN_BACKFILL, ORIGIN_DEMO)
    needs_written = ours and entry.outcome is None
    needs_restored = ours and entry.restored is None and backfill.get("file_state") in RESTORED_STATES
    if not (needs_written or needs_restored):
        report.skipped += 1
        report.records.append(result)
        return
    if not report.dry_run:
        if needs_written:
            report.events.append(ledger.append(WRITTEN, origin=entry.origin, run=entry.planned.run, ref=entry.id,
                                               **_written_data(backfill)))
        if needs_restored:
            report.events.append(ledger.append(RESTORED, origin=entry.origin, run=entry.planned.run, ref=entry.id,
                                               **_restored_data(entry.planned.data)))
    report.completed += 1
    report.restored += needs_restored
    result.action, result.restored = ACTION_COMPLETED, result.restored or needs_restored
    report.records.append(result)


@contextmanager
def _write_lock() -> Iterator[None]:
    """The write lock for the appends: the one this process holds, else acquired for LOCK_TIMEOUT_S."""
    if locks.write_lock_held():
        yield
        return
    with locks.write_lock(purpose="ledger-import", timeout_s=LOCK_TIMEOUT_S):
        yield


def import_into(ledger_path: Path, **options: Any) -> tuple[Ledger, ImportReport]:
    """A ledger at ledger_path (mirrored nowhere) with every backup record imported; options of import_backup_records.

    For tests and experiments that need the ledger of the real records in a temporary
    folder: music files are only read, only ledger_path (and the digest cache of the state
    folder) is written.
    """
    ledger = Ledger(Path(ledger_path))
    return ledger, import_backup_records(ledger, **options)


# --------------------------------------------------------------------------- the mirror


def lost_ledger_mirror(ledger: Ledger) -> Path | None:
    """The ledger's mirror when the ledger holds no event but the mirror does (the ledger was lost), else None."""
    mirror = ledger.mirror
    if mirror is None or ledger.events() or not Path(mirror).is_file():
        return None
    try:
        return Path(mirror) if Ledger(Path(mirror)).events() else None
    except LedgerError:
        return Path(mirror)  # a damaged mirror is still no reason to start a new ledger over it


def import_mirror(ledger: Ledger, source: Path, *, dry_run: bool = False) -> MirrorReport:
    """Put the mirror's events into the ledger (see MIRROR in the module docstring).

    Raises LedgerCorrupt for a damaged mirror (also one with a torn end) or ledger,
    LedgerError when ledger and mirror differ, OSError when the mirror cannot be read, and
    (unless dry_run) MachineNotAllowed / LockBusyError like every ledger write.
    """
    source = Path(source)
    data = source.read_bytes()
    reader = Ledger(source)
    mirrored = reader.events()
    if reader.torn_last_line:
        raise LedgerCorrupt(f"Spiegel beschädigt: {source} endet mit einem unvollständigen Eintrag")
    if not mirrored:
        return MirrorReport(str(source), MIRROR_EMPTY, 0, 0)
    if not dry_run:
        state.require_machine()
    with nullcontext() if dry_run else _write_lock():
        current = ledger.events()
        ids_now, ids_mirror = [event.id for event in current], [event.id for event in mirrored]
        if ids_mirror == ids_now[: len(ids_mirror)]:
            return MirrorReport(str(source), MIRROR_CONTAINED, 0, len(mirrored))
        if not current:
            if not dry_run:
                _replace_ledger(ledger.path, data)
            action = MIRROR_TAKEN
        elif ids_now == ids_mirror[: len(ids_now)]:
            prefix = ledger.path.read_bytes()
            if not (prefix.endswith(b"\n") and data.startswith(prefix)):
                raise LedgerError(
                    f"Spiegel {source} und Ledger {ledger.path} haben dieselben Einträge in anderer Form – "
                    "nichts übernommen"
                )
            if not dry_run:
                _append_bytes(ledger.path, data[len(prefix) :])
            action = MIRROR_EXTENDED
        else:
            raise LedgerError(
                f"Spiegel {source} gehört nicht zu diesem Ledger ({ledger.path}): beide haben eigene Einträge – "
                "nichts übernommen"
            )
        if not dry_run and [event.id for event in ledger.events()] != ids_mirror:
            raise LedgerError(f"Ledger {ledger.path} nach der Übernahme nicht wie der Spiegel")
    return MirrorReport(str(source), action, len(mirrored) - len(current), len(mirrored))


def _replace_ledger(target: Path, data: bytes) -> None:
    """Write data as the ledger file (temporary file, fsync, os.replace)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.spiegel.tmp")
    try:
        with tmp.open("xb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _append_bytes(target: Path, data: bytes) -> None:
    with target.open("ab") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
