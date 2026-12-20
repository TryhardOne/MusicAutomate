"""Auto-Beenden nach dem Lauf (Downloader + Extended Finder, 22.09.2026).

Beide Spotify-Module haben unter dem Hero (Status/Progress) ein Kaestchen
"Programm nach Abschluss beenden" — beim Finder in der Status-/Skip-Zeile,
beim Downloader in einer eigenen Zeile an derselben Stelle (eine Zeile
unter dem Splitter kostete Hoehe, die bei der Mindestfenstergroesse fehlte).
Ist es gesetzt, schliesst die Seite nach dem REGULAEREN Ende des Laufs das
Hauptfenster (MainWindow.closeEvent raeumt Worker ab und beendet
die App). Nicht nach Stop (Abbruch durch den User) und nicht nach Fehler —
dann soll der User sehen, was passiert ist. Session-Zustand, nicht in der
Config persistiert: ein vergessener Haken wuerde sonst jeden spaeteren Lauf
mit einem Programmende ueberraschen.

Lauf: QT_QPA_PLATFORM=offscreen py -m pytest tests/test_auto_quit_checkbox.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest import mock

try:
    from PySide6.QtWidgets import QApplication, QCheckBox, QMainWindow, QSplitter
    _QT_OK = True
except Exception:
    _QT_OK = False


class _DoneWorker:
    def isRunning(self):
        return False

    def _is_cancelled(self):
        return False


class _CancelledWorker(_DoneWorker):
    def _is_cancelled(self):
        return True


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class _AutoQuitBase(unittest.TestCase):
    PAGE_MODULE = ""
    PAGE_CLASS = ""
    RESULT = {}

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        import importlib
        module = importlib.import_module(self.PAGE_MODULE)
        self.page = getattr(module, self.PAGE_CLASS)()
        self.page.AUTO_QUIT_DELAY_MS = 0
        self.page._worker = _DoneWorker()
        self.quit_calls = []
        self.page._auto_quit = lambda: self.quit_calls.append(True)
        self.addCleanup(self._teardown)

    def _teardown(self):
        self.page.stop_workers()
        self.page.setParent(None)
        self.page.deleteLater()
        self.app.processEvents()

    def _finish(self, **extra):
        result = dict(self.RESULT)
        result.update(extra)
        self.page._on_finished(result)
        self.app.processEvents()
        self.app.processEvents()

    def test_kaestchen_sitzt_ueber_der_playlist_und_ist_aus(self):
        box = self.page.findChild(QCheckBox, "autoQuitCheck")
        self.assertIsNotNone(box)
        self.assertFalse(box.isChecked())
        self.assertIs(box, self.page._auto_quit_check)
        # Unter dem Hero, in einer Zeile OBERHALB des Splitters (Playlist/
        # Ergebnisse) — nicht in einer eigenen Zeile darunter.
        layout = self.page._layout
        idx_box = next(i for i in range(layout.count()) if layout.itemAt(i).layout() is not None
                       and layout.itemAt(i).layout().indexOf(box) >= 0)
        splitter = self.page.findChild(QSplitter)
        idx_split = layout.indexOf(splitter)
        self.assertLess(idx_box, idx_split)
        self.assertEqual(idx_split, layout.count() - 1, "Splitter ist das letzte Layout-Item")

    def test_aus_kein_beenden(self):
        self._finish()
        self.assertEqual(self.quit_calls, [])

    def test_an_beendet_nach_regulaerem_ende(self):
        self.page._auto_quit_check.setChecked(True)
        self._finish()
        self.assertEqual(self.quit_calls, [True])

    def test_an_aber_stop_kein_beenden(self):
        self.page._auto_quit_check.setChecked(True)
        self.page._worker = _CancelledWorker()
        self._finish()
        self.assertEqual(self.quit_calls, [])

    def test_an_aber_abgebrochen_kein_beenden(self):
        self.page._auto_quit_check.setChecked(True)
        self._finish(aborted=True)
        self.assertEqual(self.quit_calls, [])

    def test_an_aber_fehler_kein_beenden(self):
        self.page._auto_quit_check.setChecked(True)
        self.page._on_error("boom")
        self.app.processEvents()
        self.assertEqual(self.quit_calls, [])

    def test_auto_quit_schliesst_das_hauptfenster(self):
        from musicautomate.gui.pages.spotify_page import SpotifyPlaylistPage
        win = QMainWindow()
        self.addCleanup(win.deleteLater)
        win.setCentralWidget(self.page)
        with mock.patch.object(QMainWindow, "close", return_value=True) as close:
            SpotifyPlaylistPage._auto_quit(self.page)
        close.assert_called_once()
        self.page.setParent(None)


class DownloadPageAutoQuitTests(_AutoQuitBase):
    PAGE_MODULE = "musicautomate.gui.pages.download_page"
    PAGE_CLASS = "DownloadPage"
    RESULT = {"downloaded": 1, "matched": 1, "removed": 1, "library_dups": 0}


class FinderPageAutoQuitTests(_AutoQuitBase):
    PAGE_MODULE = "musicautomate.gui.pages.finder_page"
    PAGE_CLASS = "FinderPage"
    RESULT = {"total": 3, "found": 1, "library_dups": 0, "aborted": False}


del _AutoQuitBase


if __name__ == "__main__":
    unittest.main()
