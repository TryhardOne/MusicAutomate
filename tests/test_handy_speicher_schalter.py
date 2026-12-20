"""Handy Lokal Speicher als Ganzes abschaltbar, fuer neue Nutzer aus (05.12.2026).

Anforderung: Der Handy Lokal Speicher (Export nach lokal samt dem Genre-Adder,
der dabei mitlaeuft) laesst sich grundsaetzlich abschalten und ist
standardmaessig aus; eine schon bestehende Einrichtung behaelt ihn an.

Der Hauptschalter ist der Config-Key export_copy_to_dump:

- core/config.py: DEFAULTS["export_copy_to_dump"] ist False. Ein gespeicherter
  Wert bleibt immer; eine config.json, die es schon gab und den Key noch nicht
  kennt, behaelt das bisherige Verhalten (an).
- gui/pages/settings_page.py: der Haken "Handy Lokal Speicher nutzen" steht in
  der Gruppe "Pfade" direkt ueber der Ordner-Zeile; ist er aus, verschwindet
  die Ordner-Zeile (auch aus der Suche).
- core/exporter.py, gui/widgets/workers.py: ohne ausdrueckliches
  copy_to_dump=True wird nichts in den Ordner kopiert, kein Cover verkleinert
  und genreTitleNameAdder.pyw nicht gestartet; die Meldungen nennen dann kein
  "gedumpt".
- gui/pages/export_page.py: Rueckfrage und Fertig-Meldung ohne den Handy-Teil.

Kein Test fasst echte Ordner an: config.json und alle Dateien liegen in
Temp-Verzeichnissen.

Lauf: QT_QPA_PLATFORM=offscreen python -m pytest tests/test_handy_speicher_schalter.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import inspect
import json
import unittest
from pathlib import Path
from unittest import mock

import pytest

from musicautomate.core import config as config_mod
from musicautomate.core import i18n
from musicautomate.core.settings_search import KEY_SYNONYMS

from PySide6.QtWidgets import QApplication, QFormLayout, QGroupBox, QWidget

from tests.test_export_criteria import _FakeCriteriaWorker, _TrackDir, _action

PROJECT_ROOT = Path(__file__).resolve().parents[1]
KEY = "export_copy_to_dump"
LABEL_DE = "Handy Lokal Speicher nutzen"


# ---------------------------------------------------------------------------
# Hilfen
# ---------------------------------------------------------------------------

@pytest.fixture
def cfg_file(tmp_path, monkeypatch):
    """Temp-config.json, frische Config (Singleton und Klassen-Dict zurueckgesetzt)."""
    path = tmp_path / "config.json"
    monkeypatch.setattr(config_mod, "CONFIG_FILE", path)
    monkeypatch.setattr(config_mod.Config, "_instance", None)
    monkeypatch.setattr(config_mod.Config, "_data", {})
    monkeypatch.setenv("COMPUTERNAME", "STUDIOLAPTOP")
    return path


def _on_disk(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def make_page(qapp, cfg_file, monkeypatch):
    pages = []

    def build(language="de"):
        monkeypatch.setattr(i18n, "_current_language", language)
        from musicautomate.gui.pages.settings_page import SettingsPage
        page = SettingsPage()
        pages.append(page)
        return page

    yield build
    for page in pages:
        page._search.close_popup()
        page.deleteLater()
    qapp.processEvents()


def _group_of(widget) -> QGroupBox:
    parent = widget.parentWidget()
    while parent is not None and not isinstance(parent, QGroupBox):
        parent = parent.parentWidget()
    return parent


def _form_row(widget) -> tuple[QFormLayout, int, QWidget]:
    """(Formular, Zeile, Feld-Widget der Zeile), in der `widget` steht."""
    form = _group_of(widget).layout()
    assert isinstance(form, QFormLayout)
    field = widget
    while True:
        row, _role = form.getWidgetPosition(field)
        if row >= 0:
            return form, row, field
        field = field.parentWidget()
        assert field is not None, "Widget steht in keiner Formular-Zeile"


def _dump_row_shown(page) -> bool:
    return page._inputs["dump_dir"].isVisibleTo(page)


# ---------------------------------------------------------------------------
# Config: Vorgabe aus, Bestand bleibt
# ---------------------------------------------------------------------------

def test_default_is_off():
    assert config_mod.DEFAULTS[KEY] is False


def test_fresh_config_has_the_phone_storage_off(cfg_file):
    cfg = config_mod.Config()
    assert cfg.get(KEY) is False
    assert _on_disk(cfg_file)[KEY] is False


@pytest.mark.parametrize("stored", [True, False])
def test_a_stored_value_is_never_changed(cfg_file, stored):
    cfg_file.write_text(json.dumps({"music_dir": "X:/neu", KEY: stored}), encoding="utf-8")
    cfg = config_mod.Config()
    assert cfg.get(KEY) is stored
    assert _on_disk(cfg_file)[KEY] is stored


def test_existing_config_older_than_the_switch_keeps_the_feature(cfg_file):
    """Die Datei gab es schon, der Key fehlt: bisher wurde kopiert — das bleibt."""
    cfg_file.write_text(json.dumps({"music_dir": "X:/neu", "dump_dir": "X:/handy"}), encoding="utf-8")
    cfg = config_mod.Config()
    assert cfg.get(KEY) is True
    saved = _on_disk(cfg_file)
    assert saved[KEY] is True
    assert saved["music_dir"] == "X:/neu" and saved["dump_dir"] == "X:/handy"
    # ... und beim naechsten Start unveraendert
    config_mod.Config._instance = None
    config_mod.Config._data = {}
    assert config_mod.Config().get(KEY) is True


@pytest.mark.parametrize("content", ["{}", "kein json", "[]", ""])
def test_empty_or_broken_config_counts_as_new(cfg_file, content):
    cfg_file.write_text(content, encoding="utf-8")
    assert config_mod.Config().get(KEY) is False


# ---------------------------------------------------------------------------
# Einstellungen: Haken ueber dem Ordner, Ordner-Zeile nur wenn an
# ---------------------------------------------------------------------------

def test_switch_sits_in_paths_directly_above_the_folder(make_page):
    page = make_page()
    box = page._inputs[KEY]
    assert box.text() == LABEL_DE
    assert box.toolTip().strip()
    assert "genreTitleNameAdder" in box.toolTip()
    assert _group_of(box).property("group_source") == "Pfade"
    form, row, _ = _form_row(box)
    dump_form, dump_row, _ = _form_row(page._inputs["dump_dir"])
    assert dump_form is form
    assert dump_row == row + 1
    # in der Gruppe "Export" steht kein zweiter Schalter mehr
    texts = [w.text() for w in page.findChildren(type(box))]
    assert not [text for text in texts if text != LABEL_DE and ("Handy" in text or "Backup nach" in text)], texts


def test_new_user_sees_no_folder_row(make_page):
    page = make_page()
    assert page._inputs[KEY].isChecked() is False
    assert _dump_row_shown(page) is False
    form, row, field = _form_row(page._inputs["dump_dir"])
    assert field.isHidden() and form.labelForField(field).isHidden()
    assert page._setting_visible("dump_dir") is False
    assert page._setting_visible(KEY) is True
    assert page._setting_visible("library_dir") is True


def test_switching_on_shows_the_folder_and_saves(make_page, cfg_file):
    page = make_page()
    before = _on_disk(cfg_file)["dump_dir"]
    page._inputs[KEY].setChecked(True)
    assert _on_disk(cfg_file)[KEY] is True
    assert _dump_row_shown(page) is True
    form, row, field = _form_row(page._inputs["dump_dir"])
    assert not field.isHidden() and not form.labelForField(field).isHidden()
    assert page._setting_visible("dump_dir") is True
    page._inputs[KEY].setChecked(False)
    assert _on_disk(cfg_file)[KEY] is False
    assert _dump_row_shown(page) is False
    assert page._setting_visible("dump_dir") is False
    assert _on_disk(cfg_file)["dump_dir"] == before   # der Ordner bleibt gemerkt


def test_existing_user_keeps_switch_and_folder(make_page, cfg_file):
    cfg_file.write_text(json.dumps({KEY: True, "dump_dir": "X:/handy"}), encoding="utf-8")
    page = make_page()
    assert page._inputs[KEY].isChecked() is True
    assert _dump_row_shown(page) is True
    assert page._inputs["dump_dir"].text() == "X:/handy"
    assert page._setting_visible("dump_dir") is True


def test_reloading_the_values_follows_the_config(make_page, cfg_file):
    page = make_page()
    assert _dump_row_shown(page) is False
    config_mod.Config().set(KEY, True)
    page._load_values()
    assert page._inputs[KEY].isChecked() is True and _dump_row_shown(page) is True
    config_mod.Config().set(KEY, False)
    page._load_values()
    assert page._inputs[KEY].isChecked() is False and _dump_row_shown(page) is False


def test_switch_is_translated(make_page):
    tooltip_de = make_page("de")._inputs[KEY].toolTip()
    box = make_page("en")._inputs[KEY]
    assert box.text() == i18n._EN[LABEL_DE] == "Use phone local storage"
    assert box.toolTip() == i18n._EN[tooltip_de] != tooltip_de
    assert "genreTitleNameAdder.pyw" in box.toolTip()


def test_search_words_find_the_switch():
    words = KEY_SYNONYMS[KEY].split()
    for word in ("handy", "phone", "deaktivieren", "ausschalten", "genretitlenameadder", "kopie"):
        assert word in words, word


# ---------------------------------------------------------------------------
# Exporter und Worker: ohne ausdrueckliches An passiert im Handy-Ordner nichts
# ---------------------------------------------------------------------------

def test_copying_is_off_unless_asked_for():
    from musicautomate.core.exporter import Exporter
    from musicautomate.gui.widgets.workers import ExportWorker
    assert inspect.signature(Exporter.execute).parameters["copy_to_dump"].default is False
    assert inspect.signature(ExportWorker.__init__).parameters["copy_to_dump"].default is False


class ExporterWithoutPhoneStorageTests(_TrackDir):

    def _plan(self, name):
        lib = os.path.join(self._tmp.name, "lib", "Techno")
        return {
            "filename": name, "src": os.path.join(self.src, name),
            "dst": os.path.join(lib, name), "genre": "Techno", "target_dir": lib,
            "target_dir_exists": False, "exists": False,
        }

    def _run(self, **kwargs):
        self._track("A - One.mp3")
        ex = self._exporter()
        self.adder_runs = []
        ex._run_genre_title_name_adder = lambda: self.adder_runs.append(1)
        with mock.patch.object(i18n, "_current_language", "de"):
            stats = ex.execute([self._plan("A - One.mp3")], **kwargs)
        return stats

    def test_off_leaves_the_folder_alone(self):
        dump = os.path.join(self._tmp.name, "dump")
        for kwargs in ({}, {"copy_to_dump": False}):
            with self.subTest(kwargs=kwargs):
                stats = self._run(**kwargs)
                self.assertEqual(stats["copied"], 1)
                self.assertEqual(stats["dumped"], 0)
                self.assertFalse(os.path.exists(dump), "Handy-Ordner wurde angelegt")
                self.assertEqual(self.adder_runs, [])
                done = [line for line in self.logged if line.startswith("Export fertig")]
                self.assertEqual(done, ["Export fertig: 1 neu, 0 überschrieben, 0 geskippt, 1 gelöscht"])
                os.remove(os.path.join(self._tmp.name, "lib", "Techno", "A - One.mp3"))

    def test_off_does_not_start_the_script_lying_in_the_folder(self):
        dump = os.path.join(self._tmp.name, "dump")
        os.makedirs(dump)
        with open(os.path.join(dump, "genreTitleNameAdder.pyw"), "w", encoding="utf-8") as f:
            f.write("raise SystemExit('darf nie laufen')\n")
        self._run(copy_to_dump=False)
        self.assertEqual(self.adder_runs, [])
        self.assertEqual(os.listdir(dump), ["genreTitleNameAdder.pyw"])

    def test_on_copies_and_says_so(self):
        dump = os.path.join(self._tmp.name, "dump")
        stats = self._run(copy_to_dump=True)
        self.assertEqual(stats["dumped"], 1)
        self.assertEqual(os.listdir(dump), ["A - One.mp3"])
        self.assertEqual(self.adder_runs, [1])
        done = [line for line in self.logged if line.startswith("Export fertig")]
        self.assertEqual(done, ["Export fertig: 1 neu, 0 überschrieben, 0 geskippt, 1 gedumpt, 1 gelöscht"])


# ---------------------------------------------------------------------------
# Export-Seite
# ---------------------------------------------------------------------------

class ExportPagePhoneStorageTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _page(self, cfg):
        from musicautomate.gui.pages import export_page
        self.export_page = export_page
        _FakeCriteriaWorker.instances = []
        for p in (
            mock.patch.object(export_page, "Config", return_value=cfg),
            mock.patch.object(export_page, "ExportCriteriaWorker", _FakeCriteriaWorker),
            mock.patch.object(export_page, "ExportWorker"),
            mock.patch.object(export_page, "Exporter"),
            mock.patch.object(i18n, "_current_language", "de"),
        ):
            p.start()
            self.addCleanup(p.stop)
        page = export_page.ExportPage()
        page._start_discovery = lambda: None
        page._dirty = False
        page._populate_from_payload({"planned": [_action("A - One.mp3")], "errors": []})
        self.addCleanup(lambda: (page.hide(), page.deleteLater(), self.app.processEvents()))
        return page

    def test_missing_setting_means_off(self):
        page = self._page({"music_dir": r"X:\newTracks"})
        page._execute()
        self.assertIs(_FakeCriteriaWorker.instances[-1].copy_to_dump, False)

    def test_setting_is_passed_on(self):
        for value in (True, False):
            with self.subTest(value=value):
                page = self._page({"music_dir": r"X:\newTracks", KEY: value})
                page._execute()
                self.assertIs(_FakeCriteriaWorker.instances[-1].copy_to_dump, value)

    def _question(self, page, copy_to_dump):
        texts = []
        box = self.export_page.QMessageBox
        with mock.patch.object(box, "exec", lambda self_: texts.append(self_.text()) or 0):
            answer = page._ask_export([_action("A - One.mp3")], set(), copy_to_dump)
        self.assertFalse(answer)
        return texts[0]

    def test_question_names_the_phone_storage_only_when_on(self):
        page = self._page({"music_dir": r"X:\newTracks", "dump_dir": r"X:\Handyablage"})
        on = self._question(page, True)
        off = self._question(page, False)
        self.assertEqual(off, "1 von 1 Dateien kopieren und exportierte Quellen löschen?")
        self.assertEqual(on, "1 von 1 Dateien kopieren + Kopie in den Handy Lokal Speicher und exportierte Quellen löschen?")
        self.assertNotIn("Handyablage", on)

    def _finish(self, page, copy_to_dump):
        page._start_export([_action("A - One.mp3")], copy_to_dump, set(), None, mock.Mock())
        page._export_result = {"copied": 1, "overwritten": 0, "skipped": 0, "dumped": int(copy_to_dump),
                               "deleted": 1, "errors": [], "exported": []}
        page._finalize_export()
        return page._status.text()

    def test_done_message_counts_the_phone_copies_only_when_on(self):
        page = self._page({"music_dir": r"X:\newTracks"})
        self.assertEqual(self._finish(page, False),
                         "Fertig: 1 neu, 0 überschrieben, 0 geskippt, 1 gelöscht, 0 Fehler")
        self.assertEqual(self._finish(page, True),
                         "Fertig: 1 neu, 0 überschrieben, 0 geskippt, 1 gedumpt, 1 gelöscht, 0 Fehler")


# ---------------------------------------------------------------------------
# Anleitung
# ---------------------------------------------------------------------------

def test_readme_describes_the_switch():
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    assert "*Use phone local storage*" in readme
    sentence = next(line for line in readme.splitlines() if "*Use phone local storage*" in line)
    assert "off by default" in sentence
    assert "genreTitleNameAdder.pyw" in sentence
    assert "Optional backup to the dump folder" not in readme


if __name__ == "__main__":
    unittest.main()
