"""GUI-Test (offscreen): der Genre-Tag-Write laeuft asynchron (QThreadPool),
NICHT synchron auf dem GUI-Thread.

Motivation: music_dir kann auf einem Cloud-Laufwerk liegen; ein synchroner ID3-Write
blockierte den GUI-Thread variabel und liess den Enter->naechste-Zelle-Fokus
im Genre-Editor 'aus dem Feld' springen. Diese Tests pruefen die Dispatch- und
Callback-Logik deterministisch (ohne echte Datei-I/O).

Lauf: QT_QPA_PLATFORM=offscreen py -m pytest tests/test_genre_async_save.py
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest import mock

try:
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import Qt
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
class GenreAsyncSaveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _make_page(self, rows):
        from musicautomate.gui.pages.genre_page import GenrePage
        page = GenrePage()
        page._populate_from_payload(rows)
        page._threadpool = _FakePool()  # kein echter Write
        return page

    def test_save_dispatches_off_thread_and_not_manual_yet(self):
        page = self._make_page([("a.mp3", "House", "A", None), ("b.mp3", "Techno", "B", None)])
        page._save_genre(1, page._file_paths[1], "hardstyle")
        # Genau ein async Write dispatched, GUI-Thread hat NICHT selbst geschrieben.
        self.assertEqual(len(page._threadpool.tasks), 1, "kein async Write dispatched")
        task = page._threadpool.tasks[0]
        self.assertEqual(task._kind, "genre")
        self.assertEqual(task._row, 1)
        self.assertEqual(task._filepath, str(page._file_paths[1]))
        # Dispatchter Genre == was capitalized in der Zelle steht.
        self.assertEqual(task._value, page._table.item(1, 2).text())
        # Quelle steht erst NACH erfolgreichem Write auf "manual".
        self.assertNotEqual(page._table.item(1, 3).text(), "manual")

    def test_written_success_sets_manual_and_updates_cache(self):
        page = self._make_page([("a.mp3", "House", "A", None)])
        fp = str(page._file_paths[0])
        page._on_tag_written(0, True, "Hardstyle", fp, "genre")
        self.assertEqual(page._table.item(0, 3).text(), "manual")
        self.assertEqual(page._table.item(0, 2).data(Qt.ItemDataRole.UserRole), "Hardstyle")

    def test_written_stale_row_is_ignored(self):
        page = self._make_page([("a.mp3", "House", "A", None)])
        src_before = page._table.item(0, 3).text()
        # Signal fuer eine andere Datei (Tabelle wurde 'zwischendurch' umgebaut).
        page._on_tag_written(0, True, "Hardstyle", r"C:\somewhere\else.mp3", "genre")
        self.assertEqual(page._table.item(0, 3).text(), src_before)

    def test_empty_genre_dispatches_clear_write_without_disk_read(self):
        """Seit 01.11.2026: leer bestaetigt = Genre ENTFERNEN (asynchroner
        Write mit Wert ""), kein Revert, kein Disk-Read auf dem GUI-Thread."""
        page = self._make_page([("a.mp3", "House", "A", None)])
        # Beweis, dass KEIN Disk-Read passiert: _read_genre_tag wuerde werfen.
        import musicautomate.core.genre_detector as gd

        def _boom(_fp):
            raise AssertionError("Disk-Read auf dem GUI-Thread!")

        # mock.patch.object statt manuellem Zuweisen/Restaurieren: der Zugriff
        # ueber die Klasse liefert die ROHE Funktion (ohne staticmethod-
        # Wrapper); sie zurueckzuschreiben machte _read_genre_tag zur
        # Instanzmethode und liess spaetere detect()-Tests still auf
        # source='none' fallen (Suite-Reihenfolge-Flake, 05.09.2026).
        with mock.patch.object(gd.GenreDetector, "_read_genre_tag", staticmethod(_boom)):
            page._save_genre(0, page._file_paths[0], "")
        tasks = page._threadpool.tasks
        self.assertEqual(len(tasks), 1)
        self.assertEqual((tasks[0]._kind, tasks[0]._value), ("genre", ""))
        # Der alte Wert bleibt im Cache, bis der Write zurueck ist (Fehlschlag
        # -> Revert auf "House").
        self.assertEqual(page._table.item(0, 2).data(Qt.ItemDataRole.UserRole), "House")

    # ---- Umbenennen (Spalte Datei) laeuft ebenfalls off-thread ----

    def _set_name_cell(self, page, row, text):
        # Namen setzen ohne cellChanged->_rename_file erneut auszuloesen.
        page._populating = True
        page._table.item(row, 0).setText(text)
        page._populating = False

    def test_rename_dispatches_off_thread(self):
        from musicautomate.gui.pages.genre_page import _FileRenameTask
        page = self._make_page([("a.mp3", "House", "A", None)])
        old = page._file_paths[0]
        self._set_name_cell(page, 0, "b.mp3")
        page._rename_file(0, old)
        self.assertEqual(len(page._threadpool.tasks), 1, "keine async Umbenennung dispatched")
        task = page._threadpool.tasks[0]
        self.assertIsInstance(task, _FileRenameTask)
        self.assertEqual(task._row, 0)
        self.assertEqual(task._old_path, str(old))
        self.assertTrue(task._new_path.endswith("b.mp3"))
        # _file_paths noch NICHT umgebogen (erst nach dem Signal).
        self.assertEqual(page._file_paths[0], old)

    def test_on_file_renamed_ok_updates_path_and_display(self):
        page = self._make_page([("a.mp3", "House", "A", None)])
        old = str(page._file_paths[0])
        new = str(page._file_paths[0].parent / "b.mp3")
        self._set_name_cell(page, 0, "b.mp3")
        page._on_file_renamed(0, "ok", old, new, "")
        self.assertEqual(str(page._file_paths[0]), new)
        self.assertEqual(page._table.item(0, 0).text(), "b.mp3")

    def test_on_file_renamed_collision_reverts(self):
        page = self._make_page([("a.mp3", "House", "A", None)])
        old = str(page._file_paths[0])
        new = str(page._file_paths[0].parent / "b.mp3")
        self._set_name_cell(page, 0, "b.mp3")  # optimistisch angezeigt
        page._on_file_renamed(0, "collision", old, new, "")
        self.assertEqual(page._table.item(0, 0).text(), "a.mp3")  # zurueckgesetzt
        self.assertEqual(str(page._file_paths[0]), old)

    def test_on_file_renamed_stale_row_ignored(self):
        page = self._make_page([("a.mp3", "House", "A", None)])
        page._on_file_renamed(0, "ok", r"C:\other\wrong.mp3", r"C:\other\new.mp3", "")
        self.assertEqual(page._table.item(0, 0).text(), "a.mp3")  # unveraendert


if __name__ == "__main__":
    unittest.main()
