"""Modul Auto-Cue (gui/pages/autocue_page.py, 11/2026).

Die Seite bekommt einen Fake-Dienst (QObject mit den Signalen und Methoden
des AutoCueService: changed, rows_changed,
track_progress; retry, write_now(paths), undo_run, cancel_job, ...). Es
laeuft kein Worker und kein autocue; die Zeilen baut das echte
core.autocue_rows.build_rows aus Export- und status-Daten. Menue und
Rueckfrage werden auf der INSTANZ ersetzt bzw. ueber das Modul-Attribut
autocue_page.QMessageBox — nie per MagicMock auf einer Qt-Klasse.
Vorhoeren: _open_file wird auf der Instanz ersetzt (keine Datei, kein Player).

Zeiten in den Testdaten sind naiv (lokale Zeit), damit die erwarteten Texte
nicht von der Zeitzone des Rechners abhaengen.

Englisch: der Test prueft, dass JEDER Text der Seite zur Zeichenzeit durch
t() laeuft. Ob jeder deutsche String eine echte englische Zuordnung in
i18n._EN hat, prueft die Paritaets-Suche in tests/test_autocue_view.py
(AUTOCUE_MODULES). Solange eine Zuordnung dort noch fehlt, nimmt dieser
Test den Vorschlag aus PROPOSED_EN (nur per setdefault: eine echte
Zuordnung gewinnt immer).

Lauf: PYTHONDONTWRITEBYTECODE=1 python -m pytest tests/test_autocue_page.py -q -p no:cacheprovider
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import gc
import re
from datetime import datetime

import pytest
from PySide6.QtCore import (
    QCoreApplication, QEvent, QItemSelection, QItemSelectionModel, QObject, Qt, Signal,
)
from PySide6.QtWidgets import QApplication, QWidget

from musicautomate.core import autocue_bridge as bridge
from musicautomate.core import autocue_rows as rows_mod
from musicautomate.core import autocue_view as view
from musicautomate.core import i18n
from musicautomate.core.autocue_view import Snapshot
from musicautomate.gui.pages import autocue_page
from musicautomate.gui.pages.autocue_page import AutoCuePage
from musicautomate.gui.widgets.auto_row_table import SORT_KEY_ROLE
from musicautomate.gui.widgets.beatport_widgets import BADGE_LABEL_ROLE, BADGE_VARIANT_ROLE

LIB = "L:/Library"
RUN_NEW = "20261121-111714"
RUN_OLD = "20261115-090000"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _german():
    old = i18n._current_language
    i18n._current_language = "de"
    yield
    i18n._current_language = old


# ---------------------------------------------------------------------------
# Fake-Dienst und Testdaten
# ---------------------------------------------------------------------------

class FakeService(QObject):
    """Die Schnittstelle des AutoCueService, die das Modul nutzt."""

    changed = Signal(object)
    rows_changed = Signal(object)
    track_progress = Signal(str, str)
    log = Signal(str, str)

    def __init__(self, snap=None, rows=()):
        super().__init__()
        self.snap = snap if snap is not None else Snapshot()
        self._rows = tuple(rows)
        self.calls = []

    def push(self, snap):
        self.snap = snap
        self.changed.emit(snap)

    def push_rows(self, rows):
        self._rows = tuple(rows)
        self.rows_changed.emit(self._rows)

    def snapshot(self):
        return self.snap

    def rows(self):
        return self._rows

    def is_writing(self):
        return self.snap.busy

    def is_busy(self):
        return self.snap.busy

    def request_status(self, reason=""):
        self.calls.append(("request_status", reason))

    def note_export(self, exported):
        self.calls.append(("note_export", exported))

    def write_now(self, paths=None):
        self.calls.append(("write_now", paths))

    def undo_run(self, run_id):
        self.calls.append(("undo_run", run_id))

    def undo_last(self):
        self.calls.append("undo_last")

    def cancel_job(self):
        self.calls.append("cancel_job")

    def start_learning(self):
        self.calls.append("start_learning")

    def retry(self):
        self.calls.append("retry")


def lib(*parts):
    return "/".join((LIB,) + parts)


PATH_A = lib("Hardstyle", "Artist A - Ready One.mp3")
PATH_B = lib("Hardcore", "Artist B - Ready Two.mp3")
PATH_C = lib("Hardstyle", "Artist C - Waiting.mp3")
PATH_D = lib("Uptempo", "Artist D - Hand Cues.mp3")
PATH_E = lib("Hardstyle", "Artist E - Tool Cues.mp3")
PATH_F = lib("Hardstyle", "Artist F - Wave.wav")
PATH_G = lib("Rawstyle", "Artist G - Ledger Only.mp3")

EXPORTS = [
    {"path": PATH_A, "exported_at": "2026-11-21T03:04:00", "genre": "Hardstyle", "ext": ".mp3"},
    {"path": PATH_B, "exported_at": "2026-11-21T02:00:00", "genre": "Hardcore", "ext": ".mp3"},
    {"path": PATH_C, "exported_at": "2026-11-20T22:00:00", "genre": "Hardstyle", "ext": ".mp3"},
    {"path": PATH_D, "exported_at": "2026-11-18T10:00:00", "genre": "Uptempo", "ext": ".mp3"},
    {"path": PATH_E, "exported_at": "2026-11-19T10:00:00", "genre": "Hardstyle", "ext": ".mp3",
     "overwritten": True},
    {"path": PATH_F, "exported_at": "2026-11-17T10:00:00", "genre": "Hardstyle", "ext": ".wav"},
]


def tool(status, run=RUN_NEW, written_at="2026-11-21T11:18:00", cues=5):
    return {"status": status, "run": run, "written_at": written_at, "origin": "cli",
            "model_version": "werk-20261116", "cues_written": cues}


FILES = [
    {"path": PATH_A, "state": "bereit", "grid": True, "cues": 0, "provenance": None,
     "message": "bereit für Cues", "source": "liste"},
    {"path": PATH_B, "state": "bereit", "grid": True, "cues": 0, "provenance": None,
     "message": "bereit für Cues", "source": "liste"},
    {"path": PATH_C, "state": "wartet_auf_serato", "grid": False, "cues": 0, "provenance": None,
     "message": "Serato hat den Track noch nicht analysiert", "source": "liste"},
    {"path": PATH_D, "state": "hat_cues", "grid": True, "cues": 6, "provenance": "hand",
     "message": "hat schon Cues", "source": "liste"},
    {"path": PATH_E, "state": "schon_bearbeitet", "grid": True, "cues": 5, "provenance": "tool",
     "message": "Auto-Cue hat schon Cues gesetzt", "tool": tool("unveraendert"), "source": "liste"},
    {"path": PATH_G, "state": "schon_bearbeitet", "grid": True, "cues": 4, "provenance": "tool",
     "message": "von dir korrigiert", "tool": tool("korrigiert", cues=1), "source": "ledger"},
]

RUNS = (
    {"run": RUN_NEW, "finished_at": "2026-11-21T11:18:00", "origin": "cli", "written": 8, "undoable": 8},
    {"run": RUN_OLD, "finished_at": "2026-11-15T09:00:00", "origin": "musicautomate",
     "written": 3, "undoable": 0},
)


def build_rows(files=FILES, exports=EXPORTS):
    return rows_mod.build_rows(exports, files, LIB)


def now_iso():
    return datetime.now().isoformat(timespec="seconds")


def snap(**fields):
    base = dict(enabled=True, available=True, reason="ok", checked_at=now_iso(), serato_running=False,
                ready=2, waiting=1, model_version="werk-20261116",
                model_created="2026-11-16T09:00:00", runs=RUNS)
    base.update(fields)
    return Snapshot(**base)


def _dispose(widget):
    stop = getattr(widget, "stop_workers", None)
    if callable(stop):
        stop()
    QCoreApplication.processEvents()
    widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.fixture
def page(app):
    p = AutoCuePage()
    yield p
    _dispose(p)


@pytest.fixture
def attached(page):
    service = FakeService(snap(), build_rows())
    page.attach_autocue(service)
    return page, service


def names(page):
    table = page._table
    return [table.item(r, page.COL_TRACK).text() for r in range(table.rowCount())]


def visible_names(page):
    table = page._table
    return [table.item(r, page.COL_TRACK).text() for r in range(table.rowCount())
            if not table.isRowHidden(r)]


def view_row(page, path):
    return page._table.row_for_key(rows_mod.row_key(path))


def badge(page, path, col):
    item = page._table.item(view_row(page, path), col)
    return item.data(BADGE_LABEL_ROLE), item.data(BADGE_VARIANT_ROLE)


def select(page, *paths):
    """Genau diese Zeilen auswaehlen (wie Strg+Klick)."""
    table = page._table
    model = table.model()
    selection = QItemSelection()
    for path in paths:
        r = view_row(page, path)
        selection.select(model.index(r, 0), model.index(r, table.columnCount() - 1))
    table.selectionModel().select(
        selection, QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows)


def chip(page, key):
    label = page._chips[key]
    return label.text(), label.property("chipVariant"), label.toolTip(), not label.isHidden()


# ---------------------------------------------------------------------------
# Ohne Dienst
# ---------------------------------------------------------------------------

def test_standalone_page_shows_the_starting_text_and_locks_every_button(page):
    assert page.MODULE_NAME == "Auto-Cue"
    assert page.WATCHES_MUSIC_DIR is False
    assert page.PREVIEW_DURING_RUN is False
    assert not page._empty.isHidden()
    assert page._empty.text() == "Auto-Cue startet …"
    assert page._content.isHidden()
    for name in ("execBtn", "stopBtn", "checkBtn", "undoBtn"):
        assert not getattr(page, f"_btn_{name}").isEnabled(), name
    assert page._btn_learnBtn.isHidden()
    assert all(label.isHidden() for label in page._chips.values())
    assert page._status.text() == ""
    assert page._hero.title.text() == "Auto-Cue"
    assert page._hero.subtitle.text() == (
        "Setzt Serato-Hot-Cues in deine Tracks – erst nach Seratos Analyse und nur, wenn Serato geschlossen ist.")
    # Klicks ohne Dienst tun nichts (kein Absturz).
    for name in ("execBtn", "stopBtn", "checkBtn"):
        getattr(page, f"_btn_{name}").click()
    page._open_run_menu()
    page._learn()


def test_constructing_and_rendering_the_page_shows_no_window(app):
    class Spy(QObject):
        def __init__(self):
            super().__init__()
            self.shown = []

        def eventFilter(self, obj, event):
            if event.type() == QEvent.Type.Show and isinstance(obj, QWidget) and obj.isWindow():
                self.shown.append(type(obj).__name__)
            return False

    spy = Spy()
    app.installEventFilter(spy)
    try:
        p = AutoCuePage()
        service = FakeService(snap(learning={"state": "bereit", "due": True, "trusted_new": 3}, auto_learn=False),
                              build_rows())
        p.attach_autocue(service)
        service.push(snap(writing=(1, 3)))
        service.push(snap(enabled=False, reason="deaktiviert"))
        QCoreApplication.processEvents()
    finally:
        app.removeEventFilter(spy)
    assert spy.shown == []
    _dispose(p)


# ---------------------------------------------------------------------------
# Hero: Chips, Statuszeile, Knoepfe
# ---------------------------------------------------------------------------

def test_attach_shows_chips_status_and_buttons(attached):
    page, service = attached
    assert not page._content.isHidden() and page._empty.isHidden()
    checked = view.local_time(service.snap.checked_at)
    assert chip(page, view.CHIP_SERATO) == ("SERATO GESCHLOSSEN", "ok", "", True)
    assert chip(page, view.CHIP_MODEL) == ("MODELL WERK-20261116", "neutral", "erstellt 16.11.2026", True)
    assert chip(page, view.CHIP_LEARNING) == ("LERNEN: NOCH NICHT VERFÜGBAR", "neutral", "", True)
    assert chip(page, view.CHIP_CHECKED) == (f"GEPRÜFT {view.format_time(checked)}", "neutral", "", True)

    assert page._status.text() == "Auto-Cue: 2 Tracks bereit für Cues."
    assert page._status.styleSheet() == ""

    write = page._btn_execBtn
    assert (write.text(), write.isEnabled()) == ("Cues setzen (2)", True)
    assert write.toolTip() == "Setzt Cues in alle bereiten Tracks (Serato-Analyse da, noch keine Cues)."
    check = page._btn_checkBtn
    assert (check.text(), check.isEnabled()) == ("Prüfen", True)
    assert check.toolTip() == "Prüft jetzt, welche Tracks Cues bekommen können."
    undo = page._btn_undoBtn
    assert (undo.text(), undo.isEnabled()) == ("Zurücknehmen ▾", True)
    assert undo.toolTip() == ("Nimmt die Auto-Cues eines Laufs zurück. Tracks, die du in Serato geändert "
                              "hast, bleiben so. Zurückgenommene Tracks bekommen keine Auto-Cues mehr.")
    stop = page._btn_stopBtn
    assert (stop.text(), stop.isEnabled()) == ("Stop", False)
    assert stop.toolTip() == "Hält Auto-Cue nach dem aktuellen Track an."
    assert page._btn_learnBtn.isHidden()


def test_chip_states_follow_the_snapshot(attached):
    page, service = attached
    service.push(snap(serato_running=True, model_available=False,
                      learning={"state": "laeuft"}, checking=True))
    assert chip(page, view.CHIP_SERATO) == (
        "SERATO LÄUFT", "warn", "Cues werden erst gesetzt, wenn Serato geschlossen ist.", True)
    assert chip(page, view.CHIP_MODEL)[:2] == ("KEIN MODELL", "bad")
    assert chip(page, view.CHIP_LEARNING)[:2] == ("LERNT GERADE", "ok")
    assert chip(page, view.CHIP_CHECKED)[:2] == ("PRÜFT …", "neutral")
    service.push(snap(serato_running=None, checked_at="2026-11-02T03:12:00",
                      learning={"state": "bereit", "trusted_new": 40, "threshold": 100}))
    assert chip(page, view.CHIP_SERATO)[:2] == ("SERATO: UNBEKANNT", "bad")
    assert chip(page, view.CHIP_LEARNING)[:2] == ("LERNEN: 40 VON 100", "neutral")
    assert chip(page, view.CHIP_CHECKED)[:2] == ("GEPRÜFT 02.11.2026 03:12", "neutral")


def test_serato_running_locks_write_and_colours_the_status(attached):
    page, service = attached
    service.push(snap(serato_running=True))
    write = page._btn_execBtn
    assert not write.isEnabled()
    assert write.toolTip() == "Erst Serato schließen"
    assert not page._btn_undoBtn.isEnabled()
    assert page._btn_undoBtn.toolTip() == "Erst Serato schließen"
    assert page._status.text() == "Serato läuft – zum Setzen der Cues erst Serato schließen."
    assert page._status.styleSheet() == "color: #e8c547;"
    service.push(snap(error="kaputt", reason="fehler"))
    assert page._status.text() == "Auto-Cue: Fehler – Details im Log."
    assert page._status.styleSheet() == "color: #ff5c5c;"
    assert not page._btn_execBtn.isEnabled()


def test_nothing_ready_and_nothing_to_undo(attached):
    page, service = attached
    service.push(snap(ready=0, runs=(dict(RUNS[1]),)))
    write = page._btn_execBtn
    assert (write.text(), write.isEnabled()) == ("Cues setzen", False)
    assert write.toolTip() == "Keine Tracks bereit – erst in Serato importieren und analysieren lassen."
    undo = page._btn_undoBtn
    assert (undo.isEnabled(), undo.toolTip()) == (False, "Nichts zurückzunehmen.")


def test_learn_button_only_when_due_and_auto_learn_is_off(attached):
    page, service = attached
    learning = {"state": "bereit", "due": True, "trusted_new": 120, "threshold": 100}
    service.push(snap(learning=learning, auto_learn=True))
    assert page._btn_learnBtn.isHidden()
    service.push(snap(learning=learning, auto_learn=False))
    learn = page._btn_learnBtn
    assert not learn.isHidden() and learn.isEnabled()
    assert learn.text() == "Jetzt lernen"
    learn.click()
    assert service.calls == ["start_learning"]
    service.push(snap(learning=learning, auto_learn=False, serato_running=True))
    assert not learn.isHidden() and not learn.isEnabled()
    assert learn.toolTip() == "Erst Serato schließen"


def test_check_calls_retry_and_refresh_asks_for_a_status(attached):
    page, service = attached
    page._btn_checkBtn.click()
    page.refresh()
    assert service.calls == ["retry", ("request_status", "seite")]
    service.push(snap(checking=True))
    assert not page._btn_checkBtn.isEnabled()


def test_attach_twice_connects_once(page, monkeypatch):
    service = FakeService(snap(), build_rows())
    page.attach_autocue(service)
    page.attach_autocue(service)
    seen = []
    original = view.page_view
    monkeypatch.setattr(view, "page_view", lambda *a, **k: (seen.append(1), original(*a, **k))[1])
    service.push(snap(ready=1))
    assert len(seen) == 1


def test_attaching_another_service_drops_the_old_one(page):
    old = FakeService(snap(), build_rows())
    new = FakeService(snap(ready=0, waiting=0), build_rows(files=FILES[:1], exports=EXPORTS[:1]))
    page.attach_autocue(old)
    page.attach_autocue(new)
    assert names(page) == ["Artist A - Ready One"]
    old.push(snap(writing=(1, 5)))
    old.push_rows(build_rows())
    old.track_progress.emit(PATH_A, "geschrieben")
    assert page._run_state == "idle"
    assert names(page) == ["Artist A - Ready One"]
    assert badge(page, PATH_A, page.COL_STATE) == ("bereit", "neu")
    page._btn_checkBtn.click()
    assert (old.calls, new.calls) == ([], ["retry"])


def test_busy_follows_the_service_and_survives_a_deleted_one(page):
    class Gone(FakeService):
        def is_writing(self):
            raise RuntimeError("Internal C++ object already deleted.")

    assert page._is_busy() is False
    service = FakeService(snap(writing=(0, 1)), build_rows())
    page.attach_autocue(service)
    assert page._is_busy() is True
    page.attach_autocue(Gone(snap()))
    assert page._is_busy() is False
    assert page._loading_target() is page._table


def test_chips_sit_directly_on_the_hero(app):
    """Die Chips sind Kinder des Heros ohne Zwischen-Widget: ein QWidget
    dazwischen malte den Fenster-Hintergrund des QSS als dunklen Kasten auf
    den Hero-Verlauf (gesehen 29.11.2026). Pixel (ganze Seite, deckender
    Grund): die Luecke zwischen zwei Chips hat die Farbe des Heros direkt
    ueber der Chip-Reihe (gemessen: 0 Abweichung; mit dem Kasten 39)."""
    from musicautomate.gui.styles import build_theme, load_bundled_fonts, ui_font
    load_bundled_fonts()
    old_font = app.font()
    app.setFont(ui_font(10))
    page = AutoCuePage()
    try:
        page.setStyleSheet(build_theme())
        page.resize(1300, 640)
        page.attach_autocue(FakeService(snap(), build_rows()))
        page.show()
        QCoreApplication.processEvents()
        serato, model = page._chips[view.CHIP_SERATO], page._chips[view.CHIP_MODEL]
        assert all(label.parentWidget() is page._hero for label in page._chips.values())
        offset = page._hero.mapTo(page, page._hero.rect().topLeft())
        chip_s, chip_m = serato.geometry().translated(offset), model.geometry().translated(offset)
        assert chip_m.left() - chip_s.right() > 10                      # es gibt eine Luecke
        gap_x = (chip_s.right() + chip_m.left()) // 2
        image = page.grab().toImage()
        ratio = image.devicePixelRatio()
        gap = image.pixelColor(int(gap_x * ratio), int(chip_s.center().y() * ratio))
        above = image.pixelColor(int(gap_x * ratio), int((chip_s.top() - 3) * ratio))
        diff = max(abs(gap.red() - above.red()), abs(gap.green() - above.green()),
                   abs(gap.blue() - above.blue()), abs(gap.alpha() - above.alpha()))
        assert diff <= 6, (gap.name(), above.name())
    finally:
        page.hide()
        app.setFont(old_font)
        _dispose(page)


# ---------------------------------------------------------------------------
# Tabelle
# ---------------------------------------------------------------------------

def test_rows_fill_ten_columns_in_natural_order(attached):
    # Seit 30.11.2026 zehn Spalten: "Waveform" steht gleich hinter "Track"
    # (tests/test_autocue_waveform_column.py).
    page, _service = attached
    table = page._table
    assert table.columnCount() == 10
    assert [table.horizontalHeaderItem(c).text() for c in range(10)] == [
        "Track", "Waveform", "Genre", "Exportiert", "Zustand", "Cues von", "Auto-Cue-Status", "Cues",
        "Auto-Cue-Lauf", "Hinweis"]
    assert table._widths_key == "autocue"
    assert table.editTriggers() == table.EditTrigger.NoEditTriggers
    assert table.selectionMode() == table.SelectionMode.ExtendedSelection
    # Seit 01.12.2026 wie der Verlauf der Export-Seite: der juengste Export
    # zuerst, der Zustand spielt keine Rolle. Der Ledger-Track G hat keinen
    # Export und zaehlt mit dem Zeitpunkt, zu dem Auto-Cue schrieb (21.11.
    # 11:18, juenger als jeder Export hier).
    assert names(page) == [
        "Artist G - Ledger Only", "Artist A - Ready One", "Artist B - Ready Two", "Artist C - Waiting",
        "Artist E - Tool Cues", "Artist D - Hand Cues", "Artist F - Wave.wav"]
    assert [r.name for r in build_rows()] == names(page)

    assert badge(page, PATH_A, page.COL_STATE) == ("bereit", "neu")
    assert badge(page, PATH_C, page.COL_STATE) == ("wartet auf Serato", "warn")
    assert badge(page, PATH_D, page.COL_STATE) == ("hat Cues", "ok")
    assert badge(page, PATH_F, page.COL_STATE) == ("kein MP3", "neutral")
    assert badge(page, PATH_D, page.COL_PROVENANCE) == ("du", "orange")
    assert badge(page, PATH_E, page.COL_PROVENANCE) == ("Auto-Cue", "ok")
    # Ohne Cues ein schlichtes "—", keine Badge (sah aus wie ein Knopf).
    assert badge(page, PATH_A, page.COL_PROVENANCE) == (None, None)
    assert table.item(view_row(page, PATH_A), page.COL_PROVENANCE).text() == "—"
    assert isinstance(table.itemDelegateForColumn(page.COL_PROVENANCE), autocue_page._ProvenanceDelegate)
    assert badge(page, PATH_E, page.COL_TOOL) == ("unverändert", "ok")
    assert badge(page, PATH_G, page.COL_TOOL) == ("von dir korrigiert", "orange")
    assert badge(page, PATH_A, page.COL_TOOL) == (None, None)  # kein Auto-Cue-Status: leer

    def cell(path, col):
        return table.item(view_row(page, path), col)

    assert cell(PATH_A, page.COL_TRACK).toolTip() == PATH_A
    assert cell(PATH_A, page.COL_GENRE).text() == "Hardstyle"
    assert cell(PATH_G, page.COL_GENRE).text() == "Rawstyle"       # Ordner unter der Library
    assert cell(PATH_A, page.COL_EXPORTED).text() == "21.11.2026 03:04"
    assert cell(PATH_G, page.COL_EXPORTED).text() == "—"           # nur im Ledger
    assert cell(PATH_E, page.COL_EXPORTED).toolTip() == "Überschrieben"
    assert cell(PATH_D, page.COL_CUES).text() == "6"
    # Zahl mittig, nicht mehr rechtsbuendig (Stand 01.12.2026: Status-Spalten zentriert).
    assert cell(PATH_D, page.COL_CUES).textAlignment() & Qt.AlignmentFlag.AlignHCenter
    assert cell(PATH_E, page.COL_RUN).text() == "21.11.2026 11:18"
    assert cell(PATH_E, page.COL_RUN).toolTip() == "Lauf 20261121-111714 · Modell werk-20261116 · 5 Cues geschrieben"
    assert cell(PATH_G, page.COL_RUN).toolTip().endswith("· 1 Cue geschrieben")
    assert cell(PATH_A, page.COL_RUN).text() == "—"
    assert cell(PATH_F, page.COL_MESSAGE).text() == "keine MP3 – Auto-Cue setzt Cues nur in MP3s"
    # Der Hinweis kommt aus den Feldern (rows_mod.note_text), nicht aus
    # autocues Text ("Serato hat den Track noch nicht analysiert").
    assert cell(PATH_C, page.COL_MESSAGE).text() == "noch kein Beatgrid – in Serato analysieren lassen"
    assert cell(PATH_C, page.COL_MESSAGE).toolTip() == "noch kein Beatgrid – in Serato analysieren lassen"
    # Hinweise, die nur den Zustand wiederholen, bleiben weg.
    assert cell(PATH_A, page.COL_MESSAGE).text() == ""            # "bereit für Cues"
    assert cell(PATH_D, page.COL_MESSAGE).text() == ""            # "hat schon Cues"
    assert cell(PATH_E, page.COL_MESSAGE).text() == "bekommt keine neuen Auto-Cues"


def test_header_click_sorts_by_the_sort_keys(attached):
    page, _service = attached
    table = page._table
    table._on_sort_section_clicked(page.COL_CUES)
    cues = [table.item(r, page.COL_CUES).data(SORT_KEY_ROLE) for r in range(table.rowCount())]
    assert cues == sorted(cues)
    table._on_sort_section_clicked(page.COL_EXPORTED)
    assert names(page)[0] == "Artist G - Ledger Only"  # ohne Export (0.0) zuerst
    assert names(page)[-1] == "Artist A - Ready One"


def test_third_header_click_restores_natural_order_and_keeps_filter(attached):
    """Stand 01.12.2026: der dritte Klick hebt die Sortierung auf und stellt
    die Standardsortierung wieder her — auf der Auto-Cue-Seite ist das
    die natuerliche Reihenfolge (was zu tun ist zuerst), ohne Pfeil; der
    Auswahl-Filter ("Anzeigen") gilt weiter fuer dieselben Tracks, auch wenn
    zwischendurch neue Zeilen vom Dienst kamen."""
    page, service = attached
    table = page._table
    header = table.horizontalHeader()
    start = names(page)
    page._filter.setCurrentIndex(page._filter.findData("auto"))
    shown = visible_names(page)
    for _ in range(2):
        header.sectionClicked.emit(page.COL_TRACK)
    assert names(page) == sorted(start, reverse=True)
    service.push_rows(build_rows())   # gleicher Stand: nichts neu gebaut
    changed = [dict(item) for item in FILES]
    changed[1] = dict(changed[1], state="hat_cues", provenance="hand", cues=3)
    service.push_rows(build_rows(files=changed))
    natural = [row.name for row in page._rows]
    header.sectionClicked.emit(page.COL_TRACK)
    assert names(page) == natural
    assert header.sortIndicatorSection() == -1 or not header.isSortIndicatorShown()
    assert visible_names(page) == [n for n in natural if n in shown]


def test_filter_combo_counts_hides_rows_and_summary(attached):
    page, _service = attached
    combo = page._filter
    assert combo.objectName() == "autocueFilter"
    assert [combo.itemText(i) for i in range(combo.count())] == [
        "Alle (7)", "Bereit für Cues (2)", "Wartet auf Serato (1)", "Mit Auto-Cues (2)",
        "Von dir geändert (1)", "Von dir gecuet (1)", "Schon bearbeitet (2)", "Probleme (1)"]
    assert page._summary.text() == "7 Tracks · 6 exportiert · 1 aus Auto-Cue-Läufen"
    assert page._filter_label.text() == "Anzeigen:"

    select(page, PATH_D)
    combo.setCurrentIndex(combo.findData("bereit"))
    assert visible_names(page) == ["Artist A - Ready One", "Artist B - Ready Two"]
    assert page._table.selectedItems() == []          # Auswahl weg beim Filterwechsel
    combo.setCurrentIndex(combo.findData("probleme"))
    assert visible_names(page) == ["Artist F - Wave.wav"]
    combo.setCurrentIndex(combo.findData("auto"))
    assert visible_names(page) == ["Artist G - Ledger Only", "Artist E - Tool Cues"]
    # Sortieren per Kopfklick: der Filter gilt weiter fuer dieselben Tracks.
    page._table.horizontalHeader().sectionClicked.emit(page.COL_TRACK)
    page._table._on_sort_section_clicked(page.COL_TRACK)
    assert sorted(visible_names(page)) == ["Artist E - Tool Cues", "Artist G - Ledger Only"]
    combo.setCurrentIndex(combo.findData(rows_mod.FILTER_ALL))
    assert len(visible_names(page)) == 7


def test_new_rows_keep_filter_selection_and_update_counts(attached):
    page, service = attached
    select(page, PATH_B)
    changed = [dict(item) for item in FILES]
    changed[0] = dict(changed[0], state="hat_cues", provenance="tool", cues=5,
                      tool=tool("unveraendert"), message="Cues gesetzt")
    service.push_rows(build_rows(files=changed))
    assert page._table.selectionModel().selectedRows()[0].row() == view_row(page, PATH_B)
    assert page._filter.itemText(1) == "Bereit für Cues (1)"
    assert badge(page, PATH_A, page.COL_STATE) == ("hat Cues", "ok")
    # Derselbe Stand noch einmal: nichts wird neu gebaut.
    item = page._table.item(0, 0)
    service.push_rows(build_rows(files=changed))
    assert page._table.item(0, 0) is item


def test_loading_overlay_until_the_first_status_or_rows(page):
    service = FakeService(snap(checked_at=None))
    page.attach_autocue(service)
    assert page._is_loading()
    assert page._loading_overlay.text() == "Auto-Cue prüft …"
    service.push_rows(build_rows())
    assert not page._is_loading()


def test_loading_overlay_stops_with_a_status_without_rows(page):
    service = FakeService(snap(checked_at=None))
    page.attach_autocue(service)
    assert page._is_loading()
    service.push(snap(ready=0, waiting=0))
    assert not page._is_loading()


# ---------------------------------------------------------------------------
# Cues setzen: alle bzw. die Auswahl
# ---------------------------------------------------------------------------

def test_selected_ready_rows_change_the_label_and_are_written(attached):
    page, service = attached
    select(page, PATH_B, PATH_A, PATH_C)
    write = page._btn_execBtn
    assert write.text() == "Auswahl: Cues setzen (2)"
    assert write.toolTip() == "Setzt Cues nur in die ausgewählten bereiten Tracks."
    write.click()
    assert service.calls == [("write_now", [PATH_A, PATH_B])]


def test_without_ready_rows_in_the_selection_everything_ready_is_written(attached):
    page, service = attached
    select(page, PATH_C)
    assert page._btn_execBtn.text() == "Cues setzen (2)"
    page._btn_execBtn.click()
    page._table.clearSelection()
    page._btn_execBtn.click()
    assert service.calls == [("write_now", None), ("write_now", None)]


def test_rows_hidden_by_the_filter_do_not_count_as_selected(attached):
    """Strg+A waehlt in Qt auch die ausgeblendeten Zeilen — die bereiten
    Tracks dahinter waren dann "Auswahl", ohne dass man sie sah."""
    page, service = attached
    page._filter.setCurrentIndex(page._filter.findData("wartet"))
    page._table.selectAll()
    hidden = [i.row() for i in page._table.selectionModel().selectedRows() if page._table.isRowHidden(i.row())]
    assert hidden                                       # Qt hat sie wirklich mit ausgewaehlt
    assert page._btn_execBtn.text() == "Cues setzen (2)"   # nicht "Auswahl: ..."
    page._btn_execBtn.click()
    assert service.calls == [("write_now", None)]
    # Sichtbar bleibt nur der wartende Track (frueher ueber _preview_queue
    # geprueft, das es ohne Abspielen nicht mehr gibt).
    table = page._table
    visible = [page._row_at(r).path for r in range(table.rowCount()) if not table.isRowHidden(r)]
    assert visible == [PATH_C]


# ---------------------------------------------------------------------------
# Lauf: Fortschritt, Stop, live Zustand
# ---------------------------------------------------------------------------

def test_run_state_follows_the_snapshot(attached):
    page, service = attached
    states = []
    page.run_changed.connect(lambda module, status, cur, total, state: states.append((module, cur, total, state)))
    service.push(snap(writing=(0, 3)))
    QCoreApplication.processEvents()
    assert page._run_state == "running"
    assert page._hero.stat.text() == "0 / 3"
    assert not page._hero.progress.isHidden()
    assert states[-1] == ("Auto-Cue", 0, 3, "running")
    assert page._btn_stopBtn.isEnabled()
    assert not page._btn_execBtn.isEnabled()
    assert page._btn_execBtn.toolTip() == "Auto-Cue arbeitet gerade …"
    service.push(snap(writing=(2, 3)))
    QCoreApplication.processEvents()
    assert page._hero.stat.text() == "2 / 3"
    assert page._status.text() == "Auto-Cue setzt Cues … 2/3"
    service.push(snap(writing=None))
    QCoreApplication.processEvents()
    assert page._run_state == "done"
    assert states[-1] == ("Auto-Cue", 2, 3, "done")
    assert not page._btn_stopBtn.isEnabled()


def test_stop_cancels_the_job_and_the_run_ends_stopped(attached):
    page, service = attached
    service.push(snap(undoing=(1, 4)))
    stop = page._btn_stopBtn
    assert stop.isEnabled()
    stop.click()
    assert service.calls == ["cancel_job"]
    assert page._status.text() == "Wird gestoppt..."
    assert not stop.isEnabled()
    service.push(snap(undoing=(2, 4)))
    assert page._status.text() == "Wird gestoppt..."   # der Hinweis bleibt bis zum Ende
    service.push(snap())
    QCoreApplication.processEvents()
    assert page._run_state == "stopped"
    assert page._status.text() == "Auto-Cue: 2 Tracks bereit für Cues."


def test_stop_does_nothing_without_a_run(attached):
    page, service = attached
    page._stop()
    assert service.calls == []


def test_track_progress_shows_the_result_in_the_state_column(attached):
    page, service = attached
    service.push(snap(writing=(0, 2)))
    service.track_progress.emit(PATH_A.replace("/", "\\"), "geschrieben")
    service.track_progress.emit(PATH_B, "kein_vorschlag")
    service.track_progress.emit(lib("Elsewhere", "unknown.mp3"), "geschrieben")  # keine Zeile: still
    assert badge(page, PATH_A, page.COL_STATE) == ("Cues gesetzt", "ok")
    assert badge(page, PATH_B, page.COL_STATE) == ("kein Vorschlag", "neutral")
    # Neue Zeilen waehrend des Laufs behalten das Live-Ergebnis.
    service.push_rows(build_rows(files=[dict(f, message="x") for f in FILES]))
    assert badge(page, PATH_A, page.COL_STATE) == ("Cues gesetzt", "ok")
    # Sortierschluessel bleibt der Zustand (bereit), nicht das Live-Ergebnis.
    item = page._table.item(view_row(page, PATH_A), page.COL_STATE)
    assert item.data(SORT_KEY_ROLE) == rows_mod.state_rank("bereit")


def test_live_results_stay_after_the_run_until_the_next_status(attached):
    """Nach dem Lauf bleibt das Ergebnis stehen, bis der naechste Status da
    ist — auch wenn der dieselben Zeilen meldet (der Dienst sendet dann kein
    rows_changed)."""
    page, service = attached
    checked = service.snap.checked_at
    service.push(snap(writing=(0, 2), checked_at=checked))
    service.track_progress.emit(PATH_A, "geschrieben")
    service.push(snap(writing=None, checked_at=checked))       # Lauf zu Ende
    assert badge(page, PATH_A, page.COL_STATE) == ("Cues gesetzt", "ok")
    service.push(snap(checking=True, checked_at=checked))      # Status nach dem Lauf laeuft
    assert badge(page, PATH_A, page.COL_STATE) == ("Cues gesetzt", "ok")
    service.push(snap(checked_at="2026-11-29T03:00:00"))       # ... und ist da
    assert badge(page, PATH_A, page.COL_STATE) == ("bereit", "neu")
    assert page._live == {}


def test_a_new_run_starts_without_the_results_of_the_last_one(attached):
    page, service = attached
    checked = service.snap.checked_at
    service.push(snap(writing=(0, 1), checked_at=checked))
    service.track_progress.emit(PATH_A, "kein_vorschlag")
    service.push(snap(writing=None, checked_at=checked))
    service.push(snap(undoing=(0, 0), checked_at=checked))     # gleich der naechste Lauf
    assert badge(page, PATH_A, page.COL_STATE) == ("bereit", "neu")
    service.track_progress.emit(PATH_E, "cues_zurueck")
    assert badge(page, PATH_E, page.COL_STATE) == ("zurückgenommen", "ok")


# ---------------------------------------------------------------------------
# Zuruecknehmen: Menue der Laeufe und Rueckfrage
# ---------------------------------------------------------------------------

def _menu_seam(page, choose=None):
    """_exec_menu auf der INSTANZ ersetzen: merkt sich das Menue, waehlt die
    Aktion mit dem Index choose (None = Menue geschlossen)."""
    seen = {}

    def exec_menu(menu, pos):
        actions = menu.actions()
        seen["actions"] = [(a.text(), a.isEnabled(), a.font().bold(), a.data(), a.toolTip()) for a in actions]
        seen["default"] = menu.defaultAction().text() if menu.defaultAction() is not None else None
        seen["parent"] = menu.parent()
        return actions[choose] if choose is not None else None

    page._exec_menu = exec_menu
    return seen


def test_run_menu_lists_runs_newest_first_with_the_default_in_bold(attached):
    page, service = attached
    seen = _menu_seam(page)
    page._btn_undoBtn.click()
    new = "21.11.2026 11:18 · Befehlszeile · 8 geschrieben, 8 zurücknehmbar"
    old = "15.11.2026 09:00 · MusicAutomate · 3 geschrieben, 0 zurücknehmbar"
    assert seen["actions"] == [
        (new, True, True, RUN_NEW, "Lauf 20261121-111714"),
        (old, False, False, RUN_OLD, "Lauf 20261115-090000"),
    ]
    assert seen["default"] == new
    assert seen["parent"] is page
    assert service.calls == []


def test_choosing_a_run_and_confirming_calls_undo_run(attached):
    page, service = attached
    _menu_seam(page, choose=0)
    asked = []
    page._confirm_undo = lambda choice: (asked.append((choice.run_id, choice.undoable)), True)[1]
    page._btn_undoBtn.click()
    assert asked == [(RUN_NEW, 8)]
    assert service.calls == [("undo_run", RUN_NEW)]


def test_cancelled_confirm_and_a_disabled_run_call_nothing(attached):
    page, service = attached
    _menu_seam(page, choose=0)
    page._confirm_undo = lambda choice: False
    page._btn_undoBtn.click()
    page._on_undo_chosen(RUN_OLD)     # 0 zuruecknehmbar
    page._on_undo_chosen("gibt-es-nicht")
    assert service.calls == []


def test_empty_run_menu(attached):
    page, service = attached
    service.push(snap(runs=()))
    seen = _menu_seam(page)
    page._open_run_menu()
    assert [a[:4] for a in seen["actions"]] == [("Keine Läufe zum Zurücknehmen", False, False, None)]
    assert service.calls == []


def test_undo_button_shows_exactly_one_arrow_and_no_qt_menu(attached):
    page, _service = attached
    button = page._btn_undoBtn
    assert button.text().count("▾") == 1
    assert button.menu() is None     # kein Qt-Menue-Pfeil dazu (styles: menu-indicator)


class _Box:
    """Ersatz fuer autocue_page.QMessageBox: merkt sich Titel/Text/Knoepfe und
    'klickt' den Knopf mit dem Text in CHOICE."""

    Icon = autocue_page.QMessageBox.Icon
    ButtonRole = autocue_page.QMessageBox.ButtonRole
    CHOICE = "Zurücknehmen"
    seen = []

    def __init__(self, *args):
        self.buttons = []
        self.info = {"buttons": self.buttons}
        _Box.seen.append(self.info)

    def setWindowTitle(self, text):
        self.info["title"] = text

    def setText(self, text):
        self.info["text"] = text

    def addButton(self, text, role):
        self.buttons.append((text, role))
        return text

    def setDefaultButton(self, button):
        self.info["default"] = button

    def setEscapeButton(self, button):
        self.info["escape"] = button

    def setIcon(self, icon):
        pass

    def exec(self):
        return 0

    def clickedButton(self):
        return next((b for b, _role in self.buttons if b == type(self).CHOICE), None)


def _choice(undoable, when=datetime(2026, 11, 22, 2, 13), run_id=RUN_NEW):
    return rows_mod.RunChoice(run_id=run_id, label="", enabled=True, is_default=True, tooltip="",
                              written=undoable, undoable=undoable, origin="cli", when=when)


@pytest.mark.parametrize("choice,expected", [("Zurücknehmen", True), ("Abbrechen", False)])
def test_confirm_dialog_texts_and_buttons(page, monkeypatch, choice, expected):
    monkeypatch.setattr(autocue_page, "QMessageBox", _Box)
    monkeypatch.setattr(_Box, "CHOICE", choice)
    monkeypatch.setattr(_Box, "seen", [])
    assert page._confirm_undo(_choice(8)) is expected
    info = _Box.seen[-1]
    assert info["title"] == "Auto-Cues zurücknehmen"
    # Die Warnung "nie wieder" steht in der Rueckfrage (Review 29.11.2026).
    assert info["text"] == ("Die Auto-Cues von 8 Tracks aus dem Lauf vom 22.11.2026 um 02:13 zurücknehmen? "
                            "Tracks, die du in Serato schon geändert hast, bleiben so. "
                            "Diese Tracks bekommen danach keine Auto-Cues mehr.")
    assert [b[0] for b in info["buttons"]] == ["Zurücknehmen", "Abbrechen"]
    assert info["buttons"][0][1] == _Box.ButtonRole.DestructiveRole
    assert info["default"] == "Abbrechen" and info["escape"] == "Abbrechen"


def test_confirm_dialog_singular_and_without_time(page, monkeypatch):
    monkeypatch.setattr(autocue_page, "QMessageBox", _Box)
    monkeypatch.setattr(_Box, "seen", [])
    page._confirm_undo(_choice(1))
    page._confirm_undo(_choice(3, when=None))
    assert _Box.seen[0]["text"] == ("Die Auto-Cues von 1 Track aus dem Lauf vom 22.11.2026 um 02:13 "
                                    "zurücknehmen? Hast du ihn in Serato schon geändert, bleibt er so. "
                                    "Der Track bekommt danach keine Auto-Cues mehr.")
    assert _Box.seen[1]["text"].startswith("Die Auto-Cues aus dem Lauf 20261121-111714 zurücknehmen?")
    assert _Box.seen[1]["text"].endswith(" Diese Tracks bekommen danach keine Auto-Cues mehr.")


# ---------------------------------------------------------------------------
# Vorhoeren
# ---------------------------------------------------------------------------

def test_double_click_plays_nothing_these_are_library_files(attached):
    """Doppelklick spielt NICHTS ab: die Zeilen sind Library-Dateien
    (28.11.2026: Abspielen aus der Library per Klick ist nicht erwuenscht -
    wie beim Verlauf der Export-Seite). Vorher oeffnete
    autocue_page.py _on_cell_double_clicked den Track im Vorhoer-Player, und
    _preview_queue lieferte die sichtbaren Zeilen fuer Weiter/Zurueck.

    Seit 01.12.2026 spielt ein Klick in die WAVEFORM ab der Stelle
    (tests/test_autocue_waveform_play.py) — der Doppelklick auf Zeilen bleibt
    stumm. Die Warteschlange (_preview_queue) gibt es dafuer wieder; bis dahin
    pruefte dieser Test, dass sie None ist."""
    page, _service = attached
    opened = []
    page._open_file = lambda path: opened.append(path)   # auf der INSTANZ, kein Player
    page._table.cellDoubleClicked.emit(view_row(page, PATH_C), page.COL_MESSAGE)
    page._table.cellDoubleClicked.emit(view_row(page, PATH_A), 0)
    assert opened == []
    assert page._table._enter_open_cb is None


def test_shift_delete_is_not_enabled(attached):
    page, _service = attached
    assert page._table._shift_delete_cb is None


# ---------------------------------------------------------------------------
# Leere Ansichten
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("fields,text,check_enabled", [
    # Seit 04.12.2026: "noch nicht eingerichtet oder ausgeschaltet"
    # mit Einstieg; ein bekanntes ALTES autocue (features ()) wie bisher.
    (dict(enabled=False, reason="deaktiviert"),
     "Auto-Cue ist noch nicht eingerichtet oder ausgeschaltet.", False),
    (dict(enabled=False, reason="deaktiviert", features=()),
     "Auto-Cue ist ausgeschaltet – einschalten unter Einstellungen ▸ Auto-Cue.", False),
    (dict(available=False, reason="ordner_fehlt", autocue_dir="C:/fehlt/autocue"),
     "Auto-Cue nicht verfügbar: autocue-Ordner nicht gefunden (C:/fehlt/autocue)", True),
])
def test_empty_states_hide_the_table(attached, fields, text, check_enabled):
    page, service = attached
    service.push(snap(**fields))
    assert page._content.isHidden()
    assert not page._empty.isHidden()
    assert page._empty.text() == text
    assert page._status.text() == ""
    assert all(label.isHidden() for label in page._chips.values())
    assert page._btn_checkBtn.isEnabled() is check_enabled
    assert not page._btn_execBtn.isEnabled()
    assert page._btn_learnBtn.isHidden()
    service.push(snap())
    assert not page._content.isHidden() and page._empty.isHidden()


# ---------------------------------------------------------------------------
# Lebensdauer, Sprache, Breite
# ---------------------------------------------------------------------------

def test_emit_after_the_page_is_deleted_does_not_crash(app):
    service = FakeService(snap(), build_rows())
    page = AutoCuePage()
    page.attach_autocue(service)
    service.push(snap(ready=1))
    page.stop_workers()
    page.deleteLater()
    QCoreApplication.processEvents()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    del page
    gc.collect()
    service.push(snap(writing=(1, 2)))       # gebundene Methoden wurden getrennt
    service.push_rows(build_rows(files=FILES[:2]))
    service.track_progress.emit(PATH_A, "geschrieben")
    assert service.snapshot().writing == (1, 2)
    service.deleteLater()
    QCoreApplication.processEvents()


# Vorschlaege fuer die englischen Texte, die die Seite zeigt (fuer
# autocue_view/autocue_rows, dazu die Strings der Seite). Nur als
# Rueckfall, solange i18n._EN sie noch nicht hat (siehe Modul-Docstring).
PROPOSED_EN = {
    # Seite
    "Setzt Serato-Hot-Cues in deine Tracks – erst nach Seratos Analyse und nur, wenn Serato geschlossen ist.":
        "Sets Serato hot cues in your tracks – only after Serato has analysed them and only while Serato is closed.",
    "Anzeigen:": "Show:",
    "Track": "Track", "Cues": "Cues", "Zustand": "State", "Cues von": "Cues by",
    "Auto-Cue-Status": "Auto-Cue status", "Auto-Cue-Lauf": "Auto-Cue run", "Hinweis": "Note",
    "1 Cue geschrieben": "1 cue written", "{n} Cues geschrieben": "{n} cues written",
    "Keine Läufe zum Zurücknehmen": "No runs to take back",
    "Auto-Cues zurücknehmen": "Take back auto cues",
    "Die Auto-Cues von {n} Tracks aus dem Lauf vom {date} um {time} zurücknehmen? Tracks, die du in "
    "Serato schon geändert hast, bleiben so.":
        "Take back the auto cues of {n} tracks from the run on {date} at {time}? Tracks you already "
        "changed in Serato stay as they are.",
    "Die Auto-Cues von 1 Track aus dem Lauf vom {date} um {time} zurücknehmen? Hast du ihn in Serato "
    "schon geändert, bleibt er so.":
        "Take back the auto cues of 1 track from the run on {date} at {time}? If you already changed "
        "it in Serato, it stays as it is.",
    "Die Auto-Cues aus dem Lauf {run} zurücknehmen? Tracks, die du in Serato schon geändert hast, "
    "bleiben so.":
        "Take back the auto cues from run {run}? Tracks you already changed in Serato stay as they are.",
    # core.autocue_view / core.autocue_rows
    "Cues setzen ({n})": "Set cues ({n})", "Cues setzen": "Set cues",
    "Auswahl: Cues setzen ({n})": "Selection: set cues ({n})", "Prüfen": "Check",
    "Zurücknehmen": "Take back",
    "Prüft jetzt, welche Tracks Cues bekommen können.": "Checks now which tracks can get cues.",
    "Setzt Cues in alle bereiten Tracks (Serato-Analyse da, noch keine Cues).":
        "Sets cues in all ready tracks (analysed by Serato, no cues yet).",
    "Setzt Cues nur in die ausgewählten bereiten Tracks.": "Sets cues only in the selected ready tracks.",
    "Nimmt die Auto-Cues eines Laufs zurück. Tracks, die du in Serato geändert hast, bleiben so. "
    "Zurückgenommene Tracks bekommen keine Auto-Cues mehr.":
        "Takes back the auto cues of one run. Tracks you changed in Serato stay as they are. "
        "Tracks taken back never get auto cues again.",
    "Hält Auto-Cue nach dem aktuellen Track an.": "Stops Auto-Cue after the current track.",
    "Serato geschlossen": "Serato closed", "Modell {version}": "Model {version}",
    "Lernen: noch nicht verfügbar": "Learning: not available yet", "geprüft {time}": "checked {time}",
    "erstellt {date}": "created {date}",
    "Alle": "All", "Bereit für Cues": "Ready for cues", "Wartet auf Serato": "Waiting for Serato",
    "Mit Auto-Cues": "With auto cues", "Von dir geändert": "Changed by you", "Von dir gecuet": "Cued by you",
    "Schon bearbeitet": "Already handled", "Probleme": "Problems",
    "1 Track": "1 track", "{n} Tracks": "{n} tracks", "{n} exportiert": "{n} exported",
    "{n} aus Auto-Cue-Läufen": "{n} from Auto-Cue runs",
    "bereit": "ready", "wartet auf Serato": "waiting for Serato", "hat Cues": "has cues",
    "schon bearbeitet": "already handled", "kein MP3": "not an MP3", "du": "you",
    "unverändert": "unchanged", "von dir korrigiert": "corrected by you", "Cues gesetzt": "cues set",
    "keine MP3 – Auto-Cue setzt Cues nur in MP3s": "not an MP3 – Auto-Cue sets cues in MP3s only",
    "Lauf {run}": "Run {run}",
    "{date} {time} · {origin} · {written} geschrieben, {undoable} zurücknehmbar":
        "{date} {time} · {origin} · {written} written, {undoable} can be taken back",
    "Befehlszeile": "command line", "MusicAutomate": "MusicAutomate", "nachgetragen": "backfilled",
}


@pytest.fixture
def english(monkeypatch):
    """Sprache Englisch; fehlende Zuordnungen aus PROPOSED_EN (setdefault)."""
    for de, en in PROPOSED_EN.items():
        if de not in i18n._EN:
            monkeypatch.setitem(i18n._EN, de, en)
    i18n._current_language = "en"     # _german stellt nach dem Test zurueck


def _texts(page):
    """Alle sichtbaren Texte der Seite in fester Reihenfolge (Kopf, Knoepfe,
    Filter, Chips, Zellen, Tooltips)."""
    table = page._table
    out = [table.horizontalHeaderItem(c).text() for c in range(table.columnCount())]
    out += [page._hero.subtitle.text(), page._filter_label.text(), page._summary.text(),
            page._btn_execBtn.text(), page._btn_checkBtn.text(), page._btn_undoBtn.text(),
            page._btn_execBtn.toolTip(), page._btn_checkBtn.toolTip(), page._btn_undoBtn.toolTip(),
            page._btn_stopBtn.toolTip(), page._status.text()]
    out += [page._filter.itemText(i) for i in range(page._filter.count())]
    out += [label.text() for label in page._chips.values()]
    out += [page._chips[view.CHIP_MODEL].toolTip()]
    for path, col in ((PATH_A, page.COL_STATE), (PATH_C, page.COL_STATE), (PATH_D, page.COL_STATE),
                      (PATH_E, page.COL_STATE), (PATH_F, page.COL_STATE), (PATH_D, page.COL_PROVENANCE),
                      (PATH_E, page.COL_TOOL), (PATH_G, page.COL_TOOL)):
        out.append(badge(page, path, col)[0])
    out += [table.item(view_row(page, PATH_E), page.COL_RUN).toolTip(),
            table.item(view_row(page, PATH_F), page.COL_MESSAGE).text(),
            table.item(view_row(page, PATH_C), page.COL_MESSAGE).text(),
            table.item(view_row(page, PATH_E), page.COL_MESSAGE).text(),
            table.item(view_row(page, PATH_E), page.COL_EXPORTED).toolTip()]
    return out


def test_texts_are_english_after_switching_the_language(app, request):
    """Jeder Text des Moduls ist im Englischen ein anderer als im Deutschen
    (ausser den Woertern, die in beiden Sprachen gleich sind) — gebaut wie
    nach dem Sprachwechsel des MainWindow (neue Seite, derselbe Dienst)."""
    same = {"Track", "Waveform", "Genre", "Cues", "Stop", "Auto-Cue"}
    service = FakeService(snap(), build_rows())

    def build():
        p = AutoCuePage()
        p.attach_autocue(service)
        return p

    german_page = build()
    german = _texts(german_page)
    request.getfixturevalue("english")
    english_page = build()
    english = _texts(english_page)
    assert english_page._btn_execBtn.text() == "Set cues (2)"
    assert english_page._btn_checkBtn.text() == "Check"
    assert english_page._btn_undoBtn.text() == "Take back ▾"
    assert english_page._status.text() == "Auto-Cue: 2 tracks ready for cues."
    assert english_page._table.horizontalHeaderItem(english_page.COL_EXPORTED).text() == "Exported"
    assert len(german) == len(english)
    problems = [(de, en) for de, en in zip(german, english) if de == en and de not in same]
    assert problems == []

    seen = _menu_seam(english_page)
    english_page._open_run_menu()
    assert seen["actions"][0][0] == "2026-11-21 11:18 · command line · 8 written, 8 can be taken back"
    assert all("geschrieben" not in text for text, *_ in seen["actions"])

    # Die laufende Seite folgt dem Sprachwechsel beim naechsten Zeichnen
    # (Texte entstehen in _render, nicht beim Aufbau).
    service.push(snap(ready=1))
    assert german_page._btn_execBtn.text() == "Set cues (1)"
    _dispose(german_page)
    _dispose(english_page)


def test_confirm_dialog_and_empty_state_in_english(page, monkeypatch, english):
    monkeypatch.setattr(autocue_page, "QMessageBox", _Box)
    monkeypatch.setattr(_Box, "seen", [])
    page._confirm_undo(_choice(8))
    info = _Box.seen[-1]
    assert info["title"] == "Take back auto cues"
    assert info["text"] == ("Take back the auto cues of 8 tracks from the run on 2026-11-22 at 02:13? "
                            "Tracks you already changed in Serato stay as they are. "
                            "These tracks never get auto cues again.")
    assert [b[0] for b in info["buttons"]] == ["Take back", "Cancel"]
    page.attach_autocue(FakeService(snap(enabled=False, reason="deaktiviert")))
    assert page._empty.text() == "Auto-Cue is not set up yet or switched off."
    assert page._btn_setupEmptyBtn.text() == "Set up Auto-Cue …"


def test_page_is_not_wider_than_the_watcher_page_with_its_chips(app):
    """Fuenf Hero-Knoepfe plus vier Chips in einer Reihe machten das Modul
    breiter als jede andere Seite (Hero 1341 px); so wie gebaut bleibt es
    unter der Watcher-Seite mit sichtbaren Chips — auch mit dem Lern-Knopf
    und dem laengsten Knopftext "Auswahl: Cues setzen (120)" (gemessen
    29.11.2026: wie gebaut 1114 px, Watcher 1262 px)."""
    from musicautomate.gui.pages.watcher_page import WatcherPage
    from musicautomate.gui.styles import build_theme, load_bundled_fonts, ui_font
    load_bundled_fonts()
    old_font = app.font()
    app.setFont(ui_font(10))
    many = [{"path": lib("Hardstyle", f"Artist {n:03d} - Ready.mp3"), "state": "bereit", "grid": True,
             "cues": 0, "provenance": None, "message": "bereit für Cues", "source": "ledger"}
            for n in range(120)]
    try:
        css = build_theme()
        watcher = WatcherPage()
        watcher._start_discovery = lambda: None
        watcher.setStyleSheet(css)
        for state, label in watcher._chips.items():
            label.set_badge(f"12 {state}", "ok")
            label.setVisible(True)
        page = AutoCuePage()
        page.setStyleSheet(css)
        learning = {"state": "bereit", "due": True, "trusted_new": 3}
        page.attach_autocue(FakeService(snap(serato_running=None, ready=120, auto_learn=False,
                                             checked_at="2026-11-02T03:12:00", learning=learning),
                                        build_rows(files=FILES + many)))
        page._table.selectAll()
        assert page._btn_execBtn.text() == "Auswahl: Cues setzen (122)"
        assert not page._btn_learnBtn.isHidden()
        assert page.minimumSizeHint().width() <= watcher.minimumSizeHint().width()
    finally:
        app.setFont(old_font)
    _dispose(page)
    _dispose(watcher)


# ---------------------------------------------------------------------------
# Review 29.11.2026: Platz fuer Track, ruhiger Kopf, graue Menue-Eintraege
# ---------------------------------------------------------------------------

# Ein langer Hinweis: autocues Lesefehler (commands/status.py tag_error_text)
# mit langem Detail — note_text uebersetzt ihn, das Detail bleibt.
LONG_MESSAGE = ("Serato-Daten beschädigt: in Serato neu analysieren (grid: bad header; markers2: "
                "unexpected end of data at offset 4711)")
LONG_NOTE = ("Serato-Daten beschädigt – in Serato neu analysieren (grid: bad header; markers2: "
             "unexpected end of data at offset 4711)")


def _long_rows(n=30):
    files, exports = [], []
    for i in range(n):
        path = lib("Hardstyle", f"Artist {i:02d} & Another Artist - A Rather Long Title (Extended Mix).mp3")
        exports.append({"path": path, "exported_at": f"2026-11-2{i % 9}T10:00:00", "genre": "Hardstyle",
                        "ext": ".mp3"})
        files.append({"path": path, "state": "fehler", "grid": False, "cues": 0, "provenance": None,
                      "message": LONG_MESSAGE, "tool": tool("nicht_lesbar"), "source": "liste"})
    return build_rows(files=files, exports=exports)


@pytest.fixture
def styled(app):
    """Theme-QSS + gebuendelte Schriften (Pixelmasse wie in der App)."""
    from musicautomate.gui.styles import build_theme, load_bundled_fonts, ui_font
    load_bundled_fonts()
    old_font = app.font()
    app.setFont(ui_font(10))
    yield build_theme()
    app.setFont(old_font)


def _pump(n=6):
    for _ in range(n):
        QCoreApplication.processEvents()


def _show(page, css, width, height=900):
    page.setStyleSheet(css)
    page.resize(width, height)
    page.show()
    _pump()


def test_the_track_column_gets_the_room_before_long_notes(app, styled):
    """Die gestreckte letzte Spalte (Hinweis) behielt ihre volle natuerliche
    Breite, Track fiel auf FILL_COL_MIN (160 px), die Namen endeten nach ~20
    Zeichen und die Tabelle scrollte seitwaerts. Jetzt: Hinweis hoechstens
    ein Drittel des freien Platzes (mit "…" und vollem Tooltip), kein
    Seitwaerts-Scrollen — auch nach Breiter- und wieder Schmalerziehen (Qt
    merkt sich die zuletzt gesetzte Breite der gestreckten Spalte)."""
    from PySide6.QtWidgets import QTableView
    page = AutoCuePage()
    try:
        page.attach_autocue(FakeService(snap(ready=0), _long_rows()))
        table = page._table
        for width in (1350, 2000, 1350):
            _show(page, styled, width)
            widths = [table.columnWidth(c) for c in range(table.columnCount())]
            viewport = table.viewport().width()
            track, note = widths[page.COL_TRACK], widths[page.COL_MESSAGE]
            natural = QTableView.sizeHintForColumn(table, page.COL_MESSAGE)   # ohne Deckel
            assert sum(widths) <= viewport, (width, widths, viewport)
            assert track > table.FILL_COL_MIN, (width, widths)
            assert track >= note, (width, widths)
            assert note < natural, (width, widths, natural)
        first = table.item(0, page.COL_MESSAGE)
        assert first.text() == first.toolTip() == LONG_NOTE
    finally:
        _dispose(page)


def test_selecting_a_ready_row_does_not_move_the_table(app, styled):
    """"Cues setzen (2)" -> "Auswahl: Cues setzen (1)" machte den Knopf
    breiter, bei ~1400 px brach der Untertitel um, und Filterzeile + Tabelle
    rutschten 14 px — der zweite Klick eines Doppelklicks traf eine andere
    Zeile, nichts spielte. Jetzt hat der Knopf immer den Platz seines
    laengsten Texts: Knopf und Tabelle bleiben, wo sie sind."""
    from PySide6.QtCore import QPoint
    page = AutoCuePage()
    try:
        page.attach_autocue(FakeService(snap(), build_rows()))
        table, button = page._table, page._btn_execBtn
        moved = []
        for width in range(1150, 1800, 25):
            _show(page, styled, width)
            table.clearSelection()
            _pump()
            before = (table.mapTo(page, QPoint(0, 0)).y(), button.width(), button.x())
            select(page, PATH_A)
            _pump()
            assert button.text() == "Auswahl: Cues setzen (1)"
            after = (table.mapTo(page, QPoint(0, 0)).y(), button.width(), button.x())
            if before != after:
                moved.append((width, before, after))
        assert moved == []
    finally:
        _dispose(page)


_DISABLED_ITEM_RULE = re.compile(r"QMenu::item:disabled\s*\{[^}]*\}")


def _brightest(image, rect):
    best = 0
    for y in range(max(rect.top(), 0), min(rect.bottom() + 1, image.height())):
        for x in range(max(rect.left(), 0), min(rect.right() + 1, image.width())):
            color = image.pixelColor(x, y)
            best = max(best, color.red() + color.green() + color.blue())
    return best


@pytest.mark.parametrize("theme", ["beatport", "clean", "classic"])
def test_runs_with_nothing_left_are_grey_in_the_run_menu(app, theme):
    """Gesperrte Laeufe (0 zuruecknehmbar) sahen im Menue genau aus wie
    waehlbare — die globale Textfarbe uebermalte die gesperrte Farbe
    (styles._WIDGETS_QSS: QMenu::item:disabled). Gegenprobe ohne die Regel,
    damit der Test nicht leer laeuft."""
    from PySide6.QtCore import QPoint
    from musicautomate.gui.styles import build_theme, load_bundled_fonts, ui_font
    load_bundled_fonts()
    old_font, old_css = app.font(), app.styleSheet()
    app.setFont(ui_font(10))
    css = build_theme(theme=theme)
    assert _DISABLED_ITEM_RULE.search(css)
    page = AutoCuePage()

    def rows_brightness(stylesheet):
        app.setStyleSheet(stylesheet)
        menu = page._build_run_menu()
        try:
            menu.popup(QPoint(0, 0))
            _pump()
            image = menu.grab().toImage()
            return [(action.isEnabled(), _brightest(image, menu.actionGeometry(action)))
                    for action in menu.actions()]
        finally:
            menu.close()
            menu.deleteLater()
            _pump()

    try:
        page.attach_autocue(FakeService(snap(), build_rows()))
        with_rule = rows_brightness(css)
        without = rows_brightness(_DISABLED_ITEM_RULE.sub("", css))
    finally:
        app.setStyleSheet(old_css)
        app.setFont(old_font)
        _dispose(page)
    # RUNS: RUN_NEW (8 zuruecknehmbar, waehlbar), RUN_OLD (0, gesperrt).
    (enabled_on, enabled_value), (disabled_on, disabled_value) = with_rule
    assert enabled_on and not disabled_on
    assert disabled_value < 0.6 * enabled_value, with_rule
    assert without[1][1] >= 0.9 * without[0][1], without
