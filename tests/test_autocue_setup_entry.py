"""Einstieg in die Einrichtung von Auto-Cue.

Anlass: Auto-Cue soll auf jedem Rechner einrichtbar sein (mitgeliefertes
autocue, eigenes Modell). Der Dialog liegt in gui/widgets/autocue_setup_dialog.py;
hier geht es um die Wege dorthin: den Knopf "Auto-Cue einrichten …" in der leeren Ansicht
und in der Filterzeile des Moduls, den Knopf in der Einstellungsgruppe, das
Signal autocue_setup_requested(step) beider Seiten und
MainWindow.open_autocue_setup(step), das den Dialog-Modul
gui/widgets/autocue_setup_dialog laedt — fehlt es, steht eine
Logzeile da. Ausserdem das Ordnerfeld: leer = "mitgeliefert", der alte
Vorgabewert erscheint ausserhalb von STUDIOPC leer und wird nie
zurueckgeschrieben (auf STUDIOPC bleibt alles wie es war).
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import json
from dataclasses import replace

import pytest
from PySide6.QtWidgets import QApplication, QGroupBox, QPushButton

from musicautomate.core import autocue_bridge as bridge
from musicautomate.core import autocue_view as view
from musicautomate.core import config as config_mod
from musicautomate.gui.pages.autocue_page import AutoCuePage
from tests.test_autocue_page import FakeService, build_rows, snap  # noqa: F401
from tests.test_autocue_main_window import window  # noqa: F401  (Fixture)
from tests.test_settings_autocue import _autocue_group, cfg_file, make_page, qapp  # noqa: F401
from tests import conftest

NEW = ("einrichten/1", "lernen-neu/1", "lernstand/1", "setup/1", "raster/1")
LEGACY = bridge.LEGACY_AUTOCUE_DIR  # der alte Vorgabewert (Altordner auf dem freigegebenen Rechner)


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def page(app):
    p = AutoCuePage()
    found = []
    p.autocue_setup_requested.connect(found.append)
    p.requested = found
    yield p
    p.stop_workers()
    p.deleteLater()
    QApplication.processEvents()


# ---------------------------------------------------------------------------
# Modul Auto-Cue
# ---------------------------------------------------------------------------

def test_empty_view_offers_the_setup(page):
    page.attach_autocue(FakeService(snap(enabled=False, available=False, reason="deaktiviert")))
    assert page._empty.text() == "Auto-Cue ist noch nicht eingerichtet oder ausgeschaltet."
    button = page._btn_setupEmptyBtn
    assert not button.isHidden() and button.text() == "Auto-Cue einrichten …"
    assert page._btn_setupBtn.isHidden()
    button.click()
    assert page.requested == [""]


def test_a_known_old_autocue_has_no_setup_button(page):
    page.attach_autocue(FakeService(snap(enabled=False, available=False, reason="deaktiviert", features=())))
    assert page._btn_setupEmptyBtn.isHidden() and page._btn_setupBtn.isHidden()


def test_a_built_model_is_offered_in_the_filter_bar(page):
    learning = {"state": "bereit", "auto": False, "due": False,
                "last": {"result": "uebernommen", "activated": False, "version": "v-20261204-120000",
                         "finished_at": "2026-12-04T12:30:00"}}
    page.attach_autocue(FakeService(snap(features=NEW, learning=learning), build_rows()))
    button = page._btn_setupBtn
    assert not button.isHidden() and button.text() == "Modell verwenden …"
    assert page._btn_setupEmptyBtn.isHidden()
    button.click()
    assert page.requested == ["result"]


def test_a_normal_table_has_no_setup_button(page):
    page.attach_autocue(FakeService(snap(features=NEW), build_rows()))
    assert page._btn_setupBtn.isHidden() and page._btn_setupEmptyBtn.isHidden()


# ---------------------------------------------------------------------------
# Einstellungen
# ---------------------------------------------------------------------------

def test_settings_has_the_setup_button(make_page):
    page = make_page()
    found = []
    page.autocue_setup_requested.connect(found.append)
    group = _autocue_group(page)
    buttons = [b for b in group.findChildren(QPushButton) if b.objectName() == "autocueSetupBtn"]
    assert len(buttons) == 1 and buttons[0].text() == "Auto-Cue einrichten …"
    buttons[0].click()
    assert found == [""]


def test_the_folder_field_means_bundled_when_empty(make_page):
    page = make_page()
    line = page._inputs["autocue_dir"]
    assert line.placeholderText() == "mitgeliefert"
    assert line.text() == ""


def test_the_old_default_shows_empty_off_studiopc_and_is_never_written_back(make_page, cfg_file):
    cfg_file.write_text(json.dumps({"autocue_dir": LEGACY}), encoding="utf-8")
    page = make_page()   # Rechner STUDIOLAPTOP
    line = page._inputs["autocue_dir"]
    assert line.text() == ""
    line.editingFinished.emit()
    assert json.loads(cfg_file.read_text(encoding="utf-8"))["autocue_dir"] == LEGACY


@pytest.mark.parametrize("old", [r"C:\Users\owner\Tools\autocue", "d:/users/x/tools/autocue/"])
def test_without_owner_file_the_old_form_shows_empty_and_is_never_written_back(make_page, cfg_file, monkeypatch,
                                                                               owner_missing, old):
    """Ohne Besitzerdatei: ein Ordner in der Form des alten Vorgabewerts, den
    es hier nicht gibt, meint das mitgelieferte autocue (Fremde mit alter
    config.json) — leer angezeigt, nie zurueckgeschrieben."""
    cfg_file.write_text(json.dumps({"autocue_dir": old}), encoding="utf-8")
    monkeypatch.setenv("COMPUTERNAME", "STUDIOPC")
    page = make_page()
    line = page._inputs["autocue_dir"]
    assert line.text() == ""
    line.editingFinished.emit()
    assert json.loads(cfg_file.read_text(encoding="utf-8"))["autocue_dir"] == old


def test_without_owner_file_an_existing_old_folder_stays_visible(make_page, cfg_file, monkeypatch, owner_missing):
    """Gibt es den Ordner hier, startet er ohne Besitzerdatei nicht
    (besitzer_fehlt) — die Einstellung zeigt ihn wie eingestellt."""
    old = r"C:\Users\owner\Tools\autocue"
    cfg_file.write_text(json.dumps({"autocue_dir": old}), encoding="utf-8")
    monkeypatch.setattr(bridge, "_exists_here", lambda raw: True)
    page = make_page()
    assert page._inputs["autocue_dir"].text() == old
    assert bridge.blocked_old_dir(old)


def test_on_studiopc_the_old_folder_stays_visible(make_page, cfg_file, monkeypatch):
    cfg_file.write_text(json.dumps({"autocue_dir": LEGACY}), encoding="utf-8")
    monkeypatch.setenv("COMPUTERNAME", "STUDIOPC")
    page = make_page()
    assert page._inputs["autocue_dir"].text() == LEGACY


def test_tooltips_name_no_computer_and_explain_the_learning_stage(make_page):
    page = make_page()
    # der freigegebene Rechner heisst in der Suite STUDIOPC (Besitzerdatei der Suite)
    assert bridge.AUTOCUE_HOST == conftest.OWNER_HOST == "STUDIOPC"
    assert "STUDIOPC" not in page._inputs["autocue_enabled"].toolTip()
    tip = page._inputs["autocue_auto_learn"].toolTip()
    assert "Lernstufe" in tip and "ca. 1 Stunde" not in tip


# ---------------------------------------------------------------------------
# MainWindow
# ---------------------------------------------------------------------------

def test_open_setup_without_the_dialog_logs_a_line(window, monkeypatch):
    """Fehlt das Dialog-Modul, steht eine Logzeile da.
    Das Modul liegt im Baum — das Fehlen wird nachgestellt."""
    import sys
    monkeypatch.setitem(sys.modules, "musicautomate.gui.widgets.autocue_setup_dialog", None)
    lines = []
    monkeypatch.setattr(window._logger, "log", lambda module, text, level="": lines.append((module, text)))
    window.open_autocue_setup("build")
    assert lines == [("Auto-Cue", "Der Einrichtungs-Dialog für Auto-Cue ist in dieser Version noch "
                                  "nicht enthalten.")]


def test_open_setup_calls_the_dialog_module(window, monkeypatch):
    import sys
    import types
    calls = []
    module = types.ModuleType("musicautomate.gui.widgets.autocue_setup_dialog")
    module.open_setup_dialog = lambda parent, service, step: calls.append((parent, service, step))
    monkeypatch.setitem(sys.modules, "musicautomate.gui.widgets.autocue_setup_dialog", module)
    window.open_autocue_setup("library")
    assert calls == [(window, window.autocue_service(), "library")]


def test_pages_are_wired_to_open_the_setup(window, monkeypatch):
    from musicautomate.gui import main_window as mw
    seen = []
    monkeypatch.setattr(window, "open_autocue_setup", seen.append)
    for class_name in ("AutoCuePage", "SettingsPage"):
        index = next(i for i, spec in enumerate(mw._PAGE_SPECS) if spec[2] == class_name)
        page = window._ensure_page(index)
        page.autocue_setup_requested.emit(class_name)
    assert seen == ["AutoCuePage", "SettingsPage"]


# ---------------------------------------------------------------------------
# Config: ein leerer autocue_dir bleibt leer
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("stored", ["", LEGACY, "D:/eigenes/autocue"], ids=["leer", "altordner", "eigener"])
def test_config_keeps_the_folder_as_stored(cfg_file, monkeypatch, stored):
    """Config._load fuellt leere Pfade aus DEFAULTS nach (_PATH_KEYS_BACKFILL);
    autocue_dir gehoert nicht dazu — leer heisst "mitgeliefert", und weder
    Laden noch Speichern schreibt etwas anderes hinein."""
    monkeypatch.setenv("COMPUTERNAME", "STUDIOLAPTOP")
    cfg_file.write_text(json.dumps({"autocue_dir": stored}), encoding="utf-8")
    cfg = config_mod.Config()
    assert cfg.get("autocue_dir") == stored
    cfg.save()
    config_mod.Config._instance = None
    config_mod.Config._data = {}
    assert config_mod.Config().get("autocue_dir") == stored
    assert json.loads(cfg_file.read_text(encoding="utf-8"))["autocue_dir"] == stored
