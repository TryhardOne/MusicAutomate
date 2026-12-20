"""Command line tool (German): propose cues and, only with --schreiben, write them.

    python -m autocue vorschlag PFAD [PFAD ...] | --dateiliste DATEI [--schreiben] [--ersetzen] [--alle]
                                 [--csv DATEI] [--limit N] [--max N] [--endcues nie|gelernt|immer] [--erneut]
    python -m autocue zurueck SICHERUNG | --lauf RUN | --datei PFAD      (alias: restore)
    python -m autocue info

autocue.cmd in the project root runs the same from any folder (it sets PYTHONPATH for that
call only); LAUNCHER is its path, and the hints the tool prints name it when it exists.

vorschlag is a dry run unless --schreiben is given: it scans the tags, computes the
proposals and plans the write (tagwrite.plan_write only reads), so it shows exactly what
--schreiben would do. With --schreiben every write goes through tagwrite.apply_write
(backup record, ledger entry, atomic replace, read-back verification, rollback on mismatch).

Output of vorschlag: by default only tracks with a proposal (or an empty one) and tracks
with a problem are listed: a failure, an interrupted track, or no beat grid on a track
that would otherwise get a proposal ("erst in Serato analysieren"). Tracks skipped because
they already hold cues (and tracks without beat grid that hold cues) are only counted in
the closing summary, and so are files in an excluded folder (predict.excluded_folders(): the
list of this computer), which are never written with any options and never count towards --limit or the
exit code, and library tracks autocue handled before (NEVER TWICE); --alle lists every track.
The CSV always holds every track; it is
written before the summary, so the summary's last line is the undo command of a write run.
Listed tracks carry "[n/total]". On a terminal one overwritten status line ("\\r") names
the track being handled; it goes to stderr (or stdout when only that is a terminal), and
never when neither stream is a terminal or stdout is a pipe (a pager such as more shares
the console), so redirected output stays clean. stdout is line-buffered, so a piped run
shows each listed track at once.

Write safety:
- Writing (vorschlag --schreiben, zurueck) needs this computer to pass the machine gate
  (state.require_machine, exit 7) and holds the write lock (locks.write_lock, exit 5 when
  another run holds it) for the whole batch; the ledger must be appendable (exit 6).
- Writing is refused while a process whose name starts with "Serato" runs, because Serato
  writes the tags of loaded tracks back; --trotz-serato overrides (not together with --json
  or --ergebnis). Right before every file replace the check runs again (tagwrite's
  before_replace); during a batch it is also repeated before a write when the last one is
  older than SERATO_RECHECK_S. A Serato found then stops the batch (exit 3); files written
  before stay written. The process check is injectable (main(serato_check=...)) and
  defaults to serato_watch.serato_processes (Toolhelp32, else tasklist).
- The backup folder is created and probed before the first track; --csv is checked
  before the run (only a new file or one this tool wrote, ending in .csv, not held open by
  another program). Neither may lie in the music folder (the folder holding the library):
  only --schreiben writes there, and only the cues.
- A track's proposal is printed before it is written. When stdout fails (the reader of a
  pipe quit), the run stops: a track whose proposal could not be shown is not written, and
  a write run names its backups and the undo command on stderr. zurueck stops the same way.
- One failing track is reported and the batch goes on; the exit code is 1 then.
- Leftover "*.autocue-tmp" files next to a handled track are reported, never deleted.
- Ctrl+C and --stopdatei only set a flag: the current track is finished (a write is never
  cut), then the run stops and prints what was done so far. A track whose proposal failed
  after the Ctrl+C (ffmpeg gets the Ctrl+C too) counts as interrupted, not as failed.
- zurueck uses tagwrite.restore_tolerant: it puts back only the cues the tool wrote, also
  after Serato re-saved the file, and never touches cues the user changed ("von dir
  geändert – bleibt so", no failure). A record whose write was undone before reports
  "schon wiederhergestellt" and changes nothing; that is no failure either. A written
  track whose cues the user deleted altogether (it had none before) is "von dir geändert"
  as well and gets no restored event, so it stays "entfernt" (_Journal).
- Before a write run or an undo touches a file (after the lock, the model and the Serato
  check): the ledger must be appendable and not lost (a missing or empty ledger whose
  mirror holds events: exit 6, "ledger-import --aus-spiegel"), every backup record from
  before the ledger in BACKUPS_DIR must be in it (backfill.unimported_records, else exit 6,
  "ledger-import"), and planned writes of a killed run get the outcome their file shows
  (_persist_open_outcomes).
- Under pytest a write run never uses the real data/backups (_new_backup_dir), and
  tagwrite never writes the real music folder (only with the real state folder).

LEDGER AND RUNS. Every write of vorschlag --schreiben goes into the ledger (autocue.ledger)
through a LedgerJournal bound per track (bars, scores, features source, genre cluster and
the decoder parameters the proposal really used); origin is --herkunft (cli or
musicautomate). The run id is the name of the backup folder; the undo hint is
"zurueck --lauf <run>". A default backup folder never takes a name the ledger knows as a
run id; a --sicherung folder whose name is the run id of a run with backups elsewhere is
refused (exit 2). zurueck --lauf takes the run's ledger entries plus the records in
BACKUPS_DIR/<run> that no entry names. An empty proposal for a library track without cues
appends a "no_proposal" event (writing runs only).

NEVER TWICE. A library track whose newest write entry (at its path, or for a track without
cues of the same audio at a path that is gone) is "entfernt" or "zurueckgenommen"
(corrections.classify), or a track without cues for whose audio the current model version
had no proposal, gets the status schon_bearbeitet and is neither proposed nor written
again, unless --erneut is given. The rule and its order (after excluded folders and
unreadable files, before wartet_auf_serato and hat_cues) are those of commands.status.
GRID CHECK (contract section 9): every track with a computed proposal is checked for a grid
that leaves the audio (predict.propose_file(grid_check=True), autocue.gridcheck); the
document's item carries grid_check, and a deviation gets one console line below the track
("Raster passt etwa ab Takt N …", N from 1). The CSV and what is proposed or written stay
as they are. While a training run holds train.lock, vorschlag computes on the CPU with the
CPUs that run leaves (_share_cpus_with_training).

Files outside the library are not checked; in a run for a program (--json, --ergebnis or
--herkunft musicautomate) they are not handled at all (ausserhalb: never written).

MACHINE INTERFACE (contract autocue-ma/1, commands._common): --json / --ergebnis give the
documents "autocue-vorschlag/1" (items "files") and "autocue-zurueck/1" (items "files"),
progress lines go to stderr as JSON (always naming the track), --dateiliste replaces the
path arguments, --stopdatei stops between two tracks, --cpu keeps the model on the CPU.
A vorschlag refused before its first track (exit 3-7) lists every file as
nicht_geschrieben; "serato" is unknown (running null) until checked, and after a stop by
a Serato check during the batch it names what that check found.

IMPORTS. predict (librosa) and evaluate (scipy) are imported on first use (_LazyModule):
status, durchgang, ledger-import and modell go through this parser without loading them.

Exit codes (commands._common): 0 fine, 1 a track failed or the run was interrupted, 2 usage
error, 3 Serato running, 4 no model, 5 write lock busy, 6 ledger or state error, 7 this
computer may not write.
"""

from __future__ import annotations  # annotations naming predict types must not import predict

import argparse
import csv
import hashlib
import importlib
import json
import os
import re
import signal
import stat
import sys
import threading
import time
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, TextIO

from autocue import backfill, corrections, locks, paths, registry, state, tagwrite, trainstate
from autocue.audio_identity import DigestCache, FileDigests, audio_bounds
from autocue.commands import register_all
from autocue.commands.status import EXCLUDED_FOLDERS, excluded_folders  # as predict's, without loading predict
from autocue.commands._common import (
    EXIT_CODES_TEXT,
    EXIT_FAILED,
    EXIT_LEDGER,
    EXIT_LOCK,
    EXIT_NO_MODEL,
    EXIT_OK,
    EXIT_SERATO,
    EXIT_USAGE,
    JsonProgress,
    ListedFile,
    Result,
    StopFile,
    add_machine_options,
    machine_mode,
    read_dateiliste_entries,
)
from autocue.ledger import (
    ENTRY_FAILED,
    ENTRY_WRITTEN,
    NO_PROPOSAL,
    ORIGIN_DEMO,
    RESTORE_ALREADY,
    UNKNOWN_MODEL,
    WRITE_FAILED,
    WRITTEN,
    Ledger,
    LedgerError,
    LedgerJournal,
    WriteEntry,
    entry_for_record,
    model_ref,
)
from autocue.library import GENRE_CLUSTERS
from autocue.paths import (
    BACKUPS_DIR,
    DEFAULT_LIBRARY_ROOT,
    FEATURES_DIR,
    INDEX_PATH,
    LIBRARY_ROOT,
    PRODUCTION_DIR,
    PROJECT_ROOT,
    StateError,
)
from autocue.serato_tags import MARKERS2, CueEntry, parse_markers2, read_geobs
from autocue.serato_watch import serato_processes
from autocue.surrogates import utf8_bytes

if TYPE_CHECKING:
    from autocue.evaluate import PredCue


class _LazyModule:
    """A module imported on its first attribute access.

    predict pulls in librosa and evaluate scipy (together about 0.8 s per call). Every
    command goes through this module's parser, and the ones that never load a model
    (status, durchgang, ledger-import, modell) must not pay for them; vorschlag and info
    import them when they first use them.
    """

    def __init__(self, name: str) -> None:
        self._name = name

    def __getattr__(self, attr: str) -> Any:
        return getattr(importlib.import_module(self._name), attr)


predict: Any = _LazyModule("autocue.predict")
evaluate: Any = _LazyModule("autocue.evaluate")

LEFTOVER_PATTERN = "*.autocue-tmp"  # temporary files of tagwrite._replace_file
CSV_HEADER = ("Pfad", "Status", "Cue", "Takt", "Zeit", "Name", "Score", "Meldung")
SERATO_RECHECK_S = 30.0
STOPPED = "abgebrochen"  # status of a track the run stopped at (Ctrl+C, Serato started, output closed)
ALREADY = "schon_bearbeitet"  # status of a library track autocue handled before (NEVER TWICE)
OUTSIDE = "ausserhalb"  # status of a file outside the library in a MusicAutomate run
OUTPUT_CLOSED = "Ausgabe wurde geschlossen"
STOP_FILE_TEXT = "Stoppdatei gefunden"
LAUNCHER = PROJECT_ROOT / "autocue.cmd"  # runs the tool from any folder (see README)
NO_GRID_TEXT = "kein Beatgrid – erst in Serato analysieren"
LOCKED_TEXT = "Datei nicht lesbar: in einem anderen Programm geöffnet oder keine Leserechte"
_ACCESS_DENIED = re.compile(r"\[Errno 13\]|\[WinError (5|32|33)\]|Permission denied")

VORSCHLAG_FORMAT = "autocue-vorschlag/1"
ZURUECK_FORMAT = "autocue-zurueck/1"
ORIGINS = ("cli", "musicautomate")  # --herkunft: the ledger origin of a run
ORIGIN_MUSICAUTOMATE = "musicautomate"
END_RULES = {"nie": "never", "gelernt": "model", "immer": "always"}  # --endcues -> decode.DecodeParams.end_rule
CPU_ENV = {"CUDA_VISIBLE_DEVICES": "-1", "AUTOCUE_THREADS": "4"}  # set by --cpu unless already set
# what CPU_ENV does (vorschlag/info --cpu, _use_cpu, in this process): no card for the model, and AUTOCUE_THREADS
# limits the tree models (autocue.models.N_THREADS of gbm/endcue, read at their import); torch's threads are not
# limited by it. A training run (lernen) does not use CPU_ENV: it reads AUTOCUE_THREADS of its own environment in
# features.default_workers() (its feature processes and fit threads, torch's included) and in autocue.models.
CPU_HELP = ("ohne Grafikkarte rechnen; die Baum-Modelle (gbm, endcue) mit 4 Threads, die Thread-Zahl von torch "
            "begrenzt --cpu nicht (schon gesetzte CUDA_VISIBLE_DEVICES/AUTOCUE_THREADS gelten weiter)")
# set while a training run holds train.lock (_share_cpus_with_training): no card, the CPUs the run leaves
SHARE_ENV = ("CUDA_VISIBLE_DEVICES", "AUTOCUE_THREADS", "OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS")
GRID_STATES = frozenset({"vorschlag", "geschrieben", "nicht_geschrieben", "kein_vorschlag"})  # items with grid_check
CLUSTERS = (*GENRE_CLUSTERS, "other")  # predict.CLUSTERS (--genre), without loading predict

type ProcessCheck = Callable[[], list[str]]


# --------------------------------------------------------------------------- Serato guard


def _check_serato(check: ProcessCheck) -> tuple[list[str] | None, Exception | None]:
    """(running Serato processes, None), or (None, the error) when the check failed (state unknown)."""
    try:
        return list(check()), None
    except Exception as exc:  # any failure of the check means "unknown"
        return None, exc


def _serato_refusal(
    running: list[str] | None, error: Exception | None, writing: bool, override: bool, output: "_Output"
) -> str | None:
    """Why writing has to be refused (German, not printed yet), or None; hints and warnings go to output.

    An unknown state (error) refuses writing like a running Serato.
    """
    if error is not None:
        if writing and not override:
            return f"Konnte nicht prüfen, ob Serato läuft ({error}). Trotzdem schreiben: --trotz-serato"
        return None
    if not running:
        return None
    names = ", ".join(running)
    if not writing:
        output.lines([f"Hinweis: Serato läuft ({names}). Für den Probelauf egal; vor --schreiben Serato beenden."])
        return None
    if override:
        output.lines([f"Warnung: Serato läuft ({names}), es wird trotzdem geschrieben (--trotz-serato)."])
        return None
    return (
        f"Serato läuft ({names}). Serato schreibt die Tags geladener Tracks zurück und kann neue Cues "
        "überschreiben. Bitte Serato beenden (oder --trotz-serato angeben)."
    )


def _serato_doc(running: list[str] | None, error: Exception | None, *, checked: bool = True) -> dict[str, Any]:
    """The "serato" field of a result document; running None (unknown) before the check and when it failed."""
    if not checked:
        return {"running": None, "processes": [], "checked": False}
    if error is not None:
        return {"running": None, "processes": [], "checked": False, "error": str(error)}
    return {"running": bool(running), "processes": list(running or ()), "checked": True}


@dataclass
class _SeratoSeen:
    """What a Serato check during a batch found that stopped it, for the document's "serato" field."""

    running: list[str] | None = None
    error: Exception | None = None
    found: bool = False

    def note(self, running: list[str] | None, error: Exception | None) -> None:
        self.running, self.error, self.found = running, error, True

    def doc(self) -> dict[str, Any]:
        return _serato_doc(self.running, self.error)


def _replace_guard(check: ProcessCheck, override: bool, seen: _SeratoSeen | None = None) -> Callable[[], None] | None:
    """tagwrite's before_replace: raise SeratoStartedError when Serato runs (or the check fails) right now.

    seen, when given, keeps what the refusing check found.
    """
    if override:
        return None
    seen = seen if seen is not None else _SeratoSeen()

    def guard() -> None:
        try:
            running = check()
        except Exception as exc:
            seen.note(None, exc)
            raise tagwrite.SeratoStartedError(f"Prüfung, ob Serato läuft, fehlgeschlagen ({exc})") from exc
        if running:
            seen.note(list(running), None)
            raise tagwrite.SeratoStartedError(f"Serato wurde gestartet ({', '.join(running)})")

    return guard


@dataclass
class _SeratoWatch:
    """Repeats the Serato check during a write batch (at most every SERATO_RECHECK_S)."""

    check: ProcessCheck
    override: bool
    checked_at: float = field(default_factory=time.monotonic)
    seen: _SeratoSeen = field(default_factory=_SeratoSeen)

    def started(self) -> str | None:
        """Why writing has to stop now (Serato found or the check failed), or None."""
        if self.override or time.monotonic() - self.checked_at < SERATO_RECHECK_S:
            return None
        self.checked_at = time.monotonic()
        try:
            running = self.check()
        except Exception as exc:
            self.seen.note(None, exc)
            return f"Prüfung, ob Serato läuft, fehlgeschlagen ({exc})"
        if running:
            self.seen.note(list(running), None)
            return f"Serato wurde gestartet ({', '.join(running)})"
        return None


# --------------------------------------------------------------------------- Ctrl+C


class _StopRequest:
    """SIGINT handler: Ctrl+C only asks the run to stop after the current track."""

    def __init__(self) -> None:
        self.requested = False

    def __call__(self, signum: int, frame: object) -> None:
        if not self.requested:
            self.requested = True
            _err("\nAbbruch angefordert: der laufende Track wird noch fertig bearbeitet …")


@contextmanager
def _ctrl_c_between_tracks() -> Iterator[_StopRequest]:
    stop = _StopRequest()
    in_main = threading.current_thread() is threading.main_thread()
    previous = signal.signal(signal.SIGINT, stop) if in_main else None
    try:
        yield stop
    finally:
        if in_main:
            signal.signal(signal.SIGINT, previous)


# --------------------------------------------------------------------------- progress line and output


class _Progress:
    """One status line on a terminal, overwritten with "\\r"; does nothing without a terminal."""

    def __init__(self, stream: TextIO | None = None) -> None:
        self.stream = stream
        self.shown = 0  # terminal columns the status line currently takes

    @classmethod
    def for_console(cls) -> "_Progress":
        """On stderr when it is a terminal, else on stdout when that is one, else silent.

        Silent as well when stdout is a pipe: a pager reading it (more) pages in the same
        console, and a status line on stderr would be drawn into its pages and prompt.
        """
        if _is_pipe(sys.stdout):
            return cls(None)
        for stream in (sys.stderr, sys.stdout):
            try:
                if stream is not None and stream.isatty():
                    return cls(stream)
            except (AttributeError, OSError, ValueError):
                continue
        return cls(None)

    def show(self, text: str) -> None:
        if self.stream is None:
            return
        text = _fit(text, max(self._columns() - 1, 10))  # never fill the last column: the console would wrap
        width = _width(text)
        self._write("\r" + text + " " * max(self.shown - width, 0))
        self.shown = width

    def clear(self) -> None:
        if self.stream is None or not self.shown:
            return
        self._write("\r" + " " * self.shown + "\r")
        self.shown = 0

    def _write(self, text: str) -> None:
        try:
            self.stream.write(text)
            self.stream.flush()
        except (OSError, ValueError):  # the console went away: no status line from now on
            self.stream = None

    def _columns(self) -> int:
        try:
            return os.get_terminal_size(self.stream.fileno()).columns
        except (AttributeError, OSError, ValueError):
            return 80


def _is_pipe(stream: object) -> bool:
    try:
        return stat.S_ISFIFO(os.fstat(stream.fileno()).st_mode)
    except (AttributeError, OSError, ValueError):
        return False


def _width(text: str) -> int:
    """Terminal columns of text: wide (East Asian) characters take two, combining marks none."""
    return sum(0 if unicodedata.combining(c) else 2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


def _fit(text: str, columns: int) -> str:
    """text cut to at most columns terminal columns, ending in "…" when cut."""
    if _width(text) <= columns:
        return text
    kept, used = [], 1  # 1 column for "…"
    for char in text:
        used += _width(char)
        if used > columns:
            break
        kept.append(char)
    return "".join(kept) + "…"


class _Output:
    """stdout that notices when its reader quits (more, head, Select-Object -First).

    After the first failing write the rest of stdout goes to os.devnull and closed is set;
    the commands then stop between tracks or records.
    """

    def __init__(self, progress: _Progress | None = None) -> None:
        self.progress = progress or _Progress()
        self.closed = False

    def lines(self, lines: Sequence[str]) -> bool:
        """Print lines below the status line (wiped first); False when stdout is closed."""
        self.progress.clear()
        if self.closed:
            return False
        try:
            for line in lines:
                print(line)
        except OSError:
            _silence_stdout()
            self.closed = True
        return not self.closed


# --------------------------------------------------------------------------- ledger helpers


class _Journal(LedgerJournal):
    """The run's LedgerJournal; remembers the planned id and whether an append after a file change failed.

    An undo that finds a written track without any cue (the old cues were none, so the file
    holds "the cues from before") records nothing: the user deleted autocue's cues, and the
    entry stays "entfernt" instead of turning into "zurueckgenommen" (cleared is set; zurueck
    reports it as von_dir_geaendert). This also covers an undo whose own ledger event was
    lost after it emptied the file: either way the track is never cued automatically again.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.reset()

    def reset(self) -> None:
        self.planned_id: str | None = None
        self.failed_after_change = False  # written / restored could not be recorded, the file changed
        self.cleared = False  # an undo found the user's deletion of every tool cue (see the class docstring)

    def planned(self, plan: tagwrite.WritePlan, record_path: Path) -> str:
        self.planned_id = super().planned(plan, record_path)
        return self.planned_id

    def written(self, planned_id: str, path: Path) -> None:
        try:
            super().written(planned_id, path)
        except BaseException:
            self.failed_after_change = True
            raise

    def restored(self, record_path: Path, mode: str, kept: Sequence[str]) -> None:
        if mode == RESTORE_ALREADY and self._cleared_by_user(record_path):
            self.cleared = True
            return
        try:
            super().restored(record_path, mode, kept)
        except BaseException:
            self.failed_after_change = mode != RESTORE_ALREADY
            raise

    def _cleared_by_user(self, record_path: Path) -> bool:
        """True when the record's entry was written, never undone, and its file holds no cue now."""
        entry = entry_for_record(self.ledger.entries(resolve=False).values(), record_path)
        if entry is None or entry.restored is not None or entry.status == ENTRY_FAILED:
            return False
        data = _read_record(Path(record_path))
        return data is not None and _file_cues(Path(data["path"])) == ()


@dataclass
class _Memory:
    """What the ledger knew at the start of a run, for the never-twice check (see NEVER TWICE).

    Audio digests are computed only for files whose audio size matches an entry that may
    claim library files or a no_proposal event (as commands.status does), and cached in the
    digest cache of the state folder.
    """

    ledger: Ledger
    paths: set[str]  # normalised current paths of the write entries
    entry_sizes: set[int]  # tolerant audio sizes of the entries that may claim library files
    no_proposal_sizes: set[int]  # tolerant audio sizes of the no_proposal events of library files
    cache: DigestCache = field(default_factory=DigestCache)

    @classmethod
    def of(cls, ledger: Ledger) -> "_Memory":
        """LedgerError / LedgerCorrupt when the ledger cannot be read."""
        entries = ledger.entries(resolve=False).values()
        no_proposal_sizes = set()
        for event in ledger.events():
            if event.event == NO_PROPOSAL and event.origin != ORIGIN_DEMO:
                try:
                    no_proposal_sizes.add(int(event.data["track"]["audio_tolerant"]["size"]))
                except (KeyError, TypeError, ValueError):
                    continue
        return cls(
            ledger,
            {_norm(entry.path) for entry in entries},
            {entry.audio_tolerant[0] for entry in entries if entry.audio_tolerant and entry.can_claim_library(LIBRARY_ROOT)},
            no_proposal_sizes,
        )

    def digests_of(self, path: Path) -> FileDigests:
        """OSError when the file cannot be read."""
        return self.cache.digests(path)

    def digests_if_size(self, path: Path, sizes: set[int]) -> FileDigests | None:
        """The file's digests when its tolerant audio size is one of sizes (a cheap check first), else None."""
        if not sizes:
            return None
        cached = self.cache.get(path)
        if cached is None:
            tag_end, audio_end, _ = audio_bounds(path)
            if audio_end - tag_end not in sizes:
                return None
            cached = self.cache.digests(path)
        return cached if cached.tolerant[0] in sizes else None


@dataclass(frozen=True)
class _Handled:
    """Why a library track gets no cues automatically again."""

    message: str
    ledger_id: str | None


_NEVER_TEXT = {
    corrections.Status.ENTFERNT: "schon bearbeitet: die Cues von autocue wurden gelöscht",
    corrections.Status.ZURUECKGENOMMEN: "schon bearbeitet: die Cues von autocue wurden zurückgenommen",
}
NO_PROPOSAL_TEXT = "schon bearbeitet: das Modell hat hier keine Cues vorgeschlagen"


def _never_twice_applies(status: str) -> bool:
    """The proposal statuses the never-twice check applies to.

    As in commands.status, schon_bearbeitet comes before wartet_auf_serato and hat_cues
    (excluded folders and unreadable files first).
    """
    return status in (predict.OK, predict.NO_GRID, predict.HAS_CUES)


def _in_library(path: str | os.PathLike) -> bool:
    return paths.is_inside(path, LIBRARY_ROOT)


def _norm(path: str | os.PathLike) -> str:
    """Lookup key of a path: absolute, case-folded on Windows, without the \\\\?\\ prefix."""
    return os.path.normcase(os.path.abspath(paths.plain_path(path)))


def _state_dir_text() -> str | None:
    try:
        return str(paths.state_dir())
    except StateError:
        return None


# --------------------------------------------------------------------------- vorschlag


@dataclass
class _Run:
    """What a vorschlag run did so far."""

    writing: bool
    replace: bool
    genre: str | None
    backup_dir: Path
    total: int
    show_all: bool = False
    progress: _Progress = field(default_factory=_Progress)
    bases: dict[Path, Path] = field(default_factory=dict)  # file -> folder argument it was found in
    serato: _SeratoWatch | None = None  # only while writing
    stopped: str | None = None  # why the run stopped early
    counts: Counter = field(default_factory=Counter)
    hidden: Counter = field(default_factory=Counter)  # tracks counted but not listed, by reason
    rows: list[tuple[str, ...]] = field(default_factory=list)
    seen_dirs: set[Path] = field(default_factory=set)
    handled: int = 0
    output: _Output | None = None
    run_id: str | None = None  # the backup folder name (writing runs)
    origin: str = "cli"
    end_rule: str = field(default_factory=lambda: predict.DEFAULT_END_RULE)
    machine: bool = False  # --json / --ergebnis: a program reads the result (files outside the library: ausserhalb)
    again: bool = False  # --erneut
    model_version: str = ""
    journal: _Journal | None = None  # only while writing
    before_replace: Callable[[], None] | None = None
    memory: _Memory | None = None  # None: no ledger at all (a dry run without library files or with --erneut)
    stop_reason: str | None = None  # the document reason of an early stop (commands._common.REASONS)
    missing: set[Path] = field(default_factory=set)  # --dateiliste entries that do not exist
    cap: str | None = None  # "--limit N" / "--max N" when that ended the run
    planned: int = 0  # dry run: tracks that would be written (for --max)
    result: Result | None = None
    json_progress: JsonProgress = field(default_factory=lambda: JsonProgress(False))

    def __post_init__(self) -> None:
        if self.output is None:
            self.output = _Output(self.progress)

    @property
    def failed(self) -> int:
        return self.counts[predict.FAILED]

    @property
    def written(self) -> int:
        """Written tracks, or in a dry run the tracks that would be written (what --max caps)."""
        return self.counts["geschrieben"] if self.writing else self.planned

    def emit(self, lines: Sequence[str]) -> bool:
        """Print lines to stdout below the status line; False (and the run stops) once stdout is closed."""
        if self.output.lines(lines):
            return True
        self.stop(OUTPUT_CLOSED, "ausgabe_geschlossen")
        return False

    def stop(self, why: str, reason: str) -> None:
        """Stop the run after the current track (the first reason counts)."""
        if self.stopped is None:
            self.stopped, self.stop_reason = why, reason


def _cmd_vorschlag(args: argparse.Namespace, check: ProcessCheck) -> int:
    with Result(VORSCHLAG_FORMAT, args, items="files") as result:
        return _vorschlag(args, check, result)
    return result.exit_code  # an exception mapped by commands._common.exit_for ended the block


def _vorschlag(args: argparse.Namespace, check: ProcessCheck, result: Result) -> int:
    end_rule = END_RULES[args.endcues]
    result.set(
        run=None, writing=bool(args.schreiben), origin=args.herkunft, end_rule=end_rule, backup_dir=None, undo=None,
        counts={}, host=state.machine_name(), state_dir=_state_dir_text(), model=_model_doc(args.modell),
        serato=_serato_doc(None, None, checked=False),
    )
    if args.trotz_serato and machine_mode(args):
        return result.fail("aufruffehler", EXIT_USAGE, "--trotz-serato geht nicht zusammen mit --json oder --ergebnis")
    if not args.pfad and args.dateiliste is None:
        return result.fail("aufruffehler", EXIT_USAGE, "autocue vorschlag: Fehler: es fehlt: PFAD (oder --dateiliste DATEI)")
    found, problem = _collect(args.pfad) if args.pfad else ({}, None)
    if problem:
        return result.fail("aufruffehler", EXIT_USAGE, problem)
    missing: set[Path] = set()
    if args.dateiliste is not None:
        listed, missing = _collect_listed(read_dateiliste_entries(args.dateiliste))  # DateilisteError: exit 2
        for file, base in listed.items():
            found.setdefault(file, base)
    files = list(found)
    if args.csv and (problem := _csv_problem(args.csv, files)):
        return result.fail("aufruffehler", EXIT_USAGE, problem)
    if args.schreiben and args.sicherung and (problem := _music_folder_problem("--sicherung", args.sicherung)):
        return result.fail("aufruffehler", EXIT_USAGE, problem)
    _share_cpus_with_training()
    if args.cpu:
        _use_cpu()
    try:
        with ExitStack() as held:
            if args.schreiben:
                if not state.machine_allowed() and (unreadable := trainstate.state_unreadable()):
                    # the setup file could not be read at all: ledger_fehler 6, not "not set up" (7)
                    _not_started(result, files, f"Ledger-Fehler ({unreadable})")
                    return result.fail("ledger_fehler", EXIT_LEDGER, unreadable)
                state.require_machine()  # MachineNotAllowed: exit 7, before anything is read
                try:
                    held.enter_context(locks.write_lock(purpose="vorschlag --schreiben"))
                except locks.LockBusyError as exc:
                    result.set(lock_holder=exc.holder)
                    _not_started(result, files, "ein anderer autocue-Lauf schreibt gerade")
                    return result.fail("sperre_belegt", EXIT_LOCK, str(exc))
                except OSError as exc:  # locks/ cannot be made or opened (also on an allowed machine): exit 6
                    raise StateError(f"Zustandsordner nicht nutzbar (Schreibsperre anlegen): {exc}") from exc
            return _vorschlag_batch(args, check, result, found, files, missing, end_rule)
    except state.MachineNotAllowed:
        _not_started(result, files, "dieser Rechner darf nicht schreiben")
        raise
    except (LedgerError, StateError) as exc:  # mapped to exit 6 by Result
        _not_started(result, files, f"Ledger-Fehler ({exc})")
        raise


def _vorschlag_batch(
    args: argparse.Namespace,
    check: ProcessCheck,
    result: Result,
    found: dict[Path, Path | None],
    files: list[Path],
    missing: set[Path],
    end_rule: str,
) -> int:
    json_progress = JsonProgress.for_args(args)
    progress = _Progress(None) if json_progress.enabled else _Progress.for_console()
    progress.show("Modell wird geladen …")
    try:
        production = predict.load_production(args.modell)
    except predict.ProductionError as exc:
        progress.clear()
        result.set(model={**result.fields["model"], "available": False, "warning": str(exc)})
        _not_started(result, files, "kein Modell")
        return result.fail("kein_modell", EXIT_NO_MODEL, str(exc))
    progress.clear()
    result.set(model=_loaded_model_doc(production))
    if production.warning:
        _err(f"Warnung: {production.warning}")
    output = _Output(progress)
    running, error = _check_serato(check)
    result.set(serato=_serato_doc(running, error))
    if refusal := _serato_refusal(running, error, args.schreiben, args.trotz_serato, output):
        _not_started(result, files, "Serato läuft")
        return result.fail("serato_laeuft", EXIT_SERATO, refusal)
    ledger = Ledger() if args.schreiben or (not args.erneut and any(map(_in_library, files))) else None
    if args.schreiben:
        ledger.check_appendable()  # LedgerError: exit 6, nothing written (also a lost ledger whose mirror is there)
        _require_imported(ledger)  # LedgerError: exit 6 while writes from before the ledger are missing in it
        _persist_open_outcomes(ledger, args.herkunft)  # planned writes of a killed run get their outcome now
    memory = _Memory.of(ledger) if ledger is not None else None  # --erneut skips the check, not the bookkeeping
    taken = _planned_runs(ledger) if args.schreiben else set()
    backup_dir = (args.sicherung or _new_backup_dir(taken, writing=args.schreiben)).resolve()
    if args.schreiben and args.sicherung and (problem := _run_id_problem(ledger, backup_dir)):
        return result.fail("aufruffehler", EXIT_USAGE, problem)
    created_backup_dir = args.schreiben and not backup_dir.exists()
    if args.schreiben and (problem := _backup_dir_problem(backup_dir)):
        return result.fail("aufruffehler", EXIT_USAGE, problem)
    run = _Run(args.schreiben, args.ersetzen, args.genre, backup_dir, len(files), args.alle, progress, found, output=output)
    run.origin, run.end_rule, run.again, run.model_version = args.herkunft, end_rule, args.erneut, production.version
    run.memory, run.missing, run.result, run.json_progress = memory, missing, result, json_progress
    run.machine = machine_mode(args)
    seen = _SeratoSeen()
    if run.writing:
        run.run_id = backup_dir.name
        run.serato = _SeratoWatch(check, args.trotz_serato, seen=seen)
        run.before_replace = _replace_guard(check, args.trotz_serato, seen)
        run.journal = _Journal(
            ledger, run=run.run_id, origin=run.origin, model=model_ref(production, end_rule=end_rule),
            library_root=LIBRARY_ROOT,
        )
        result.set(run=run.run_id)
    listing = "jeder Track wird aufgeführt" if run.show_all else "aufgeführt werden Tracks mit Vorschlag oder Problem (jeden Track zeigen: --alle)"
    all_mp3 = all(f.suffix.lower() == ".mp3" for f in files)
    run.emit([
        _model_line(production),
        f"Cues werden geschrieben, Sicherungen nach {run.backup_dir}" if run.writing
        else "Probelauf: es wird nichts geschrieben (Cues schreiben erst mit --schreiben).",
        f"{_count(len(files), *(('MP3-Datei', 'MP3-Dateien') if all_mp3 else ('Datei', 'Dateien')))} – {listing}",
    ])
    stop_file = StopFile.for_args(args)
    reached = 0
    with _ctrl_c_between_tracks() as stop:
        for number, path in enumerate(files, 1):
            if args.limit and run.counts[predict.OK] >= args.limit:
                run.cap = f"--limit {args.limit}"
                break
            if args.max and run.written >= args.max:
                run.cap = f"--max {args.max}"
                break
            if stop.requested:
                run.stop("Strg+C", "abgebrochen")
            elif stop_file.requested():
                run.stop(STOP_FILE_TEXT, "stopdatei")
            if run.stopped:
                break
            reached = number
            _handle(number, path, production, run, stop)
    _report_moves(production, result, args)
    for path in files[reached:]:
        result.track(_unreached_item(path, run))
    if run.stop_reason == "serato_laeuft" and seen.found:
        result.set(serato=seen.doc())  # what the check that stopped the batch found, not the one before it
    csv_written = None
    if args.csv:
        try:
            _write_csv(args.csv, run.rows)
            csv_written = True
        except OSError as exc:
            _err(f"CSV nicht geschrieben: {_csv_write_problem(exc, args.csv)}")
            csv_written = False
    if created_backup_dir and not any(run.backup_dir.iterdir()):
        run.backup_dir.rmdir()  # nothing was written: leave no empty backup folder behind
    _summarize(run, args.limit, args.csv.resolve() if csv_written else None)
    if run.output.closed and run.writing:
        _report_closed_write_run(run)
    _save_caches(run, ledger)
    result.set(
        counts=dict(Counter(item["status"] for item in result.items)),
        backup_dir=run.backup_dir if run.writing and run.backup_dir.is_dir() else None,
        undo={"run": run.run_id, "command": _undo_command(run)} if _undo_text(run) else None,
    )
    reason, code = _vorschlag_exit(run, csv_written)
    return result.finish(reason, code, message=_vorschlag_message(run, reason))


def _report_moves(production: predict.Production, result: Result, args: argparse.Namespace) -> None:
    """Name every move of the loaded model to the CPU exactly once (stage "fein" F6.8).

    A loaded EnsembleModel collects in notes the note of a component that ran out of graphics memory in
    predict_proba and moved to the CPU (A10; a loaded model has no other notes). Text output: one line per
    move on stderr; document: model.moved (additive like model.named, only when there was a move). With
    --cpu there is no card, so nothing ever moves.
    """
    moved = [vorschlag_move_text(str(note)) for note in (getattr(production.model, "notes", None) or [])]
    if not moved:
        return
    result.set(model={**result.fields["model"], "moved": moved})
    if not getattr(args, "json", False):
        for note in moved:
            _err(f"Hinweis: {note if note.endswith('.') else note + '.'}")


_MOVED_NOTE = re.compile(
    r"(?P<name>[^:]+): Grafikspeicher reichte bei der Bewertung nicht \((?P<reason>.*)\); "
    r"die Komponente hat ab da auf der CPU gerechnet\.?"
)


def vorschlag_move_text(note: str) -> str:
    """The sentence of vorschlag for a component's move note.

    The note comes from the component (models/, unchanged) and speaks of the training's evaluation;
    vorschlag evaluates nothing, it proposes. Same component, same reason, its own words; a note of
    another form stays as it is.
    """
    found = _MOVED_NOTE.fullmatch(note)
    if found is None:
        return note
    return (f"Der Grafikspeicher reichte beim Vorschlagen nicht ({found['reason']}) – der Modellteil "
            f"{found['name']} hat ab da auf der CPU gerechnet")


def _vorschlag_exit(run: _Run, csv_written: bool | None) -> tuple[str, int]:
    if run.stop_reason == "serato_laeuft":
        return run.stop_reason, EXIT_SERATO
    if run.stop_reason == "ledger_fehler":
        return run.stop_reason, EXIT_LEDGER
    if run.stop_reason is not None:
        return run.stop_reason, EXIT_FAILED
    if run.failed or csv_written is False:
        return "fehler", EXIT_FAILED
    return "ok", EXIT_OK


def _vorschlag_message(run: _Run, reason: str) -> str | None:
    if run.stopped:
        return f"Abgebrochen nach {run.handled} von {run.total} Dateien: {run.stopped}."
    if reason == "fehler":
        return f"{_count(run.failed, 'Datei', 'Dateien')} mit Fehler" if run.failed else "CSV nicht geschrieben"
    if run.cap:
        return f"{run.cap} erreicht: {run.handled} von {run.total} Dateien bearbeitet."
    return None


def _save_caches(run: _Run, ledger: Ledger | None) -> None:
    """Mirror the ledger after appends and save the digest cache; failures are warnings only."""
    if ledger is not None and ledger.appended:
        ledger.mirror_now()
    if run.memory is not None:
        try:
            run.memory.cache.save()
        except OSError as exc:
            _err(f"Warnung: Prüfsummen-Cache nicht gespeichert ({exc.strerror or exc})")


def _training_threads() -> int:
    """The CPUs a training run leaves: those the rule of features.cpu_rule() does not take (at least one).

    The rule, not default_workers(): AUTOCUE_THREADS of THIS process (vorschlag --cpu sets it)
    says nothing about the limit the running training run was started with.
    """
    from autocue.features import cpu_rule

    return max(1, (os.cpu_count() or 4) - cpu_rule())


def _share_cpus_with_training() -> int | None:
    """While a training run holds train.lock: compute on the CPU with the CPUs it leaves; their number, else None.

    A training run takes default_workers() processes (features) or threads (fits) for hours,
    on the CPU when there is no card; torch processes that each take every core slow each
    other down nearly to a halt (measured on a test machine, 04.12.2026). The probe is the
    one lernstand uses (locks.FileLock.probe: no .info, no lock file created, nothing kept).
    Then SHARE_ENV is set before the model is loaded (CUDA_VISIBLE_DEVICES -1: the card may
    be full with the run's training; AUTOCUE_THREADS for gbm/endcue, the OpenMP/BLAS variables
    for torch and the native pools loaded later) and the pools loaded already are limited.
    Any failure of the probe leaves everything as it is: it never stops a proposal.
    """
    try:
        if not locks.train_lock(purpose="vorschlag").probe():
            return None
        threads = _training_threads()
    except Exception:  # noqa: BLE001 - see the docstring
        return None
    for name in SHARE_ENV:
        os.environ[name] = "-1" if name == "CUDA_VISIBLE_DEVICES" else str(threads)
    from threadpoolctl import threadpool_limits

    threadpool_limits(threads)
    if "torch" in sys.modules:
        sys.modules["torch"].set_num_threads(threads)
    return threads


def _use_cpu() -> None:
    """--cpu: no GPU for the model and 4 CPU threads (variables already set are kept)."""
    for name, value in CPU_ENV.items():
        os.environ.setdefault(name, value)


def _new_backup_dir(taken: set[str] | frozenset[str] = frozenset(), *, writing: bool = False) -> Path:
    """BACKUPS_DIR/<date-time>, with "-2", "-3", ... when that folder or run id exists: the run id is unique.

    taken: run ids the ledger already knows (a --sicherung folder elsewhere may carry such a
    name). writing: under pytest a write run never uses the real data/backups (StateError,
    exit 6), as paths.state_dir never gives the real state folder there.
    """
    if writing and paths.under_pytest() and _same_folder(BACKUPS_DIR, paths.BACKUPS_DIR):
        raise StateError(f"unter pytest wird {paths.BACKUPS_DIR} nie beschrieben: cli.BACKUPS_DIR umlenken oder --sicherung angeben")
    stem = f"{datetime.now():%Y%m%d-%H%M%S}"
    candidate, n = BACKUPS_DIR / stem, 2
    while candidate.exists() or candidate.name in taken:
        candidate, n = BACKUPS_DIR / f"{stem}-{n}", n + 1
    return candidate


def _same_folder(a: str | os.PathLike, b: str | os.PathLike) -> bool:
    return _norm(a) == _norm(b)


def _planned_runs(ledger: Ledger | None) -> set[str]:
    """The run ids of the ledger's write entries."""
    if ledger is None:
        return set()
    return {entry.planned.run for entry in ledger.entries(resolve=False).values() if entry.planned.run}


def _run_id_problem(ledger: Ledger, backup_dir: Path) -> str | None:
    """Why --sicherung backup_dir cannot start a run: an earlier run of that name kept its backups elsewhere.

    The run id is the folder's name, so two folders of the same name would make one run,
    and "zurueck --lauf" would undo both.
    """
    name, key = backup_dir.name, _norm(backup_dir)
    for entry in ledger.entries(resolve=False).values():
        if entry.planned.run != name or not entry.backup_record:
            continue
        other = Path(paths.plain_path(entry.backup_record)).parent
        if _norm(other) != key:
            return (
                f"--sicherung {backup_dir}: einen Lauf „{name}“ gibt es schon (Sicherungen in {other}); der Ordnername "
                "ist der Name des Laufs für „zurueck --lauf“ – bitte einen Ordner mit anderem Namen wählen"
            )
    return None


def _require_imported(ledger: Ledger) -> None:
    """LedgerError (exit 6) while BACKUPS_DIR holds writes from before the ledger that it does not know yet.

    Until "ledger-import" entered them, never-twice cannot see those writes (a track whose
    tool cues the user deleted would be cued again, an undo would leave no trace the import
    can find). Under pytest the real data/backups is never looked at.
    """
    if paths.under_pytest() and _same_folder(BACKUPS_DIR, paths.BACKUPS_DIR):
        return
    pending = backfill.unimported_records(ledger, BACKUPS_DIR)
    if pending:
        raise LedgerError(
            f"{_count(len(pending), 'früherer Schreibvorgang', 'frühere Schreibvorgänge')} aus {BACKUPS_DIR} "
            f"noch nicht im Ledger – erst „{_command_text('ledger-import')}“ ausführen (sonst wüsste autocue nicht, "
            "welche Tracks es schon bearbeitet hat); nichts geändert"
        )


def _persist_open_outcomes(ledger: Ledger, origin: str) -> None:
    """Give every planned write without outcome (a run was killed mid-write) the outcome its file shows now.

    Contract autocue-ma/1: "the ledger shows a planned write without outcome, which autocue
    resolves on its next run". Decided as ledger.resolve_from_file does: written ->
    "written" (verified "file", or "restore" when a successful undo proved it), failed (the
    file was never replaced) -> "write_failed" (file_unchanged); undecided entries stay open.
    Both carry resolved_from_file true and the dead run's id. Needs the write lock.
    """
    for entry in ledger.entries().values():
        if entry.outcome is not None:
            continue
        if entry.status == ENTRY_WRITTEN:
            ledger.append(
                WRITTEN, origin=origin, run=entry.planned.run, ref=entry.id, file=_file_stat(entry.path),
                verified="restore" if entry.restore_proves_write else "file", resolved_from_file=True,
            )
        elif entry.status == ENTRY_FAILED:
            ledger.append(
                WRITE_FAILED, origin=origin, run=entry.planned.run, ref=entry.id, file_unchanged=True,
                error="Lauf abgebrochen, bevor die Datei ersetzt wurde (beim nächsten Lauf aus der Datei bestimmt)",
                resolved_from_file=True,
            )


def _file_stat(path: str) -> dict[str, int] | None:
    try:
        stat_result = os.stat(paths.plain_path(path))
    except OSError:
        return None
    return {"size": stat_result.st_size, "mtime_ns": stat_result.st_mtime_ns}


def _not_started(result: Result, files: Sequence[Path], why: str) -> None:
    """Every file not listed yet as "nicht_geschrieben": the run was refused before its first track."""
    listed = {item["path"] for item in result.items}
    for path in files:
        if str(path) not in listed:
            result.track({"path": str(path), "status": "nicht_geschrieben", "message": f"nicht bearbeitet: {why}",
                          "genre_cluster": None, "cues": [], "ledger": None})
    result.set(counts=dict(Counter(item["status"] for item in result.items)))


def _model_doc(explicit: Path | None) -> dict[str, Any]:
    """The "model" field before the model is loaded: what the registry names (available: its files exist)."""
    try:
        directory, version, warning = registry.resolve_production_dir(explicit)
    except Exception as exc:  # a broken registry is reported when the model is loaded
        return {"available": False, "version": None, "created": None, "warning": str(exc)}
    if directory is None:  # no model at all (no factory, no own version active)
        from autocue.commands.status import no_model_text

        return {"available": False, "version": None, "created": None, "warning": no_model_text(warning)}
    created = None
    try:
        meta = json.loads((directory / registry.PRODUCTION_FILE).read_text(encoding="utf-8")).get("meta")
        created = meta.get("created") if isinstance(meta, dict) else None
    except (OSError, ValueError, AttributeError):
        pass
    available = (directory / registry.PRODUCTION_FILE).is_file() and (directory / registry.MODEL_SUBPATH).exists()
    model = {
        "available": available, "version": version, "created": None if created is None else str(created),
        "warning": warning,
    }
    named = _named_of(version)
    if named is not None:
        model["named"] = named
    return model


def _named_of(version: str | None) -> dict[str, Any] | None:
    """The contract's model.named of a trained version (its version.json); None for the factory and others."""
    if version is None or not registry.is_version_id(version):
        return None
    try:
        named = registry.read_version(version).named
    except registry.RegistryError:
        return None
    return None if named is None else dict(named)


def _loaded_model_doc(production: predict.Production) -> dict[str, Any]:
    created = production.meta.get("created") if isinstance(production.meta, dict) else None
    model = {
        "available": True, "version": production.version, "created": None if created is None else str(created),
        "warning": production.warning, "path": str(production.path),
    }
    named = _named_of(production.version)
    if named is not None:
        model["named"] = named
    return model


def _collect(paths: Sequence[Path]) -> tuple[dict[Path, Path | None], str | None]:
    """MP3 files of the arguments (folders recursively, sorted), without duplicates, or what is wrong.

    Each resolved file maps to the resolved folder argument it was found in (None for a file argument).
    """
    files: dict[Path, Path | None] = {}
    missing: list[Path] = []
    empty: list[Path] = []
    for path in paths:
        if path.is_dir():
            found = sorted((f for f in path.rglob("*.mp3") if f.is_file()), key=lambda f: str(f).lower())
            base = path.resolve()
            for file in found:
                files.setdefault(file.resolve(), base)
            if not found:
                empty.append(path)
        elif path.is_file():
            files.setdefault(path.resolve(), None)
        else:
            missing.append(path)
    if missing:
        hint = ""
        if any('"' in str(p) for p in missing):  # Windows read a \" at the end of a quoted folder as a quote
            hint = (
                ' – Hinweis: einen Ordner in Anführungszeichen ohne abschließenden \\ angeben ("C:\\Musik" statt '
                '"C:\\Musik\\"), sonst hängt Windows die folgenden Angaben an den Pfad an'
            )
        return {}, "Nicht gefunden: " + ", ".join(str(p) for p in missing) + hint
    if empty:
        return {}, "Keine MP3-Dateien in: " + ", ".join(str(p) for p in empty)
    return files, None


def _collect_listed(entries: Sequence[ListedFile]) -> tuple[dict[Path, Path | None], set[Path]]:
    """The files of --dateiliste entries in list order (folders as in _collect) and the entries that do not exist.

    A missing entry is not a usage error: it becomes a failed item of its own.
    """
    files: dict[Path, Path | None] = {}
    missing: set[Path] = set()
    for entry in entries:
        path = entry.path
        if path.is_dir():
            base = path.resolve()
            for file in sorted((f for f in path.rglob("*.mp3") if f.is_file()), key=lambda f: str(f).lower()):
                files.setdefault(file.resolve(), base)
        elif path.is_file():
            files.setdefault(path.resolve(), None)
        else:
            absolute = Path(os.path.abspath(path))
            files.setdefault(absolute, None)
            missing.add(absolute)
    return files, missing


def _music_folders() -> list[Path]:
    """paths.music_folders for this module's LIBRARY_ROOT: only --schreiben writes there (tests patch the copy)."""
    return paths.music_folders(LIBRARY_ROOT)


def _music_folder_problem(option: str, target: Path) -> str | None:
    """Why option must not write target: it lies in the music folder."""
    resolved = target.resolve()
    folder = next((f for f in _music_folders() if resolved.is_relative_to(f)), None)
    if folder is None:
        return None
    return (
        f"{option} {target} liegt im Musikordner {folder}; dort ändert autocue nur Cues (mit --schreiben) "
        "und legt keine Dateien an – bitte einen Ort außerhalb wählen"
    )


def _csv_problem(target: Path, files: list[Path]) -> str | None:
    """Why --csv must not write target: only a new .csv file or one this tool wrote is overwritten."""
    if target.suffix.lower() != ".csv":
        return f"--csv braucht einen Dateinamen mit der Endung .csv, nicht {target}"
    if problem := _music_folder_problem("--csv", target):
        return problem
    if target.resolve() in files:
        return f"--csv {target} ist eine der zu bearbeitenden Dateien"
    if not target.exists():
        return None
    try:
        with target.open(encoding="utf-8-sig", newline="") as fh:
            first_line = fh.readline().rstrip("\r\n")
    except (OSError, UnicodeDecodeError):
        first_line = None
    if first_line != ";".join(CSV_HEADER):
        return f"{target} gibt es schon und ist keine CSV von autocue – bitte einen anderen Namen wählen"
    try:
        with target.open("r+b"):  # opened for writing and closed again, nothing written
            pass
    except OSError as exc:
        return f"--csv: {_csv_write_problem(exc, target)}"
    return None


def _csv_write_problem(exc: OSError, target: Path) -> str:
    if isinstance(exc, PermissionError):
        return f"{target} ist schreibgeschützt oder in einem anderen Programm geöffnet (z. B. Excel) – bitte dort schließen"
    return f"{target}: {exc.strerror or exc}"


def _backup_dir_problem(backup_dir: Path) -> str | None:
    """Create the backup folder and try to write into it once, before any track is touched."""
    probe = backup_dir / ".autocue-probe"
    try:
        backup_dir.mkdir(parents=True, exist_ok=True)
        probe.write_bytes(b"")
        probe.unlink()
    except OSError as exc:
        return f"Sicherungsordner nicht beschreibbar: {backup_dir} ({exc.strerror or exc}) – nichts geändert"
    return None


def _handle(number: int, path: Path, production: predict.Production, run: _Run, stop: _StopRequest) -> None:
    _report_leftovers(path.parent, run)
    header = f"[{number}/{run.total}] {_display(path, run.bases.get(path))}"
    run.progress.show(header)
    run.json_progress.progress(number, run.total, path)
    proposal = _propose(path, production, run)
    status, message = proposal.status, _message(proposal)
    ledger_id = None
    if status == predict.FAILED and stop.requested:  # a Ctrl+C reaches ffmpeg as well
        status, message = STOPPED, "durch Strg+C abgebrochen, nichts geschrieben"
        run.stop("Strg+C", "abgebrochen")
    if _never_twice_applies(status) and (handled := _already_handled(path, proposal, run)) is not None:
        status, message, ledger_id = ALREADY, handled.message, handled.ledger_id
    plan = None
    if status == predict.OK and proposal.proposed:
        try:
            plan = tagwrite.plan_write(
                proposal.path, [(c.pos_ms, c.name) for c in proposal.proposed],
                replace_existing=run.replace, expected_grid=proposal.grid,
            )
        except tagwrite.ExistingCuesError:
            status, message = predict.HAS_CUES, "hat schon Cues in Serato Markers_"
        except (tagwrite.TagWriteError, ValueError) as exc:
            status, message = predict.FAILED, f"Schreiben {'abgelehnt' if run.writing else 'würde abgelehnt'}: {exc}"
        except Exception as exc:  # one failing track must not stop the batch
            status, message = predict.FAILED, _describe(exc, path)
    if plan is not None:
        lines = [header, *_cue_lines(proposal)]
        if not run.writing:
            status, message = predict.OK, _planned_text(proposal)
            run.emit([*lines, f"  {message}"])
            run.planned += 1
        elif not run.emit(lines):  # nobody sees this proposal any more: do not write it
            status, message = STOPPED, f"nicht geschrieben: {OUTPUT_CLOSED}"
        else:
            status, message, ledger_id = _write(plan, proposal, run)
            run.emit([f"  {_status_text(status, message)}"])
    elif status == predict.FAILED and proposal.proposed:  # the write was refused: still show the proposal
        run.emit([header, *_cue_lines(proposal), f"  {_status_text(status, message)}"])
    else:
        if status == predict.OK and not proposal.proposed:
            ledger_id = _record_no_proposal(path, proposal, run)
        lines = [f"{header}  –  {_status_text(status, message)}"]
        if (reason := _hidden_reason(status, proposal, run)) is not None:
            run.hidden[reason] += 1
        else:
            run.emit(lines)
    if (check := _grid_check_of(proposal, status, run)) is not None and check.state == "abweichung":
        run.emit([f"  {_grid_text(check)}"])
    if status == predict.NO_GRID and proposal.existing:
        run.counts["kein_grid_mit_cues"] += 1
    count = "leer" if status == predict.OK and not proposal.proposed else status
    run.counts[count] += 1
    if status != STOPPED:
        run.handled += 1
    run.rows += _csv_rows(proposal, status, message)
    item = _item(proposal, status, message, run, ledger_id)
    if run.result is not None:
        run.result.track(item)
    run.json_progress.track(path, item["status"])


def _propose(path: Path, production: predict.Production, run: _Run) -> predict.Proposal:
    """The proposal of one file; a missing --dateiliste entry and a file outside the library get none.

    Outside the library: in a run for a program (--json / --ergebnis, or --herkunft
    musicautomate) such a file is "ausserhalb", never proposed or written (contract
    autocue-ma/1); a plain command line run handles it as before (demo copies, tests).
    """
    if path in run.missing:
        return predict.Proposal(path, predict.FAILED, "Datei nicht gefunden")
    if (run.origin == ORIGIN_MUSICAUTOMATE or run.machine) and not _in_library(path):
        return predict.Proposal(path, OUTSIDE, _outside_text())
    return predict.propose_file(
        production, path, replace_existing=run.replace, genre=run.genre, end_rule=run.end_rule, grid_check=True
    )


def _already_handled(path: Path, proposal: predict.Proposal, run: _Run) -> _Handled | None:
    """Why this library track gets no cues automatically again (see NEVER TWICE), or None.

    The rule of commands.status (state schon_bearbeitet), so both commands always agree:
    the newest write entry at the path counts, for a track without cues else the newest one
    of the same audio whose file is gone (the track was moved or renamed); its status now
    (corrections.classify) entfernt or zurueckgenommen means handled. A track without cues
    is also handled when the current model version had no proposal for its audio. Reads
    the file only when the ledger knows something that could apply.
    """
    memory = run.memory
    if memory is None or run.again or not _in_library(path):
        return None
    no_cues = not proposal.existing
    try:
        entry = memory.ledger.entry_for_path(path) if _norm(path) in memory.paths else None
        if entry is None and no_cues:
            entry = _moved_entry(memory, path)
        # a track with cues can only be "zurueckgenommen": no file read for the others
        if entry is not None and (no_cues or entry.restored is not None):
            record = predict.scan_file(path, LIBRARY_ROOT, run.genre)
            status = corrections.classify(entry, record, memory.digests_of(path), path=str(path)).status
            if status in _NEVER_TEXT:
                return _Handled(_NEVER_TEXT[status], entry.id)
        if no_cues and (digests := memory.digests_if_size(path, memory.no_proposal_sizes)) is not None:
            if memory.ledger.no_proposal_for(digests.tolerant, run.model_version, library_root=LIBRARY_ROOT):
                return _Handled(NO_PROPOSAL_TEXT, None)
    except OSError:  # the file cannot be read now: the write itself will report it
        return None
    return None


def _moved_entry(memory: _Memory, path: Path) -> WriteEntry | None:
    """The newest entry of the same audio whose file is gone from its path (it moved here)."""
    digests = memory.digests_if_size(path, memory.entry_sizes)
    if digests is None:
        return None
    key = _norm(path)
    gone = [
        entry for entry in memory.ledger.entries_by_tolerant(digests.tolerant, library_root=LIBRARY_ROOT)
        if _norm(entry.path) != key and not os.path.exists(entry.path)
    ]
    return gone[-1] if gone else None


def _record_no_proposal(path: Path, proposal: predict.Proposal, run: _Run) -> str | None:
    """Append "no_proposal" for a library track without cues (writing runs); its event id, or None."""
    if run.journal is None or proposal.existing or not _in_library(path):
        return None
    ledger = run.journal.ledger
    try:
        tolerant = run.memory.digests_of(path).tolerant if run.memory is not None else None
        if tolerant is not None and ledger.no_proposal_for(tolerant, run.model_version, library_root=LIBRARY_ROOT):
            return None
        event = run.journal.no_proposal(path, features_source=proposal.features_source, genre_cluster=proposal.genre_cluster)
    except OSError:
        return None
    except (LedgerError, StateError) as exc:
        run.stop(f"Ledger-Fehler ({exc})", "ledger_fehler")
        return None
    return event.id


def _message(proposal: predict.Proposal) -> str:
    """The German text for a proposal's status (counted cues instead of "Cue(s)")."""
    if proposal.status == predict.HAS_CUES:
        return f"hat schon {_count(len(proposal.existing), 'Cue', 'Cues')}"
    if proposal.status == predict.NO_GRID:
        existing = f" (hat schon {_count(len(proposal.existing), 'Cue', 'Cues')})" if proposal.existing else ""
        return NO_GRID_TEXT + existing
    if proposal.status == predict.FAILED and _ACCESS_DENIED.search(proposal.message):
        return LOCKED_TEXT  # predict reports it as "keine lesbare MP3-Datei ([Errno 13] Permission denied: ...)"
    return proposal.message


def _hidden_reason(status: str, proposal: predict.Proposal, run: _Run) -> str | None:
    """Why a track is only counted, not listed (None: list it); --alle lists every track."""
    if run.show_all:
        return None
    if status == predict.HAS_CUES:
        return "hat_cues"
    if status == predict.EXCLUDED:
        return predict.EXCLUDED  # excluded folder: nothing to do there
    if status == ALREADY:
        return ALREADY  # handled before: the user's decision stands
    if status == predict.NO_GRID and proposal.existing and not run.replace:
        return "kein_grid_mit_cues"  # it would be skipped for its cues anyway
    return None


def _planned_text(proposal: predict.Proposal) -> str:
    n_cues = _count(len(proposal.proposed), "Cue", "Cues")
    replaced = f" und {len(proposal.existing)} vorhandene ersetzen" if proposal.existing else ""
    return f"würde {n_cues} schreiben{replaced}"


def _write(plan: tagwrite.WritePlan, proposal: predict.Proposal, run: _Run) -> tuple[str, str, str | None]:
    """Apply a planned write (after the Serato recheck); returns status, message and ledger id, never raises."""
    if run.serato and (reason := run.serato.started()):
        run.stop(reason, "serato_laeuft")
        return STOPPED, f"nicht geschrieben: {reason}", None
    journal = run.journal
    journal.reset()
    journal.bind(
        proposal.path,
        cues_meta=[
            {"pos_ms": int(c.pos_ms), "bar": None if c.bar is None else int(c.bar),
             "score": None if c.score is None else float(c.score)}
            for c in proposal.proposed
        ],
        features_source=proposal.features_source,
        genre_cluster=proposal.genre_cluster,
        decode=proposal.decode_params,
    )
    try:
        record = tagwrite.apply_write(plan, run.backup_dir, journal=journal, before_replace=run.before_replace, run=run.run_id)
    except tagwrite.SeratoStartedError as exc:  # the file is unchanged, the ledger has write_failed
        run.stop(str(exc), "serato_laeuft")
        return STOPPED, f"nicht geschrieben: {exc}", journal.planned_id
    except (LedgerError, StateError) as exc:
        run.stop(f"Ledger-Fehler ({exc})", "ledger_fehler")
        if journal.failed_after_change:  # written and verified; only the ledger's "written" is missing
            run.counts["geschrieben"] += 1
            return predict.OK, f"geschrieben und geprüft, aber nicht im Ledger eingetragen ({exc})", journal.planned_id
        return STOPPED, f"nicht geschrieben: Ledger-Fehler ({exc})", None
    except Exception as exc:  # one failing track must not stop the batch
        return predict.FAILED, _describe(exc, proposal.path), journal.planned_id
    run.counts["geschrieben"] += 1
    replaced = f", {len(proposal.existing)} vorhandene ersetzt" if proposal.existing else ""
    message = f"geschrieben und geprüft: {_count(len(plan.cues), 'Cue', 'Cues')}{replaced} (Sicherung {record.name})"
    return predict.OK, message, journal.planned_id


def _describe(exc: Exception, path: Path) -> str:
    """German text for an exception while handling path; names the file when another one failed."""
    other = _other_file(exc, path)
    if isinstance(exc, PermissionError):
        if other:
            return f"kein Schreibzugriff auf {other} – nichts geändert"
        return "Datei ist schreibgeschützt oder in einem anderen Programm geöffnet – nichts geändert"
    if isinstance(exc, tagwrite.VerificationError):
        return f"Prüfung nach dem Schreiben fehlgeschlagen, Original zurückgeschrieben: {exc}"
    if isinstance(exc, tagwrite.RollbackError):
        return f"SCHWERWIEGEND: {exc} – die Sicherung bleibt im Sicherungsordner"
    if isinstance(exc, OSError):
        return f"Dateifehler{f' ({other})' if other else ''}: {exc.strerror or exc}"
    return str(exc) or type(exc).__name__


def _other_file(exc: Exception, path: Path) -> str | None:
    """The file an OSError names when it is neither path nor a temporary file next to it."""
    if not isinstance(exc, OSError) or not exc.filename:
        return None
    failed = Path(exc.filename)
    return None if failed == path or failed.parent == path.parent else str(failed)


def _report_leftovers(directory: Path, run: _Run) -> None:
    if directory in run.seen_dirs:
        return
    run.seen_dirs.add(directory)
    for leftover in sorted(directory.glob(LEFTOVER_PATTERN)):
        run.counts["reste"] += 1
        run.emit([f"Achtung: Rest eines abgebrochenen Schreibvorgangs (nicht gelöscht, bitte prüfen): {leftover}"])


def _cue_lines(proposal: predict.Proposal) -> list[str]:
    source = "Cache" if proposal.features_source == "cache" else "Audio"
    n_cues = _count(len(proposal.proposed), "Cue", "Cues")
    cluster = proposal.genre_cluster
    lines = [f"  Vorschlag: {n_cues} (Features aus {source}, Genre-Gruppe {cluster}; Takte ab 1 wie in Serato)"]
    for slot, cue in enumerate(proposal.proposed, 1):
        bar = "–" if cue.bar is None else str(cue.bar + 1)  # people count bars from 1; JSON, CSV and ledger from 0
        score = f"Score {_score(cue)}" if cue.score is not None else ""
        lines.append(f"    Cue {slot}  Takt {bar:>4}  {_time(cue.pos_ms):>9}  {cue.name or '(ohne Name)':<11}  {score}".rstrip())
    return lines


def _grid_text(check: Any) -> str:
    """The console line of a grid deviation (contract 9; from_bar counts from 0, people from 1)."""
    return (f"Raster passt etwa ab Takt {check.from_bar + 1} nicht zum Audio (Sicherheit {check.confidence})"
            " – in Serato prüfen")


def _status_text(status: str, message: str) -> str:
    if status in (predict.NO_GRID, OUTSIDE):
        return f"übersprungen: {message}"
    if status == predict.HAS_CUES:
        return f"übersprungen: {message} (ersetzen mit --ersetzen)"
    if status == ALREADY:
        return f"übersprungen: {message} (trotzdem: --erneut)"
    if status == predict.EXCLUDED:
        return f"ausgeschlossen: {message}"
    if status == predict.FAILED:
        return f"Fehler: {message}"
    return message


# --------------------------------------------------------------------------- vorschlag: result document

def _item_status(status: str) -> str:
    """The contract's item status of a track status other than predict.OK."""
    return {
        predict.NO_GRID: "wartet_auf_serato",
        predict.HAS_CUES: "hat_cues",
        predict.EXCLUDED: "ausgeschlossen",
        predict.FAILED: "fehler",
        STOPPED: "nicht_geschrieben",
        ALREADY: "schon_bearbeitet",
        OUTSIDE: "ausserhalb",
    }[status]


def _item_status_of(proposal: predict.Proposal, status: str, run: _Run) -> str:
    """The contract's item status of a handled track."""
    if status == predict.OK:
        return ("geschrieben" if run.writing else "vorschlag") if proposal.proposed else "kein_vorschlag"
    return _item_status(status)


def _grid_check_of(proposal: predict.Proposal, status: str, run: _Run) -> Any:
    """The grid check a track reports (contract 9: items with a computed proposal), or None."""
    return proposal.grid_check if _item_status_of(proposal, status, run) in GRID_STATES else None


def _item(proposal: predict.Proposal, status: str, message: str, run: _Run, ledger_id: str | None) -> dict[str, Any]:
    """One "files" item of the vorschlag document (contract autocue-ma/1; grid_check: section 9)."""
    item = {
        "path": str(proposal.path),
        "status": _item_status_of(proposal, status, run),
        "message": message,
        "genre_cluster": proposal.genre_cluster,
        "cues": [] if status == ALREADY else _cue_items(proposal.proposed),
        "ledger": ledger_id,
    }
    if (check := _grid_check_of(proposal, status, run)) is not None:
        item["grid_check"] = check.as_dict()
    return item


def _cue_items(cues: Sequence[PredCue]) -> list[dict[str, Any]]:
    """Cues as the document lists them: slot as in Serato (1-8), bar, ms, name, score."""
    return [
        {
            "slot": slot, "bar": None if cue.bar is None else int(cue.bar), "ms": int(round(float(cue.pos_ms))),
            "name": cue.name, "score": None if cue.score is None else round(float(cue.score), 4),
        }
        for slot, cue in enumerate(cues, 1)
    ]


def _unreached_item(path: Path, run: _Run) -> dict[str, Any]:
    """The item of a file the run did not get to (stopped before it, or --limit / --max reached)."""
    why = f"{run.cap} erreicht" if run.cap else f"Lauf angehalten: {run.stopped}"
    return {"path": str(path), "status": "nicht_geschrieben", "message": f"nicht bearbeitet: {why}",
            "genre_cluster": None, "cues": [], "ledger": None}


# --------------------------------------------------------------------------- vorschlag: summary


def _summarize(run: _Run, limit: int | None, csv_path: Path | None) -> None:
    """The closing summary; csv_path: the CSV that was written. The undo command comes last."""
    counts = run.counts
    lines = [""]
    if run.stopped:
        lines.append(f"Abgebrochen nach {run.handled} von {run.total} Dateien: {run.stopped}.")
    elif run.handled < run.total:
        lines.append(f"{run.cap or f'--limit {limit}'} erreicht: {run.handled} von {run.total} Dateien bearbeitet.")
    rows = [(counts[predict.OK], "mit Vorschlag")]
    if counts["leer"]:
        rows.append((counts["leer"], "ohne Vorschlag (das Modell schlägt keine Cues vor)"))
    if counts[predict.NO_GRID]:
        n_cues = counts["kein_grid_mit_cues"]
        with_cues = f"; davon {n_cues} mit vorhandenen Cues" if n_cues else ""
        rows.append((counts[predict.NO_GRID], f"ohne Beatgrid (erst in Serato analysieren{with_cues})"))
    if counts[predict.HAS_CUES]:
        rows.append((counts[predict.HAS_CUES], "mit vorhandenen Cues übersprungen (bearbeiten nur mit --ersetzen)"))
    if counts[ALREADY]:
        rows.append((counts[ALREADY], "schon bearbeitet (werden nicht noch einmal vorgeschlagen; trotzdem: --erneut)"))
    if counts[OUTSIDE]:
        outside = (f"außerhalb der Bibliothek (nie geschrieben; Bibliothek: {LIBRARY_ROOT})" if LIBRARY_ROOT is not None
                   else f"nicht geschrieben: {NO_LIBRARY_TEXT}")
        rows.append((counts[OUTSIDE], outside))
    if counts[predict.EXCLUDED]:
        rows.append((counts[predict.EXCLUDED], f"ausgeschlossen (nie bearbeitete Ordner: {_excluded_folders()})"))
    rows.append((counts[predict.FAILED], "Fehler"))
    if run.writing:
        rows.append((counts["geschrieben"], "geschrieben und geprüft"))
    width = len(str(max(n for n, _ in rows)))
    lines.append(f"Zusammenfassung: {_count(run.handled, 'Datei', 'Dateien')}")
    lines += [f"  {n:>{width}} {label}" for n, label in rows]
    reasons = (
        ("hat_cues", "mit vorhandenen Cues"),
        ("kein_grid_mit_cues", "ohne Beatgrid mit vorhandenen Cues"),
        (ALREADY, "schon bearbeitet"),
        (predict.EXCLUDED, _from_excluded_folders()),
    )
    hidden = [f"{run.hidden[key]} {text}" for key, text in reasons if run.hidden[key]]
    if hidden:
        also = ", alle stehen in der CSV" if csv_path else ""
        lines.append(f"Nicht einzeln aufgeführt: {', '.join(hidden)} (jeden Track zeigen: --alle{also}).")
    if counts["reste"]:
        lines.append(f"Achtung: {counts['reste']} Reste abgebrochener Schreibvorgänge gefunden (siehe oben).")
    if not run.writing:
        lines.append("Probelauf: keine Audiodatei wurde verändert.")
    if csv_path:
        lines.append(f"CSV geschrieben: {csv_path}")
    if undo := _undo_text(run):
        lines.append(undo)
    run.output.lines(lines)


def _excluded_folders() -> str:
    """The excluded genre folders of this computer as the user reads them: "samples"."""
    return ", ".join(excluded_folders())


def _from_excluded_folders() -> str:
    """"aus dem ausgeschlossenen Ordner samples" (plural with more folders), after a count."""
    if len(excluded_folders()) == 1:
        return f"aus dem ausgeschlossenen Ordner {_excluded_folders()}"
    return f"aus den ausgeschlossenen Ordnern {_excluded_folders()}"


def _in_excluded_folders() -> str:
    """"im ausgeschlossenen Ordner (samples)" (plural with more folders)."""
    if len(excluded_folders()) == 1:
        return f"im ausgeschlossenen Ordner ({_excluded_folders()})"
    return f"in den ausgeschlossenen Ordnern ({_excluded_folders()})"


def _undo_command(run: _Run) -> str:
    """The command that takes the run back: zurueck --lauf <run id>."""
    return f"{_command_text('zurueck')} --lauf {_quoted(run.run_id or '')}"


def _undo_text(run: _Run) -> str | None:
    if run.writing and run.backup_dir.is_dir() and any(run.backup_dir.glob("*.json")):  # also after a failed rollback
        return f"Rückgängig machen: {_undo_command(run)}"
    return None


def _quoted(text: str) -> str:
    """text as one command-line argument for cmd and PowerShell."""
    return f'"{text}"' if not text or re.search(r"[\s&|<>^;,()'\"]", text) else text


def _report_closed_write_run(run: _Run) -> None:
    """stdout went away during a write run: what was written and how to undo it, on stderr."""
    written = run.counts["geschrieben"]
    done = f"{_count(written, 'Datei', 'Dateien')} geschrieben und geprüft" if written else "nichts geschrieben"
    where = "alle bearbeitet" if run.handled == run.total else "Lauf angehalten"
    _err(f"{OUTPUT_CLOSED} – {run.handled} von {run.total} Dateien, {where}; {done}.")
    if undo := _undo_text(run):
        _err(undo)


def _csv_rows(proposal: predict.Proposal, status: str, message: str) -> list[tuple[str, ...]]:
    path = str(proposal.path)
    if not proposal.proposed:
        return [(path, status, "", "", "", "", "", message)]
    return [
        (path, status, str(slot), "" if cue.bar is None else str(cue.bar), _time(cue.pos_ms), cue.name, _score(cue, 4), message)
        for slot, cue in enumerate(proposal.proposed, 1)
    ]


def _write_csv(path: Path, rows: list[tuple[str, ...]]) -> None:
    """Semicolons and UTF-8 with BOM, so that German Excel opens the file as it is.

    A path with a lone surrogate (autocue.surrogates) cannot be UTF-8: it is written with the
    character as the text "\\udXXX" (backslashreplace). The file is for reading; the ledger
    holds the exact path.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", errors="backslashreplace", newline="") as fh:
        writer = csv.writer(fh, delimiter=";")
        writer.writerow(CSV_HEADER)
        writer.writerows(rows)


def _model_line(production: predict.Production) -> str:
    created = _date_text(production.meta.get("created")) if isinstance(production.meta, dict) else None
    return f"Modell: {production.path}" + (f" (erstellt {created})" if created else "")


NO_LIBRARY_TEXT = "keine Bibliothek eingerichtet (in MusicAutomate: Auto-Cue einrichten)"


def _outside_text() -> str:
    """Why a file outside the library gets no proposal (never written there; without a library: not yet)."""
    if LIBRARY_ROOT is None:
        return f"{NO_LIBRARY_TEXT} – wird nicht geschrieben"
    return f"liegt nicht in der Bibliothek {LIBRARY_ROOT} – wird nie geschrieben"


def _library_text(*, example: bool = False) -> str:
    """LIBRARY_ROOT for German texts; without a library a note (example: a placeholder folder for the help)."""
    if LIBRARY_ROOT is not None:
        return str(LIBRARY_ROOT)
    return "D:\\Musik\\Library" if example else "keine (nicht eingerichtet)"


def _command_text(command: str) -> str:
    """How to call a command: through the launcher from any folder, else python -m in the project folder."""
    if LAUNCHER.is_file():
        launcher = f'"{LAUNCHER}"' if " " in str(LAUNCHER) else str(LAUNCHER)
        return f"{launcher} {command}"
    return f"(im Ordner {PROJECT_ROOT}) python -m autocue {command}"


def _count(n: int, singular: str, plural: str) -> str:
    return f"{n} {singular if n == 1 else plural}"


def _time(pos_ms: int) -> str:
    """m:ss.mmm"""
    minutes, rest = divmod(int(pos_ms), 60_000)
    return f"{minutes}:{rest // 1000:02d}.{rest % 1000:03d}"


def _score(cue: PredCue, digits: int = 2) -> str:
    return "" if cue.score is None else f"{cue.score:.{digits}f}".replace(".", ",")


def _display(path: Path, base: Path | None = None) -> str:
    """Library files relative to the library, others relative to the folder holding the folder argument."""
    if LIBRARY_ROOT is not None and path.is_relative_to(LIBRARY_ROOT):
        return path.relative_to(LIBRARY_ROOT).as_posix()
    if base is not None and path.is_relative_to(base.parent):
        return path.relative_to(base.parent).as_posix()
    return str(path)


# --------------------------------------------------------------------------- zurueck

# result keys of one record -> the contract's "result" values
_RESULT_OF = {
    "identisch": "identisch", "teilweise": "cues_zurueck", "cue_level": "cues_zurueck", "schon": "schon",
    "von_dir": "von_dir_geaendert", "fehler": "fehler",
}
_RESULTS = ("cues_zurueck", "identisch", "schon", "von_dir_geaendert", "fehler")
CHANGED_BY_USER_TEXT = "von dir geändert – bleibt so (die Cues sind nicht mehr die von autocue)"
CLEARED_BY_USER_TEXT = "von dir geändert – bleibt so (alle Cues von autocue hast du gelöscht)"


@dataclass(frozen=True)
class _Restored:
    """What zurueck did with one backup record: its result key and its document item."""

    key: str
    item: dict[str, Any]


@dataclass(frozen=True)
class _Targets:
    """The backup records a zurueck run restores (newest first) and how to name the run."""

    records: list[Path]
    run: str | None  # the run id of --lauf, the folder name of a SICHERUNG, None for --datei
    resume: str  # the arguments that start the same zurueck again
    unlisted: int = 0  # --lauf: records of BACKUPS_DIR/<run> that no ledger entry names (among records)


def _cmd_zurueck(args: argparse.Namespace, check: ProcessCheck) -> int:
    with Result(ZURUECK_FORMAT, args, items="files") as result:
        return _zurueck(args, check, result)
    return result.exit_code  # an exception mapped by commands._common.exit_for ended the block


def _zurueck(args: argparse.Namespace, check: ProcessCheck, result: Result) -> int:
    result.set(run=None, counts={key: 0 for key in _RESULTS}, host=state.machine_name(), state_dir=_state_dir_text(),
               serato=_serato_doc(None, None, checked=False))
    if args.trotz_serato and machine_mode(args):
        return result.fail("aufruffehler", EXIT_USAGE, "--trotz-serato geht nicht zusammen mit --json oder --ergebnis")
    if args.sicherung is None and args.lauf is None and args.datei is None:
        return result.fail(
            "aufruffehler", EXIT_USAGE, "autocue zurueck: Fehler: es fehlt: SICHERUNG (oder --lauf RUN oder --datei PFAD)"
        )
    if not state.machine_allowed() and (unreadable := trainstate.state_unreadable()):
        # the setup file could not be read at all: ledger_fehler 6, not "not set up" (7) - as vorschlag --schreiben
        return result.fail("ledger_fehler", EXIT_LEDGER, unreadable)
    state.require_machine()  # MachineNotAllowed: exit 7, before anything is read
    with ExitStack() as held:
        try:
            held.enter_context(locks.write_lock(purpose="zurueck"))
        except locks.LockBusyError as exc:
            result.set(lock_holder=exc.holder)
            return result.fail("sperre_belegt", EXIT_LOCK, str(exc))
        except OSError as exc:  # locks/ cannot be made or opened (also on an allowed machine): exit 6
            raise StateError(f"Zustandsordner nicht nutzbar (Schreibsperre anlegen): {exc}") from exc
        ledger = Ledger()
        targets, problem = _restore_targets(args, ledger)
        if problem:
            return result.fail("aufruffehler", EXIT_USAGE, problem)
        result.set(run=targets.run)
        output = _Output()
        running, error = _check_serato(check)
        result.set(serato=_serato_doc(running, error))
        if refusal := _serato_refusal(running, error, True, args.trotz_serato, output):
            return result.fail("serato_laeuft", EXIT_SERATO, refusal)
        ledger.check_appendable()  # LedgerError: exit 6, nothing restored (also a lost ledger whose mirror is there)
        _require_imported(ledger)  # LedgerError: exit 6 while writes from before the ledger are missing in it
        _persist_open_outcomes(ledger, args.herkunft)  # planned writes of a killed run get their outcome now
        if targets.unlisted:
            output.lines([f"Hinweis: dazu aus dem Sicherungsordner des Laufs "
                          f"{_count(targets.unlisted, 'Sicherung', 'Sicherungen')} ohne Ledger-Eintrag."])
        journal = _Journal(ledger, run=targets.run or "zurueck", origin=args.herkunft, model=UNKNOWN_MODEL,
                           library_root=LIBRARY_ROOT)
        return _zurueck_batch(args, check, result, targets, output, journal)


def _zurueck_batch(
    args: argparse.Namespace, check: ProcessCheck, result: Result, targets: _Targets, output: _Output, journal: _Journal
) -> int:
    records = targets.records
    json_progress = JsonProgress.for_args(args)
    stop_file = StopFile.for_args(args)
    seen = _SeratoSeen()
    guard = _replace_guard(check, args.trotz_serato, seen)
    counts: Counter = Counter()
    serato = _SeratoWatch(check, args.trotz_serato, seen=seen)
    stopped = stop_reason = None
    with _ctrl_c_between_tracks() as stop:
        for number, record in enumerate(records, 1):
            if stop.requested:
                stopped, stop_reason = "Strg+C", "abgebrochen"
            elif stop_file.requested():
                stopped, stop_reason = STOP_FILE_TEXT, "stopdatei"
            elif reason := serato.started():
                stopped, stop_reason = reason, "serato_laeuft"
            if stopped:
                break
            data = _read_record(record)
            json_progress.progress(number, len(records), Path(data["path"]) if data else record)  # the track, as vorschlag
            try:
                restored = _restore_one(record, output, journal, guard)
            except tagwrite.SeratoStartedError as exc:  # nothing changed in this file
                output.lines([f"  nicht wiederhergestellt: {exc}"])
                stopped, stop_reason = str(exc), "serato_laeuft"
                break
            except (LedgerError, StateError) as exc:
                restored = _ledger_failure(record, journal, exc, output)
                stopped, stop_reason = f"Ledger-Fehler ({exc})", "ledger_fehler"
                if restored is None:
                    break
            if restored is None:  # nobody sees the output any more: stop before this record
                stopped, stop_reason = OUTPUT_CLOSED, "ausgabe_geschlossen"
                break
            counts[restored.key] += 1
            result.track(restored.item)
            json_progress.track(Path(restored.item["path"]), restored.item["result"])
            if stop_reason == "ledger_fehler":
                break
    if journal.ledger.appended:
        journal.ledger.mirror_now()
    done = counts.total()
    _zurueck_summary(records, counts, done, stopped, output, targets)
    document_counts = {key: 0 for key in _RESULTS}
    for key, n in counts.items():
        document_counts[_RESULT_OF[key]] += n
    result.set(counts=document_counts)
    if stop_reason == "serato_laeuft" and seen.found:
        result.set(serato=seen.doc())  # what the check that stopped the batch found, not the one before it
    if stop_reason == "serato_laeuft":
        reason, code = stop_reason, EXIT_SERATO
    elif stop_reason == "ledger_fehler":
        reason, code = stop_reason, EXIT_LEDGER
    elif stop_reason is not None:
        reason, code = stop_reason, EXIT_FAILED
    elif counts["fehler"]:
        reason, code = "fehler", EXIT_FAILED
    else:
        reason, code = "ok", EXIT_OK
    message = f"Abgebrochen nach {done} von {len(records)} Sicherungen: {stopped}." if stopped else None
    return result.finish(reason, code, message=message)


def _zurueck_summary(
    records: list[Path], counts: Counter, done: int, stopped: str | None, output: _Output, targets: _Targets
) -> None:
    lines = [""]
    if done < len(records):
        lines.append(f"Abgebrochen nach {done} von {len(records)} Sicherungen: {stopped}.")
    rows = [(counts["identisch"], "wiederhergestellt (byte-identisch)")]
    if counts["teilweise"]:
        rows.append((counts["teilweise"], "Marker wiederhergestellt, andere Tags inzwischen geändert"))
    if counts["cue_level"]:
        rows.append((counts["cue_level"], "Cues zurückgenommen, Änderungen von Serato behalten"))
    if counts["schon"]:
        rows.append((counts["schon"], "schon wiederhergestellt (nichts zu tun)"))
    if counts["von_dir"]:
        rows.append((counts["von_dir"], "von dir geändert – bleiben so"))
    rows.append((counts["fehler"], "nicht wiederhergestellt"))
    width = len(str(max(n for n, _ in rows)))
    lines.append(f"Zusammenfassung: {_count(len(records), 'Sicherung', 'Sicherungen')}")
    lines += [f"  {n:>{width}} {label}" for n, label in rows]
    output.lines(lines)
    if output.closed:
        restored = counts["identisch"] + counts["teilweise"] + counts["cue_level"]
        _err(
            f"{OUTPUT_CLOSED} – {done} von {len(records)} Sicherungen bearbeitet: {restored} wiederhergestellt, "
            f"{counts['schon']} schon wiederhergestellt, {counts['fehler']} nicht wiederhergestellt."
        )
        if done < len(records):
            _err(f"Fortsetzen: {_command_text('zurueck')} {targets.resume}")


def _restore_targets(args: argparse.Namespace, ledger: Ledger) -> tuple[_Targets, str | None]:
    """The records to restore, newest first, or (empty targets, the German usage error)."""
    none = _Targets([], None, "")
    if args.sicherung is not None:
        target: Path = args.sicherung
        if target.is_dir():
            records = sorted(target.glob("*.json"), reverse=True)  # newest first: undo repeated writes in order
            run = target.resolve().name
        elif target.is_file():
            records, run = [target], target.resolve().parent.name
        else:
            return none, f"Sicherung nicht gefunden: {target}"
        if not records:
            return none, f"Keine Sicherungen in {target}"
        return _Targets(records, run, f'"{target.resolve()}"'), None
    every = ledger.entries()
    entries = [entry for entry in every.values() if entry.status != ENTRY_FAILED and entry.backup_record]
    if args.lauf is not None:
        run = args.lauf
        records = [Path(entry.backup_record) for entry in reversed(entries) if entry.planned.run == run]
        unlisted = _unlisted_records(BACKUPS_DIR / run, every.values()) if Path(run).name == run else []
        if unlisted:  # records no entry names (from before the ledger, or not importable): undone as well
            records = sorted([*records, *unlisted], key=lambda record: record.name.lower(), reverse=True)
        if not records:
            return none, f"Lauf {run} nicht gefunden: weder im Ledger noch als Sicherungsordner in {BACKUPS_DIR}"
        return _Targets(records, run, f"--lauf {_quoted(run)}", len(unlisted)), None
    key = _norm(Path(args.datei).resolve())
    records = [Path(entry.backup_record) for entry in reversed(entries) if _norm(entry.path) == key]
    if not records:
        return none, f"In {args.datei} hat autocue laut Ledger nichts geschrieben – nichts zurückzunehmen"
    return _Targets(records, None, f'--datei "{Path(args.datei).resolve()}"'), None


def _unlisted_records(folder: Path, entries: Sequence[WriteEntry] | Any) -> list[Path]:
    """The backup records in folder that no ledger entry names (newest first); [] without the folder.

    A record of a write the ledger knows (also a failed one) is left to the ledger; the
    others come from before the ledger or could not be imported (ledger-import names them).
    """
    if not folder.is_dir():
        return []
    known = {os.path.normcase(Path(paths.plain_path(entry.backup_record)).name) for entry in entries
             if entry.backup_record}
    found = []
    for record in sorted(folder.glob("*.json"), reverse=True):
        if os.path.normcase(record.name) in known:
            continue
        data = _read_record(record)
        if data is not None and str(data.get("format", "")).startswith("autocue-tagwrite-backup/"):
            found.append(record)
    return found


def _restore_one(
    record: Path, output: _Output, journal: _Journal, guard: Callable[[], None] | None
) -> _Restored | None:
    """Restore one record (restore_tolerant); its result, or None when stdout is closed (then nothing is restored).

    SeratoStartedError (before_replace refused, the file is unchanged) and ledger errors propagate.
    """
    data = _read_record(record)
    if not output.lines([f"{data['path']}  ({record.name})" if data else str(record)]):
        return None
    journal.reset()
    journal.run = _record_run(record, data, journal.ledger)
    kept: tuple[str, ...] = ()
    try:
        restored = tagwrite.restore_tolerant(record, journal=journal, before_replace=guard)
    except tagwrite.AlreadyRestoredError:
        if journal.cleared:  # the user deleted every cue autocue wrote: that stays, nothing recorded
            key, line = "von_dir", f"  {CLEARED_BY_USER_TEXT}"
        else:
            key, line = "schon", "  schon wiederhergestellt: die Serato-Marker sind wie vor dem Schreiben – nichts geändert"
    except tagwrite.RestoreConflictError as exc:
        key, line = _conflict(record, data, exc, journal.ledger)
    except tagwrite.SeratoStartedError:
        raise
    except (tagwrite.TagWriteError, OSError) as exc:
        key, line = "fehler", f"  Fehler: {_describe(exc, Path(data['path']) if data else record)}"
    else:
        key, line, kept = *_restored_text(restored), restored.kept
    output.lines([line])
    return _Restored(key, _restore_item(record, data, key, line, kept))


def _restore_item(record: Path, data: dict | None, key: str, line: str, kept: Sequence[str]) -> dict[str, Any]:
    return {"path": data["path"] if data else str(record), "result": _RESULT_OF[key], "message": line.strip(),
            "kept": list(kept), "record": str(record)}


def _restored_text(restored: tagwrite.RestoreResult) -> tuple[str, str]:
    if restored.identical:
        return "identisch", "  wiederhergestellt (byte-identisch)"
    if restored.mode == tagwrite.RESTORE_STRICT:
        return "teilweise", "  Marker wiederhergestellt; andere Tags wurden inzwischen geändert"
    if restored.kept:
        return "cue_level", f"  Cues zurückgenommen; von Serato behalten: {', '.join(restored.kept)}"
    return "cue_level", "  Cues zurückgenommen (Serato hatte die Datei neu gespeichert)"


def _conflict(record: Path, data: dict | None, exc: Exception, ledger: Ledger) -> tuple[str, str]:
    """Result of a refused restore: a newer tool write is in the way, the user changed the cues, or another conflict."""
    newer = _newer_records(record, data, ledger)
    now = _file_cues(Path(data["path"])) if data else None
    if newer and now is not None and any(_record_cue_set(other) == now for other in newer):
        hint = "erst die neueren Sicherungen dieser Datei zurückspielen (neueste zuerst): " + ", ".join(map(str, newer))
        return "fehler", f"  nicht wiederhergestellt: autocue hat die Datei danach noch einmal beschrieben ({hint})"
    written = _record_cue_set(record)
    if now is not None and written is not None and now != written:
        return "von_dir", f"  {CHANGED_BY_USER_TEXT}"
    return "fehler", f"  nicht wiederhergestellt: {exc}"


def _ledger_failure(record: Path, journal: _Journal, exc: Exception, output: _Output) -> _Restored | None:
    """A ledger error during an undo: the item when the file was restored without its event, else None."""
    if not journal.failed_after_change:
        output.lines([f"  nicht wiederhergestellt: Ledger-Fehler ({exc}) – nichts geändert"])
        return None
    line = f"  wiederhergestellt, aber nicht im Ledger eingetragen ({exc})"
    output.lines([line])
    return _Restored("teilweise", _restore_item(record, _read_record(record), "teilweise", line, ()))


def _record_run(record: Path, data: dict | None, ledger: Ledger) -> str:
    """The run a record belongs to: its ledger entry's, its own (/3 records), else its folder name."""
    entry = entry_for_record(ledger.entries(resolve=False).values(), record)
    if entry is not None and entry.planned.run:
        return entry.planned.run
    if data and isinstance(data.get("run"), str) and data["run"]:
        return data["run"]
    return record.resolve().parent.name


def _file_cues(path: Path) -> tuple[CueEntry, ...] | None:
    """The Markers2 cue entries of a file now, by slot; None when they cannot be read."""
    try:
        raw = read_geobs(path).get(MARKERS2)
        entries = parse_markers2(raw) if raw is not None else []
    except Exception:  # missing file, unreadable tag or frame: unknown
        return None
    return tuple(sorted((e for e in entries if isinstance(e, CueEntry)), key=lambda c: c.index))


def _record_cue_set(record: Path) -> tuple[CueEntry, ...] | None:
    """The cue entries a record's write put into the file, by slot; None for an unreadable record."""
    try:
        return tuple(sorted(tagwrite.record_cues(record), key=lambda c: c.index))
    except tagwrite.TagWriteError:
        return None


def _read_record(record: Path) -> dict | None:
    """A backup record's JSON when it is readable and names a file, else None."""
    try:
        data = json.loads(record.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("path"), str) else None


def _newer_records(record: Path, data: dict | None, ledger: Ledger | None = None) -> list[Path]:
    """Later backup records of the same file, newest first: in the ledger, the record's folder, its siblings and BACKUPS_DIR.

    tagwrite names a record "<time>_<sha1 of the path, 12 hex digits>.json".
    """
    if data is None:
        return []
    pattern = f"*_{hashlib.sha1(utf8_bytes(data['path'])).hexdigest()[:12]}.json"  # as tagwrite names it
    folders = {record.parent, *record.parent.parent.glob("*/"), *BACKUPS_DIR.glob("*/")}
    candidates = {c.resolve() for folder in folders for c in folder.glob(pattern)}
    if ledger is not None:
        key = _norm(data["path"])
        candidates |= {
            Path(entry.backup_record).resolve() for entry in ledger.entries(resolve=False).values()
            if entry.backup_record and _norm(entry.planned_path) == key and Path(entry.backup_record).is_file()
        }
    newer = []
    for candidate in candidates - {record.resolve()}:
        other = _read_record(candidate)
        if other and _norm(other["path"]) == _norm(data["path"]) and str(other.get("created", "")) > str(data.get("created", "")):
            newer.append((str(other["created"]), candidate))
    return [path for _, path in sorted(newer, reverse=True)]


# --------------------------------------------------------------------------- info


# meta keys _model_lines shows in their own way; every other key is listed as "key: value"
_KNOWN_META = {
    "created", "feature_version", "trained_on", "n_train_tracks", "tracks", "recipe",
    "cv_exact", "locked_test_exact", "locked_test_note",
}
_QUALITY = (("cv_exact", "Kreuzvalidierung"), ("locked_test_exact", "gesperrtes Testset"))
_COLUMN_LABELS = ("Cue ohne Name", "last 32", "last 24", "last 16")  # probability columns (autocue.probs)
_END_RULE_PARAMS = ("end_rule", "end_rule_clusters")  # decoder fields the "Endcues" line shows instead
_END_RULE_TEXT = {
    "never": "nie (24er/16er werden nicht vorgeschlagen)",
    "model": "gelernt (24er/16er, wo das Modell sie sieht)",
    "always": "immer (24er/16er zu jedem 32er)",
    "cluster": "je nach Genre-Gruppe",
}
_FROZEN_TEXT = {state.CHANGED: "geändert", state.GONE: "fehlt", state.NOT_RECORDED: "nicht erfasst"}


def _cmd_info(args: argparse.Namespace, check: ProcessCheck) -> int:
    code = EXIT_OK
    if args.cpu:
        _use_cpu()
    try:
        production = predict.load_production(args.modell)
    except predict.ProductionError as exc:
        lines = [f"Modell: {exc}"]
        code = EXIT_NO_MODEL
    else:
        lines = [f"Modell: {production.path}", *(f"  {line}" for line in _model_lines(production))]
    lines += [
        "Daten:",
        f"  Bibliothek: {_library_text()}",
        f"  Ausgeschlossene Ordner (nie bearbeitet): {_excluded_folders()}",
    ]
    try:
        date, counts = _index_text(INDEX_PATH)
    except FileNotFoundError:
        lines.append(f"  Index: {INDEX_PATH} (fehlt)")
    except (OSError, UnicodeDecodeError) as exc:
        lines.append(f"  Index: {INDEX_PATH} (unlesbar: {exc})")
    else:
        lines += [f"  Index: {INDEX_PATH} (Stand {date})", f"    {counts}"]
    factory = registry.factory_available()  # without one: no factory folder, no reference files (A1.5)
    lines += [
        f"  Feature-Cache: {FEATURES_DIR}",
        f"  Sicherungen: {BACKUPS_DIR}",
        *([f"  Produktionsmodell (Standard): {PRODUCTION_DIR}"] if factory else []),
        *_state_lines(factory=factory),
    ]
    if LAUNCHER.is_file():
        lines.append(f"  Aufruf von überall: {_command_text('BEFEHL …')}")
    _Output().lines(lines)  # `info | more` that quits early: no traceback
    return code


def _model_lines(production: predict.Production) -> list[str]:
    """German description of a production model; any meta key may be missing or of another type."""
    meta = production.meta if isinstance(production.meta, dict) else {}
    lines = []
    if production.version:
        factory = " (Werksmodell)" if production.version == registry.FACTORY_VERSION else ""
        lines.append(f"Version: {production.version}{factory}")
    if production.warning:
        lines.append(f"Warnung: {production.warning}")
    if (created := _date_text(meta.get("created"))) is not None:
        lines.append(f"erstellt: {created}")
    if trained := _trained_text(meta):
        lines.append(f"trainiert auf: {trained}")
    if "recipe" in meta:
        lines += _recipe_lines(meta["recipe"])
    lines += _quality_lines(meta)
    version = f", Feature-Version {_value_text(meta['feature_version'])}" if "feature_version" in meta else ""
    lines.append(f"Klasse: {production.model_name}{version}")
    for key, value in _flatten({k: v for k, v in meta.items() if k not in _KNOWN_META}):
        lines.append(f"{key}: {_value_text(value)}")
    params = ", ".join(f"{k}={_value_text(v)}" for k, v in asdict(production.params).items() if k not in _END_RULE_PARAMS)
    lines.append(f"Decoder: {params}")
    lines.append(f"Endcues: {_end_rule_text(predict.proposal_params(production))}")
    return lines


def _end_rule_text(params: Any) -> str:
    """How proposals treat "last 24" / "last 16" (the end rule they really decode with)."""
    text = _END_RULE_TEXT.get(params.end_rule, params.end_rule)
    if params.end_rule == "cluster":
        text += f" (immer für {', '.join(params.end_rule_clusters) or '–'}, sonst gelernt)"
    return text


def _state_lines(*, factory: bool) -> list[str]:
    """Info lines on the state folder, the ledger and the frozen reference files of the factory, if any (reads only)."""
    try:
        folder = paths.state_dir()
    except StateError as exc:
        return [f"  Zustandsordner: nicht verfügbar ({exc})"]
    lines = [f"  Zustandsordner: {folder}"]
    ledger_path = state.ledger_path()
    try:
        events = Ledger().events()
    except (LedgerError, StateError) as exc:
        lines.append(f"  Ledger: {ledger_path} (nicht lesbar: {exc})")
    else:
        if not events:
            lines.append(f"  Ledger: {ledger_path} (noch keine Einträge)")
        else:
            written = [event for event in events if event.event == WRITTEN]
            last = f", zuletzt geschrieben {_local_time_text(written[-1].time)}" if written else ""
            lines.append(f"  Ledger: {ledger_path} ({_count(len(events), 'Eintrag', 'Einträge')}{last})")
    if factory:
        lines.append(f"  Referenzdateien des Werksmodells: {_frozen_text()}")
    return lines


def _frozen_text() -> str:
    """Whether data/folds.json, data/index.jsonl and the factory production.json are still as recorded."""
    try:
        status = state.frozen_status()
    except StateError as exc:
        return f"Prüfsummen nicht lesbar ({exc})"
    if set(status.values()) == {state.SAME}:
        return "unverändert"
    if set(status.values()) == {state.NOT_RECORDED}:
        return "Prüfsummen noch nicht erfasst"
    return "ACHTUNG: " + ", ".join(f"{name} {_FROZEN_TEXT[s]}" for name, s in status.items() if s != state.SAME)


def _local_time_text(value: str) -> str:
    """"21.11.2026, 11:17 Uhr" in local time for an ISO time (with or without zone)."""
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return value
    if moment.tzinfo is not None:
        moment = moment.astimezone()
    return f"{moment:%d.%m.%Y, %H:%M} Uhr"


def _date_text(value: object) -> str | None:
    """"16.11.2026, 02:00 Uhr" for an ISO timestamp, other values as they are, None for None."""
    if value is None:
        return None
    try:
        return f"{datetime.fromisoformat(str(value)):%d.%m.%Y, %H:%M} Uhr"
    except ValueError:
        return str(value)


def _trained_text(meta: dict) -> str:
    """"2500 Tracks mit Cues und Beatgrid – <trained_on>": training only ever uses tracks with both."""
    n_tracks = meta.get("n_train_tracks", meta.get("tracks"))
    parts = [f"{_value_text(n_tracks)} Tracks mit Cues und Beatgrid"] if n_tracks is not None else []
    if meta.get("trained_on"):
        parts.append(_value_text(meta["trained_on"]))
    return " – ".join(parts)


def _recipe_lines(recipe: object) -> list[str]:
    if not isinstance(recipe, list) or not recipe:
        return [f"Rezept: {_value_text(recipe)}"]
    components = [item if isinstance(item, dict) else {"name": _value_text(item)} for item in recipe]
    rows = []
    for component in components:
        config = component.get("config")
        details = [f"{k}={_value_text(v)}" for k, v in config.items()] if isinstance(config, dict) else []
        if component.get("seed"):
            details.append(f"Seed {_value_text(component['seed'])}")
        if weights := _weights_text(component.get("weights")):
            details.append(weights)
        rows.append((str(component.get("name", "?")), str(component.get("class", "")), ", ".join(details)))
    name_width, class_width = (max(len(row[i]) for row in rows) for i in (0, 1))
    lines = [f"Rezept: Ensemble aus {_count(len(rows), 'Modell', 'Modellen')} (Mittelwert der Wahrscheinlichkeiten)"]
    for name, cls, details in rows:
        lines.append(f"  {name:<{name_width}}  {cls:<{class_width}}  {details}".rstrip())
    return lines


def _weights_text(weights: object) -> str:
    """"" for equal weights, "nur last 32, last 24, last 16" for 0/1 weights, else the numbers."""
    if not isinstance(weights, list) or not all(isinstance(w, int | float) for w in weights) or not weights:
        return "" if weights is None else f"Gewichte {_value_text(weights)}"
    if len(set(weights)) == 1:
        return ""
    if len(weights) == len(_COLUMN_LABELS) and set(weights) <= {0, 1}:
        return "nur für " + ", ".join(label for label, w in zip(_COLUMN_LABELS, weights) if w)
    return "Gewichte " + " / ".join(_value_text(w) for w in weights)


def _quality_lines(meta: dict) -> list[str]:
    rows = [(label, meta[key]) for key, label in _QUALITY if key in meta]
    if not rows:
        return []
    tolerance = f"{evaluate.EXACT_TOL_MS:g}".replace(".", ",")
    lines = [f"Qualität (Treffer: Cue auf derselben Taktlinie, höchstens {tolerance} ms daneben):"]
    width = max(len(label) for label, _ in rows) + 1
    for label, scores in rows:
        if not isinstance(scores, dict):
            lines.append(f"  {label + ':':<{width}}  {_value_text(scores)}")
            continue
        text = "  ".join(f"{name} {_metric(scores.get(key))}" for key, name in (("precision", "Präzision"), ("recall", "Recall"), ("f1", "F1")))
        hits = f"  ({_value_text(scores['hits'])} Treffer)" if scores.get("hits") is not None else ""
        lines.append(f"  {label + ':':<{width}}  {text}{hits}")
    if meta.get("locked_test_note"):
        lines.append(f"  Testset {_value_text(meta['locked_test_note'])}")
    lines.append("  Präzision: Anteil der Vorschläge, die auf der Taktlinie eines von Hand gesetzten Cues liegen;")
    lines.append("  Recall: Anteil der von Hand gesetzten Cues, auf deren Taktlinie ein Vorschlag liegt")
    lines.append("  (verglichen werden nur die Positionen, nicht die Namen).")
    return lines


def _metric(value: object) -> str:
    if isinstance(value, int | float) and not isinstance(value, bool):
        return f"{value:.3f}".replace(".", ",")
    return _value_text(value)


def _value_text(value: object) -> str:
    """A meta value in German notation: decimal comma, ja/nein, "–" for none, lists and dicts spelled out."""
    if value is None:
        return "–"
    if isinstance(value, bool):
        return "ja" if value else "nein"
    if isinstance(value, float):
        return f"{value:.6g}".replace(".", ",")
    if isinstance(value, list | tuple):
        return "[" + ", ".join(_value_text(v) for v in value) + "]"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{k}: {_value_text(v)}" for k, v in value.items()) + "}"
    return str(value)


def _flatten(meta: dict, prefix: str = "") -> Iterator[tuple[str, object]]:
    for key, value in meta.items():
        if isinstance(value, dict):
            yield from _flatten(value, f"{prefix}{key}.")
        else:
            yield f"{prefix}{key}", value


def _index_text(path: Path) -> tuple[str, str]:
    """The index's date and "3000 Tracks: ..." (cues and grid, cues without grid, grid without cues, neither).

    Tracks with grid and without cues are the candidates for vorschlag, except those in an
    excluded folder (predict.is_excluded_folder of the record's genre folder): their number
    is named next to the candidates.
    """
    counts: Counter = Counter()
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            counts["tracks"] += 1
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if not isinstance(record, dict):
                continue
            if record.get("cues"):
                counts["cues_grid" if record.get("has_grid") else "cues"] += 1
            elif record.get("has_grid"):
                counts["grid"] += 1
                folder = record.get("genre_folder")
                if isinstance(folder, str) and predict.is_excluded_folder(folder):
                    counts["grid_excluded"] += 1
            else:
                counts["nothing"] += 1
    text = f"{counts['tracks']} Tracks"
    if counts["cues_grid"] + counts["cues"] + counts["grid"] + counts["nothing"]:
        candidates = "Kandidaten für vorschlag"
        if excluded := counts["grid_excluded"]:
            n_candidates = counts["grid"] - excluded
            candidates = f"{_count(n_candidates, 'Kandidat', 'Kandidaten')} für vorschlag, {excluded} {_from_excluded_folders()}"
        text += (
            f": {counts['cues_grid']} mit Cues und Beatgrid, {counts['cues']} mit Cues ohne Beatgrid, "
            f"{counts['grid']} ohne Cues mit Beatgrid ({candidates}), "
            f"{counts['nothing']} ohne Cues und ohne Beatgrid"
        )
    return f"{datetime.fromtimestamp(path.stat().st_mtime):%d.%m.%Y, %H:%M} Uhr", text


# --------------------------------------------------------------------------- argparse in German


class _HelpFormatter(argparse.RawDescriptionHelpFormatter):
    def add_usage(self, usage, actions, groups, prefix=None) -> None:
        super().add_usage(usage, actions, groups, "Aufruf: " if prefix is None else prefix)


_ARGPARSE_GERMAN = (
    (r"the following arguments are required: (.*)", r"es fehlt: \1"),
    (r"unrecognized arguments: (.*)", r"unbekannte Angaben: \1"),
    (r"argument (\S+): expected one argument", r"\1 braucht einen Wert"),
    (r"argument (\S+): ignored explicit argument (.*)", r"\1 nimmt keinen Wert: \2"),
    (r"argument (\S+): not allowed with argument (\S+)", r"\1 geht nicht zusammen mit \2"),
    (r"argument BEFEHL: invalid choice: (.*?) \(choose from (.*)\)", r"unbekannter Befehl \1 (möglich: \2)"),
    (r"argument (\S+): invalid choice: (.*?) \(choose from (.*)\)", r"\1: ungültiger Wert \2 (möglich: \3)"),
    (r"argument (\S+): invalid \w+ value: (.*)", r"\1: ungültiger Wert \2"),
    (r"argument (.+?): (.*)", r"\1: \2"),
)


class _Parser(argparse.ArgumentParser):
    """ArgumentParser with German help, usage and error messages; options are never abbreviated."""

    def __init__(self, *args, **kwargs) -> None:
        kwargs.setdefault("formatter_class", _HelpFormatter)
        kwargs["add_help"] = False
        kwargs["allow_abbrev"] = False  # "--sch" must not mean --schreiben
        super().__init__(*args, **kwargs)
        self._positionals.title = "Argumente"
        self._optionals.title = "Optionen"
        self.add_argument("-h", "--hilfe", "--help", action="help", default=argparse.SUPPRESS, help="diese Hilfe zeigen")

    def error(self, message: str) -> None:
        for pattern, german in _ARGPARSE_GERMAN:
            message, found = re.subn(f"^{pattern}$", german, message, flags=re.DOTALL)
            if found:
                break
        self.print_usage(sys.stderr)
        self.exit(EXIT_USAGE, f"{self.prog}: Fehler: {message}\n")


def _positive_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        value = 0
    if value < 1:
        raise argparse.ArgumentTypeError(f"ganze Zahl ab 1 erwartet, nicht {text!r}")
    return value


def _add_cpu(group: argparse._ArgumentGroup) -> None:
    group.add_argument(
        "--cpu", action="store_true",
        help=CPU_HELP,
    )


def _add_origin(group: argparse._ArgumentGroup) -> None:
    group.add_argument(
        "--herkunft", choices=ORIGINS, default="cli",
        help="wer den Lauf startet, steht so im Ledger (Standard: cli)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="autocue",
        description="Schlägt Hot Cues im eigenen Stil vor und schreibt sie nur auf ausdrücklichen Wunsch (--schreiben).",
        epilog=(
            (
                f"Aufruf von überall: {_command_text('BEFEHL …')} (im Projektordner auch: python -m autocue BEFEHL …)\n"
                if LAUNCHER.is_file() else "Aufruf im Projektordner: python -m autocue BEFEHL …\n"
            )
            + EXIT_CODES_TEXT
        ),
    )
    commands = parser.add_subparsers(dest="befehl", metavar="BEFEHL", title="Befehle", required=True)

    vorschlag = commands.add_parser(
        "vorschlag",
        help="Cues vorschlagen (Probelauf), mit --schreiben in die Dateien schreiben",
        description=(
            "Schlägt für MP3-Dateien Cues vor. Ohne --schreiben ist es ein Probelauf: keine Datei wird verändert.\n"
            "Tracks ohne Beatgrid werden übersprungen, Tracks mit Cues nur mit --ersetzen bearbeitet.\n"
            f"Dateien {_in_excluded_folders()} werden nie bearbeitet.\n"
            "Aufgeführt werden Tracks mit Vorschlag oder Problem; Tracks mit Cues und ausgeschlossene\n"
            "Dateien stehen nur in der Zusammenfassung (jeden Track zeigen: --alle). Cue-Nummern wie in\n"
            "Serato (1–8).\n"
            "Bibliothekstracks, deren Cues von autocue gelöscht oder zurückgenommen wurden oder für die das\n"
            "Modell nichts vorgeschlagen hat, sind schon bearbeitet und bekommen keine Cues mehr (trotzdem: --erneut)."
        ),
        epilog=(
            "Beispiele:\n"
            "  Vorschläge für die ganze Bibliothek ansehen (Probelauf):\n"
            f"    {_command_text('vorschlag')} \"{_library_text(example=True)}\"\n"
            "  dieselben Vorschläge schreiben (mit Sicherung; den Befehl zum Rückgängigmachen nennt die\n"
            "  letzte Zeile, „Rückgängig machen: …“):\n"
            f"    {_command_text('vorschlag')} \"{_library_text(example=True)}\" --schreiben\n"
            + EXIT_CODES_TEXT
        ),
    )
    vorschlag.add_argument("pfad", nargs="*", type=Path, metavar="PFAD", help="MP3-Datei oder Ordner (rekursiv)")
    vorschlag.add_argument("--schreiben", "--write", action="store_true", help="Cues wirklich schreiben (mit Sicherung)")
    vorschlag.add_argument(
        "--ersetzen", "--force", action="store_true",
        help="auch Tracks mit Cues bearbeiten; mit --schreiben werden deren Cues ersetzt (vorher Probelauf ansehen)",
    )
    vorschlag.add_argument(
        "--alle", "--all", action="store_true",
        help="jeden Track einzeln aufführen, auch die mit vorhandenen Cues übersprungenen und die ausgeschlossenen",
    )
    vorschlag.add_argument(
        "--csv", type=Path, metavar="DATEI",
        help="Vorschläge zusätzlich als CSV speichern, mit allen Tracks (Endung .csv, nicht im Musikordner; "
        "überschreibt nur eine CSV von autocue)",
    )
    vorschlag.add_argument(
        "--modell", type=Path, default=None, metavar="DIR",
        help="anderes Produktionsmodell (Standard: das aktive Modell, siehe Befehl modell)",
    )
    vorschlag.add_argument(
        "--limit", type=_positive_int, metavar="N",
        help="nach N Tracks mit Vorschlag aufhören (übersprungene Tracks zählen nicht)",
    )
    vorschlag.add_argument(
        "--max", type=_positive_int, metavar="N",
        help="höchstens N Dateien schreiben (im Probelauf: vorschlagen); die übrigen bleiben unbearbeitet",
    )
    vorschlag.add_argument(
        "--endcues", choices=tuple(END_RULES), default="nie",
        help="„last 24“/„last 16“ vorschlagen: nie (Standard), gelernt (wo das Modell sie sieht) "
        "oder immer (zu jedem „last 32“)",
    )
    vorschlag.add_argument(
        "--erneut", action="store_true",
        help="auch schon bearbeitete Bibliothekstracks (Cues von autocue gelöscht oder zurückgenommen, "
        "kein Vorschlag des Modells) noch einmal bearbeiten",
    )
    vorschlag.add_argument(
        "--genre", choices=CLUSTERS, metavar="GRUPPE",
        help="Genre-Gruppe für Dateien außerhalb der Bibliothek (" + ", ".join(CLUSTERS)
        + "; Standard: aus dem Ordnernamen)",
    )
    vorschlag.add_argument(
        "--sicherung", type=Path, metavar="DIR",
        help="Ordner für Sicherungen (Standard: data/backups/<Datum-Uhrzeit>; nicht im Musikordner)",
    )
    vorschlag.add_argument("--trotz-serato", action="store_true", help="auch schreiben, wenn Serato läuft (nicht empfohlen)")
    machine = add_machine_options(vorschlag, dateiliste=True, stopdatei=True)
    _add_cpu(machine)
    _add_origin(machine)

    zurueck = commands.add_parser(
        "zurueck", aliases=["restore"],
        help="Schreibvorgang aus einer Sicherung rückgängig machen",
        description=(
            "Nimmt die Cues zurück, die autocue geschrieben hat: aus einer Sicherungsdatei, allen Sicherungen\n"
            "eines Ordners, eines Laufs (--lauf) oder allen Schreibvorgängen einer Datei (--datei). Das geht auch,\n"
            "wenn Serato die Datei inzwischen neu gespeichert hat; Cues, die du selbst geändert hast, bleiben\n"
            "(„von dir geändert – bleibt so“). Ein zweiter Aufruf ändert nichts („schon wiederhergestellt“)."
        ),
        epilog="Den passenden Befehl nennt jeder Schreiblauf am Ende (Zeile „Rückgängig machen“).\n" + EXIT_CODES_TEXT,
    )
    which = zurueck.add_mutually_exclusive_group()
    which.add_argument(
        "sicherung", nargs="?", type=Path, metavar="SICHERUNG", help="Sicherungsdatei (.json) oder Sicherungsordner"
    )
    which.add_argument(
        "--lauf", metavar="RUN", help="alle Schreibvorgänge eines Laufs (Name seines Sicherungsordners, z. B. 20261121-111714)"
    )
    which.add_argument("--datei", type=Path, metavar="PFAD", help="alle Schreibvorgänge von autocue in dieser Datei")
    zurueck.add_argument("--trotz-serato", action="store_true", help="auch wiederherstellen, wenn Serato läuft")
    _add_origin(add_machine_options(zurueck, stopdatei=True))

    info = commands.add_parser(
        "info", help="geladenes Modell und Datenorte anzeigen",
        description=(
            "Zeigt das Modell (Version, Erstellung, Trainingsumfang, Rezept, gemessene Qualität, Endcues) und\n"
            "wo die Daten liegen (auch Zustandsordner und Ledger)."
        ),
    )
    info.add_argument(
        "--modell", type=Path, default=None, metavar="DIR",
        help="anderes Produktionsmodell (Standard: das aktive Modell, siehe Befehl modell)",
    )
    info.add_argument("--cpu", action="store_true", help=CPU_HELP)
    _COMMANDS.update(register_all(commands))  # the command modules in autocue/commands
    return parser


_COMMANDS = {"vorschlag": _cmd_vorschlag, "zurueck": _cmd_zurueck, "restore": _cmd_zurueck, "info": _cmd_info}
_ALIASES = {"restore": "zurueck"}  # argparse aliases (add_parser(aliases=…)) and the command they name


def main(argv: Sequence[str] | None = None, *, serato_check: ProcessCheck = serato_processes) -> int:
    """Run the tool; returns the exit code (see module docstring)."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            # errors: track names a console code page cannot show; line_buffering: a piped run
            # shows each line at once instead of in blocks
            stream.reconfigure(errors="replace", line_buffering=True)
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:  # --hilfe or a usage error, already printed
        return exc.code if isinstance(exc.code, int) else EXIT_USAGE
    if (problem := paths.data_root_problem()) is not None:  # no command runs with a wrong data root
        command = _ALIASES.get(args.befehl, args.befehl)  # the format of an alias is its command's
        with Result(f"autocue-{command}/1", args) as result:
            result.set(host=state.machine_name(), state_dir=_state_dir_text())
            return result.fail("ledger_fehler", EXIT_LEDGER, problem)
        return result.exit_code
    handler = getattr(args, "handler", None) or _COMMANDS[args.befehl]  # handler: set by a command module
    return handler(args, serato_check)


def _err(message: str) -> None:
    try:
        print(message, file=sys.stderr)
    except OSError:  # stderr is gone as well: nothing left to tell
        pass


def _silence_stdout() -> None:
    """Send the rest of stdout (including what is still buffered) to os.devnull."""
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(devnull, sys.stdout.fileno())
        finally:
            os.close(devnull)
    except (OSError, ValueError, AttributeError):  # no file descriptor behind sys.stdout
        sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115 - stays open until the process ends


if __name__ == "__main__":
    sys.exit(main())
