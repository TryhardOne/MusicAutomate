"""The ledger of tool writes: one append-only JSON-lines file in the state folder.

    ledger = Ledger()                          # <state>/ledger/ledger.jsonl, mirrored to data/ledger_mirror/<PC>.jsonl
    with locks.write_lock(purpose="vorschlag --schreiben"):
        journal = LedgerJournal(ledger, run=run_id, origin="cli", model=model_ref(production))
        journal.bind(path, cues_meta=[{"pos_ms": 37980, "bar": 16, "score": 0.91}], features_source="cache",
                     genre_cluster="techno")
        tagwrite.apply_write(plan, backup_dir, journal=journal)   # calls journal.planned / written / failed
    ledger.mirror_now()
    entry = ledger.entry_for_path(path)        # what autocue last wrote into that file (WriteEntry)

FORMAT (schema v1). One event per line, UTF-8 JSON without line breaks inside:

    {"v": 1, "seq": 261, "event": "planned", "id": "<uuid4 hex>", "time": "<UTC ISO>", "host": "STUDIOPC",
     "origin": "musicautomate", "run": "20261122-101500", "ref": null, ...event data...}

seq rises by one per event; id is unique; ref links an event to the "planned" event it
belongs to. Events (EVENTS): planned, written, write_failed, restored, observed, moved,
no_proposal, model_switched, note. A planned event carries track (path, rel_path,
track_id, genre_folder, audio, audio_tolerant), grid (GridInfo), markers_before /
markers_after (SHA-256 of both marker frames, None for a missing frame), cues (LedgerCue),
model (ModelRef, with the decode parameters really used), proposal and backup_record.
The data of the others as LedgerJournal and follow_moves write them: written {file
{size, mtime_ns} | null, verified}; write_failed {error, file_unchanged}; restored
{backup_record, mode, kept, track {path}} (ref null for a record without planned event);
moved {from_path, to_path, rel_path, track_id, audio_tolerant}; no_proposal {track, model,
proposal}; observed, model_switched and note carry what their writers define (a note
"torn_tail" is the ledger's own). A line with v > LEDGER_VERSION raises LedgerError.

WRITE ENTRIES. A write entry is a planned event plus its outcome (written or write_failed
with ref = its id), the restored event of its backup record, its moved events and its
newest observed event. Its status: ENTRY_WRITTEN, ENTRY_FAILED (write_failed with
file_unchanged) or, when the outcome is missing (process killed, power loss) or a failed
write may have changed the file (file_unchanged false), decided from the file as it is
now: marker digests equal to markers_after (or its parsed cues equal to the planned cues)
-> written, equal to markers_before while the file was never replaced (size and mtime as
the backup record noted them) -> failed, otherwise ENTRY_PENDING (undecided; treat as
possibly tool-written). The CLI persists such decisions at the start of every write run. A restored event of a successful undo (mode strict or
cue_level) decides such an entry as written without reading the file, and
LedgerJournal.restored appends the missing "written" outcome before it, so an undone
write never turns into a failed one once the file holds the old cues again. The current
entry of a file (current_entry, entry_for_path) is its newest one, or, when that one was
undone after it had replaced autocue's own earlier write, the earlier one again.

APPENDING. Every append happens under the write lock of this process (locks.write_lock,
checked) on a computer that passes the machine gate (state.require_machine). The event is
written with one write() call and one os.fsync. Before that, append re-hashes every byte
this object parsed before; a change there means a full re-read, so damage anywhere in
the file raises LedgerCorrupt instead of being appended to. check_appendable() runs the
same checks without appending. Readers take no lock.

TORN LINES. A crash can tear at most the end of the file. A reader skips invalid bytes
after the last valid line and reports them (torn_last_line); a valid last line whose
newline is missing counts. Before appending, the writer ends an unterminated last line
with a newline; invalid bytes at the end are acknowledged by a "note" event
(note "torn_tail", their length and SHA-256) written in the same append, so they stay
legible as what they are. Any other invalid line raises LedgerCorrupt, and so do falling
seq numbers and repeated ids; every provenance-dependent command then refuses (exit 6).

IDENTITY AND MOVES. A track is its path plus the tolerant audio digest
(autocue.audio_identity). An entry follows its file to a new path only when the old path
is gone, exactly one library file has its tolerant digest, that file is not the current
path of another entry and no other gone file claims it (plan_moves / Ledger.follow_moves,
which appends a "moved" event); a caller may add an accept check of that file and count a
path that now holds other audio as gone (autocue.corrections does both). Entries with
origin "demo" or a path outside the library never claim library files by digest: the demo
copies share their audio with hand-cued library originals.

MIRROR. mirror_now() copies the ledger byte for byte to the mirror file (temporary file +
os.replace). It refuses (a warning only, mirror_error) a ledger that does not parse as a
whole and a mirror whose first event is not the ledger's first event (a mirror of another
or of a lost ledger): the mirror is the copy that survives a lost ledger. Only the ledger
of this computer's own state folder is mirrored into the project (state.mirror_path).

LOST LEDGER. The state folder's own ledger (Ledger() with path None) refuses every append
(LedgerError, exit 6) while it holds no event but its mirror does: the ledger was lost
(a new Windows, a reset profile) and the synced mirror survived. Starting it anew would
forget which tracks autocue already handled; "ledger-import --aus-spiegel" brings it back
first (autocue.backfill.import_mirror, which writes the file directly). check_not_lost()
applies the same rule for a reader (the choice of training examples would otherwise take
every tool cue for the user's own).
"""

import base64
import hashlib
import json
import os
import sys
import tempfile
import uuid
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, is_dataclass, replace
from datetime import UTC, datetime
from pathlib import Path, PurePath
from typing import TYPE_CHECKING, Any, BinaryIO, Protocol, runtime_checkable

from mutagen import MutagenError

from autocue import locks, paths, state
from autocue.audio_identity import AudioDigest, digest_dict, digest_from_dict, file_digests
from autocue.grid import Grid
from autocue.library import cue_class, track_id
from autocue.serato_tags import MARKERS2, MARKERS_V1, CueEntry, parse_beatgrid, parse_markers2, read_geobs
from autocue.surrogates import json_text

if TYPE_CHECKING:
    from autocue.tagwrite import WritePlan

LEDGER_VERSION = 1

PLANNED, WRITTEN, WRITE_FAILED, RESTORED = "planned", "written", "write_failed", "restored"
OBSERVED, MOVED, NO_PROPOSAL, MODEL_SWITCHED, NOTE = "observed", "moved", "no_proposal", "model_switched", "note"
EVENTS = (PLANNED, WRITTEN, WRITE_FAILED, RESTORED, OBSERVED, MOVED, NO_PROPOSAL, MODEL_SWITCHED, NOTE)
OUTCOMES = (WRITTEN, WRITE_FAILED)
_NEEDS_PLANNED_REF = (WRITTEN, WRITE_FAILED, OBSERVED, MOVED)
ENVELOPE = ("v", "seq", "event", "id", "time", "host", "origin", "run", "ref")

MARKER_DESCS = (MARKERS2, MARKERS_V1)  # key order of markers_before / markers_after
TORN_NOTE = "torn_tail"
ORIGIN_DEMO = "demo"

# WriteEntry.status values
ENTRY_WRITTEN, ENTRY_FAILED, ENTRY_PENDING = "written", "failed", "pending"

# Modes of restored events (tagwrite.RESTORE_STRICT / RESTORE_CUE_LEVEL / RESTORE_ALREADY). A
# successful undo proves that the tool's cues were in the file; "already" (the file held
# the old cues when an undo was asked for) proves nothing about the write.
RESTORE_PROOF_MODES = ("strict", "cue_level")
RESTORE_ALREADY = "already"

_CHECK_BYTES = 64  # bytes before the parsed offset compared on every refresh (detects a replaced file)


class LedgerError(RuntimeError):
    """The ledger cannot be read or appended to (exit code 6); German message."""


class LedgerCorrupt(LedgerError):
    """A line of the ledger other than the torn end is not a valid event (exit code 6)."""


# --------------------------------------------------------------------------- event parts


@dataclass(frozen=True)
class LedgerCue:
    """A written cue: slot, position, name, colour "rrggbb", class (library.CUE_CLASSES), bar and score."""

    slot: int
    pos_ms: int
    name: str
    color: str
    cls: str
    bar: int | None = None
    score: float | None = None

    def to_dict(self) -> dict:
        return {
            "slot": self.slot, "pos_ms": self.pos_ms, "bar": self.bar, "name": self.name, "cls": self.cls,
            "color": self.color, "score": self.score,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "LedgerCue":
        name = str(data.get("name") or "")
        bar, score = data.get("bar"), data.get("score")
        return cls(
            slot=int(data["slot"]),
            pos_ms=int(data["pos_ms"]),
            name=name,
            color=str(data.get("color") or ""),
            cls=str(data.get("cls") or cue_class(name)),
            bar=None if bar is None else int(bar),
            score=None if score is None else float(score),
        )


@dataclass(frozen=True)
class GridInfo:
    """The beat grid a write was computed on.

    source "serato" (the file's "Serato BeatGrid" frame) or "own" (autocue's own estimate,
    stage G: estimator "owngrid/<version>" and a confidence; never written into the file).
    evidence: how the grid is known ("plan": taken from the write plan; the backfill uses
    others). frame_b64 holds the whole frame, so grid() can rebuild the Grid.
    """

    source: str
    frame_sha256: str | None
    frame_b64: str | None
    bpm: float | None
    first_marker_s: float | None
    n_markers: int
    evidence: str = "plan"
    estimator: str | None = None
    confidence: float | None = None

    def frame(self) -> bytes | None:
        return None if self.frame_b64 is None else base64.b64decode(self.frame_b64)

    def grid(self) -> Grid | None:
        """The Grid of the stored frame; None without a frame or markers, or for a frame that is no grid."""
        frame = self.frame()
        if frame is None:
            return None
        try:
            beatgrid = parse_beatgrid(frame)
            return Grid.from_beatgrid(beatgrid) if beatgrid.bpm is not None else None
        except ValueError:  # SeratoTagError is a ValueError, and so are Grid's checks
            return None

    @classmethod
    def from_frame(
        cls,
        frame: bytes,
        source: str = "serato",
        evidence: str = "plan",
        *,
        estimator: str | None = None,
        confidence: float | None = None,
    ) -> "GridInfo":
        """GridInfo of a "Serato BeatGrid" frame (SeratoTagError when it is malformed)."""
        beatgrid = parse_beatgrid(frame)
        return cls(
            source=source,
            frame_sha256=hashlib.sha256(frame).hexdigest(),
            frame_b64=base64.b64encode(frame).decode("ascii"),
            bpm=beatgrid.bpm,
            first_marker_s=beatgrid.positions_s[0] if beatgrid.positions_s else None,
            n_markers=len(beatgrid.positions_s),
            evidence=evidence,
            estimator=estimator,
            confidence=confidence,
        )

    def to_dict(self) -> dict:
        data = {
            "source": self.source, "frame_sha256": self.frame_sha256, "frame_b64": self.frame_b64, "bpm": self.bpm,
            "first_marker_s": self.first_marker_s, "n_markers": self.n_markers, "evidence": self.evidence,
            "estimator": self.estimator,
        }
        if self.confidence is not None:
            data["confidence"] = self.confidence
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "GridInfo":
        bpm, first, confidence = data.get("bpm"), data.get("first_marker_s"), data.get("confidence")
        return cls(
            source=str(data["source"]),
            frame_sha256=data.get("frame_sha256"),
            frame_b64=data.get("frame_b64"),
            bpm=None if bpm is None else float(bpm),
            first_marker_s=None if first is None else float(first),
            n_markers=int(data.get("n_markers") or 0),
            evidence=str(data.get("evidence") or "plan"),
            estimator=data.get("estimator"),
            confidence=None if confidence is None else float(confidence),
        )


@dataclass(frozen=True)
class ModelRef:
    """The model that proposed a write: version, creation time, folder and the decode parameters used."""

    version: str
    created: str | None
    path: str | None
    decode: dict | None
    evidence: str = "loaded"

    def to_dict(self) -> dict:
        return {"version": self.version, "created": self.created, "path": self.path, "decode": self.decode,
                "evidence": self.evidence}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ModelRef":
        decode = data.get("decode")
        return cls(
            version=str(data["version"]),
            created=data.get("created"),
            path=data.get("path"),
            decode=dict(decode) if isinstance(decode, Mapping) else None,
            evidence=str(data.get("evidence") or "loaded"),
        )


UNKNOWN_MODEL = ModelRef("unbekannt", None, None, None, "fehlt")


@dataclass(frozen=True)
class Event:
    """One ledger line: the envelope fields and the event's own data (all other keys)."""

    v: int
    seq: int
    event: str
    id: str
    time: str
    host: str
    origin: str
    run: str | None
    ref: str | None
    data: dict

    def to_dict(self) -> dict:
        return {
            "v": self.v, "seq": self.seq, "event": self.event, "id": self.id, "time": self.time, "host": self.host,
            "origin": self.origin, "run": self.run, "ref": self.ref, **self.data,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "Event":
        """The event of a parsed line; ValueError when an envelope field is missing or of the wrong type."""
        if not isinstance(raw, Mapping):
            raise ValueError("kein JSON-Objekt")
        missing = [key for key in ENVELOPE if key not in raw]
        if missing:
            raise ValueError(f"es fehlt {', '.join(missing)}")
        v, seq = raw["v"], raw["seq"]
        if type(v) is not int or type(seq) is not int or seq < 1:
            raise ValueError("v und seq müssen ganze Zahlen sein")
        for key in ("event", "id", "time", "host", "origin"):
            if not isinstance(raw[key], str) or not raw[key]:
                raise ValueError(f"{key} muss ein Text sein")
        for key in ("run", "ref"):
            if raw[key] is not None and not isinstance(raw[key], str):
                raise ValueError(f"{key} muss ein Text oder null sein")
        data = {key: value for key, value in raw.items() if key not in ENVELOPE}
        return cls(v, seq, raw["event"], raw["id"], raw["time"], raw["host"], raw["origin"], raw["run"], raw["ref"],
                   data)


# --------------------------------------------------------------------------- write entries


@dataclass
class WriteEntry:
    """A planned write with what became of it (see WRITE ENTRIES in the module docstring).

    resolution is set by the Ledger for an entry without a definite outcome: ENTRY_WRITTEN
    or ENTRY_FAILED as decided from the file, None when undecided (or not resolved).
    """

    planned: Event
    outcome: Event | None = None
    restored: Event | None = None
    moves: list[Event] = field(default_factory=list)
    last_observed: Event | None = None
    resolution: str | None = None

    @property
    def id(self) -> str:
        return self.planned.id

    @property
    def track(self) -> dict:
        track = self.planned.data.get("track")
        return track if isinstance(track, dict) else {}

    @property
    def planned_path(self) -> str:
        """The path the write went to."""
        return str(self.track.get("path") or "")

    @property
    def path(self) -> str:
        """The file's current path: the planned path, or the target of the newest followed move."""
        for move in reversed(self.moves):
            if move.data.get("to_path"):
                return str(move.data["to_path"])
        return self.planned_path

    @property
    def cues(self) -> tuple[LedgerCue, ...]:
        return tuple(LedgerCue.from_dict(cue) for cue in self.planned.data.get("cues") or ())

    @property
    def grid(self) -> GridInfo | None:
        grid = self.planned.data.get("grid")
        return GridInfo.from_dict(grid) if isinstance(grid, Mapping) else None

    @property
    def model(self) -> ModelRef:
        model = self.planned.data.get("model")
        return ModelRef.from_dict(model) if isinstance(model, Mapping) else UNKNOWN_MODEL

    @property
    def audio(self) -> AudioDigest | None:
        """The strict audio digest at planning time (as tagwrite checks it)."""
        return _digest_or_none(self.track.get("audio"))

    @property
    def audio_tolerant(self) -> AudioDigest | None:
        return _digest_or_none(self.track.get("audio_tolerant"))

    @property
    def origin(self) -> str:
        return self.planned.origin

    @property
    def is_demo(self) -> bool:
        return self.origin == ORIGIN_DEMO

    @property
    def backup_record(self) -> str | None:
        record = self.planned.data.get("backup_record")
        return str(record) if record else None

    @property
    def markers_before(self) -> dict:
        return dict(self.planned.data.get("markers_before") or {})

    @property
    def markers_after(self) -> dict:
        return dict(self.planned.data.get("markers_after") or {})

    @property
    def needs_resolution(self) -> bool:
        """No outcome, or a failed write that may have changed the file: only the file can tell."""
        if self.outcome is None:
            return True
        return self.outcome.event == WRITE_FAILED and not self.outcome.data.get("file_unchanged", False)

    @property
    def restore_proves_write(self) -> bool:
        """A successful undo (mode strict or cue level) found the tool's cues in the file: it was written."""
        return self.restored is not None and self.restored.data.get("mode") in RESTORE_PROOF_MODES

    @property
    def status(self) -> str:
        """ENTRY_WRITTEN, ENTRY_FAILED or ENTRY_PENDING (see the module docstring)."""
        if not self.needs_resolution:
            return ENTRY_WRITTEN if self.outcome.event == WRITTEN else ENTRY_FAILED
        if self.restore_proves_write:  # the file holds the old cues again; the undo is the proof
            return ENTRY_WRITTEN
        return self.resolution or ENTRY_PENDING

    def in_library(self, library_root: Path | None = None) -> bool:
        return _inside(self.path, _root(library_root))

    def can_claim_library(self, library_root: Path | None = None) -> bool:
        """True when this entry may be matched to library files by digest (not demo, path in the library)."""
        return not self.is_demo and self.in_library(library_root)


def _digest_or_none(data: Any) -> AudioDigest | None:
    try:
        return digest_from_dict(data)
    except (ValueError, KeyError, TypeError):
        return None


def build_entries(events: Iterable[Event]) -> dict[str, WriteEntry]:
    """Write entries (planned id -> WriteEntry, in ledger order) from events, without file access.

    The first outcome of a planned event counts; a restored event belongs to the planned
    event it refers to, or else to the one with the same backup record (entry_for_record);
    a restored event of a successful undo is never replaced by a later one that is not.
    Events referring to unknown ids are ignored.
    """
    entries: dict[str, WriteEntry] = {}
    for event in events:
        if event.event == PLANNED:
            entries[event.id] = WriteEntry(event)
            continue
        entry = entries.get(event.ref) if event.ref else None
        if event.event in OUTCOMES:
            if entry is not None and entry.outcome is None:
                entry.outcome = event
        elif event.event == RESTORED:
            if entry is None and event.data.get("backup_record"):
                entry = entry_for_record(entries.values(), str(event.data["backup_record"]))
            if entry is not None and not entry.restore_proves_write:
                entry.restored = event
        elif event.event == MOVED and entry is not None:
            entry.moves.append(event)
        elif event.event == OBSERVED and entry is not None:
            entry.last_observed = event
    return entries


def current_entry(entries: Sequence[WriteEntry]) -> WriteEntry | None:
    """The entry whose write a file holds now, from its entries (not failed) in ledger order; None without any.

    The newest one, unless it was undone and had replaced autocue's own earlier write (its
    markers_before are the previous entry's markers_after, as after an --ersetzen run over
    a tool-written track): the undo put that earlier write's cues back, so the previous
    entry is the current one again (and so on). A Serato re-save between the two writes
    changes the bytes; the newest entry then stays current, as before.
    """
    live = list(entries)
    while live:
        entry = live.pop()
        if entry.restored is not None and live and _replaced_own_write(entry, live[-1]):
            continue
        return entry
    return None


def _replaced_own_write(entry: WriteEntry, previous: WriteEntry) -> bool:
    before = entry.markers_before
    return any(value is not None for value in before.values()) and before == previous.markers_after


def entry_for_record(entries: Iterable[WriteEntry], record_path: str | os.PathLike) -> WriteEntry | None:
    """The newest entry whose backup record is record_path, in whatever spelling it is given.

    Records are matched by file name (tagwrite names each one "<UTC time to the
    microsecond>_<hash of the track path>.json", so a name is unique), so a junction, an 8.3
    name or the \\\\?\\ prefix in record_path does not matter. Several entries with that name
    (copies of a record): the one whose record path is the same file, else the newest.
    """
    name = _record_name(record_path)
    same_name = [entry for entry in entries if entry.backup_record and _record_name(entry.backup_record) == name]
    if len(same_name) <= 1:
        return same_name[0] if same_name else None
    key = _norm(record_path)
    for entry in reversed(same_name):
        if _norm(entry.backup_record) == key:
            return entry
    for entry in reversed(same_name):
        try:
            if os.path.samefile(paths.plain_path(entry.backup_record), paths.plain_path(record_path)):
                return entry
        except OSError:
            continue
    return same_name[-1]


def _record_name(record_path: str | os.PathLike) -> str:
    return os.path.normcase(os.path.basename(paths.plain_path(record_path)))


def resolve_from_file(entry: WriteEntry) -> str | None:
    """ENTRY_WRITTEN / ENTRY_FAILED for an entry without a definite outcome, from its file now (reads only).

    Written: both marker digests equal markers_after, or the file's Markers2 cue entries
    are exactly the planned cues (Serato may re-encode the frames). Failed: both marker
    digests equal markers_before and the file was never replaced (_never_replaced: its
    size and modification time are still those the backup record noted before the write).
    A file that holds markers_before but was replaced since (written, then the user cleared
    the cues and Serato saved the old frames again) stays undecided. None otherwise, and
    when the file cannot be read.
    """
    try:
        geobs = read_geobs(entry.path)
    except (OSError, MutagenError, ValueError):
        return None
    current = marker_digests(geobs)
    if current == entry.markers_after:
        return ENTRY_WRITTEN
    if current == entry.markers_before:
        return ENTRY_FAILED if _never_replaced(entry) else None
    try:
        cues = parse_markers2(geobs[MARKERS2]) if MARKERS2 in geobs else []
    except ValueError:
        return None
    found = sorted((c.index, c.position_ms, bytes(c.color).hex(), c.name) for c in cues if isinstance(c, CueEntry))
    planned = sorted((c.slot, c.pos_ms, c.color, c.name) for c in entry.cues)
    return ENTRY_WRITTEN if planned and found == planned else None


def _never_replaced(entry: WriteEntry) -> bool:
    """True unless the backup record shows that the file changed since it was planned.

    tagwrite's replace gives the file a new modification time, so a file whose size and
    mtime equal the record's size_before / mtime_ns_before was never replaced. Without a
    readable record (none written yet, or deleted again because the write did not happen)
    or without those fields the file counts as never replaced, as before.
    """
    record = entry.backup_record
    if not record:
        return True
    try:
        data = json.loads(Path(paths.plain_path(record)).read_text(encoding="utf-8"))
        before = (int(data["size_before"]), int(data["mtime_ns_before"]))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return True
    try:
        stat = os.stat(paths.plain_path(entry.path))
    except OSError:
        return True
    return (stat.st_size, stat.st_mtime_ns) == before


# --------------------------------------------------------------------------- moves


@dataclass
class MoveReport:
    """Result of Ledger.follow_moves.

    moved: (old path, new path) per entry that follows its file; targets: planned id -> new
    path (also when nothing was appended); ambiguous: old paths that are gone and match
    more than one file (or compete with another gone file for the same one, or whose only
    match the accept check refused); candidates: planned id -> matching files of the
    ambiguous entries; events: the appended moved events.
    """

    moved: list[tuple[str, str]] = field(default_factory=list)
    targets: dict[str, str] = field(default_factory=dict)
    ambiguous: list[str] = field(default_factory=list)
    candidates: dict[str, tuple[str, ...]] = field(default_factory=dict)
    events: list[Event] = field(default_factory=list)


def plan_moves(
    entries: Iterable[WriteEntry],
    library_digests: Mapping[str | Path, AudioDigest],
    *,
    library_root: Path | None = None,
    present: Callable[[WriteEntry], bool] | None = None,
    accept: Callable[[WriteEntry, str], bool] | None = None,
) -> tuple[dict[str, str], dict[str, tuple[str, ...]]]:
    """Which entries follow their file to a new path (pure apart from present and accept; nothing is appended).

    library_digests: tolerant digest per library file (files outside library_root are
    ignored). present(entry): whether the entry's file is still at its path; default: the
    path exists (a caller may also answer False when the path now holds other audio).
    accept(entry, candidate): an extra check of a unique candidate (e.g. that it still
    holds the tool's cues); a refused candidate counts as ambiguous. Returns (planned id ->
    new path, planned id -> candidates of the ambiguous ones). Rules: see IDENTITY AND MOVES
    in the module docstring; failed entries take no part.
    """
    if present is None:
        present = _path_exists
    root = _root(library_root)
    live = [entry for entry in entries if entry.status != ENTRY_FAILED]
    claimed = {_norm(entry.path) for entry in live}
    by_digest: dict[AudioDigest, list[str]] = {}
    for path, digest in library_digests.items():
        if _inside(os.fspath(path), root):
            by_digest.setdefault(tuple(digest), []).append(os.fspath(path))
    proposed: dict[str, str] = {}
    ambiguous: dict[str, tuple[str, ...]] = {}
    for entry in live:
        digest = entry.audio_tolerant
        if digest is None or not entry.can_claim_library(root) or present(entry):
            continue
        candidates = by_digest.get(digest, [])
        if len(candidates) == 1 and _norm(candidates[0]) not in claimed:
            if accept is None or accept(entry, candidates[0]):
                proposed[entry.id] = candidates[0]
            else:
                ambiguous[entry.id] = (candidates[0],)
        elif len(candidates) > 1:
            ambiguous[entry.id] = tuple(candidates)
    sources: dict[str, set[str]] = {}
    for entry in live:
        if entry.id in proposed:
            sources.setdefault(_norm(proposed[entry.id]), set()).add(_norm(entry.path))
    for entry in live:
        if entry.id in proposed and len(sources[_norm(proposed[entry.id])]) > 1:
            ambiguous[entry.id] = (proposed.pop(entry.id),)
    return proposed, ambiguous


def _path_exists(entry: WriteEntry) -> bool:
    return os.path.exists(entry.path)


# --------------------------------------------------------------------------- the ledger


@dataclass
class _Chunk:
    """What _parse_chunk found in the bytes after the parsed offset."""

    settled: list[tuple[int, Event]]  # (line number, event) of complete lines
    consumed: int  # bytes up to the end of the last settled line
    lines: int  # lines settled
    tail: list[tuple[int, Event]]  # a valid last line without newline (it is re-read next time)
    torn: bytes | None  # invalid bytes at the end, not acknowledged by a note


class _NewerVersion(Exception):
    def __init__(self, version: int) -> None:
        super().__init__(version)
        self.version = version


class Ledger:
    """The ledger file (see the module docstring); reading needs no lock, appending the write lock.

    path None: state.ledger_path(), mirrored to state.mirror_path() unless mirror is given.
    An explicit path is mirrored only to an explicit mirror (never into the machine mirror).
    """

    def __init__(self, path: Path | None = None, *, mirror: Path | None = None) -> None:
        if path is None:
            self.path = state.ledger_path()
            self.mirror = Path(mirror) if mirror is not None else state.mirror_path()
        else:
            self.path = Path(path)
            self.mirror = Path(mirror) if mirror is not None else None
        # the state folder's own ledger is never started anew over a mirror that still holds events
        self._guard_lost = path is None and self.mirror is not None
        self.appended = 0  # events this object appended
        self.mirror_error: str | None = None
        self._resets = 0
        self._reset()

    # ----------------------------------------------------------------- reading

    def events(self) -> list[Event]:
        """Every valid event in file order (a torn end is skipped, see torn_last_line)."""
        self._refresh()
        return [*self._settled, *(event for _, event in self._tail)]

    @property
    def torn_last_line(self) -> bool:
        """True when the file ends with invalid bytes that were skipped (re-reads the file)."""
        self._refresh()
        return self._torn is not None

    def entries(self, *, resolve: bool = True) -> dict[str, WriteEntry]:
        """planned id -> WriteEntry in ledger order; resolve: decide entries without outcome from their files."""
        return {key: self._copy(entry, resolve) for key, entry in self._built()["entries"].items()}

    def entry_for_path(self, path: str | Path, *, exclude: Collection[str] = ()) -> WriteEntry | None:
        """The current entry (current_entry) among those, not failed, whose current path is path.

        Resolved; case-insensitive on Windows. Usually the newest one. exclude: planned ids
        left out (entries a pass followed to another path without recording the move: the
        answer is then the one the recorded move would give).
        """
        candidates = self._built()["by_path"].get(_norm(Path(path).resolve()), [])
        live = [entry for entry in (self._copy(entry, True) for entry in candidates)
                if entry.status != ENTRY_FAILED and entry.id not in exclude]
        return current_entry(live)

    def entries_by_tolerant(
        self, d: AudioDigest, *, include_foreign: bool = False, library_root: Path | None = None
    ) -> list[WriteEntry]:
        """Entries, not failed, with this tolerant digest, in ledger order.

        By default only entries that may claim library files (not demo, path inside the
        library); include_foreign=True adds demo copies and files outside the library.
        """
        root = _root(library_root)
        found = []
        for entry in self._built()["by_tolerant"].get(tuple(d), []):
            entry = self._copy(entry, True)
            if entry.status != ENTRY_FAILED and (include_foreign or entry.can_claim_library(root)):
                found.append(entry)
        return found

    def no_proposal_for(self, d: AudioDigest, model_version: str, *, library_root: Path | None = None) -> bool:
        """True when model_version proposed no cues for audio with tolerant digest d.

        Only no_proposal events of library files count (not demo, path inside the library).
        """
        root = _root(library_root)
        for event in self._built()["no_proposal"]:
            track, model = event.data.get("track") or {}, event.data.get("model") or {}
            if (
                event.origin != ORIGIN_DEMO
                and _digest_or_none(track.get("audio_tolerant")) == tuple(d)
                and model.get("version") == model_version
                and _inside(str(track.get("path") or ""), root)
            ):
                return True
        return False

    # ----------------------------------------------------------------- appending

    def append(self, event: str, *, origin: str, run: str | None = None, ref: str | None = None, **data: Any) -> Event:
        """Append one event under the write lock (fsynced) and return it as a reader will read it.

        Raises MachineNotAllowed on a computer outside the machine gate, LedgerError without
        the write lock, for a ref that does not fit the event, or when the file cannot be
        written, LedgerCorrupt when the ledger is corrupt, ValueError/TypeError for bad data.
        Every append checks the whole file, not only what was added since this object last
        read it: a damage anywhere is found before anything is appended to it.
        """
        self._require_appendable()
        _check_event_args(event, origin, run, ref, data)
        data = _jsonable(data)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a+b") as fh:
                self._verify_prefix(fh)
                self._refresh_from(fh)
                self._check_not_lost()
                self._check_ref(event, ref)
                new_events, prefix = self._repair_events(origin)
                new = self._new_event(event, self._last_seq() + len(new_events) + 1, origin, run, ref, data)
                new_events.append(new)
                fh.seek(0, os.SEEK_END)
                fh.write(prefix + b"".join(_encode(item) for item in new_events))
                fh.flush()
                os.fsync(fh.fileno())
        except OSError as exc:
            raise LedgerError(f"Ledger nicht beschreibbar: {self.path} ({exc.strerror or exc})") from exc
        self.appended += 1
        return new

    def follow_moves(
        self,
        library_digests: Mapping[str | Path, AudioDigest],
        *,
        origin: str,
        run: str | None = None,
        library_root: Path | None = None,
        append: bool = True,
        present: Callable[[WriteEntry], bool] | None = None,
        accept: Callable[[WriteEntry, str], bool] | None = None,
    ) -> MoveReport:
        """Follow moved files (plan_moves, also present and accept) and, with append, record each move as "moved"."""
        root = _root(library_root)
        entries = self.entries()
        targets, ambiguous = plan_moves(entries.values(), library_digests, library_root=root, present=present,
                                        accept=accept)
        report = MoveReport(
            moved=[(entries[key].path, target) for key, target in targets.items()],
            targets=dict(targets),
            ambiguous=sorted({entries[key].path for key in ambiguous}),
            candidates=dict(ambiguous),
        )
        if append:
            for key, target in targets.items():
                entry = entries[key]
                fields = track_data(target, strict=None, tolerant=entry.audio_tolerant, library_root=root)
                report.events.append(self.append(
                    MOVED, origin=origin, run=run, ref=key, from_path=entry.path, to_path=target,
                    rel_path=fields["rel_path"], track_id=fields["track_id"],
                    audio_tolerant=fields["audio_tolerant"],
                ))
        return report

    def check_appendable(self) -> None:
        """Raise now what append() would raise for any event: machine gate, write lock, a damaged ledger.

        For writers that change a file first and append afterwards (tagwrite.restore_tolerant
        via LedgerJournal.check_ready): they refuse before the file is touched.
        """
        self._require_appendable()
        try:
            with self.path.open("rb") as fh:
                self._verify_prefix(fh)
                self._refresh_from(fh)
        except FileNotFoundError:
            self._reset()
        except OSError as exc:
            raise LedgerError(f"Ledger nicht lesbar: {self.path} ({exc.strerror or exc})") from exc
        self._check_not_lost()

    def check_not_lost(self) -> None:
        """Raise LedgerError for a lost ledger (see LOST LEDGER) or one that cannot be read; reads only.

        For readers that must not take an empty ledger for "autocue never wrote anything here"
        (the choice of training examples, autocue.trainset). Needs neither the machine gate
        nor the write lock; LedgerCorrupt for a damaged file, as every reader gets it.
        """
        self._refresh()
        self._check_not_lost()

    def mirror_now(self) -> None:
        """Copy the ledger byte for byte to the mirror (temporary file + os.replace); a failure only warns.

        Refused (a warning, mirror_error set) when the ledger does not parse as a whole, or
        when the mirror holds another ledger (its first event is not this ledger's first
        event): the mirror is the copy that survives a lost or damaged ledger, so a new,
        foreign or damaged ledger never replaces it.
        """
        if self.mirror is None:
            return
        try:
            data = self.path.read_bytes()
        except FileNotFoundError:
            return
        except OSError as exc:
            self._mirror_failed(f"Ledger nicht lesbar: {self.path} ({exc.strerror or exc})")
            return
        try:
            first = _first_event_id(_validate(data, self.path))
        except LedgerError as exc:
            self._mirror_failed(f"Ledger beschädigt, Spiegel bleibt unverändert ({exc})")
            return
        if first is None:
            return  # nothing to mirror yet
        try:
            mirrored = _first_line_id(self.mirror)
        except OSError as exc:
            self._mirror_failed(f"{self.mirror} nicht lesbar ({exc.strerror or exc})")
            return
        if mirrored is not None and mirrored != first:
            self._mirror_failed(
                f"{self.mirror} gehört zu einem anderen Ledger und bleibt, wie er ist "
                "(war das Ledger verloren? Spiegel erst sichern oder umbenennen)"
            )
            return
        try:
            _replace_bytes(self.mirror, data)
        except OSError as exc:
            self._mirror_failed(f"{self.mirror} ({exc.strerror or exc})")
            return
        self.mirror_error = None

    def _mirror_failed(self, problem: str) -> None:
        self.mirror_error = f"Ledger-Spiegel nicht geschrieben: {problem}"
        try:
            print(f"Warnung: {self.mirror_error}", file=sys.stderr)
        except OSError:
            pass

    # ----------------------------------------------------------------- internals

    def _reset(self) -> None:
        self._resets += 1
        self._settled: list[Event] = []
        self._offset = 0
        self._lines = 0
        self._check = b""
        self._tail: list[tuple[int, Event]] = []
        self._torn: bytes | None = None
        self._ends_with_newline = True
        self._ids: set[str] = set()
        self._planned_ids: set[str] = set()
        self._outcome_refs: set[str] = set()
        self._cache: tuple[tuple, dict] | None = None
        self._prefix = hashlib.sha256()  # of the bytes [0, _offset) parsed so far (checked on append)

    def _require_appendable(self) -> None:
        state.require_machine()
        if not locks.write_lock_held():
            raise LedgerError("Ledger-Einträge nur unter der Schreibsperre (autocue.locks.write_lock)")

    def _check_not_lost(self) -> None:
        """LedgerError when the state folder's ledger holds no event but its mirror does (see LOST LEDGER).

        Called after the file was read (the events parsed so far are the whole file).
        """
        if not self._guard_lost or self._settled or self._tail:
            return
        try:
            mirrored = _first_line_id(self.mirror)
        except OSError as exc:
            raise LedgerError(
                f"Ledger fehlt oder ist leer, und sein Spiegel {self.mirror} ist nicht lesbar "
                f"({exc.strerror or exc}) – nichts eingetragen"
            ) from exc
        if mirrored is not None:
            raise LedgerError(
                f"Ledger fehlt oder ist leer, sein Spiegel {self.mirror} aber nicht – erst "
                "„autocue.cmd ledger-import --aus-spiegel“ ausführen (holt das Ledger zurück); nichts eingetragen"
            )

    def _verify_prefix(self, fh: BinaryIO) -> None:
        """Start over when the bytes parsed before are no longer the file's first bytes.

        The next _refresh_from then reads the whole file again, so a damage in the middle
        raises LedgerCorrupt instead of being appended to.
        """
        if not self._offset:
            return
        fh.seek(0)
        digest, remaining = hashlib.sha256(), self._offset
        while remaining > 0:
            block = fh.read(min(1 << 20, remaining))
            if not block:
                break
            digest.update(block)
            remaining -= len(block)
        if remaining or digest.digest() != self._prefix.digest():
            self._reset()

    def _refresh(self) -> None:
        try:
            with self.path.open("rb") as fh:
                self._refresh_from(fh)
        except FileNotFoundError:
            if self._offset or self._tail or self._torn is not None:
                self._reset()
        except OSError as exc:
            raise LedgerError(f"Ledger nicht lesbar: {self.path} ({exc.strerror or exc})") from exc

    def _refresh_from(self, fh: BinaryIO) -> None:
        """Parse what was appended since the last refresh (everything again when the file was replaced)."""
        size = os.fstat(fh.fileno()).st_size
        if size < self._offset or not self._check_matches(fh):
            self._reset()
        fh.seek(self._offset)
        chunk = fh.read(size - self._offset)
        parsed = _parse_chunk(chunk, self._lines + 1, self.path)
        _check_order((*parsed.settled, *parsed.tail), self._settled[-1].seq if self._settled else 0, self._ids,
                     self.path)
        for _, event in parsed.settled:
            self._settled.append(event)
            self._ids.add(event.id)
            if event.event == PLANNED:
                self._planned_ids.add(event.id)
            elif event.event in OUTCOMES and event.ref:
                self._outcome_refs.add(event.ref)
        self._check = (self._check + chunk[: parsed.consumed])[-_CHECK_BYTES:]
        self._prefix.update(chunk[: parsed.consumed])
        self._offset += parsed.consumed
        self._lines += parsed.lines
        self._tail = parsed.tail
        self._torn = parsed.torn
        self._ends_with_newline = chunk.endswith(b"\n") if chunk else True

    def _check_matches(self, fh: BinaryIO) -> bool:
        if not self._check:
            return True
        fh.seek(self._offset - len(self._check))
        return fh.read(len(self._check)) == self._check

    def _last_seq(self) -> int:
        if self._tail:
            return self._tail[-1][1].seq
        return self._settled[-1].seq if self._settled else 0

    def _check_ref(self, event: str, ref: str | None) -> None:
        """LedgerError unless ref fits event: outcomes, observations and moves need an open planned event."""
        tail = [item for _, item in self._tail]
        if event in _NEEDS_PLANNED_REF and not (
            ref in self._planned_ids or any(item.id == ref and item.event == PLANNED for item in tail)
        ):
            raise LedgerError(f"Ledger: {event} braucht ref auf einen geplanten Schreibvorgang (ref={ref!r})")
        if event in OUTCOMES:
            if ref in self._outcome_refs or any(item.ref == ref and item.event in OUTCOMES for item in tail):
                raise LedgerError(f"Ledger: Schreibvorgang {ref} hat schon ein Ergebnis")
        elif ref is not None and not (ref in self._ids or any(item.id == ref for item in tail)):
            raise LedgerError(f"Ledger: ref {ref!r} gibt es nicht")

    def _repair_events(self, origin: str) -> tuple[list[Event], bytes]:
        """The note acknowledging a torn end (if any) and the bytes that end the last line."""
        if self._torn is None:
            return [], b"" if self._ends_with_newline else b"\n"
        region = self._torn.removesuffix(b"\n")
        note = self._new_event(NOTE, self._last_seq() + 1, origin, None, None, {
            "note": TORN_NOTE, "torn_bytes": len(region), "torn_sha256": hashlib.sha256(region).hexdigest(),
        })
        return [note], b"" if self._torn.endswith(b"\n") else b"\n"

    @staticmethod
    def _new_event(event: str, seq: int, origin: str, run: str | None, ref: str | None, data: dict) -> Event:
        now = datetime.now(UTC).isoformat(timespec="microseconds")
        return Event(LEDGER_VERSION, seq, event, uuid.uuid4().hex, now, state.machine_name(), origin, run, ref, data)

    def _built(self) -> dict:
        """Entries and lookup indexes of the current ledger state (rebuilt only when it changed)."""
        events = self.events()
        key = (self._resets, self._offset, tuple(event.id for _, event in self._tail))
        if self._cache is not None and self._cache[0] == key:
            return self._cache[1]
        entries = build_entries(events)
        by_path: dict[str, list[WriteEntry]] = {}
        by_tolerant: dict[AudioDigest, list[WriteEntry]] = {}
        for entry in entries.values():
            by_path.setdefault(_norm(entry.path), []).append(entry)
            if entry.audio_tolerant is not None:
                by_tolerant.setdefault(entry.audio_tolerant, []).append(entry)
        built = {
            "entries": entries, "by_path": by_path, "by_tolerant": by_tolerant,
            "no_proposal": [event for event in events if event.event == NO_PROPOSAL],
        }
        self._cache = (key, built)
        return built

    @staticmethod
    def _copy(entry: WriteEntry, resolve: bool) -> WriteEntry:
        copy = replace(entry, moves=list(entry.moves))
        if resolve and copy.needs_resolution and not copy.restore_proves_write:
            copy.resolution = resolve_from_file(copy)
        return copy


def _parse_chunk(chunk: bytes, first_line: int, path: Path) -> _Chunk:
    """Events of chunk (which starts at a line start); see TORN LINES in the module docstring."""
    settled: list[tuple[int, Event]] = []
    tail: list[tuple[int, Event]] = []
    consumed = lines = 0
    region: tuple[int, int] | None = None  # (offset, line) of the first invalid line not acknowledged yet
    pos, line = 0, first_line
    while pos < len(chunk):
        newline = chunk.find(b"\n", pos)
        end = len(chunk) if newline < 0 else newline + 1
        try:
            event = _decode_line(chunk[pos : end if newline < 0 else newline])
        except _NewerVersion as exc:
            raise LedgerError(
                f"Ledger {path}, Zeile {line}: Eintrag einer neueren autocue-Version (v{exc.version})"
                " – autocue aktualisieren"
            ) from None
        if event is None:
            if region is None:
                region = (pos, line)
        else:
            if region is not None:
                if not _acknowledges(event, chunk[region[0] : pos]):
                    raise LedgerCorrupt(f"Ledger beschädigt: {path}, Zeile {region[1]} ist kein gültiger Eintrag")
                region = None
            if newline < 0:
                tail.append((line, event))
            else:
                settled.append((line, event))
                consumed, lines = end, line - first_line + 1
        pos, line = end, line + 1
    return _Chunk(settled, consumed, lines, tail, chunk[region[0] :] if region is not None else None)


def _check_order(items: Iterable[tuple[int, Event]], last_seq: int, known_ids: set[str], path: Path) -> None:
    """LedgerCorrupt unless seq rises line by line after last_seq and no id repeats (known_ids included)."""
    ids: set[str] = set()
    for line, event in items:
        if event.seq <= last_seq:
            raise LedgerCorrupt(f"Ledger beschädigt: {path}, Zeile {line}: laufende Nummer {event.seq} nach {last_seq}")
        if event.id in known_ids or event.id in ids:
            raise LedgerCorrupt(f"Ledger beschädigt: {path}, Zeile {line}: id {event.id} doppelt")
        last_seq = event.seq
        ids.add(event.id)


def _validate(data: bytes, path: Path) -> list[Event]:
    """The events of a whole ledger file's bytes; LedgerCorrupt / LedgerError as a reader raises them."""
    parsed = _parse_chunk(data, 1, path)
    items = [*parsed.settled, *parsed.tail]
    _check_order(items, 0, set(), path)
    return [event for _, event in items]


def _first_event_id(events: Sequence[Event]) -> str | None:
    return events[0].id if events else None


def _first_line_id(path: Path) -> str | None:
    """The id of the first line of a ledger file that is an event; None for a missing file or one without."""
    try:
        data = Path(path).read_bytes()
    except FileNotFoundError:
        return None
    for line in data.split(b"\n"):
        if (event_id := _line_id(line)) is not None:
            return event_id
    return None


def _line_id(line: bytes) -> str | None:
    """The id of a ledger line, None when the line is no event."""
    try:
        obj = json.loads(line.decode("utf-8"))
    except ValueError:
        return None
    event_id = obj.get("id") if isinstance(obj, dict) else None
    return event_id if isinstance(event_id, str) else None


def _decode_line(raw: bytes) -> Event | None:
    """The event of one line, None when it is not a valid v1 event; _NewerVersion for a later schema."""
    try:
        obj = json.loads(raw.decode("utf-8"))
    except ValueError:  # UnicodeDecodeError and JSONDecodeError are ValueErrors
        return None
    if isinstance(obj, dict) and type(obj.get("v")) is int and obj["v"] > LEDGER_VERSION:
        raise _NewerVersion(obj["v"])
    try:
        event = Event.from_dict(obj)
    except (ValueError, TypeError):
        return None
    return event if event.v == LEDGER_VERSION else None


def _acknowledges(event: Event, region: bytes) -> bool:
    """True when event is the note a writer appended for exactly these torn bytes."""
    torn = region.removesuffix(b"\n")
    return (
        event.event == NOTE
        and event.data.get("note") == TORN_NOTE
        and event.data.get("torn_bytes") == len(torn)
        and event.data.get("torn_sha256") == hashlib.sha256(torn).hexdigest()
    )


def _encode(event: Event) -> bytes:
    # a lone surrogate in a path is written as \udXXX (autocue.surrogates); every other line stays byte for byte
    text = json_text(event.to_dict(), separators=(",", ":"), allow_nan=False)
    return (text + "\n").encode("utf-8")


def _check_event_args(event: str, origin: str, run: str | None, ref: str | None, data: Mapping[str, Any]) -> None:
    if event not in EVENTS:
        raise ValueError(f"unbekanntes Ledger-Ereignis {event!r} (erlaubt: {', '.join(EVENTS)})")
    if not isinstance(origin, str) or not origin:
        raise ValueError("origin muss ein nicht leerer Text sein")
    for name, value in (("run", run), ("ref", ref)):
        if value is not None and not isinstance(value, str):
            raise ValueError(f"{name} muss ein Text oder None sein")
    reserved = sorted(set(data) & set(ENVELOPE))
    if reserved:
        raise ValueError(f"reservierte Felder in den Ereignisdaten: {', '.join(reserved)}")
    track = data.get("track")
    if event == PLANNED and not (isinstance(track, Mapping) and isinstance(track.get("path"), str | os.PathLike)
                                 and os.fspath(track["path"])):
        raise ValueError("planned braucht track.path (den Pfad der Datei)")


def _jsonable(data: Any) -> Any:
    """data as a reader will see it again (paths -> str, tuples -> lists, to_dict objects -> dicts)."""
    return json.loads(json.dumps(data, ensure_ascii=False, allow_nan=False, default=_json_default))


def _json_default(value: Any) -> Any:
    if isinstance(value, os.PathLike):
        return os.fspath(value)
    if hasattr(value, "to_dict"):
        return value.to_dict()
    raise TypeError(f"nicht als JSON speicherbar: {type(value).__name__}")


def _replace_bytes(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


# --------------------------------------------------------------------------- journal (what tagwrite calls)


@runtime_checkable
class WriteJournal(Protocol):
    """What tagwrite.apply_write / restore_tolerant report to (implemented by LedgerJournal).

    restored() also gets mode "already" (RESTORE_ALREADY) when an undo found the file
    already restored. A journal may also offer check_ready() -> None (LedgerJournal does):
    restore_tolerant calls it before it changes the file, so a journal that would refuse
    the restored() call afterwards (machine gate, write lock, damaged ledger) refuses first.
    """

    def planned(self, plan: "WritePlan", record_path: Path) -> str: ...

    def written(self, planned_id: str, path: Path) -> None: ...

    def failed(self, planned_id: str, error: BaseException, *, file_unchanged: bool) -> None: ...

    def restored(self, record_path: Path, mode: str, kept: Sequence[str]) -> None: ...


@dataclass(frozen=True)
class _Binding:
    cues_meta: tuple[dict, ...]
    features_source: str | None
    genre_cluster: str | None
    decode: dict | None = None


class LedgerJournal(WriteJournal):
    """A WriteJournal appending to a Ledger; every call needs the write lock (see Ledger.append).

    bind() hands over what the proposal knows about a file (bar, score and class per cue,
    features source, genre cluster) before apply_write; the planned event takes it.
    Without a binding the bars are computed from the planned grid and the scores stay None.
    """

    def __init__(
        self, ledger: Ledger, *, run: str, origin: str, model: ModelRef, library_root: Path | None = None
    ) -> None:
        self.ledger = ledger
        self.run = run
        self.origin = origin
        self.model = model
        self.library_root = library_root
        self._bound: dict[str, _Binding] = {}

    def bind(
        self,
        path: Path,
        *,
        cues_meta: Sequence[dict],
        features_source: str | None,
        genre_cluster: str | None,
        decode: Any = None,
    ) -> None:
        """cues_meta: per cue a dict with bar, score and optionally cls; matched by pos_ms, else by time order.

        decode: the decoder parameters this proposal was really decoded with
        (predict.Proposal.decode_params, a DecodeParams or a mapping); the planned event
        records them as model.decode instead of the journal model's, so the ledger can never
        name another end rule than the one the cues came from.
        """
        self._bound[_norm(Path(path).resolve())] = _Binding(
            tuple(dict(m) for m in cues_meta), features_source, genre_cluster, _decode_dict(decode)
        )

    def check_ready(self) -> None:
        """Raise what an append would raise (machine gate, write lock, damaged ledger) before a file changes."""
        self.ledger.check_appendable()

    def planned(self, plan: "WritePlan", record_path: Path) -> str:
        """Append the planned event (after the backup record exists, before the file is replaced); its id."""
        binding = self._bound.pop(_norm(Path(plan.path).resolve()), None) or _Binding((), None, None)
        grid = GridInfo.from_frame(plan.beatgrid)
        model = self.model if binding.decode is None else replace(self.model, decode=binding.decode)
        event = self.ledger.append(
            PLANNED,
            origin=self.origin,
            run=self.run,
            track=track_data(plan.path, strict=plan.audio, tolerant=self._tolerant(plan, Path(record_path)),
                             library_root=self.library_root),
            grid=grid.to_dict(),
            markers_before=marker_digests(plan.old_frames()),
            markers_after=marker_digests(plan.new_frames()),
            cues=[cue.to_dict() for cue in ledger_cues(plan.cues, binding.cues_meta, grid.grid())],
            model=model.to_dict(),
            proposal={"features_source": binding.features_source, "genre_cluster": binding.genre_cluster},
            backup_record=str(record_path),
        )
        return event.id

    def written(self, planned_id: str, path: Path) -> None:
        try:
            stat = os.stat(path)
            file = {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
        except OSError:
            file = None
        self.ledger.append(WRITTEN, origin=self.origin, run=self.run, ref=planned_id, file=file, verified="read_back")

    def failed(self, planned_id: str, error: BaseException, *, file_unchanged: bool) -> None:
        self.ledger.append(
            WRITE_FAILED, origin=self.origin, run=self.run, ref=planned_id,
            error=f"{type(error).__name__}: {error}", file_unchanged=bool(file_unchanged),
        )

    def restored(self, record_path: Path, mode: str, kept: Sequence[str]) -> None:
        """Append a restored event for the backup record; ref is its planned event when the ledger has one.

        A successful undo of an entry without outcome (the writer died after replacing the
        file) first gets its "written" outcome (verified "restore", resolved_from_file true):
        the undo found the tool's cues in the file, and without it the entry would read as
        failed as soon as the file holds the old cues again. Mode RESTORE_ALREADY (the file
        was already restored, e.g. an undo whose event was lost) is recorded only for an
        entry that was written and has no restored event yet; otherwise nothing is appended.
        """
        entry = entry_for_record(self.ledger.entries(resolve=False).values(), record_path)
        if mode == RESTORE_ALREADY:
            if entry is None or entry.restored is not None or entry.outcome is None or entry.outcome.event != WRITTEN:
                return
        elif mode in RESTORE_PROOF_MODES and entry is not None and entry.outcome is None:
            self.ledger.append(WRITTEN, origin=self.origin, run=entry.planned.run, ref=entry.id, file=None,
                               verified="restore", resolved_from_file=True)
        track_path = entry.path if entry is not None else _record_path_field(Path(record_path))
        self.ledger.append(
            RESTORED, origin=self.origin, run=self.run, ref=entry.id if entry is not None else None,
            backup_record=str(record_path), mode=mode, kept=list(kept), track={"path": track_path},
        )

    def no_proposal(
        self, path: Path, *, features_source: str | None = None, genre_cluster: str | None = None
    ) -> Event:
        """Record that the model proposed no cues for this file (see Ledger.no_proposal_for)."""
        digests = file_digests(Path(path))
        return self.ledger.append(
            NO_PROPOSAL, origin=self.origin, run=self.run,
            track=track_data(digests.path, strict=digests.strict, tolerant=digests.tolerant,
                             library_root=self.library_root),
            model=self.model.to_dict(),
            proposal={"features_source": features_source, "genre_cluster": genre_cluster},
        )

    @staticmethod
    def _tolerant(plan: "WritePlan", record_path: Path) -> AudioDigest:
        """The tolerant digest of the planned file: from a /3 backup record, else computed from the file."""
        try:
            return digest_from_dict(json.loads(record_path.read_text(encoding="utf-8"))["audio_tolerant"])
        except (OSError, ValueError, KeyError, TypeError):
            pass
        digests = file_digests(Path(plan.path))
        if digests.strict != tuple(plan.audio):
            from autocue.tagwrite import StalePlanError  # tagwrite is loaded already: it calls this

            raise StalePlanError("Audiodaten weichen von der Planung ab – andere Datei unter diesem Pfad?")
        return digests.tolerant


def _decode_dict(decode: Any) -> dict | None:
    """Decoder parameters as recorded in ModelRef.decode (JSON form); None stays None."""
    if decode is None:
        return None
    if is_dataclass(decode) and not isinstance(decode, type):
        return _jsonable(asdict(decode))
    if isinstance(decode, Mapping):
        return _jsonable(dict(decode))
    raise TypeError(f"Decoder-Parameter als DecodeParams oder Mapping erwartet, nicht {type(decode).__name__}")


def _record_path_field(record_path: Path) -> str | None:
    try:
        path = json.loads(record_path.read_text(encoding="utf-8")).get("path")
    except (OSError, ValueError, AttributeError):
        return None
    return str(path) if path else None


# --------------------------------------------------------------------------- helpers for writers


def ledger_cues(
    cues: Iterable[CueEntry], cues_meta: Sequence[Mapping[str, Any]] = (), grid: Grid | None = None
) -> list[LedgerCue]:
    """LedgerCues of planned CUE entries with bar/score/cls from cues_meta (matched by pos_ms, else by order).

    A cue without meta gets the nearest bar of grid (None without a grid), no score and the
    class of its name.
    """
    cues = sorted(cues, key=lambda cue: cue.position_ms)
    by_pos = {round(float(meta["pos_ms"])): meta for meta in cues_meta if meta.get("pos_ms") is not None}
    by_order = list(cues_meta) if not by_pos and len(cues_meta) == len(cues) else []
    result = []
    for i, cue in enumerate(cues):
        meta = by_pos.get(cue.position_ms) or (by_order[i] if by_order else {})
        bar = meta.get("bar")
        if bar is None and grid is not None:
            bar = int(grid.nearest_bar(cue.position_ms / 1000.0)[0])
        score = meta.get("score")
        result.append(LedgerCue(
            slot=cue.index, pos_ms=cue.position_ms, name=cue.name, color=bytes(cue.color).hex(),
            cls=str(meta.get("cls") or cue_class(cue.name)), bar=None if bar is None else int(bar),
            score=None if score is None else float(score),
        ))
    return sorted(result, key=lambda cue: cue.slot)


def track_data(
    path: str | Path, *, strict: AudioDigest | None, tolerant: AudioDigest | None, library_root: Path | None = None
) -> dict:
    """The "track" field of an event: path, rel_path, track_id, genre_folder, audio, audio_tolerant.

    rel_path and track_id (library.track_id) only for a file inside the library; outside
    it the folder holding the file is the genre folder, as in predict.scan_file. A file
    inside the library is recorded under the library's own spelling (resolved root plus
    rel_path), whatever spelling path uses (paths.relative_inside: \\\\?\\ prefix, admin
    share, junction, ...), so lookups by its normal path find it.
    """
    path = Path(paths.plain_path(path))
    root = _root(library_root)
    relative = paths.relative_inside(path, root)
    rel_path = tid = None
    if relative is None or relative == PurePath("."):  # outside the library
        genre_folder = path.parent.name
    else:
        rel_path = relative.as_posix()
        path = Path(paths.plain_path(root.resolve())) / relative  # root is not None: relative_inside found it
        tid = track_id(rel_path)
        parts = rel_path.split("/")
        genre_folder = parts[0] if len(parts) > 1 else ""
    return {
        "path": str(path), "rel_path": rel_path, "track_id": tid, "genre_folder": genre_folder,
        "audio": None if strict is None else digest_dict(strict),
        "audio_tolerant": None if tolerant is None else digest_dict(tolerant),
    }


def marker_digests(frames: Mapping[str, bytes | None]) -> dict[str, str | None]:
    """SHA-256 hex of both marker frames (None for a missing one), keyed as in markers_before/after."""
    return {
        desc: None if frames.get(desc) is None else hashlib.sha256(frames[desc]).hexdigest() for desc in MARKER_DESCS
    }


def model_ref(production: Any, *, end_rule: str | None = None) -> ModelRef:
    """The ModelRef of a loaded production model (predict.Production or anything shaped like it).

    version: production.version when present, else "werk-" + the date of meta.created
    (the factory model of 2026-11-16 is "werk-20261116"). decode: the production's
    DecodeParams with the end rule the proposals really use: end_rule, or when None
    predict.DEFAULT_END_RULE (the default of propose_file), or the params' own.
    """
    meta = getattr(production, "meta", None) or {}
    created = meta.get("created")
    version = getattr(production, "version", None)
    if not version:
        version = "werk-" + (str(created)[:10].replace("-", "") if created else "unbekannt")
    params = getattr(production, "params", None)
    decode = asdict(params) if is_dataclass(params) else dict(params) if isinstance(params, Mapping) else None
    if decode is not None:
        rule = end_rule if end_rule is not None else _proposal_end_rule()
        if rule is not None:
            decode["end_rule"] = rule
    path = getattr(production, "path", None)
    return ModelRef(str(version), None if created is None else str(created), None if path is None else str(path),
                    _jsonable(decode) if decode is not None else None)


def _proposal_end_rule() -> str | None:
    from autocue import predict  # already loaded wherever a production model exists

    return getattr(predict, "DEFAULT_END_RULE", None)


def cue_fingerprint(cues: Iterable[tuple[int, str]]) -> str:
    """SHA-256 hex of a cue multiset, e.g. (pos_ms, name) or (bar, cls) pairs; independent of order."""
    pairs = sorted((int(position), str(label)) for position, label in cues)
    return hashlib.sha256(json.dumps(pairs, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def _norm(path: str | os.PathLike) -> str:
    """The lookup key of a path: absolute, case-folded on Windows, without the \\\\?\\ prefix (no file access)."""
    return os.path.normcase(os.path.abspath(paths.plain_path(path)))


def _root(library_root: Path | None) -> Path | None:
    """library_root, else paths.LIBRARY_ROOT (read now); None: no library, nothing lies in it."""
    root = library_root if library_root is not None else paths.LIBRARY_ROOT
    return None if root is None else Path(root)


def _inside(path: str, root: Path | None) -> bool:
    """True when path lies inside root, in any spelling (paths.is_inside); never without a library."""
    return bool(path) and paths.is_inside(path, root)
