"""GUI-Test (offscreen): Klick-Bearbeitung im Genre-Modul ohne Verzoegerung.

Fehlerbild: Ein Klick auf die Genre-Zelle einer markierten Zeile
oeffnete den Editor deutlich verzoegert. Ursache: Qts SelectedClicked-Trigger
wartet IMMER die Doppelklick-Zeit (QApplication.doubleClickInterval, 400 ms)
ab, um den Klick von einem Doppelklick zu unterscheiden.

Jetzt (AutoRowTable.enable_click_edit):
- Artist-/Genre-Spalte (1, 2): der Editor oeffnet SOFORT beim Loslassen der
  Maustaste auf einer bereits markierten Zeile.
- Dateiname-Spalte (0): weiterhin erst nach der Doppelklick-Zeit, damit der
  Doppelklick "Datei oeffnen" bleibt; ein Doppelklick verwirft die wartende
  Bearbeitung.
- Erster Klick auf eine NICHT markierte Zeile markiert nur.

Lauf: QT_QPA_PLATFORM=offscreen python -m pytest tests/test_genre_click_edit.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest.mock import patch

try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QAbstractItemView, QApplication
    _QT_OK = True
except Exception:
    _QT_OK = False


class _FakePool:
    def __init__(self):
        self.tasks = []

    def start(self, task):
        self.tasks.append(task)


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class GenreClickEditTests(unittest.TestCase):
    ROWS = [
        ("a.mp3", "House", "A", None),
        ("b.mp3", "Hardstyle", "B", None),
    ]

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from musicautomate.gui.pages.genre_page import GenrePage
        self.page = GenrePage()
        self.page._populate_from_payload(list(self.ROWS))
        self.page._threadpool = _FakePool()
        patcher = patch.object(self.page, "_open_file")
        self.opened = patcher.start()
        self.addCleanup(patcher.stop)
        self.page.show()
        self.page.activateWindow()
        self.app.processEvents()
        self.table = self.page._table

    def tearDown(self):
        self.page.hide()
        self.page.deleteLater()
        self.app.processEvents()

    # -- Helfer ---------------------------------------------------------

    def _click(self, row, col):
        rect = self.table.visualRect(self.table.model().index(row, col))
        QTest.mouseClick(self.table.viewport(), Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.NoModifier, rect.center())
        self.app.processEvents()

    def _double_click(self, row, col):
        rect = self.table.visualRect(self.table.model().index(row, col))
        QTest.mouseDClick(self.table.viewport(), Qt.MouseButton.LeftButton,
                          Qt.KeyboardModifier.NoModifier, rect.center())
        self.app.processEvents()

    def _editing(self) -> bool:
        return self.table.state() == QAbstractItemView.State.EditingState

    def _wait_double_click_interval(self):
        QTest.qWait(QApplication.doubleClickInterval() + 150)

    # -- Genre/Artist: sofort ------------------------------------------

    def test_first_click_only_selects(self):
        self._click(0, 2)
        self.assertFalse(self._editing())
        self.assertEqual(self.table.currentRow(), 0)
        self.assertTrue(self.table.selectionModel().isSelected(self.table.model().index(0, 2)))

    def test_second_click_on_genre_opens_editor_immediately(self):
        self._click(0, 2)
        self._click(0, 2)
        # KEIN Warten: der Editor muss schon da sein.
        self.assertTrue(self._editing())
        self.assertEqual((self.table.currentRow(), self.table.currentColumn()), (0, 2))

    def test_click_on_artist_of_selected_row_opens_editor_immediately(self):
        self._click(0, 2)
        self._click(0, 1)
        self.assertTrue(self._editing())
        self.assertEqual(self.table.currentColumn(), 1)

    def test_click_on_other_row_only_moves_selection(self):
        self._click(0, 2)
        self._click(1, 2)
        self.assertFalse(self._editing())
        self.assertEqual(self.table.currentRow(), 1)

    def test_no_second_editor_after_double_click_interval(self):
        # Qts eigener SelectedClicked-Timer darf nicht mehr parallel laufen:
        # nach Tab (speichern, Zeile bleibt) darf kein Editor nachkommen.
        self._click(0, 2)
        self._click(0, 2)
        self.assertTrue(self._editing())
        QTest.keyClick(self.table.focusWidget(), Qt.Key.Key_Tab)
        self.app.processEvents()
        self.assertFalse(self._editing())
        self._wait_double_click_interval()
        self.assertFalse(self._editing())

    # -- Dateiname: verzoegert, Doppelklick oeffnet die Datei -------------

    def test_filename_click_edits_only_after_double_click_interval(self):
        self._click(0, 0)
        self._click(0, 0)
        self.assertFalse(self._editing())
        self._wait_double_click_interval()
        self.assertTrue(self._editing())
        self.assertEqual(self.table.currentColumn(), 0)

    def test_filename_double_click_opens_file_and_no_editor(self):
        self._click(0, 0)
        self._double_click(0, 0)
        self.opened.assert_called_once()
        self._wait_double_click_interval()
        self.assertFalse(self._editing())


if __name__ == "__main__":
    unittest.main()
