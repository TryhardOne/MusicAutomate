"""GUI-Test (offscreen): Enter in der Genre-Spalte springt in die naechste Zeile
und oeffnet dort sofort den Genre-Editor.

Treibt die ECHTE GenrePage + den echten _EnterAdvanceDelegate headless
(QT_QPA_PLATFORM=offscreen).

Lauf: QT_QPA_PLATFORM=offscreen py -m unittest tests.test_genre_enter_advance -v
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest

try:
    from PySide6.QtWidgets import QApplication, QLineEdit, QAbstractItemView
    from PySide6.QtCore import Qt, QEvent
    from PySide6.QtGui import QKeyEvent
    _QT_OK = True
except Exception:
    _QT_OK = False


class _FakePool:
    """Faengt QThreadPool.start(task) ab, statt wirklich zu schreiben."""

    def __init__(self):
        self.tasks = []

    def start(self, task):
        self.tasks.append(task)


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class GenreEnterAdvanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _make_page(self, rows):
        from musicautomate.gui.pages.genre_page import GenrePage
        page = GenrePage()
        page._populate_from_payload(rows)
        # Enter ohne Aenderung bestaetigt ein 'vorbelegt'-Genre und
        # dispatcht einen Write — nie echt schreiben.
        page._threadpool = _FakePool()
        return page

    def _open_editor(self, page, row):
        # Genre-Spalte = 2 (0 Datei | 1 Artist | 2 Genre | 3 Quelle).
        page._table.setCurrentCell(row, 2)
        page._table.editItem(page._table.item(row, 2))
        self.app.processEvents()
        return page._table.findChild(QLineEdit)

    def _press_enter(self, widget):
        ev = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(widget, ev)
        self.app.processEvents()
        self.app.processEvents()

    def _editing(self, page) -> bool:
        return page._table.state() == QAbstractItemView.State.EditingState

    def test_enter_without_change_advances_to_next_genre_editor(self):
        page = self._make_page([
            ("a.mp3", "House", "A", None), ("b.mp3", "Techno", "B", None), ("c.mp3", "Trance", "C", None),
        ])
        editor = self._open_editor(page, 0)
        self.assertIsNotNone(editor, "Editor wurde nicht geoeffnet")
        # Enter OHNE Aenderung -> cellChanged feuert nicht, der Sprung muss trotzdem passieren.
        self._press_enter(editor)
        self.assertEqual(page._table.currentRow(), 1)
        self.assertTrue(self._editing(page), "Genre-Editor der naechsten Zeile nicht geoeffnet")

    def test_enter_with_change_saves_and_advances(self):
        page = self._make_page([("a.mp3", "House", "A", None), ("b.mp3", "Techno", "B", None)])
        saved = []
        page._save_genre = lambda row, fp, genre: saved.append((row, genre))
        editor = self._open_editor(page, 0)
        self.assertIsNotNone(editor)
        editor.setText("Hardstyle")
        self._press_enter(editor)
        self.assertTrue(any(g == "Hardstyle" for _, g in saved), f"Speichern nicht ausgeloest: {saved}")
        self.assertEqual(page._table.currentRow(), 1)
        self.assertTrue(self._editing(page))

    def test_enter_on_last_row_does_not_advance(self):
        page = self._make_page([("a.mp3", "House", "A", None), ("b.mp3", "Techno", "B", None)])
        editor = self._open_editor(page, 1)
        self.assertIsNotNone(editor)
        self._press_enter(editor)
        # Keine naechste Zeile -> kein neuer Editor.
        self.assertFalse(self._editing(page), "haette nicht weiterspringen duerfen")


if __name__ == "__main__":
    unittest.main()
