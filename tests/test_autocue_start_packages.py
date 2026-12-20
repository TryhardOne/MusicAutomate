"""Auto-Cue an, im Interpreter der App fehlt numpy (Zusammenbau
04.12.2026).

Anlass: Ein fremder Rechner mit eingeschaltetem Auto-Cue, aber ohne numpy
im Interpreter der App (z. B. Auto-Cue in den Einstellungen eingeschaltet,
bevor der Einrichtungsdialog lief, oder eine neue Python-Umgebung): jeder
Aufruf endete mit "Exit 1 ohne Ergebnisdokument: ModuleNotFoundError", die
Statuszeile zeigte "Auto-Cue: Fehler - Details im Log", ohne Einstieg in die
Einrichtung. Ursache: Vertrag 0.4 (numpy und mutagen prueft MusicAutomate
SELBST, bevor es autocue aufruft; autocue kann ihr Fehlen nicht melden) galt
nur im Dialog, nicht in der Vorpruefung der Bruecke. Absicht: die Vorpruefung
meldet den eigenen Grund pakete_fehlen (im Arbeits-Thread, nie im
GUI-Thread: preflight laeuft nur in bridge.run), startet autocue nicht, und
die Seite zeigt den Grund mit dem Knopf "Auto-Cue einrichten ...". Nur fuer
den eigenen Interpreter (executable None); ein anderer (Verbundtest) wird
nicht im Prozess der App geprueft. tests/conftest.py schaltet die Pruefung
fuer die uebrige Suite ab (der Interpreter der Testumgebung hat kein numpy,
die Attrappe braucht es nicht).
"""

from __future__ import annotations

from musicautomate.core import autocue_bridge as bridge
from musicautomate.core import autocue_setup as rules
from musicautomate.core import autocue_view as view


def _missing_numpy(monkeypatch):
    monkeypatch.setattr(bridge, "start_packages_missing", lambda: ("numpy",))


def test_the_start_packages_are_numpy_and_mutagen_in_one_place():
    assert bridge.START_PACKAGES == rules.START_PACKAGES == ("numpy", "mutagen")


def test_missing_start_packages_asks_find_spec_for_each():
    asked = []

    def find_spec(name):
        asked.append(name)
        return None if name == "numpy" else object()

    assert bridge.missing_start_packages(find_spec=find_spec) == ("numpy",)
    assert asked == ["numpy", "mutagen"]


def test_preflight_refuses_without_the_start_packages(monkeypatch):
    _missing_numpy(monkeypatch)
    pre = bridge.preflight({"autocue_enabled": True, "autocue_dir": ""})
    assert (pre.ok, pre.reason) == (False, bridge.PAKETE_FEHLEN)
    # ein ausdruecklich anderer Interpreter (Verbundtest) wird hier nicht geprueft
    other = bridge.preflight({"autocue_enabled": True, "autocue_dir": ""}, executable=bridge.sys.executable)
    assert other.ok


def test_run_does_not_start_autocue_and_names_the_packages(monkeypatch, tmp_path):
    _missing_numpy(monkeypatch)

    def popen(*_a, **_k):
        raise AssertionError("autocue darf nicht starten")

    result = bridge.run({"autocue_enabled": True, "autocue_dir": ""}, "status", [], work_dir=tmp_path,
                        popen=popen)
    assert (result.ok, result.reason, result.data) == (False, bridge.PAKETE_FEHLEN, None)
    assert "numpy" in result.error


def test_the_page_explains_it_and_offers_the_setup(monkeypatch):
    _missing_numpy(monkeypatch)
    result = bridge.run({"autocue_enabled": True, "autocue_dir": ""}, "status", [], work_dir="unbenutzt")
    snap = view.snapshot_failed(view.Snapshot(), result.reason, result.error,
                                cfg={"autocue_enabled": True, "autocue_dir": ""})
    strip = view.strip_view(snap)
    assert "Auto-Cue einrichten" in strip.text and "Pakete" in strip.text, strip.text
    assert strip.text != "Auto-Cue: Fehler – Details im Log."
    page = view.page_view(snap)
    assert page.empty_text
    button, step = view.setup_button(snap)
    assert (button.label, step) == ("Auto-Cue einrichten …", view.SETUP_STEP_START)


# --------------------------------------------------------------------------- Stufe int2, 04.12.2026
# Anlass: die Vorpruefung galt auch fuer einen
# ausdruecklich eingestellten Ordner mit einem ALTEN autocue (STUDIOPC,
# dort bleibt alles wie es war). Nachgestellt (Attrappe als altes autocue, eingestellter
# Ordner, App-Python ohne numpy): Statuszeile "es fehlen Python-Pakete",
# Knopf "Auto-Cue einrichten ...", im Dialog installiert Schritt 1 die Pakete
# des MITGELIEFERTEN autocue (rules.REQUIREMENTS), danach endet die
# Library-Pruefung beim alten autocue in "dieses autocue kann kein eigenes
# Modell bauen - ... Ordnerfeld leeren". Das alte autocue braucht fuer
# vorschlag weitere Pakete (librosa, soundfile, numba, tqdm laut seinem
# pyproject.toml), die der Dialog nie installiert: der Weg fuehrt nicht ans
# Ziel, und der Rat (Ordnerfeld leeren) widerspricht dem bewusst eingestellten
# Altordner. Entscheidung: die Vorpruefung nur fuer das mitgelieferte autocue;
# ein ausdruecklich eingestellter anderer Ordner verhaelt sich wie im
# Ausgangsstand (autocue startet; fehlt dort numpy: "Fehler - Details im Log").

import os  # noqa: E402

import pytest  # noqa: E402

FAKE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_autocue")


def test_an_explicit_folder_is_not_checked_for_the_start_packages(monkeypatch):
    _missing_numpy(monkeypatch)
    pre = bridge.preflight({"autocue_enabled": True, "autocue_dir": FAKE_DIR})
    assert (pre.ok, pre.reason, pre.autocue_dir) == (True, bridge.OK, os.path.normpath(FAKE_DIR))


@pytest.mark.parametrize("setting", ["", "bundled"])
def test_the_bundled_autocue_is_still_checked(monkeypatch, setting):
    """Leer wie das mitgelieferte, auch wenn sein Ordner ausdruecklich eingetragen ist."""
    _missing_numpy(monkeypatch)
    raw = bridge.BUNDLED_DIR if setting else ""
    pre = bridge.preflight({"autocue_enabled": True, "autocue_dir": raw})
    assert (pre.ok, pre.reason) == (False, bridge.PAKETE_FEHLEN)


def test_an_old_autocue_in_an_explicit_folder_runs_as_before(monkeypatch, tmp_path):
    """Nachstellung nach der Entscheidung: die Attrappe als altes autocue im
    eingestellten Ordner antwortet auf status (die App startet es wie im
    Ausgangsstand); die Statuszeile ist nicht mehr der Rat zur Installation."""
    _missing_numpy(monkeypatch)
    monkeypatch.setenv("FAKE_AUTOCUE_OLD", "1")
    monkeypatch.setenv("FAKE_AUTOCUE_STATE_DIR", str(tmp_path / "state"))
    cfg = {"autocue_enabled": True, "autocue_dir": FAKE_DIR}
    result = bridge.run(cfg, "status", [], work_dir=tmp_path / "work")
    assert result.reason == bridge.OK, (result.error, result.tail)
    assert "features" not in result.data  # wirklich das alte Schema
    snap = view.snapshot_failed(view.Snapshot(), bridge.FEHLER, "ModuleNotFoundError: numpy", cfg=cfg)
    assert view.strip_view(snap).text == "Auto-Cue: Fehler – Details im Log."  # wie basis, falls es dort scheitert
