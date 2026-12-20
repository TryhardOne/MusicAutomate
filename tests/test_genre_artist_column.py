"""GUI-Test (offscreen): editierbare Artist-Spalte im Genre-Modul.

Spalten: 0 Datei | 1 Artist | 2 Genre | 3 Quelle. Der Artist-Write laeuft wie
der Genre-Write asynchron im QThreadPool (music_dir: evtl. Cloud-Laufwerk); Enter in der
Artist-Spalte springt spaltentreu in die naechste Zeile. Kein Auto-Capitalize
fuer Artists (deadmau5 bleibt deadmau5); die Quelle-Spalte beschreibt die
GENRE-Quelle und bleibt bei Artist-Writes unangetastet.

Lauf: QT_QPA_PLATFORM=offscreen py -m pytest tests/test_genre_artist_column.py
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
class _PageTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _make_page(self, rows):
        from musicautomate.gui.pages.genre_page import GenrePage
        page = GenrePage()
        page._populate_from_payload(rows)
        page._threadpool = _FakePool()  # kein echter Write
        return page

    def _set_cell(self, page, row, col, text):
        # Zelle setzen ohne cellChanged->Save erneut auszuloesen.
        page._populating = True
        page._table.item(row, col).setText(text)
        page._populating = False


class ArtistColumnLayoutTests(_PageTestBase):
    def test_columns_are_file_artist_genre_source(self):
        from musicautomate.core.i18n import t
        page = self._make_page([("a.mp3", "Hardcore", "Angerfist", None)])
        self.assertEqual(page._table.columnCount(), 4)
        headers = [
            page._table.horizontalHeaderItem(i).text() for i in range(4)
        ]
        self.assertEqual(
            headers, [t("Datei"), t("Artist"), t("Genre"), t("Quelle")]
        )
        self.assertEqual(page._table.item(0, 1).text(), "Angerfist")
        self.assertEqual(page._table.item(0, 2).text(), "Hardcore")

    def test_missing_artist_shows_question_mark(self):
        page = self._make_page([("a.mp3", "Hardcore", None, None)])
        self.assertEqual(page._table.item(0, 1).text(), "?")
        # UserRole-Cache fuer den Leer-Revert ebenfalls "?".
        self.assertEqual(
            page._table.item(0, 1).data(Qt.ItemDataRole.UserRole), "?"
        )

    def test_source_column_is_read_only(self):
        page = self._make_page([("a.mp3", "Hardcore", "Angerfist", None)])
        flags = page._table.item(0, 3).flags()
        self.assertFalse(bool(flags & Qt.ItemFlag.ItemIsEditable))


class ArtistAsyncSaveTests(_PageTestBase):
    def test_artist_edit_dispatches_off_thread(self):
        page = self._make_page([
            ("a.mp3", "Hardcore", "Angerfist", None),
            ("b.mp3", "Uptempo", "Partyraiser", None),
        ])
        page._save_artist(1, page._file_paths[1], "Miss K8")
        self.assertEqual(len(page._threadpool.tasks), 1, "kein async Write dispatched")
        task = page._threadpool.tasks[0]
        self.assertEqual(task._kind, "artist")
        self.assertEqual(task._row, 1)
        self.assertEqual(task._filepath, str(page._file_paths[1]))
        self.assertEqual(task._value, "Miss K8")

    def test_artist_is_not_auto_capitalized(self):
        page = self._make_page([("a.mp3", "Hardcore", "Angerfist", None)])
        self._set_cell(page, 0, 1, "deadmau5")
        page._save_artist(0, page._file_paths[0], "deadmau5")
        self.assertEqual(page._threadpool.tasks[0]._value, "deadmau5")
        self.assertEqual(page._table.item(0, 1).text(), "deadmau5")

    def test_written_success_updates_cache_but_not_source(self):
        page = self._make_page([("a.mp3", "Hardcore", "Angerfist", None)])
        src_before = page._table.item(0, 3).text()
        page._on_tag_written(
            0, True, "Miss K8", str(page._file_paths[0]), "artist"
        )
        self.assertEqual(
            page._table.item(0, 1).data(Qt.ItemDataRole.UserRole), "Miss K8"
        )
        # Quelle beschreibt die GENRE-Quelle — Artist-Write laesst sie stehen.
        self.assertEqual(page._table.item(0, 3).text(), src_before)

    def test_written_stale_row_is_ignored(self):
        page = self._make_page([("a.mp3", "Hardcore", "Angerfist", None)])
        page._on_tag_written(0, True, "Miss K8", r"C:\somewhere\else.mp3", "artist")
        self.assertEqual(
            page._table.item(0, 1).data(Qt.ItemDataRole.UserRole), "Angerfist"
        )

    def test_empty_artist_reverts_from_cache_without_dispatch(self):
        page = self._make_page([("a.mp3", "Hardcore", "Angerfist", None)])
        self._set_cell(page, 0, 1, "")
        page._save_artist(0, page._file_paths[0], "")
        self.assertEqual(page._table.item(0, 1).text(), "Angerfist")
        self.assertEqual(len(page._threadpool.tasks), 0)

    def test_cell_changed_routes_artist_column_to_save_artist(self):
        page = self._make_page([("a.mp3", "Hardcore", "Angerfist", None)])
        saved = []
        page._save_artist = lambda row, fp, value: saved.append((row, str(fp), value))
        self._set_cell(page, 0, 1, "Miss K8")
        page._on_cell_changed(0, 1)
        self.assertEqual(saved, [(0, str(page._file_paths[0]), "Miss K8")])


class ArtistEnterAdvanceTests(_PageTestBase):
    def _open_editor(self, page, row, col):
        page._table.setCurrentCell(row, col)
        page._table.editItem(page._table.item(row, col))
        self.app.processEvents()
        return page._table.findChild(QLineEdit)

    def _press_enter(self, widget):
        ev = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(widget, ev)
        self.app.processEvents()
        self.app.processEvents()

    def _editing(self, page) -> bool:
        return page._table.state() == QAbstractItemView.State.EditingState

    def test_enter_in_artist_column_advances_same_column(self):
        page = self._make_page([
            ("a.mp3", "Hardcore", "Angerfist", None),
            ("b.mp3", "Uptempo", "Partyraiser", None),
        ])
        editor = self._open_editor(page, 0, 1)
        self.assertIsNotNone(editor, "Editor wurde nicht geoeffnet")
        self._press_enter(editor)
        self.assertEqual(page._table.currentRow(), 1)
        self.assertEqual(page._table.currentColumn(), 1,
                         "Enter muss in der ARTIST-Spalte bleiben")
        self.assertTrue(self._editing(page), "Artist-Editor der naechsten Zeile nicht geoeffnet")

    def test_enter_in_genre_column_stays_in_genre_column(self):
        page = self._make_page([
            ("a.mp3", "Hardcore", "Angerfist", None),
            ("b.mp3", "Uptempo", "Partyraiser", None),
        ])
        editor = self._open_editor(page, 0, 2)
        self.assertIsNotNone(editor)
        self._press_enter(editor)
        self.assertEqual(page._table.currentRow(), 1)
        self.assertEqual(page._table.currentColumn(), 2,
                         "Enter muss in der GENRE-Spalte bleiben")
        self.assertTrue(self._editing(page))


class ArtistPayloadMatchTests(_PageTestBase):
    def test_artist_change_in_payload_rebuilds(self):
        page = self._make_page([("a.mp3", "Hardcore", "Angerfist", None)])
        page._populate_from_payload([("a.mp3", "Hardcore", "Miss K8", None)])
        self.assertEqual(page._table.item(0, 1).text(), "Miss K8")

    def test_identical_payload_with_artist_does_not_rebuild(self):
        rows = [("a.mp3", "Hardcore", "Angerfist", None)]
        page = self._make_page(rows)
        item_before = page._table.item(0, 1)
        page._populate_from_payload(list(rows))
        self.assertIs(page._table.item(0, 1), item_before,
                      "identischer Payload haette die Tabelle nicht neu bauen duerfen")


if __name__ == "__main__":
    unittest.main()
