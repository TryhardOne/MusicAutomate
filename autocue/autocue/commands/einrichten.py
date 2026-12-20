"""autocue einrichten: check a library for learning, and set this computer up for it (contract "Einrichtung", 3).

    autocue einrichten --pruefen --library DIR [--ergebnis E] [--json]   # reads only (scan cache aside)
    autocue einrichten --library DIR [--ergebnis E] [--json]             # writes <state>/einrichtung.json

Binding: docs/contract_autocue_ma_einrichtung.md (sections 0, 2, 3). One format for both,
"autocue-einrichten/1", with "action": "pruefen" | "einrichten". On the argparse level nothing
but the command name is required (contract 0.1): a missing --library is found by the handler
and ends as "aufruffehler" (exit 2) WITH a document.

--pruefen (any computer, also while Serato or a training run is running): phase "liste", then
one progress event per MP3; the library is scanned through the scan cache of the state folder
(saved every trainset.SAVE_EVERY = 500 files and at the end) and counted by autocue.trainset -
the same choice of examples the training run makes. With a ledger the choice runs the
processing pass without appending (corrections.run_pass, append=False): it reads every file the
ledger points to, also outside --library, and digests it, so the digest cache of the state
folder (cache/digests.jsonl) is written as well. These two caches are the only writes.
"environment" comes from
autocue.environment (the function "lernen --neu" uses as well), "minimum" from
trainset.minimum_examples. reason "ok" (exit 0) also when "ready" is false; "problems" names
what keeps it from being ready. A library that does not exist or is unsuitable is not scanned
(its counts stay 0). Only a usage error (2) or an unusable state folder or ledger (6, e.g. a
lost ledger whose mirror survived) end otherwise.

Writing (--library without --pruefen), the checks in the contract's order: --library missing or
given more than once (aufruffehler 2, for --pruefen as well) -> not Windows (nicht_unterstuetzt
8) -> no such folder (library_fehlt 8) -> the library holds the state folder, the code folder or
the --ergebnis file (library_ungeeignet 8) -> on a computer outside ALLOWED_MACHINES the library
is the owner's (inside DEFAULT_LIBRARY_ROOT: fremd_beschrieben 8) -> a training run holds
train.lock (laeuft_schon 5, with its pid and run) -> the write lock is not free within
LOCK_WAIT_S (sperre_belegt 5) -> the state folder cannot be written (ledger_fehler 6). Under the
write lock the setup file is then written atomically (settings.write_setup). Models, ledger and
caches stay. This process goes on with the library it started with; "setup" in the document is
what the NEXT process sees (paths.resolve on the same environment), with "changed" and
"previous_library_root".
Heavy modules (torch, sklearn, librosa) are never imported here.
"""

import argparse
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from autocue import environment, locks, paths, settings, state
from autocue.commands._common import (
    EXIT_LEDGER,
    EXIT_LOCK,
    EXIT_OK,
    EXIT_PRECONDITION,
    EXIT_USAGE,
    JsonProgress,
    Result,
    add_machine_options,
)
from autocue.commands.durchgang import serato_status, warn
from autocue.commands.status import UNKNOWN_MODEL, UNKNOWN_SERATO, model_status

FORMAT = "autocue-einrichten/1"
FEATURES = ("einrichten/1",)
LOCK_WAIT_S = 10.0  # contract 3.3 point 6: how long the write lock may stay busy before sperre_belegt

UNGEEIGNET, FREMD, FEHLT = "library_ungeeignet", "fremd_beschrieben", "library_fehlt"
NOT_SUPPORTED, PACKAGES = "nicht_unterstuetzt", "voraussetzung_fehlt"
TOO_FEW, NOT_ON_BARS = "zu_wenig_beispiele", "cues_nicht_auf_takt"  # only in "problems", never a reason


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "einrichten",
        help="Library prüfen bzw. diesen Rechner für autocue einrichten",
        description=(
            "Mit --pruefen: liest die Library (nur lesend) und zählt, woraus autocue lernen könnte.\n"
            "Ohne --pruefen: richtet diesen Rechner mit dieser Library ein (schreibt einrichtung.json im\n"
            "Zustandsordner; Modelle, Ledger und Caches bleiben). Nur unter Windows."
        ),
    )
    parser.add_argument("--pruefen", action="store_true", help="nur prüfen und zählen, nichts einrichten")
    # append: a second --library is found by the handler (contract 0.1), argparse would keep the last one
    parser.add_argument("--library", type=Path, action="append", metavar="DIR",
                        help="der Ordner der Musik-Library (Pflicht, genau einmal)")
    add_machine_options(parser)
    parser.set_defaults(handler=run)


def run(args: argparse.Namespace, serato_check: Callable[[], list[str]]) -> int:
    """The handler of "einrichten"."""
    action = "pruefen" if args.pruefen else "einrichten"
    with Result(FORMAT, args, items="files") as result:
        result.set(action=action, host=state.machine_name(), state_dir=str(state.state_dir()),
                   model=dict(UNKNOWN_MODEL), serato=dict(UNKNOWN_SERATO))
        result.set(model=model_status())
        serato, problem = serato_status(serato_check)
        warn(problem)
        result.set(serato=serato)
        if not args.library:
            return result.fail("aufruffehler", EXIT_USAGE, "--library fehlt: welcher Ordner ist die Library?")
        if len(args.library) > 1:
            return result.fail("aufruffehler", EXIT_USAGE,
                               f"--library ist {len(args.library)}-mal angegeben: welcher Ordner ist die Library?")
        library = Path(os.path.abspath(args.library[0]))
        if args.pruefen:
            return _pruefen(args, result, library)
        return _einrichten(args, result, library)
    return result.exit_code  # an exception mapped by exit_for ended the block


# --------------------------------------------------------------------------- --pruefen


def _pruefen(args: argparse.Namespace, result: Result, library: Path) -> int:
    from autocue import trainset  # the ledger, corrections and the scan only when they are needed
    from autocue.ledger import Ledger
    from autocue.scancache import ScanCache

    env = environment.environment()
    exists = library.is_dir()
    unsuitable = library_problem(library, args.ergebnis) if exists else None
    protected = [str(folder) for folder in paths.music_folders(library, paths.LIBRARY_FROM_SETUP)]
    minimum = trainset.minimum_examples()
    counts: dict[str, Any] = _no_counts()
    other_audio: dict[str, int] = {}
    candidates = 0
    progress = JsonProgress.for_args(args)
    progress.emit("phase", name="liste")
    if exists and unsuitable is None:
        ledger = Ledger()
        ledger.check_not_lost()  # a lost ledger ends here (exit 6), before a long scan
        scans = ScanCache(library_root=library)
        try:
            scan = trainset.scan_library(library, scans=scans, progress=progress.progress)
            selection = trainset.select(scan, ledger, library_root=library, scans=scans)
        except OSError as exc:  # the scan and digest caches of the state folder cannot be written
            return result.fail("ledger_fehler", EXIT_LEDGER, f"Zustandsordner nicht beschreibbar: {exc}")
        counts, other_audio, candidates = selection.summary(), selection.other_audio, selection.candidates
    problems = []
    if not env["supported"]:
        problems.append(NOT_SUPPORTED)
    if env["missing"]:
        problems.append(PACKAGES)
    if not exists:
        problems.append(FEHLT)
    elif unsuitable is not None:
        problems.append(unsuitable[0])
    elif counts["examples"] < minimum:
        # enough cued tracks, but too few of them with a cue on a bar line (contract 3.2)
        problems.append(NOT_ON_BARS if candidates >= minimum else TOO_FEW)
    result.set(
        environment=env,
        library={"root": str(library), "exists": exists, "protected": protected, "suitable": unsuitable is None,
                 "problem": None if unsuitable is None else unsuitable[1],
                 **{key: value for key, value in counts.items() if key != "folders"},
                 "other_audio": other_audio, "folders": counts["folders"]},
        minimum={"examples": minimum, "source": trainset.MINIMUM_SOURCE},
        ready=not problems,
        problems=problems,
    )
    _print_check(library, exists, unsuitable, counts | {"other_audio": other_audio}, minimum, problems, env)
    return result.finish("ok", EXIT_OK)


def _no_counts() -> dict[str, Any]:
    return {
        "mp3": 0, "grid": 0, "cued": 0, "examples": 0, "tool_only": 0, "excluded": 0, "unreadable": 0, "cues": 0,
        "cues_reachable": 0, "cues_unreachable": {"off_bar": 0, "outside": 0, "duplicate_bar": 0},
        "cues_per_track": None, "named": {"last 32": 0, "last 24": 0, "last 16": 0}, "cue_names_top": [],
        "folders": {},
    }


_PROBLEM_TEXT = {
    NOT_SUPPORTED: "autocue lernt nur unter Windows",
    PACKAGES: "es fehlen Pakete oder ffmpeg",
    FEHLT: "den Ordner gibt es nicht",
    UNGEEIGNET: "der Ordner taugt nicht als Library",
    FREMD: "die Library gehört einem anderen Rechner",
    TOO_FEW: "zu wenige Lernbeispiele",
    NOT_ON_BARS: "zu wenige Cues liegen auf einem Taktanfang des Serato-Rasters",
}


def _print_check(library: Path, exists: bool, unsuitable: tuple[str, str] | None, counts: dict[str, Any],
                 minimum: int, problems: list[str], env: dict[str, Any]) -> None:
    print(f"Library: {library}")
    if not exists or unsuitable is not None:
        print(f"  {unsuitable[1] if unsuitable else _PROBLEM_TEXT[FEHLT]}")
    else:
        unreachable = counts["cues_unreachable"]
        print(f"  MP3-Dateien: {counts['mp3']}, mit Serato-Raster: {counts['grid']}, "
              f"davon mit Hot Cues: {counts['cued']}")
        print(f"  Lernbeispiele: {counts['examples']} (mindestens {minimum}, technische Untergrenze)")
        print(f"  Cues auf einem Taktanfang: {counts['cues_reachable']} von {counts['cues']}; nicht erreichbar: "
              f"{unreachable['off_bar']} neben dem Takt, {unreachable['outside']} außerhalb, "
              f"{unreachable['duplicate_bar']} doppelt im Takt")
        print(f"  nur Auto-Cues: {counts['tool_only']}, ausgeschlossen: {counts['excluded']}, "
              f"nicht lesbar: {counts['unreadable']}")
        if counts["other_audio"]:
            other = ", ".join(f"{n} {ext}" for ext, n in counts["other_audio"].items())
            print(f"  andere Formate (autocue liest nur MP3): {other}")
    if env["missing"]:
        print(f"Es fehlt: {', '.join(env['missing'])}")
    print("Bereit zum Lernen." if not problems else
          "Nicht bereit: " + "; ".join(_PROBLEM_TEXT.get(name, name) for name in problems) + ".")


# --------------------------------------------------------------------------- writing the setup


def _einrichten(args: argparse.Namespace, result: Result, library: Path) -> int:
    platform = paths.platform_name()
    if platform != environment.SUPPORTED_PLATFORM:
        return result.fail(NOT_SUPPORTED, EXIT_PRECONDITION, f"autocue wird nur unter Windows eingerichtet "
                           f"(dieses System: {platform}) – nichts geändert")
    if not library.is_dir():
        return result.fail(FEHLT, EXIT_PRECONDITION, f"Den Ordner {library} gibt es nicht – nichts geändert")
    problem = library_problem(library, args.ergebnis)
    if problem is not None:
        return result.fail(problem[0], EXIT_PRECONDITION, f"{problem[1]} – nichts geändert")
    try:
        training = locks.train_lock(purpose="einrichten")
        if training.probe():
            holder = training.holder() or {}
            result.set(pid=holder.get("pid"), run=holder.get("run"))
            return result.fail("laeuft_schon", EXIT_LOCK, "Ein Lernlauf läuft gerade – erst danach einrichten "
                               "(oder ihn abbrechen); nichts geändert")
        with locks.write_lock(purpose="einrichten", timeout_s=LOCK_WAIT_S):
            _, previous = settings.write_setup(library, machine=state.machine_name())
    except (OSError, paths.StateError) as exc:  # LockBusyError is neither: sperre_belegt (5) through exit_for
        return result.fail("ledger_fehler", EXIT_LEDGER, f"Zustandsordner nicht beschreibbar: {exc}")
    changed = previous is None or os.path.normcase(str(previous)) != os.path.normcase(str(library))
    result.set(setup=setup_of_next_process(), changed=changed,
               previous_library_root=None if previous is None else str(previous))
    print(f"Eingerichtet: {library}" if changed else f"Unverändert eingerichtet: {library}")
    return result.finish("ok", EXIT_OK)


def library_problem(library: Path, ergebnis: Path | None) -> tuple[str, str] | None:
    """(reason, German text) when library cannot be this computer's library (contract 3.3, points 4 and 4a), else None.

    library_ungeeignet: it holds the state folder, the code folder or the --ergebnis file (every
    later call would then refuse its own result file: exit 2 without a document).
    fremd_beschrieben: on a computer outside ALLOWED_MACHINES, it is the owner's library or lies
    in it (one computer writes per library: the ledger of autocue's cues is kept per computer).
    """
    held = [("den Zustandsordner", state.state_dir()), ("den Code-Ordner", paths.PROJECT_ROOT)]
    if ergebnis is not None:
        held.append(("die Ergebnisdatei", Path(ergebnis)))
    for what, path in held:
        if paths.is_inside(path, library):
            return UNGEEIGNET, (f"Die Library {library} enthält {what} {path}; autocue legt dort nichts an – "
                                "bitte den Ordner wählen, der nur die Musik enthält")
    owner = paths.DEFAULT_LIBRARY_ROOT  # None without an owner file: then there is no owner's library to keep out
    if owner is not None and state.machine_name() not in paths.ALLOWED_MACHINES and paths.is_inside(library, owner):
        return FREMD, (f"Die Library {library} ist die des Rechners {', '.join(paths.ALLOWED_MACHINES)} ({owner}); "
                       "je Library setzt nur ein Rechner Cues – bitte eine eigene Library wählen")
    return None


def setup_of_next_process() -> dict[str, Any]:
    """The envelope field "setup" as the next autocue process will see it (same environment, setup file now)."""
    resolution = paths.resolve(os.environ, test_mode=paths.test_mode())
    setup, warning = settings.read_setup()
    return {
        "done": setup is not None,
        "machine": state.machine_name(),
        "machine_allowed": state.machine_allowed(),
        "library_root": None if resolution.library_root is None else str(resolution.library_root),
        "library_source": resolution.library_source,
        "protected": [str(folder) for folder in paths.music_folders(resolution.library_root,
                                                                     resolution.library_source)],
        "warning": warning,
    }
