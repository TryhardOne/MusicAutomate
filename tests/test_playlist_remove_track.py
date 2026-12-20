"""Playlist-Ansicht zieht live nach (2026-09-09): der Downloader entfernt
jeden Track sofort nach dem Download aus der Spotify-Playlist und meldet
das per DownloadWorker.track_removed — PlaylistTable/PlaylistTiles nehmen
die Zeile/Kachel per remove_track() aus der Ansicht.

Lauf: py -m pytest tests/test_playlist_remove_track.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest import mock

try:
    from PySide6.QtWidgets import QApplication
    _QT_OK = True
except Exception:
    _QT_OK = False


TRACKS = [
    {"id": "idA", "title": "Alpha - Extended Mix", "artist": "ArtistA", "duration_ms": 200_000, "cover_url": "http://c/a"},
    {"id": "idB", "title": "Beta", "artist": "ArtistB", "duration_ms": 180_000, "cover_url": "http://c/b"},
    {"id": "idA", "title": "Alpha - Extended Mix", "artist": "ArtistA", "duration_ms": 200_000, "cover_url": "http://c/a"},
    {"id": "idC", "title": "Gamma", "artist": "ArtistC", "duration_ms": 100_000, "cover_url": None},
]


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class PlaylistTableRemoveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _table(self):
        from musicautomate.gui.widgets.playlist_table import PlaylistTable
        table = PlaylistTable()
        # Cover-Downloads nicht wirklich starten.
        table._pool.start = lambda runnable: None
        table.set_tracks(TRACKS)
        return table

    def _titles(self, table):
        return [table.item(r, table.COL_TITLE).text() for r in range(table.rowCount())]

    def test_removes_single_row_and_keeps_others(self):
        table = self._table()
        self.assertEqual(table.remove_track("idB"), 1)
        self.assertEqual(self._titles(table), ["Alpha", "Alpha", "Gamma"])
        self.assertNotIn("idB", table._row_by_id)

    def test_removes_all_occurrences_of_duplicate_track(self):
        table = self._table()
        self.assertEqual(table.remove_track("idA"), 2)
        self.assertEqual(self._titles(table), ["Beta", "Gamma"])

    def test_unknown_id_is_noop(self):
        table = self._table()
        self.assertEqual(table.remove_track("nope"), 0)
        self.assertEqual(table.remove_track(""), 0)
        self.assertEqual(table.rowCount(), 4)

    def test_empty_id_does_not_remove_idless_rows(self):
        # Lokale Dateien (Finder) haben keine Spotify-ID — remove_track("")
        # darf sie nicht kollektiv rauswerfen.
        from musicautomate.gui.widgets.playlist_table import PlaylistTable
        table = PlaylistTable()
        table._pool.start = lambda runnable: None
        table.set_tracks([{"id": "", "title": "Local", "artist": "X"},
                          {"title": "NoId", "artist": "Y"},
                          {"id": "idZ", "title": "Zed", "artist": "Z"}])
        self.assertEqual(table.remove_track(""), 0)
        self.assertEqual(table.remove_track(None), 0)
        self.assertEqual(table.rowCount(), 3)
        self.assertEqual(table.remove_track("idZ"), 1)
        self.assertEqual(table.rowCount(), 2)

    def test_remove_is_sort_safe(self):
        table = self._table()
        # User sortiert waehrend des Laufs nach Titel absteigend.
        from PySide6.QtCore import Qt
        table.sortItems(table.COL_TITLE, Qt.SortOrder.DescendingOrder)
        self.assertEqual(self._titles(table)[0], "Gamma")
        self.assertEqual(table.remove_track("idC"), 1)
        self.assertEqual(self._titles(table), ["Beta", "Alpha", "Alpha"])
        # Uebrige Zeilen behalten ihre Row-Keys (Cover-Callbacks finden sie).
        self.assertEqual(sorted(table.row_key(r) for r in range(table.rowCount())), [0, 1, 2])

    def test_pending_cover_for_removed_row_is_harmless(self):
        table = self._table()
        table.remove_track("idB")
        # Cover fuer die entfernte Zeile kommt spaeter an: kein Crash, kein
        # Fehl-Update einer anderen Zeile.
        from PySide6.QtGui import QPixmap, QColor
        pix = QPixmap(4, 4)
        pix.fill(QColor("red"))
        from PySide6.QtCore import QBuffer, QIODevice
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        pix.save(buf, "PNG")
        table._on_cover_loaded("http://c/b", bytes(buf.data()))
        self.assertEqual(table.rowCount(), 3)

    def test_clear_tracks_resets_id_map(self):
        table = self._table()
        table.clear_tracks()
        self.assertEqual(table.remove_track("idA"), 0)


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class PlaylistTilesRemoveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _tiles(self):
        from musicautomate.gui.widgets.beatport_widgets import PlaylistTiles
        tiles = PlaylistTiles()
        tiles._pool.start = lambda runnable: None
        tiles.set_tracks(TRACKS)
        return tiles

    def _ids(self, tiles):
        from musicautomate.gui.widgets.beatport_widgets import TRACK_ID_ROLE
        return [tiles.item(i).data(TRACK_ID_ROLE) for i in range(tiles.count())]

    def _ranks(self, tiles):
        from musicautomate.gui.widgets.beatport_widgets import RANK_ROLE
        return [tiles.item(i).data(RANK_ROLE) for i in range(tiles.count())]

    def test_removes_tile_and_renumbers_ranks(self):
        tiles = self._tiles()
        self.assertEqual(tiles.remove_track("idB"), 1)
        self.assertEqual(self._ids(tiles), ["idA", "idA", "idC"])
        self.assertEqual(self._ranks(tiles), ["01", "02", "03"])
        self.assertEqual(tiles.count(), 3)
        self.assertEqual(len(tiles._items), 3)

    def test_removes_all_duplicates(self):
        tiles = self._tiles()
        self.assertEqual(tiles.remove_track("idA"), 2)
        self.assertEqual(self._ids(tiles), ["idB", "idC"])
        self.assertEqual(tiles._indices_by_id, {"idB": [0], "idC": [1]})

    def test_unknown_id_is_noop(self):
        tiles = self._tiles()
        self.assertEqual(tiles.remove_track("zzz"), 0)
        self.assertEqual(tiles.count(), 4)

    def test_badge_after_removal_hits_correct_tile(self):
        from musicautomate.gui.widgets.beatport_widgets import BADGE_LABEL_ROLE
        tiles = self._tiles()
        tiles.remove_track("idA")
        tiles.set_track_badge("idC", "Geladen")
        self.assertEqual(tiles.item(1).data(BADGE_LABEL_ROLE), "Geladen")
        self.assertIsNone(tiles.item(0).data(BADGE_LABEL_ROLE))

    def test_cover_subscribers_are_remapped(self):
        from musicautomate.gui.widgets.beatport_widgets import COVER_ROLE
        tiles = self._tiles()
        # Vor dem Entfernen warten Index 0 und 2 auf Cover "a", Index 1 auf "b".
        self.assertEqual(tiles._subscribers["http://c/a"], [0, 2])
        self.assertEqual(tiles._subscribers["http://c/b"], [1])
        tiles.remove_track("idB")
        self.assertEqual(tiles._subscribers["http://c/a"], [0, 1])
        self.assertEqual(tiles._subscribers["http://c/b"], [])
        # Cover "a" kommt an -> landet auf den beiden Alpha-Kacheln, nicht auf Gamma.
        from PySide6.QtGui import QPixmap, QColor
        from PySide6.QtCore import QBuffer, QIODevice
        pix = QPixmap(4, 4)
        pix.fill(QColor("blue"))
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        pix.save(buf, "PNG")
        tiles._on_cover_loaded("http://c/a", bytes(buf.data()))
        self.assertIsNotNone(tiles.item(0).data(COVER_ROLE))
        self.assertIsNotNone(tiles.item(1).data(COVER_ROLE))
        self.assertIsNone(tiles.item(2).data(COVER_ROLE))


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class DownloadPageWiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_worker_exposes_track_removed_signal(self):
        from musicautomate.gui.widgets.workers import DownloadWorker
        self.assertTrue(hasattr(DownloadWorker, "track_removed"))

    def test_page_slot_marks_removed_track_done_and_keeps_it(self):
        """Seit 09.10.2026 verschwindet der Track NICHT mehr aus der Ansicht:
        die Kachel bleibt stehen und wird gruen ("Entfernt") hinterlegt —
        ein praeziseres Core-Ergebnis (track_state: "Geladen", "In Library")
        hat Vorrang."""
        from musicautomate.gui.pages.download_page import DownloadPage
        page = DownloadPage()
        page._playlist_table._pool.start = lambda runnable: None
        # Dort patchen, wo der Name aufgeloest wird: _on_playlist_loaded lebt
        # seit 22.09.2026 in gui/pages/spotify_page (from-Import von AppLogger).
        with mock.patch("musicautomate.gui.pages.spotify_page.AppLogger") as logger:
            logger.return_value.announce_tracks = lambda tracks: None
            page._on_playlist_loaded(TRACKS)
        widget = page._playlist_table
        count_before = widget.count() if hasattr(widget, "count") else widget.rowCount()
        self.assertEqual(count_before, 4)
        page._on_track_state("idB", "active", "Läuft")
        self.assertEqual(widget.track_state("idB"), "active")
        page._on_track_removed("idB")
        count_after = widget.count() if hasattr(widget, "count") else widget.rowCount()
        self.assertEqual(count_after, 4)
        self.assertEqual(widget.track_state("idB"), "done")
        page._on_track_state("idC", "skip", "In Library")
        page._on_track_removed("idC")
        self.assertEqual(widget.track_state("idC"), "skip")
        # Unbekannte ID (z.B. Library-Duplikat, das nie angezeigt wurde): no-op.
        page._on_track_removed("unknown")
        page._on_track_state("unknown", "done", "Geladen")
        count_final = widget.count() if hasattr(widget, "count") else widget.rowCount()
        self.assertEqual(count_final, 4)
        page.stop_workers()
        # Deterministisch abbauen: eine elternlose Page, die erst der Python-
        # GC einsammelt, crasht den Interpreter beim Datei-Lauf sporadisch
        # (0xc0000374 waehrend "Garbage-collecting"; auch auf HEAD vor dem
        # Zustands-Feature reproduzierbar, 09.10.2026).
        page.deleteLater()
        QApplication.processEvents()

    def test_start_connects_track_removed(self):
        from musicautomate.gui.pages.download_page import DownloadPage
        page = DownloadPage()
        fake_worker = mock.MagicMock()
        with mock.patch("musicautomate.gui.pages.download_page.DownloadWorker", return_value=fake_worker), \
             mock.patch("musicautomate.gui.pages.download_page.Config") as cfg:
            cfg.return_value.__getitem__.side_effect = lambda k: "https://open.spotify.com/playlist/x"
            page._start()
        fake_worker.track_removed.connect.assert_called_once_with(page._on_track_removed)
        fake_worker.track_state.connect.assert_called_once_with(page._on_track_state)
        page.stop_workers()


if __name__ == "__main__":
    unittest.main()
