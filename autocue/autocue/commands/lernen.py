"""autocue lernen: start, stop and look after the training run (contract Einrichtung 4).

    autocue lernen --neu [--cpu] [--ergebnis E] [--json]   start a run in a detached child process
    autocue lernen --auto [--ergebnis E] [--json]          there is no automatic learning: nicht_faellig
    autocue lernen --abbrechen [--ergebnis E] [--json]     ask the running run to stop (stop file)
    autocue lernen --lauf ID [--cpu]                       internal: the child itself (autocue.train)

Exactly one action; none or several is "aufruffehler" (2) WITH a document (on the argparse level
every option is optional). Format "autocue-lernen/1", "action": "neu" | "auto" | "abbrechen".

--neu, the checks in the contract's order: platform (nicht_unterstuetzt 8) -> machine gate
(maschine_nicht_freigegeben 7; ledger_fehler 6 when the state folder cannot be read, so the setup
file could not be either - trainstate.state_unreadable, lernstand's check and text) -> library set
up and present (library_fehlt 8) -> a run holds
train.lock (laeuft_schon 5, with pid and run of its .info) -> packages and ffmpeg
(voraussetzung_fehlt 8 + "missing") -> start. Serato is not a reason here (the run only reads).
The parent never scans. It starts `<python> -P -B -m autocue lernen --lauf <run>` detached
(spawn_child) with the run folder as working folder, stdin from DEVNULL and stdout/stderr into
<run>/lauf.log, and waits at most START_WAIT_S for status.json to show this run: "ok" means the
child holds train.lock. A child that ends before (another run took the lock: laeuft_schon 5; it
failed: fehler 1) is reported so; one that does not show up in time gets its stop file
("fehler" 1), so it ends at its first check instead of running on unseen.

--abbrechen needs no machine gate (it only creates <state>/train/runs/<run>/stop). Every
document carries "learning" (as lernstand) and "files": [].

A state folder that cannot be read or written where an action needs it (the probe of
train.lock, the run folder and its log, the stop file) ends every action as "ledger_fehler" (6,
contract 2) - never as the unmapped "abgebrochen", which the bridge would read as a stop of its own.
"""

import argparse
import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

from autocue import environment, locks, paths, state, trainstate
from autocue.commands._common import (
    EXIT_LEDGER,
    EXIT_LOCK,
    EXIT_MACHINE,
    EXIT_OK,
    EXIT_PRECONDITION,
    EXIT_USAGE,
    Result,
    add_machine_options,
)
from autocue.commands.durchgang import serato_status, warn
from autocue.commands.status import UNKNOWN_MODEL, UNKNOWN_SERATO, model_status

FORMAT = "autocue-lernen/1"
FEATURES = ("lernen-neu/1",)
EXIT_FAILED = 1
START_WAIT_S = 20.0  # contract 4.2: how long the parent waits for the child to report the run
POLL_S = 0.1

# Windows process creation flags (winbase.h)
CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
DETACHED_PROCESS = 0x00000008  # never used: the child's worker processes would open console windows

T = TypeVar("T")


class _StateFolderUnusable(Exception):
    """The state folder failed an action (German message): ledger_fehler 6."""


def _state_io(what: str, work: Callable[[], T]) -> T:
    """work(), an OSError of it as _StateFolderUnusable naming what was done."""
    try:
        return work()
    except OSError as exc:
        raise _StateFolderUnusable(f"Zustandsordner nicht nutzbar ({what}): {exc}") from exc


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "lernen",
        help="eigenes Modell aus der Library bauen (Lernlauf starten oder abbrechen)",
        description=(
            "Baut im Hintergrund ein eigenes Modell aus den Cues der Library (--neu) oder bricht den\n"
            "laufenden Lernlauf ab (--abbrechen). Der neue Stand wird nie von selbst aktiv:\n"
            "erst 'autocue modell --verwenden <version>' schaltet um."
        ),
    )
    parser.add_argument("--neu", action="store_true", help="einen Lernlauf starten")
    parser.add_argument("--auto", action="store_true", help="automatisches Lernen (gibt es nicht: nicht fällig)")
    parser.add_argument("--abbrechen", action="store_true", help="den laufenden Lernlauf abbrechen")
    parser.add_argument("--lauf", metavar="ID", help=argparse.SUPPRESS)  # the detached child
    parser.add_argument("--cpu", action="store_true", help="ohne Grafikkarte rechnen (nicht empfohlen)")
    add_machine_options(parser)
    parser.set_defaults(handler=run)


def run(args: argparse.Namespace, serato_check: Callable[[], list[str]]) -> int:
    """The handler of "lernen"."""
    actions = [name for name, given in (("neu", args.neu), ("auto", args.auto), ("abbrechen", args.abbrechen),
                                        ("lauf", args.lauf is not None)) if given]
    if actions == ["lauf"]:
        return _child(args.lauf, args.cpu)
    with Result(FORMAT, args, items="files") as result:
        action = actions[0] if len(actions) == 1 else None
        result.set(action=action, host=state.machine_name(), state_dir=str(state.state_dir()),
                   model=dict(UNKNOWN_MODEL), serato=dict(UNKNOWN_SERATO), run=None, pid=None, log=None,
                   missing=[], learning=dict(trainstate.IDLE))
        result.set(model=model_status())
        serato, problem = serato_status(serato_check)
        warn(problem)
        result.set(serato=serato)
        if action is None:
            result.set(learning=trainstate.safe_learning_object())
            given = ", ".join("--" + name for name in actions)
            text = f"genau eine Aktion angeben, nicht {given}" if actions else "keine Aktion angegeben"
            return result.fail("aufruffehler", EXIT_USAGE, f"{text}: --neu, --auto oder --abbrechen")
        if args.cpu and action != "neu":
            result.set(learning=trainstate.safe_learning_object())
            return result.fail("aufruffehler", EXIT_USAGE, "--cpu gibt es nur zu --neu")
        try:
            return {"neu": _neu, "auto": _auto, "abbrechen": _abbrechen}[action](args, result)
        except _StateFolderUnusable as exc:
            return _end(result, "ledger_fehler", EXIT_LEDGER, str(exc))
    return result.exit_code  # an exception mapped by exit_for ended the block


# --------------------------------------------------------------------------- --neu


def _neu(args: argparse.Namespace, result: Result) -> int:
    platform = paths.platform_name()
    if platform != environment.SUPPORTED_PLATFORM:
        return _end(result, "nicht_unterstuetzt", EXIT_PRECONDITION,
                    f"Lernen gibt es nur unter Windows (dieses System: {platform})")
    if not state.machine_allowed():
        if unreadable := trainstate.state_unreadable():  # the setup file could not be read at all
            return _end(result, "ledger_fehler", EXIT_LEDGER, unreadable)
        return _end(result, "maschine_nicht_freigegeben", EXIT_MACHINE,
                    f"Dieser Rechner ({state.machine_name() or 'ohne Namen'}) ist für autocue nicht eingerichtet "
                    "(in MusicAutomate: Auto-Cue einrichten)")
    library = paths.LIBRARY_ROOT
    if library is None or not Path(library).is_dir():
        return _end(result, "library_fehlt", EXIT_PRECONDITION,
                    "Keine Library eingerichtet" if library is None else f"Die Library {library} gibt es nicht")
    busy = _busy(result)
    if busy is not None:
        return busy
    missing = environment.missing()
    if missing:
        result.set(missing=list(missing))
        return _end(result, "voraussetzung_fehlt", EXIT_PRECONDITION, f"Es fehlt: {', '.join(missing)}")
    run = trainstate.new_run_id()
    folder = trainstate.run_dir(run)
    _state_io("Laufordner anlegen", lambda: folder.mkdir(parents=True))
    log = trainstate.log_path(run)
    _state_io("Protokoll anlegen", log.touch)
    command = child_command(run, cpu=args.cpu)
    child = spawn_child(command, cwd=folder, env=child_environment(), log=log)
    result.set(run=run, pid=child.pid, log=str(log))
    return _await_start(result, run, child)


def _busy(result: Result) -> int | None:
    lock = locks.train_lock(purpose="lernen")
    if not _state_io("Lernsperre prüfen", lock.probe):
        return None
    holder = lock.holder() or {}
    result.set(pid=holder.get("pid"), run=holder.get("run"))
    return _end(result, "laeuft_schon", EXIT_LOCK, "Ein Lernlauf läuft schon")


def _await_start(result: Result, run: str, child: Any, wait_s: float | None = None) -> int:
    """Wait until status.json shows run (see module docstring); the child's own pid stays in the document."""
    deadline = time.monotonic() + (START_WAIT_S if wait_s is None else wait_s)
    while True:
        try:
            status = trainstate.read_status()
        except trainstate.StatusUnreadable:
            status = None
        if status is not None and status.get("run") == run:
            last = status.get("last") or {}
            if status.get("state") == trainstate.RUNNING or last.get("result") == trainstate.ACCEPTED:
                return _end(result, "ok", EXIT_OK, f"Lernlauf {run} gestartet (Protokoll: {result.fields['log']})")
            if last.get("run") == run:
                return _end(result, "fehler", EXIT_FAILED, last.get("message") or f"Lernlauf {run} beendet")
        exited = child.poll() is not None
        if exited:
            busy = _busy(result)
            if busy is not None:
                return busy
            return _end(result, "fehler", EXIT_FAILED,
                        f"Lernlauf {run} ist nicht angelaufen (siehe {result.fields['log']})")
        if time.monotonic() >= deadline:
            try:
                trainstate.stop_path(run).touch()  # it must not run on unseen once it gets the lock
            except OSError:
                pass
            return _end(result, "fehler", EXIT_FAILED,
                        f"Lernlauf {run} hat sich nicht rechtzeitig gemeldet und wurde abgebrochen "
                        f"(siehe {result.fields['log']})")
        time.sleep(POLL_S)


def child_command(run: str, *, cpu: bool = False) -> list[str]:
    """The child's command line (contract 4.2): this interpreter, -P -B, no path from the user on it."""
    return [sys.executable, "-P", "-B", "-m", "autocue", "lernen", "--lauf", run, *(["--cpu"] if cpu else [])]


def child_environment(environ: dict[str, str] | None = None) -> dict[str, str]:
    """The parent's environment plus the resolved state folder, no bytecode, and the code folder on PYTHONPATH.

    -P keeps the working folder off sys.path and the child works in its run folder, so the
    package is found through PYTHONPATH (as autocue.cmd does it).
    """
    env = dict(os.environ if environ is None else environ)
    env[paths.STATE_ENV] = str(state.state_dir().resolve())
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    root = str(paths.PROJECT_ROOT)
    parts = [part for part in env.get("PYTHONPATH", "").split(os.pathsep) if part]
    env["PYTHONPATH"] = os.pathsep.join([root, *[part for part in parts if part != root]])
    return env


def creation_flags(*, breakaway: bool) -> int:
    """Windows creationflags of the child (never DETACHED_PROCESS)."""
    flags = CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP | BELOW_NORMAL_PRIORITY_CLASS
    return flags | CREATE_BREAKAWAY_FROM_JOB if breakaway else flags


def popen_options(*, windows: bool, breakaway: bool = True) -> dict[str, Any]:
    """The detaching Popen keywords besides the command, cwd, env and the log."""
    options: dict[str, Any] = {"stdin": subprocess.DEVNULL, "close_fds": True}
    if windows:
        options["creationflags"] = creation_flags(breakaway=breakaway)
    else:
        options["start_new_session"] = True
    return options


def spawn_child(command: list[str], *, cwd: Path, env: dict[str, str], log: Path,
                popen: Callable[..., Any] = subprocess.Popen, windows: bool | None = None) -> Any:
    """Start the child detached, its stdout and stderr into log; on Windows retry without breakaway."""
    windows = sys.platform == "win32" if windows is None else windows
    with open(log, "ab") as out:
        options = popen_options(windows=windows)
        try:
            return popen(command, cwd=cwd, env=env, stdout=out, stderr=subprocess.STDOUT, **options)
        except OSError:
            if not windows:
                raise
            options = popen_options(windows=True, breakaway=False)  # a job that forbids breaking away
            return popen(command, cwd=cwd, env=env, stdout=out, stderr=subprocess.STDOUT, **options)


# --------------------------------------------------------------------------- --auto, --abbrechen, --lauf


def _auto(args: argparse.Namespace, result: Result) -> int:
    if not state.machine_allowed():
        if unreadable := trainstate.state_unreadable():  # the setup file could not be read at all
            return _end(result, "ledger_fehler", EXIT_LEDGER, unreadable)
        return _end(result, "maschine_nicht_freigegeben", EXIT_MACHINE,
                    f"Dieser Rechner ({state.machine_name() or 'ohne Namen'}) ist für autocue nicht eingerichtet")
    busy = _busy(result)
    if busy is not None:
        return busy
    return _end(result, "nicht_faellig", EXIT_OK, "Automatisches Lernen gibt es nicht – nichts gestartet.")


def _abbrechen(args: argparse.Namespace, result: Result) -> int:
    result.set(stop_requested=False)
    lock = locks.train_lock(purpose="lernen")
    holder = (lock.holder() or {}) if _state_io("Lernsperre prüfen", lock.probe) else None
    run = None if holder is None else holder.get("run")
    if holder is None or run is None or not trainstate.RUN_ID.fullmatch(str(run)):
        return _end(result, "ok", EXIT_OK, "Es läuft kein Lernlauf.")
    stop = trainstate.stop_path(run)

    def request_stop() -> None:
        stop.parent.mkdir(parents=True, exist_ok=True)
        stop.touch()

    _state_io("Stoppdatei anlegen", request_stop)
    result.set(stop_requested=True, run=run, pid=holder.get("pid"), log=str(trainstate.log_path(run)))
    return _end(result, "ok", EXIT_OK, f"Abbruch von Lernlauf {run} angefordert.")


def _child(run: str, cpu: bool) -> int:
    from autocue import train

    if not trainstate.RUN_ID.fullmatch(run) or not trainstate.run_dir(run).is_dir():
        print(f"Unbekannter Lernlauf {run!r}", file=sys.stderr)
        return EXIT_USAGE
    if not state.machine_allowed():
        print("Dieser Rechner ist für autocue nicht eingerichtet", file=sys.stderr)
        return EXIT_MACHINE
    return train.child_main(run, force_cpu=cpu)


def _end(result: Result, reason: str, code: int, message: str) -> int:
    result.set(learning=trainstate.safe_learning_object())
    if code != EXIT_OK:
        return result.fail(reason, code, message)
    print(message)
    return result.finish(reason, code, message=message)
