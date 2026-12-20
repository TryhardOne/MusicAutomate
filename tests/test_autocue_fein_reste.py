"""Reste der Stufe int2 und des Pakets A10 (Stufe fein F6), App-Seite.

F6.1: Auf einem nicht freigegebenen Rechner mit unlesbarem Zustandsordner
meldete `zurueck` maschine_nicht_freigegeben 7; die App machte daraus
"dieser Rechner ist für autocue nicht freigegeben" und bot "Auto-Cue
einrichten" an — die Einrichtung liess sich aber nur nicht LESEN. Seit fein
meldet zurueck dort ledger_fehler 6 wie vorschlag --schreiben (int2).
F6.2: Der Text zu ledger_fehler sagte nur "nicht beschreiben – ...
Schreibrechte"; seit int2 kommt der Grund auch bei einem nicht LESBAREN
Ordner. Absicht: ein Text, der fuer beide Faelle stimmt.
F6.8: Die App ruft vorschlag IMMER mit --cpu (ein Umzug auf den Prozessor
kann dort nicht eintreten).
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from musicautomate.core import autocue_bridge as bridge
from musicautomate.core import autocue_setup as setup
from musicautomate.core import i18n

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FAKE_DIR = PROJECT_ROOT / "tests" / "fake_autocue"
BOTH = "Auto-Cue kann seinen Zustandsordner {path} nicht lesen oder beschreiben – Speicherplatz und Zugriffsrechte prüfen."
BOTH_NO_PATH = "Auto-Cue kann seinen Zustandsordner nicht lesen oder beschreiben – Speicherplatz und Zugriffsrechte prüfen."


@pytest.fixture(autouse=True)
def _german():
    before = i18n._current_language
    i18n._current_language = "de"
    yield
    i18n._current_language = before


def test_the_ledger_error_text_fits_an_unreadable_and_an_unwritable_folder():
    assert setup.refusal_text("ledger_fehler", {"state_dir": "C:/x/state"}) == BOTH.format(path="C:/x/state")
    assert setup.refusal_text("ledger_fehler", {}) == BOTH_NO_PATH


def test_the_ledger_error_text_in_english():
    i18n._current_language = "en"
    assert setup.refusal_text("ledger_fehler", {"state_dir": "C:/x/state"}) == (
        "Auto-Cue cannot read or write its state folder C:/x/state – check free space and access permissions.")
    assert setup.refusal_text("ledger_fehler", {}) == (
        "Auto-Cue cannot read or write its state folder – check free space and access permissions.")


@pytest.fixture
def unreadable_state(monkeypatch, tmp_path):
    if os.name != "posix" or os.geteuid() == 0:
        pytest.skip("Rechte lassen sich hier nicht entziehen")
    for name in list(os.environ):
        if name.startswith("FAKE_AUTOCUE_"):
            monkeypatch.delenv(name)
    state = tmp_path / "state"
    monkeypatch.setenv("FAKE_AUTOCUE_STATE_DIR", str(state))
    monkeypatch.setenv("FAKE_AUTOCUE_MACHINE", "DJ-LAPTOP")
    cfg = {"autocue_enabled": True, "autocue_dir": str(FAKE_DIR)}
    lib = tmp_path / "Musik"
    lib.mkdir()
    assert bridge.run(cfg, "einrichten", ["--library", str(lib)], work_dir=tmp_path / "w",
                      require_enabled=False).ok
    state.chmod(0o000)
    yield cfg, tmp_path
    state.chmod(0o755)


def test_undo_with_an_unreadable_state_folder_is_a_ledger_error_not_a_setup_offer(unreadable_state):
    cfg, tmp_path = unreadable_state
    result = bridge.undo(cfg, "20261204-101500", work_dir=tmp_path / "w")
    assert (result.reason, result.exit_code) == ("ledger_fehler", 6)
    from musicautomate.core import autocue_view as view
    snap = view.snapshot_failed(view.Snapshot(), result.reason, result.error)
    assert snap.reason != view.NOT_SET_UP_REASON


def test_the_app_always_runs_vorschlag_on_the_processor(monkeypatch, tmp_path):
    """F6.8: jeder vorschlag-Aufruf der App traegt --cpu."""
    seen = []

    def fake_run(cfg, sub, args, **kw):
        seen.append((sub, list(args)))
        return bridge.BridgeResult(False, bridge.FEHLER, 1, None, error="x", command=sub)

    monkeypatch.setattr(bridge, "run", fake_run)
    cfg = {"autocue_enabled": True, "autocue_dir": str(FAKE_DIR)}
    bridge.write(cfg, [str(tmp_path / "a.mp3")], work_dir=tmp_path)
    bridge.write(cfg, [str(tmp_path / "a.mp3")], work_dir=tmp_path, max_tracks=80)
    calls = [args for sub, args in seen if sub == "vorschlag"]
    assert calls and all("--cpu" in args for args in calls), seen


# F6.9: die Attrappe im Modus "altes autocue" antwortet auf modell
# --zurueck/--verwenden wie die Attrappe vor der Stufe int2 (gemessen
# 04.12.2026: Lage x Befehl -> exit, reason, message, Dateien im
# Zustandsordner). Die Zweige der Stufe int2 (Zeiger-Pruefung, "noch nie
# umgeschaltet", "(Ordner ... fehlt)", Loeschen einer kaputten current.json)
# liegen hinter der Rueckkehr des alten Modus und greifen dort nicht.
OLD_NO_VERSION = "Modellversion v-20261204-1000 gibt es nicht"
OLD_MODE = [
    ("frisch", ["modell", "--zurueck"], 0, "ok", None, ["fake_train.json"]),
    ("frisch", ["modell", "--verwenden", "v-20261204-1000"], 2, "aufruffehler", OLD_NO_VERSION, []),
    ("kaputter_zeiger", ["modell", "--zurueck"], 0, "ok", None, ["fake_train.json", "models", "models/current.json"]),
    ("kaputter_zeiger", ["modell", "--verwenden", "v-20261204-1000"], 2, "aufruffehler", OLD_NO_VERSION,
     ["models", "models/current.json"]),
    ("kaputter_zeiger", ["modell"], 0, "ok", None, ["models", "models/current.json"]),
    ("unlesbar", ["modell", "--verwenden", "v-20261204-1000"], 2, "aufruffehler", OLD_NO_VERSION, []),
    ("unlesbar", ["modell", "--zurueck"], 1, None, None, []),  # vor int2 schon: Absturz ohne Dokument
]


@pytest.mark.parametrize("case, args, code, reason, message, files", OLD_MODE)
def test_the_old_fake_answers_modell_as_before_int2(tmp_path, case, args, code, reason, message, files):
    import json
    import subprocess
    import sys
    if case == "unlesbar" and (os.name != "posix" or os.geteuid() == 0):
        pytest.skip("Rechte lassen sich hier nicht entziehen")
    state = tmp_path / "state"
    state.mkdir()
    if case == "kaputter_zeiger":
        (state / "models").mkdir()
        (state / "models" / "current.json").write_text("{kaputt", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("FAKE_AUTOCUE_")}
    env.update(FAKE_AUTOCUE_OLD="1", FAKE_AUTOCUE_STATE_DIR=str(state), FAKE_AUTOCUE_MACHINE="STUDIOPC",
               PYTHONPATH=str(FAKE_DIR), PYTHONDONTWRITEBYTECODE="1")
    out = tmp_path / "out.json"
    if case == "unlesbar":
        state.chmod(0)
    try:
        proc = subprocess.run([sys.executable, "-P", "-B", "-m", "autocue", *args, "--ergebnis", str(out)],
                              cwd=str(FAKE_DIR), env=env, capture_output=True, text=True, timeout=60)
    finally:
        state.chmod(0o755)
    doc = json.loads(out.read_text(encoding="utf-8")) if out.is_file() else {}
    assert (proc.returncode, doc.get("reason"), doc.get("message")) == (code, reason, message), proc.stderr[-500:]
    assert sorted(str(f.relative_to(state)) for f in state.rglob("*") if f.name != "fake_write.lock.info") == files


@pytest.mark.parametrize("n_examples", [0, 3, 12])
def test_a_forced_too_few_examples_names_a_number_below_the_minimum(monkeypatch, tmp_path, n_examples):
    """F6.10: erzwungen ueber FAKE_AUTOCUE_TRAIN_RESULT zaehlte die Attrappe
    die FAKE:CUES-Dateien und schrieb z. B. "Zu wenige Lernbeispiele: 12
    (mindestens 7)." - ein Satz, der sich selbst widerspricht. Echt steht der
    Satz nur, wenn es weniger als die Mindestmenge sind (train.py _scan)."""
    import re
    for name in list(os.environ):
        if name.startswith("FAKE_AUTOCUE_"):
            monkeypatch.delenv(name)
    lib = tmp_path / "Musik"
    (lib / "Techno").mkdir(parents=True)
    for i in range(n_examples):
        (lib / "Techno" / f"T{i} - X.mp3").write_bytes(b"FAKE:CUES")
    monkeypatch.setenv("FAKE_AUTOCUE_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("FAKE_AUTOCUE_MACHINE", "DJ-LAPTOP")
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_RESULT", "fehler:zu_wenig_beispiele")
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_POLLS", "1")
    cfg = {"autocue_enabled": True, "autocue_dir": str(FAKE_DIR)}
    run = lambda sub, *a: bridge.run(cfg, sub, list(a), work_dir=tmp_path / "w", require_enabled=False)  # noqa: E731
    assert run("einrichten", "--library", str(lib)).ok
    assert run("lernen", "--neu").ok
    learning = run("lernstand").data["learning"]
    while learning["state"] == "laeuft":
        learning = run("lernstand").data["learning"]
    message = learning["last"]["message"]
    found = re.fullmatch(r"Zu wenige Lernbeispiele: (\d+) \(mindestens (\d+)\)\.", message)
    assert found, message
    count, minimum = map(int, found.groups())
    assert count < minimum, message
    assert count == min(n_examples, minimum - 1)
