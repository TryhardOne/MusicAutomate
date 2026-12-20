"""Attrappe = echtes autocue: gleiche Werte, nicht nur Schluessel (Stufe int2, 04.12.2026).

Anlass: Zusammenbau 04.12.2026. Der Vertragstest
verglich Schluessel, nicht Werte; acht Abweichungen blieben stehen (u. a.
total am Phasenanfang, Sekunden als int, phases_s nach einem Abbruch ohne
training, delta_f1 bei 2 zurueckgehaltenen Tracks, Texte, created in UTC).
Absicht: hier die Werte der Attrappe fuer sich (ohne echtes autocue, laeuft
immer); den Vergleich mit dem echten autocue halten
tests/test_autocue_contract.py (Texte, Exit 3/5, setup.warning) und
tests/test_autocue_real_learning.py (Lauf, Abbruch) fest.
"""

from __future__ import annotations

import re
from datetime import datetime

from musicautomate.core import autocue_bridge as bridge
from tests.test_fake_autocue_setup import fake  # noqa: F401  (Fixture)

PHASE_NAMES = ["scan", "merkmale", "training", "bewertung", "speichern"]


def _start(fake):
    assert bridge.setup_apply(fake.cfg, fake.library, work_dir=fake.work).reason == "ok"
    started = bridge.launch_training(fake.cfg, work_dir=fake.work)
    assert started.reason == "ok", started.error
    return started.data


def _poll(fake) -> dict:
    found = bridge.learning_state(fake.cfg, work_dir=fake.work, require_enabled=False)
    assert found.reason == "ok", found.error
    return found.data["learning"]


def test_a_phase_begins_with_total_null(fake):
    """Total am Phasenanfang: direkt nach dem Start (Phasenanfang) done 0, total null - wie echt."""
    learning = _start(fake)["learning"]
    assert (learning["state"], learning["phase"], learning["done"], learning["total"]) == ("laeuft", "scan", 0, None)
    assert _poll(fake)["total"] is not None  # danach mit Zahl (wie echt, sobald sie bekannt ist)


def test_every_phase_can_begin_with_total_null(fake):
    """Anlass (Stufe int2): die Angleichung von total galt nur fuer
    den Start der ERSTEN Phase; echt meldet JEDE Phase zu Beginn done 0, total
    null (train.py _timed), im Training auch noch ohne Geraet (erst
    _decide_device setzt es mit total). Der Verbundtest sah das nie. Absicht:
    mit FAKE_AUTOCUE_PHASE_POLLS=2 steht die Attrappe je Phase einen
    lernstand am Anfang und einen mit Zahl (der Standard bleibt: jeder
    lernstand eine Phase)."""
    fake.mp.setenv("FAKE_AUTOCUE_PHASE_POLLS", "2")
    fake.mp.setenv("FAKE_AUTOCUE_TRAIN_POLLS", "10")
    learning = _start(fake)["learning"]
    seen = [(learning["phase"], learning["done"], learning["total"], learning["device"])]
    while (learning := _poll(fake))["state"] == "laeuft":
        seen.append((learning["phase"], learning["done"], learning["total"], learning["device"]))
    assert seen == [(name, done, total, device) for name in PHASE_NAMES for done, total, device in (
        (0, None, "cpu" if name in ("bewertung", "speichern") else None),
        (3, 10, None if name in ("scan", "merkmale") else "cpu"))]
    assert learning["last"]["result"] == "uebernommen"


def test_seconds_are_floats_and_delta_f1_is_null_with_two_held_out(fake):
    """Sekunden als float, delta_f1 null bei 2 zurueckgehaltenen Tracks."""
    _start(fake)
    while (learning := _poll(fake))["state"] == "laeuft":
        pass
    last = learning["last"]
    assert isinstance(last["duration_s"], float)
    assert list(last["phases_s"]) == PHASE_NAMES and all(isinstance(v, float) for v in last["phases_s"].values())
    assert last["held_out"] == last["quality"]["n_tracks"] == 2 and last["quality"]["delta_f1"] is None
    created = datetime.fromisoformat(last["finished_at"])
    assert created.utcoffset() == created.astimezone().utcoffset()  # Ortszeit mit Versatz (created nicht in UTC)


def test_a_run_cancelled_in_training_names_the_training_phase(fake):
    """Abbruch in training: abgebrochen in der Phase training -> stop-Dokument mit
    Geraet und Detail; last.phases_s nennt scan, merkmale, training."""
    fake.mp.setenv("FAKE_AUTOCUE_TRAIN_POLLS", "5")
    _start(fake)
    while _poll(fake)["phase"] != "training":
        pass
    stop = bridge.cancel_training(fake.cfg, work_dir=fake.work)
    learning = stop.data["learning"]
    assert (learning["phase"], learning["device"], learning["device_problem"]) == ("training", "cpu", "keine_karte")
    assert isinstance(learning["detail"], str)
    while (learning := _poll(fake))["state"] == "laeuft":
        pass
    last = learning["last"]
    assert last["result"] == "abgebrochen"
    assert list(last["phases_s"]) == PHASE_NAMES[:3]
    assert (last["device"], last["device_problem"]) == ("cpu", "keine_karte")


def test_a_run_cancelled_at_once_names_only_the_scan(fake):
    _start(fake)
    stop = bridge.cancel_training(fake.cfg, work_dir=fake.work)
    assert (stop.data["learning"]["device"], stop.data["learning"]["detail"]) == (None, None)
    while (learning := _poll(fake))["state"] == "laeuft":
        pass
    assert list(learning["last"]["phases_s"]) == ["scan"]
    assert learning["last"]["device"] is None


def test_fixed_texts_are_those_of_autocue(fake):
    """Die festen Texte wie das echte autocue (eine Auswahl; alle
    vergleicht der Vertragstest gegen das echte autocue)."""
    back = fake.run("modell", "--zurueck")
    assert (back.reason, back.data["message"]) == ("aufruffehler", "Kein vorheriges Modell: es wurde noch nie umgeschaltet")
    refused = fake.run("lernen", "--auto")
    assert refused.data["message"] == "Dieser Rechner (DJ-LAPTOP) ist für autocue nicht eingerichtet"
    refused = fake.run("lernen", "--neu")
    assert refused.data["message"] == ("Dieser Rechner (DJ-LAPTOP) ist für autocue nicht eingerichtet "
                                       "(in MusicAutomate: Auto-Cue einrichten)")
    _start(fake)
    while (learning := _poll(fake))["state"] == "laeuft":
        pass
    used = bridge.use_model(fake.cfg, learning["last"]["version"], work_dir=fake.work)
    assert used.reason == "ok"
    created = datetime.fromisoformat(used.data["current"]["created"])
    assert created.utcoffset() == created.astimezone().utcoffset()



def _end_message(fake, outcome: str) -> str:
    fake.mp.setenv("FAKE_AUTOCUE_TRAIN_RESULT", outcome)
    _start(fake)
    if outcome == "abgebrochen":
        bridge.cancel_training(fake.cfg, work_dir=fake.work)
    while (learning := _poll(fake))["state"] == "laeuft":
        pass
    return learning["last"]["message"]


def test_the_texts_at_the_end_of_a_run_are_those_of_autocue(fake):
    """Anlass (Stufe int2): die Textangleichung glich nur
    die Texte an, die der Vertragstest beruehrte; last.message am Ende eines
    Laufs stand in der Attrappe anders ("Lernlauf abgebrochen." gegen
    "Lernlauf abgebrochen – nichts übernommen."). Die App zeigt last.message
    bei "fehler" als eigene Zeile. Absicht: woertlich die Texte des echten
    autocue (train.py execute, _scan, _phases; zu_wenig_beispiele vergleicht
    der Vertragstest auch gegen das echte autocue)."""
    assert _end_message(fake, "abgebrochen") == "Lernlauf abgebrochen – nichts übernommen."
    assert _end_message(fake, "fehler:intern") == "Lernlauf mit internem Fehler beendet (siehe lauf.log)"
    assert _end_message(fake, "fehler:voraussetzung_fehlt") == "Es fehlt: numpy"  # Beispiel der Attrappe
    too_few = _end_message(fake, "fehler:zu_wenig_beispiele")
    assert re.fullmatch(r"Zu wenige Lernbeispiele: \d+ \(mindestens 7\)\.", too_few), too_few
