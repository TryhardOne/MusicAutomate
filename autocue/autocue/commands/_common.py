"""The machine interface shared by the CLI commands (for MusicAutomate and other programs).

Exit codes of every command:
    0 EXIT_OK        alles gut
    1 EXIT_FAILED    at least one track failed, the run was interrupted (Ctrl+C, stop file,
                     output closed) or training failed
    2 EXIT_USAGE     usage error (also errors found after parsing, e.g. an unreadable --dateiliste)
    3 EXIT_SERATO    Serato is running: writing refused
    4 EXIT_NO_MODEL  no usable model
    5 EXIT_LOCK      another autocue run holds the lock
    6 EXIT_LEDGER    ledger, state folder or provenance error
    7 EXIT_MACHINE   this computer is not allowed to write, append to the ledger or train
                     (not set up)
    8 EXIT_PRECONDITION  a precondition is not met: nothing started, nothing changed (e.g.
                     not Windows, library missing, packages missing)

EXIT_CODES_TEXT is the German line for the help of the CLI and autocue.cmd.

Options (add_machine_options; it returns its argument group, so a command can add more):
    --json            exactly ONE JSON document on stdout at the end; the human lines are
                      suppressed.
    --ergebnis DATEI  the same document, written atomically (temporary file + os.replace) on
                      every exit, early ones included. Only a .json file outside the music
                      folder that is new, empty or an earlier result is (over)written.
    --dateiliste DATEI  paths, one per UTF-8 line (read_dateiliste)
    --stopdatei DATEI   the run stops between two tracks once this file exists (StopFile)
With --json or --ergebnis (machine_mode) progress goes to stderr as JSON lines
(JsonProgress); stderr may also carry plain-text warnings, which a reader skips.

Every result document carries "schema": "autocue-ma/1", "format" (per command, e.g.
"autocue-status/1"), "reason" (REASONS), "exit" (the exit code) and "time" (UTC), then
"features" (what this autocue can: autocue.commands.features) and "setup" (this computer's
setup: settings.setup_doc, as of the end of the command; a command may set it itself), then
the command's own fields and its list of items ("tracks" unless the command names it otherwise).

    def run(args, serato_check) -> int:
        with Result("autocue-status/1", args, items="files") as result:
            ...
            result.track({"path": str(path), "state": "bereit"})
            if problem:
                return result.fail("aufruffehler", EXIT_USAGE, "German text")
            result.set(counts=counts)
            return result.finish("ok", EXIT_OK)
        return result.exit_code  # an exception mapped by exit_for ended the block

An exception that ends the block is turned into a document by exit_for (LockBusyError ->
5, MachineNotAllowed -> 7, ...): mapped ones are swallowed, so the handler returns
result.exit_code; any other exception is recorded as "abgebrochen" (exit 1) and re-raised.
"""

import argparse
import json
import os
import sys
import traceback
from dataclasses import dataclass, field
from datetime import UTC, datetime
from io import TextIOBase
from pathlib import Path
from types import TracebackType
from typing import Any, Self, TextIO

from autocue.paths import music_folders
from autocue.state import atomic_writer
from autocue.surrogates import EscapingWriter

(EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_SERATO, EXIT_NO_MODEL, EXIT_LOCK, EXIT_LEDGER, EXIT_MACHINE,
 EXIT_PRECONDITION) = range(9)
SCHEMA = "autocue-ma/1"
REASONS = (
    "ok", "serato_laeuft", "kein_modell", "sperre_belegt", "maschine_nicht_freigegeben", "ledger_fehler",
    "abgebrochen", "stopdatei", "ausgabe_geschlossen", "aufruffehler", "fehler",
    # contract "Einrichtung und Lernen", section 2 (additive)
    "nicht_faellig", "gpu_belegt", "laeuft_schon", "voraussetzung_fehlt", "nicht_unterstuetzt", "library_fehlt",
    "library_ungeeignet", "fremd_beschrieben",
)
# "fehler" (exit 1): the run went through, but at least one track failed.
EXIT_CODES_TEXT = (
    "Exit-Codes: 0 alles gut, 1 mindestens ein Track fehlgeschlagen oder Lauf abgebrochen, 2 Aufruffehler,\n"
    "  3 Serato läuft, 4 kein Modell, 5 ein anderer autocue-Lauf schreibt gerade, 6 Ledger- oder Zustandsfehler,\n"
    "  7 dieser Rechner ist nicht eingerichtet (darf nicht schreiben), 8 Vorbedingung nicht erfüllt (nichts geändert)."
)
# what every document of this autocue offers (contract: "features"; see commands); raster/1: vorschlag
# (in autocue.cli, no command module) gives grid_check (contract section 9)
CORE_FEATURES = ("setup/1", "raster/1")

# Exception class name anywhere in the MRO -> (reason, exit code). Matched by name, so this
# module imports none of the modules defining them (predict pulls in librosa; the ledger,
# tagwrite and trainset classes belong to other modules).
_EXIT_BY_CLASS: dict[str, tuple[str, int]] = {
    "SeratoStartedError": ("serato_laeuft", EXIT_SERATO),
    "ProductionError": ("kein_modell", EXIT_NO_MODEL),
    "LockBusyError": ("sperre_belegt", EXIT_LOCK),
    "MachineNotAllowed": ("maschine_nicht_freigegeben", EXIT_MACHINE),
    "LedgerError": ("ledger_fehler", EXIT_LEDGER),
    "ProvenanceError": ("ledger_fehler", EXIT_LEDGER),
    "StateError": ("ledger_fehler", EXIT_LEDGER),
    "DateilisteError": ("aufruffehler", EXIT_USAGE),
    "KeyboardInterrupt": ("abgebrochen", EXIT_FAILED),
}
_UNMAPPED = ("abgebrochen", EXIT_FAILED)
_HEADER_KEYS = frozenset({"schema", "format", "reason", "exit"})


# --------------------------------------------------------------------------- exit codes


def exit_for(exc: BaseException) -> tuple[str, int]:
    """(reason, exit code) for an exception that ends a command; ("abgebrochen", 1) when unmapped."""
    return _lookup(exc) or _UNMAPPED


def _lookup(exc: BaseException) -> tuple[str, int] | None:
    for cls in type(exc).__mro__:
        if (hit := _EXIT_BY_CLASS.get(cls.__name__)) is not None:
            return hit
    return None


def _system_exit(exc: SystemExit) -> tuple[str, int]:
    """(reason, exit code) of a SystemExit, as the process will end: None is 0, a text 1 (sys.exit semantics)."""
    code = exc.code
    if code is None:
        code = EXIT_OK
    elif not isinstance(code, int):
        code = EXIT_FAILED
    if code == EXIT_OK:
        return "ok", code
    reason = next((r for r, c in _EXIT_BY_CLASS.values() if c == code and c != EXIT_FAILED), "abgebrochen")
    return reason, int(code)


def _exception_text(exc: BaseException) -> str:
    if isinstance(exc, KeyboardInterrupt):
        return "durch Strg+C abgebrochen"
    return str(exc) or type(exc).__name__


# --------------------------------------------------------------------------- options


def machine_mode(args: argparse.Namespace) -> bool:
    """True when a program reads the result: --json or --ergebnis is given."""
    return bool(getattr(args, "json", False)) or getattr(args, "ergebnis", None) is not None


def add_machine_options(
    p: argparse.ArgumentParser, *, dateiliste: bool = False, stopdatei: bool = False
) -> argparse._ArgumentGroup:
    """--json and --ergebnis, optionally --dateiliste and --stopdatei (see module docstring); returns the group."""
    group = p.add_argument_group("Maschinenschnittstelle (für Programme wie MusicAutomate)")
    group.add_argument(
        "--json", action="store_true",
        help="Ergebnis als ein JSON-Dokument auf stdout statt der Textausgabe (Fortschritt als JSON-Zeilen auf stderr)",
    )
    group.add_argument(
        "--ergebnis", type=_ergebnis_path, metavar="DATEI",
        help="Ergebnis zusätzlich als JSON-Datei, auch bei vorzeitigem Ende (Endung .json, nicht im Musikordner; "
        "überschreibt nur eine leere Datei oder ein früheres Ergebnis)",
    )
    if dateiliste:
        group.add_argument(
            "--dateiliste", type=Path, metavar="DATEI",
            help="Pfade aus einer UTF-8-Datei lesen: einer je Zeile oder als JSON-Objekt mit \"path\" "
            "(Zeilen mit # und leere Zeilen zählen nicht)",
        )
    if stopdatei:
        group.add_argument(
            "--stopdatei", type=Path, metavar="DATEI",
            help="zwischen zwei Tracks anhalten, sobald diese Datei existiert (wie Strg+C)",
        )
    return group


def _ergebnis_path(text: str) -> Path:
    """argparse type of --ergebnis: a .json file outside the music folder that may be (over)written."""
    path = Path(text)
    if path.suffix.lower() != ".json":
        raise argparse.ArgumentTypeError(f"braucht einen Dateinamen mit der Endung .json, nicht {text}")
    resolved = path.resolve()
    folder = next((f for f in music_folders() if resolved.is_relative_to(f)), None)
    if folder is not None:
        raise argparse.ArgumentTypeError(
            f"{text} liegt im Musikordner {folder}; dort legt autocue keine Dateien an – bitte einen Ort außerhalb wählen"
        )
    if resolved.is_dir():
        raise argparse.ArgumentTypeError(f"{text} ist ein Ordner")
    if resolved.exists() and not _is_replaceable(resolved):
        raise argparse.ArgumentTypeError(
            f"{text} gibt es schon und ist kein Ergebnis von autocue – bitte einen anderen Namen wählen"
        )
    return resolved


def _is_replaceable(path: Path) -> bool:
    """An empty file (e.g. made by tempfile.mkstemp) or an earlier result document."""
    try:
        if path.stat().st_size == 0:
            return True
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(document, dict) and document.get("schema") == SCHEMA


# --------------------------------------------------------------------------- result document


class Result:
    """The result document of one command run, for --json and --ergebnis (see module docstring).

    fmt: the command's document format, e.g. "autocue-vorschlag/1". args: the parsed
    arguments (json and ergebnis are read from them; both may be missing). items: the key of
    the list that track() appends to.

    As a context manager in --json mode it replaces sys.stdout by a sink until the block
    ends, so nothing but the document reaches stdout, whatever the command prints.
    """

    def __init__(self, fmt: str, args: argparse.Namespace | None = None, *, items: str = "tracks") -> None:
        self.fmt = fmt
        self.json = bool(getattr(args, "json", False))
        self.ergebnis: Path | None = getattr(args, "ergebnis", None)
        self.items_key = items
        self.fields: dict[str, Any] = {}
        self.items: list[dict] = []
        self.reason: str | None = None
        self.exit_code: int | None = None
        self._stdout: TextIO | None = None  # the real stdout while the block suppresses it

    @property
    def finished(self) -> bool:
        return self.exit_code is not None

    def set(self, **fields: Any) -> None:
        """Add or replace top-level fields of the document."""
        reserved = (_HEADER_KEYS | {self.items_key}) & fields.keys()
        if reserved:
            raise ValueError(f"reservierte Felder: {sorted(reserved)}")
        self.fields.update(fields)

    def track(self, item: dict) -> None:
        """Append one item (a copy) to the document's list."""
        self.items.append(dict(item))

    def document(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA,
            "format": self.fmt,
            "reason": self.reason,
            "exit": self.exit_code,
            "time": datetime.now(UTC).isoformat(timespec="seconds"),
            "features": _features(),
            "setup": _setup(),
            **self.fields,
            self.items_key: self.items,
        }

    def finish(self, reason: str, exit_code: int, *, message: str | None = None) -> int:
        """Complete the document: write --ergebnis, print it with --json; returns exit_code.

        message: a German text explaining the reason (goes into the document as "message").
        """
        if self.finished:
            raise RuntimeError(f"Result {self.fmt} ist schon abgeschlossen ({self.reason})")
        self.reason, self.exit_code = reason, exit_code
        if message is not None:
            self.fields["message"] = message
        document = self.document()
        if self.ergebnis is not None:
            self._write_ergebnis(document)
        if self.json:
            self._print(document)
        return exit_code

    def fail(self, reason: str, exit_code: int, message: str) -> int:
        """finish() for an early exit: message also goes to stderr unless --json is set."""
        if not self.json:
            _err(message)
        return self.finish(reason, exit_code, message=message)

    def __enter__(self) -> Self:
        if self.json:
            self._stdout, sys.stdout = sys.stdout, _Sink()
        return self

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None) -> bool:
        if self._stdout is not None:
            sys.stdout, self._stdout = self._stdout, None
        if exc is None:
            if not self.finished:  # a command path that forgot to finish: still leave a document behind
                self.finish(*_UNMAPPED, message="Interner Fehler: Befehl endete ohne Ergebnis")
                raise RuntimeError(f"Result {self.fmt} endete ohne finish()")
            return False
        if self.finished:
            return False
        if isinstance(exc, SystemExit):  # the process ends with exc.code: the document says the same
            self.finish(*_system_exit(exc), message=f"Beendet mit Exit-Code {exc.code}")
            return False
        hit = _lookup(exc)
        if hit is None:  # a bug: record it, then let the traceback show
            self.finish(*_UNMAPPED, message=f"Interner Fehler: {''.join(traceback.format_exception_only(exc)).strip()}")
            return False
        self.fail(*hit, _exception_text(exc))
        return True

    def _write_ergebnis(self, document: dict) -> None:
        try:
            with atomic_writer(self.ergebnis) as fh:  # a lone surrogate in a path as \udXXX: valid UTF-8 JSON
                json.dump(document, EscapingWriter(fh), ensure_ascii=False, indent=1, default=_json_default)
                fh.write("\n")
        except OSError as exc:
            _err(f"Ergebnisdatei nicht geschrieben: {self.ergebnis} ({exc.strerror or exc})")

    def _print(self, document: dict) -> None:
        stream = self._stdout if self._stdout is not None else sys.stdout
        text = json.dumps(document, ensure_ascii=True, default=_json_default)
        try:
            stream.write(text + "\n")
            stream.flush()
        except (OSError, ValueError):  # the reader went away; --ergebnis still has the document
            pass


def _features() -> list[str]:
    from autocue import commands  # the package imports this module

    return commands.features()


def _setup() -> dict[str, Any] | None:
    """settings.setup_doc(); None only when even that fails (the document must still be written)."""
    from autocue import settings

    try:
        return settings.setup_doc()
    except Exception as exc:  # noqa: BLE001 - a broken setup must never cost the document
        _err(f"Warnung: Einrichtung nicht ermittelbar ({type(exc).__name__}: {exc})")
        return None


def _json_default(value: object) -> str:
    """Paths go into documents as strings; any other foreign type is a bug (TypeError)."""
    if isinstance(value, os.PathLike):
        return os.fspath(value)
    raise TypeError(f"{type(value).__name__} ist im Ergebnisdokument nicht erlaubt")


class _Sink(TextIOBase):
    """A text stream that swallows everything (stdout of a --json run)."""

    def writable(self) -> bool:
        return True

    def write(self, text: str) -> int:
        return len(text)


# --------------------------------------------------------------------------- progress and stop file


class JsonProgress:
    """Progress of a machine-mode run as JSON lines on stderr; does nothing when not enabled.

        {"event": "progress", "n": 3, "total": 70, "path": "…"}
        {"event": "track", "path": "…", "status": "geschrieben"}

    Non-ASCII characters are escaped, so the lines survive any console code page.
    for_args enables it whenever --json or --ergebnis is given (machine_mode).
    """

    def __init__(self, enabled: bool = True, stream: TextIO | None = None) -> None:
        self.enabled = enabled
        self._stream = stream  # None: sys.stderr at the time of writing

    @classmethod
    def for_args(cls, args: argparse.Namespace) -> Self:
        return cls(machine_mode(args))

    def progress(self, n: int, total: int, path: Path) -> None:
        self.emit("progress", n=n, total=total, path=str(path))

    def track(self, path: Path, status: str, **fields: Any) -> None:
        self.emit("track", path=str(path), status=status, **fields)

    def emit(self, event: str, **fields: Any) -> None:
        if not self.enabled:
            return
        stream = self._stream if self._stream is not None else sys.stderr
        try:
            stream.write(json.dumps({"event": event, **fields}, ensure_ascii=True) + "\n")
            stream.flush()
        except (OSError, ValueError):  # stderr is gone: no progress from now on
            self.enabled = False


class StopFile:
    """--stopdatei: requested() turns True once the file exists and stays True."""

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self._requested = False

    @classmethod
    def for_args(cls, args: argparse.Namespace) -> Self:
        return cls(getattr(args, "stopdatei", None))

    def requested(self) -> bool:
        if not self._requested and self.path is not None and os.path.exists(self.path):
            self._requested = True
        return self._requested


# --------------------------------------------------------------------------- --dateiliste


class DateilisteError(ValueError):
    """--dateiliste cannot be read (a usage error, exit code 2)."""


@dataclass(frozen=True)
class ListedFile:
    """One line of a file list: the path and, for a JSON line, its other keys (origin information)."""

    path: Path
    origin: dict[str, Any] = field(default_factory=dict)


def read_dateiliste(path: Path) -> list[Path]:
    """The paths of a file list, in order (duplicates kept); see read_dateiliste_entries."""
    return [entry.path for entry in read_dateiliste_entries(path)]


def read_dateiliste_entries(path: Path) -> list[ListedFile]:
    """The lines of a UTF-8 file list (a BOM is allowed).

    A line is a bare path, or a JSON object whose "path" key holds it; its other keys
    (e.g. "exported_at", "overwritten", "source") are kept as origin information. Blank
    lines and lines starting with "#" are skipped; lines starting with "{" are JSON.
    Relative paths count from the current folder, as on the command line. Raises
    DateilisteError for a missing or unreadable file, invalid UTF-8 or a bad JSON line.
    """
    try:
        raw = Path(path).read_bytes()
    except FileNotFoundError:
        raise DateilisteError(f"Dateiliste nicht gefunden: {path}") from None
    except OSError as exc:
        raise DateilisteError(f"Dateiliste nicht lesbar: {path} ({exc.strerror or exc})") from exc
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        line = raw[: exc.start].count(b"\n") + 1
        raise DateilisteError(f"Dateiliste {path} ist nicht UTF-8-kodiert (Zeile {line})") from exc
    entries = []
    for number, line in enumerate(text.split("\n"), 1):
        line = line.strip(" \t\r\v\f")
        if not line or line.startswith("#"):
            continue
        entries.append(_json_line(path, number, line) if line.startswith("{") else ListedFile(Path(line)))
    return entries


def _json_line(path: Path, number: int, line: str) -> ListedFile:
    try:
        entry = json.loads(line)
    except ValueError as exc:
        raise DateilisteError(f"Dateiliste {path}, Zeile {number}: kein gültiges JSON ({exc.msg})") from exc
    if not isinstance(entry, dict) or not isinstance(entry.get("path"), str) or not entry["path"].strip():
        raise DateilisteError(f"Dateiliste {path}, Zeile {number}: JSON-Objekt ohne \"path\"")
    return ListedFile(Path(entry["path"]), {key: value for key, value in entry.items() if key != "path"})


def _err(message: str) -> None:
    try:
        print(message, file=sys.stderr)
    except OSError:  # stderr is gone as well
        pass
