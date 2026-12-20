"""The only module of autocue that writes audio files: Serato hot cues into an MP3's ID3v2 tag.

Three separate steps:

    plan = plan_write(path, [(37_980, ""), (127_980, "last 32")])  # pure, only reads the tag
    record = apply_write(plan, backup_dir, journal=journal)         # back up, write, verify
    restore(record)                                                 # put the old frames back
    restore_tolerant(record, journal=journal)                       # same, or only the cues after a Serato re-save

apply_write reports to a WriteJournal (autocue.ledger.LedgerJournal): planned after the
backup record exists and before the file is replaced, then written or failed. A file in
the library or the music folder (paths.LIBRARY_ROOT, the folder holding the default
library; any spelling of the path) is written only with a journal, on an allowed machine
(state.require_machine) and under this process's write lock; restore_tolerant of such a
file needs the machine gate and the write lock too, restore() (the undo of today's
"zurueck") the machine gate. before_replace is called right before the replace (the CLI
checks for Serato there), by apply_write and restore_tolerant.
Backup records have format /3 (/2 plus the tolerant audio digest, the planned BeatGrid and
the run id); /2 records are still read.

restore_tolerant undoes a write like restore() while the marker frames are byte for byte the
written ones. After Serato re-saved the file (re-encoded Markers2, rewritten ID3v1, a new
loop or track colour) it puts back only the cue entries, keeps everything else and names
what it kept; it refuses whenever the cues are no longer exactly the tool's (the user's
edits are never overwritten) or the audio changed.

plan_write assigns slots 0..n-1 in time order with Serato's default slot colours and
rebuilds "Serato Markers2" and "Serato Markers_" from the frames already in the file:
only the CUE entries (Markers2) and the five hot cue slots (Markers_) change; COLOR,
LOOP, BPMLOCK, FLIP and unknown entries, the loop slots and the track colour stay as
they are. Frames that do not exist yet are built in Serato's layout. Files that already
hold cues are refused unless replace_existing=True. plan_cue_entries is the same with
explicit slots and colours. Pass expected_grid (the grid the cues were computed on, e.g.
TrackRecord.beat_grid()) so that a track Serato has re-analysed since is refused.

A plan remembers the BeatGrid, both marker frames and a digest of everything after the
ID3v2 tag; apply_write refuses it (StalePlanError) when any of them changed, so cues are
never written against another grid or into another song. Other tags may change meanwhile.

The ID3v2 tag is edited at byte level: every other frame keeps its bytes and its place,
the tag header (and with it the ID3 version) is kept, and everything after the tag (MPEG
stream, APE tag, ID3v1) is copied unchanged. mutagen only cross-checks what is read and
never saves, so no ID3v2.4-only frame (TDRC, TDOR, ...) can get into an ID3v2.3 tag here;
frames a file already holds stay exactly as they are. New GEOB frames are sized for the
tag's version. Unusual tag layouts (unsynchronisation, extended header, footer, malformed
frames) are refused instead of rewritten.
"""

import base64
import ctypes
import errno
import hashlib
import io
import json
import operator
import os
import re
import shutil
import sys
import tempfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO

from mutagen import MutagenError
from mutagen.id3 import ID3
from mutagen.mp3 import MP3

from autocue import paths
from autocue.audio_identity import digest_dict, digest_from_dict, tolerant_digest_bytes
from autocue.grid import Grid
from autocue.locks import write_lock_held
from autocue.state import require_machine
from autocue.surrogates import json_text, utf8_bytes
from autocue.serato_tags import (
    BEATGRID,
    DEFAULT_CUE_COLORS,
    MARKERS2,
    MARKERS_V1,
    V1_CUE_SLOTS,
    V1_LOOP_SLOTS,
    CueEntry,
    Markers2Entry,
    MarkersV1,
    RawEntry,
    SeratoTagError,
    V1Entry,
    geobs_from_tags,
    markers2_layout,
    parse_beatgrid,
    parse_markers2,
    parse_markers_v1,
    serialize_markers2,
    serialize_markers_v1,
)

if TYPE_CHECKING:
    from autocue.ledger import WriteJournal

MARKER_FRAMES = (MARKERS_V1, MARKERS2)  # the frames written here, in Serato's frame order
MAX_CUES = 8

type FrameMap = dict[str, bytes | None]
type FileState = tuple[int, int]  # (size, mtime_ns)
type AudioDigest = tuple[int, str]  # size and SHA-256 of everything after the ID3v2 tag

_HEADER_SIZE = 10
_FRAME_ID = re.compile(rb"[A-Z0-9]{4}")
_SYNCSAFE_LIMIT = 1 << 28
_GROW_PADDING = 4096
# Text encoding Latin-1, MIME type, empty file name - as Serato writes its GEOB frames.
_GEOB_PREFIX = b"\x00application/octet-stream\x00\x00"
_TMP_SUFFIX = ".autocue-tmp"
_RECORD_FORMAT = "autocue-tagwrite-backup/3"
_RECORD_FORMATS_READ = ("autocue-tagwrite-backup/2", "autocue-tagwrite-backup/3")

RESTORE_STRICT = "strict"  # RestoreResult.mode: the written frames went back byte for byte
RESTORE_CUE_LEVEL = "cue_level"  # only the cue entries went back (Serato re-saved the file)
RESTORE_ALREADY = "already"  # journal.restored mode when an undo found the file already restored
# RestoreResult.kept: differences to the file before the write that a cue-level restore keeps
KEPT_TRACK_COLOR = "Trackfarbe"
KEPT_LOOPS = "Loops"
KEPT_BPMLOCK = "BPM-Lock"
KEPT_FLIPS = "Flips"
KEPT_ENTRIES = "Markers2-Einträge"  # other or reordered Markers2 entries
KEPT_LAYOUT = "Markers2-Layout"  # the Markers2 encoding Serato chose
KEPT_ID3V1 = "ID3v1"  # the bytes after the audio (ID3v1, APE) differ from before the write
_KEPT_ORDER = (KEPT_TRACK_COLOR, KEPT_LOOPS, KEPT_BPMLOCK, KEPT_FLIPS, KEPT_ENTRIES, KEPT_LAYOUT, KEPT_ID3V1)
_KEPT_BY_TYPE = {"COLOR": KEPT_TRACK_COLOR, "LOOP": KEPT_LOOPS, "BPMLOCK": KEPT_BPMLOCK, "FLIP": KEPT_FLIPS}

_DEFAULT_COLOR = RawEntry("COLOR", b"\x00\xff\xff\xff")
_DEFAULT_BPMLOCK = RawEntry("BPMLOCK", b"\x00")
_TYPES_AFTER_CUES = frozenset({"LOOP", "FLIP", "BPMLOCK"})
_V1_CUE = 1
_V1_LOOP = 3
_EMPTY_CUE_SLOT = V1Entry(None, None, (0, 0, 0), 0)
_EMPTY_LOOP_SLOT = V1Entry(None, None, (0, 0, 0), _V1_LOOP)
# Markers_ fields hold 28 bits, but serato_tools (Holzhaus' format notes) decode positions
# with 24, so longer positions would read differently in v1 and v2 there.
_POSITION_LIMIT_MS = 1 << 24
_FILETIME_UNIX_EPOCH = 116_444_736_000_000_000  # 1970-01-01 in 100 ns steps since 1601-01-01


class TagWriteError(Exception):
    """A write or restore was refused or failed; the file is unchanged unless stated otherwise."""


class ExistingCuesError(TagWriteError):
    """The file already holds hot cues and replace_existing was not set."""


class StalePlanError(TagWriteError):
    """The file is not the one the cues were computed or planned for (grid, markers or audio
    changed), or it changed while writing; nothing was written."""


class VerificationError(TagWriteError):
    """The written file did not read back as planned; its original content was put back."""


class RollbackError(TagWriteError):
    """The written file did not verify and its original content could not be put back."""


class RestoreConflictError(TagWriteError):
    """The marker frames changed after the write being undone; nothing was restored."""


class AlreadyRestoredError(RestoreConflictError):
    """The marker frames already are the ones from before the write (it was undone before); nothing to do."""


class SeratoStartedError(TagWriteError):
    """Serato was started during a write run (raised by a before_replace check); the file is unchanged."""


@dataclass(frozen=True)
class RestoreResult:
    """What restore_tolerant did.

    identical: the file is byte-identical to its state before the write again (its
        modification time was set back as well).
    mode: RESTORE_STRICT (the written marker frames went back byte for byte, as restore())
        or RESTORE_CUE_LEVEL (only the cue entries went back).
    kept: the differences to the file before the write that were kept (KEPT_* names, e.g.
        "Trackfarbe", "Loops", "ID3v1", "Markers2-Layout"); always empty in strict mode.
    """

    identical: bool
    mode: str
    kept: tuple[str, ...] = ()


@dataclass(frozen=True)
class WritePlan:
    """What apply_write writes: the target file, the planned cues and both frames before/after.

    beatgrid and audio describe the file as planned (apply_write refuses when they differ).
    old_markers2 / old_markers_v1 are None when the file does not have that frame yet.
    """

    path: Path
    cues: tuple[CueEntry, ...]
    beatgrid: bytes
    audio: AudioDigest
    old_markers2: bytes | None
    old_markers_v1: bytes | None
    new_markers2: bytes
    new_markers_v1: bytes

    def old_frames(self) -> FrameMap:
        return {MARKERS_V1: self.old_markers_v1, MARKERS2: self.old_markers2}

    def new_frames(self) -> FrameMap:
        return {MARKERS_V1: self.new_markers_v1, MARKERS2: self.new_markers2}


# --------------------------------------------------------------------------- planning


def assign_slots(cues: Iterable[tuple[int, str]]) -> tuple[CueEntry, ...]:
    """CUE entries for (position_ms, name) pairs in time order: slot i, default colour of slot i."""
    pairs = [(operator.index(position), name) for position, name in cues]
    positions = [position for position, _ in pairs]
    if any(later <= earlier for earlier, later in zip(positions, positions[1:])):
        raise ValueError("Cue-Positionen müssen zeitlich streng aufsteigend sein")
    if len(pairs) > MAX_CUES:
        raise ValueError(f"höchstens {MAX_CUES} Cues möglich, nicht {len(pairs)}")
    return tuple(CueEntry(slot, pos, DEFAULT_CUE_COLORS[slot], name) for slot, (pos, name) in enumerate(pairs))


def plan_write(
    path: str | Path,
    cues: Iterable[tuple[int, str]],
    *,
    replace_existing: bool = False,
    expected_grid: Grid | None = None,
) -> WritePlan:
    """Plan writing cues, given as (position_ms, name) in time order, into path (reads only)."""
    return plan_cue_entries(path, assign_slots(cues), replace_existing=replace_existing, expected_grid=expected_grid)


def plan_cue_entries(
    path: str | Path,
    cues: Iterable[CueEntry],
    *,
    replace_existing: bool = False,
    expected_grid: Grid | None = None,
) -> WritePlan:
    """Plan writing exactly these CUE entries (explicit slots and colours) into path (reads only).

    Raises TagWriteError for files Serato has not analysed (no "Serato BeatGrid") or with an
    unsupported tag layout, ExistingCuesError when cues exist and replace_existing is False,
    StalePlanError when the file's grid differs from expected_grid, and ValueError for cue
    positions at or after the end of the audio.
    """
    path = Path(path).resolve()
    cues = tuple(sorted(cues, key=lambda cue: cue.index))
    _check_cues(cues)
    region, audio = _read_tag_and_digest(path)
    geobs = _load_tag(region).geobs()
    if BEATGRID not in geobs:
        raise TagWriteError("kein Serato-BeatGrid im Tag – Track zuerst in Serato analysieren")
    old_markers2, old_markers_v1 = geobs.get(MARKERS2), geobs.get(MARKERS_V1)
    try:
        grid = parse_beatgrid(geobs[BEATGRID])
        entries = parse_markers2(old_markers2) if old_markers2 is not None else None
        v1 = parse_markers_v1(old_markers_v1) if old_markers_v1 is not None else None
    except SeratoTagError as exc:
        raise TagWriteError(f"vorhandene Serato-Daten nicht lesbar: {exc}") from exc
    if expected_grid is not None and (grid.positions_s, grid.beats_to_next, grid.bpm) != (
        tuple(expected_grid.positions_s), tuple(expected_grid.beats_to_next), expected_grid.bpm
    ):
        raise StalePlanError("Beatgrid der Datei weicht vom Beatgrid der Vorhersage ab – Track neu indizieren")
    _check_inside_audio(path, cues)
    if entries is None:
        entries = _fresh_markers2(v1)
    existing = _existing_cue_count(entries, v1)
    if existing and not replace_existing:
        raise ExistingCuesError(f"Datei hat bereits {existing} Cue(s); Ersetzen nur mit replace_existing")
    new_entries = _merge_cues(entries, cues)
    new_v1 = _merge_v1(v1, cues) if v1 is not None else _v1_from_markers2(new_entries)
    return WritePlan(
        path=path,
        cues=cues,
        beatgrid=geobs[BEATGRID],
        audio=audio,
        old_markers2=old_markers2,
        old_markers_v1=old_markers_v1,
        new_markers2=serialize_markers2(new_entries),
        new_markers_v1=serialize_markers_v1(new_v1),
    )


def _check_cues(cues: tuple[CueEntry, ...]) -> None:
    if not 1 <= len(cues) <= MAX_CUES:
        raise ValueError(f"1 bis {MAX_CUES} Cues erwartet, nicht {len(cues)}")
    slots = [cue.index for cue in cues]
    if len(set(slots)) != len(slots) or not all(0 <= slot < MAX_CUES for slot in slots):
        raise ValueError(f"Cue-Slots müssen eindeutig und zwischen 0 und {MAX_CUES - 1} sein: {slots}")
    for cue in cues:
        if not 0 <= cue.position_ms < _POSITION_LIMIT_MS:
            raise ValueError(f"Cue-Position außerhalb des gültigen Bereichs: {cue.position_ms} ms")
        if "\x00" in cue.name:
            raise ValueError(f"Cue-Name enthält ein Nullzeichen: {cue.name!r}")
        if not all(0 <= channel <= 0xFF for channel in cue.color):
            raise ValueError(f"ungültige Cue-Farbe: {cue.color}")


def _check_inside_audio(path: Path, cues: tuple[CueEntry, ...]) -> None:
    """ValueError for a cue at or after the end of the audio (mutagen's length estimate)."""
    try:
        length_ms = MP3(os.fspath(path)).info.length * 1000.0
    except MutagenError as exc:
        raise TagWriteError(f"MP3-Länge nicht lesbar: {exc}") from exc
    late = [cue.position_ms for cue in cues if cue.position_ms >= length_ms]
    if late:
        raise ValueError(f"Cue-Position hinter dem Trackende ({length_ms:.0f} ms): {late} ms")


def _fresh_markers2(v1: MarkersV1 | None) -> list[Markers2Entry]:
    """Entries of a Markers2 frame Serato would write for a track without cues."""
    if v1 is None:
        return [_DEFAULT_COLOR, _DEFAULT_BPMLOCK]
    # Serato prefers Markers2, so loops kept only in Markers_ would disappear behind a new frame.
    if any(slot.start_ms is not None for slot in v1.entries[V1_CUE_SLOTS:]):
        raise TagWriteError("Markers_ enthält Loops, aber Markers2 fehlt – Loops gingen in Serato verloren")
    return [RawEntry("COLOR", b"\x00" + bytes(v1.track_color)), _DEFAULT_BPMLOCK]


def _existing_cue_count(entries: list[Markers2Entry], v1: MarkersV1 | None) -> int:
    v2_cues = sum(isinstance(entry, CueEntry) for entry in entries)
    v1_cues = sum(slot.start_ms is not None for slot in v1.entries[:V1_CUE_SLOTS]) if v1 is not None else 0
    return max(v2_cues, v1_cues)


def _merge_cues(entries: list[Markers2Entry], cues: tuple[CueEntry, ...]) -> list[Markers2Entry]:
    """entries with their CUE entries replaced by cues, which go where Serato keeps them."""
    others = [entry for entry in entries if not isinstance(entry, CueEntry)]
    first_cue = next((i for i, entry in enumerate(entries) if isinstance(entry, CueEntry)), None)
    if first_cue is None:
        at = next((i for i, entry in enumerate(others) if entry.type in _TYPES_AFTER_CUES), len(others))
    else:
        at = first_cue  # only non-CUE entries precede it, so it indexes `others` as well
    return [*others[:at], *cues, *others[at:]]


def _v1_cue_slots(cues: Iterable[CueEntry]) -> tuple[V1Entry, ...]:
    by_slot = {cue.index: cue for cue in cues}
    return tuple(
        V1Entry(cue.position_ms, None, cue.color, _V1_CUE) if (cue := by_slot.get(slot)) else _EMPTY_CUE_SLOT
        for slot in range(V1_CUE_SLOTS)
    )


def _merge_v1(v1: MarkersV1, cues: tuple[CueEntry, ...]) -> MarkersV1:
    """v1 with its hot cue slots rewritten; loop slots and track colour are kept as stored."""
    if len(v1.entries) < V1_CUE_SLOTS:
        raise TagWriteError(f"Serato Markers_ hat nur {len(v1.entries)} Einträge")
    return MarkersV1(_v1_cue_slots(cues) + v1.entries[V1_CUE_SLOTS:], v1.track_color)


def _v1_from_markers2(entries: list[Markers2Entry]) -> MarkersV1:
    """The Markers_ frame Serato derives from Markers2 entries (cues, loops, track colour)."""
    raw = [entry for entry in entries if isinstance(entry, RawEntry)]
    loop_slots = [_EMPTY_LOOP_SLOT] * V1_LOOP_SLOTS
    for entry in raw:
        if entry.type == "LOOP":
            index, slot = _v1_loop_slot(entry.payload)
            loop_slots[index] = slot
    color = next((entry.payload for entry in raw if entry.type == "COLOR"), _DEFAULT_COLOR.payload)
    if len(color) != 4:
        raise TagWriteError(f"COLOR-Eintrag unerwartet aufgebaut: {color.hex()}")
    cues = [entry for entry in entries if isinstance(entry, CueEntry)]
    return MarkersV1(_v1_cue_slots(cues) + tuple(loop_slots), (color[1], color[2], color[3]))


def _v1_loop_slot(payload: bytes) -> tuple[int, V1Entry]:
    """Loop index and Markers_ slot of a LOOP payload: 00, index, start, end, ff*4, 00, RGB, 00, locked, name."""
    if len(payload) < 21 or payload[0] or payload[10:14] != b"\xff" * 4 or payload[1] >= V1_LOOP_SLOTS:
        raise TagWriteError(f"LOOP-Eintrag unerwartet aufgebaut: {payload.hex()}")
    start = int.from_bytes(payload[2:6], "big")
    end = int.from_bytes(payload[6:10], "big")
    color = (payload[15], payload[16], payload[17])
    return payload[1], V1Entry(start, end, color, _V1_LOOP, locked=bool(payload[19]))


# --------------------------------------------------------------------------- writing


def apply_write(
    plan: WritePlan,
    backup_dir: str | Path,
    *,
    journal: "WriteJournal | None" = None,
    before_replace: Callable[[], None] | None = None,
    run: str | None = None,
) -> Path:
    """Write plan into its file; returns the backup record that restore() takes.

    Steps: re-read the file and check that its BeatGrid, its marker frames and everything
    after the ID3v2 tag are still as planned (StalePlanError otherwise; other tags may have
    changed and are kept); write the backup record (format /3, with run) to backup_dir
    (fsynced, atomically); journal.planned(plan, record); before_replace(); write the new
    content; re-read it and verify bytes and parsed cues; journal.written(planned_id, path).
    On a mismatch the original content is put back and VerificationError raised, or
    RollbackError when even that fails (the record is kept then). Whenever the file ends up
    unchanged, the record is deleted again. Read-only or locked files raise PermissionError.

    Journal: when planned raises, the record is deleted and the error re-raised (nothing
    else is reported). When before_replace raises (SeratoStartedError or anything else),
    the replace fails (OSError, StalePlanError) or the verification fails and the original
    is back (VerificationError), the journal gets failed(file_unchanged=True); on
    RollbackError failed(file_unchanged=False). The caller always gets the original error;
    an error of journal.failed is only attached to it as a note (the ledger then decides
    the entry from the file). An error of journal.written propagates: the file is written
    and verified then and the record kept. Any other exception while replacing (e.g.
    KeyboardInterrupt) keeps the record and reports nothing, like a crash.

    A file in the library or the music folder (_in_library: paths.LIBRARY_ROOT and the real
    music folder holding paths.DEFAULT_LIBRARY_ROOT, in any spelling of the path) is
    written only with a journal, on a computer that passes the machine gate
    (MachineNotAllowed) and while this process holds the write lock (TagWriteError
    otherwise); a file in the real music folder moreover only with this computer's own
    state folder (never under pytest or with a scratch AUTOCUE_STATE_DIR, TagWriteError),
    so its write always reaches the real ledger. All of it is checked before anything is
    read or written.

    Write strategy: the new content goes to a temporary file in the same directory, is
    fsynced and then atomically replaces the original (os.replace). Compared with saving
    in place:
    + A crash, power loss or full disk leaves the old or the new file, never a torn tag.
      In-place saving rewrites the tag inside the live file and, when the tag has to
      grow, the whole audio stream behind it.
    + A program holding the file open without delete sharing (Serato with the track
      loaded, most players) makes os.replace fail before anything changed. Such a program
      could otherwise later write its own, older tag state back over ours.
    - Needs free space for a second copy and rewrites the whole file (~10 MB, well under
      a second); in place could touch only the tag when it fits the padding.
    - The file gets a new identity: NTFS alternate data streams, hard links and explicit
      (non-inherited) ACLs are not carried over. Content, name, permission bits and (on
      Windows) the creation time are; the modification time is the time of the write.
    - If the process dies between creating and renaming the temporary file, a
      "*.autocue-tmp" file is left next to the track, and the backup record of a write
      that never happened stays in backup_dir (restore() refuses it: the markers are
      still the old ones).
    """
    path = plan.path
    if _in_library(path):
        if journal is None:
            raise TagWriteError("Schreiben in die Bibliothek nur mit Ledger")
        _require_library_write(path)
    state = _file_state(path)
    _require_writable(path)
    original = path.read_bytes()
    tag = _load_tag(original)
    after_tag = original[tag.end :]
    if tag.geobs().get(BEATGRID) != plan.beatgrid:
        raise StalePlanError("Beatgrid wurde seit der Planung geändert – bitte neu berechnen und planen")
    if _audio_digest(after_tag) != plan.audio:
        raise StalePlanError("Audiodaten weichen von der Planung ab – andere Datei unter diesem Pfad?")
    if _marker_frames(tag) != plan.old_frames():
        raise StalePlanError("Serato-Marker wurden seit der Planung geändert – bitte neu planen")
    content = _render(tag, _splice(tag, plan.new_frames()), tag.size) + after_tag
    record_path = _write_record(
        Path(backup_dir), plan, state, original, tag.size, tolerant=tolerant_digest_bytes(after_tag), run=run
    )
    planned_id = ""
    if journal is not None:
        try:
            planned_id = journal.planned(plan, record_path)
        except BaseException as exc:
            _discard_record(record_path, exc)
            raise
    if before_replace is not None:
        try:
            before_replace()
        except BaseException as exc:
            _abandon(record_path, journal, planned_id, exc)
            raise
    try:
        _replace_file(path, content, state)
    except (OSError, StalePlanError) as exc:
        _abandon(record_path, journal, planned_id, exc)
        raise
    try:
        _verify_or_roll_back(path, content, original, plan.new_frames(), plan.cues)
    except VerificationError as exc:
        _abandon(record_path, journal, planned_id, exc)
        raise
    except RollbackError as exc:
        _report_failed(journal, planned_id, exc, file_unchanged=False)
        raise
    if journal is not None:
        journal.written(planned_id, path)
    return record_path


def _in_library(path: Path) -> bool:
    """True for a path in the configured library, the real music folder or the real set-up library (read now).

    The music folder is the folder holding paths.DEFAULT_LIBRARY_ROOT (which also holds Serato's
    database; MusicAutomate moves files from there into the library), or that library itself when it
    lies on a drive root; without an owner file there is none. The real set-up library is the one in the setup file of this
    computer's default state folder (paths.real_setup_library; never in test mode), so it
    stays guarded when AUTOCUE_LIBRARY points elsewhere. Any spelling of the path counts
    (paths.is_inside: case, the extended-length prefix, 8.3 names, junctions, admin shares).
    """
    return any(paths.is_inside(path, root) for root in (*_protected_roots(), *_real_roots()))


def _music_root() -> Path | None:
    """The real music folder (the folder holding paths.DEFAULT_LIBRARY_ROOT); None without an owner file."""
    if paths.DEFAULT_LIBRARY_ROOT is None:
        return None
    default = Path(paths.DEFAULT_LIBRARY_ROOT)
    return default if default.parent == Path(default.anchor) else default.parent


def _protected_roots() -> tuple[Path, ...]:
    """The effective library itself (paths.LIBRARY_ROOT; none without a library) and the real music folder
    (last; none without an owner file)."""
    roots = (None if paths.LIBRARY_ROOT is None else Path(paths.LIBRARY_ROOT), _music_root())
    return tuple(root for root in roots if root is not None)


def _real_roots() -> tuple[Path, ...]:
    """Where only this computer's own state folder writes: the real music folder and the real set-up library."""
    return tuple(root for root in (_music_root(), paths.real_setup_library()) if root is not None)


def _require_library_write(path: Path) -> None:
    """The machine gate and the write lock of this process, which every library write needs.

    A file in the real music folder (the one holding paths.DEFAULT_LIBRARY_ROOT) or in the
    library set up in this computer's default state folder (paths.real_setup_library) is
    written only with this computer's own state folder (paths.uses_default_state_dir: never
    under pytest, never with a scratch AUTOCUE_STATE_DIR), so its write always goes into the
    real ledger.
    """
    _require_real_state_for_music(path)
    require_machine()
    if not write_lock_held():
        raise TagWriteError("Schreiben in die Bibliothek nur unter der Schreibsperre (autocue.locks.write_lock)")


def _require_real_state_for_music(path: Path) -> None:
    """TagWriteError for a file in _real_roots() unless the state folder is this computer's own."""
    for music in _real_roots():
        if paths.is_inside(path, music) and not paths.uses_default_state_dir():
            raise TagWriteError(
                f"Dateien im Musikordner {music} ändert autocue nur mit dem echten Zustandsordner "
                f"(nicht unter pytest, nicht mit {paths.STATE_ENV}) – nichts geändert"
            )


def _check_journal(journal: "WriteJournal | None") -> None:
    """journal.check_ready() when the journal offers it: it refuses before a restore changes the file."""
    check = getattr(journal, "check_ready", None)
    if check is not None:
        check()


def _abandon(record_path: Path, journal: "WriteJournal | None", planned_id: str, error: BaseException) -> None:
    """The file is unchanged: delete the backup record again and report the failure."""
    _discard_record(record_path, error)
    _report_failed(journal, planned_id, error, file_unchanged=True)


def _discard_record(record_path: Path, error: BaseException) -> None:
    """Delete the record of a write that did not happen; a failure only becomes a note on error.

    A leftover record is harmless: restore() reports it as already restored.
    """
    try:
        record_path.unlink()
    except OSError as exc:
        error.add_note(f"Sicherung einer nicht ausgeführten Änderung bleibt liegen: {record_path} ({exc})")


def _report_failed(
    journal: "WriteJournal | None", planned_id: str, error: BaseException, *, file_unchanged: bool
) -> None:
    """journal.failed(...); its own error is attached to error as a note, so error is what the caller sees."""
    if journal is None:
        return
    try:
        journal.failed(planned_id, error, file_unchanged=file_unchanged)
    except Exception as exc:
        error.add_note(f"Ledger: Fehlschlag nicht eingetragen ({type(exc).__name__}: {exc})")


def restore(record_path: str | Path) -> bool:
    """Put back the marker frames a backup record replaced (removing frames it added).

    Returns True when the file is byte-identical to its state before the write again
    (other tags unchanged meanwhile); its modification time is then set back as well.
    Raises RestoreConflictError when the marker frames are no longer the ones that were
    written or the audio changed; its subclass AlreadyRestoredError when the marker frames
    already are the ones from before the write and the audio is unchanged (the write was
    undone before). Nothing is written in either case. TagWriteError for an unreadable
    record, plus the errors of apply_write. A file in the library or the music folder
    (_in_library) is restored only on a computer that passes the machine gate
    (MachineNotAllowed, nothing read or written); restore() records nothing in the
    ledger, restore_tolerant does.
    """
    record = _BackupRecord.load(Path(record_path))
    path = record.path
    if _in_library(path):
        _require_real_state_for_music(path)
        require_machine()
    state = _file_state(path)
    _require_writable(path)
    current = path.read_bytes()
    tag = _load_tag(current)
    markers, audio = _marker_frames(tag), _audio_digest(current[tag.end :])
    if markers != record.new:
        if markers == record.old and audio == record.audio:
            raise AlreadyRestoredError("Serato-Marker sind schon wie vor dem Schreiben")
        raise RestoreConflictError("Serato-Marker wurden seit dem Schreiben geändert")
    if audio != record.audio:
        raise RestoreConflictError("Audiodaten wurden seit dem Schreiben geändert")
    return _put_back(record, path, state, current, tag)


def _put_back(
    record: "_BackupRecord",
    path: Path,
    state: FileState,
    current: bytes,
    tag: "_Tag",
    *,
    before_replace: Callable[[], None] | None = None,
) -> bool:
    """The strict restore: the record's old frames back into the tag; True when byte-identical."""
    content = _render(tag, _splice(tag, record.old), record.tag_size_before, tag.size) + current[tag.end :]
    if before_replace is not None:
        before_replace()
    _replace_file(path, content, state)
    _verify_or_roll_back(path, content, current, record.old, None)
    return _finish_restore(path, content, record)


def _finish_restore(path: Path, content: bytes, record: "_BackupRecord") -> bool:
    """True when content is the file as before the write; its modification time is then set back."""
    identical = hashlib.sha256(content).hexdigest() == record.sha256_before
    if identical:
        os.utime(path, ns=(os.stat(path).st_atime_ns, record.mtime_ns_before))
    return identical


def restore_tolerant(
    record_path: str | Path,
    *,
    journal: "WriteJournal | None" = None,
    before_replace: Callable[[], None] | None = None,
) -> RestoreResult:
    """Undo the write of a backup record, also after Serato re-saved the file.

    1. Strict: while the marker frames are byte for byte the written ones and the audio
       digest is unchanged, exactly restore() (mode RESTORE_STRICT).
    2. Otherwise cue level, only while the audio is the same: strict digest equal, or the
       tolerant digest (/3 records), or for /2 records the same size after the ID3v2 tag
       with the tool's cues still in place (or the old ones: then it was undone before);
       else RestoreConflictError.
    3. The cues must be exactly the tool's: the Markers2 CUE entries (slot, position,
       colour, name) equal the record's cues and the Markers_ hot cue slots match them.
       Cues as before the write -> AlreadyRestoredError; anything else ->
       RestoreConflictError (the user's edits are never overwritten; there is no override).
    4. The current Markers2 keeps every non-CUE entry (COLOR, LOOP, BPMLOCK, FLIP, ...) and
       gets the old CUE entries back; Markers_ keeps its loop slots and track colour and
       gets the old cue slots back. A frame the write created is removed again while its
       non-cue content is still what the write created. Where the result equals the old
       frame, the old bytes are written; otherwise Markers2 keeps Serato's current encoding.
    5. Written like restore() and verified: the read-back bytes, old cues, unchanged non-cue
       content, other frames byte-identical and the audio digest as before the restore.
    The result names the kept differences (RestoreResult.kept). journal.restored(record,
    mode, kept) follows a successful restore. Errors as restore(); nothing is written when
    it refuses.

    Before anything is read or written: for a file in the library or the music folder the
    machine gate and the write lock of this process (as apply_write, whatever the journal;
    restore() needs only the gate), and journal.check_ready() when the journal has it
    (LedgerJournal: machine gate, write lock, readable ledger), so a journal that could
    not record the undo refuses it instead. before_replace() runs right before the file is
    replaced (the CLI checks for Serato there); when it raises, nothing changed.
    AlreadyRestoredError also goes to the journal (mode RESTORE_ALREADY, kept ()), so an
    undo whose own ledger event was lost (a crash after the replace) is still recorded by
    a second undo; the file stays untouched then (also its modification time). An error of
    the journal after the restore carries a note that the file was restored.
    """
    record_path = Path(record_path)
    record = _BackupRecord.load(record_path)
    path = record.path
    if _in_library(path):
        _require_library_write(path)
    if journal is not None:
        _check_journal(journal)
    state = _file_state(path)
    _require_writable(path)
    current = path.read_bytes()
    tag = _load_tag(current)
    try:
        if _marker_frames(tag) == record.new and _audio_digest(current[tag.end :]) == record.audio:
            identical = _put_back(record, path, state, current, tag, before_replace=before_replace)
            result = RestoreResult(identical, RESTORE_STRICT, ())
        else:
            result = _restore_cue_level(record, path, state, current, tag, before_replace=before_replace)
    except AlreadyRestoredError as exc:
        if journal is not None:
            _report_already(journal, record_path, exc)
        raise
    if journal is not None:
        try:
            journal.restored(record_path, result.mode, result.kept)
        except BaseException as exc:
            exc.add_note(f"Die Datei wurde wiederhergestellt, das Ledger hat es nicht eingetragen: {path}")
            raise
    return result


def _report_already(journal: "WriteJournal", record_path: Path, error: AlreadyRestoredError) -> None:
    try:
        journal.restored(record_path, RESTORE_ALREADY, ())
    except Exception as exc:
        error.add_note(f"Ledger: „schon wiederhergestellt“ nicht eingetragen ({type(exc).__name__}: {exc})")


def record_cues(record_path: str | Path) -> tuple[CueEntry, ...]:
    """The CUE entries a backup record's write put into the file (/2 and /3 records).

    TagWriteError for an unreadable record, also for one whose "cues" field is broken.
    """
    record = _BackupRecord.load(Path(record_path))
    if record.cues is None:
        raise TagWriteError(record.cues_error or f"Sicherung ohne lesbare Cues: {record_path}")
    return record.cues


def _restore_cue_level(
    record: "_BackupRecord",
    path: Path,
    state: FileState,
    current: bytes,
    tag: "_Tag",
    *,
    before_replace: Callable[[], None] | None = None,
) -> RestoreResult:
    _check_record(record)
    markers = _marker_frames(tag)
    after_tag = current[tag.end :]
    try:
        tool_cues_there = _has_tool_cues(markers, record)
        old_cues_there = not tool_cues_there and _has_old_cues(markers, record)
        if not _same_audio(record, after_tag, tool_cues_there or old_cues_there):
            raise RestoreConflictError("Audiodaten geändert")
        if old_cues_there:
            raise AlreadyRestoredError("Serato-Cues sind schon wie vor dem Schreiben")
        if not tool_cues_there:
            raise RestoreConflictError("Cues in Serato geändert – bleiben so")
        target = _cue_level_target(record, tag, after_tag)
    except SeratoTagError as exc:
        raise TagWriteError(f"Serato-Marker nicht lesbar: {exc}") from exc
    content = _render(tag, _splice(tag, target.frames), record.tag_size_before, tag.size) + after_tag
    if (problem := target.problem(content)) is not None:
        raise TagWriteError(f"Wiederherstellung wäre nicht stimmig, nichts geändert: {problem}")
    if before_replace is not None:
        before_replace()
    _replace_file(path, content, state)
    _verify_or_roll_back(path, content, current, target.frames, None, check=target.problem)
    identical = _finish_restore(path, content, record)
    kept = _kept_differences(
        record, target.frames, markers[MARKERS2], after_changed=_audio_digest(after_tag) != record.audio
    )
    return RestoreResult(identical, RESTORE_CUE_LEVEL, kept)


def _check_record(record: "_BackupRecord") -> None:
    """A cue-level restore needs readable cues, both written frames and cues that match them."""
    if record.cues is None:
        raise TagWriteError(record.cues_error or "Sicherung ohne lesbare Cues")
    try:
        consistent = all(record.new[desc] is not None for desc in MARKER_FRAMES) and _m2_cues(
            record.new[MARKERS2]
        ) == record.cues
    except SeratoTagError:
        consistent = False
    if not consistent:
        raise TagWriteError("Sicherung passt nicht zu den geschriebenen Frames")


def _m2_cues(frame: bytes | None) -> tuple[CueEntry, ...]:
    """The CUE entries of a Markers2 frame (none without the frame)."""
    return () if frame is None else _cues_of(parse_markers2(frame))


def _cues_of(entries: Iterable[Markers2Entry]) -> tuple[CueEntry, ...]:
    return tuple(entry for entry in entries if isinstance(entry, CueEntry))


def _non_cues(entries: Iterable[Markers2Entry]) -> tuple[Markers2Entry, ...]:
    return tuple(entry for entry in entries if not isinstance(entry, CueEntry))


def _v1_cue_state(frame: bytes | None) -> tuple[V1Entry, ...]:
    """The hot cue slots of a Markers_ frame with empty slots canonical (all empty without the frame)."""
    if frame is None:
        return (_EMPTY_CUE_SLOT,) * V1_CUE_SLOTS
    slots = parse_markers_v1(frame).entries[:V1_CUE_SLOTS]
    return tuple(slot if slot.start_ms is not None else _EMPTY_CUE_SLOT for slot in slots)


def _v1_rest(v1: MarkersV1) -> tuple[tuple[V1Entry, ...], tuple[int, int, int]]:
    """What a cue-level restore keeps of Markers_: its loop slots and its track colour."""
    return v1.entries[V1_CUE_SLOTS:], v1.track_color


def _has_tool_cues(markers: FrameMap, record: "_BackupRecord") -> bool:
    """Both marker frames exist and hold exactly the cues the record's write put there."""
    return (
        markers[MARKERS2] is not None
        and markers[MARKERS_V1] is not None
        and _m2_cues(markers[MARKERS2]) == record.cues
        and _v1_cue_state(markers[MARKERS_V1]) == _v1_cue_slots(record.cues)
    )


def _has_old_cues(markers: FrameMap, record: "_BackupRecord") -> bool:
    """The cues are the ones from before the record's write (in Markers2 and in the Markers_ slots)."""
    return _m2_cues(markers[MARKERS2]) == _m2_cues(record.old[MARKERS2]) and _v1_cue_state(
        markers[MARKERS_V1]
    ) == _v1_cue_state(record.old[MARKERS_V1])


def _same_audio(record: "_BackupRecord", after_tag: bytes, known_cues: bool) -> bool:
    """Whether the bytes after the ID3v2 tag still belong to the song of the record.

    known_cues: the file holds the tool's cues (or, which only decides between two
    refusals, the cues from before the write).
    """
    if _audio_digest(after_tag) == record.audio:
        return True
    if record.audio_tolerant is not None:
        return tolerant_digest_bytes(after_tag) == record.audio_tolerant
    # /2 records have no tolerant digest: the same size with known cues in place (Serato
    # rewrote the ID3v1 tag); the MPEG stream itself cannot be proven equal here.
    return len(after_tag) == record.audio[0] and known_cues


@dataclass(frozen=True)
class _CueLevelTarget:
    """The marker frames of a cue-level restore and what the restored file must hold."""

    frames: FrameMap
    cues: tuple[CueEntry, ...]  # Markers2 CUE entries: the old ones
    others: tuple[Markers2Entry, ...]  # the other Markers2 entries: the current ones
    v1_cues: tuple[V1Entry, ...]  # Markers_ hot cue slots: the old ones
    v1_rest: tuple  # Markers_ loop slots and track colour: the current ones
    other_frames: tuple[bytes, ...]  # every frame but the marker frames, as stored now
    audio: AudioDigest  # everything after the ID3v2 tag, as now

    def problem(self, data: bytes) -> str | None:
        """How the file bytes data differ from the target; None when they match."""
        try:
            tag = _load_tag(data)
            if tuple(frame.raw for frame in tag.frames if frame.desc not in MARKER_FRAMES) != self.other_frames:
                return "andere ID3-Frames weichen ab"
            if _audio_digest(data[tag.end :]) != self.audio:
                return "Daten hinter dem ID3v2-Tag weichen ab"
            frames = _marker_frames(tag)
            if frames != self.frames:
                return "Serato-Marker weichen vom Geplanten ab"
            if frames[MARKERS2] is not None:
                entries = parse_markers2(frames[MARKERS2])
                if _cues_of(entries) != self.cues:
                    return "Markers2 enthält nicht die alten Cues"
                if _non_cues(entries) != self.others:
                    return "andere Markers2-Einträge weichen ab"
            if frames[MARKERS_V1] is not None:
                v1 = parse_markers_v1(frames[MARKERS_V1])
                if v1.entries[:V1_CUE_SLOTS] != self.v1_cues:
                    return "Markers_ enthält nicht die alten Cue-Slots"
                if _v1_rest(v1) != self.v1_rest:
                    return "Loops oder Trackfarbe in Markers_ weichen ab"
        except (TagWriteError, SeratoTagError) as exc:
            return f"Tag nicht lesbar: {exc}"
        return None


def _cue_level_target(record: "_BackupRecord", tag: "_Tag", after_tag: bytes) -> _CueLevelTarget:
    """New marker frames: the current ones with the cues of the record's old frames (both frames exist)."""
    markers = _marker_frames(tag)
    old2, old1 = record.old[MARKERS2], record.old[MARKERS_V1]
    entries = parse_markers2(markers[MARKERS2])
    old_entries = parse_markers2(old2) if old2 is not None else None
    old_cues = _cues_of(old_entries or ())
    merged = _merge_cues(entries, old_cues)
    if old2 is None and _non_cues(entries) == _non_cues(parse_markers2(record.new[MARKERS2])):
        new2 = None  # the write created the frame and nothing else changed in it since
    elif merged == old_entries:
        new2 = old2
    else:
        new2 = _serialize_like(merged, markers[MARKERS2])

    v1 = parse_markers_v1(markers[MARKERS_V1])
    if len(v1.entries) < V1_CUE_SLOTS:
        raise TagWriteError(f"Serato Markers_ hat nur {len(v1.entries)} Einträge")
    old_slots = parse_markers_v1(old1).entries[:V1_CUE_SLOTS] if old1 is not None else _v1_cue_slots(old_cues)
    merged1 = MarkersV1(old_slots + v1.entries[V1_CUE_SLOTS:], v1.track_color)
    if old1 is None and _v1_rest(v1) == _v1_rest(parse_markers_v1(record.new[MARKERS_V1])):
        new1 = None
    elif old1 is not None and merged1 == parse_markers_v1(old1):
        new1 = old1
    else:
        new1 = serialize_markers_v1(merged1)

    if old2 is None and new2 is not None and any(slot.start_ms is not None for slot in old_slots):
        # Before the write the cues were only in Markers_; behind a remaining Markers2 Serato would not show them.
        raise RestoreConflictError("alte Cues standen nur in „Serato Markers_“, Markers2 inzwischen geändert")
    return _CueLevelTarget(
        frames={MARKERS_V1: new1, MARKERS2: new2},
        cues=old_cues,
        others=_non_cues(entries),
        v1_cues=old_slots,
        v1_rest=_v1_rest(v1),
        other_frames=tuple(frame.raw for frame in tag.frames if frame.desc not in MARKER_FRAMES),
        audio=_audio_digest(after_tag),
    )


def _serialize_like(entries: list[Markers2Entry], frame: bytes) -> bytes:
    """entries encoded in the layout of frame (Serato's layout when that one cannot hold them)."""
    try:
        return serialize_markers2(entries, markers2_layout(frame))
    except SeratoTagError:
        return serialize_markers2(entries)


def _kept_differences(
    record: "_BackupRecord", frames: FrameMap, current_markers2: bytes, *, after_changed: bool
) -> tuple[str, ...]:
    """Names of what differs from the file before the write in the restored marker frames.

    A frame the write created is compared with what the write put there; a removed frame
    has no differences. KEPT_LAYOUT: the new Markers2 took the encoding of the current frame
    (current_markers2) and that differs from the one before. after_changed: the bytes after
    the ID3v2 tag differ (ID3v1/APE).
    """
    kept: set[str] = set()
    if frames[MARKERS2] is not None:
        reference = record.old[MARKERS2] if record.old[MARKERS2] is not None else record.new[MARKERS2]
        before, now = _non_cues(parse_markers2(reference)), _non_cues(parse_markers2(frames[MARKERS2]))
        for kind in {entry.type for entry in (*before, *now)}:
            if [e for e in before if e.type == kind] != [e for e in now if e.type == kind]:
                kept.add(_KEPT_BY_TYPE.get(kind, KEPT_ENTRIES))
        if before != now and not kept:
            kept.add(KEPT_ENTRIES)  # the same entries in another order
        # Detected from the frames as written: padded and Serato's truncated base64 only differ
        # for some lengths, so the current frame tells Serato's choice better than the result.
        if frames[MARKERS2] != record.old[MARKERS2] and _layout_flags(current_markers2) != _layout_flags(reference):
            kept.add(KEPT_LAYOUT)
    if frames[MARKERS_V1] is not None:
        reference = record.old[MARKERS_V1] if record.old[MARKERS_V1] is not None else record.new[MARKERS_V1]
        before_v1, now_v1 = parse_markers_v1(reference), parse_markers_v1(frames[MARKERS_V1])
        if before_v1.track_color != now_v1.track_color:
            kept.add(KEPT_TRACK_COLOR)
        if before_v1.entries[V1_CUE_SLOTS:] != now_v1.entries[V1_CUE_SLOTS:]:
            kept.add(KEPT_LOOPS)
    if after_changed:
        kept.add(KEPT_ID3V1)
    return tuple(name for name in _KEPT_ORDER if name in kept)


def _layout_flags(frame: bytes) -> tuple[bool, bool, bool]:
    """The encoding choices of a Markers2 frame, without its padded size."""
    layout = markers2_layout(frame)
    return layout.end_marker, layout.padded_b64, layout.final_newline


@dataclass(frozen=True)
class _BackupRecord:
    """The fields of a backup record (/2 or /3) restore() and restore_tolerant() need.

    audio_tolerant, beatgrid and run exist in /3 records only (None for /2). cues is None
    when the record's "cues" field cannot be read (cues_error says why): the strict
    restore does not need it, only the cue-level restore and record_cues refuse then.
    """

    path: Path
    old: FrameMap
    new: FrameMap
    audio: AudioDigest
    tag_size_before: int
    sha256_before: str
    mtime_ns_before: int
    cues: tuple[CueEntry, ...] | None
    format: str = _RECORD_FORMAT
    audio_tolerant: AudioDigest | None = None
    beatgrid: bytes | None = None
    run: str | None = None
    cues_error: str | None = None

    @classmethod
    def load(cls, record_path: Path) -> "_BackupRecord":
        try:
            data = json.loads(record_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("format") not in _RECORD_FORMATS_READ:
                raise TagWriteError(f"keine autocue-Sicherung: {record_path}")
            frames = data["frames"]
            v3 = data["format"] == _RECORD_FORMAT
            run = data["run"] if v3 else None
            if run is not None and not isinstance(run, str):
                raise TypeError(f"run ist kein Text: {run!r}")
            cues, cues_error = _record_cues(data, record_path)
            return cls(
                path=Path(data["path"]),
                old={desc: _from_b64(frames[desc]["old"]) for desc in MARKER_FRAMES},
                new={desc: _from_b64(frames[desc]["new"]) for desc in MARKER_FRAMES},
                audio=(int(data["audio"]["size"]), str(data["audio"]["sha256"])),
                tag_size_before=int(data["tag_size_before"]),
                sha256_before=str(data["sha256_before"]),
                mtime_ns_before=int(data["mtime_ns_before"]),
                cues=cues,
                format=data["format"],
                audio_tolerant=digest_from_dict(data["audio_tolerant"]) if v3 else None,
                beatgrid=_from_b64(data["beatgrid_b64"]) if v3 else None,
                run=run,
                cues_error=cues_error,
            )
        except (ValueError, KeyError, TypeError) as exc:  # JSON, base64 and UTF-8 errors are ValueErrors
            raise TagWriteError(f"Sicherung unlesbar: {record_path}: {exc}") from exc


def _record_cues(data: dict, record_path: Path) -> tuple[tuple[CueEntry, ...] | None, str | None]:
    """(cues, None) from a record's "cues" list, or (None, German reason) when it cannot be read."""
    try:
        return tuple(_record_cue(cue) for cue in data["cues"]), None
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        return None, f"Sicherung unlesbar: {record_path}: Cues: {exc!r}"


def _record_cue(data: dict) -> CueEntry:
    """A CUE entry from a record's "cues" list ({slot, pos_ms, name, color "rrggbb"})."""
    color = bytes.fromhex(data["color"])
    if len(color) != 3:
        raise ValueError(f"Cue-Farbe unerwartet: {data['color']!r}")
    name = data["name"]
    if not isinstance(name, str):
        raise TypeError(f"Cue-Name ist kein Text: {name!r}")
    return CueEntry(operator.index(data["slot"]), operator.index(data["pos_ms"]), (color[0], color[1], color[2]), name)


def _file_state(path: Path) -> FileState:
    stat = os.stat(path)
    return stat.st_size, stat.st_mtime_ns


def _audio_digest(after_tag: bytes) -> AudioDigest:
    return len(after_tag), hashlib.sha256(after_tag).hexdigest()


def _require_writable(path: Path) -> None:
    if not os.access(path, os.W_OK):
        raise PermissionError(errno.EACCES, "Datei ist schreibgeschützt", str(path))


def _write_record(
    backup_dir: Path,
    plan: WritePlan,
    state: FileState,
    original: bytes,
    tag_size: int,
    *,
    tolerant: AudioDigest,
    run: str | None,
) -> Path:
    """Write the backup record (format /3) atomically, so a crash never leaves a truncated record behind.

    /3 adds to /2: run, audio_tolerant (audio_identity's tolerant digest of the bytes after
    the tag) and beatgrid_b64 (the planned BeatGrid frame).
    """
    now = datetime.now(UTC)
    old, new = plan.old_frames(), plan.new_frames()
    record = {
        "format": _RECORD_FORMAT,
        "created": now.isoformat(timespec="microseconds"),
        "run": run,
        "path": str(plan.path),
        "size_before": state[0],
        "mtime_ns_before": state[1],
        "sha256_before": hashlib.sha256(original).hexdigest(),
        "tag_size_before": tag_size,
        "audio": {"size": plan.audio[0], "sha256": plan.audio[1]},
        "audio_tolerant": digest_dict(tolerant),
        "beatgrid_b64": _to_b64(plan.beatgrid),
        "frames": {desc: {"old": _to_b64(old[desc]), "new": _to_b64(new[desc])} for desc in MARKER_FRAMES},
        "cues": [
            {"slot": cue.index, "pos_ms": cue.position_ms, "name": cue.name, "color": bytes(cue.color).hex()}
            for cue in plan.cues
        ],
    }
    backup_dir.mkdir(parents=True, exist_ok=True)
    path_hash = hashlib.sha1(utf8_bytes(str(plan.path))).hexdigest()[:12]  # also for a name with a lone surrogate
    record_path = backup_dir / f"{now:%Y%m%dT%H%M%S%fZ}_{path_hash}.json"
    tmp_path = record_path.with_name(record_path.name + ".tmp")
    try:
        with tmp_path.open("x", encoding="utf-8") as fh:
            fh.write(json_text(record, indent=1))  # a lone surrogate in the path as \udXXX
            fh.flush()
            os.fsync(fh.fileno())
        if record_path.exists():
            raise FileExistsError(errno.EEXIST, "Sicherung existiert bereits", str(record_path))
        os.replace(tmp_path, record_path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return record_path


def _to_b64(data: bytes | None) -> str | None:
    return None if data is None else base64.b64encode(data).decode("ascii")


def _from_b64(text: str | None) -> bytes | None:
    return None if text is None else base64.b64decode(text, validate=True)


def _replace_file(path: Path, content: bytes, expected_state: FileState) -> None:
    """Atomically replace path by content, unless path changed since expected_state was taken.

    The replacement keeps path's creation time on Windows (os.replace would give it the
    temporary file's).
    """
    birthtime_ns = os.stat(path).st_birthtime_ns if sys.platform == "win32" else None
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem[:40]}.", suffix=_TMP_SUFFIX)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
            if birthtime_ns is not None:
                _set_creation_time(fh.fileno(), birthtime_ns)
        shutil.copymode(path, tmp_name)
        if _file_state(path) != expected_state:
            raise StalePlanError("Datei wurde während des Schreibens von einem anderen Programm geändert")
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def _set_creation_time(fd: int, birthtime_ns: int) -> None:
    """Set the creation time of the open file fd (Windows SetFileTime)."""
    import msvcrt  # Windows-only modules, imported where they are used
    from ctypes import wintypes

    ticks = birthtime_ns // 100 + _FILETIME_UNIX_EPOCH
    filetime = wintypes.FILETIME(ticks & 0xFFFFFFFF, ticks >> 32)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.SetFileTime.argtypes = (wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
    kernel32.SetFileTime.restype = wintypes.BOOL
    if not kernel32.SetFileTime(msvcrt.get_osfhandle(fd), ctypes.byref(filetime), None, None):
        raise ctypes.WinError(ctypes.get_last_error())


def _verify_or_roll_back(
    path: Path,
    written: bytes,
    original: bytes,
    frames: FrameMap,
    cues: tuple[CueEntry, ...] | None,
    *,
    check: Callable[[bytes], str | None] | None = None,
) -> None:
    """Re-read path; on any difference put original back (VerificationError) or fail (RollbackError).

    check: further checks of the read-back bytes (a description of the problem or None).
    """
    try:
        problem = _written_problem(path, written, frames, cues, check)
    except OSError as exc:
        problem = f"Zurücklesen fehlgeschlagen: {exc}"
    if problem is None:
        return
    try:
        _replace_file(path, original, _file_state(path))
        rolled_back = path.read_bytes() == original
    except (OSError, TagWriteError):
        rolled_back = False
    if not rolled_back:
        raise RollbackError(f"{problem}; ursprünglicher Inhalt konnte nicht zurückgeschrieben werden: {path}")
    raise VerificationError(f"{problem}; ursprünglicher Inhalt wurde zurückgeschrieben: {path}")


def _written_problem(
    path: Path,
    written: bytes,
    frames: FrameMap,
    cues: tuple[CueEntry, ...] | None,
    check: Callable[[bytes], str | None] | None = None,
) -> str | None:
    """Re-read path and describe how it differs from what was written; None when it matches."""
    actual = path.read_bytes()
    if actual != written:
        return "Datei weicht nach dem Schreiben vom geschriebenen Inhalt ab"
    try:
        geobs = _load_tag(actual).geobs()
        for desc, data in frames.items():
            if geobs.get(desc) != data:
                return f"Frame {desc!r} liest sich anders zurück als geschrieben"
        if cues is not None:
            written_cues = tuple(e for e in parse_markers2(geobs[MARKERS2]) if isinstance(e, CueEntry))
            if written_cues != cues:
                return f"Markers2-Cues lesen sich anders zurück: {written_cues}"
            if parse_markers_v1(geobs[MARKERS_V1]).entries[:V1_CUE_SLOTS] != _v1_cue_slots(cues):
                return "Markers_-Cue-Slots lesen sich anders zurück"
    except (TagWriteError, SeratoTagError) as exc:
        return f"geschriebener Tag nicht lesbar: {exc}"
    return check(actual) if check is not None else None


# --------------------------------------------------------------------------- ID3v2 frames


@dataclass(frozen=True)
class _Frame:
    """One ID3v2 frame as stored (10-byte header + body); desc is set for readable GEOB frames."""

    raw: bytes
    desc: str | None = None
    data_start: int = 0

    @property
    def data(self) -> bytes:
        return self.raw[self.data_start :]


@dataclass(frozen=True)
class _Tag:
    """An ID3v2.3/2.4 tag: its header as stored and its frames in stored order."""

    header: bytes
    frames: tuple[_Frame, ...]

    @property
    def version(self) -> int:
        return self.header[3]

    @property
    def size(self) -> int:
        """Size after the header: frames plus padding."""
        return _syncsafe(self.header[6:10])

    @property
    def end(self) -> int:
        return _HEADER_SIZE + self.size

    def geobs(self) -> dict[str, bytes]:
        result: dict[str, bytes] = {}
        for frame in self.frames:
            if frame.desc is not None:
                if frame.desc in result:
                    raise TagWriteError(f"GEOB-Frame {frame.desc!r} kommt mehrfach vor")
                result[frame.desc] = frame.data
        return result


def _marker_frames(tag: _Tag) -> FrameMap:
    geobs = tag.geobs()
    return {desc: geobs.get(desc) for desc in MARKER_FRAMES}


def _read_tag_region(fh: BinaryIO) -> bytes:
    """The ID3v2 header and tag at the start of an open file, without reading the audio behind it."""
    header = fh.read(_HEADER_SIZE)
    _check_header(header)
    return header + fh.read(_syncsafe(header[6:10]))


def _read_tag_and_digest(path: Path) -> tuple[bytes, AudioDigest]:
    """The ID3v2 tag region of path and the digest of everything after it."""
    with path.open("rb") as fh:
        region = _read_tag_region(fh)
        digest, size = hashlib.sha256(), 0
        while chunk := fh.read(1 << 20):
            digest.update(chunk)
            size += len(chunk)
    return region, (size, digest.hexdigest())


def _check_header(header: bytes) -> None:
    if len(header) < _HEADER_SIZE or header[:3] != b"ID3":
        raise TagWriteError("kein ID3v2-Tag – Track zuerst in Serato analysieren")
    if header[3] not in (3, 4):
        raise TagWriteError(f"ID3v2.{header[3]} wird nicht unterstützt")
    if header[5]:
        raise TagWriteError(f"ID3v2-Header-Flags {header[5]:#04x} werden nicht unterstützt")


def _load_tag(data: bytes) -> _Tag:
    """Parse the ID3v2 tag at the start of data; its GEOB frames must agree with mutagen's reading."""
    tag = _parse_tag(data)
    try:
        theirs = geobs_from_tags(ID3(io.BytesIO(data[: tag.end]), load_v1=False))
    except MutagenError as exc:
        raise TagWriteError(f"mutagen kann den Tag nicht lesen: {exc}") from exc
    if tag.geobs() != theirs:
        raise TagWriteError("GEOB-Frames lesen sich anders als mit mutagen – Tag-Layout nicht unterstützt")
    return tag


def _parse_tag(data: bytes) -> _Tag:
    header = data[:_HEADER_SIZE]
    _check_header(header)
    end = _HEADER_SIZE + _syncsafe(header[6:10])
    if len(data) < end:
        raise TagWriteError("ID3v2-Tag ist abgeschnitten")
    frames: list[_Frame] = []
    pos = _HEADER_SIZE
    while pos + _HEADER_SIZE <= end and data[pos] != 0:
        if not _FRAME_ID.fullmatch(data[pos : pos + 4]):
            raise TagWriteError(f"ungültige Frame-ID {data[pos : pos + 4]!r} bei Byte {pos}")
        size_field = data[pos + 4 : pos + 8]
        frame_end = pos + _HEADER_SIZE + (_syncsafe(size_field) if header[3] == 4 else int.from_bytes(size_field))
        if frame_end > end:
            raise TagWriteError(f"Frame bei Byte {pos} ragt über das Tag-Ende")
        frames.append(_frame(data[pos:frame_end]))
        pos = frame_end
    if any(data[pos:end]):
        raise TagWriteError("Daten im ID3v2-Padding")
    return _Tag(bytes(header), tuple(frames))


def _frame(raw: bytes) -> _Frame:
    """A frame, with description and data offset for GEOB frames in Latin-1 or UTF-8 and without flags.

    Other GEOB frames stay opaque; _load_tag's mutagen cross-check refuses the tag if one of
    them is a frame this module would have to find.
    """
    if raw[:4] != b"GEOB" or raw[8:10] != b"\x00\x00" or raw[10:11] not in (b"\x00", b"\x03"):
        return _Frame(raw)
    mime_end = raw.find(b"\x00", 11)
    filename_end = raw.find(b"\x00", mime_end + 1) if mime_end >= 0 else -1
    desc_end = raw.find(b"\x00", filename_end + 1) if filename_end >= 0 else -1
    if desc_end < 0:
        return _Frame(raw)
    codec = "latin-1" if raw[10] == 0 else "utf-8"
    try:
        desc = raw[filename_end + 1 : desc_end].decode(codec)
    except UnicodeDecodeError:
        return _Frame(raw)
    return _Frame(raw, desc, desc_end + 1)


def _splice(tag: _Tag, frames: FrameMap) -> list[bytes]:
    """Frame bytes of tag with the GEOB frames in `frames` replaced, removed (None) or added.

    A replaced frame keeps its place and header fields; added frames follow the BeatGrid frame.
    """
    present = {frame.desc for frame in tag.frames}
    added = [
        _new_geob(tag.version, desc, data) for desc, data in frames.items() if desc not in present and data is not None
    ]
    if added and BEATGRID not in present:
        raise TagWriteError("kein Serato-BeatGrid im Tag – neue Marker-Frames haben keinen Platz")
    result: list[bytes] = []
    for frame in tag.frames:
        if frame.desc not in frames:
            result.append(frame.raw)
        elif (data := frames[frame.desc]) is not None:
            result.append(_with_data(frame, data, tag.version))
        if frame.desc == BEATGRID:
            result.extend(added)
    return result


def _with_data(frame: _Frame, data: bytes, version: int) -> bytes:
    body = frame.raw[_HEADER_SIZE : frame.data_start] + data
    return frame.raw[:4] + _frame_size(len(body), version) + frame.raw[8:10] + body


def _new_geob(version: int, desc: str, data: bytes) -> bytes:
    body = _GEOB_PREFIX + desc.encode("latin-1") + b"\x00" + data
    return b"GEOB" + _frame_size(len(body), version) + b"\x00\x00" + body


def _render(tag: _Tag, frames: list[bytes], *preferred_sizes: int) -> bytes:
    """The tag bytes for frames, sized to the first preferred size they fit, otherwise grown."""
    body = b"".join(frames)
    size = next((s for s in preferred_sizes if len(body) <= s), len(body) + _GROW_PADDING)
    return tag.header[:6] + _to_syncsafe(size) + body.ljust(size, b"\x00")


def _frame_size(size: int, version: int) -> bytes:
    return _to_syncsafe(size) if version == 4 else size.to_bytes(4)


def _syncsafe(field: bytes) -> int:
    if any(byte & 0x80 for byte in field):
        raise TagWriteError(f"Größenfeld {field.hex()} ist nicht syncsafe")
    return field[0] << 21 | field[1] << 14 | field[2] << 7 | field[3]


def _to_syncsafe(value: int) -> bytes:
    if not 0 <= value < _SYNCSAFE_LIMIT:
        raise TagWriteError(f"{value} Bytes passen nicht in ein ID3v2-Größenfeld")
    return bytes([(value >> 21) & 0x7F, (value >> 14) & 0x7F, (value >> 7) & 0x7F, value & 0x7F])
