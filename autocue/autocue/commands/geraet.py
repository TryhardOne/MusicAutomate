"""autocue geraet: would a training run use the graphics card NOW? (contract Einrichtung 3.4)

    autocue geraet [--ergebnis E] [--json]

Reads only: writes nothing, holds no lock, needs no setup, runs on every computer, also while a
training run or Serato runs. It imports torch (seconds; much longer right after an
installation). The answer comes from autocue.device.probe(), the function "lernen --neu"
decides its device with, so the dialog and the run cannot disagree.

Result document (--json / --ergebnis): "format": "autocue-geraet/1", reason always "ok" (exit 0;
only a usage error ends with 2), with "device" ("cuda" | "cpu" | null), "problem" (null exactly
for "cuda": torch_fehlt | kein_cuda_build | keine_karte | karte_nicht_nutzbar | karte_voll - the
last: the probe computation ran out of card memory, another program holds it right now), "detail"
(one line of torch's message, at most 300 characters), "torch", "cuda_build" and "gpu" ({"name",
"memory_bytes", "capability"} of the first card, null while torch.cuda.is_available() is false,
and also at karte_nicht_nutzbar or karte_voll when reading these data of the card already failed).
"""

import argparse
from collections.abc import Callable

from autocue import state
from autocue.commands._common import EXIT_OK, Result, add_machine_options
from autocue.commands.durchgang import serato_status, warn
from autocue.commands.status import UNKNOWN_MODEL, UNKNOWN_SERATO, model_status

FORMAT = "autocue-geraet/1"
FEATURES = ("geraet/1",)

TEXT = {
    "torch_fehlt": "torch ist nicht installiert",
    "kein_cuda_build": "installiert ist die torch-Variante ohne Grafikkarten-Unterstützung",
    "keine_karte": "keine nutzbare NVIDIA-Grafikkarte gefunden (oder der Treiber fehlt bzw. ist zu alt)",
    "karte_nicht_nutzbar": "die Grafikkarte lässt sich mit dieser torch-Variante nicht nutzen",
    "karte_voll": "der Grafikspeicher ist gerade voll – ein anderes Programm belegt ihn",
}


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "geraet",
        help="zeigen, ob ein Lernlauf jetzt die Grafikkarte nutzen würde",
        description="Prüft, ob ein Lernlauf jetzt mit der Grafikkarte rechnen würde (nur lesend; lädt torch).",
    )
    add_machine_options(parser)
    parser.set_defaults(handler=run)


def run(args: argparse.Namespace, serato_check: Callable[[], list[str]]) -> int:
    """The handler of "geraet"."""
    from autocue import device

    with Result(FORMAT, args, items="files") as result:
        result.set(host=state.machine_name(), state_dir=str(state.state_dir()), model=dict(UNKNOWN_MODEL),
                   serato=dict(UNKNOWN_SERATO))
        result.set(model=model_status())
        serato, problem = serato_status(serato_check)
        warn(problem)
        result.set(serato=serato)
        found = device.probe()
        result.set(**found)
        print(_text(found))
        return result.finish("ok", EXIT_OK)
    return result.exit_code  # an exception mapped by exit_for ended the block


def _text(found: dict) -> str:
    if found["device"] == "cuda":
        gpu = found["gpu"] or {}
        return f"Ein Lernlauf würde die Grafikkarte nutzen: {gpu.get('name')} (torch {found['torch']})."
    reason = TEXT.get(found["problem"], found["problem"])
    detail = f" ({found['detail']})" if found["detail"] else ""
    return f"Ein Lernlauf würde OHNE Grafikkarte rechnen – nicht empfohlen: {reason}{detail}."
