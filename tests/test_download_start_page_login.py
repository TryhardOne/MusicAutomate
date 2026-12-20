"""Downloader als Startseite: Zotify-Erstlogin erst, wenn das Fenster steht.

Seit 12.11.2026 ist das erste Modul der Reihenfolge die Startseite; sie wird
in MainWindow.prepare_for_show() gebaut, BEVOR das Fenster angezeigt wird
(waehrend des Splash). Steht der Downloader vorn und fehlen die Zotify-
Credentials, startete DownloadPage.refresh() dort schon den Erstlogin — ein
Browserfenster, bevor MusicAutomate selbst zu sehen ist (Review 12.11.2026).
Jetzt wartet der Erstlogin auf das Anzeigen; der normale Tab-Klick im
sichtbaren Fenster und die eigenstaendige Seite starten ihn weiter sofort.

Kein echter Login: LoginWorker.start ist ersetzt.
Lauf: QT_QPA_PLATFORM=offscreen python -m pytest tests/test_download_start_page_login.py
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pathlib
import tempfile
import unittest
from unittest import mock

from musicautomate.core import config as config_mod
from musicautomate.core import module_order as mo

try:
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication
    _QT_OK = True
except Exception:
    _QT_OK = False

DOWNLOAD = 4


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class DownloadStartPageLoginTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        from musicautomate.gui.widgets import workers
        self.logins: list[object] = []
        creds = mock.patch("musicautomate.core.zotify_config.zotify_credentials_path")
        self.creds = creds.start()
        self.creds.return_value.exists.return_value = False   # Erstlogin faellig
        for p in (
            mock.patch.object(config_mod, "CONFIG_FILE", pathlib.Path(self._tmp.name) / "config.json"),
            mock.patch.object(config_mod, "_keyring", return_value=None),
            mock.patch.object(workers.LoginWorker, "start",
                              lambda worker: self.logins.append(worker)),
            mock.patch.object(workers.LoginWorker, "isRunning", lambda worker: False),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(creds.stop)
        self.addCleanup(self._reset_singleton)
        self._reset_singleton()
        cfg = config_mod.Config()
        for key in ("music_dir", "library_dir", "dump_dir"):
            path = pathlib.Path(self._tmp.name) / key
            path.mkdir(exist_ok=True)
            cfg[key] = str(path)

    @staticmethod
    def _reset_singleton():
        config_mod.Config._instance = None
        config_mod.Config._data = {}

    def _window(self):
        from musicautomate.gui.main_window import MainWindow
        w = MainWindow()
        self.addCleanup(self._dispose, w)
        return w

    @staticmethod
    def _dispose(w):
        from musicautomate.core import i18n
        try:
            for page in list(w._pages.values()):
                if hasattr(page, "stop_workers"):
                    page.stop_workers()
            try:
                i18n.signals.language_changed.disconnect(w._on_language_changed)
            except (RuntimeError, TypeError):
                pass
        finally:
            QCoreApplication.processEvents()
            w.close()
            w.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_start_page_login_waits_for_the_window(self):
        mo.save_module_order(["download"])
        w = self._window()
        w.prepare_for_show()                      # wie run_app waehrend des Splash
        self.assertEqual(type(w._stack.currentWidget()).__name__, "DownloadPage")
        self.assertFalse(w.isVisible())
        self.assertEqual(self.logins, [], "kein Browser-Login, bevor das Fenster steht")
        page = w._pages[DOWNLOAD]
        self.assertNotIn("Browser", page._status.text())
        w.show()
        QCoreApplication.processEvents()
        self.assertEqual(len(self.logins), 1, "mit dem Anzeigen startet der Erstlogin")
        self.assertIn("Browser", page._status.text())
        # Erneutes Anzeigen (minimieren/wiederherstellen) startet keinen zweiten.
        w.hide()
        w.show()
        QCoreApplication.processEvents()
        self.assertEqual(len(self.logins), 1)

    def test_no_login_when_the_user_left_the_page_before_it_was_shown(self):
        mo.save_module_order(["download"])
        w = self._window()
        w.prepare_for_show()
        w._switch_page(0)                         # anderes Modul, Fenster noch unsichtbar
        w.show()
        QCoreApplication.processEvents()
        self.assertEqual(self.logins, [], "der Login gehoert zur sichtbaren Downloader-Seite")

    def test_tab_click_in_the_visible_window_logs_in_immediately(self):
        w = self._window()                        # Standard: Finder ist Startseite
        w.show()
        QCoreApplication.processEvents()
        self.assertEqual(self.logins, [])
        w._page_buttons[DOWNLOAD].click()
        self.assertEqual(len(self.logins), 1, "wie bisher: sobald das Modul offen ist")

    def test_standalone_page_logs_in_on_refresh(self):
        """Ohne Hauptfenster (Tests/Skripte) bleibt refresh() beim alten
        Verhalten."""
        from musicautomate.gui.pages.download_page import DownloadPage
        page = DownloadPage()
        self.addCleanup(lambda: (page.stop_workers(), page.deleteLater(),
                                 QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)))
        page.refresh()
        self.assertEqual(len(self.logins), 1)

    def test_existing_credentials_never_log_in(self):
        self.creds.return_value.exists.return_value = True
        mo.save_module_order(["download"])
        w = self._window()
        w.prepare_for_show()
        w.show()
        QCoreApplication.processEvents()
        self.assertEqual(self.logins, [])


if __name__ == "__main__":
    unittest.main()
