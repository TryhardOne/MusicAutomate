"""Fixes der Artist-Spalte (GUI-Tests offscreen + Detector-I/O).

Abgedeckte Fehler:
1. Tag-Writes/Renames einer Page laufen auf einem EIGENEN QThreadPool mit
   maxThreadCount=1 — parallele Read-Modify-Writes desselben ID3-Tags
   verloren sonst Frames (Lost Update, 30/30 reproduziert). Der Pool haengt
   als Kind VOR den Signal-Traegern an der Page, damit sein Destruktor beim
   Page-Abbau wartet, solange die Signale noch leben.
2. ok=False in _on_tag_written revertiert die Zelle aus dem UserRole-Cache
   (vorher blieb der NICHT gespeicherte Wert stehen).
3. Ein Tag-Write, dessen Zeile gerade umbenannt wird, wird bis zum
   Rename-Callback zurueckgestellt und dann mit dem aktuellen Pfad dispatcht.
4. _on_cell_changed schreibt den getrimmten Wert in die Zelle zurueck
   (sonst haelt der naechste Rescan " X" != "X" fuer eine Aenderung).
5. Der Enter-Sprung adressiert die Zielzeile ueber Row-Key + Pfad statt
   ueber die Ansichts-Zeile — nach einem Rebuild landet er nicht auf einer
   fremden Datei.
6. run() der Pool-Tasks wirft nicht, wenn der Signal-Traeger schon
   zerstoert ist (Sprachwechsel/App-Ende waehrend eines Cloud-Writes).
7. Die neuen Artist-Logstrings haben EN-Uebersetzungen.

Lauf: QT_QPA_PLATFORM=offscreen py -m pytest tests/test_genre_artist_review_fixes.py
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

try:
    from PySide6.QtWidgets import QApplication, QAbstractItemView
    from PySide6.QtCore import Qt, QThreadPool
    _QT_OK = True
except Exception:
    _QT_OK = False

try:
    import shiboken6
    _SHIBOKEN_OK = hasattr(shiboken6, "delete")
except Exception:
    _SHIBOKEN_OK = False


class _FakePool:
    def __init__(self):
        self.tasks = []

    def start(self, task):
        self.tasks.append(task)


def _make_tagged_mp3(dirpath: Path, artist: str, genre: str) -> Path:
    import mutagen.id3
    p = dirpath / "track.mp3"
    p.write_bytes(b"")
    tags = mutagen.id3.ID3()
    tags["TPE1"] = mutagen.id3.TPE1(encoding=3, text=[artist])
    tags["TCON"] = mutagen.id3.TCON(encoding=3, text=[genre])
    tags.save(str(p), v2_version=3)
    return p


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class _PageTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _make_page(self, rows):
        from musicautomate.gui.pages.genre_page import GenrePage
        page = GenrePage()
        page._populate_from_payload(rows)
        page._threadpool = _FakePool()
        return page

    def _set_cell(self, page, row, col, text):
        page._populating = True
        page._table.item(row, col).setText(text)
        page._populating = False


class SerializedPoolTests(_PageTestBase):
    def test_page_uses_own_single_thread_pool(self):
        from musicautomate.gui.pages.genre_page import GenrePage
        page = GenrePage()
        self.assertIsNot(page._threadpool, QThreadPool.globalInstance(),
                         "Tag-Writes duerfen nicht auf dem globalen Pool laufen")
        self.assertEqual(page._threadpool.maxThreadCount(), 1,
                         "Datei-Ops muessen serialisiert sein (Lost-Update-Race)")
        self.assertIs(page._threadpool.parent(), page)

    def test_pool_is_created_before_signal_carriers(self):
        # QObject zerstoert Kinder in Einfuegereihenfolge: der Pool-Destruktor
        # (waitForDone) muss laufen, SOLANGE die Signal-Traeger noch leben.
        from musicautomate.gui.pages.genre_page import GenrePage
        page = GenrePage()
        children = page.children()
        self.assertLess(children.index(page._threadpool),
                        children.index(page._write_signals))
        self.assertLess(children.index(page._threadpool),
                        children.index(page._rename_signals))

    def test_artist_and_genre_write_same_file_both_survive(self):
        # Der 30/30-Repro: zwei Tag-Writes auf dieselbe Datei.
        # Seriell ausgefuehrt muessen BEIDE Frames auf der Platte landen.
        import mutagen.id3
        from musicautomate.gui.pages.genre_page import GenrePage, _TagWriteTask
        with tempfile.TemporaryDirectory() as tmp:
            p = _make_tagged_mp3(Path(tmp), "ALT_ARTIST", "ALT_GENRE")
            page = GenrePage()  # echter Pool
            page._threadpool.start(
                _TagWriteTask(0, str(p), "NEU_ARTIST", "artist", page._write_signals)
            )
            page._threadpool.start(
                _TagWriteTask(0, str(p), "NEU_GENRE", "genre", page._write_signals)
            )
            self.assertTrue(page._threadpool.waitForDone(10000))
            tags = mutagen.id3.ID3(str(p))
            self.assertEqual(str(tags.get("TPE1")), "NEU_ARTIST",
                             "Artist-Write vom parallelen Genre-Write ueberschrieben")
            self.assertEqual(str(tags.get("TCON")), "NEU_GENRE",
                             "Genre-Write vom parallelen Artist-Write ueberschrieben")
        self.app.processEvents()  # queued written-Signale abraeumen


class FailedWriteRevertTests(_PageTestBase):
    def test_failed_artist_write_reverts_cell_from_cache(self):
        page = self._make_page([("a.mp3", "Hardcore", "Angerfist", None)])
        self._set_cell(page, 0, 1, "Miss K8")
        page._on_tag_written(0, False, "Miss K8", str(page._file_paths[0]), "artist")
        self.assertEqual(page._table.item(0, 1).text(), "Angerfist",
                         "fehlgeschlagener Write muss die Zelle zuruecksetzen")

    def test_failed_genre_write_reverts_cell_from_cache(self):
        page = self._make_page([("a.mp3", "Hardcore", "Angerfist", None)])
        self._set_cell(page, 0, 2, "Uptempo")
        page._on_tag_written(0, False, "Uptempo", str(page._file_paths[0]), "genre")
        self.assertEqual(page._table.item(0, 2).text(), "Hardcore")
        self.assertNotEqual(page._table.item(0, 3).text(), "manual")

    def test_failed_write_for_stale_row_is_still_logged(self):
        page = self._make_page([("a.mp3", "Hardcore", "Angerfist", None)])
        logs = []
        page._log = lambda msg: logs.append(msg)
        page._on_tag_written(0, False, "X", r"C:\somewhere\else.mp3", "artist")
        self.assertTrue(logs, "Fehlschlag einer veralteten Zeile wurde verschluckt")


class RenameInFlightDeferTests(_PageTestBase):
    def _start_rename(self, page, row, new_name):
        old = page._file_paths[row]
        self._set_cell(page, row, 0, new_name)
        page._rename_file(row, old)
        return old

    def test_tag_write_during_rename_is_deferred(self):
        from musicautomate.gui.pages.genre_page import _FileRenameTask
        page = self._make_page([("a.mp3", "Hardcore", "Angerfist", None)])
        self._start_rename(page, 0, "b.mp3")
        self.assertEqual(len(page._threadpool.tasks), 1)
        self.assertIsInstance(page._threadpool.tasks[0], _FileRenameTask)
        page._save_artist(0, page._file_paths[0], "Miss K8")
        self.assertEqual(len(page._threadpool.tasks), 1,
                         "Tag-Write haette bis zum Rename-Ende warten muessen")

    def test_deferred_write_dispatches_with_new_path_after_rename_ok(self):
        from musicautomate.gui.pages.genre_page import _TagWriteTask
        page = self._make_page([("a.mp3", "Hardcore", "Angerfist", None)])
        old = self._start_rename(page, 0, "b.mp3")
        new = str(old.parent / "b.mp3")
        page._save_artist(0, page._file_paths[0], "Miss K8")
        page._on_file_renamed(0, "ok", str(old), new, "")
        self.assertEqual(len(page._threadpool.tasks), 2)
        task = page._threadpool.tasks[1]
        self.assertIsInstance(task, _TagWriteTask)
        self.assertEqual(task._kind, "artist")
        self.assertEqual(task._value, "Miss K8")
        self.assertEqual(task._filepath, new,
                         "zurueckgestellter Write muss den NEUEN Pfad nutzen")

    def test_deferred_write_dispatches_with_old_path_after_collision(self):
        from musicautomate.gui.pages.genre_page import _TagWriteTask
        page = self._make_page([("a.mp3", "Hardcore", "Angerfist", None)])
        old = self._start_rename(page, 0, "b.mp3")
        new = str(old.parent / "b.mp3")
        page._save_artist(0, page._file_paths[0], "Miss K8")
        page._on_file_renamed(0, "collision", str(old), new, "")
        self.assertEqual(len(page._threadpool.tasks), 2)
        task = page._threadpool.tasks[1]
        self.assertIsInstance(task, _TagWriteTask)
        self.assertEqual(task._filepath, str(old),
                         "bei Kollision existiert weiterhin der alte Pfad")


class StripWriteBackTests(_PageTestBase):
    def test_artist_cell_text_is_stripped_on_commit(self):
        page = self._make_page([("a.mp3", "Hardcore", "Angerfist", None)])
        self._set_cell(page, 0, 1, "  Miss K8  ")
        page._on_cell_changed(0, 1)
        self.assertEqual(page._table.item(0, 1).text(), "Miss K8",
                         "Zelle muss den getrimmten Wert zeigen (Rescan-Match)")
        self.assertEqual(page._threadpool.tasks[0]._value, "Miss K8")

    def test_genre_cell_text_is_stripped_on_commit(self):
        page = self._make_page([("a.mp3", "Hardcore", "Angerfist", None)])
        self._set_cell(page, 0, 2, "  Uptempo  ")
        page._on_cell_changed(0, 2)
        self.assertEqual(page._table.item(0, 2).text(), "Uptempo")
        self.assertEqual(page._threadpool.tasks[0]._value, "Uptempo")


class EnterAdvanceRebuildSafetyTests(_PageTestBase):
    def test_advance_after_rebuild_does_not_open_editor_on_foreign_row(self):
        page = self._make_page([
            ("C:/music/b.mp3", "GB", "AB", None),
            ("C:/music/a.mp3", "GA", "AA", None),
        ])
        # Enter in Zeile 0 (a.mp3): Ziel ist Ansichts-Zeile 1 = b.mp3 (Key 0).
        page._on_tag_enter(0, 1)
        # Bevor der singleShot feuert, baut ein Rescan die Tabelle um —
        # Key 0 zeigt jetzt eine ANDERE Datei.
        page._populate_from_payload([
            ("C:/music/c.mp3", "GC", "AC", None),
            ("C:/music/a.mp3", "GA", "AA", None),
        ])
        self.app.processEvents()
        self.app.processEvents()
        self.assertNotEqual(page._table.state(),
                            QAbstractItemView.State.EditingState,
                            "Editor haette nach dem Rebuild NICHT auf einer "
                            "fremden Zeile oeffnen duerfen")


@unittest.skipUnless(_QT_OK and _SHIBOKEN_OK, "PySide6/shiboken6 nicht verfuegbar")
class EmitAfterDeleteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_tag_write_task_survives_deleted_signal_carrier(self):
        from musicautomate.gui.pages.genre_page import _TagWriteSignals, _TagWriteTask
        with tempfile.TemporaryDirectory() as tmp:
            p = _make_tagged_mp3(Path(tmp), "A", "G")
            signals = _TagWriteSignals()
            task = _TagWriteTask(0, str(p), "Neu", "artist", signals)
            shiboken6.delete(signals)
            task.run()  # darf keine RuntimeError aus run() herauslassen

    def test_rename_task_survives_deleted_signal_carrier(self):
        from musicautomate.gui.pages.genre_page import _FileRenameSignals, _FileRenameTask
        with tempfile.TemporaryDirectory() as tmp:
            old = Path(tmp) / "a.mp3"
            old.write_bytes(b"x")
            new = Path(tmp) / "b.mp3"
            signals = _FileRenameSignals()
            task = _FileRenameTask(0, str(old), str(new), False, signals)
            shiboken6.delete(signals)
            task.run()  # darf keine RuntimeError aus run() herauslassen


class ArtistI18nTests(unittest.TestCase):
    def test_artist_log_strings_have_english_mappings(self):
        from musicautomate.core import i18n
        i18n.set_language("en")
        try:
            self.assertEqual(
                i18n.t("Artist darf nicht leer sein."),
                "Artist must not be empty.",
            )
            self.assertEqual(
                i18n.t("Artist gespeichert: {name} -> {artist}"),
                "Artist saved: {name} -> {artist}",
            )
            self.assertEqual(
                i18n.t("Artist speichern fehlgeschlagen: {name}"),
                "Failed to save artist: {name}",
            )
            self.assertEqual(
                i18n.t("  Warnung: Artist-Tag konnte nicht geschrieben werden: {err}"),
                "  Warning: could not write artist tag: {err}",
            )
        finally:
            i18n.set_language("de")


if __name__ == "__main__":
    unittest.main()
