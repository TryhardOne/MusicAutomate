"""Lade-Animation ueber Tabelle/Kacheln (25.10.2026).

Artist-Watcher, Downloader und Extended Finder standen beim Oeffnen mit
leerer Tabelle/leeren Kacheln da, bis die Spotify-Requests fertig waren.
Jetzt liegt ein LoadingOverlay (rotierender Bogen + Text) ueber dem Inhalt:
ab Discovery-Start bzw. Lauf-Start (Playlist), weg bei Ergebnis, Verwurf,
Fehler oder sobald die Playlist des Laufs da ist.

Lauf: QT_QPA_PLATFORM=offscreen py -m pytest tests/test_loading_overlay.py
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest import mock

try:
    from PySide6.QtWidgets import QApplication, QWidget
    _QT_OK = True
except Exception:
    _QT_OK = False


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class _QtBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _dispose(self, page):
        page.stop_workers()
        page.setParent(None)
        page.deleteLater()
        QApplication.processEvents()


class LoadingOverlayWidgetTests(_QtBase):
    def test_start_stop_and_geometry_follow_target(self):
        from musicautomate.gui.widgets.loading_overlay import LoadingOverlay
        target = QWidget()
        target.resize(300, 200)
        target.show()
        self.addCleanup(target.deleteLater)
        ov = LoadingOverlay(target)
        self.assertFalse(ov.is_active())
        self.assertTrue(ov.isHidden())

        ov.start("Lade...")
        self.assertTrue(ov.is_active())
        self.assertFalse(ov.isHidden())
        self.assertEqual(ov.text(), "Lade...")
        self.assertEqual(ov.geometry(), target.rect())

        target.resize(500, 320)
        QApplication.processEvents()
        self.assertEqual(ov.geometry(), target.rect())

        ov.stop()
        self.assertFalse(ov.is_active())
        self.assertTrue(ov.isHidden())

    def test_restart_keeps_rotation_and_updates_text(self):
        from musicautomate.gui.widgets.loading_overlay import LoadingOverlay
        target = QWidget()
        self.addCleanup(target.deleteLater)
        ov = LoadingOverlay(target)
        ov.start("a")
        t0 = ov._t0
        ov.start("b")
        self.assertEqual(ov._t0, t0)
        self.assertEqual(ov.text(), "b")
        self.assertTrue(0.0 <= ov.angle() < 360.0)
        ov.stop()

    def test_paint_does_not_raise(self):
        from musicautomate.gui.widgets.loading_overlay import LoadingOverlay
        from PySide6.QtGui import QImage, QPainter
        target = QWidget()
        target.resize(240, 160)
        self.addCleanup(target.deleteLater)
        ov = LoadingOverlay(target)
        ov.start("Lade Spotify-Playlist...")
        img = QImage(240, 160, QImage.Format.Format_ARGB32)
        ov.render(img)  # ruft paintEvent
        self.assertFalse(img.isNull())
        ov.stop()


class WatcherPageLoadingTests(_QtBase):
    def _page(self):
        from musicautomate.gui.pages.watcher_page import WatcherPage
        page = WatcherPage()
        self.addCleanup(self._dispose, page)
        return page

    def test_overlay_runs_from_discovery_start_until_result(self):
        page = self._page()
        self.assertFalse(page._is_loading())
        page._on_discovery_started()
        self.assertTrue(page._is_loading())
        self.assertIs(page._loading_overlay.parent(), page._table)
        self.assertIn("Artists", page._loading_overlay.text())
        page._on_discovery_done({"payload": None})
        self.assertFalse(page._is_loading())

    def test_overlay_stops_on_error_and_hook_still_runs(self):
        page = self._page()
        page._on_discovery_started()
        page._on_discovery_failed("kaputt")
        self.assertFalse(page._is_loading())
        self.assertIn("kaputt", page._status.text())

    def test_cancel_discovery_stops_overlay(self):
        page = self._page()
        page._on_discovery_started()
        page._cancel_discovery()
        self.assertFalse(page._is_loading())


class SpotifyPagesLoadingTests(_QtBase):
    def setUp(self):
        super().setUp()
        cred = mock.patch("musicautomate.core.zotify_config.zotify_credentials_path")
        c = cred.start()
        self.addCleanup(cred.stop)
        c.return_value.exists.return_value = True

    def _page(self, module, cls):
        import importlib
        page = getattr(importlib.import_module(module), cls)()
        self.addCleanup(self._dispose, page)
        return page

    def _check(self, page):
        page._on_discovery_started()
        self.assertTrue(page._is_loading())
        self.assertIs(page._loading_overlay.parent(), page._playlist_table)
        page._on_discovery_done({"payload": []})
        self.assertFalse(page._is_loading())
        # Lauf-Start: Overlay bis die Playlist des Laufs da ist.
        page._prepare_run()
        self.assertTrue(page._is_loading())
        page._on_playlist_loaded([])
        self.assertFalse(page._is_loading())
        # Lauf endet ohne Playlist (Login-Fehler): Overlay weg.
        page._prepare_run()
        page._finish_active_tracks(error=True)
        self.assertFalse(page._is_loading())

    def test_download_page(self):
        self._check(self._page("musicautomate.gui.pages.download_page", "DownloadPage"))

    def test_finder_page(self):
        self._check(self._page("musicautomate.gui.pages.finder_page", "FinderPage"))


if __name__ == "__main__":
    unittest.main()
