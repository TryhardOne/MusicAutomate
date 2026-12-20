"""Einstellungen > Spotify API > "Jetzt anmelden" (18.10.2026).

Die Vorschauen (Playlist, Artist Watcher) oeffnen nie selbst einen Browser;
fehlt dem Cache-Token eine Berechtigung (z.B. nach dem neuen Scope
user-follow-modify), blieben sie ohne diesen Knopf dauerhaft leer. Der Knopf
startet SpotifyLoginWorker (make_spotify open_browser=True, force_login=True:
Browser mit Konto-Dialog IMMER, auch bei gueltigem Token des falschen Kontos,
21.10.2026) und zeigt den Token-Status.

Lauf: QT_QPA_PLATFORM=offscreen py -m pytest tests/test_spotify_login_button.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pathlib
import tempfile
import unittest
from unittest import mock

from musicautomate.core import config as config_mod
from musicautomate.core import i18n

try:
    from PySide6.QtWidgets import QApplication
    _QT_OK = True
except Exception:
    _QT_OK = False


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class SpotifyLoginButtonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        for p in (mock.patch.object(config_mod, "CONFIG_FILE", pathlib.Path(self._tmp.name) / "config.json"),
                  mock.patch.object(config_mod.Config, "_instance", None),
                  mock.patch.object(config_mod.Config, "_data", {}),
                  mock.patch.object(i18n, "_current_language", "de")):
            p.start()
            self.addCleanup(p.stop)

    def _page(self, has_token: bool):
        with mock.patch("musicautomate.gui.pages.settings_page.has_cached_spotify_token", return_value=has_token):
            from musicautomate.gui.pages.settings_page import SettingsPage
            page = SettingsPage()
            page.refresh()
        self.addCleanup(self._dispose, page)
        return page

    def _dispose(self, page):
        page._search.close_popup()
        page.stop_workers()
        page.deleteLater()
        QApplication.processEvents()

    def test_status_reflects_cached_token(self):
        self.assertIn("angemeldet", self._page(True)._login_status.text())
        self.assertIn("Login nötig", self._page(False)._login_status.text())

    def test_button_starts_login_worker_and_updates_status(self):
        page = self._page(False)
        logged = []
        page.log_signal.connect(lambda mod, msg, level, track: logged.append((msg, level)))
        with mock.patch("musicautomate.gui.pages.settings_page.SpotifyLoginWorker") as W:
            W.return_value.isRunning.return_value = True
            page._spotify_login()
            W.return_value.start.assert_called_once()
            self.assertFalse(page._login_btn.isEnabled())
            self.assertIn("Browser", page._login_status.text())
            page._spotify_login()                      # laeuft schon -> kein zweiter
            self.assertEqual(W.call_count, 1)
            W.return_value.isRunning.return_value = False
            with mock.patch("musicautomate.gui.pages.settings_page.has_cached_spotify_token", return_value=True):
                page._on_login_finished({"user": "owner"})
        self.assertTrue(page._login_btn.isEnabled())
        self.assertIn("angemeldet", page._login_status.text())
        self.assertIn(("Spotify-Login erneuert: owner", ""), logged)

    def test_login_error_is_logged_red(self):
        page = self._page(False)
        logged = []
        page.log_signal.connect(lambda mod, msg, level, track: logged.append((msg, level)))
        page._on_login_error("abgebrochen")
        self.assertTrue(page._login_btn.isEnabled())
        self.assertEqual(logged[-1][1], "alert")
        self.assertIn("abgebrochen", page._login_status.text())

    def test_search_finds_the_login_button(self):
        page = self._page(False)
        page.show()
        page._search.set_text("anmelden")
        self.assertEqual(page._search.hits()[0].key, "spotify_login")
        page._jump_to_setting("spotify_login")
        self.assertTrue(page._login_btn.property("searchHit"))

    def test_worker_opens_browser_and_returns_user(self):
        from musicautomate.gui.widgets.workers import SpotifyLoginWorker
        sp = mock.Mock()
        sp.current_user.return_value = {"display_name": "Owner", "id": "x"}
        worker = SpotifyLoginWorker()
        with mock.patch("musicautomate.core.spotify_session.make_spotify", return_value=sp) as mk, \
             mock.patch("musicautomate.core.config.Config") as cfg:
            cfg.return_value.__getitem__.return_value = "v"
            result = worker._do_work()
        self.assertEqual(result, {"user": "Owner"})
        self.assertTrue(mk.call_args.kwargs["open_browser"])
        # 21.10.2026: ohne force_login behielt make_spotify ein gueltiges
        # Token des FALSCHEN Kontos, es oeffnete sich nie ein Browser und
        # der Login scheiterte sofort (403 'user is not registered').
        self.assertIs(mk.call_args.kwargs.get("force_login"), True)
        # stop_workers() -> cancel() muss den wartenden Callback-Server
        # beenden (sonst terminate() mit offenem Port 8888).
        self.assertEqual(mk.call_args.kwargs.get("cancel_check"), worker._is_cancelled)


if __name__ == "__main__":
    unittest.main()
