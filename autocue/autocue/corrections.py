"""Correction detection: what became of the cues autocue wrote (the processing pass, "durchgang").

    result = run_pass(Ledger())                 # every write entry against its file as it is now
    result.counts["korrigiert"], result.labels  # how many tracks the user corrected
    diff = classify(entry, scans.record(path), digests.digests(path))   # one entry, no file access

Only parsed cue lists are compared, never marker bytes: Serato re-encodes the Markers2 and
Markers_ frames, and a track colour, a loop, BPMLOCK, another Markers2 layout or a rewritten
ID3v1 tag change bytes without changing a cue. Music files are only read.

CUE COMPARISON (compare_cues). The written cues get their bars from the write-time grid
(GridInfo.grid()), the current cues from the file's grid now (nearest bar line). With the
same grid on both sides cues are compared by bar and ms; otherwise (grid changed, or one of
them unknown) by ms only. Three rounds:
  1. an optimal matching (most pairs, then the least total |delta ms|) among the pairs at
     most NUDGE_MS apart (and on the same bar when the grid is the same): |delta| <= SAME_MS
     is "unchanged", otherwise "nudged";
  2. left-over written and current cues of the same slot pair up as "moved";
  3. still left-over written cues are "deleted", current cues "added".
Every matched pair also reports "renamed" (name differs; cls_before/cls_after tell whether
the class changed), "recoloured" and "reslotted". Label-relevant are moved, deleted, added
and renamed with a class change (CueChange.label_relevant).

TRACK STATUS (classify), the first rule that applies:
  fehlt            the file is gone and no unique move was found;
  nicht_lesbar     the tags or the audio cannot be read (retried on the next pass);
  audio_ersetzt    the tolerant audio digest differs (e.g. MusicAutomate "Überschreiben"):
                   the entry is closed, the file counts as a new track without tool provenance;
  zurueckgenommen  a "restored" event exists (never cued automatically again);
  wartet_auf_serato_grid  the cues were written on autocue's own grid (stage G) and the file
                   has no Serato grid yet: not judged until Serato analysed it;
  entfernt         no cue in the file now (never cued automatically again);
  eigene_cues      at least one cue and no written cue survives as unchanged or nudged;
  korrigiert       any label-relevant change;
  grid_geaendert   the Serato grid changed (the cues are the same in ms): a repair candidate;
  unveraendert     otherwise, including nudged-only, recolour-only, reslot-only and renames
                   within a class.

LABELS. A track is a training label (TrackDiff.label) only with status eigene_cues or
korrigiert, a grid with markers on the file now and a training target that differs from
the one of the written cues, both on the grid now (label_equivalent / label_target: the
rule of dataset.label_cues, i.e. {bar: class} of the cues on a bar line within
HIT_TOL_MS, one per bar). So a second cue on a bar or an extra cue off the bar lines is
korrigiert but no label, while a tool cue dragged off its bar line is a label (training
loses that bar). The trainset guard uses the same label_equivalent and can never disagree
with a label; target_fingerprint is the fingerprint of such a target (as
registry.label_fingerprint of the file's scan record).

THE PASS (run_pass). Every write entry of the ledger that is not failed (origin "demo" only
with include_demo), the current entry per current path (ledger.current_entry: the newest,
or after an undone --ersetzen write over autocue's own earlier write that earlier one); entries whose file is gone (missing, or
its path now holds other audio) follow it to a new library path when exactly one library
file has their tolerant digest and that file carries their cues: at least one written cue
(compared in ms) or exactly the cues last observed (Ledger.follow_moves with present and
accept). A copy that was there all along without them is reported as ambiguous instead of
inheriting the entry. Scans and digests come from ScanCache / DigestCache, so an unchanged
file costs a stat. An "observed" event is appended only when status, label or cues
fingerprint differ from the entry's last observation (or that one was provisional and this
one is not). With serato_running the result is provisional (Serato writes tags only when it
unloads a track): observations carry provisional=true and moves are not appended. An entry
without outcome that the file shows as written (a writer died after the replace) gets its
"written" outcome appended once (resolved_from_file true), so it stays written. The write
lock is taken only for the appends (LOCK_TIMEOUT_S, else LockBusyError); when this process
already holds it, it is used. tracked_paths(ledger) lists the current paths of the same
entries without a pass (no tag scan, no search for new moves; status --mit-ledger).

OBSERVED EVENT DATA: path, status, label, cues_fingerprint (cue_fingerprint of (pos_ms,
name) of the cues now), label_fingerprint (target_fingerprint of their training target on
the grid now, the fingerprint training manifests use; None without a grid), grid_changed,
provisional, serato_running, reason, changes (CueChange.to_dict without the "unchanged"
ones), cues_now (LedgerCue.to_dict, bar on the grid now, no score).
"""

import functools
import os
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from autocue import locks, paths, state
from autocue.audio_identity import AudioDigest, DigestCache, FileDigests, audio_bounds
from autocue.dataset import HIT_TOL_MS, label_cues
from autocue.grid import Grid
from autocue.ledger import (
    ENTRY_FAILED,
    ENTRY_WRITTEN,
    OBSERVED,
    WRITTEN,
    Event,
    GridInfo,
    Ledger,
    LedgerCue,
    WriteEntry,
    cue_fingerprint,
    current_entry,
)
from autocue.library import CueRecord, TrackRecord, _cue_record, cue_class  # _cue_record: the index's own rule
from autocue.scancache import ScanCache
from autocue.serato_tags import CueEntry

SAME_MS = 1  # Serato stores integer ms; a re-encoded cue moves by at most this much
NUDGE_MS = HIT_TOL_MS  # a cue at most this far away on the same bar line is the same cue, nudged

LOCK_TIMEOUT_S = 30.0  # how long the pass waits for the write lock before LockBusyError
OBSERVER_ORIGIN = "durchgang"  # default origin of the events the pass appends

# CueChange.kind values
UNCHANGED, NUDGED, MOVED, DELETED, ADDED = "unchanged", "nudged", "moved", "deleted", "added"
RENAMED, RECOLOURED, RESLOTTED = "renamed", "recoloured", "reslotted"
CHANGE_KINDS = (UNCHANGED, NUDGED, MOVED, DELETED, ADDED, RENAMED, RECOLOURED, RESLOTTED)
SURVIVING = (UNCHANGED, NUDGED)  # a written cue that is still there

_SERATO = "serato"  # GridInfo.source of a grid read from the file
_MAX_EXACT = 12  # more matchable cues than this use a greedy matching (Serato has 8 hot cue slots)


class Status(StrEnum):
    """The state of one write entry's track now (see TRACK STATUS in the module docstring)."""

    UNVERAENDERT = "unveraendert"
    KORRIGIERT = "korrigiert"
    EIGENE_CUES = "eigene_cues"
    ENTFERNT = "entfernt"
    ZURUECKGENOMMEN = "zurueckgenommen"
    GRID_GEAENDERT = "grid_geaendert"
    AUDIO_ERSETZT = "audio_ersetzt"
    FEHLT = "fehlt"
    NICHT_LESBAR = "nicht_lesbar"
    WARTET_AUF_SERATO_GRID = "wartet_auf_serato_grid"  # stage G hook: own grid, no Serato grid yet


LABEL_STATUSES = frozenset({Status.KORRIGIERT, Status.EIGENE_CUES})
NEVER_AGAIN = frozenset({Status.ENTFERNT, Status.ZURUECKGENOMMEN})
# The statuses every PassResult.counts lists (also with 0); WARTET_AUF_SERATO_GRID only when it occurs.
COUNTED = (
    Status.UNVERAENDERT, Status.KORRIGIERT, Status.EIGENE_CUES, Status.ENTFERNT, Status.ZURUECKGENOMMEN,
    Status.GRID_GEAENDERT, Status.AUDIO_ERSETZT, Status.FEHLT, Status.NICHT_LESBAR,
)


# --------------------------------------------------------------------------- cue comparison


@dataclass(frozen=True)
class CueChange:
    """One finding of compare_cues (see CUE COMPARISON); fields that do not apply are None.

    Pairs (unchanged, nudged, moved and the renamed / recoloured / reslotted they carry)
    fill both sides; deleted only the _before fields, added only the _after fields. Names
    are filled for renamed, deleted and added, colours ("rrggbb") for recoloured.
    """

    kind: str
    slot_before: int | None = None
    slot_after: int | None = None
    bar_before: int | None = None
    bar_after: int | None = None
    ms_before: int | None = None
    ms_after: int | None = None
    cls_before: str | None = None
    cls_after: str | None = None
    name_before: str | None = None
    name_after: str | None = None
    color_before: str | None = None
    color_after: str | None = None

    @property
    def label_relevant(self) -> bool:
        """True for moved, deleted, added and a rename that changes the class."""
        return self.kind in (MOVED, DELETED, ADDED) or (self.kind == RENAMED and self.cls_before != self.cls_after)

    def to_dict(self) -> dict:
        """kind plus every field that is not None (the "changes" items of the durchgang JSON)."""
        return {key: value for key, value in vars(self).items() if value is not None}


@dataclass(frozen=True)
class _Cue:
    """One side of the comparison: a written or a current cue with its bar."""

    slot: int
    ms: int
    name: str
    color: str
    cls: str
    bar: int | None


def compare_cues(
    written: Sequence[LedgerCue],
    current: Sequence[CueRecord],
    *,
    grid_written: Grid | None,
    grid_now: Grid | None,
) -> tuple[CueChange, ...]:
    """What happened to each written cue and which cues are new (see CUE COMPARISON); pure.

    The result is ordered by position (the written cue's, for added cues the current one's),
    the pair's own kind before its renamed / recoloured / reslotted.
    """
    same_grid = grid_written is not None and grid_now is not None and grid_written == grid_now
    before = [_Cue(c.slot, c.pos_ms, c.name, c.color, c.cls, _bar(grid_written, c.pos_ms, c.bar)) for c in written]
    after = [_Cue(c.slot, c.pos_ms, c.name, c.color, c.cls, _bar(grid_now, c.pos_ms, c.bar)) for c in current]
    options = [
        [(j, abs(a.ms - b.ms)) for j, b in enumerate(after)
         if abs(a.ms - b.ms) <= NUDGE_MS and (not same_grid or a.bar == b.bar)]
        for a in before
    ]
    changes: list[CueChange] = []
    nearby = _best_matching(options)
    for i, j in nearby:
        kind = UNCHANGED if abs(before[i].ms - after[j].ms) <= SAME_MS else NUDGED
        changes += _pair_changes(before[i], after[j], kind)
    left_before = sorted(set(range(len(before))) - {i for i, _ in nearby})
    left_after = sorted(set(range(len(after))) - {j for _, j in nearby})
    moved = _same_slot_pairs(before, after, left_before, left_after)
    for i, j in moved:
        changes += _pair_changes(before[i], after[j], MOVED)
    for i in sorted(set(left_before) - {i for i, _ in moved}):
        a = before[i]
        changes.append(CueChange(DELETED, slot_before=a.slot, bar_before=a.bar, ms_before=a.ms, cls_before=a.cls,
                                 name_before=a.name))
    for j in sorted(set(left_after) - {j for _, j in moved}):
        b = after[j]
        changes.append(CueChange(ADDED, slot_after=b.slot, bar_after=b.bar, ms_after=b.ms, cls_after=b.cls,
                                 name_after=b.name))
    order = {kind: n for n, kind in enumerate(CHANGE_KINDS)}
    return tuple(sorted(changes, key=lambda c: (c.ms_before if c.ms_before is not None else c.ms_after,
                                                order[c.kind])))


class CueLike(Protocol):
    """A cue with slot, position and name: LedgerCue (written) or library.CueRecord (in the file)."""

    slot: int
    pos_ms: int
    name: str


def label_target(cues: Iterable[CueLike], grid: Grid, *, duration_s: float | None = None) -> dict[int, str]:
    """bar -> class: what training learns from these cues on grid (the rule of dataset.label_cues).

    Each cue is placed on grid as the index does it (library: bar, delta, on_bar); only
    cues on a bar line at most HIT_TOL_MS from it count, one per bar (a named one before
    an unnamed one, then the lowest slot), and with duration_s only bars that start
    inside the audio. The class comes from the cue's name (library.cue_class), as the
    index reads it from the file.
    """
    placed = [_cue_record(CueEntry(c.slot, c.pos_ms, (0, 0, 0), c.name), grid) for c in _cue_objects(cues)]
    first, last = grid.bar_range(duration_s) if duration_s else (-_NO_BAR_LIMIT, _NO_BAR_LIMIT)
    kept, _ = label_cues(placed, first, last)
    return {int(bar): placed[i].cls for bar, i in sorted(kept.items())}


def target_fingerprint(target: Mapping[int, str]) -> str:
    """ledger.cue_fingerprint of a label target's (bar, class) pairs: equal targets, equal fingerprints."""
    return cue_fingerprint(target.items())


def label_equivalent(
    a: Sequence[CueLike], b: Sequence[CueLike], grid: Grid | None, *, duration_s: float | None = None
) -> bool:
    """True when two cue lists are the same training label; symmetric in a and b.

    a and b are cue objects (LedgerCue, library.CueRecord), never bare pairs: a pair would
    leave open whether it holds milliseconds or bars (TypeError). With a grid: the same
    label_target on that grid (so a second cue on a bar, a cue off the bar lines, colour,
    slot and name spelling within a class do not count, a cue dragged off its bar line
    does). Without a grid: the same number of cues per class, each within NUDGE_MS of a
    partner.
    """
    a, b = _cue_objects(a), _cue_objects(b)
    if grid is not None:
        return label_target(a, grid, duration_s=duration_s) == label_target(b, grid, duration_s=duration_s)
    by_class_a, by_class_b = _positions_by_class(a), _positions_by_class(b)
    if by_class_a.keys() != by_class_b.keys():
        return False
    for cls, positions in by_class_a.items():
        others = by_class_b[cls]
        # on a line, pairing both sorted lists in order minimises the largest distance
        if len(positions) != len(others) or any(abs(x - y) > NUDGE_MS for x, y in zip(positions, others)):
            return False
    return True


_NO_BAR_LIMIT = 1 << 40  # bar range without a known duration: every bar


def _cue_objects(cues: Iterable[CueLike]) -> list[CueLike]:
    """cues as a list; TypeError for anything that is not a cue object (e.g. (pos_ms, cls) or (bar, cls) pairs)."""
    found = list(cues)
    for cue in found:
        if isinstance(cue, tuple) or not all(hasattr(cue, key) for key in ("slot", "pos_ms", "name")):
            raise TypeError(
                f"Cue-Objekte (LedgerCue oder CueRecord) erwartet, nicht {cue!r}: "
                "bei Paaren wäre offen, ob sie Millisekunden oder Takte enthalten"
            )
    return found


def _bar(grid: Grid | None, pos_ms: int, fallback: int | None) -> int | None:
    return int(grid.nearest_bar(pos_ms / 1000.0)[0]) if grid is not None else fallback


def _positions_by_class(cues: Iterable[CueLike]) -> dict[str, list[int]]:
    found: dict[str, list[int]] = {}
    for cue in cues:
        found.setdefault(cue_class(cue.name), []).append(int(cue.pos_ms))
    return {cls: sorted(positions) for cls, positions in found.items()}


def _best_matching(options: list[list[tuple[int, float]]]) -> list[tuple[int, int]]:
    """Pairs (i, j): as many as possible, then the least total cost, then the smallest pairs (exact)."""
    relevant = sorted({j for choices in options for j, _ in choices})
    if len(relevant) > _MAX_EXACT or len(options) > _MAX_EXACT:
        return _greedy_matching(options)
    bit = {j: 1 << k for k, j in enumerate(relevant)}

    @functools.cache
    def best(i: int, used: int) -> tuple[int, float, tuple[tuple[int, int], ...]]:
        if i == len(options):
            return 0, 0.0, ()
        result = best(i + 1, used)  # written cue i stays unmatched
        for j, cost in options[i]:
            if not used & bit[j]:
                count, total, pairs = best(i + 1, used | bit[j])
                result = min(result, (count - 1, total + cost, ((i, j), *pairs)))
        return result

    return list(best(0, 0)[2])


def _greedy_matching(options: list[list[tuple[int, float]]]) -> list[tuple[int, int]]:
    taken_i: set[int] = set()
    taken_j: set[int] = set()
    pairs = []
    for cost, i, j in sorted((cost, i, j) for i, choices in enumerate(options) for j, cost in choices):
        if i not in taken_i and j not in taken_j:
            taken_i.add(i)
            taken_j.add(j)
            pairs.append((i, j))
    return sorted(pairs)


def _same_slot_pairs(
    before: list[_Cue], after: list[_Cue], left_before: list[int], left_after: list[int]
) -> list[tuple[int, int]]:
    """Round 2: left-over cues of the same slot, paired in time order."""
    pairs = []
    for slot in sorted({before[i].slot for i in left_before} & {after[j].slot for j in left_after}):
        mine = sorted((i for i in left_before if before[i].slot == slot), key=lambda i: before[i].ms)
        theirs = sorted((j for j in left_after if after[j].slot == slot), key=lambda j: after[j].ms)
        pairs += list(zip(mine, theirs))
    return pairs


def _pair_changes(a: _Cue, b: _Cue, kind: str) -> list[CueChange]:
    both = {"slot_before": a.slot, "slot_after": b.slot, "bar_before": a.bar, "bar_after": b.bar,
            "ms_before": a.ms, "ms_after": b.ms, "cls_before": a.cls, "cls_after": b.cls}
    changes = [CueChange(kind, **both)]
    if a.name != b.name:
        changes.append(CueChange(RENAMED, **both, name_before=a.name, name_after=b.name))
    if a.color.lower() != b.color.lower():
        changes.append(CueChange(RECOLOURED, **both, color_before=a.color, color_after=b.color))
    if a.slot != b.slot:
        changes.append(CueChange(RESLOTTED, **both))
    return changes


# --------------------------------------------------------------------------- one entry


@dataclass(frozen=True)
class TrackDiff:
    """The status of one write entry's track now (see the module docstring).

    ref: the planned event id; path: the file's current path; cues_now: its cues (bar on
    the grid now, no score); fingerprint_now: cue_fingerprint of their (pos_ms, name).
    label_fingerprint_now: target_fingerprint of their label_target on the grid now (what
    registry.label_fingerprint gives for the file's scan record), None without a grid.
    written / model / origin describe the write (planned event time, model version, origin).
    """

    ref: str
    path: str
    status: Status
    label: bool
    grid_changed: bool
    changes: tuple[CueChange, ...]
    cues_now: tuple[LedgerCue, ...]
    fingerprint_now: str
    reason_de: str
    written: str | None = None
    model: str | None = None
    origin: str | None = None
    label_fingerprint_now: str | None = None

    def to_dict(self) -> dict:
        """The "tracks" item of the durchgang JSON ("unchanged" changes are left out)."""
        return {
            "path": self.path, "ref": self.ref, "written": self.written, "model": self.model,
            "origin": self.origin, "status": self.status.value, "label": self.label,
            "grid_changed": self.grid_changed, "reason": self.reason_de,
            "changes": [change.to_dict() for change in self.changes if change.kind != UNCHANGED],
        }


def classify(
    entry: WriteEntry, record: TrackRecord | None, digests: FileDigests | None, *, path: str | None = None
) -> TrackDiff:
    """The TrackDiff of entry against the file now (pure; see TRACK STATUS and LABELS).

    record None means the file is gone; a record with an error, or digests None, means it
    could not be read. path: the file's current path when it differs from entry.path (a
    move that is not in the ledger yet); default entry.path.
    """
    path = path or entry.path
    make = functools.partial(_diff, entry, path)
    if record is None:
        return make(Status.FEHLT, "Datei nicht mehr da")
    if record.error is not None or digests is None:
        problem = record.error or "Audiodaten"
        return make(Status.NICHT_LESBAR, f"nicht lesbar: {problem} – nächster Durchgang prüft neu")
    grid_now = record.beat_grid()
    cues_now = _cues_now(record, grid_now)
    if grid_now is not None:
        target = label_target(record.cues, grid_now, duration_s=record.duration_s)
        make = functools.partial(make, label_fingerprint=target_fingerprint(target))
    if _audio_replaced(entry, digests):
        return make(Status.AUDIO_ERSETZT, "andere Audiodaten unter diesem Pfad – gilt als neuer Track",
                    cues_now=cues_now)
    if entry.restored is not None:
        return make(Status.ZURUECKGENOMMEN, "Cues von autocue zurückgenommen", cues_now=cues_now)
    info = entry.grid
    if info is not None and info.source != _SERATO and grid_now is None:
        return make(Status.WARTET_AUF_SERATO_GRID, "wartet auf das Beatgrid von Serato", cues_now=cues_now)
    grid_written = info.grid() if info is not None else None
    grid_changed = _grid_changed(info, grid_written, grid_now)
    changes = compare_cues(entry.cues, record.cues, grid_written=grid_written, grid_now=grid_now)
    if not record.cues:
        status = Status.ENTFERNT
    elif not any(change.kind in SURVIVING for change in changes):
        status = Status.EIGENE_CUES
    elif any(change.label_relevant for change in changes):
        status = Status.KORRIGIERT
    elif grid_changed:
        status = Status.GRID_GEAENDERT
    else:
        status = Status.UNVERAENDERT
    label, why_not = _label(status, record, entry.cues, grid_now)
    return make(status, _reason(status, changes, why_not), label=label, grid_changed=grid_changed, changes=changes,
                cues_now=cues_now)


def _diff(
    entry: WriteEntry,
    path: str,
    status: Status,
    reason: str,
    *,
    label: bool = False,
    grid_changed: bool = False,
    changes: tuple[CueChange, ...] = (),
    cues_now: tuple[LedgerCue, ...] = (),
    label_fingerprint: str | None = None,
) -> TrackDiff:
    return TrackDiff(
        ref=entry.id, path=str(path), status=status, label=label, grid_changed=grid_changed, changes=changes,
        cues_now=cues_now, fingerprint_now=cue_fingerprint((c.pos_ms, c.name) for c in cues_now), reason_de=reason,
        written=entry.planned.time, model=entry.model.version, origin=entry.origin,
        label_fingerprint_now=label_fingerprint,
    )


def _cues_now(record: TrackRecord, grid_now: Grid | None) -> tuple[LedgerCue, ...]:
    cues = sorted(record.cues, key=lambda c: (c.slot, c.pos_ms))
    return tuple(LedgerCue(c.slot, c.pos_ms, c.name, c.color, c.cls, bar=_bar(grid_now, c.pos_ms, c.bar))
                 for c in cues)


def _audio_replaced(entry: WriteEntry, digests: FileDigests) -> bool:
    """The tolerant digest decides; an entry without one is compared strictly, one without both never."""
    if entry.audio_tolerant is not None:
        return tuple(digests.tolerant) != entry.audio_tolerant
    if entry.audio is not None:
        return tuple(digests.strict) != entry.audio
    return False


def _grid_changed(info: GridInfo | None, grid_written: Grid | None, grid_now: Grid | None) -> bool:
    """True when the grid now is not the write-time one (an own grid always differs; unknown never)."""
    if info is None:
        return False
    if info.source != _SERATO:
        return True
    if grid_written is None:
        return False
    return grid_now is None or grid_now != grid_written


def _label(
    status: Status, record: TrackRecord, written: Sequence[LedgerCue], grid_now: Grid | None
) -> tuple[bool, str | None]:
    """(label, German reason why not) for a judged status; see LABELS."""
    if status not in LABEL_STATUSES:
        return False, None
    if not record.usable:
        return False, "kein Beatgrid"
    same = label_equivalent(written, record.cues, grid_now, duration_s=record.duration_s)
    return (False, "dieselben Takte und Cue-Arten") if same else (True, None)


_GERMAN_KINDS = {
    MOVED: "verschoben", DELETED: "gelöscht", ADDED: "neu", RENAMED: "umbenannt", NUDGED: "leicht verschoben",
    RECOLOURED: "Farbe", RESLOTTED: "Slot",
}


def _reason(status: Status, changes: Sequence[CueChange], why_not: str | None) -> str:
    if status == Status.ENTFERNT:
        return "alle Cues gelöscht"
    if status == Status.EIGENE_CUES:
        text = "eigene Cues statt der von autocue"
    elif status == Status.KORRIGIERT:
        relevant = Counter(change.kind for change in changes if change.label_relevant)
        text = "von dir geändert: " + ", ".join(f"{relevant[kind]} {_GERMAN_KINDS[kind]}"
                                               for kind in (MOVED, DELETED, ADDED, RENAMED) if relevant[kind])
    else:
        text = "Beatgrid in Serato geändert, Cues gleich" if status == Status.GRID_GEAENDERT else "unverändert"
        minor = [_GERMAN_KINDS[kind] for kind in (NUDGED, RENAMED, RECOLOURED, RESLOTTED)
                 if any(change.kind == kind for change in changes)]
        if minor:
            text += f" (nur {', '.join(minor)})"
    return f"{text} – kein Lernbeispiel ({why_not})" if why_not else text


# --------------------------------------------------------------------------- the pass


@dataclass
class PassResult:
    """What run_pass found: one TrackDiff per tracked write entry and the counts per status.

    moved: (old path, new path) of entries that followed their file; followed: planned id ->
    new path of those entries (also when the move was not recorded: a provisional pass, or
    append=False; the moved events in events tell which were); ambiguous: old paths of gone
    files with several candidates; events: what this pass appended (moved and observed events).
    """

    time: str
    serato_running: bool
    provisional: bool
    diffs: list[TrackDiff]
    counts: Counter
    moved: list[tuple[str, str]]
    ambiguous: list[str]
    events: list[Event] = field(default_factory=list)
    followed: dict[str, str] = field(default_factory=dict)

    @property
    def labels(self) -> dict[str, int]:
        """Training labels found, per label status ({"korrigiert": n, "eigene_cues": n})."""
        return {status.value: sum(d.label and d.status == status for d in self.diffs)
                for status in (Status.KORRIGIERT, Status.EIGENE_CUES)}


def run_pass(
    ledger: Ledger,
    *,
    library_root: Path | None = None,
    digests: DigestCache | None = None,
    scans: ScanCache | None = None,
    serato_running: bool = False,
    append: bool = True,
    include_demo: bool = False,
    origin: str = OBSERVER_ORIGIN,
    run: str | None = None,
) -> PassResult:
    """Classify every tracked write entry against its file now (see THE PASS); music files are only read.

    library_root None: paths.LIBRARY_ROOT. digests / scans None: the caches of the state
    folder; both caches are saved at the end. append=False appends nothing and needs
    neither the machine gate nor the lock. Raises MachineNotAllowed (append on a foreign
    computer), LockBusyError (write lock busy for LOCK_TIMEOUT_S), LedgerError/LedgerCorrupt.
    """
    root = library_root if library_root is not None else paths.LIBRARY_ROOT
    root = None if root is None else Path(root)  # None: no library (nothing to follow, nothing inside)
    if append:
        state.require_machine()
    digests = digests if digests is not None else DigestCache()
    scans = scans if scans is not None else ScanCache(library_root=root)
    result = PassResult(
        time=datetime.now().astimezone().isoformat(timespec="seconds"),
        serato_running=bool(serato_running),
        provisional=bool(serato_running),
        diffs=[],
        counts=Counter({status: 0 for status in COUNTED}),
        moved=[],
        ambiguous=[],
    )
    entries = _tracked(ledger, include_demo)
    targets, candidates, refused = _follow_moves(ledger, entries, root, digests, scans, result,
                                                 append=append and not result.provisional, origin=origin, run=run)
    if result.events:  # moves were appended: the entries know their new paths now
        entries = _tracked(ledger, include_demo)
    for entry, path in _newest_per_path(entries, targets):
        diff = _observe(entry, path, scans, digests)
        if diff.status == Status.FEHLT and entry.id in candidates:
            diff = replace(diff, reason_de=_ambiguous_reason(len(candidates[entry.id]), entry.id in refused))
        result.diffs.append(diff)
        result.counts[diff.status] += 1
    if append:
        _persist_outcomes(ledger, entries, result, origin=origin)
        _append_observations(ledger, entries, result, origin=origin, run=run)
    digests.save()
    scans.save()
    return result


def _persist_outcomes(ledger: Ledger, entries: Sequence[WriteEntry], result: PassResult, *, origin: str) -> None:
    """Append the "written" outcome of entries without one that the file (or their undo) shows as written.

    Such an entry (the writer died after replacing the file, or could not append) is
    otherwise decided from the file on every read, and would turn into a failed write as
    soon as the file holds the old cues again (an undo, or the old cues set by hand).
    """
    pending = [entry for entry in entries if entry.outcome is None and entry.status == ENTRY_WRITTEN]
    if not pending:
        return
    with _write_lock():
        fresh = ledger.entries(resolve=False)  # a writer may have appended the outcome meanwhile
        for entry in pending:
            if fresh.get(entry.id) is None or fresh[entry.id].outcome is not None:
                continue
            result.events.append(ledger.append(
                WRITTEN, origin=origin, run=entry.planned.run, ref=entry.id, file=_file_state(entry.path),
                verified="restore" if entry.restore_proves_write else "file", resolved_from_file=True,
            ))


def _file_state(path: str) -> dict | None:
    try:
        stat = os.stat(path)
    except OSError:
        return None
    return {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}


def _ambiguous_reason(n_candidates: int, refused: bool = False) -> str:
    if n_candidates > 1:
        return f"Datei nicht mehr da; {n_candidates} Dateien mit demselben Audio – keine eindeutig"
    if refused:
        return "Datei nicht mehr da; die Datei mit demselben Audio trägt die Cues von autocue nicht – nicht übernommen"
    return "Datei nicht mehr da; die Datei mit demselben Audio gehört auch zu einem anderen Eintrag"


def tracked_paths(ledger: Ledger, *, include_demo: bool = False) -> list[str]:
    """The current path of every track the pass looks at, in ledger order, each once (no tag scan).

    The write entries of _tracked (not failed, demo copies only with include_demo), one
    per current path: that of its current entry (_newest_per_path). Moves the ledger
    knows are followed (WriteEntry.path); finding new ones needs the pass (run_pass). As
    in the pass, an entry without a definite outcome is decided from its file (read only).
    """
    return [path for _entry, path in _newest_per_path(_tracked(ledger, include_demo), {})]


def _tracked(ledger: Ledger, include_demo: bool) -> list[WriteEntry]:
    """Write entries the pass looks at: not failed, demo copies only on request (ledger order)."""
    return [entry for entry in ledger.entries().values()
            if entry.status != ENTRY_FAILED and (include_demo or not entry.is_demo)]


def _follow_moves(
    ledger: Ledger,
    entries: Sequence[WriteEntry],
    root: Path | None,
    digests: DigestCache,
    scans: ScanCache,
    result: PassResult,
    *,
    append: bool,
    origin: str,
    run: str | None,
) -> tuple[dict[str, str], Mapping[str, tuple[str, ...]], set[str]]:
    """planned id -> new path, the candidates of ambiguous entries and the ids whose only candidate was refused.

    An entry's audio is gone from its path when the file is missing or now holds other
    audio (renamed, and a new file took the name: the entry follows the renamed file
    instead of closing as audio_ersetzt). A unique candidate is followed only while it
    carries the entry's cues (_carries_cues): a copy that was there all along (a duplicate
    without the tool's cues) never inherits the entry. Walks the library only when needed.
    """

    def present(entry: WriteEntry) -> bool:
        return not _audio_gone(entry, digests)

    refused: set[str] = set()

    def accept(entry: WriteEntry, candidate: str) -> bool:
        if _carries_cues(entry, candidate, scans):
            return True
        refused.add(entry.id)
        return False

    gone = [entry for entry in entries
            if entry.audio_tolerant is not None and entry.can_claim_library(root) and not present(entry)]
    if not gone:
        return {}, {}, refused
    library = _library_digests(root, {entry.audio_tolerant[0] for entry in gone}, digests)
    moves = functools.partial(ledger.follow_moves, library, origin=origin, run=run, library_root=root,
                              present=present, accept=accept)
    report = moves(append=False)
    if append and report.targets:
        with _write_lock():
            refused.clear()
            report = moves(append=True)
    result.moved = list(report.moved)
    result.followed = dict(report.targets)
    result.ambiguous = list(report.ambiguous)
    result.events += report.events
    return dict(report.targets), dict(report.candidates), refused


def _audio_gone(entry: WriteEntry, digests: DigestCache) -> bool:
    """True when the entry's file is missing or its path now holds other audio (tolerant digest differs).

    A file that cannot be read counts as still there (the pass reports it as nicht_lesbar).
    """
    if not os.path.exists(entry.path):
        return True
    if entry.audio_tolerant is None:
        return False
    try:
        return tuple(digests.digests(entry.path).tolerant) != entry.audio_tolerant
    except OSError:
        return False


def _carries_cues(entry: WriteEntry, candidate: str, scans: ScanCache) -> bool:
    """True when candidate holds at least one written cue (compared in ms) or exactly the cues last observed.

    The second rule keeps following a file whose cues the user had already replaced or
    deleted before it moved (its observation knows those cues).
    """
    try:
        record = scans.record(candidate)
    except OSError:
        return False
    if record.error is not None:
        return False
    changes = compare_cues(entry.cues, record.cues, grid_written=None, grid_now=None)
    if any(change.kind in SURVIVING for change in changes):
        return True
    last = entry.last_observed
    now = cue_fingerprint((cue.pos_ms, cue.name) for cue in record.cues)
    return last is not None and last.data.get("cues_fingerprint") == now


def _library_digests(root: Path, sizes: set[int], digests: DigestCache) -> dict[Path, AudioDigest]:
    """Tolerant digests of the library MP3s whose audio has one of these sizes (others need no full read)."""
    found: dict[Path, AudioDigest] = {}
    for path in sorted(root.rglob("*.mp3")):
        try:
            cached = digests.get(path)
            if cached is None:
                tag_end, audio_end, _ = audio_bounds(path)
                if audio_end - tag_end not in sizes:
                    continue
                cached = digests.digests(path)
        except OSError:
            continue
        if cached.tolerant[0] in sizes:
            found[path] = cached.tolerant
    return found


def _newest_per_path(entries: Sequence[WriteEntry], targets: Mapping[str, str]) -> Iterator[tuple[WriteEntry, str]]:
    """(entry, current path) for the current entry of every current path (ledger.current_entry), in ledger order.

    Usually the newest one; after an undone --ersetzen write over autocue's own earlier
    write, that earlier one (its cues are in the file again).
    """
    groups: dict[str, list[tuple[int, WriteEntry, str]]] = {}
    for n, entry in enumerate(entries):
        path = targets.get(entry.id, entry.path)
        groups.setdefault(_norm(path), []).append((n, entry, path))
    chosen = []
    for items in groups.values():
        current = current_entry([entry for _, entry, _ in items])
        chosen += [item for item in items if item[1] is current]
    for _, entry, path in sorted(chosen, key=lambda item: item[0]):
        yield entry, path


def _observe(entry: WriteEntry, path: str, scans: ScanCache, digests: DigestCache) -> TrackDiff:
    """Scan and digest the file (from the caches when unchanged) and classify the entry."""
    try:
        record = scans.record(path)
        file_digests = digests.digests(path) if record.error is None else None
    except FileNotFoundError:
        return classify(entry, None, None, path=path)
    except OSError as exc:
        return _diff(entry, path, Status.NICHT_LESBAR,
                     f"nicht lesbar: {exc.strerror or exc} – nächster Durchgang prüft neu")
    return classify(entry, record, file_digests, path=path)


def _append_observations(
    ledger: Ledger, entries: Sequence[WriteEntry], result: PassResult, *, origin: str, run: str | None
) -> None:
    """Append an observed event for every diff that differs from its entry's last observation."""
    last = {entry.id: entry.last_observed for entry in entries}
    pending = [diff for diff in result.diffs if _needs_observation(last.get(diff.ref), diff, result.provisional)]
    if not pending:
        return
    with _write_lock():
        fresh = ledger.entries(resolve=False)  # another pass may have observed meanwhile
        for diff in pending:
            entry = fresh.get(diff.ref)
            if entry is None or not _needs_observation(entry.last_observed, diff, result.provisional):
                continue
            result.events.append(ledger.append(OBSERVED, origin=origin, run=run, ref=diff.ref,
                                               **observation_data(diff, provisional=result.provisional,
                                                                  serato_running=result.serato_running)))


def _needs_observation(last: Event | None, diff: TrackDiff, provisional: bool) -> bool:
    if last is None:
        return True
    seen = (last.data.get("status"), last.data.get("label"), last.data.get("cues_fingerprint"))
    return seen != (diff.status.value, diff.label, diff.fingerprint_now) or (
        bool(last.data.get("provisional")) and not provisional
    )


def observation_data(diff: TrackDiff, *, provisional: bool, serato_running: bool) -> dict:
    """The data of the observed event for diff (see OBSERVED EVENT DATA)."""
    return {
        "path": diff.path, "status": diff.status.value, "label": diff.label,
        "cues_fingerprint": diff.fingerprint_now, "label_fingerprint": diff.label_fingerprint_now,
        "grid_changed": diff.grid_changed, "provisional": provisional, "serato_running": serato_running,
        "reason": diff.reason_de,
        "changes": [change.to_dict() for change in diff.changes if change.kind != UNCHANGED],
        "cues_now": [cue.to_dict() for cue in diff.cues_now],
    }


@contextmanager
def _write_lock() -> Iterator[None]:
    """The write lock for appends: the one this process holds, else acquired for LOCK_TIMEOUT_S."""
    if locks.write_lock_held():
        yield
        return
    with locks.write_lock(purpose="durchgang", timeout_s=LOCK_TIMEOUT_S):
        yield


def _norm(path: str | os.PathLike) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(path)))
