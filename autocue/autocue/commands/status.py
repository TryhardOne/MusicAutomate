"""autocue status: what can be done with these files (reads tags only; no model, no torch).

    autocue status [PFAD ...] [--dateiliste DATEI] [--durchgang] [--alle] [--mit-ledger] [--json] [--ergebnis DATEI]

Binding for MusicAutomate: the "status" section of docs/contract_autocue_ma.md.
PFAD is an MP3 file or a folder (its MP3 files, recursively, sorted as vorschlag sorts
them); --dateiliste adds the entries of a file list (commands._common) after them. Every
listed file gets one item, in input order (duplicates too). The model is never loaded
(only whether its files exist is checked), and nothing here imports torch, sklearn or
librosa. Music files are only read; tag scans and audio digests come from the scan and
digest caches of the state folder, so an unchanged file costs a stat.

STATE of a file, the first rule that applies:
  fehlt             no such file
  kein_mp3          not an .mp3 file (Auto-Cue writes MP3 tags only)
  ausserhalb        not under the library root (paths.LIBRARY_ROOT): never written automatically
  ausgeschlossen    in an excluded genre folder of the library (library.excluded_folders(): the
                    list of this computer, as predict)
  fehler            the file or its tags cannot be read
  schon_bearbeitet  never cued automatically again (the NEVER TWICE rule of vorschlag, cli.py):
                    autocue wrote it and the user removed every cue (corrections status
                    entfernt) or an undo took the cues back (zurueckgenommen), or - for a
                    file without cues - the active model version had no proposal for its
                    audio (a no_proposal event)
  wartet_auf_serato no Serato BeatGrid with at least one marker: Serato has not analysed it yet
  hat_cues          has hot cues
  bereit            grid, no hot cues
A tool entry is the newest ledger write entry (not failed) whose current path is the file
(Ledger.entry_for_path); for a library file without cues and without such an entry, the
newest entry of the same audio whose own file is gone (the track was moved or renamed, as
vorschlag looks it up). It is classified against the file now (corrections.classify). An
entry whose audio was replaced (audio_ersetzt) is closed: the file counts as a new track.
An entry the pass of --durchgang followed to a new path is the tool entry there and no
longer at its old path, also when the move was not recorded (a provisional pass, or one not
saved): the answer does not depend on whether Serato was open.
Audio digests are computed only for files whose audio size matches an entry or a
no_proposal event (cached in the digest cache).

PROVENANCE of the cues in the file: null without cues; "tool" when they come from a tool
entry that still holds autocue's cues (status unveraendert, korrigiert, grid_geaendert,
wartet_auf_serato_grid, nicht_lesbar); "hand" otherwise (no tool entry, eigene_cues, cues
put back by an undo, or a replaced audio file). The "tool" object describes the tool entry
whatever the provenance (also for a missing file), with the corrections status, whether
the track is a training label and how many cues were moved / added / deleted / renamed /
nudged.

--durchgang runs the processing pass first (commands.durchgang.run_durchgang: every
tool-written track of the ledger, not only the listed ones) and adds the "durchgang" object.
Its observed events are the only write. On a computer outside the machine gate, or while
another autocue run holds the write lock, the pass still runs but appends nothing (a
warning on stderr, durchgang.saved false) and status answers as usual. While Serato runs,
or that cannot be checked, the pass is provisional.

--mit-ledger (MusicAutomate's Auto-Cue page) adds, after the listed files, one item for
every tool-written track of the ledger that is not listed (ledger_paths: the tracks the pass
looks at - write entries not failed, no demo copies, the current entry per current path;
with --durchgang the paths that pass found, moves included, else corrections.tracked_paths),
in ledger order, de-duplicated against the listed files (the same file in any spelling: case,
8.3 names, junctions, as _file_key) and classified exactly like a listed file (also fehlt,
with its tool object). Every item then carries "source": SOURCE_LISTE for a PFAD /
--dateiliste file (a listed tool track stays "liste" and is not added again) or
SOURCE_LEDGER for an added track; counts and the progress events cover all items, and
"runs" lists every write run, not only RUNS_SHOWN.
Without the option the document is the same as before it existed (no "source" field).

TIMES. tool.written_at is the time of the "written" outcome (else of the planned event);
for an entry the backfill (ledger-import) made from a backup record, the time of the
write itself (written.written_at, planned.backfill.created), not the time of the import.

"runs": the newest RUNS_SHOWN write runs of the ledger (with --mit-ledger all; demo copies left out):
{"run", "finished_at" (time of the run's last event, see TIMES), "origin", "written" (entries
written), "undoable" (written, not restored, backup record present, and the track's
current status - this pass, else its last observation - is not one where an undo has
nothing left to take back: entfernt, eigene_cues, korrigiert, zurueckgenommen, audio_ersetzt,
fehlt)}. korrigiert counts as nothing to take back because zurueck restores a track only
while its cues are exactly the ones autocue wrote (tagwrite.restore_tolerant) and keeps a
corrected one as it is ("von_dir_geaendert"); MusicAutomate offers its undo button while
"undoable" > 0, so counting such a track would keep offering an undo that changes nothing.

Exit codes (commands._common): 0 fine, 2 usage error (e.g. an unreadable --dateiliste),
6 ledger or state folder error (a damaged ledger: no provenance, no answer). Every
document, also of an early end, has model, serato, counts, runs and learning (until known:
model unavailable, serato.running null, all counts 0, no runs).

Result document (--json / --ergebnis), items "files":
    {"schema": "autocue-ma/1", "format": "autocue-status/1", "reason": "ok", "exit": 0, "time": "…",
     "host": "STUDIOPC", "state_dir": "…",
     "model": {"available": true, "version": "werk-20261116", "created": "2026-11-16T02:00:00", "warning": null},
     "serato": {"running": false, "processes": []},
     "counts": {"fehlt": 0, …, "bereit": 70}, "runs": […],
     "learning": {…} (autocue.trainstate.learning_object, as "lernstand" gives it),
     "durchgang": {…} (only with --durchgang),
     "files": [{"path", "exists", "state", "grid", "cues", "provenance", "tool", "message"[, "source"]}]}
("source" only with --mit-ledger)
"""

import argparse
import os
import re
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePath
from typing import Any

from autocue import corrections, locks, paths, registry, state, trainstate
from autocue.audio_identity import DigestCache, FileDigests, audio_bounds
from autocue.commands._common import EXIT_OK, JsonProgress, Result, add_machine_options, read_dateiliste_entries
from autocue.commands.durchgang import (
    PassOutcome,
    change_counts,
    count_text,
    date_text,
    durchgang_object,
    observed_status,
    print_lines,
    run_durchgang,
    serato_status,
    summary_lines,
    warn,
)
from autocue.corrections import NEVER_AGAIN, Status, TrackDiff
from autocue.ledger import (
    ENTRY_FAILED,
    ENTRY_WRITTEN,
    MOVED,
    NO_PROPOSAL,
    ORIGIN_DEMO,
    WRITTEN,
    Event,
    Ledger,
    WriteEntry,
)
from autocue.library import (  # the one source
    EXCLUDED_FOLDERS,
    TrackRecord,
    excluded_folders,
    genre_folder_of,
    is_excluded_folder,
)
from autocue.scancache import ScanCache

FORMAT = "autocue-status/1"

FEHLT, KEIN_MP3, AUSSERHALB, AUSGESCHLOSSEN, FEHLER = "fehlt", "kein_mp3", "ausserhalb", "ausgeschlossen", "fehler"
SCHON_BEARBEITET, WARTET_AUF_SERATO, HAT_CUES, BEREIT = "schon_bearbeitet", "wartet_auf_serato", "hat_cues", "bereit"
STATES = (FEHLT, KEIN_MP3, AUSSERHALB, AUSGESCHLOSSEN, FEHLER, SCHON_BEARBEITET, WARTET_AUF_SERATO, HAT_CUES, BEREIT)
HAND, TOOL = "hand", "tool"
RUNS_SHOWN = 5  # "runs" without --mit-ledger; also the most runs the German text names
SOURCE_LISTE, SOURCE_LEDGER = "liste", "ledger"  # files[i].source with --mit-ledger
# the "model" and "serato" fields until they are known (an early end of the command keeps these)
UNKNOWN_MODEL = {"available": False, "version": None, "created": None, "warning": None}
UNKNOWN_SERATO = {"running": None, "processes": [], "checked": False}

# corrections statuses of a tool entry whose cues are (partly) still autocue's
TOOL_PROVENANCE = frozenset({
    Status.UNVERAENDERT, Status.KORRIGIERT, Status.GRID_GEAENDERT, Status.WARTET_AUF_SERATO_GRID, Status.NICHT_LESBAR,
})
# current statuses of a written track where an undo has nothing left to take back (korrigiert:
# zurueck keeps a track whose cues are no longer exactly autocue's, see "runs" above)
NOT_UNDOABLE = frozenset({
    Status.ENTFERNT.value, Status.EIGENE_CUES.value, Status.KORRIGIERT.value, Status.ZURUECKGENOMMEN.value,
    Status.AUDIO_ERSETZT.value, Status.FEHLT.value,
})

NO_GRID_TEXT = "kein Beatgrid – erst in Serato analysieren"
NOT_MP3_TEXT = "keine MP3-Datei – Auto-Cue setzt Cues nur in MP3s"
NO_PROPOSAL_TEXT = "das Modell hatte hier keine Vorschläge – wird nicht noch einmal versucht"
OUTSIDE_TEXT = "liegt nicht in der Bibliothek – wird nie automatisch bearbeitet"
NO_LIBRARY_TEXT = "keine Bibliothek eingerichtet (in MusicAutomate: Auto-Cue einrichten) – wird nicht bearbeitet"
_NEVER_AGAIN_TEXT = {
    Status.ENTFERNT: "Auto-Cues von dir gelöscht – bekommt keine neuen",
    Status.ZURUECKGENOMMEN: "Auto-Cues zurückgenommen – bekommt keine neuen",
}
_STATE_TEXT = {  # the counts in the German summary
    FEHLT: "nicht gefunden", KEIN_MP3: "keine MP3", AUSSERHALB: "außerhalb der Bibliothek",
    AUSGESCHLOSSEN: "ausgeschlossen", FEHLER: "mit Fehler", SCHON_BEARBEITET: "schon bearbeitet",
    WARTET_AUF_SERATO: "warten auf Serato", HAT_CUES: "mit Cues", BEREIT: "bereit für Cues",
}
_HIDDEN = (HAT_CUES, AUSGESCHLOSSEN)  # listed one by one only with --alle (as in vorschlag)
_ORIGIN_TEXT = {"cli": "Befehlszeile", "musicautomate": "MusicAutomate", "backfill": "nachgetragen"}
_ACCESS_DENIED = re.compile(r"\[Errno 13\]|\[WinError (5|32|33)\]|Permission denied")


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "status",
        help="zeigen, was mit Dateien geht (nur lesend, ohne Modell)",
        description=(
            "Zeigt je Datei, ob sie Cues bekommen kann: bereit, wartet auf Serato (kein Beatgrid), hat Cues,\n"
            "schon bearbeitet, ausgeschlossen … und woher ihre Cues stammen (von Hand oder von autocue).\n"
            "Liest nur die Tags; das Modell wird nicht geladen. Mit --durchgang werden zusätzlich alle Tracks\n"
            "mit Auto-Cues geprüft (wie autocue durchgang), mit --mit-ledger auch einzeln aufgeführt."
        ),
    )
    parser.add_argument("pfad", nargs="*", type=Path, metavar="PFAD", help="MP3-Datei oder Ordner (rekursiv)")
    parser.add_argument(
        "--durchgang", action="store_true",
        help="zusätzlich alle Tracks mit Auto-Cues prüfen und das Ergebnis im Ledger vermerken",
    )
    parser.add_argument(
        "--alle", "--all", action="store_true",
        help="jede Datei einzeln aufführen, auch die mit Cues und die ausgeschlossenen",
    )
    parser.add_argument(
        "--mit-ledger", action="store_true",
        help="zusätzlich jeden Track mit Auto-Cues aus dem Ledger aufführen, auch wenn er nicht angegeben ist",
    )
    add_machine_options(parser, dateiliste=True)
    parser.set_defaults(handler=run)


def run(args: argparse.Namespace, serato_check: Callable[[], list[str]]) -> int:
    """The handler of "status"."""
    with Result(FORMAT, args, items="files") as result:
        # every field is there from the start, so an early end (usage error, Ctrl+C, damaged ledger)
        # still leaves a complete document; the real values replace these as they are known
        # learning is built ONCE (it searches the ledger): at the end, or below on an early end; None only
        # keeps its place in the document until then
        result.set(model=dict(UNKNOWN_MODEL), serato=dict(UNKNOWN_SERATO), counts={name: 0 for name in STATES},
                   runs=[], learning=None)
        try:
            result.set(host=state.machine_name(), state_dir=str(state.state_dir()))
            model = model_status()
            result.set(model=model)
            serato, problem = serato_status(serato_check)
            warn(problem)
            result.set(serato=serato)
            files = listed_files(args)
            root = None if paths.LIBRARY_ROOT is None else Path(paths.LIBRARY_ROOT)  # None: not set up yet
            ledger = Ledger()
            scans, digests = ScanCache(library_root=root), DigestCache()
            outcome = None
            if getattr(args, "durchgang", False):
                outcome = _pass(ledger, scans, digests, serato_running=serato["running"] is not False, root=root)
                if outcome.warning:
                    warn(f"Hinweis: {outcome.warning}")
                result.set(durchgang=durchgang_object(outcome))
            lookup = Lookup(ledger, scans, digests, root=root, model_version=model["version"], outcome=outcome)
            with_ledger = bool(getattr(args, "mit_ledger", False))
            items: list[tuple[str | os.PathLike, str]] = [(path, SOURCE_LISTE) for path in files]
            if with_ledger:  # every tool track that is not listed (see --mit-ledger in the module docstring)
                listed = {_file_key(path) for path in files}
                items += [(path, SOURCE_LEDGER) for path in ledger_paths(ledger, outcome)
                          if _file_key(path) not in listed]
            progress = JsonProgress.for_args(args)  # with --json or --ergebnis (contract)
            show_all = bool(getattr(args, "alle", False))
            counts = Counter({name: 0 for name in STATES})
            hidden = Counter()
            for number, (path, source) in enumerate(items, 1):
                progress.progress(number, len(items), Path(os.path.abspath(path)))
                item = file_state(path, lookup)
                document_item = item.to_dict()
                if with_ledger:
                    document_item["source"] = source
                result.track(document_item)
                progress.track(Path(item.path), item.state)
                counts[item.state] += 1
                if item.state in _HIDDEN and not show_all:
                    hidden[item.state] += 1
                else:
                    print_lines([f"[{number}/{len(items)}] {item.shown}: {item.message}"])
            runs = recent_runs(ledger, lookup.current_statuses(), limit=None if with_ledger else RUNS_SHOWN)
        except BaseException:  # an early end (usage error, Ctrl+C, damaged ledger): the document still has it
            result.set(learning=trainstate.safe_learning_object())
            raise
        result.set(counts=dict(counts), runs=runs, learning=trainstate.safe_learning_object())
        _save_caches(scans, digests)
        from_ledger = len(items) - len(files) if with_ledger else None
        print_lines(_closing_lines(len(items), counts, hidden, model, serato, runs, outcome, from_ledger=from_ledger))
        return result.finish("ok", EXIT_OK)
    return result.exit_code  # an exception mapped by exit_for ended the block


# --------------------------------------------------------------------------- one file


@dataclass(frozen=True)
class FileState:
    """One "files" item of the status document (see the module docstring).

    shown: how the German text names the file (relative to the library root inside it); not
    part of the document.
    """

    path: str
    exists: bool
    state: str
    grid: bool
    cues: int
    provenance: str | None
    tool: dict[str, Any] | None
    message: str
    shown: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path, "exists": self.exists, "state": self.state, "grid": self.grid, "cues": self.cues,
            "provenance": self.provenance, "tool": self.tool, "message": self.message,
        }


class Lookup:
    """What file_state needs besides the file: ledger, caches, library root, active model, a pass.

    outcome: a processing pass of this run; its classifications are used for the files it
    looked at (also at a new path it followed but could not record).
    """

    def __init__(
        self,
        ledger: Ledger,
        scans: ScanCache,
        digests: DigestCache,
        *,
        root: Path | None,
        model_version: str | None,
        outcome: PassOutcome | None = None,
    ) -> None:
        self.ledger = ledger
        self.scans = scans
        self.digests = digests
        self.root = None if root is None else Path(root)  # None: no library, every file is "ausserhalb"
        self.model_version = model_version
        self.outcome = outcome
        self._pass_diffs: dict[str, TrackDiff] = {}
        # entries the pass followed to a new path without recording it (provisional, or not saved):
        # the ledger still has them at the old path, where they are not any more
        self._moved_away: frozenset[str] = frozenset()
        if outcome is not None:
            self._pass_diffs = {_norm(diff.path): diff for diff in outcome.result.diffs}
            recorded = {event.ref for event in outcome.result.events if event.event == MOVED}
            self._moved_away = frozenset(key for key in outcome.result.followed if key not in recorded)
        self._entries: dict[str, WriteEntry] | None = None
        self._no_proposal_sizes: set[int] | None = None
        self._entry_sizes: set[int] | None = None
        self._seen: dict[str, str] = {}  # planned id -> status classified in this run

    def scan(self, path: str) -> tuple[TrackRecord | None, str | None]:
        """(record, None), or (None, German problem) when the file cannot be read."""
        try:
            return self.scans.record(path), None
        except FileNotFoundError:
            return None, "Datei während des Lesens verschwunden"
        except OSError as exc:
            if _ACCESS_DENIED.search(str(exc)):
                return None, "Datei nicht lesbar: in einem anderen Programm geöffnet oder keine Leserechte"
            return None, f"Datei nicht lesbar: {exc.strerror or exc}"

    def tool(self, path: str, record: TrackRecord | None, *, exists: bool = True) -> tuple[WriteEntry | None, TrackDiff | None]:
        """The tool entry of path and its classification (None, None without one).

        The diff is None when the file exists but could not be read (status nicht_lesbar).
        """
        diff = self._pass_diffs.get(_norm(path))
        if diff is not None:
            entry = self.entries().get(diff.ref)
            if entry is not None:
                return entry, diff
        entry = self.ledger.entry_for_path(path, exclude=self._moved_away)  # as after the recorded move
        if entry is None:
            return None, None
        if not exists:
            return entry, self._classify(entry, None, path)
        if record is None:
            return entry, None
        return entry, self._classify(entry, record, path)

    def moved_entry(self, path: str, record: TrackRecord) -> tuple[WriteEntry | None, TrackDiff | None]:
        """The newest entry of the same audio whose file is gone from its path (the track moved here).

        The never-twice rule of vorschlag (cli NEVER TWICE) for a file without an entry at its
        path; only files whose audio size matches such an entry get a digest.
        """
        digests = self._digests_if_size(path, self._claimable_sizes())
        if digests is None:
            return None, None
        key = _norm(path)
        gone = [entry for entry in self.ledger.entries_by_tolerant(digests.tolerant, library_root=self.root)
                if _norm(entry.path) != key and entry.id not in self._moved_away and not os.path.exists(entry.path)]
        if not gone:
            return None, None
        return gone[-1], self._classify(gone[-1], record, path)

    def no_proposal(self, path: str) -> bool:
        """True when the active model version proposed no cues for this file's audio (Ledger.no_proposal_for).

        Only files whose audio size matches a no_proposal event of that version get a digest.
        """
        digests = self._digests_if_size(path, self._sizes())
        if digests is None:
            return False
        return self.ledger.no_proposal_for(digests.tolerant, self.model_version, library_root=self.root)

    def _classify(self, entry: WriteEntry, record: TrackRecord | None, path: str) -> TrackDiff:
        file_digests = None
        if record is not None and record.error is None:
            try:
                file_digests = self.digests.digests(path)
            except OSError:
                pass
        diff = corrections.classify(entry, record, file_digests, path=path)
        self._seen[entry.id] = diff.status.value
        return diff

    def _digests_if_size(self, path: str, sizes: set[int]) -> FileDigests | None:
        """The file's digests when its tolerant audio size is one of sizes (a cheap check first), else None."""
        if not sizes:
            return None
        try:
            cached = self.digests.get(path)
            if cached is None:
                tag_end, audio_end, _ = audio_bounds(Path(path))
                if audio_end - tag_end not in sizes:
                    return None
                cached = self.digests.digests(path)
        except OSError:
            return None
        return cached if cached.tolerant[0] in sizes else None

    def _claimable_sizes(self) -> set[int]:
        """Audio sizes of the entries that may claim library files by digest (not failed, not demo, in the library)."""
        if self._entry_sizes is None:
            self._entry_sizes = {
                entry.audio_tolerant[0] for entry in self.entries().values()
                if entry.audio_tolerant is not None and entry.status != ENTRY_FAILED
                and entry.can_claim_library(self.root)
            }
        return self._entry_sizes

    def entries(self) -> dict[str, WriteEntry]:
        if self._entries is None:
            self._entries = self.ledger.entries(resolve=False)
        return self._entries

    def current_statuses(self) -> dict[str, str]:
        """planned id -> the newest known status: this run's pass or classification, else the last observation."""
        statuses = {key: status for key, entry in self.entries().items() if (status := observed_status(entry))}
        statuses.update(self._seen)
        if self.outcome is not None:
            statuses.update({diff.ref: diff.status.value for diff in self.outcome.result.diffs})
        return statuses

    def _sizes(self) -> set[int]:
        if self._no_proposal_sizes is None:
            sizes = set()
            for event in self.ledger.events():
                if event.event != NO_PROPOSAL or event.origin == ORIGIN_DEMO:
                    continue
                if (event.data.get("model") or {}).get("version") != self.model_version:
                    continue
                try:
                    sizes.add(int(event.data["track"]["audio_tolerant"]["size"]))
                except (KeyError, TypeError, ValueError):
                    continue
            self._no_proposal_sizes = sizes
        return self._no_proposal_sizes


def file_state(path: str | os.PathLike, lookup: Lookup) -> FileState:
    """The state, provenance and tool entry of one listed file (see the module docstring); reads only."""
    text = os.path.abspath(os.fspath(path))
    relative = paths.relative_inside(text, lookup.root)
    inside = relative is not None and relative != PurePath(".")
    shown = relative.as_posix() if inside else text
    if not os.path.exists(text):
        entry, diff = lookup.tool(text, None, exists=False)
        return FileState(text, False, FEHLT, False, 0, None, tool_object(entry, diff), "nicht gefunden", shown)
    if Path(text).suffix.lower() != ".mp3" or not os.path.isfile(text):
        return FileState(text, True, KEIN_MP3, False, 0, None, None, NOT_MP3_TEXT, shown)
    record, problem = lookup.scan(text)
    entry, diff = lookup.tool(text, record)
    n_cues = len(record.cues) if record is not None else 0
    # the genre folder as vorschlag sees it (library.genre_folder_of, stage "fein" F6.6); outside: "ausserhalb"
    folder = genre_folder_of(Path(lookup.root) / relative, lookup.root) if inside else ""
    excluded = inside and is_excluded_folder(folder)
    readable = record is not None and record.error is None
    if entry is None and inside and not excluded and readable and not n_cues:
        entry, diff = lookup.moved_entry(text, record)  # moved here after autocue wrote it
    live = entry is not None and (diff is None or diff.status != Status.AUDIO_ERSETZT)
    provenance = None
    if n_cues:
        provenance = TOOL if live and (diff is None or diff.status in TOOL_PROVENANCE) else HAND
    if not inside:
        state_name, message = AUSSERHALB, OUTSIDE_TEXT if lookup.root is not None else NO_LIBRARY_TEXT
    elif excluded:
        state_name, message = AUSGESCHLOSSEN, f"Ordner „{folder}“ wird nicht bearbeitet"
    elif not readable:
        state_name, message = FEHLER, problem or tag_error_text(record.error)
    elif live and diff is not None and diff.status in NEVER_AGAIN:
        state_name, message = SCHON_BEARBEITET, _NEVER_AGAIN_TEXT[diff.status]
    elif not n_cues and lookup.no_proposal(text):
        state_name, message = SCHON_BEARBEITET, NO_PROPOSAL_TEXT
    elif not record.has_grid:
        state_name, message = WARTET_AUF_SERATO, NO_GRID_TEXT
    elif record.cues:
        state_name, message = HAT_CUES, _cues_text(n_cues, provenance, diff)
    else:
        state_name, message = BEREIT, "bereit für Cues"
    has_grid = record is not None and record.has_grid
    return FileState(text, True, state_name, has_grid, n_cues, provenance, tool_object(entry, diff), message, shown)


def tool_object(entry: WriteEntry | None, diff: TrackDiff | None) -> dict[str, Any] | None:
    """The "tool" object of a file autocue wrote (None without a tool entry); diff None: nicht_lesbar."""
    if entry is None:
        return None
    outcome = entry.outcome
    written_at = _event_time(entry, outcome if outcome is not None and outcome.event == WRITTEN else entry.planned)
    decode = entry.model.decode or {}
    grid = entry.grid
    return {
        "entry": entry.id,
        "run": entry.planned.run,
        "written_at": written_at,
        "model_version": entry.model.version,
        "end_rule": decode.get("end_rule"),
        "grid_source": grid.source if grid is not None else None,
        "cues_written": len(entry.cues),
        "status": diff.status.value if diff is not None else Status.NICHT_LESBAR.value,
        "label": bool(diff is not None and diff.label),
        "changes": change_counts(diff.changes if diff is not None else ()),
        "origin": entry.origin,
        "reason": diff.reason_de if diff is not None else "nicht lesbar – nächster Durchgang prüft neu",
    }


def tag_error_text(error: str | None) -> str:
    """German text for TrackRecord.error ("mp3: ..." or "grid: ...; markers2: ..."), as vorschlag says it."""
    error = error or "unbekannt"
    if error.startswith("mp3:"):
        detail = error.removeprefix("mp3:").strip()
        return "keine lesbare MP3-Datei" + (f" ({detail})" if detail else "")
    return f"Serato-Daten beschädigt: in Serato neu analysieren ({error})"


def _cues_text(n_cues: int, provenance: str | None, diff: TrackDiff | None) -> str:
    cues = count_text(n_cues, "Cue", "Cues")
    if provenance == TOOL and diff is not None:
        return f"{cues} von autocue – {diff.reason_de}"
    if diff is not None and diff.status == Status.EIGENE_CUES:
        return f"{cues}, eigene statt der von autocue"
    return f"hat schon {cues}"


# --------------------------------------------------------------------------- the listed files


def listed_files(args: argparse.Namespace) -> list[Path]:
    """PFAD arguments, then --dateiliste entries; a folder stands for its MP3 files (recursively, sorted)."""
    given = list(getattr(args, "pfad", None) or [])
    if getattr(args, "dateiliste", None) is not None:
        given += [entry.path for entry in read_dateiliste_entries(args.dateiliste)]
    files: list[Path] = []
    for path in given:
        if path.is_dir():
            found = sorted((f for f in path.rglob("*.mp3") if f.is_file()), key=lambda f: str(f).lower())
            if not found:
                warn(f"Hinweis: keine MP3-Dateien in {path}")
            files += found
        else:
            files.append(path)
    return files


def ledger_paths(ledger: Ledger, outcome: PassOutcome | None) -> list[str]:
    """The current path of every tool-written track of the ledger, in ledger order, each once (--mit-ledger).

    With a pass of this run (--durchgang) the paths it classified, moves it found included;
    else corrections.tracked_paths (the same entries, the moves the ledger knows).
    """
    found = [diff.path for diff in outcome.result.diffs] if outcome is not None else corrections.tracked_paths(ledger)
    unique, seen = [], set()
    for path in found:
        key = _norm(path)
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return unique


# --------------------------------------------------------------------------- model, pass, runs


def model_status() -> dict[str, Any]:
    """{"available", "version", "created", "warning"[, "named"]} of the active version, without loading the model.

    available: its production.json and model/ exist. Without any model (no factory, no
    active version of the user's own): available false, version and created None and a
    German warning. "named" (contract) only for a version whose version.json has it.
    """
    resolved = registry.active()
    ref = resolved.ref
    if ref is None:
        return {"available": False, "version": None, "created": None, "warning": no_model_text(resolved.warning)}
    missing = [ref.path / name for name in (registry.PRODUCTION_FILE, registry.MODEL_SUBPATH) if not registry.present(ref.path / name)]
    warning = resolved.warning
    if missing and warning is None:
        warning = f"Kein Modell: {', '.join(str(path) for path in missing)} fehlt"
    model = {"available": not missing, "version": ref.id, "created": ref.created, "warning": warning}
    if ref.named is not None:
        model["named"] = dict(ref.named)
    return model


def no_model_text(warning: str | None) -> str:
    """The German "model.warning" when there is no model at all (contract: model without a model)."""
    text = "Kein Modell: auf diesem Rechner ist noch keines gebaut und aktiviert"
    return f"{text} ({warning})" if warning else text


def _pass(ledger: Ledger, scans: ScanCache, digests: DigestCache, *, serato_running: bool, root: Path) -> PassOutcome:
    """The processing pass of --durchgang: saved when allowed and the write lock is free, else only looked at."""

    def run_pass(append: bool, warning: str | None = None) -> PassOutcome:
        return run_durchgang(ledger, serato_running=serato_running, append=append, library_root=root, scans=scans,
                             digests=digests, warning=warning)

    not_saved = "Durchgang nur angesehen, nicht im Ledger vermerkt."
    if not state.machine_allowed():
        machine = state.machine_name() or "ohne Namen"
        return run_pass(False, f"Dieser Rechner ({machine}) trägt nichts ins Ledger ein: {not_saved}")
    busy = _lock_busy()
    if busy is not None:
        return run_pass(False, f"{busy}. {not_saved}")
    try:
        return run_pass(True)
    except locks.LockBusyError as exc:
        return run_pass(False, f"{exc}. {not_saved}")


def _lock_busy() -> str | None:
    """The busy text when another process holds the write lock now, else None (the lock is not kept).

    Also a text when the state folder cannot hold the lock (no rights, a file in its place): the pass
    is then only looked at; reading the ledger decides the rest (before: an internal error, exit 1).
    """
    if locks.write_lock_held():
        return None
    try:
        with locks.write_lock(purpose="status --durchgang"):
            return None
    except locks.LockBusyError as exc:
        return str(exc)
    except OSError as exc:  # locks/ cannot be made or opened (also on an allowed machine): only looked at, as on
        # a computer that is not allowed - reading the ledger then decides (unreadable: ledger_fehler 6)
        return f"Zustandsordner nicht nutzbar (Schreibsperre anlegen): {exc}"


def recent_runs(ledger: Ledger, statuses: Mapping[str, str], limit: int | None = RUNS_SHOWN) -> list[dict[str, Any]]:
    """The newest limit write runs of the ledger, all with None (see "runs" in the module docstring), newest first."""
    groups: dict[str, list[WriteEntry]] = {}
    for entry in ledger.entries().values():
        if entry.is_demo or not entry.planned.run:
            continue
        groups.setdefault(entry.planned.run, []).append(entry)
    runs = []
    for run_id, entries in groups.items():
        times = [_event_time(entry, event) for entry in entries for event in (entry.planned, entry.outcome)
                 if event is not None]
        finished = max(times, key=_moment)
        written = [entry for entry in entries if entry.status == ENTRY_WRITTEN]
        undoable = [entry for entry in written if _undoable(entry, statuses.get(entry.id))]
        runs.append({
            "run": run_id,
            "finished_at": finished,
            "origin": Counter(entry.origin for entry in entries).most_common(1)[0][0],
            "written": len(written),
            "undoable": len(undoable),
        })
    runs.sort(key=lambda run: (_moment(run["finished_at"]), run["run"]), reverse=True)
    return runs[:limit]


def _event_time(entry: WriteEntry, event: Event) -> str:
    """When the planned / outcome event of entry happened (see TIMES in the module docstring)."""
    if event.event == WRITTEN and event.data.get("written_at"):
        return str(event.data["written_at"])
    backfill = entry.planned.data.get("backfill")
    if isinstance(backfill, Mapping) and backfill.get("created"):
        return str(backfill["created"])
    return event.time


def _undoable(entry: WriteEntry, status: str | None) -> bool:
    if entry.restored is not None or not entry.backup_record or status in NOT_UNDOABLE:
        return False
    return os.path.exists(paths.plain_path(entry.backup_record))


def _moment(text: str) -> datetime:
    try:
        moment = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return datetime.min.replace(tzinfo=datetime.now().astimezone().tzinfo)
    return moment if moment.tzinfo is not None else moment.astimezone()


def _save_caches(scans: ScanCache, digests: DigestCache) -> None:
    for cache in (scans, digests):
        try:
            cache.save()
        except OSError as exc:
            warn(f"Hinweis: Zwischenspeicher {cache.path} nicht gespeichert ({exc.strerror or exc})")


# --------------------------------------------------------------------------- German text


def _closing_lines(
    n_files: int,
    counts: Mapping[str, int],
    hidden: Mapping[str, int],
    model: Mapping[str, Any],
    serato: Mapping[str, Any],
    runs: Sequence[Mapping[str, Any]],
    outcome: PassOutcome | None,
    *,
    from_ledger: int | None = None,
) -> list[str]:
    """The German summary; from_ledger: how many items --mit-ledger added (None without it)."""
    lines = []
    if n_files:
        parts = [f"{counts[name]} {_STATE_TEXT[name]}" for name in STATES if counts[name]]
        added = f" (davon {from_ledger} aus dem Ledger)" if from_ledger is not None else ""
        lines.append(f"{count_text(n_files, 'Datei', 'Dateien')}{added}: " + ", ".join(parts))
        if any(hidden.values()):
            skipped = ", ".join(f"{hidden[name]} {_STATE_TEXT[name]}" for name in _HIDDEN if hidden[name])
            lines.append(f"Nicht einzeln aufgeführt: {skipped} (jede Datei zeigen: --alle).")
    elif outcome is None:  # else the pass's summary says there is nothing
        none_in_ledger = ", keine Tracks mit Auto-Cues im Ledger" if from_ledger is not None else ""
        lines.append(f"Keine Dateien angegeben{none_in_ledger}.")
    if model["available"]:
        factory = " (Werksmodell)" if model["version"] == registry.FACTORY_VERSION else ""
        created = f", erstellt {date_text(model['created']).split(',')[0]}" if model["created"] else ""
        lines.append(f"Modell: {model['version']}{factory}{created}")
    else:
        lines.append(f"Modell: nicht verfügbar ({model['warning']})")
    if model["available"] and model["warning"]:
        lines.append(f"Warnung: {model['warning']}")
    if serato["running"]:
        lines.append(f"Serato läuft ({', '.join(serato['processes'])}).")
    if runs:
        lines.append("Letzte Schreibläufe:")
        for run in runs[:RUNS_SHOWN]:  # --mit-ledger: every run is in the document, the newest here
            origin = _ORIGIN_TEXT.get(run["origin"], run["origin"])
            lines.append(
                f"  {date_text(run['finished_at'])} – Lauf {run['run']} ({origin}): {run['written']} geschrieben, "
                f"{run['undoable']} rückgängig machbar"
            )
        if len(runs) > RUNS_SHOWN:
            lines.append(f"  … und {count_text(len(runs) - RUNS_SHOWN, 'älterer Lauf', 'ältere Läufe')}")
    if outcome is not None:
        lines += summary_lines(outcome)
    return lines


def _norm(path: str | os.PathLike) -> str:
    return os.path.normcase(os.path.abspath(paths.plain_path(path)))


def _file_key(path: str | os.PathLike) -> str:
    """One key for every spelling of a file (case, the \\\\?\\ prefix, 8.3 names, junctions, links).

    _norm of the resolved path, the key Ledger.entry_for_path looks a file up by (a missing
    file: its existing folders resolved); --mit-ledger compares listed and ledger paths by it.
    """
    plain = paths.plain_path(path)
    try:
        return _norm(Path(plain).resolve())
    except (OSError, RuntimeError):  # RuntimeError: a symlink loop
        return _norm(plain)
