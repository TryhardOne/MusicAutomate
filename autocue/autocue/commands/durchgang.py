"""autocue durchgang: the processing pass over every track autocue wrote (what became of its cues).

    autocue durchgang [--mit-demo] [--ohne-speichern] [--json] [--ergebnis DATEI]

Runs autocue.corrections.run_pass over every write entry of the ledger (demo copies only
with --mit-demo): each track autocue wrote is compared with its file as it is now
(unveraendert, korrigiert, eigene_cues, entfernt, zurueckgenommen, grid_geaendert,
audio_ersetzt, fehlt, nicht_lesbar; see corrections.Status). Music files are only read.
The only write is the ledger: an "observed" event per track whose status, label or cues
changed since its last observation (plus "moved" events and missing "written" outcomes,
see corrections THE PASS). That needs the machine gate and the write lock (taken only for
the appends, corrections.LOCK_TIMEOUT_S); --ohne-speichern appends nothing and works on
every computer. While Serato runs (or that cannot be checked) the result is provisional:
Serato writes the tags of a loaded track only when it unloads it.

The same pass runs inside "status --durchgang" (autocue.commands.status), which uses
run_durchgang, durchgang_object and summary_lines of this module.

NEW CORRECTIONS. new_corrections lists the tracks whose status differs from the status of
their last observation before this pass; a track never observed counts as "unveraendert"
before (the state of a fresh write), so a newly written track is not listed, while a track
the user corrected before the first pass is.

Exit codes (commands._common): 0 fine (also when provisional), 5 write lock busy, 6 ledger
or state folder error (e.g. a damaged ledger), 7 this computer may not append to the ledger
(without --ohne-speichern).

Result document (--json / --ergebnis), items "tracks" (corrections.TrackDiff.to_dict):
    {"schema": "autocue-ma/1", "format": "autocue-durchgang/1", "reason": "ok", "exit": 0, "time": "…",
     "host": "STUDIOPC", "state_dir": "…", "serato": {"running": false, "processes": []},
     "serato_running": false, "provisional": false, "saved": true, "pass_time": "…",
     "ledger": {"path": "…", "events": 521, "torn_last_line": false},
     "counts": {"unveraendert": 259, …}, "moved": 0, "moved_files": [{"from", "to"}], "ambiguous": [],
     "labels": {"korrigiert": 0, "eigene_cues": 0},
     "new_corrections": [{"path", "status", "previous", "detected_at", "label", "reason", "changes": {…}}],
     "tracks": [{"path", "ref", "written", "model", "origin", "status", "label", "grid_changed", "reason", "changes": […]}]}
"""

import argparse
import sys
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from autocue import corrections, paths, state
from autocue.audio_identity import DigestCache
from autocue.commands._common import EXIT_MACHINE, EXIT_OK, JsonProgress, Result, add_machine_options
from autocue.corrections import CueChange, PassResult, Status
from autocue.ledger import Ledger, WriteEntry
from autocue.scancache import ScanCache

FORMAT = "autocue-durchgang/1"
BASELINE = Status.UNVERAENDERT.value  # the status of a fresh write that was never observed
# keys of the "changes" counts (status tool object, new_corrections) -> corrections.CueChange.kind
CHANGE_COUNTS = {
    "moved": corrections.MOVED, "added": corrections.ADDED, "deleted": corrections.DELETED,
    "renamed": corrections.RENAMED, "nudged": corrections.NUDGED,
}
MAX_LISTED = 20  # new corrections named one by one in the German summary

# German summary lines for the statuses besides unveraendert / korrigiert / eigene_cues
_DETAIL_TEXTS = (
    (Status.ENTFERNT, "mit allen Auto-Cues von dir gelöscht (bekommen keine neuen)"),
    (Status.ZURUECKGENOMMEN, "zurückgenommen (bekommen keine neuen)"),
    (Status.GRID_GEAENDERT, "mit neuem Beatgrid in Serato, Cues gleich"),
    (Status.AUDIO_ERSETZT, "mit ersetzter Audiodatei (gelten als neue Tracks)"),
    (Status.WARTET_AUF_SERATO_GRID, "warten auf das Beatgrid von Serato"),
    (Status.FEHLT, "nicht gefunden"),
    (Status.NICHT_LESBAR, "nicht lesbar (der nächste Durchgang prüft neu)"),
)
PROVISIONAL_TEXT = (
    "Hinweis: Serato läuft – das Ergebnis ist vorläufig (Serato speichert Änderungen erst, "
    "wenn ein Track entladen wird)."
)


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "durchgang",
        help="alle Tracks mit Auto-Cues prüfen: was hast du in Serato geändert?",
        description=(
            "Vergleicht jeden Track, in den autocue Cues geschrieben hat, mit der Datei, wie sie jetzt ist:\n"
            "unverändert, von dir korrigiert, gelöscht, zurückgenommen … Musikdateien werden nur gelesen;\n"
            "das Ergebnis wird im Ledger vermerkt (nur auf dem freigegebenen Rechner). Läuft Serato, ist\n"
            "das Ergebnis vorläufig."
        ),
    )
    parser.add_argument("--mit-demo", action="store_true", help="auch die Demo-Kopien prüfen")
    parser.add_argument(
        "--ohne-speichern", action="store_true",
        help="nur ansehen, nichts im Ledger vermerken (geht auf jedem Rechner)",
    )
    add_machine_options(parser)
    parser.set_defaults(handler=run)


def run(args: argparse.Namespace, serato_check: Callable[[], list[str]]) -> int:
    """The handler of "durchgang"."""
    with Result(FORMAT, args, items="tracks") as result:
        result.set(host=state.machine_name(), state_dir=str(state.state_dir()))
        serato, problem = serato_status(serato_check)
        result.set(serato=serato)
        warn(problem)
        append = not args.ohne_speichern
        try:
            if append:
                state.require_machine()
        except state.MachineNotAllowed as exc:
            return result.fail("maschine_nicht_freigegeben", EXIT_MACHINE, f"{exc} Nur ansehen: durchgang --ohne-speichern")
        ledger = Ledger()
        outcome = run_durchgang(
            ledger, serato_running=serato["running"] is not False, append=append, include_demo=args.mit_demo,
            warning=None if append else "Nichts im Ledger vermerkt (--ohne-speichern).",
        )
        progress = JsonProgress.for_args(args)  # with --json or --ergebnis (contract)
        for diff in outcome.result.diffs:
            result.track(diff.to_dict())
            progress.track(Path(diff.path), diff.status.value)
        pass_result = outcome.result
        result.set(
            serato_running=pass_result.serato_running,
            provisional=pass_result.provisional,
            saved=outcome.saved,
            pass_time=pass_result.time,
            ledger={"path": str(ledger.path), "events": len(ledger.events()), "torn_last_line": ledger.torn_last_line},
            counts=counts_dict(pass_result),
            moved=len(pass_result.moved),
            moved_files=[{"from": old, "to": new} for old, new in pass_result.moved],
            ambiguous=list(pass_result.ambiguous),
            labels=pass_result.labels,
            new_corrections=outcome.new_corrections,
        )
        print_lines(summary_lines(outcome))
        return result.finish("ok", EXIT_OK)
    return result.exit_code  # an exception mapped by exit_for ended the block


# --------------------------------------------------------------------------- the pass (shared with status)


@dataclass
class PassOutcome:
    """A processing pass and what is needed to report it.

    previous: planned id -> status of the entry's last observation before this pass (None:
    never observed). saved: the pass was allowed to append (observations went to the
    ledger). warning: German text on why it was not saved, None otherwise.
    """

    result: PassResult
    saved: bool
    previous: dict[str, str | None]
    warning: str | None = None

    @property
    def new_corrections(self) -> list[dict[str, Any]]:
        """The tracks whose status changed since the previous pass (see NEW CORRECTIONS)."""
        found = []
        for diff in self.result.diffs:
            before = self.previous.get(diff.ref)
            if diff.status.value == (before or BASELINE):
                continue
            found.append({
                "path": diff.path, "status": diff.status.value, "previous": before,
                "detected_at": self.result.time, "label": diff.label, "reason": diff.reason_de,
                "changes": change_counts(diff.changes),
            })
        return found


def run_durchgang(
    ledger: Ledger,
    *,
    serato_running: bool,
    append: bool,
    include_demo: bool = False,
    library_root: Path | None = None,
    scans: ScanCache | None = None,
    digests: DigestCache | None = None,
    warning: str | None = None,
) -> PassOutcome:
    """corrections.run_pass with the statuses before it; mirrors the ledger when something was appended.

    Raises what run_pass raises (MachineNotAllowed with append on a foreign computer,
    LockBusyError, LedgerError). warning: the German reason a pass without append is not saved.
    """
    previous = {entry.id: observed_status(entry) for entry in ledger.entries(resolve=False).values()}
    result = corrections.run_pass(
        ledger, library_root=library_root if library_root is not None else paths.LIBRARY_ROOT, digests=digests,
        scans=scans, serato_running=serato_running, append=append, include_demo=include_demo,
    )
    if result.events:
        ledger.mirror_now()  # a failure is a warning on stderr only
    return PassOutcome(result, saved=append, previous=previous, warning=None if append else warning)


def observed_status(entry: WriteEntry) -> str | None:
    """The status of the entry's last observation, None when it was never observed."""
    if entry.last_observed is None:
        return None
    status = entry.last_observed.data.get("status")
    return status if isinstance(status, str) else None


def change_counts(changes: Iterable[CueChange]) -> dict[str, int]:
    """{"moved", "added", "deleted", "renamed", "nudged"}: how many changes of each kind."""
    kinds = [change.kind for change in changes]
    return {key: kinds.count(kind) for key, kind in CHANGE_COUNTS.items()}


def counts_dict(result: PassResult) -> dict[str, int]:
    """PassResult.counts with plain status names as keys (every counted status, also with 0)."""
    return {Status(status).value: n for status, n in result.counts.items()}


def durchgang_object(outcome: PassOutcome) -> dict[str, Any]:
    """The "durchgang" object of the status document (contract: tracks, by_status, labels, new_corrections)."""
    result = outcome.result
    return {
        "tracks": len(result.diffs),
        "by_status": counts_dict(result),
        "labels": sum(diff.label for diff in result.diffs),
        "new_corrections": outcome.new_corrections,
        "saved": outcome.saved,
        "provisional": result.provisional,
        "serato_running": result.serato_running,
        "time": result.time,
        "moved": len(result.moved),
        "ambiguous": len(result.ambiguous),
        "warning": outcome.warning,
    }


# --------------------------------------------------------------------------- Serato and German text


def serato_status(check: Callable[[], list[str]]) -> tuple[dict[str, Any], str | None]:
    """({"running", "processes", "checked"[, "error"]}, German problem), shaped as vorschlag's "serato" field.

    running is None when the check failed: unknown, which counts as running.
    """
    try:
        names = sorted(check())
    except Exception as exc:  # any failure of the check means "unknown"
        document = {"running": None, "processes": [], "checked": False, "error": str(exc)}
        return document, f"Hinweis: konnte nicht prüfen, ob Serato läuft ({exc})"
    return {"running": bool(names), "processes": names, "checked": True}, None


def summary_lines(outcome: PassOutcome) -> list[str]:
    """The short German summary of a pass."""
    result = outcome.result
    lines = [f"Auto-Cue-Durchgang {date_text(result.time)}"]
    counts = result.counts
    total = len(result.diffs)
    if not total:
        lines.append("Noch keine Tracks mit Auto-Cues – nichts zu prüfen.")
    else:
        corrected = counts[Status.KORRIGIERT] + counts[Status.EIGENE_CUES]
        lines.append(
            f"{count_text(total, 'Track', 'Tracks')} mit Auto-Cues geprüft: {counts[Status.UNVERAENDERT]} unverändert, "
            f"{corrected} von dir korrigiert."
        )
        if counts[Status.EIGENE_CUES]:
            lines.append(f"  davon {counts[Status.EIGENE_CUES]} ganz mit eigenen Cues")
        lines += [f"  {counts[status]} {text}" for status, text in _DETAIL_TEXTS if counts[status]]
        labels = sum(diff.label for diff in result.diffs)
        if labels:
            lines.append(f"  {count_text(labels, 'Lernbeispiel', 'Lernbeispiele')} (von dir korrigiert)")
        if result.moved:
            lines.append(f"  {count_text(len(result.moved), 'verschobene Datei', 'verschobene Dateien')} wiedergefunden")
        if result.ambiguous:
            lines.append(
                f"  {count_text(len(result.ambiguous), 'fehlende Datei', 'fehlende Dateien')} mit mehreren "
                "möglichen Kopien – nicht zugeordnet"
            )
    new = outcome.new_corrections
    if new:
        lines.append("Neu seit dem letzten Durchgang:")
        lines += [f"  {Path(item['path']).name}: {item['reason']}" for item in new[:MAX_LISTED]]
        if len(new) > MAX_LISTED:
            lines.append(f"  … und {len(new) - MAX_LISTED} weitere")
    if result.provisional:
        lines.append(PROVISIONAL_TEXT)
    if outcome.warning:
        lines.append(outcome.warning)
    return lines


def date_text(value: object) -> str:
    """"21.11.2026, 22:15" for an ISO time (in local time), other values as they are."""
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return str(value)
    if moment.tzinfo is not None:
        moment = moment.astimezone()
    return f"{moment:%d.%m.%Y, %H:%M}"


def count_text(n: int, singular: str, plural: str) -> str:
    return f"{n} {singular if n == 1 else plural}"


def print_lines(lines: Sequence[str]) -> None:
    try:
        for line in lines:
            print(line)
    except OSError:  # the reader went away; the document (--ergebnis) is still written
        pass


def warn(message: str | None) -> None:
    if message is None:
        return
    try:
        print(message, file=sys.stderr)
    except OSError:
        pass
