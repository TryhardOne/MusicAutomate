"""GUI-Test (offscreen): Artist-Edit im Genre-Modul benennt die Datei mit um.

Seit der Genre-Scan Artist/Titel aus dem Dateinamen in die Tags schreibt
(Dateiname = Wahrheit), wuerde ein reiner Tag-Edit beim naechsten Scan wieder
ueberschrieben. Darum aendert der Artist-Edit jetzt AUCH den Artist-Teil des
Dateinamens ('Old - Title (Mix).mp3' -> 'New - Title (Mix).mp3'); der
Tag-Write wird wie bei jedem Rename zurueckgestellt. Nach erfolgreichem
Rename zieht ein 'sync'-Task Artist/Titel aus dem NEUEN Namen in die Tags
(deckt den Artist-Write ab; Genre-Writes werden weiterhin dispatcht).
Scheitert der Rename (Kollision/Fehler), wird der Artist-Write verworfen und
die Zelle zurueckgesetzt.

Weitere Regeln (Review 05.09.2026):
  * Case-only-Aenderung ('old' -> 'Old') MUSS umbenennen — pathlib vergleicht
    auf Windows case-insensitiv, darum str-Vergleich in _rename_file.
  * Ein Artist mit ' - ' wird abgelehnt (Trenner ist im Schema reserviert).
  * Waehrend ein Rename der Zeile laeuft, werden weitere Renames (Artist- oder
    Dateinamen-Edit) abgelehnt statt mit veraltetem Pfad losgeschickt.
  * Ein Watcher-Rescan waehrend eines laufenden Renames wird geparkt und nach
    dem letzten Rename angewendet — ein sofortiger Rebuild verwuerfe die
    zurueckgestellten Writes.
  * Dateien ohne ' - '-Schema: nur Tag-Write wie bisher (kein Rename).

Lauf: QT_QPA_PLATFORM=offscreen py -m pytest tests/test_genre_artist_rename.py
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from pathlib import Path

try:
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import Qt
    import shiboken6
    _QT_OK = True
except Exception:
    _QT_OK = False


class _FakePool:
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
        page._threadpool = _FakePool()
        page._logged = []
        page._log = lambda msg: page._logged.append(msg)
        # Widget deterministisch auf dem GUI-Thread zerstoeren — sonst raeumt
        # der zyklische GC es spaeter evtl. auf einem Worker-Thread ab (Qt-Abort).
        self.addCleanup(self._dispose, page)
        return page

    @staticmethod
    def _dispose(page):
        try:
            page.setParent(None)
            shiboken6.delete(page)
        except Exception:
            pass

    @staticmethod
    def _set_cell(page, row, col, text):
        # Zelle setzen ohne cellChanged->Save auszuloesen (wie ein Editor-Commit,
        # dessen Save-Aufruf der Test dann explizit macht).
        page._populating = True
        page._table.item(row, col).setText(text)
        page._populating = False

    @staticmethod
    def _renames(page):
        from musicautomate.gui.pages.genre_page import _FileRenameTask
        return [t for t in page._threadpool.tasks if isinstance(t, _FileRenameTask)]

    @staticmethod
    def _tag_writes(page):
        from musicautomate.gui.pages.genre_page import _TagWriteTask
        return [t for t in page._threadpool.tasks if isinstance(t, _TagWriteTask)]

    def _edit_artist(self, page, row, value):
        """Simuliert den Editor-Commit: Zelle traegt den neuen Wert, dann Save."""
        self._set_cell(page, row, 1, value)
        page._save_artist(row, page._file_paths[page._row_data_index(row)], value)


class ArtistEditRenamesFileTests(_PageTestBase):
    def test_artist_edit_renames_file_and_defers_tag_write(self):
        page = self._make_page([("Old - Title (Extended Mix).mp3", "Hardcore", "Old", None)])
        self._edit_artist(page, 0, "New")

        renames = self._renames(page)
        self.assertEqual(len(renames), 1, "Rename muss dispatcht werden")
        self.assertEqual(Path(renames[0]._new_path).name, "New - Title (Extended Mix).mp3")
        self.assertEqual(Path(renames[0]._old_path).name, "Old - Title (Extended Mix).mp3")
        # Tag-Write NICHT sofort (alter Pfad) — zurueckgestellt bis zum Rename.
        self.assertEqual(self._tag_writes(page), [])
        self.assertEqual(page._deferred_tag_writes.get((0, "artist")), "New")
        # Dateinamen-Zelle zeigt optimistisch den neuen Namen.
        self.assertEqual(page._table.item(0, 0).text(), "New - Title (Extended Mix).mp3")

    def test_multi_artist_and_second_separator_keep_title_part(self):
        # Split am ERSTEN ' - ': der Titel-Teil darf ein weiteres ' - ' enthalten.
        page = self._make_page([("A, B - Comeback - Rein (NL) Remix.mp3", "Techno", "A, B", None)])
        self._edit_artist(page, 0, "A, B, C")
        renames = self._renames(page)
        self.assertEqual(len(renames), 1)
        self.assertEqual(Path(renames[0]._new_path).name, "A, B, C - Comeback - Rein (NL) Remix.mp3")

    def test_case_only_artist_edit_still_renames(self):
        # pathlib vergleicht auf Windows case-insensitiv — der Rename darf
        # trotzdem nicht als 'kein Namenswechsel' verschluckt werden.
        page = self._make_page([("old - Title.mp3", "Hardcore", "old", None)])
        self._edit_artist(page, 0, "Old")
        renames = self._renames(page)
        self.assertEqual(len(renames), 1)
        self.assertEqual(Path(renames[0]._new_path).name, "Old - Title.mp3")
        self.assertTrue(renames[0]._case_only)
        self.assertEqual(self._tag_writes(page), [], "kein Write mit altem Pfad")

    def test_after_rename_ok_sync_task_replaces_deferred_artist_write(self):
        page = self._make_page([("Old - Title.mp3", "Hardcore", "Old", None)])
        self._edit_artist(page, 0, "New")
        rename = self._renames(page)[0]
        page._on_file_renamed(0, "ok", rename._old_path, rename._new_path, "")
        writes = self._tag_writes(page)
        self.assertEqual([w._kind for w in writes], ["sync"])
        self.assertEqual(Path(writes[0]._filepath).name, "New - Title.mp3")
        self.assertEqual(page._file_paths[0].name, "New - Title.mp3")
        self.assertNotIn((0, "artist"), page._deferred_tag_writes)

    def test_after_rename_ok_deferred_genre_write_follows_sync(self):
        page = self._make_page([("Old - Title.mp3", "Hardcore", "Old", None)])
        self._edit_artist(page, 0, "New")
        page._save_genre(0, page._file_paths[0], "Uptempo")
        rename = self._renames(page)[0]
        page._on_file_renamed(0, "ok", rename._old_path, rename._new_path, "")
        writes = self._tag_writes(page)
        self.assertEqual([(w._kind, w._value) for w in writes], [("sync", ""), ("genre", "Uptempo")])
        self.assertTrue(all(Path(w._filepath).name == "New - Title.mp3" for w in writes))

    def test_filename_rename_without_schema_keeps_deferred_artist_write(self):
        # Neuer Name ohne ' - ': kein Sync moeglich — der waehrend des Renames
        # getippte Artist darf NICHT verloren gehen.
        page = self._make_page([("track.mp3", "Hardcore", "Old", None)])
        self._set_cell(page, 0, 0, "song.mp3")
        page._rename_file(0, page._file_paths[0])
        self.assertEqual(len(self._renames(page)), 1)
        self._edit_artist(page, 0, "New")
        self.assertEqual(page._deferred_tag_writes.get((0, "artist")), "New")
        rename = self._renames(page)[0]
        page._on_file_renamed(0, "ok", rename._old_path, rename._new_path, "")
        writes = self._tag_writes(page)
        self.assertEqual([(w._kind, w._value) for w in writes], [("artist", "New")])
        self.assertEqual(Path(writes[0]._filepath).name, "song.mp3")

    def test_filename_rename_with_schema_dispatches_sync(self):
        # Reiner Dateinamen-Edit: Tags muessen dem neuen Namen folgen, sonst
        # kopiert der Export einen veralteten Titel-Tag 1:1 in die Library.
        page = self._make_page([("Artist - Titel (Extended Mix).mp3", "Techno", "Artist", None)])
        self._set_cell(page, 0, 0, "Artist - Titel (Extended Remix).mp3")
        page._rename_file(0, page._file_paths[0])
        rename = self._renames(page)[0]
        page._on_file_renamed(0, "ok", rename._old_path, rename._new_path, "")
        writes = self._tag_writes(page)
        self.assertEqual([w._kind for w in writes], ["sync"])
        self.assertEqual(Path(writes[0]._filepath).name, "Artist - Titel (Extended Remix).mp3")

    def test_sync_written_updates_artist_cell_and_cache(self):
        page = self._make_page([("Old - Title.mp3", "Hardcore", "Old", None)])
        self._edit_artist(page, 0, "New")
        rename = self._renames(page)[0]
        page._on_file_renamed(0, "ok", rename._old_path, rename._new_path, "")
        page._on_tag_written(0, True, "", str(page._file_paths[0]), "sync")
        self.assertEqual(page._table.item(0, 1).text(), "New")
        self.assertEqual(page._table.item(0, 1).data(Qt.ItemDataRole.UserRole), "New")
        self.assertTrue(any("New - Title.mp3" in m for m in page._logged))

    def test_sync_failure_is_logged(self):
        page = self._make_page([("New - Title.mp3", "Hardcore", "Old", None)])
        page._on_tag_written(0, False, "", str(page._file_paths[0]), "sync")
        self.assertTrue(any("fehlgeschlagen" in m for m in page._logged))

    def test_rename_collision_drops_artist_write_and_reverts_cell(self):
        page = self._make_page([("Old - Title.mp3", "Hardcore", "Old", None)])
        self._edit_artist(page, 0, "New")
        self.assertEqual(page._table.item(0, 1).text(), "New")
        rename = self._renames(page)[0]
        page._on_file_renamed(0, "collision", rename._old_path, rename._new_path, "")
        # Kein Tag-Write mit dem alten Pfad — der naechste Scan wuerde ihn
        # ohnehin wieder auf den Dateinamen zuruecksetzen.
        self.assertEqual(self._tag_writes(page), [])
        self.assertEqual(page._table.item(0, 1).text(), "Old")
        self.assertEqual(page._table.item(0, 0).text(), "Old - Title.mp3")
        self.assertNotIn((0, "artist"), page._deferred_tag_writes)

    def test_rename_error_drops_artist_write_and_reverts_cell(self):
        page = self._make_page([("Old - Title.mp3", "Hardcore", "Old", None)])
        self._edit_artist(page, 0, "New")
        rename = self._renames(page)[0]
        page._on_file_renamed(0, "error", rename._old_path, rename._new_path, "Permission denied")
        self.assertEqual(self._tag_writes(page), [])
        self.assertEqual(page._table.item(0, 1).text(), "Old")

    def test_genre_write_deferred_during_artist_rename_survives_failure(self):
        # Nur der ARTIST-Write haengt am Rename — ein parallel getippter
        # Genre-Wert muss trotz gescheitertem Rename noch geschrieben werden.
        page = self._make_page([("Old - Title.mp3", "Hardcore", "Old", None)])
        self._edit_artist(page, 0, "New")
        page._save_genre(0, page._file_paths[0], "Uptempo")
        rename = self._renames(page)[0]
        page._on_file_renamed(0, "collision", rename._old_path, rename._new_path, "")
        writes = self._tag_writes(page)
        self.assertEqual([(w._kind, w._value) for w in writes], [("genre", "Uptempo")])
        self.assertEqual(Path(writes[0]._filepath).name, "Old - Title.mp3")


class ArtistEditRejectionTests(_PageTestBase):
    def test_artist_with_separator_is_rejected(self):
        page = self._make_page([("Old - Title.mp3", "Hardcore", "Old", None)])
        self._edit_artist(page, 0, "A - B")
        self.assertEqual(self._renames(page), [])
        self.assertEqual(self._tag_writes(page), [])
        self.assertEqual(page._table.item(0, 1).text(), "Old")
        self.assertEqual(page._table.item(0, 0).text(), "Old - Title.mp3")
        self.assertTrue(any(" - " in m and "Artist" in m for m in page._logged))

    def test_artist_ending_with_dash_is_rejected(self):
        # 'A -' + ' - Title' ergaebe 'A -  - Title'... bzw. je nach Strip einen
        # Namen, der beim naechsten Scan anders gesplittet wird — Round-Trip-Check.
        page = self._make_page([("Old - Title.mp3", "Hardcore", "Old", None)])
        self._edit_artist(page, 0, "A -")
        self.assertEqual(self._renames(page), [])
        self.assertEqual(self._tag_writes(page), [])
        self.assertEqual(page._table.item(0, 1).text(), "Old")

    def test_invalid_filename_chars_in_artist_revert_without_write(self):
        page = self._make_page([("Old - Title.mp3", "Hardcore", "Old", None)])
        self._edit_artist(page, 0, "Ne/w")
        self.assertEqual(self._renames(page), [])
        self.assertEqual(self._tag_writes(page), [])
        self.assertEqual(page._table.item(0, 1).text(), "Old")
        self.assertEqual(page._table.item(0, 0).text(), "Old - Title.mp3")

    def test_second_artist_edit_while_rename_in_flight_is_rejected(self):
        page = self._make_page([("Old - Title.mp3", "Hardcore", "Old", None)])
        self._edit_artist(page, 0, "New")
        self._edit_artist(page, 0, "Newer")
        self.assertEqual(len(self._renames(page)), 1, "kein zweiter Rename mit veraltetem Pfad")
        self.assertEqual(self._tag_writes(page), [])
        self.assertEqual(page._deferred_tag_writes.get((0, "artist")), "New")
        self.assertEqual(page._table.item(0, 1).text(), "Old")
        self.assertTrue(any("warten" in m for m in page._logged))

    def test_filename_edit_while_rename_in_flight_is_rejected(self):
        page = self._make_page([("Old - Title.mp3", "Hardcore", "Old", None)])
        self._edit_artist(page, 0, "New")
        self._set_cell(page, 0, 0, "Z - Q.mp3")
        page._rename_file(0, page._file_paths[0])
        self.assertEqual(len(self._renames(page)), 1)
        self.assertEqual(page._table.item(0, 0).text(), "Old - Title.mp3")
        self.assertTrue(any("warten" in m for m in page._logged))


class RescanParkedDuringRenameTests(_PageTestBase):
    def test_payload_is_parked_while_rename_in_flight_and_rescanned_after(self):
        from musicautomate.gui.pages.genre_page import _NO_PENDING
        page = self._make_page([("Old - Title.mp3", "Hardcore", "Old", None)])
        self._edit_artist(page, 0, "New")
        # Rescan-Schnappschuss von VOR dem Rename trifft ein, waehrend er laeuft.
        page._populate_from_payload([("Old - Title.mp3", "Hardcore", "Old", None)])
        # Nicht neu gebaut: Datenindex/Deferred-Write bleiben erhalten.
        self.assertEqual(page._file_paths[0].name, "Old - Title.mp3")
        self.assertEqual(page._deferred_tag_writes.get((0, "artist")), "New")
        self.assertEqual(page._table.item(0, 0).text(), "New - Title.mp3")
        self.assertTrue(page._renames_in_flight)
        rename = self._renames(page)[0]
        page._dirty = False
        page._on_file_renamed(0, "ok", rename._old_path, rename._new_path, "")
        # Der veraltete Schnappschuss wird NICHT angewendet (er wuerde den alten
        # Namen zurueckrollen) — stattdessen frischer Scan ueber den Watcher-Pfad.
        self.assertIs(page._pending_payload, _NO_PENDING)
        self.assertFalse(page._pending_apply_timer.isActive())
        self.assertTrue(page._dirty, "frischer Rescan muss angefordert werden")
        self.assertEqual(page._file_paths[0].name, "New - Title.mp3")
        self.assertEqual(page._table.item(0, 0).text(), "New - Title.mp3")

    def test_scan_start_is_refused_while_rename_in_flight(self):
        page = self._make_page([("Old - Title.mp3", "Hardcore", "Old", None)])
        self._edit_artist(page, 0, "New")
        page._start()
        self.assertIsNone(page._worker, "kein Scan waehrend eines laufenden Renames")
        self.assertTrue(any("Scan nicht gestartet" in m for m in page._logged))
        # Bookkeeping unangetastet — der Rename-Callback findet seine Zeile noch.
        self.assertTrue(page._renames_in_flight)
        self.assertEqual(page._deferred_tag_writes.get((0, "artist")), "New")


class ArtistEditWithoutRenameTests(_PageTestBase):
    def test_no_schema_only_writes_tag(self):
        page = self._make_page([("track.mp3", "Hardcore", "Old", None)])
        self._edit_artist(page, 0, "New")
        self.assertEqual(self._renames(page), [])
        writes = self._tag_writes(page)
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0]._value, "New")
        self.assertEqual(page._table.item(0, 0).text(), "track.mp3")

    def test_same_artist_as_filename_only_writes_tag(self):
        page = self._make_page([("Old - Title.mp3", "Hardcore", None, None)])
        self._edit_artist(page, 0, "Old")
        self.assertEqual(self._renames(page), [])
        self.assertEqual(len(self._tag_writes(page)), 1)


if __name__ == "__main__":
    unittest.main()
