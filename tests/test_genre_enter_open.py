"""GUI-Test (offscreen): Enter auf einem markierten Track im Genre-Modul oeffnet
die Datei — wie der Doppelklick auf den Dateinamen.

Mechanik:
- AutoRowTable.enable_enter_open(cb): keyPressEvent faengt Enter/Return ab und
  ruft cb mit dem ROW-KEY der aktuellen Zeile (sortierungsfest) — aber nur,
  wenn KEIN Editor offen ist, die Zeile markiert ist, kein Modifier gedrueckt
  ist und die Taste nicht per Auto-Repeat kommt.
- GenrePage verdrahtet das auf _open_file (Standard-Anwendung des Systems).

Das Enter im offenen Editor (Bestaetigen + Sprung in die naechste Zeile)
bleibt davon unberuehrt: Qt reicht dieses Enter zwar vom Editor an die Tabelle
weiter, die steht dann aber im EditingState.

Lauf: python -m pytest tests/test_genre_enter_open.py -q
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

# Muss VOR dem ersten Qt-Import stehen, sonst braucht der Test einen Display.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import (
        QApplication, QLineEdit, QAbstractItemView, QTableWidgetItem,
    )
    from PySide6.QtCore import Qt, QEvent
    from PySide6.QtGui import QKeyEvent
    _QT_OK = True
except Exception:
    _QT_OK = False

if _QT_OK:
    from musicautomate.gui.widgets.auto_row_table import AutoRowTable


class _FakePool:
    """Faengt QThreadPool.start(task) ab, statt wirklich zu schreiben."""

    def __init__(self):
        self.tasks = []

    def start(self, task):
        self.tasks.append(task)


def _app():
    return QApplication.instance() or QApplication([])


def _press(widget, key, modifiers=None, auto_repeat=False) -> bool:
    """Schickt ein KeyPress an widget; liefert, ob das Event akzeptiert wurde."""
    if modifiers is None:
        modifiers = Qt.KeyboardModifier.NoModifier
    event = QKeyEvent(QEvent.Type.KeyPress, key, modifiers, "", auto_repeat)
    # Ein frisches QKeyEvent gilt schon als akzeptiert. Ignoriert starten,
    # damit "akzeptiert" heisst: der Empfaenger hat es wirklich genommen.
    event.ignore()
    QApplication.sendEvent(widget, event)
    if modifiers != Qt.KeyboardModifier.NoModifier:
        # Qt cached den Modifier-Status zugestellter KeyPress-Events global
        # (siehe test_shift_delete_trash._key_event) — neutral zuruecksetzen,
        # sonst saehen spaeter laufende Tests "Strg gedrueckt".
        QApplication.sendEvent(
            widget,
            QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_unknown, Qt.KeyboardModifier.NoModifier),
        )
    return event.isAccepted()


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class AutoRowTableEnterOpenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def _make_table(self, texts):
        table = AutoRowTable()
        table.setColumnCount(1)
        table.setRowCount(len(texts))
        for row, txt in enumerate(texts):
            table.setItem(row, 0, QTableWidgetItem(txt))
            table.set_row_key(row, row)
        self.got = []
        table.enable_enter_open(self.got.append)
        return table

    def test_return_on_selected_row_fires_callback_with_row_key(self):
        table = self._make_table(["a", "b", "c"])
        table.setCurrentCell(1, 0)
        accepted = _press(table, Qt.Key.Key_Return)
        self.assertEqual(self.got, [1])
        # Akzeptiert: das Enter darf nicht weiter zum Fenster hochblubbern.
        self.assertTrue(accepted)

    def test_keypad_enter_fires_callback(self):
        table = self._make_table(["a", "b"])
        table.setCurrentCell(0, 0)
        _press(table, Qt.Key.Key_Enter, Qt.KeyboardModifier.KeypadModifier)
        self.assertEqual(self.got, [0])

    def test_key_follows_row_after_sort(self):
        # Nach Sort-Desc steht "c" (Datenindex 2) in Ansichts-Zeile 0.
        table = self._make_table(["a", "b", "c"])
        table.enable_click_sort(default_col=0)
        table.horizontalHeader().sectionClicked.emit(0)  # desc -> c, b, a
        table.setCurrentCell(0, 0)
        _press(table, Qt.Key.Key_Return)
        self.assertEqual(self.got, [2])

    def test_current_but_unselected_row_does_not_fire(self):
        table = self._make_table(["a", "b"])
        table.setCurrentCell(0, 0)
        table.clearSelection()
        _press(table, Qt.Key.Key_Return)
        self.assertEqual(self.got, [])

    def test_no_current_row_does_not_fire(self):
        table = self._make_table(["a", "b"])
        _press(table, Qt.Key.Key_Return)
        self.assertEqual(self.got, [])

    def test_ctrl_enter_does_not_fire(self):
        table = self._make_table(["a", "b"])
        table.setCurrentCell(0, 0)
        _press(table, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.got, [])

    def test_auto_repeat_does_not_fire(self):
        # Gehaltenes Enter wuerde die Datei sonst im Tastatur-Wiederholtakt
        # immer wieder oeffnen.
        table = self._make_table(["a", "b"])
        table.setCurrentCell(0, 0)
        _press(table, Qt.Key.Key_Return, auto_repeat=True)
        self.assertEqual(self.got, [])

    def test_enter_inside_open_editor_does_not_fire(self):
        table = self._make_table(["a", "b"])
        table.setCurrentCell(0, 0)
        table.editItem(table.item(0, 0))
        self.app.processEvents()
        editor = table.findChild(QLineEdit)
        self.assertIsNotNone(editor, "Editor wurde nicht geoeffnet")
        self.assertEqual(table.state(), QAbstractItemView.State.EditingState)
        # Qt reicht dieses Enter vom Editor an die Tabelle weiter.
        _press(editor, Qt.Key.Key_Return)
        self.app.processEvents()
        self.assertEqual(self.got, [])

    def test_without_enable_enter_falls_through(self):
        table = AutoRowTable()
        table.setColumnCount(1)
        table.setRowCount(1)
        table.setItem(0, 0, QTableWidgetItem("a"))
        table.setCurrentCell(0, 0)
        _press(table, Qt.Key.Key_Return)  # darf einfach durchfallen


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class GenrePageEnterOpenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def setUp(self):
        from musicautomate.gui.pages.genre_page import GenrePage
        self.tmp = tempfile.TemporaryDirectory()
        self.files = []
        for name in ("A - One.mp3", "B - Two.mp3", "C - Three.mp3"):
            p = Path(self.tmp.name) / name
            p.write_bytes(b"x")
            self.files.append(p)
        self.page = GenrePage()
        self.page._populate_from_payload(
            [(str(p), "House", p.name[0], None) for p in self.files]
        )
        # Enter ohne Aenderung bestaetigt ein 'vorbelegt'-Genre und
        # dispatcht einen Write — sonst schriebe der Pool-Thread echt in die
        # Temp-Dateien, parallel zum cleanup().
        self.page._threadpool = _FakePool()
        # _open_file startet die Standard-Anwendung (os.startfile) — im Test
        # NIE echt ausfuehren.
        patcher = patch.object(self.page, "_open_file")
        self.opened = patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.page.deleteLater()
        self.app.processEvents()
        self.tmp.cleanup()

    def _opened_paths(self):
        return [Path(c.args[0]) for c in self.opened.call_args_list]

    def _open_editor(self, row, col):
        table = self.page._table
        table.setCurrentCell(row, col)
        table.editItem(table.item(row, col))
        self.app.processEvents()
        editor = table.findChild(QLineEdit)
        self.assertIsNotNone(editor, "Editor wurde nicht geoeffnet")
        return editor

    def _editing(self) -> bool:
        return self.page._table.state() == QAbstractItemView.State.EditingState

    def test_enter_on_selected_track_opens_file(self):
        self.page._table.setCurrentCell(1, 0)
        _press(self.page._table, Qt.Key.Key_Return)
        self.assertEqual(self._opened_paths(), [self.files[1]])

    def test_enter_opens_track_when_genre_cell_is_current(self):
        # "Track markiert" heisst Zeile markiert — egal, in welcher Spalte der
        # Cursor steht (ein Klick auf die Genre-Zelle markiert die Zeile auch).
        self.page._table.setCurrentCell(2, 2)
        _press(self.page._table, Qt.Key.Key_Return)
        self.assertEqual(self._opened_paths(), [self.files[2]])

    def test_enter_opens_the_file_of_the_sorted_row(self):
        table = self.page._table
        table.horizontalHeader().sectionClicked.emit(0)  # desc -> C, B, A
        table.setCurrentCell(0, 0)
        _press(table, Qt.Key.Key_Return)
        self.assertEqual(self._opened_paths(), [self.files[2]])

    def test_enter_in_genre_editor_advances_without_opening(self):
        editor = self._open_editor(0, 2)
        _press(editor, Qt.Key.Key_Return)
        self.app.processEvents()
        self.app.processEvents()
        self.assertEqual(self._opened_paths(), [])
        # Der Enter-Sprung funktioniert weiter wie bisher.
        self.assertEqual(self.page._table.currentRow(), 1)
        self.assertTrue(self._editing())

    def test_enter_in_editor_of_last_row_does_not_open(self):
        editor = self._open_editor(2, 2)
        _press(editor, Qt.Key.Key_Return)
        self.app.processEvents()
        self.app.processEvents()
        self.assertFalse(self._editing())
        self.assertEqual(self._opened_paths(), [])

    def test_enter_in_filename_editor_does_not_open(self):
        editor = self._open_editor(0, 0)
        _press(editor, Qt.Key.Key_Return)
        self.app.processEvents()
        self.app.processEvents()
        self.assertEqual(self._opened_paths(), [])


if __name__ == "__main__":
    unittest.main()
