"""core/autocue_view fuer das mitgelieferte autocue (Vertrag
contract_autocue_ma_einrichtung.md: features, setup, lernstand im neuen Schema).

Anlass: Auto-Cue soll auch auf anderen Rechnern laufen. Bisher war das Modul
dort unsichtbar ("laeuft nur auf STUDIOPC"); jetzt sagt autocue selbst, ob ein
Rechner eingerichtet ist (setup.machine_allowed bzw. Exit 7), und das Modul
bietet den Einstieg in die Einrichtung an ("Auto-Cue einrichten …", "Modell
bauen …", "Modell verwenden …"). Ursache der Sorge: ein Modell, das autocue
gebaut, aber (Vertrag 4.2) nie selbst eingeschaltet hat, sah sonst aus wie
"Neues Modell übernommen". Absicht: die reine Ansicht erkennt das neue Schema
an learning.auto (bool) bzw. last.activated und zeigt fuer das ALTE autocue
alles wie bisher.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime

import pytest

from musicautomate.core import autocue_bridge as bridge
from musicautomate.core import autocue_view as view

NOW = datetime(2026, 12, 4, 12, 0)
NEW = ("einrichten/1", "lernen-neu/1", "lernstand/1", "setup/1", "raster/1")
SETUP_OK = {"done": True, "machine": "DJ-LAPTOP", "machine_allowed": True, "library_root": "/m/Library",
            "library_source": "einrichtung", "protected": ["/m/Library"], "warning": None}


def snap(**kw):
    base = dict(enabled=True, available=True, reason="ok", checked_at="2026-12-04T11:59:00",
                serato_running=False, model_available=True, model_version="fake-20261116",
                features=NEW, setup=dict(SETUP_OK), library_dir="/m/Library",
                learning={"state": "bereit", "auto": False, "due": False, "trusted_new": 0,
                          "threshold": None, "last": None})
    base.update(kw)
    return view.Snapshot(**base)


def learning(**kw):
    out = {"state": "bereit", "auto": False, "due": False, "trusted_new": 0, "threshold": None,
           "phase": None, "phase_n": None, "phase_total": 5, "done": None, "total": None,
           "detail": None, "log": None, "last": None}
    out.update(kw)
    return out


def last(**kw):
    out = {"run": "20261204-100000", "finished_at": "2026-12-04T11:00:00", "result": "uebernommen",
           "reason": None, "activated": False, "version": "v-20261204-100000", "examples": 10,
           "trained": 8, "held_out": 2}
    out.update(kw)
    return out


# ---------------------------------------------------------------------------
# Keine Rechnersperre mehr in der Ansicht
# ---------------------------------------------------------------------------

def test_only_disabled_hides_auto_cue():
    assert view.HIDDEN_REASONS == frozenset({bridge.DEAKTIVIERT})
    assert not hasattr(bridge, "ANDERER_RECHNER")


# ---------------------------------------------------------------------------
# Leeransicht + Einstieg
# ---------------------------------------------------------------------------

def test_disabled_offers_the_setup():
    s = view.snapshot_failed(view.Snapshot(), bridge.DEAKTIVIERT)
    pv = view.page_view(s, now=NOW)
    assert pv.empty_text == "Auto-Cue ist noch nicht eingerichtet oder ausgeschaltet."
    assert (pv.setup.action, pv.setup.label, pv.setup.enabled, pv.setup_step) == (
        view.ACTION_SETUP, "Auto-Cue einrichten …", True, "")


def test_a_known_old_autocue_gets_no_setup_button():
    """features == (): ein altes autocue (STUDIOPC) kann nichts einrichten."""
    s = replace(view.snapshot_failed(view.Snapshot(), bridge.DEAKTIVIERT), features=())
    pv = view.page_view(s, now=NOW)
    assert pv.setup is None and pv.setup_step == ""
    assert pv.empty_text == "Auto-Cue ist ausgeschaltet – einschalten unter Einstellungen ▸ Auto-Cue."


def test_service_not_started_has_no_setup_button():
    pv = view.page_view(view.Snapshot(), now=NOW)
    assert pv.empty_text == "Auto-Cue startet …" and pv.setup is None


def test_a_normal_page_has_no_setup_button():
    pv = view.page_view(snap(), now=NOW)
    assert pv.show_table and pv.setup is None and pv.setup_step == ""


@pytest.mark.parametrize("features", [None, NEW])
def test_machine_not_set_up_by_exit_7(features):
    s = view.snapshot_failed(snap(features=features), "maschine_nicht_freigegeben")
    pv = view.page_view(s, now=NOW)
    assert pv.empty_text == "Auto-Cue ist auf diesem Rechner noch nicht eingerichtet."
    assert (pv.setup.label, pv.setup_step) == ("Auto-Cue einrichten …", "")
    assert pv.check.enabled


def test_exit_7_of_an_old_autocue_stays_as_before():
    s = view.snapshot_failed(snap(features=()), "maschine_nicht_freigegeben")
    pv = view.page_view(s, now=NOW)
    assert pv.empty_text == "Auto-Cue nicht verfügbar: dieser Rechner ist für autocue nicht freigegeben"
    assert pv.setup is None


def test_status_of_a_machine_that_is_not_set_up():
    """status ok, aber setup.machine_allowed false: wie Exit 7 (autocue
    wuerde jedes Schreiben ablehnen)."""
    doc = {"schema": "autocue-ma/1", "reason": "ok", "time": "2026-12-04T11:59:00",
           "features": list(NEW), "model": {"available": True, "version": "fake-20261116"},
           "setup": dict(SETUP_OK, done=False, machine_allowed=False, library_root=None),
           "counts": {}, "files": []}
    s = view.snapshot_from_status(doc, prev=view.Snapshot())
    assert (s.reason, s.available, s.features) == ("maschine_nicht_freigegeben", False, NEW)
    pv = view.page_view(s, now=NOW)
    assert pv.setup is not None and pv.empty_text == "Auto-Cue ist auf diesem Rechner noch nicht eingerichtet."


def test_status_keeps_features_and_setup():
    doc = {"schema": "autocue-ma/1", "reason": "ok", "time": "2026-12-04T11:59:00", "features": list(NEW),
           "setup": dict(SETUP_OK), "model": {"available": True}, "counts": {}}
    s = view.snapshot_from_status(doc, prev=view.Snapshot())
    assert s.features == NEW and s.setup == SETUP_OK
    old = view.snapshot_from_status({"schema": "autocue-ma/1", "reason": "ok", "counts": {}}, prev=s)
    assert old.features == () and old.setup is None


def test_with_settings_reads_the_library_dir():
    s = view.with_settings(view.Snapshot(), {"library_dir": "/x/Lib"})
    assert s.library_dir == "/x/Lib"


def test_no_model_offers_building_one():
    pv = view.page_view(snap(model_available=False, model_version=None), now=NOW)
    assert (pv.setup.label, pv.setup_step) == ("Modell bauen …", "build")
    assert pv.status_text == "Auto-Cue: noch kein Modell – „Modell bauen …“ baut eins aus deinen Tracks."


def test_no_model_of_an_old_autocue_stays_as_before():
    pv = view.page_view(snap(model_available=False, features=(), setup=None), now=NOW)
    assert pv.setup is None
    assert pv.status_text == "Auto-Cue nicht verfügbar: kein Modell gefunden"


def test_a_built_model_that_is_not_active():
    s = snap(learning=learning(last=last()))
    pv = view.page_view(s, now=NOW)
    assert (pv.setup.label, pv.setup_step) == ("Modell verwenden …", "result")
    assert pv.status_text.endswith(" · Neues Modell gebaut – noch nicht aktiv")
    chip = next(c for c in pv.chips if c.key == view.CHIP_LEARNING)
    assert (chip.text, chip.variant) == ("Modell nicht aktiv", "warn")
    # ... auch ohne aktives Modell: "verwenden" geht vor "bauen"
    pv = view.page_view(replace(s, model_available=False, model_version=None), now=NOW)
    assert (pv.setup.label, pv.setup_step) == ("Modell verwenden …", "result")
    assert pv.status_text == "Auto-Cue: neues Modell gebaut – noch nicht aktiv."


def test_the_hint_goes_once_the_model_is_active():
    s = snap(model_version="v-20261204-100000", learning=learning(last=last()))
    pv = view.page_view(s, now=NOW)
    assert pv.setup is None
    assert pv.status_text.endswith(" · Neues Modell aktiv (aus 8 Tracks)")


def test_activated_by_autocue():
    # aktiv ist die gebaute Version (Stufe int2: activated = "schon einmal eingeschaltet")
    s = snap(model_version="v-20261204-100000",
             learning=learning(last=last(activated=True, trained=None, examples=12)))
    assert view.learning_segment(s, NOW) == ("Neues Modell aktiv (aus 12 Tracks)", False)
    assert view.page_view(s, now=NOW).setup is None


def test_activated_without_an_active_model_still_offers_use_model():
    """Anlass (Stufe int2): activated heisst
    seitdem "war schon einmal eingeschaltet"; ist danach KEIN Modell aktiv
    (current.json kaputt, kein Werksmodell: model.version null), zeigte die
    App "Neues Modell aktiv" neben "kein Modell" und bot "Modell bauen …"
    statt "Modell verwenden …" an (das den Zeiger wieder herstellt). Absicht:
    activated zaehlt nur, wenn ein Modell aktiv ist."""
    s = snap(model_available=False, model_version=None,
             learning=learning(last=last(activated=True)))
    assert view.pending_model(s) == "v-20261204-100000"
    pv = view.page_view(s, now=NOW)
    assert (pv.setup.label, pv.setup_step) == ("Modell verwenden …", "result")
    assert "Neues Modell aktiv" not in pv.status_text
    assert view.learning_segment(s, NOW) == ("Neues Modell gebaut – noch nicht aktiv", False)


def test_library_mismatch():
    s = snap(setup=dict(SETUP_OK, library_root="/m/Andere"))
    pv = view.page_view(s, now=NOW)
    assert (pv.setup.label, pv.setup_step) == ("Auto-Cue einrichten …", "library")
    assert pv.status_text == ("Auto-Cue arbeitet in einer anderen Library (/m/Andere) – unter "
                              "„Auto-Cue einrichten …“ anpassen.")
    assert pv.tone == view.TONE_WARN
    assert view.library_mismatch(snap(setup=dict(SETUP_OK, library_root="/m/Library/"))) is None
    assert view.library_mismatch(snap(library_dir="")) is None
    assert view.library_mismatch(snap(setup=None)) is None


# ---------------------------------------------------------------------------
# Lernanzeige im neuen Schema
# ---------------------------------------------------------------------------

def test_no_counter_without_automatic_learning():
    s = snap(learning=learning(trusted_new=40, threshold=100))
    assert view.learning_segment(s, NOW) == ("", False)
    chip = next(c for c in view.page_view(s, now=NOW).chips if c.key == view.CHIP_LEARNING)
    assert chip.text == "Lernen: von Hand"


def test_old_schema_keeps_its_counter():
    s = snap(learning={"state": "bereit", "trusted_new": 40, "threshold": 100, "due": False})
    assert view.learning_segment(s, NOW) == ("Lernen: 40 von 100 neuen Beispielen", False)


@pytest.mark.parametrize("phase, detail, text", [
    ("scan", None, "Modell wird gebaut – Schritt 1 von 5: Tracks einlesen (3/10)"),
    ("training", "crnn: Epoche 1 von 2",
     "Modell wird gebaut – Schritt 3 von 5: Modell trainieren (3/10) – crnn: Epoche 1 von 2"),
    ("neu", None, "Modell wird gebaut – Schritt 3 von 5: neu (3/10)"),
])
def test_running_with_phase(phase, detail, text):
    n = {"scan": 1}.get(phase, 3)
    s = snap(learning=learning(state="laeuft", phase=phase, phase_n=n, phase_total=5, done=3, total=10,
                               detail=detail))
    assert view.learning_segment(s, NOW) == (text, False)
    chip = next(c for c in view.page_view(s, now=NOW).chips if c.key == view.CHIP_LEARNING)
    assert (chip.text, chip.tooltip) == ("Modell wird gebaut", text)


def test_running_without_phase_and_without_counts():
    s = snap(learning=learning(state="laeuft"))
    assert view.learning_segment(s, NOW) == ("Modell wird gebaut …", False)
    s = snap(learning=learning(state="laeuft", phase="speichern", phase_n=5, phase_total=5))
    assert view.learning_segment(s, NOW) == ("Modell wird gebaut – Schritt 5 von 5: Modell speichern", False)


@pytest.mark.parametrize("entry, text, failed", [
    (dict(result="abgelehnt", version=None),
     "Modell zu ungenau – mehr Tracks mit sauberen Cues sammeln und neu bauen", False),
    (dict(result="abgebrochen", version=None), "Modellbau abgebrochen", False),
    (dict(result="fehler", reason="zu_wenig_beispiele", version=None),
     "Modellbau: zu wenige Tracks mit Cues auf dem Takt", True),
    (dict(result="fehler", reason="unterbrochen", version=None),
     "Modellbau unterbrochen – bitte neu starten", True),
    (dict(result="fehler", reason="voraussetzung_fehlt", version=None),
     "Modellbau: Voraussetzungen fehlen – unter „Auto-Cue einrichten …“ prüfen", True),
    (dict(result="fehler", reason="intern", version=None),
     "Modellbau fehlgeschlagen – Details im Log", True),
])
def test_results_of_a_training_run(entry, text, failed):
    s = snap(learning=learning(last=last(**entry)))
    assert view.learning_segment(s, NOW) == (text, failed)


def test_general_failure_names_the_log():
    s = snap(learning=learning(log="C:/state/train/runs/x/lauf.log",
                               last=last(result="fehler", reason="intern", version=None)))
    assert view.learning_segment(s, NOW) == (
        "Modellbau fehlgeschlagen – Details in C:/state/train/runs/x/lauf.log", True)
    chip = next(c for c in view.page_view(s, now=NOW).chips if c.key == view.CHIP_LEARNING)
    assert chip.variant == "bad"


def test_old_schema_results_stay_as_before():
    s = snap(learning={"state": "bereit", "last": {"result": "uebernommen",
                                                   "finished_at": "2026-12-04T11:00:00"}})
    assert view.learning_segment(s, NOW) == ("Neues Modell übernommen", False)
    assert view.page_view(s, now=NOW).setup is None


def test_texts_in_english(monkeypatch):
    from musicautomate.core import i18n
    monkeypatch.setattr(i18n, "_current_language", "en")
    pv = view.page_view(view.snapshot_failed(view.Snapshot(), bridge.DEAKTIVIERT), now=NOW)
    assert pv.empty_text == "Auto-Cue is not set up yet or switched off."
    assert pv.setup.label == "Set up Auto-Cue …"
    s = snap(learning=learning(state="laeuft", phase="merkmale", phase_n=2, phase_total=5, done=1, total=4))
    assert view.learning_segment(s, NOW)[0] == "Building model – step 2 of 5: computing features (1/4)"


# ---------------------------------------------------------------------------
# Nachtrag 04.12.2026: Bau laeuft bzw. gebaut, nicht aktiv
# ---------------------------------------------------------------------------

RUNNING = learning(state="laeuft", phase="merkmale", phase_n=2, phase_total=5, done=3, total=10)
RUNNING_TEXT = "Modell wird gebaut – Schritt 2 von 5: Merkmale berechnen (3/10)"


def _disabled(**kw):
    return replace(view.snapshot_failed(view.Snapshot(), bridge.DEAKTIVIERT), features=NEW,
                   setup=dict(SETUP_OK), **kw)


def test_a_running_build_shows_while_auto_cue_is_off():
    """Anlass: Neue Nutzer haben Auto-Cue aus, bis "Modell verwenden"
    gelang — gerade sie sahen weder den laufenden Bau noch einen
    Einstieg dazu. Ursache: bei DEAKTIVIERT gewannen _hidden_text und
    setup_button immer (fester Text, Schritt ""). Absicht: der Leertext nennt
    den Bau, der Knopf oeffnet den Dialog im Schritt "build"."""
    pv = view.page_view(_disabled(learning=dict(RUNNING)), now=NOW)
    assert (pv.show_table, pv.empty_text) == (False, RUNNING_TEXT)
    assert (pv.setup.action, pv.setup.label, pv.setup_step) == (view.ACTION_SETUP, "Bau ansehen …", "build")


def test_a_built_model_shows_while_auto_cue_is_off():
    """Gebaut, nicht aktiv, Auto-Cue aus -> Hinweis + "Modell
    verwenden …" (Dialog im Schritt Ergebnis)."""
    pv = view.page_view(_disabled(learning=learning(last=last())), now=NOW)
    assert (pv.show_table, pv.empty_text) == (False, "Neues Modell gebaut – noch nicht aktiv")
    assert (pv.setup.label, pv.setup_step) == ("Modell verwenden …", "result")


def test_auto_cue_off_without_a_build_stays_as_before():
    for state in (learning(), learning(last=last(result="fehler", reason="intern")), {"state": "nicht_verfuegbar"}):
        pv = view.page_view(_disabled(learning=state), now=NOW)
        assert pv.empty_text == "Auto-Cue ist noch nicht eingerichtet oder ausgeschaltet."
        assert (pv.setup.label, pv.setup_step) == ("Auto-Cue einrichten …", "")
    # altes autocue (features ()): nichts Neues
    pv = view.page_view(replace(_disabled(learning=dict(RUNNING)), features=()), now=NOW)
    assert pv.empty_text == "Auto-Cue ist ausgeschaltet – einschalten unter Einstellungen ▸ Auto-Cue."
    assert pv.setup is None


def test_no_model_while_building_does_not_offer_a_second_build():
    """Anlass: Auto-Cue an, noch kein Modell, ein Bau laeuft: die
    Statuszeile sagte "„Modell bauen …“ baut eins" und zeigte daneben den
    laufenden Bau; der Knopf "Modell bauen …" haette nur laeuft_schon
    geerntet. Ursache: Regel 7 und setup_button pruefen learning.state nicht.
    Absicht: kein Bau-Angebot waehrend eines Baus; der Knopf zeigt den Bau."""
    pv = view.page_view(snap(model_available=False, model_version=None, learning=dict(RUNNING)), now=NOW)
    assert pv.status_text == "Auto-Cue: noch kein Modell. · " + RUNNING_TEXT
    assert (pv.setup.label, pv.setup_step) == ("Bau ansehen …", "build")


def test_running_build_texts_in_english(monkeypatch):
    from musicautomate.core import i18n
    monkeypatch.setattr(i18n, "_current_language", "en")
    pv = view.page_view(snap(model_available=False, model_version=None, learning=dict(RUNNING)), now=NOW)
    assert pv.status_text.startswith("Auto-Cue: no model yet. · Building model")
    assert pv.setup.label == "View build …"
    assert pv.setup.tooltip == "Shows the progress of the model build."
