"""Export-Seite und Auto-Cue seit dem Modul Auto-Cue (29.11.2026).

Die kleine Auto-Cue-Leiste unter der Export-Tabelle ist weg (28.11.2026: sie
war zu klein, um damit zu arbeiten); angezeigt und bedient wird Auto-Cue im
eigenen Modul (gui/pages/autocue_page.py, tests/test_autocue_page.py). Die
Export-Seite haelt den sitzungsweiten Dienst nur noch fuer:

* die Schreibsperre — kein Export, waehrend Auto-Cue Cues in Library-Dateien
  schreibt (_execute und, nach den Rueckfragen, _confirm_and_export),
* note_export(exported) nach einem fertigen Export,
* request_status("export") nach einem gescheiterten Export.

Dazu das Log-Modul "Auto-Cue" direkt nach "Export". Die Seite bekommt einen
Fake-Dienst mit genau diesen Methoden; es laeuft kein Worker und kein
autocue. Die Rueckfrage wird ueber das Modul-Attribut export_page.QMessageBox
ersetzt — nie per MagicMock auf einer Qt-Klasse.

Lauf: PYTHONDONTWRITEBYTECODE=1 python -m pytest tests/test_export_page_autocue.py -q -p no:cacheprovider
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import gc
import sys

import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QPushButton

from musicautomate.core import i18n
from musicautomate.gui.pages import export_page
from musicautomate.gui.pages.export_page import ExportPage

BLOCKED = "Auto-Cue schreibt gerade Cues – bitte gleich noch einmal 'Ausführen'."
ACTION = {"filename": "A - One.mp3", "src": "src/A - One.mp3", "dst": "lib/A - One.mp3", "genre": "Techno",
          "target_dir": "lib", "target_dir_exists": True, "exists": False}


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _german():
    old = i18n._current_language
    i18n._current_language = "de"
    yield
    i18n._current_language = old


class FakeService:
    """Was die Export-Seite vom AutoCueService noch braucht — bewusst KEIN
    QObject und kein changed-Signal: die Seite verbindet sich mit nichts."""

    def __init__(self):
        self.calls = []
        self.writing = False

    def is_writing(self):
        return self.writing

    def note_export(self, exported):
        self.calls.append(("note_export", exported))

    def request_status(self, reason=""):
        self.calls.append(("request_status", reason))


def _dispose(widget):
    stop = getattr(widget, "stop_workers", None)
    if callable(stop):
        stop()
    QCoreApplication.processEvents()
    widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.fixture
def page(app):
    p = ExportPage()
    p._start_discovery = lambda: None      # kein echter Scan von music_dir
    yield p
    _dispose(p)


@pytest.fixture
def attached(page):
    service = FakeService()
    page.attach_autocue(service)
    return page, service


class _Box:
    """Ersatz fuer export_page.QMessageBox: merkt sich Titel/Text/Knoepfe und
    'klickt' den Knopf mit dem Text in CHOICE."""

    Icon = export_page.QMessageBox.Icon
    ButtonRole = export_page.QMessageBox.ButtonRole
    CHOICE = "Ja"

    def __init__(self, *args):
        self.buttons = []

    def setWindowTitle(self, text):
        pass

    def setText(self, text):
        pass

    def addButton(self, text, role):
        self.buttons.append((text, role))
        return text

    def setDefaultButton(self, button):
        pass

    def setEscapeButton(self, button):
        pass

    def setIcon(self, icon):
        pass

    def exec(self):
        return 0

    def clickedButton(self):
        # Genau das Objekt, das addButton zurueckgab (die Seite vergleicht mit "is").
        return next((b for b, _role in self.buttons if b == type(self).CHOICE), None)


# ---------------------------------------------------------------------------
# Keine Leiste mehr
# ---------------------------------------------------------------------------

def test_the_page_has_no_auto_cue_strip(attached):
    page, _service = attached
    assert not hasattr(page, "_autocue_strip")
    assert not hasattr(page, "_on_autocue_action")
    assert not hasattr(page, "_confirm_autocue_undo")
    names = {b.objectName() for b in page.findChildren(QPushButton)}
    assert "autocuePrimary" not in names and "autocueSecondary" not in names
    assert names >= {"execBtn", "reloadBtn", "historyBtn"}, "Ausführen / Neu laden / Verlauf bleiben"


def test_the_strip_module_is_gone():
    import importlib.util
    assert importlib.util.find_spec("musicautomate.gui.widgets.autocue_strip") is None
    assert "musicautomate.gui.widgets.autocue_strip" not in sys.modules


def test_attach_only_stores_the_service(page):
    assert page._autocue is None
    service = FakeService()            # ohne changed-Signal: attach darf nichts verbinden
    page.attach_autocue(service)
    page.attach_autocue(service)
    page.attach_autocue(None)          # None aendert nichts
    assert page._autocue is service
    assert service.calls == []


def test_refresh_asks_auto_cue_for_nothing(attached):
    """Der Status beim Zeigen einer Seite ("seite") kommt seit dem Modul aus
    AutoCuePage.refresh — die Export-Seite fragt nicht mehr."""
    page, service = attached
    page.refresh()
    assert service.calls == []


def test_page_without_service_behaves_as_before(page):
    page._planned_actions = [dict(ACTION)]
    assert page._autocue_writing() is False
    page.refresh()
    page._on_error("kaputt")             # kein Dienst: kein Status-Wunsch, kein Fehler
    assert page._status.text() == "Fehler: kaputt"


def test_a_deleted_service_does_not_block_exports(attached):
    page, service = attached

    def gone():
        raise RuntimeError("Internal C++ object already deleted")

    service.is_writing = gone
    assert page._autocue_writing() is False


# ---------------------------------------------------------------------------
# Schreibsperre
# ---------------------------------------------------------------------------

def test_execute_is_refused_while_auto_cue_writes(attached):
    page, service = attached
    page._planned_actions = [dict(ACTION)]
    service.writing = True
    page._execute()
    assert page._status.text() == BLOCKED
    assert page._busy is False
    assert getattr(page, "_criteria_worker", None) is None


def test_confirm_and_export_refuses_when_auto_cue_started_meanwhile(attached, monkeypatch):
    page, service = attached
    started = []
    monkeypatch.setattr(export_page, "QMessageBox", _Box)
    monkeypatch.setattr(page, "_start_export", lambda *a, **k: started.append(a))   # auf der INSTANZ
    service.writing = True
    assert page._confirm_and_export([dict(ACTION)], copy_to_dump=False) is False
    assert started == []
    assert page._status.text() == BLOCKED
    service.writing = False
    assert page._confirm_and_export([dict(ACTION)], copy_to_dump=False) is True
    assert len(started) == 1


# ---------------------------------------------------------------------------
# Nach dem Export
# ---------------------------------------------------------------------------

def test_finalize_export_passes_the_exported_tracks_to_note_export(attached):
    page, service = attached
    exported = [{"dst": "C:/lib/Techno/A - One.mp3", "overwritten": False},
                {"dst": "C:/lib/Techno/B - Two.mp3", "overwritten": True}]
    page._export_result = {"copied": 1, "overwritten": 1, "exported": exported}
    page._finalize_export()
    assert service.calls == [("note_export", exported)]
    page._export_result = {"copied": 0}
    page._finalize_export()
    assert service.calls[-1] == ("note_export", [])


def test_a_failed_export_still_asks_for_a_status(attached):
    """Der Exporter traegt jede kopierte Datei sofort in die Exportliste ein —
    scheitert er danach, zeigt ein Status die schon kopierten Tracks
    (Review 11/2026)."""
    page, service = attached
    page._on_error("Kopieren fehlgeschlagen")
    assert service.calls[-1] == ("request_status", "export")


def test_the_service_outlives_the_page(app):
    """Kein Signal verbunden: nach dem Abbau der Seite (Sprachwechsel) haengt
    am Dienst nichts von ihr."""
    service = FakeService()
    page = ExportPage()
    page._start_discovery = lambda: None
    page.attach_autocue(service)
    _dispose(page)
    del page
    gc.collect()
    service.writing = True
    assert service.is_writing() is True and service.calls == []


# ---------------------------------------------------------------------------
# Log-Panel
# ---------------------------------------------------------------------------

def test_log_panel_has_the_auto_cue_module(app):
    from musicautomate.gui.widgets.log_panel import LogPanel, MODULE_COLORS
    assert MODULE_COLORS["Auto-Cue"] == "#ffd166"
    panel = LogPanel()
    try:
        items = [panel._filter_combo.itemText(i) for i in range(panel._filter_combo.count())]
        assert "Auto-Cue" in items
        assert items.index("Auto-Cue") == items.index("Export") + 1
        panel.append_log("12:00:00", "Auto-Cue", "2 Tracks haben Cues bekommen.")
        panel.append_log("12:00:01", "Export", "Kopiert: A - One.mp3 -> Techno/")
        panel._filter_combo.setCurrentText("Auto-Cue")
        text = panel._text.toPlainText()
        assert "[Auto-Cue] 2 Tracks haben Cues bekommen." in text
        assert "Kopiert" not in text
    finally:
        _dispose(panel)
