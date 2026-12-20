"""tests/fake_autocue nach contract_autocue_ma_einrichtung.md (04.12.2026): einrichten, lernen
--neu/--abbrechen/--auto, lernstand im neuen Schema, modell --verwenden, die
Umschlagfelder features/setup, model.named, benannte Cues mit Score und
grid_check — und der Schalter FAKE_AUTOCUE_OLD=1 fuer das alte autocue.

Anlass: Die Einrichtung und die Hinweise "last 32"/Raster
werden gegen die Attrappe gebaut (das echte autocue vergleicht
tests/test_autocue_contract.py). Absicht: die Attrappe spricht den Vertrag
vollstaendig (Befehle, Felder, Gruende, Exit-Codes), damit die Tests nur
noch darauf aufbauen. Alles laeuft ueber die echte Bruecke; nichts schreibt
ausserhalb von tmp_path.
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
ENVELOPE = {"schema", "format", "reason", "exit", "time", "host", "state_dir", "model", "serato",
            "setup", "features"}
# Reihenfolge wie das echte autocue (Zusammenbau 04.12.2026, tests/test_autocue_contract.py)
FEATURES = ["setup/1", "raster/1", "einrichten/1", "geraet/1", "lernen-neu/1", "lernstand/1"]
LEARNING_KEYS = {"state", "auto", "trusted_new", "threshold", "due", "pid", "run", "stop_requested",
                 "device", "device_problem", "phase", "phase_n", "phase_total", "unit", "done", "total", "detail",
                 "started_at", "phase_started_at", "eta_s", "log", "last"}
LAST_KEYS = {"run", "finished_at", "result", "reason", "activated", "version", "message", "examples",
             "trained", "held_out", "named", "skipped_files", "device", "device_problem", "duration_s", "active_before",
             "quality", "phases_s"}
# echt: trainstate.interrupted_last
INTERRUPTED_KEYS = {"run", "finished_at", "result", "reason", "activated", "version", "message", "device",
                    "device_problem"}
NO_MODEL = {"available": False, "version": None, "created": None,
            "warning": "Kein Modell: auf diesem Rechner ist noch keines gebaut und aktiviert"}
QUALITY_KEYS = {"precision", "recall", "f1", "n_tracks", "n_cues", "proposed_per_track",
                "cues_per_track", "baseline", "delta_f1"}


@pytest.fixture
def fake(monkeypatch, tmp_path):
    for name in list(os.environ):
        if name.startswith("FAKE_AUTOCUE_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("FAKE_AUTOCUE_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("FAKE_AUTOCUE_MACHINE", "DJ-LAPTOP")
    lib = tmp_path / "Musik"
    (lib / "Techno").mkdir(parents=True)

    class Fake:
        cfg = {"autocue_enabled": False, "autocue_dir": str(FAKE_DIR)}
        work = tmp_path / "work"
        library = lib
        state = tmp_path / "state"
        mp = monkeypatch
        holders: list = []  # eigene Hilfsprozesse (Sperre halten), am Ende beendet

        @staticmethod
        def track(name, content=b"", folder="Techno"):
            path = lib / folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            return path

        @staticmethod
        def run(sub, *args, **kw):
            kw.setdefault("require_enabled", False)
            kw.setdefault("timeout_s", 60)
            return bridge.run(Fake.cfg, sub, list(args), work_dir=Fake.work, **kw)

    yield Fake
    for holder in Fake.holders:
        holder.kill()
        holder.wait(10)


def _doc(result):
    assert isinstance(result.data, dict), (result.reason, result.error, result.tail)
    return result.data


# ---------------------------------------------------------------------------
# Umschlag
# ---------------------------------------------------------------------------

def test_every_document_has_features_and_setup(fake):
    doc = _doc(fake.run("status"))
    assert ENVELOPE <= set(doc)
    assert doc["features"] == FEATURES
    assert set(doc["setup"]) == {"done", "machine", "machine_allowed", "library_root", "library_source",
                                 "protected", "warning"}
    assert doc["setup"]["machine"] == "DJ-LAPTOP"
    # Vertrag 1 / Zustandsmatrix N: ein frischer Rechner ausserhalb von
    # ALLOWED_MACHINES (Standard der Attrappe: STUDIOPC) ist nicht freigegeben.
    assert (doc["setup"]["done"], doc["setup"]["machine_allowed"]) == (False, False)
    # Zustandsmatrix N (Zusammenbau 04.12.2026): ein frischer Rechner hat
    # KEIN Modell — das Werksmodell gibt es nur auf Rechnern der Besitzerdatei.
    assert doc["model"] == NO_MODEL
    assert doc["host"] == "DJ-LAPTOP"
    learning = doc["learning"]
    assert set(learning) == LEARNING_KEYS
    assert (learning["state"], learning["auto"], learning["threshold"], learning["due"]) == (
        "bereit", False, None, False)


def test_a_machine_outside_the_allowed_list_is_not_set_up(fake, monkeypatch):
    monkeypatch.setenv("FAKE_AUTOCUE_ALLOWED", "STUDIOPC")
    setup = _doc(fake.run("status"))["setup"]
    assert (setup["done"], setup["machine_allowed"], setup["library_root"], setup["library_source"]) == (
        False, False, None, None)
    monkeypatch.setenv("FAKE_AUTOCUE_MACHINE", "STUDIOPC")
    setup = _doc(fake.run("status"))["setup"]
    assert (setup["machine_allowed"], setup["library_source"]) == (True, "altvorgabe")


def test_the_default_allows_only_the_owners_machine(fake, monkeypatch):
    """Nachtrag 04.12.2026. Anlass: die Attrappe meldete fuer
    einen frischen Rechner machine_allowed=true bei done=false. Ursache:
    FAKE_AUTOCUE_ALLOWED war standardmaessig "*". Vertrag 1: machine_allowed
    = Rechner in ALLOWED_MACHINES (echtes autocue: STUDIOPC) oder done.
    Absicht: ohne Schalter spielt die Attrappe einen NICHT freigegebenen
    Rechner; wer einen freigegebenen braucht, setzt FAKE_AUTOCUE_ALLOWED."""
    monkeypatch.delenv("FAKE_AUTOCUE_ALLOWED", raising=False)
    setup = _doc(fake.run("status"))["setup"]
    assert (setup["machine"], setup["done"], setup["machine_allowed"]) == ("DJ-LAPTOP", False, False)
    monkeypatch.setenv("FAKE_AUTOCUE_MACHINE", "STUDIOPC")
    assert _doc(fake.run("status"))["setup"]["machine_allowed"] is True
    monkeypatch.setenv("FAKE_AUTOCUE_MACHINE", "DJ-LAPTOP")
    monkeypatch.setenv("FAKE_AUTOCUE_ALLOWED", "*")
    assert _doc(fake.run("status"))["setup"]["machine_allowed"] is True


def test_no_model_in_the_new_schema(fake, monkeypatch):
    monkeypatch.setenv("FAKE_AUTOCUE_NO_MODEL", "1")
    monkeypatch.setenv("FAKE_AUTOCUE_MACHINE", "STUDIOPC")
    result = fake.run("status")
    assert (result.reason, result.exit_code) == ("ok", 0)
    assert result.data["model"] == NO_MODEL


def test_only_the_owners_machine_has_the_factory_model(fake, monkeypatch):
    """Anlass (Zusammenbau 04.12.2026):
    die Attrappe meldete auf einem nicht eingerichteten Rechner model.available
    true mit Version fake-20261116. Ursache: das Werksmodell galt ueberall.
    Absicht: wie das echte autocue (paths.py: das Werksmodell liegt im
    Datenordner der Besitzerdatei) — nur auf einem Rechner der Freigabeliste,
    nicht auf einem freigegebenen (ALLOWED "*") oder eingerichteten."""
    monkeypatch.setenv("FAKE_AUTOCUE_MACHINE", "STUDIOPC")
    owner = _doc(fake.run("status"))["model"]
    assert (owner["available"], owner["version"]) == (True, "fake-20261116")
    assert owner["named"] == {"last 32": 400, "last 24": 120, "last 16": 80}
    monkeypatch.setenv("FAKE_AUTOCUE_MACHINE", "DJ-LAPTOP")
    monkeypatch.setenv("FAKE_AUTOCUE_ALLOWED", "*")
    assert _doc(fake.run("status"))["model"] == NO_MODEL
    monkeypatch.delenv("FAKE_AUTOCUE_ALLOWED")
    bridge.setup_apply(fake.cfg, fake.library, work_dir=fake.work)
    assert _doc(fake.run("status"))["model"] == NO_MODEL


def test_old_autocue_switch(fake, monkeypatch):
    """FAKE_AUTOCUE_OLD=1: das alte autocue — ohne features/setup/named, ohne
    einrichten/lernen --neu (Exit 2 ohne Dokument = nicht_verfuegbar)."""
    monkeypatch.setenv("FAKE_AUTOCUE_OLD", "1")
    doc = _doc(fake.run("status"))
    assert "features" not in doc and "setup" not in doc and "named" not in doc["model"]
    assert doc["learning"] == {"state": "nicht_verfuegbar"}
    for result in (bridge.setup_check(fake.cfg, fake.library, work_dir=fake.work),
                   bridge.launch_training(fake.cfg, work_dir=fake.work),
                   bridge.learning_state(fake.cfg, work_dir=fake.work, require_enabled=False)):
        assert (result.reason, result.exit_code, result.data) == ("nicht_verfuegbar", 2, None)


# ---------------------------------------------------------------------------
# einrichten
# ---------------------------------------------------------------------------

def test_setup_check_counts_the_library(fake):
    fake.track("a.mp3", b"FAKE:CUES")
    fake.track("b.mp3", b"FAKE:CUES FAKE:LAST32")
    fake.track("c.mp3", b"FAKE:OFFBAR")
    fake.track("d.mp3", b"FAKE:NOGRID")
    fake.track("e.mp3")
    fake.track("f.mp3", b"FAKE:BROKEN")
    fake.track("g.mp3", b"FAKE:CUES", folder="samples")
    fake.track("h.flac")
    progress, events = [], []
    result = bridge.setup_check(fake.cfg, fake.library, work_dir=fake.work,
                                progress_cb=lambda n, t: progress.append((n, t)), on_event=events.append)
    doc = _doc(result)
    assert (result.reason, doc["format"], doc["action"]) == ("ok", "autocue-einrichten/1", "pruefen")
    assert events[0] == {"event": "phase", "name": "liste"}
    assert progress[-1] == (7, 7)
    lib = doc["library"]
    # Vertrag 3.2: mp3, grid, cued, unreadable zaehlen ALLE MP3s, auch die
    # ausgeschlossene g.mp3 (bis zum Zusammenbau 4/3).
    assert {k: lib[k] for k in ("mp3", "grid", "cued", "examples", "excluded", "unreadable", "tool_only")} == {
        "mp3": 7, "grid": 5, "cued": 4, "examples": 2, "excluded": 1, "unreadable": 1, "tool_only": 0}
    assert (lib["cues"], lib["cues_reachable"], lib["cues_unreachable"]) == (
        12, 9, {"off_bar": 3, "outside": 0, "duplicate_bar": 0})
    assert lib["named"] == {"last 32": 1, "last 24": 0, "last 16": 0}
    assert lib["other_audio"] == {"flac": 1}
    assert lib["cues_per_track"] == 4.5
    assert lib["cue_names_top"] == [["last 32", 1]]
    assert lib["folders"] == {"Techno": 2}
    assert set(doc["environment"]) == {"python", "platform", "supported", "ffmpeg", "cpus", "ram_bytes",
                                       "free_bytes", "missing"}
    assert doc["minimum"]["examples"] == 7  # Vertrag 3.2 (bis zum Zusammenbau 3)
    # 3 Kandidaten (a, b, c) < 7: zu wenige Tracks mit Cues -> zu_wenig_beispiele
    assert (doc["ready"], doc["problems"]) == (False, ["zu_wenig_beispiele"])


def test_setup_check_ready_and_problems(fake, monkeypatch):
    for i in range(7):
        fake.track(f"{i}.mp3", b"FAKE:CUES")
    assert (_doc(bridge.setup_check(fake.cfg, fake.library, work_dir=fake.work))["ready"]) is True
    monkeypatch.setenv("FAKE_AUTOCUE_MISSING", "torch,ffmpeg")
    doc = _doc(bridge.setup_check(fake.cfg, fake.library, work_dir=fake.work))
    assert doc["environment"]["missing"] == ["torch", "ffmpeg"] and doc["environment"]["ffmpeg"] is False
    assert (doc["ready"], doc["problems"]) == (False, ["voraussetzung_fehlt"])


def test_setup_check_names_cues_off_the_grid(fake):
    for i in range(7):
        fake.track(f"{i}.mp3", b"FAKE:OFFBAR")
    doc = _doc(bridge.setup_check(fake.cfg, fake.library, work_dir=fake.work))
    assert doc["problems"] == ["cues_nicht_auf_takt"]


@pytest.mark.parametrize("contents, problem", [
    ([b"FAKE:CUES", b"FAKE:CUES", b"FAKE:OFFBAR"], "cues_nicht_auf_takt"),   # cued 3 >= 3, examples 2
    ([b"FAKE:OFFBAR"], "zu_wenig_beispiele"),                                # cued 1 < 3 (alle neben dem Takt)
    ([b"FAKE:CUES"], "zu_wenig_beispiele"),                                  # cued 1 < 3
])
def test_the_problem_follows_the_contract_rule(fake, monkeypatch, contents, problem):
    """Nachtrag 04.12.2026. Anlass: die Attrappe waehlte
    zwischen cues_nicht_auf_takt und zu_wenig_beispiele nach "mehr Cues
    neben dem Takt als erreichbare" — eine eigene Regel. Vertrag 3.2 gibt sie
    vor: cues_nicht_auf_takt, wenn es genug Tracks mit Cues gaebe
    (cued >= minimum.examples), aber zu wenige davon erreichbare Cues haben;
    sonst zu_wenig_beispiele. Absicht: der Einrichtungsdialog prueft gegen den Rat des Vertrags."""
    monkeypatch.setenv("FAKE_AUTOCUE_MIN_EXAMPLES", "3")  # die Regel, nicht die Zahl
    for i, content in enumerate(contents):
        fake.track(f"{i}.mp3", content)
    doc = _doc(bridge.setup_check(fake.cfg, fake.library, work_dir=fake.work))
    assert doc["minimum"]["examples"] == 3
    assert (doc["ready"], doc["problems"]) == (False, [problem])


NO_SCAN = {"mp3": 0, "grid": 0, "cued": 0, "examples": 0, "tool_only": 0, "excluded": 0, "unreadable": 0,
           "cues": 0, "cues_reachable": 0, "cues_per_track": None}


def test_setup_check_of_a_missing_or_foreign_library(fake, monkeypatch, tmp_path):
    """Anlass (Zusammenbau 04.12.2026): bei fehlender,
    ungeeigneter oder fremder Library scannte die Attrappe trotzdem und
    meldete zusaetzlich zu_wenig_beispiele/cues_nicht_auf_takt, cues_per_track
    0.0. Vertrag 3.2 (und das echte autocue): nicht gescannt, alle Zahlen 0,
    cues_per_track null, kein zusaetzlicher Grund."""
    for i in range(3):
        fake.track(f"{i}.mp3", b"FAKE:CUES")
    doc = _doc(bridge.setup_check(fake.cfg, tmp_path / "weg", work_dir=fake.work))
    assert (doc["reason"], doc["library"]["exists"], doc["ready"]) == ("ok", False, False)
    assert doc["problems"] == ["library_fehlt"]
    assert {k: doc["library"][k] for k in NO_SCAN} == NO_SCAN
    monkeypatch.setenv("FAKE_AUTOCUE_ALLOWED", "STUDIOPC")
    monkeypatch.setenv("FAKE_AUTOCUE_DEFAULT_LIBRARY", str(fake.library))
    doc = _doc(bridge.setup_check(fake.cfg, fake.library / "Techno", work_dir=fake.work))
    assert (doc["library"]["suitable"], doc["ready"]) == (False, False)
    assert doc["problems"] == ["fremd_beschrieben"] and doc["library"]["problem"]
    assert {k: doc["library"][k] for k in NO_SCAN} == NO_SCAN
    monkeypatch.delenv("FAKE_AUTOCUE_DEFAULT_LIBRARY")
    monkeypatch.setenv("FAKE_AUTOCUE_STATE_DIR", str(fake.library / "state"))
    doc = _doc(bridge.setup_check(fake.cfg, fake.library, work_dir=fake.work))
    assert doc["problems"] == ["library_ungeeignet"]
    assert {k: doc["library"][k] for k in NO_SCAN} == NO_SCAN


def test_setup_check_without_library_is_a_usage_error_with_document(fake):
    result = fake.run("einrichten", "--pruefen")
    assert (result.reason, result.exit_code, result.data["format"]) == ("aufruffehler", 2,
                                                                         "autocue-einrichten/1")


def test_setup_apply_writes_and_changes_the_library(fake, monkeypatch):
    monkeypatch.setenv("FAKE_AUTOCUE_ALLOWED", "STUDIOPC")
    result = bridge.setup_apply(fake.cfg, fake.library, work_dir=fake.work)
    doc = _doc(result)
    assert (result.reason, doc["action"], doc["changed"], doc["previous_library_root"]) == (
        "ok", "einrichten", True, None)
    assert doc["setup"]["done"] is True and doc["setup"]["machine_allowed"] is True
    assert doc["setup"]["library_root"] == str(fake.library)
    assert doc["setup"]["library_source"] == "einrichtung"
    other = fake.library / "Techno"
    doc = _doc(bridge.setup_apply(fake.cfg, other, work_dir=fake.work))
    assert (doc["changed"], doc["previous_library_root"], doc["setup"]["library_root"]) == (
        True, str(fake.library), str(other))
    assert _doc(fake.run("status"))["setup"]["library_root"] == str(other)


def _unwritable_setup() -> Path:
    """Die Einrichtungsdatei der Attrappe laesst sich nicht schreiben (ein Ordner
    steht an ihrer Stelle): der Zustandsordner ist unbrauchbar."""
    state = Path(os.environ["FAKE_AUTOCUE_STATE_DIR"])
    (state / "fake_einrichtung.json").mkdir(parents=True, exist_ok=True)
    return state


# Haelt die Schreibsperre der Attrappe so, wie sie selbst sperrt (WriteLock:
# ein Byte ab Anfang, msvcrt unter Windows, sonst fcntl) — die Suite laeuft
# auch unter Windows, dort gibt es fcntl nicht.
HOLD_WRITE_LOCK = (
    "import os,sys,time\n"
    "fh=open(sys.argv[1],'a+b'); fh.seek(0)\n"
    "if os.name=='nt':\n"
    "    import msvcrt; msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)\n"
    "else:\n"
    "    import fcntl; fcntl.flock(fh.fileno(), fcntl.LOCK_EX)\n"
    "print('ok',flush=True); time.sleep(30)\n")


def _hold_lock(fake, monkeypatch):
    """Anlass (Zusammenbau 04.12.2026): die Attrappe pruefte
    ledger_fehler vor sperre_belegt, Vertrag 3.3 umgekehrt. Ein zweiter
    Prozess haelt die Schreibsperre UND der Zustandsordner ist unbrauchbar —
    die Sperre muss zuerst melden."""
    state = _unwritable_setup()
    holder = subprocess.Popen([sys.executable, "-c", HOLD_WRITE_LOCK, str(state / "fake_write.lock")],
                              stdout=subprocess.PIPE, text=True)
    assert holder.stdout.readline().strip() == "ok"
    fake.holders.append(holder)


@pytest.mark.parametrize("prepare, reason, code", [
    (lambda f, mp, tp: mp.setenv("FAKE_AUTOCUE_UNSUPPORTED", "1"), "nicht_unterstuetzt", 8),
    (lambda f, mp, tp: None, "library_fehlt", 8),
    (lambda f, mp, tp: mp.setenv("FAKE_AUTOCUE_STATE_DIR", str(tp / "weg" / "Musik" / "state")),
     "library_ungeeignet", 8),
    (lambda f, mp, tp: (mp.setenv("FAKE_AUTOCUE_ALLOWED", "STUDIOPC"),
                        mp.setenv("FAKE_AUTOCUE_DEFAULT_LIBRARY", str(tp / "weg" / "Musik"))),
     "fremd_beschrieben", 8),
    (lambda f, mp, tp: mp.setenv("FAKE_AUTOCUE_REASON", "sperre_belegt"), "sperre_belegt", 5),
    (lambda f, mp, tp: mp.delenv("FAKE_AUTOCUE_STATE_DIR"), "ledger_fehler", 6),
    # Vertrag 3.3: Schreibsperre (6) vor dem Zustandsordner (7)
    (lambda f, mp, tp: _hold_lock(f, mp), "sperre_belegt", 5),
    (lambda f, mp, tp: _unwritable_setup(), "ledger_fehler", 6),
])
def test_setup_apply_preconditions(fake, monkeypatch, tmp_path, prepare, reason, code):
    library = tmp_path / "weg" / "Musik"
    if reason != "library_fehlt":
        library.mkdir(parents=True)
    prepare(fake, monkeypatch, tmp_path)
    result = bridge.setup_apply(fake.cfg, library, work_dir=fake.work)
    assert (result.reason, result.exit_code) == (reason, code)
    assert result.data is not None and result.data["format"] == "autocue-einrichten/1"


# ---------------------------------------------------------------------------
# lernen + lernstand + modell
# ---------------------------------------------------------------------------

def _learning(fake):
    result = bridge.learning_state(fake.cfg, work_dir=fake.work, require_enabled=False)
    assert result.ok, result.error
    return result.data["learning"]


def test_a_full_training_run(fake, monkeypatch):
    """lernen --neu -> lernstand (Phasen) -> last uebernommen, NICHT aktiv ->
    modell --verwenden schaltet ein (Vertrag 4.2)."""
    bridge.setup_apply(fake.cfg, fake.library, work_dir=fake.work)
    started = bridge.launch_training(fake.cfg, work_dir=fake.work)
    doc = _doc(started)
    assert (started.reason, doc["format"], doc["action"]) == ("ok", "autocue-lernen/1", "neu")
    assert doc["learning"]["state"] == "laeuft" and doc["run"] and doc["missing"] == []
    assert bridge.launch_training(fake.cfg, work_dir=fake.work).reason == "laeuft_schon"
    first = _learning(fake)
    assert (first["state"], first["phase"], first["phase_n"], first["phase_total"]) == (
        "laeuft", "scan", 1, 5)
    second = _learning(fake)
    assert (second["phase"], second["phase_n"], second["unit"]) == ("merkmale", 2, "tracks")
    done = _learning(fake)
    assert done["state"] == "bereit"
    last = done["last"]
    assert set(last) == LAST_KEYS and set(last["quality"]) == QUALITY_KEYS
    assert (last["result"], last["activated"], last["run"]) == ("uebernommen", False, doc["run"])
    status = _doc(fake.run("status"))
    assert status["model"] == NO_MODEL, "ein gebauter Stand ist NICHT aktiv"
    assert set(last["phases_s"]) == {"scan", "merkmale", "training", "bewertung", "speichern"}
    used = bridge.use_model(fake.cfg, last["version"], work_dir=fake.work)
    assert (used.reason, used.data["format"]) == ("ok", "autocue-modell/1")
    assert _doc(fake.run("status"))["model"]["version"] == last["version"]
    assert bridge.use_model(fake.cfg, "v-gibtsnicht", work_dir=fake.work).reason == "aufruffehler"


def test_use_model_checks_the_version_before_the_machine(fake, monkeypatch):
    """Anlass: Probe des Vertragstests gegen das echte autocue (04.12.2026):
    "modell --verwenden v-gibtsnicht" auf einem nicht freigegebenen Rechner
    endet dort mit aufruffehler/2 (modell.py: "a wrong id is a usage error
    everywhere"; Zustandsmatrix N: 2 bzw. 7), die Attrappe meldete 7. Ursache:
    die Attrappe pruefte die Freigabe vor der Version — verdeckt, solange sie
    jeden Rechner freigab. Absicht: dieselbe Reihenfolge."""
    unknown = bridge.use_model(fake.cfg, "v-gibtsnicht", work_dir=fake.work)
    assert (unknown.reason, unknown.exit_code) == ("aufruffehler", 2)
    # Eine gebaute Version auf einem Rechner, der nicht (mehr) freigegeben ist:
    # gebaut auf DJ-LAPTOP, die Einrichtung gehoert nicht zu DIESEM Rechner.
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_POLLS", "1")
    bridge.setup_apply(fake.cfg, fake.library, work_dir=fake.work)
    bridge.launch_training(fake.cfg, work_dir=fake.work)
    version = _learning(fake)["last"]["version"]
    monkeypatch.setenv("FAKE_AUTOCUE_MACHINE", "ANDERER-PC")
    known = bridge.use_model(fake.cfg, version, work_dir=fake.work)
    assert (known.reason, known.exit_code) == ("maschine_nicht_freigegeben", 7)


def test_cancelling_a_training_run(fake):
    bridge.setup_apply(fake.cfg, fake.library, work_dir=fake.work)
    idle = bridge.cancel_training(fake.cfg, work_dir=fake.work)
    assert (idle.reason, idle.data["stop_requested"], idle.data["message"]) == (
        "ok", False, "Es läuft kein Lernlauf.")
    bridge.launch_training(fake.cfg, work_dir=fake.work)
    stop = bridge.cancel_training(fake.cfg, work_dir=fake.work)
    assert (stop.reason, stop.data["stop_requested"]) == ("ok", True)
    final = _learning(fake)
    while final["state"] == "laeuft":
        assert final["stop_requested"] is True
        final = _learning(fake)
    assert final["last"]["result"] == "abgebrochen"


@pytest.mark.parametrize("outcome, reason", [("fehler:zu_wenig_beispiele", "zu_wenig_beispiele"),
                                             ("fehler:unterbrochen", "unterbrochen")])
def test_a_failed_training_run(fake, monkeypatch, outcome, reason):
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_RESULT", outcome)
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_POLLS", "1")
    bridge.setup_apply(fake.cfg, fake.library, work_dir=fake.work)
    bridge.launch_training(fake.cfg, work_dir=fake.work)
    last = _learning(fake)["last"]
    assert (last["result"], last["reason"], last["version"]) == ("fehler", reason, None)
    if reason == "unterbrochen":
        # wie echt (trainstate.interrupted_last): ein
        # hart beendeter Lauf hat keine Zaehlfelder, keine Qualitaet, keine Phasen
        assert set(last) == INTERRUPTED_KEYS


def test_two_builds_get_two_versions_in_the_format_of_the_real_registry(fake, monkeypatch):
    """Anlass: Zusammenbau 04.12.2026. Ursache:
    die Attrappe nannte Versionen v-JJJJMMTT-HHMMSS nach der Lauf-ID; zwei
    Bauten in derselben Sekunde bekamen dieselbe, "modell --zurueck" liess
    sich so nicht nachstellen. Echt (registry._VERSION_ID, new_version_id):
    v-JJJJMMTT-HHMM, ist die Minute vergeben, die naechste. Absicht: dasselbe."""
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_POLLS", "1")
    bridge.setup_apply(fake.cfg, fake.library, work_dir=fake.work)
    versions = []
    for _ in range(2):
        assert bridge.launch_training(fake.cfg, work_dir=fake.work).reason == "ok"
        versions.append(_learning(fake)["last"]["version"])
    assert all(re.fullmatch(r"v-\d{8}-\d{4}", v) for v in versions), versions
    assert versions[0] != versions[1], versions
    for version in versions:
        assert bridge.use_model(fake.cfg, version, work_dir=fake.work).reason == "ok"
    back = bridge.run(fake.cfg, "modell", ["--zurueck"], work_dir=fake.work, require_enabled=False, timeout_s=60)
    assert back.reason == "ok" and _doc(fake.run("status"))["model"]["version"] == versions[0]


@pytest.mark.parametrize("set_up, prepare, reason, code", [
    (False, lambda mp: mp.setenv("FAKE_AUTOCUE_ALLOWED", "STUDIOPC"), "maschine_nicht_freigegeben", 7),
    (True, lambda mp: mp.setenv("FAKE_AUTOCUE_UNSUPPORTED", "1"), "nicht_unterstuetzt", 8),
    # freigegeben (ALLOWED "*"), aber keine Library eingerichtet
    (False, lambda mp: mp.setenv("FAKE_AUTOCUE_ALLOWED", "*"), "library_fehlt", 8),
    (True, lambda mp: mp.setenv("FAKE_AUTOCUE_MISSING", "torch"), "voraussetzung_fehlt", 8),
])
def test_training_preconditions(fake, monkeypatch, set_up, prepare, reason, code):
    """Vertrag 4.2: Reihenfolge Plattform -> Freigabe (eingerichtet heisst
    freigegeben) -> Library -> laeuft schon -> Pakete."""
    if set_up:
        bridge.setup_apply(fake.cfg, fake.library, work_dir=fake.work)
    prepare(monkeypatch)
    result = bridge.launch_training(fake.cfg, work_dir=fake.work)
    assert (result.reason, result.exit_code, result.data["format"]) == (reason, code, "autocue-lernen/1")
    if reason == "voraussetzung_fehlt":
        assert result.data["missing"] == ["torch"]


def test_lernen_needs_exactly_one_action_and_auto_is_never_due(fake, monkeypatch):
    monkeypatch.setenv("FAKE_AUTOCUE_ALLOWED", "*")  # lernen --auto prueft zuerst die Freigabe (4.3)
    for args in ([], ["--neu", "--abbrechen"]):
        result = fake.run("lernen", *args)
        assert (result.reason, result.exit_code, result.data["format"]) == ("aufruffehler", 2,
                                                                             "autocue-lernen/1")
    auto = bridge.launch_learning(fake.cfg, work_dir=fake.work, require_enabled=False)
    assert (auto.reason, auto.exit_code) == ("nicht_faellig", 0)


def test_exit_codes_of_the_new_reasons():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "_fake_autocue_exit_codes", FAKE_DIR / "autocue" / "__init__.py")
    fake_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fake_mod)
    table = fake_mod.EXIT_BY_REASON
    assert fake_mod.REASON_BY_EXIT[8] == "voraussetzung_fehlt"
    assert {r: table[r] for r in ("nicht_faellig", "gpu_belegt", "laeuft_schon", "voraussetzung_fehlt",
                                  "nicht_unterstuetzt", "library_fehlt", "library_ungeeignet",
                                  "fremd_beschrieben")} == {
        "nicht_faellig": 0, "gpu_belegt": 0, "laeuft_schon": 5, "voraussetzung_fehlt": 8,
        "nicht_unterstuetzt": 8, "library_fehlt": 8, "library_ungeeignet": 8, "fremd_beschrieben": 8}


def test_an_unknown_command_ends_with_exit_2_and_no_document(fake, tmp_path):
    env = bridge.build_env(str(FAKE_DIR))
    target = tmp_path / "e.json"
    proc = subprocess.run([sys.executable, "-P", "-m", "autocue", "gibtsnicht", "--ergebnis", str(target)],
                          cwd=str(FAKE_DIR), env=env, capture_output=True, text=True, timeout=60)
    assert proc.returncode == 2 and not target.exists()


# ---------------------------------------------------------------------------
# vorschlag: benannte Cues mit Score und grid_check
# ---------------------------------------------------------------------------

def _proposal(fake, content):
    # Rechner der Besitzerdatei (Werksmodell) mit Library aus der Umgebung: nur
    # dort gibt es ohne eigenen Bau ein Modell (Vertrag 8).
    fake.mp.setenv("FAKE_AUTOCUE_MACHINE", "STUDIOPC")
    fake.mp.setenv("FAKE_AUTOCUE_LIBRARY", str(fake.library))
    path = fake.track("x.mp3", content)
    result = fake.run("vorschlag", entries=[str(path)])
    return result.data["files"][0]


def test_named_cues_with_score_and_grid_check(fake):
    item = _proposal(fake, b"")
    names = [(c["name"], c["score"]) for c in item["cues"] if c["name"]]
    assert names == [("last 32", 0.8)]
    assert item["grid_check"] == {"state": "ok", "confidence": None, "from_bar": None}
    assert [c["name"] for c in _proposal(fake, b"FAKE:NOLAST32")["cues"] if c["name"]] == []
    low = [c for c in _proposal(fake, b"FAKE:LAST32LOW")["cues"] if c["name"] == "last 32"]
    assert [c["score"] for c in low] == [0.3]
    assert _proposal(fake, b"FAKE:GRIDOFF")["grid_check"] == {"state": "abweichung", "confidence": "hoch",
                                                              "from_bar": 122}
    assert _proposal(fake, b"FAKE:GRIDUNKNOWN")["grid_check"]["state"] == "unbekannt"


def test_old_autocue_has_no_grid_check(fake, monkeypatch):
    monkeypatch.setenv("FAKE_AUTOCUE_OLD", "1")
    item = _proposal(fake, b"FAKE:GRIDOFF")
    assert "grid_check" not in item
    assert [c["name"] for c in item["cues"] if c["name"]] == ["last 32"]
