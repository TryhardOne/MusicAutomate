"""autocue ledger-import: enter the writes from before the ledger into it, once (autocue.backfill).

    autocue ledger-import --trocken              what would be entered; writes nothing (on every computer)
    autocue ledger-import                        enter them; a second run adds nothing
    autocue ledger-import --aus-spiegel [DATEI]  first a lost ledger back from its mirror (default: this
                                                 state folder's mirror, data/ledger_mirror/<PC>.jsonl), then the same

Only the ledger (and the digest cache) in the state folder is written, never a music file,
so Serato may run. A real run needs the machine gate and the write lock; afterwards the
ledger is mirrored (a mirror failure is a warning). Without --aus-spiegel a real run refuses
to start a new ledger while the old one's mirror still holds events (the ledger was lost:
take the mirror back first).

Exit codes (commands._common): 0 fine, 1 at least one record could not be entered (reason
"fehler"), 2 usage error (mirror file not found), 5 write lock busy, 6 ledger or mirror
damaged, ledger and mirror differ, or a lost ledger, 7 this computer may not write.

Result document (--json / --ergebnis), items "records":
    {"schema": "autocue-ma/1", "format": "autocue-ledger-import/1", "reason": "ok", "exit": 0, "time": "…",
     "host": "STUDIOPC", "state_dir": "…", "ledger": "…", "dry_run": false,
     "mirror": null | {"source", "action": "uebernommen"|"ergaenzt"|"schon_enthalten"|"leer", "events", "mirror_events"},
     "imported": n, "skipped": n, "completed": n, "restored": n, "missing": n, "never_written": n,
     "counts": {"neu": n, "vorhanden": n, "ergaenzt": n, "nie_geschrieben": n, "fehler": n}, "evidence": {"grid:…": n, …},
     "problems": ["…"], "notes": ["…"],
     "records": [{"record", "run", "origin", "path", "action", "entry", "file_state", "restored",
                  "grid_evidence", "model_evidence", "tolerant_evidence", "written_evidence", "message"}]}
With --json or --ergebnis, progress goes to stderr as JSON lines ({"event": "progress", …}).
"""

import argparse
import sys
from collections import Counter
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from datetime import datetime
from pathlib import Path

from autocue import backfill, locks, paths, state
from autocue.commands._common import (
    EXIT_FAILED,
    EXIT_LEDGER,
    EXIT_OK,
    EXIT_USAGE,
    JsonProgress,
    Result,
    add_machine_options,
)
from autocue.ledger import Ledger

FORMAT = "autocue-ledger-import/1"
REASON_FAILED = "fehler"  # exit 1: a record could not be entered (contract autocue-ma/1)
ACTIONS = (backfill.ACTION_NEW, backfill.ACTION_PRESENT, backfill.ACTION_COMPLETED, backfill.ACTION_NEVER,
           backfill.ACTION_ERROR)


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "ledger-import",
        help="frühere Schreibläufe aus den Sicherungen ins Ledger übernehmen (einmalig)",
        description=(
            "Trägt die Schreibläufe von vor dem Ledger aus ihren Sicherungen (data\\backups, demo\\_sicherung)\n"
            "ins Ledger ein, damit autocue weiß, welche Cues von ihm stammen. Ein zweiter Aufruf ändert nichts.\n"
            "Musikdateien werden nur gelesen."
        ),
        epilog="Erst mit --trocken ansehen, dann ohne --trocken eintragen.",
    )
    parser.add_argument("--trocken", action="store_true", help="nur zeigen, was eingetragen würde; nichts wird geschrieben")
    parser.add_argument(
        "--aus-spiegel", nargs="?", const=True, type=Path, metavar="DATEI",
        help="ein verlorenes Ledger zuerst aus seinem Spiegel zurückholen (ohne DATEI: der Spiegel dieses Rechners)",
    )
    add_machine_options(parser)
    parser.set_defaults(handler=run)


def run(args: argparse.Namespace, serato_check: Callable[[], list[str]] | None = None) -> int:
    """The handler of "ledger-import" (serato_check is not needed: no music file is written)."""
    dry = bool(args.trocken)
    with Result(FORMAT, args, items="records") as result:
        progress = JsonProgress(bool(getattr(args, "json", False) or getattr(args, "ergebnis", None)))
        ledger = _open_ledger()
        result.set(host=state.machine_name(), state_dir=str(paths.state_dir()), ledger=str(ledger.path), dry_run=dry,
                   mirror=None)
        if not dry:
            state.require_machine()
        lines = ["Probelauf: es wird nichts eingetragen (eintragen: ohne --trocken)."] if dry else []
        lines.append(f"Ledger: {ledger.path}")
        mirror = None
        source = None
        if args.aus_spiegel is not None:
            source = ledger.mirror if args.aus_spiegel is True else Path(args.aus_spiegel)
            if source is None or not Path(source).is_file():
                return result.fail("aufruffehler", EXIT_USAGE, f"Spiegel nicht gefunden: {source}")
        with _lock(dry):  # one lock for the whole real run: nobody appends between the checks and the import
            source_ledger = ledger  # what the dry run previews the backup records against
            if source is not None:
                mirror = backfill.import_mirror(ledger, Path(source), dry_run=dry)
                result.set(mirror=mirror.to_dict())
                lines.append(_mirror_line(mirror, dry))
                if dry and mirror.action in (backfill.MIRROR_TAKEN, backfill.MIRROR_EXTENDED):
                    source_ledger = Ledger(Path(source))
            elif (lost := backfill.lost_ledger_mirror(ledger)) is not None:
                message = (
                    f"Das Ledger ist leer oder fehlt, sein Spiegel {lost} aber nicht – erst "
                    "„ledger-import --aus-spiegel“ ausführen (holt das Ledger zurück, dann die Sicherungen)"
                )
                if not dry:
                    return result.fail("ledger_fehler", EXIT_LEDGER, message)
                _warn(message)
            report = backfill.import_backup_records(
                source_ledger, dry_run=dry, progress=lambda n, total, path: progress.progress(n, total, Path(path))
            )
        if not dry and (ledger.appended or (mirror is not None and mirror.events)):
            ledger.mirror_now()  # a failure is a warning on stderr only
        for item in report.records:
            progress.track(Path(item.path or item.record), item.action)
        result.items = [item.to_dict() for item in report.records]
        actions = Counter(item.action for item in report.records)
        result.set(
            imported=report.imported, skipped=report.skipped, completed=report.completed, restored=report.restored,
            missing=report.missing, never_written=report.never,
            counts={action: actions.get(action, 0) for action in ACTIONS},
            evidence=dict(sorted(report.evidence.items())), problems=list(report.problems), notes=list(report.notes),
        )
        _print_lines(lines + _report_lines(report, dry))
        if report.problems:
            return result.finish(REASON_FAILED, EXIT_FAILED,
                                 message=f"{len(report.problems)} Sicherungen nicht eingetragen")
        return result.finish("ok", EXIT_OK)
    return result.exit_code  # an exception mapped by exit_for ended the block


def _open_ledger() -> Ledger:
    """The ledger of the state folder (a function, so tests can replace it)."""
    return Ledger()


def _lock(dry: bool) -> AbstractContextManager:
    """The write lock for a real run (backfill.LOCK_TIMEOUT_S, else LockBusyError); nothing for a dry run."""
    if dry or locks.write_lock_held():
        return nullcontext()
    return locks.write_lock(purpose="ledger-import", timeout_s=backfill.LOCK_TIMEOUT_S)


# --------------------------------------------------------------------------- German text


def _mirror_line(mirror: backfill.MirrorReport, dry: bool) -> str:
    if mirror.action == backfill.MIRROR_EMPTY:
        return f"Spiegel {mirror.source}: leer, nichts übernommen"
    if mirror.action == backfill.MIRROR_CONTAINED:
        return f"Spiegel {mirror.source}: schon ganz im Ledger, nichts übernommen"
    verb = "würden übernommen" if dry else "übernommen"
    return f"Spiegel {mirror.source}: {_count(mirror.events, 'Eintrag', 'Einträge')} {verb}"


def _report_lines(report: backfill.ImportReport, dry: bool) -> list[str]:
    origins = Counter(item.origin for item in report.records)
    found = len(report.records)
    lines = [
        f"Sicherungen gefunden: {found}"
        + _parts(((origins[backfill.ORIGIN_BACKFILL], "aus früheren Schreibläufen"),
                  (origins[backfill.ORIGIN_DEMO], "aus der Demo")), brackets=True),
        f"{'Würde eintragen' if dry else 'Eingetragen'}: {_count(report.imported, 'Schreibvorgang', 'Schreibvorgänge')}"
        + f" (schon im Ledger: {report.skipped}"
        + (f", ergänzt: {report.completed}" if report.completed else "")
        + (f", nie ausgeführt: {report.never}" if report.never else "") + ")",
    ]
    if report.imported:
        ev = report.evidence
        lines.append("  Dateien heute:" + _parts((
            (ev["file:" + backfill.FILE_MARKERS_AFTER] + ev["file:" + backfill.FILE_CUES_AFTER],
             "mit den geschriebenen Cues"),
            (ev["file:" + backfill.FILE_MARKERS_BEFORE] + ev["file:" + backfill.FILE_CUES_BEFORE], "zurückgenommen"),
            (ev["file:" + backfill.FILE_CHANGED], "Cues von dir geändert"),
            (ev["file:" + backfill.FILE_MISSING], "fehlen"),
        )))
        index_parts = [(n, f"wie im Index vom {_index_date(key)}") for key, n in sorted(ev.items())
                       if key.startswith("grid:index_")]
        lines.append("  Beatgrid belegt:" + _parts((
            *index_parts,
            (ev["grid:" + backfill.GRID_CSV], "durch die Takte der Lauf-CSV"),
            (ev["grid:" + backfill.GRID_RECORD], "aus der Sicherung"),
            (ev["grid:" + backfill.GRID_ON_BAR], "nur durch die Taktlinien"),
            (ev["grid:" + backfill.GRID_UNKNOWN], "unbekannt"),
        )))
        lines.append("  Modell belegt:" + _parts((
            (ev["model:" + backfill.MODEL_RUN_LOG], "durch das Lauf-Protokoll"),
            (ev["model:" + backfill.MODEL_PRODUCTION], "durch die seither unveränderte production.json"),
            (ev["model:" + backfill.MODEL_UNKNOWN], "unbekannt"),
        )))
        lines.append("  Audio:" + _parts((
            (ev["tolerant:" + backfill.TOLERANT_STRICT], "unverändert seit dem Schreiben"),
            (ev["tolerant:" + backfill.TOLERANT_RECORD], "laut Sicherung"),
            (ev["tolerant:" + backfill.TOLERANT_RESAVE], "von Serato neu gespeichert"),
            (ev["tolerant:" + backfill.TOLERANT_CHANGED], "geändert"),
            (ev["tolerant:" + backfill.TOLERANT_MISSING], "Datei fehlt"),
        )))
    for note in report.notes:
        lines.append(f"Hinweis: {note}")
    if report.problems:
        lines.append(f"Nicht eingetragen ({len(report.problems)}):")
        lines += [f"  {problem}" for problem in report.problems]
    return lines


def _parts(parts, *, brackets: bool = False) -> str:
    """" 3 a, 2 b" (or " (3 a, 2 b)") of the (n, text) pairs with n > 0; "" when none."""
    shown = ", ".join(f"{n} {text}" for n, text in parts if n)
    if not shown:
        return ""
    return f" ({shown})" if brackets else f" {shown}"


def _index_date(key: str) -> str:
    """"15.11.2026" for "grid:index_20261115_equal"."""
    digits = key.removeprefix("grid:index_").removesuffix("_equal")
    try:
        return f"{datetime.strptime(digits, '%Y%m%d'):%d.%m.%Y}"
    except ValueError:
        return digits


def _count(n: int, singular: str, plural: str) -> str:
    return f"{n} {singular if n == 1 else plural}"


def _print_lines(lines: list[str]) -> None:
    try:
        for line in lines:
            print(line)
    except OSError:  # the reader went away; the document (--ergebnis) is still written
        pass


def _warn(message: str) -> None:
    try:
        print(f"Warnung: {message}", file=sys.stderr)
    except OSError:
        pass
