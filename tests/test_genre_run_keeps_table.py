"""Genre-Modul: Tabelle bleibt waehrend des Genre-Laufs sichtbar (25.10.2026).

Vorher leerte _start() die Tabelle und die Zeilen kamen erst mit dem
Ergebnis zurueck. Jetzt bleiben sie stehen; Dateiname/Artist/Genre sind
waehrend des Laufs nur nicht editierbar (Item-Flags), nach Ergebnis oder
Fehler wieder.

Lauf: QT_QPA_PLATFORM=offscreen py -m pytest tests/test_genre_run_keeps_table.py
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest import mock

try:
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import Qt
    import shiboken6
    _QT_OK = True
except Exception:
    _QT_OK = False


class _Sig:
    def connect(self, *_a, **_k):
        pass


class _FakeWorker:
    """Ersetzt GenreWorker: kein Thread, meldet sich als laufend."""

    def __init__(self, *_a, **_k):
        self.log_message = _Sig()
        self.progress = _Sig()
        self.finished_result = _Sig()
        self.error = _Sig()
        self._running = False

    def start(self):
        self._running = True

    def isRunning(self):
        return self._running

    def cancel(self):
        self._running = False

    def wait(self, *_a):
        return True

    def terminate(self):
        self._running = False


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class GenreRunKeepsTableTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from musicautomate.gui.pages import genre_page as gp
        p = mock.patch.object(gp, "GenreWorker", _FakeWorker)
        p.start()
        self.addCleanup(p.stop)
        self.page = gp.GenrePage()
        self.page._populate_from_payload([
            ("A - One.mp3", "Hardcore", "A", None),
            ("B - Two.mp3", None, "B", None),
        ])
        self.page._logged = []
        self.page._log = lambda msg: self.page._logged.append(msg)
        self.addCleanup(self._dispose)

    def _dispose(self):
        try:
            # Geplante singleShots (run_changed-Tick aus _set_running) noch
            # bei lebender Page abarbeiten, bevor sie zerstoert wird.
            QApplication.processEvents()
            self.page._worker = None
            self.page.setParent(None)
            shiboken6.delete(self.page)
        except Exception:
            pass

    def _editable(self, row, col):
        return bool(self.page._table.item(row, col).flags() & Qt.ItemFlag.ItemIsEditable)

    def test_table_stays_visible_but_locked_during_run(self):
        page = self.page
        self.assertTrue(self._editable(0, 2))
        page._start()
        self.assertEqual(page._table.rowCount(), 2)
        self.assertEqual(len(page._file_paths), 2)
        self.assertEqual(page._table.item(0, 2).text(), "Hardcore")
        for row in range(2):
            for col in (0, 1, 2):
                self.assertFalse(self._editable(row, col), (row, col))
        self.assertFalse(self._editable(0, 3))  # Quelle war schon read-only
        self.assertTrue(page._table_locked)
        self.assertIn("gesperrt", page._status.text())

    def test_finished_rebuilds_editable_table(self):
        page = self.page
        page._start()
        page._on_finished({"total": 2, "detected": 2, "results": [
            {"filepath": "A - One.mp3", "artist": "A", "genre": "Hardcore", "source": "existing"},
            {"filepath": "B - Two.mp3", "artist": "B", "genre": "Uptempo", "source": "lastfm"},
        ]})
        self.assertFalse(page._table_locked)
        self.assertEqual(page._table.rowCount(), 2)
        for row in range(2):
            for col in (0, 1, 2):
                self.assertTrue(self._editable(row, col), (row, col))

    def test_error_unlocks_existing_rows(self):
        page = self.page
        page._start()
        page._on_error("kaputt")
        self.assertFalse(page._table_locked)
        self.assertEqual(page._table.rowCount(), 2)
        for row in range(2):
            for col in (0, 1, 2):
                self.assertTrue(self._editable(row, col), (row, col))

    def test_lock_toggle_triggers_no_saves_or_renames(self):
        page = self.page
        with mock.patch.object(page, "_save_genre") as save_g, \
             mock.patch.object(page, "_save_artist") as save_a, \
             mock.patch.object(page, "_rename_file") as ren:
            page._start()
            page._on_error("x")
        save_g.assert_not_called()
        save_a.assert_not_called()
        ren.assert_not_called()

    def test_partial_result_after_stop_keeps_unprocessed_rows(self):
        page = self.page
        page._start()
        page._on_finished({"total": 1, "detected": 1, "results": [
            {"filepath": "B - Two.mp3", "artist": "B", "genre": "Uptempo", "source": "lastfm"},
        ]})
        self.assertEqual(page._table.rowCount(), 2)
        self.assertEqual(len(page._file_paths), 2)
        row_a = page._table.row_for_key(0)
        row_b = page._table.row_for_key(1)
        self.assertEqual(page._table.item(row_a, 2).text(), "Hardcore")
        self.assertEqual(page._table.item(row_b, 2).text(), "Uptempo")
        self.assertEqual(page._table.item(row_b, 2).data(Qt.ItemDataRole.UserRole), "Uptempo")
        self.assertTrue(self._editable(row_a, 2))
        self.assertTrue(self._editable(row_b, 2))

    def test_renamed_file_result_updates_its_row_via_original_path(self):
        page = self.page
        page._start()
        page._on_finished({"total": 2, "detected": 2, "results": [
            {"filepath": "A - One (Mix).mp3", "original_path": "A - One.mp3",
             "artist": "A", "genre": "Hardcore", "source": "existing"},
        ]})
        self.assertEqual(page._table.rowCount(), 2)
        self.assertEqual(page._file_paths[0].name, "A - One (Mix).mp3")
        self.assertEqual(page._table.item(page._table.row_for_key(0), 0).text(), "A - One (Mix).mp3")

    def test_unknown_result_path_is_appended(self):
        page = self.page
        page._start()
        page._on_finished({"total": 3, "detected": 3, "results": [
            {"filepath": "C - Three.mp3", "artist": "C", "genre": "Techno", "source": "spotify_artist"},
        ]})
        self.assertEqual(page._table.rowCount(), 3)
        self.assertEqual(page._file_paths[2].name, "C - Three.mp3")
        self.assertTrue(self._editable(page._table.row_for_key(2), 2))

    def test_open_editor_is_closed_without_commit_on_start(self):
        page = self.page
        from PySide6.QtWidgets import QAbstractItemView, QLineEdit
        item = page._table.item(0, 2)
        page._table.setCurrentCell(0, 2)
        page._table.editItem(item)
        self.assertEqual(page._table.state(), QAbstractItemView.State.EditingState)
        editor = page._table.indexWidget(page._table.currentIndex())
        self.assertIsInstance(editor, QLineEdit)
        editor.setText("Hardstyle")
        with mock.patch.object(page, "_save_genre") as save_g:
            page._start()
            QApplication.processEvents()
        self.assertNotEqual(page._table.state(), QAbstractItemView.State.EditingState)
        self.assertEqual(page._table.item(0, 2).text(), "Hardcore")
        save_g.assert_not_called()

    def test_cell_change_while_locked_is_reverted_and_not_saved(self):
        page = self.page
        page._start()
        with mock.patch.object(page, "_save_genre") as save_g:
            page._table.item(0, 2).setText("Hardstyle")  # wie ein spaeter Editor-Commit
        save_g.assert_not_called()
        self.assertEqual(page._table.item(0, 2).text(), "Hardcore")
        self.assertTrue(any("gesperrt" in m for m in page._logged))

    def test_rebuild_while_locked_keeps_lock(self):
        page = self.page
        page._start()
        page._rebuild_table([("C - Three.mp3", "Techno", "C", None)])
        self.assertEqual(page._table.rowCount(), 1)
        self.assertFalse(self._editable(0, 2))


if __name__ == "__main__":
    unittest.main()
