"""Attrappe <-> echtes mitgeliefertes autocue (04.12.2026).

Anlass: Die MusicAutomate-Haelfte wurde gegen tests/fake_autocue gebaut,
waehrend das neue autocue gleichzeitig entstand. Ursache der
Sorge: driftet die Attrappe vom echten Programm weg, bleiben alle Tests gruen
und die App scheitert beim Nutzer. Beim Zusammenbau (Stufe int, 04.12.2026)
zeigte genau dieser Test zehn und mehr Abweichungen (u. a. ein Modell auf
einem nicht eingerichteten Rechner, Mindestzahl 3 statt 7, zusaetzliche
Gruende bei fehlender Library). Absicht:
* EIN Vertragstest: JEDER Befehl, den die Bruecke aufruft (status, vorschlag,
  zurueck, modell, einrichten --pruefen, einrichten, geraet, lernen
  --neu/--auto/--abbrechen, lernstand), in den Zustaenden "nicht
  eingerichtet" und "eingerichtet, kein Modell" an Attrappe und echtes
  autocue: Formatname, Grund, Exit-Code, alle Schluessel der obersten Ebene,
  features, die Schluessel jedes Objekts (setup, model, serato, learning,
  last, library, environment, minimum, gpu, ein Eintrag von files) und die
  Werte, die die App deutet (setup.done/machine_allowed, model.available,
  problems, ready, minimum.examples, die Zahlen einer nicht gescannten
  Library).
* Der Verbundtest mit Lernlauf steht in tests/test_autocue_real_learning.py.
Beide nehmen den Interpreter aus MA_AUTOCUE_PYTHON (der Python-Interpreter
einer Umgebung mit den autocue-Paketen), setzen AUTOCUE_STATE_DIR,
AUTOCUE_MACHINE, AUTOCUE_PLATFORM=win32 und PYTEST_CURRENT_TEST (Testmodus des
echten autocue) und ueberspringen sich ohne die Variable bzw. ohne
<repo>/autocue. Nie der echte Zustand, nie echte Musik: Zustand und Library
liegen in tmp_path.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from musicautomate.core import autocue_bridge as bridge

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FAKE_DIR = PROJECT_ROOT / "tests" / "fake_autocue"
REAL_DIR = PROJECT_ROOT / "autocue"
MACHINE = "DJ-LAPTOP"
# Unbekannte Felder darf jeder Leser ignorieren; "fake" ist das Echo der Attrappe.
IGNORED_TOP = frozenset({"fake"})
NO_SCAN_FIELDS = ("mp3", "grid", "cued", "examples", "tool_only", "excluded", "unreadable", "cues",
                  "cues_reachable")
RUN_ID = "20261204-101500"


def real_python() -> str:
    """Interpreter des echten autocue aus MA_AUTOCUE_PYTHON; sonst skip."""
    python = os.environ.get("MA_AUTOCUE_PYTHON", "").strip()
    if not python:
        pytest.skip("MA_AUTOCUE_PYTHON nicht gesetzt (Interpreter des echten autocue)")
    if not (REAL_DIR / "autocue" / "__main__.py").is_file():
        pytest.skip(f"kein mitgeliefertes autocue unter {REAL_DIR}")
    return python


def clean_env() -> dict:
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("FAKE_AUTOCUE_", "AUTOCUE_")) and k != "PYTHONPATH"}
    env.update(PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
    return env


def call(python: str, folder: Path, env: dict, args: list[str], target: Path) -> tuple[int, dict | None]:
    env = dict(env, PYTHONPATH=str(folder))
    target.unlink(missing_ok=True)
    proc = subprocess.run([python, "-P", "-B", "-m", "autocue", *args, "--ergebnis", str(target)],
                          cwd=str(folder), env=env, capture_output=True, text=True, timeout=300)
    doc = json.loads(target.read_text(encoding="utf-8")) if target.is_file() else None
    return proc.returncode, doc


class World:
    """Eine Seite (echt oder Attrappe): Interpreter, Ordner, Umgebung, Library."""

    def __init__(self, python: str, folder: Path, env: dict, library: Path, out: Path) -> None:
        self.python, self.folder, self.env, self.library, self.out = python, folder, env, library, out

    def __call__(self, args: list[str]) -> tuple[int, dict | None]:
        args = [a.replace("{library}", str(self.library)).replace("{root}", str(self.out.parent))
                .replace("{liste}", str(self.out.parent / "liste.txt")) for a in args]
        return call(self.python, self.folder, self.env, args, self.out)


@pytest.fixture
def worlds(tmp_path):
    """(echt, Attrappe): je eigener Zustandsordner und eigene Library, derselbe
    Rechnername, KEINE Library aus der Umgebung (wie bei einem neuen Nutzer)."""
    python = real_python()
    sides = []
    for name, py, folder in (("echt", python, REAL_DIR), ("fake", sys.executable, FAKE_DIR)):
        root = tmp_path / name
        library = root / "welt" / "Musik"
        (library / "Techno").mkdir(parents=True)
        track = library / "Techno" / "A - B.mp3"
        track.write_bytes(b"")
        (root / "liste.txt").write_text(json.dumps({"path": str(track)}) + "\n", encoding="utf-8")
        if name == "echt":
            # ffmpeg liegt in der Umgebung des Interpreters (sonst fehlt es
            # in environment.missing — eine Eigenschaft des Rechners, nicht des Vertrags).
            # AUTOCUE_ALLOWED_MACHINES: STUDIOPC ist der freigegebene Rechner
            # (wie die Attrappe; das echte autocue beachtet es nur im Testmodus).
            # AUTOCUE_OWNER_FILE: die neutrale Besitzerdatei der Suite
            # (tests/conftest.py) - clean_env nimmt alle AUTOCUE_* weg.
            env = dict(clean_env(), AUTOCUE_STATE_DIR=str(root / "state"), AUTOCUE_MACHINE=MACHINE,
                       AUTOCUE_ALLOWED_MACHINES="STUDIOPC", AUTOCUE_OWNER_FILE=os.environ["AUTOCUE_OWNER_FILE"],
                       AUTOCUE_PLATFORM="win32", PYTEST_CURRENT_TEST="test_autocue_contract (call)",
                       PATH=os.pathsep.join([os.path.dirname(python), os.environ.get("PATH", "")]))
        else:
            env = dict(clean_env(), FAKE_AUTOCUE_STATE_DIR=str(root / "state"), FAKE_AUTOCUE_MACHINE=MACHINE)
        sides.append(World(py, folder, env, library, root / "out.json"))
    return tuple(sides)


def _keys(value) -> set:
    return set(value) if isinstance(value, dict) else set()


_PATH = re.compile(r"(?:[A-Za-z]:)?[/\\][^\s'\"()]*")
_DIGITS = re.compile(r"\d+")


def fixed_text(value):
    """Ein fester Meldungstext ohne das, was je Welt anders ist: Pfade, dann
    Ziffern (Zeiten, PIDs, Versionen, Fehlernummern). Stufe int2:
    der Vertragstest vergleicht feste Texte kuenftig woertlich."""
    if not isinstance(value, str):
        return value
    return _DIGITS.sub("#", _PATH.sub("<Pfad>", value))


def _texts(doc: dict) -> dict:
    """Die festen Texte eines Dokuments: message, setup.warning, model.warning,
    library.problem, learning.last.message, learning.detail bei state
    "fehler" (sonst ist detail freier Fortschrittstext, Vertrag 5) und
    (vorschlag, zurueck) die message jeder Datei. learning.* seit der
    Stufe int2: die App zeigt last.message bei "fehler"
    als eigene Zeile im Ergebnis des Dialogs."""
    found = {"message": doc.get("message")}
    for outer, inner in (("setup", "warning"), ("model", "warning"), ("library", "problem")):
        if isinstance(doc.get(outer), dict):
            found[f"{outer}.{inner}"] = doc[outer].get(inner)
    learning = doc.get("learning")
    if isinstance(learning, dict):
        if learning.get("state") == "fehler":
            found["learning.detail"] = learning.get("detail")
        if isinstance(learning.get("last"), dict):
            found["learning.last.message"] = learning["last"].get("message")
    if doc.get("format") in ("autocue-vorschlag/1", "autocue-zurueck/1"):
        found["files.message"] = [item.get("message") for item in doc.get("files") or ()]
    return {key: fixed_text(value) if not isinstance(value, list) else [fixed_text(v) for v in value]
            for key, value in found.items()}


def assert_agree(real: dict | None, fake: dict | None, real_code: int, fake_code: int, args, *,
                 machine: str = MACHINE) -> None:
    """Attrappe und echtes autocue liefern dasselbe Dokument im Sinne des Vertrags."""
    assert (real is None) == (fake is None), (args, real_code, fake_code)
    assert real_code == fake_code, args
    if real is None:
        return
    assert (real["format"], real["reason"], real["exit"]) == (fake["format"], fake["reason"], fake["exit"]), args
    assert _keys(real) - IGNORED_TOP == _keys(fake) - IGNORED_TOP, (args, _keys(real) ^ _keys(fake))
    assert real["features"] == fake["features"], args
    assert real["host"] == fake["host"] == machine, args
    real_texts, fake_texts = _texts(real), _texts(fake)
    assert real_texts == fake_texts, (args, {k: (real_texts.get(k), fake_texts.get(k))
                                             for k in real_texts.keys() | fake_texts.keys()
                                             if real_texts.get(k) != fake_texts.get(k)})
    assert _keys(real["setup"]) == _keys(fake["setup"]), args
    for key in ("done", "machine", "machine_allowed", "library_source"):
        assert real["setup"][key] == fake["setup"][key], (args, key)
    assert (real["setup"]["library_root"] is None) == (fake["setup"]["library_root"] is None), args
    if "model" in real:  # zurueck sieht das Modell nicht an
        assert _keys(real["model"]) == _keys(fake["model"]), (args, real["model"], fake["model"])
        assert real["model"]["available"] == fake["model"]["available"], args
        assert (real["model"]["version"] is None) == (fake["model"]["version"] is None), args
    if "serato" in real:
        assert _keys(real["serato"]) == _keys(fake["serato"]), args
    if "learning" in real:
        learning, other = real["learning"], fake["learning"]
        assert _keys(learning) == _keys(other), (args, _keys(learning) ^ _keys(other))
        assert learning["state"] == other["state"], args
        assert (learning["last"] is None) == (other["last"] is None), args
    for key in ("environment", "minimum", "library"):
        if key in real:
            assert _keys(real[key]) == _keys(fake[key]), (args, key, _keys(real[key]) ^ _keys(fake[key]))
    if "library" in real:
        lib, other = real["library"], fake["library"]
        for key in ("exists", "suitable"):
            assert lib[key] == other[key], (args, key)
        assert _keys(lib["cues_unreachable"]) == _keys(other["cues_unreachable"]), args
        assert _keys(lib["named"]) == _keys(other["named"]), args
        assert (lib["cues_per_track"] is None) == (other["cues_per_track"] is None), args
        if not lib["exists"] or not lib["suitable"]:
            # Vertrag 3.2: nicht gescannt -> alle Zahlen 0, cues_per_track null
            for value in (lib, other):
                assert [value[k] for k in NO_SCAN_FIELDS] == [0] * len(NO_SCAN_FIELDS), (args, value)
                assert value["cues_per_track"] is None, args
        assert (real["ready"], real["problems"]) == (fake["ready"], fake["problems"]), args
        assert real["minimum"]["examples"] == fake["minimum"]["examples"], args
    if real["format"] == "autocue-geraet/1":
        assert real["device"] in ("cuda", "cpu", None) and fake["device"] in ("cuda", "cpu", None)
    if isinstance(real.get("pointer"), dict) or isinstance(fake.get("pointer"), dict):
        # modell: der Zeiger traegt dieselben Felder, gesetzt wo echt gesetzt
        pointer, other = real.get("pointer") or {}, fake.get("pointer") or {}
        assert _keys(pointer) == _keys(other), (args, pointer, other)
        assert {k: v is None for k, v in pointer.items()} == {k: v is None for k, v in other.items()}, \
            (args, pointer, other)
    if "learning" in real and real["learning"].get("last") and fake["learning"].get("last"):
        assert _keys(real["learning"]["last"]) == _keys(fake["learning"]["last"]), \
            (args, _keys(real["learning"]["last"]) ^ _keys(fake["learning"]["last"]))
    if "counts" in real:
        assert _keys(real["counts"]) == _keys(fake["counts"]), (args, real["counts"], fake["counts"])
    items_key = "versions" if real["format"] == "autocue-modell/1" else "files"
    if real.get(items_key) and fake.get(items_key):
        assert _keys(real[items_key][0]) == _keys(fake[items_key][0]), (args, real[items_key][0], fake[items_key][0])


STATUS = ["status", "--dateiliste", "{liste}", "--durchgang", "--mit-ledger"]
WRITE = ["vorschlag", "--dateiliste", "{liste}", "--schreiben", "--max", "80", "--cpu", "--herkunft", "musicautomate"]
DRY = ["vorschlag", "--dateiliste", "{liste}", "--cpu"]
UNDO = ["zurueck", "--lauf", RUN_ID, "--herkunft", "musicautomate"]

# Rechner N (Vertrag 8): nicht eingerichtet, kein Modell, keine Library.
NOT_SET_UP = [
    STATUS,
    ["status"],
    ["modell"],
    ["modell", "--liste"],
    ["modell", "--verwenden", "v-20990101-0000"],   # gibt es nicht: aufruffehler 2
    ["modell", "--zurueck"],
    ["lernstand"],
    ["lernen", "--abbrechen"],
    ["lernen", "--auto"],                            # Freigabe zuerst: 7
    ["lernen", "--neu"],                             # 7
    ["lernen"],                                      # keine Aktion: aufruffehler MIT Dokument
    ["lernen", "--neu", "--auto"],                   # zwei Aktionen: dito
    ["einrichten", "--pruefen", "--library", "{library}"],       # leer: zu_wenig_beispiele
    ["einrichten", "--pruefen", "--library", "{root}/fehlt"],    # library_fehlt, nichts gescannt
    ["einrichten", "--pruefen", "--library", "{root}"],          # enthaelt den Zustandsordner
    ["einrichten", "--pruefen"],                     # Pflichtangabe fehlt: aufruffehler MIT Dokument
    ["einrichten"],
    ["einrichten", "--library", "{root}/fehlt"],     # library_fehlt 8
    ["einrichten", "--library", "{root}"],           # library_ungeeignet 8
    ["geraet"],
    WRITE,                                           # 7 vor dem Modell
    DRY,                                             # kein_modell 4
    UNDO,                                            # 7
]


@pytest.mark.parametrize("args", NOT_SET_UP, ids=lambda a: " ".join(a))
def test_fake_and_real_agree_on_a_computer_that_is_not_set_up(worlds, args):
    real_side, fake_side = worlds
    real_code, real = real_side(args)
    fake_code, fake = fake_side(args)
    assert_agree(real, fake, real_code, fake_code, args)


# Rechner E (Vertrag 8): eingerichtet (einrichten --library), kein Modell.
SET_UP = [
    ["einrichten", "--library", "{library}"],        # zweiter Aufruf: changed false
    STATUS,
    ["lernstand"],
    ["lernen", "--auto"],                            # nicht_faellig 0
    ["lernen", "--abbrechen"],                       # stop_requested false
    ["modell"],
    ["einrichten", "--pruefen", "--library", "{library}"],
    WRITE,                                           # kein_modell 4
    DRY,                                             # kein_modell 4
    UNDO,                                            # unbekannter Lauf: aufruffehler 2
    ["geraet"],
]


def test_fake_and_real_agree_on_a_computer_that_is_set_up(worlds):
    real_side, fake_side = worlds
    first = ["einrichten", "--library", "{library}"]
    real_code, real = real_side(first)
    fake_code, fake = fake_side(first)
    assert_agree(real, fake, real_code, fake_code, first)
    assert (real["changed"], fake["changed"]) == (True, True)
    assert real["setup"]["done"] and real["setup"]["machine_allowed"]
    for args in SET_UP:
        real_code, real = real_side(args)
        fake_code, fake = fake_side(args)
        assert_agree(real, fake, real_code, fake_code, args)
        if args == first:
            assert (real["changed"], fake["changed"]) == (False, False)


def test_status_counts_name_every_state(worlds):
    """counts nennt jeden Zustand (auch 0) — wie das echte autocue; Leser
    duerfen sich nicht darauf verlassen, dass nur vorkommende stehen."""
    real_side, fake_side = worlds
    _code, real = real_side(STATUS)
    _code, fake = fake_side(STATUS)
    assert set(real["counts"]) == set(fake["counts"]) >= {"bereit", "wartet_auf_serato", "hat_cues", "fehlt"}


@pytest.mark.parametrize("command", [["lernstand"], ["status"]])
def test_an_unreadable_learning_state_is_fehler_with_detail(worlds, command):
    """Bekannter Punkt (Zusammenbau 04.12.2026): learning.detail bei
    state "fehler". Vertrag 5: "fehler" NUR, wenn der Lernzustand selbst
    unlesbar ist. Echt (trainstate.py): detail nennt Datei und Grund, log und
    last sind null. Die Attrappe kannte den Zustand nicht. Die App zeigt den
    detail-Text statt "Details im Log" (es gibt kein Log)."""
    from musicautomate.core import autocue_bridge as bridge
    from musicautomate.core import autocue_view as view
    real_side, fake_side = worlds
    (real_side.out.parent / "state" / "train").mkdir(parents=True)
    (real_side.out.parent / "state" / "train" / "status.json").write_text("{kaputt", encoding="utf-8")
    (fake_side.out.parent / "state").mkdir(parents=True)
    (fake_side.out.parent / "state" / "fake_train.json").write_text("{kaputt", encoding="utf-8")
    real_code, real = real_side(command)
    fake_code, fake = fake_side(command)
    assert_agree(real, fake, real_code, fake_code, command)
    texts = []
    for doc in (real, fake):
        learning = doc["learning"]
        assert (learning["state"], learning["log"], learning["last"]) == ("fehler", None, None)
        assert isinstance(learning["detail"], str) and "nicht lesbar" in learning["detail"]
        result = bridge.BridgeResult(True, "ok", 0, doc, command=command[0])
        snap = view.snapshot_with_learning(view.snapshot_with_setup(view.Snapshot(), doc), result)
        segment, failed = view.learning_segment(snap)
        assert failed and segment == learning["detail"], segment
        texts.append(segment.split(" ist nicht lesbar")[0].rsplit(" ", 1)[0])
    assert texts[0] == texts[1] == "Lernzustand"


def test_an_interrupted_run_reports_the_same_fields(worlds):
    """Anlass: Zusammenbau 04.12.2026. Ursache: der
    Vertragstest verglich nur die Zustaende N und E; ein hart beendeter Lauf
    traegt echt NUR run, finished_at, result, reason, activated, version,
    message, device, device_problem (trainstate.interrupted_last), die
    Attrappe lieferte alle Zaehlfelder dazu. Absicht: dieselben Felder. Echt
    entsteht der Fall wie nach einem Absturz des Kindes: train/status.json
    sagt "laeuft", die Lernsperre ist frei (dasselbe Bild wie
    autocue/tests/test_lernen.py, ein toter Lauf)."""
    real_side, fake_side = worlds
    status = real_side.out.parent / "state" / "train" / "status.json"
    status.parent.mkdir(parents=True)
    status.write_text(json.dumps({"state": "laeuft", "run": RUN_ID, "pid": 999999, "device": "cpu",
                                  "device_problem": "kein_cuda_build",
                                  "updated_at": "2026-12-04T10:20:00+01:00"}), encoding="utf-8")
    fake_side.env.update(FAKE_AUTOCUE_TRAIN_RESULT="fehler:unterbrochen", FAKE_AUTOCUE_TRAIN_POLLS="1")
    for side in worlds:
        assert side(["einrichten", "--library", "{library}"])[0] == 0
    assert fake_side(["lernen", "--neu"])[0] == 0
    real_code, real = real_side(["lernstand"])
    fake_code, fake = fake_side(["lernstand"])
    assert_agree(real, fake, real_code, fake_code, ["lernstand"])
    last = real["learning"]["last"]
    assert (last["result"], last["reason"]) == (fake["learning"]["last"]["result"],
                                                fake["learning"]["last"]["reason"]) == ("fehler", "unterbrochen")


def _until_end(side: World, limit_s: float = 120.0) -> tuple[int, dict]:
    """lernstand, bis kein Lauf mehr laeuft (der echte Lauf endet hier schon im Scan)."""
    import time
    deadline = time.monotonic() + limit_s
    while True:
        code, doc = side(["lernstand"])
        if doc["learning"]["state"] != "laeuft":
            return code, doc
        assert time.monotonic() < deadline, doc["learning"]
        time.sleep(0.5)


def test_a_run_with_too_few_examples_ends_with_the_same_message(worlds):
    """Anlass (Stufe int2): die Attrappe schrieb
    learning.last.message anders als das echte autocue ("Zu wenige
    Lernbeispiele." gegen "Zu wenige Lernbeispiele: 0 (mindestens 7).", echt
    train.py _scan), und der Vertragstest verglich last.message nicht. Die App
    zeigt last.message bei "fehler" als eigene Zeile im Ergebnis. Absicht:
    ein Lauf auf einer Library ohne Lernbeispiel endet auf beiden Seiten mit
    demselben Dokument und demselben Text (Ziffern ausgeblendet)."""
    real_side, fake_side = worlds
    fake_side.env.update(FAKE_AUTOCUE_TRAIN_RESULT="fehler:zu_wenig_beispiele", FAKE_AUTOCUE_TRAIN_POLLS="1")
    for side in worlds:
        assert side(["einrichten", "--library", "{library}"])[0] == 0
        # echt endet der Lauf oft schon, bevor lernen --neu ihn laufen sah:
        # dann "fehler"/1 mit last.message (commands/lernen.py _await_start)
        assert side(["lernen", "--neu"])[0] in (0, 1)
    real_code, real = _until_end(real_side)
    fake_code, fake = _until_end(fake_side)
    assert_agree(real, fake, real_code, fake_code, ["lernstand"])
    for doc in (real, fake):
        last = doc["learning"]["last"]
        assert (last["result"], last["reason"]) == ("fehler", "zu_wenig_beispiele"), last
    assert fixed_text(real["learning"]["last"]["message"]) == "Zu wenige Lernbeispiele: # (mindestens #)."
    # Stufe fein F6.10: ohne Ausblenden - die genannte Zahl liegt auf beiden Seiten unter der Mindestmenge
    for doc in (real, fake):
        count, minimum = map(int, re.findall(r"\d+", doc["learning"]["last"]["message"]))
        assert count < minimum, doc["learning"]["last"]["message"]


def _unusable(root: Path, mode: int) -> list[Path]:
    """chmod mode auf den Zustandsordner und jeden Ordner darin (das echte
    autocue legt Unterordner an, die Attrappe nicht); die Ordner, tiefste zuerst."""
    folders = [Path(d) / n for d, names, _ in os.walk(root) for n in names][::-1] + [root]
    for folder in folders:
        folder.chmod(mode)
    return folders


@pytest.fixture
def no_rights():
    """Rechte entziehen geht nur unter POSIX und nicht als root."""
    if os.name != "posix" or os.geteuid() == 0:
        pytest.skip("Rechte lassen sich hier nicht entziehen")
    taken: list[Path] = []
    yield lambda root, mode: taken.extend(_unusable(root, mode))
    for folder in reversed(taken):
        folder.chmod(0o755)


# Zustandsordner unbrauchbar (Zusammenbau 04.12.2026):
# je Befehl der erwartete Ausgang des echten autocue (Vertrag 2, 3.2,
# 3.3, 5, 8) - nicht lesbar (000) bzw. nicht beschreibbar (555, rekursiv).
# Stufe int2: lernen --neu/--auto und vorschlag --schreiben melden bei
# unlesbarem Zustandsordner ledger_fehler 6 mit dem Text von lernstand (vorher
# maschine_nicht_freigegeben 7: die Einrichtungsdatei liess sich nicht lesen).
UNUSABLE_STATE = {
    0o000: [(["lernstand"], 6), (["lernen", "--abbrechen"], 6), (["lernen", "--neu"], 6), (["lernen", "--auto"], 6),
            (WRITE, 6),
            (["einrichten", "--library", "{library}"], 6), (["einrichten", "--pruefen", "--library", "{library}"], 6),
            (["status"], 6), (STATUS, 6), (["modell"], 0), (["geraet"], 0),
            # Stufe int2: der Zeiger ist nicht lesbar
            (["modell", "--zurueck"], 6), (DRY, 4),
            # Stufe fein F6.1: zurueck meldete hier 7 (die App bot dann "Auto-Cue
            # einrichten" an); modell --verwenden meldete 2 ("gibt es nicht"),
            # unter Python 3.13 "Interner Fehler: PermissionError" (1)
            (UNDO, 6), (["modell", "--verwenden", "v-20261204-1000"], 6)],
    0o555: [(["lernstand"], 0), (["lernen", "--abbrechen"], 0), (["lernen", "--neu"], 6),
            (["einrichten", "--library", "{library}"], 6), (["einrichten", "--pruefen", "--library", "{library}"], 0),
            (["status"], 0), (STATUS, 0), (["modell"], 0), (["geraet"], 0),
            (["modell", "--zurueck"], 2), (DRY, 4)],
}


@pytest.mark.parametrize("mode", sorted(UNUSABLE_STATE), ids=lambda m: "unlesbar" if m == 0 else "schreibgeschuetzt")
def test_fake_and_real_agree_on_an_unusable_state_folder(worlds, no_rights, mode):
    """Anlass: Zusammenbau 04.12.2026. Ursache:
    das echte autocue endete unter Python 3.13 bei unlesbarem Zustandsordner
    mit "Interner Fehler" statt ledger_fehler 6; die Attrappe stuerzte bei
    einem nicht beschreibbaren ohne Dokument ab (lernen --neu, status
    --durchgang) bzw. kannte den unlesbaren gar nicht. Die App zeigte dann
    "autocue hat abgelehnt: fehler" statt des Textes zu ledger_fehler. Absicht:
    beide Seiten liefern je Befehl dasselbe Dokument, mit dem Exit-Code des
    Vertrags."""
    real_side, fake_side = worlds
    first = ["einrichten", "--library", "{library}"]
    for side in worlds:
        assert side(first)[0] == 0
        no_rights(side.out.parent / "state", mode)
    for args, expected in UNUSABLE_STATE[mode]:
        real_code, real = real_side(args)
        fake_code, fake = fake_side(args)
        assert_agree(real, fake, real_code, fake_code, args)
        assert real_code == expected, (args, real and real.get("message"))
        if real_code == 6:
            assert real["reason"] == "ledger_fehler", args


def test_undo_and_a_pass_on_the_owners_computer_with_an_unreadable_state_folder(worlds, no_rights):
    """Stufe fein (ein aelterer Fehler). Anlass: auf
    einem freigegebenen Rechner (ohne Einrichtungsdatei) endeten
    zurueck und status --durchgang bei unbrauchbarem Zustandsordner mit einem
    Traceback ("Interner Fehler: PermissionError", Exit 1). Ursache: die
    Schreibsperre legte locks/ an, ohne den OSError abzufangen - anders als
    vorschlag --schreiben seit int2. Absicht: ledger_fehler 6, echt wie
    Attrappe; die App zeigt dann den Text zu ledger_fehler statt eines
    internen Fehlers."""
    real_side, fake_side = worlds
    machine = "STUDIOPC"
    real_side.env["AUTOCUE_MACHINE"] = machine
    fake_side.env["FAKE_AUTOCUE_MACHINE"] = machine
    fake_side.env["FAKE_AUTOCUE_NO_MODEL"] = "1"  # echt im Testmodus: kein Werksmodell, auch auf dem freigegebenen Rechner
    for side in worlds:
        assert side(["einrichten", "--library", "{library}"])[0] == 0
        no_rights(side.out.parent / "state", 0o000)
    for args in (UNDO, STATUS):
        real_code, real = real_side(args)
        fake_code, fake = fake_side(args)
        assert (real_code, real and real["reason"]) == (6, "ledger_fehler"), (args, real and real.get("message"))
        assert_agree(real, fake, real_code, fake_code, args, machine=machine)


def test_a_check_that_cannot_write_its_scan_cache_is_a_ledger_error(worlds, no_rights, tmp_path):
    """Vertrag 3.2 ("Nur ... ein unbrauchbarer Zustandsordner (6)"): einrichten
    --pruefen schreibt den Scan-Cache in den Zustandsordner, sobald es eine
    MP3 lesen konnte; ist er nicht beschreibbar, endet die Pruefung mit
    ledger_fehler 6 - echt (die Attrappe meldete ok) wie Attrappe."""
    from tests.test_autocue_real_learning import make_library
    real_side, fake_side = worlds
    make_library(real_side.python, real_side.library / "Mini", tmp_path / "render", 1)
    (fake_side.library / "Techno" / "A - B.mp3").write_bytes(b"FAKE:CUES")
    args = ["einrichten", "--pruefen", "--library", "{library}"]
    for side in worlds:
        assert side(["einrichten", "--library", "{library}"])[0] == 0
        no_rights(side.out.parent / "state", 0o555)
    real_code, real = real_side(args)
    fake_code, fake = fake_side(args)
    assert_agree(real, fake, real_code, fake_code, args)
    assert (real_code, real["reason"]) == (6, "ledger_fehler"), real.get("message")


def test_the_real_bridge_reads_the_real_documents(worlds, tmp_path, monkeypatch):
    """Die Bruecke (nicht nur die CLI) gegen das echte autocue: Pruefung mit
    Fortschritt, lernstand und status kommen als ok mit dem Dokument an."""
    real_side, _fake_side = worlds
    for name in ("AUTOCUE_STATE_DIR", "AUTOCUE_MACHINE", "AUTOCUE_ALLOWED_MACHINES", "AUTOCUE_OWNER_FILE",
                 "AUTOCUE_PLATFORM", "PYTEST_CURRENT_TEST"):
        monkeypatch.setenv(name, real_side.env[name])
    monkeypatch.delenv("AUTOCUE_LIBRARY", raising=False)
    cfg = {"autocue_enabled": False, "autocue_dir": str(REAL_DIR)}
    work = tmp_path / "work"
    python = real_side.python
    progress, phases = [], []
    checked = bridge.setup_check(cfg, real_side.library, work_dir=work, executable=python,
                                 progress_cb=lambda n, total: progress.append((n, total)),
                                 on_event=lambda event: phases.append(event.get("name")))
    assert (checked.reason, checked.data["format"]) == ("ok", "autocue-einrichten/1"), checked.error
    assert "liste" in phases and progress == [(1, 1)]
    state = bridge.learning_state(cfg, work_dir=work, executable=python, require_enabled=False)
    assert state.ok and state.data["learning"]["state"] == "bereit", state.error
    status = bridge.status(cfg, [], work_dir=work, executable=python, require_enabled=False, with_ledger=True)
    assert status.reason == "ok", status.error
    assert status.data["model"] == {"available": False, "version": None, "created": None,
                                    "warning": status.data["model"]["warning"]}


def test_fixed_text_hides_paths_digits_and_times_only():
    """Ohne echtes autocue: was fixed_text ausblendet - und was nicht."""
    assert fixed_text("Den Ordner /tmp/a/echt/fehlt gibt es nicht – nichts geändert") == \
        fixed_text("Den Ordner C:\\x\\fake\\fehlt gibt es nicht – nichts geändert")
    assert fixed_text("Lauf 20261204-101500 seit 2026-12-04T10:00:00+01:00") == \
        fixed_text("Lauf 20261205-111111 seit 2026-12-04T09:00:00+00:00")
    assert fixed_text("Kein vorheriges Modell: es wurde noch nie umgeschaltet") != \
        fixed_text("Es gibt kein vorher aktives Modell zum Zurückschalten")


# vorschlag --schreiben mit Exit 3 (Serato laeuft) und 5 (Sperre belegt) -
# Stufe int2: bisher nie echt gegen Attrappe verglichen. Die
# Testwege des echten autocue: main(serato_check=...) (cli.py) und eine
# Schreibsperre, die ein anderer Prozess haelt (locks.write_lock, wie
# autocue/tests/test_cli_ledger.py). Beim echten Serato-Fall braucht es ein
# Modell (das Modell kommt vor Serato): ein Mini-Modell aus den Testhilfen
# des echten autocue (fake_cue_model), eingeschaltet mit "modell --verwenden".
SERATO_MAIN = ("import sys; from autocue import cli; "
               "sys.exit(cli.main(sys.argv[1:], serato_check=lambda: ['Serato DJ Pro.exe']))")
REAL_MODEL = ("import sys; from fake_cue_model import write_production; from autocue import registry; "
              "v = sys.argv[1]; write_production(registry.stage_dir(v), gain=2.0); "
              "registry.commit(v, {'status': registry.ACCEPTED, 'parent': None, 'n_train': 8})")
REAL_HOLDER = ("import sys; from autocue import locks; lock = locks.write_lock(purpose='anderer Lauf').acquire(); "
               "print('gesperrt', flush=True); sys.stdin.read()")
FAKE_HOLDER = ("import sys; sys.path.insert(0, sys.argv[1]); import autocue as a; "
               "lock = a.WriteLock(a._state_dir(), purpose='anderer Lauf'); assert lock.acquire(); "
               "print('gesperrt', flush=True); sys.stdin.read()")


def _python_c(side: World, code: str, args: list[str], *, extra_path: str | None = None) -> tuple[int, dict | None]:
    args = [a.replace("{liste}", str(side.out.parent / "liste.txt")) for a in args]
    env = dict(side.env, PYTHONPATH=os.pathsep.join(p for p in (str(side.folder), extra_path) if p))
    side.out.unlink(missing_ok=True)
    subprocess.run([side.python, "-P", "-B", "-c", code, *args, "--ergebnis", str(side.out)], cwd=str(side.folder),
                   env=env, capture_output=True, text=True, timeout=300)
    proc_doc = json.loads(side.out.read_text(encoding="utf-8")) if side.out.is_file() else None
    return (proc_doc or {}).get("exit", -1), proc_doc


def test_vorschlag_with_serato_running_agrees(worlds):
    real_side, fake_side = worlds
    for side in worlds:
        assert side(["einrichten", "--library", "{library}"])[0] == 0
    version = "v-20261204-1000"
    env = dict(real_side.env, PYTHONPATH=os.pathsep.join([str(REAL_DIR), str(REAL_DIR / "tests")]))
    made = subprocess.run([real_side.python, "-P", "-B", "-c", REAL_MODEL, version], cwd=str(REAL_DIR), env=env,
                          capture_output=True, text=True, timeout=300)
    assert made.returncode == 0, made.stderr[-2000:]
    assert real_side(["modell", "--verwenden", version])[0] == 0
    fake_side.env["FAKE_AUTOCUE_ALLOWED"] = MACHINE  # die Attrappe: Werksmodell statt Bau (nur available zaehlt)
    fake_side.env["FAKE_AUTOCUE_SERATO"] = "1"
    fake_side.env["FAKE_AUTOCUE_NAMED"] = "none"  # das Mini-Modell des echten autocue kennt keine Klassen
    real_code, real = _python_c(real_side, SERATO_MAIN, WRITE, extra_path=str(REAL_DIR / "tests"))  # Modellklasse
    fake_code, fake = fake_side(WRITE)
    assert_agree(real, fake, real_code, fake_code, WRITE)
    assert (real_code, real["reason"]) == (3, "serato_laeuft"), real and real.get("message")
    assert real["serato"] == fake["serato"] == {"running": True, "processes": ["Serato DJ Pro.exe"], "checked": True}
    assert [f["status"] for f in real["files"]] == [f["status"] for f in fake["files"]] == ["nicht_geschrieben"]
    # Stufe fein F6.5 (ii): nach dem Laden traegt model den Ordner des Modells (Vertrag 1, additiv)
    for doc in (real, fake):
        assert os.path.isabs(doc["model"]["path"]) and doc["model"]["path"].endswith(doc["model"]["version"]), doc["model"]
        assert "moved" not in doc["model"]  # F6.8: --cpu, kein Umzug


def test_vorschlag_with_the_write_lock_held_agrees(worlds):
    """Echt kommt die Schreibsperre VOR dem Modell (cli.py): ohne Modell 5, nicht 4."""
    real_side, fake_side = worlds
    for side in worlds:
        assert side(["einrichten", "--library", "{library}"])[0] == 0
    holders = []
    try:
        for side, code in ((real_side, REAL_HOLDER), (fake_side, FAKE_HOLDER)):
            env = dict(side.env, PYTHONPATH=str(side.folder))
            holder = subprocess.Popen([side.python, "-P", "-B", "-c", code, str(side.folder)], cwd=str(side.folder),
                                      env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
            holders.append(holder)
            assert holder.stdout.readline().strip() == "gesperrt"
        real_code, real = real_side(WRITE)
        fake_code, fake = fake_side(WRITE)
    finally:
        for holder in holders:
            holder.stdin.close()
            holder.wait(timeout=30)
    assert_agree(real, fake, real_code, fake_code, WRITE)
    assert (real_code, real["reason"]) == (5, "sperre_belegt"), real and real.get("message")
    for doc in (real, fake):
        assert doc["lock_holder"]["purpose"] == "anderer Lauf" and doc["lock_holder"]["host"] == MACHINE, doc
        assert [f["status"] for f in doc["files"]] == ["nicht_geschrieben"]


# geraet mit voller bzw. unbrauchbarer Karte (Stufe fein F1, Paket A9). Bisher
# verglich der Vertragstest geraet nur so, wie es auf dem Testrechner antwortet
# (torch ohne Grafikkarten-Unterstuetzung); fuer einen anderen Zustand des
# echten autocue geht er ueber python -c (wie SERATO_MAIN). Die Karte stellt
# die Test-Hilfe des echten autocue nach (autocue/tests/test_device.py
# fake_torch(fail_at=...)): ein Fehler bei "ones" (Proberechnung) laesst gpu
# gefuellt, einer bei "get_device_properties" (Lesen der Kartendaten) macht
# gpu null (Vertrag 3.4, Ergaenzung A9).
REAL_GERAET = ("import sys; from test_device import fake_torch; from autocue import cli; "
               "place, kind = sys.argv[1], sys.argv[2]; "
               "error = RuntimeError('CUDA error: out of memory' if kind == 'karte_voll' else 'CUDA error: no kernel image'); "
               "sys.modules['torch'] = fake_torch(fail_at={place: error}); "
               "sys.exit(cli.main(sys.argv[3:], serato_check=lambda: []))")


@pytest.mark.parametrize("problem", ["karte_voll", "karte_nicht_nutzbar"])
@pytest.mark.parametrize("with_gpu", [True, False], ids=["gpu", "gpu_null"])
def test_geraet_with_a_full_or_unusable_card_agrees(worlds, problem, with_gpu):
    from musicautomate.core import autocue_setup as setup
    real_side, fake_side = worlds
    place = "ones" if with_gpu else "get_device_properties"
    real_code, real = _python_c(real_side, REAL_GERAET, [place, problem, "geraet"],
                                extra_path=str(REAL_DIR / "tests"))
    fake_side.env.update(FAKE_AUTOCUE_DEVICE="cpu", FAKE_AUTOCUE_DEVICE_PROBLEM=problem)
    if not with_gpu:
        fake_side.env["FAKE_AUTOCUE_DEVICE_GPU"] = "none"
    fake_code, fake = fake_side(["geraet"])
    assert_agree(real, fake, real_code, fake_code, ["geraet", problem])
    for doc in (real, fake):
        assert (doc["device"], doc["problem"], doc["gpu"] is None) == ("cpu", problem, not with_gpu), doc
        assert isinstance(doc["detail"], str) and doc["detail"] and "\n" not in doc["detail"]
        if with_gpu:
            assert set(doc["gpu"]) == {"name", "memory_bytes", "capability"}
        # die App liest beide Dokumente gleich (kein leerer Kartenname, kein Wurf)
        info = setup.device_info(doc)
        assert setup.needs_cpu_consent(info)
        assert setup.device_text(setup.Environment((3, 13, 1), (), True, ()), info, checked=True) == (
            "Bau würde OHNE Grafikkarte laufen: " + setup.device_problem_text(problem, doc["detail"]))
    assert ("out of memory" in real["detail"]) == ("out of memory" in fake["detail"]) == (problem == "karte_voll")


# Ausgenommene Ordner je Rechner (Stufe fein F2, Paket A9): derselbe
# Ordnerbaum auf einem freigegebenen Rechner und auf einem fremden, echt gegen
# Attrappe - status (Zustand und Text je Datei), einrichten --pruefen
# (library.excluded) und vorschlag (Probelauf). Das echte autocue bekommt
# getaggte stille MP3s (Test-Hilfe serato_fixtures.write_tagged auf einer von
# ffmpeg erzeugten Stille), die Attrappe leere Dateien (beide: "bereit").
TREE = ("samples", "Eigenbau", "eigenbau", "Eigen Bau", "Eigen-Bau", "Eigenbau Remixes", "Techno",
        "Techno/Eigenbau", "Techno/samples", "samples/unter")
TREE_EXCLUDED = {
    "STUDIOPC": {"samples", "Eigenbau", "eigenbau", "Eigen Bau", "Eigen-Bau", "samples/unter"},
    "DJ-LAPTOP": {"samples", "samples/unter"},
}
REAL_TREE = ("import subprocess, sys; from pathlib import Path; import serato_fixtures as sf; "
             "silence = Path(sys.argv[1]); "
             "subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'anullsrc=r=44100:cl=stereo', '-t', '3', "
             "'-codec:a', 'libmp3lame', '-b:a', '128k', '-id3v2_version', '0', '-write_xing', '1', str(silence)], "
             "check=True); "
             "[sf.write_tagged(silence, Path(target)) for target in sys.argv[2:]]")


PLAIN_MAIN = "import sys; from autocue import cli; sys.exit(cli.main(sys.argv[1:]))"


def _tree_files(side: World) -> dict[str, Path]:
    """Der Baum in der Library und - Stufe fein F6.6 - derselbe Baum ausserhalb
    (Schluessel "aussen:<ordner>"): status und vorschlag (App-Lauf, --ergebnis)
    melden dort beide "ausserhalb", nie "ausgeschlossen"."""
    inside = {folder: side.library.joinpath(*folder.split("/"), "x.mp3") for folder in TREE}
    outside = {f"aussen:{folder}": side.library.parent.joinpath("aussen", *folder.split("/"), "x.mp3")
               for folder in TREE}
    return {**inside, **outside}


def _model_for(side: World, *, real: bool, machine: str) -> None:
    """Ein aktives Modell fuer vorschlag: echt das Mini-Modell der Test-Hilfe,
    in der Attrappe ein gebauter Stand."""
    if real:
        version = "v-20261204-1000"
        env = dict(side.env, PYTHONPATH=os.pathsep.join([str(REAL_DIR), str(REAL_DIR / "tests")]))
        made = subprocess.run([side.python, "-P", "-B", "-c", REAL_MODEL, version], cwd=str(REAL_DIR), env=env,
                              capture_output=True, text=True, timeout=300)
        assert made.returncode == 0, made.stderr[-2000:]
        assert side(["modell", "--verwenden", version])[0] == 0
        return
    side.env["FAKE_AUTOCUE_TRAIN_POLLS"] = "1"
    assert side(["lernen", "--neu"])[0] == 0
    _code, doc = side(["lernstand"])
    assert side(["modell", "--verwenden", doc["learning"]["last"]["version"]])[0] == 0


@pytest.mark.parametrize("machine", ["STUDIOPC", "DJ-LAPTOP"])
def test_excluded_folders_agree_on_the_owners_and_a_foreign_computer(worlds, tmp_path, machine):
    real_side, fake_side = worlds
    real_side.env["AUTOCUE_MACHINE"] = machine
    fake_side.env["FAKE_AUTOCUE_MACHINE"] = machine
    fake_side.env["FAKE_AUTOCUE_NO_MODEL"] = "1"  # echt im Testmodus: kein Werksmodell, auch auf dem freigegebenen Rechner
    files = {}
    for side in worlds:
        files[side] = _tree_files(side)
        for path in files[side].values():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"")
        (side.out.parent / "liste.txt").write_text(
            "".join(json.dumps({"path": str(p)}) + "\n" for p in files[side].values()), encoding="utf-8")
    env = dict(real_side.env, PYTHONPATH=os.pathsep.join([str(REAL_DIR), str(REAL_DIR / "tests")]))
    made = subprocess.run([real_side.python, "-P", "-B", "-c", REAL_TREE, str(tmp_path / "stille.mp3"),
                           *map(str, files[real_side].values())], cwd=str(REAL_DIR), env=env,
                          capture_output=True, text=True, timeout=300)
    assert made.returncode == 0, made.stderr[-2000:]
    for side in worlds:
        assert side(["einrichten", "--library", "{library}"])[0] == 0
    status_args = ["status", "--dateiliste", "{liste}"]
    real_code, real = real_side(status_args)
    fake_code, fake = fake_side(status_args)
    assert_agree(real, fake, real_code, fake_code, status_args, machine=machine)
    states = []
    for side, doc in ((real_side, real), (fake_side, fake)):
        by_path = {Path(item["path"]): item for item in doc["files"]}
        states.append({folder: (by_path[path]["state"], fixed_text(by_path[path].get("message")))
                       for folder, path in files[side].items()})
    assert states[0] == states[1], (states[0], states[1])
    assert {f for f, (state, _m) in states[0].items() if state == "ausgeschlossen"} == TREE_EXCLUDED[machine]
    check_args = ["einrichten", "--pruefen", "--library", "{library}"]
    real_code, real = real_side(check_args)
    fake_code, fake = fake_side(check_args)
    assert_agree(real, fake, real_code, fake_code, check_args, machine=machine)
    # dazu die eine leere Datei der worlds-Fixture (Techno/A - B.mp3), nicht ausgeschlossen
    assert real["library"]["excluded"] == fake["library"]["excluded"] == len(TREE_EXCLUDED[machine])
    _model_for(real_side, real=True, machine=machine)
    _model_for(fake_side, real=False, machine=machine)
    dry = ["vorschlag", "--dateiliste", "{liste}", "--cpu"]
    # das Mini-Modell liegt bei den Test-Hilfen (Modellklasse fake_cue_model)
    real_code, real = _python_c(real_side, PLAIN_MAIN, dry, extra_path=str(REAL_DIR / "tests"))
    fake_code, fake = fake_side(dry)
    assert (real_code, real["reason"]) == (fake_code, fake["reason"]) == (0, "ok"), (real_code, real.get("reason"), real.get("message"), fake_code, fake.get("reason"), fake.get("message"))
    got = []
    for side, doc in ((real_side, real), (fake_side, fake)):
        by_path = {Path(item["path"]): item for item in doc["files"]}
        got.append({folder for folder, path in files[side].items() if by_path[path]["status"] == "ausgeschlossen"})
    assert got[0] == got[1] == TREE_EXCLUDED[machine]
    for side, doc in ((real_side, real), (fake_side, fake)):  # F6.6: ausserhalb ist ausserhalb, in beiden Befehlen
        by_path = {Path(item["path"]): item for item in doc["files"]}
        assert {by_path[p]["status"] for f, p in files[side].items() if f.startswith("aussen:")} == {"ausserhalb"}
    assert {s for f, (s, _m) in states[0].items() if f.startswith("aussen:")} == {"ausserhalb"}
    if machine == "DJ-LAPTOP":  # auf einem fremden Rechner nennt kein Text "Eigenbau" als ausgenommen
        assert not any("Eigenbau" in (item.get("message") or "") for item in real["files"] + fake["files"])


# Rueckfall auf den Prozessor (Stufe fein F4 c, Paket A10): die Attrappe
# schreibt last.message in der Form, die das echte autocue HEUTE schreibt.
# Einen Lernlauf mit Rueckfall kann der Vertragstest echt nicht ausloesen (auf
# dem Testrechner gibt es keine Grafikkarte; das echte autocue stellt sie in
# seinen eigenen Tests im Prozess des Laufs nach: autocue/tests/
# test_rueckfall_meldung.py, Klasse Card). Verglichen wird deshalb mit den
# Hinweisen, die dessen Laeufe pruefen (fallback_note / moved_note, dort in
# test_g1 und test_g2 gegen die echte last.message gehalten), zusammengesetzt
# mit der echten Funktion train.notes_text.
REAL_NOTES = ("import json; from autocue.train import notes_text; "
              "from test_rueckfall_meldung import fallback_note, moved_note; "
              "print(json.dumps({'training': notes_text([fallback_note('crnn'), fallback_note('structnet')]), "
              "'bewertung': notes_text([moved_note('crnn')]), "
              "'gemischt': notes_text([fallback_note('crnn'), moved_note('structnet')])}))")


def test_the_fallback_notes_of_the_fake_are_those_of_autocue(worlds):
    real_side, fake_side = worlds
    env = dict(real_side.env, PYTHONPATH=os.pathsep.join([str(REAL_DIR), str(REAL_DIR / "tests")]))
    proc = subprocess.run([real_side.python, "-P", "-B", "-c", REAL_NOTES], cwd=str(REAL_DIR), env=env,
                          capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stderr[-2000:]
    real_notes = json.loads(proc.stdout.strip().splitlines()[-1])
    assert fake_side(["einrichten", "--library", "{library}"])[0] == 0
    fake_side.env.update(FAKE_AUTOCUE_TRAIN_POLLS="1")
    for mode, notes in real_notes.items():
        fake_side.env["FAKE_AUTOCUE_FALLBACK"] = mode
        assert fake_side(["lernen", "--neu"])[0] == 0
        _code, doc = fake_side(["lernstand"])
        last = doc["learning"]["last"]
        assert (last["result"], last["device"], last["device_problem"]) == ("uebernommen", "cuda",
                                                                            "speicher_reicht_nicht")
        # echt: f"Neues Modell aus {trained} Tracks gebaut (noch nicht aktiv). {notes}" (train.py _phases)
        assert last["message"] == f"Neues Modell aus {last['trained']} Tracks gebaut (noch nicht aktiv). {notes}"
        assert "\n" not in last["message"] and "https://" not in last["message"]


@pytest.mark.parametrize("content", ["{kaputt", "[1, 2]"], ids=["kein_json", "kein_objekt"])
def test_a_broken_setup_file_is_reported_alike(worlds, content):
    """Stufe fein F6.3: die Attrappe meldete bei kaputter Einrichtungsdatei
    "einrichtung.json ist kaputt – ...", das echte autocue (settings.read_setup)
    "Die Einrichtungsdatei <Pfad> ist unbrauchbar (kein gültiges JSON: <exc>) –
    ...". Fester Text bis zum Detail der Ausnahme, dann das Detail selbst."""
    real_side, fake_side = worlds
    names = {real_side: "einrichtung.json", fake_side: "fake_einrichtung.json"}
    for side in worlds:
        assert side(["einrichten", "--library", "{library}"])[0] == 0
        (side.out.parent / "state" / names[side]).write_text(content, encoding="utf-8")
    for args in (["einrichten", "--pruefen", "--library", "{library}"], ["lernstand"]):
        real_code, real = real_side(args)
        fake_code, fake = fake_side(args)
        assert_agree(real, fake, real_code, fake_code, args)
        warnings = [doc["setup"]["warning"] for doc in (real, fake)]
        detail = "kein gültiges JSON: " if content.startswith("{") else "kein JSON-Objekt"
        for warning in warnings:
            head, _, _ = warning.partition(" ist unbrauchbar (")
            assert head.startswith("Die Einrichtungsdatei ") and f"ist unbrauchbar ({detail}" in warning, warning
            assert warning.endswith(") – dieser Rechner gilt als nicht eingerichtet (in MusicAutomate: Auto-Cue "
                                    "einrichten)."), warning
        # das Detail der Ausnahme (json.JSONDecodeError) ist dasselbe
        assert [w.split(" ist unbrauchbar (", 1)[1] for w in warnings][0] == \
            [w.split(" ist unbrauchbar (", 1)[1] for w in warnings][1]
