"""autocue lernstand: the state of the training runs (contract Einrichtung 5).

    autocue lernstand [--ergebnis E] [--json]

Reads only <state>/train/status.json, probes <state>/locks/train.lock (without writing its
.info and without waiting) and reads the registry for "model"; no scan, no torch, writes
nothing. reason "ok" (exit 0), except "ledger_fehler" (6) when the state folder cannot be read.
The learning object (autocue.trainstate.learning_object) is under "learning", as in status.
"""

import argparse
from collections.abc import Callable
from typing import Any

from autocue import state, trainstate
from autocue.commands._common import EXIT_LEDGER, EXIT_OK, Result, add_machine_options
from autocue.commands.durchgang import serato_status, warn
from autocue.commands.status import UNKNOWN_MODEL, UNKNOWN_SERATO, model_status

FORMAT = "autocue-lernstand/1"
FEATURES = ("lernstand/1",)


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "lernstand",
        help="zeigen, ob ein Lernlauf läuft und wie der letzte ausging",
        description="Zeigt, ob gerade ein Lernlauf läuft (Phase, Fortschritt) und wie der letzte ausging (nur lesend).",
    )
    add_machine_options(parser)
    parser.set_defaults(handler=run)


def run(args: argparse.Namespace, serato_check: Callable[[], list[str]]) -> int:
    """The handler of "lernstand"."""
    with Result(FORMAT, args, items="files") as result:
        result.set(host=state.machine_name(), state_dir=str(state.state_dir()), model=dict(UNKNOWN_MODEL),
                   serato=dict(UNKNOWN_SERATO), learning=dict(trainstate.IDLE))
        result.set(model=model_status())
        serato, problem = serato_status(serato_check)
        warn(problem)
        result.set(serato=serato)
        try:
            learning = trainstate.learning_object()
        except OSError as exc:
            return result.fail("ledger_fehler", EXIT_LEDGER, f"Zustandsordner nicht lesbar: {exc}")
        result.set(learning=learning)
        print(text_of(learning))
        return result.finish("ok", EXIT_OK)
    return result.exit_code  # an exception mapped by exit_for ended the block


def text_of(learning: dict[str, Any]) -> str:
    """The German lines of lernstand."""
    lines = []
    if learning["state"] == trainstate.RUNNING:
        progress = ""
        if learning.get("phase"):
            progress = f": Phase {learning['phase_n']}/{learning['phase_total']} {learning['phase']}"
            if learning.get("total"):
                progress += f", {learning['done']} von {learning['total']} {learning['unit']}"
            if learning.get("detail"):
                progress += f" ({learning['detail']})"
        stop = " – Abbruch angefordert" if learning.get("stop_requested") else ""
        lines.append(f"Lernlauf {learning['run']} läuft{progress}{stop}.")
    elif learning["state"] == trainstate.BROKEN:
        lines.append(learning.get("detail") or "Lernzustand nicht lesbar.")
    else:
        lines.append("Es läuft kein Lernlauf.")
    last = learning.get("last")
    if last:
        lines.append(f"Letzter Lauf {last.get('run')}: {last.get('result')} – {last.get('message')}")
    return "\n".join(lines)
