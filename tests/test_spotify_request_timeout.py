"""Spotify-API-Read-Timeout + lesbare Netzfehler (25.10.2026).

spotipys Default-Read-Timeout von 5 s liess Watcher- und Playlist-Vorschau
regelmaessig auf "HTTPSConnectionPool(...): Read timed out." laufen. Alle
Spotify-Clients bekommen jetzt SPOTIFY_REQUEST_TIMEOUT_S, und Netz-/Timeout-
Fehler werden in der Statuszeile kurz und verstaendlich genannt.
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from unittest import mock

from requests import exceptions as rex

from musicautomate.core import spotify_session as ss

HEX = "0123456789abcdef0123456789abcdef"


class _CacheHandler:
    def get_cached_token(self):
        return {"access_token": "x", "refresh_token": "r", "expires_at": 9999999999, "scope": ss.SPOTIFY_SCOPE}


class _Auth:
    def __init__(self):
        self.cache_handler = _CacheHandler()

    def validate_token(self, token_info):
        return token_info


class DescribeNetworkErrorTests(unittest.TestCase):
    def test_timeouts_and_connection_errors_get_short_text(self):
        self.assertIn("Zeitüberschreitung", ss.describe_network_error(rex.ReadTimeout("HTTPSConnectionPool ...")))
        self.assertIn("Zeitüberschreitung", ss.describe_network_error(rex.ConnectTimeout("x")))
        self.assertIn("Verbindung", ss.describe_network_error(rex.ConnectionError("x")))

    def test_other_errors_keep_their_text(self):
        self.assertEqual(ss.describe_network_error(ValueError("Ungültige URL")), "Ungültige URL")


class RequestTimeoutTests(unittest.TestCase):
    def test_make_spotify_passes_generous_timeout(self):
        self.assertGreaterEqual(ss.SPOTIFY_REQUEST_TIMEOUT_S, 15)
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(ss.spotipy, "Spotify") as sp_cls:
            ss.make_spotify(HEX, HEX, "http://127.0.0.1:8888/callback",
                            open_browser=False, cache_path=os.path.join(tmp, "c"),
                            _build_auth=_Auth)
        self.assertEqual(sp_cls.call_args.kwargs.get("requests_timeout"), ss.SPOTIFY_REQUEST_TIMEOUT_S)

    def test_watch_status_reports_timeout_readably(self):
        from musicautomate.core.artist_watch_status import load_watch_status
        with mock.patch("musicautomate.core.spotify_playlist.has_cached_spotify_token", return_value=True), \
             mock.patch("musicautomate.core.artist_watch_status.fetch_followed_artists_preview",
                        side_effect=rex.ReadTimeout("HTTPSConnectionPool(host='api.spotify.com', port=443): Read timed out.")):
            payload = load_watch_status()
        self.assertEqual(payload["followed"], "error")
        self.assertIn("Zeitüberschreitung", payload["error"])
        self.assertNotIn("HTTPSConnectionPool", payload["error"])


try:
    from PySide6.QtWidgets import QApplication
    _QT_OK = True
except Exception:
    _QT_OK = False


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class PlaylistPreviewTimeoutTextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_preview_scan_rewrites_timeout_text(self):
        from musicautomate.gui.pages import spotify_page as sp_page
        from musicautomate.gui.pages.finder_page import FinderPage
        page = FinderPage()
        try:
            scan = page._discovery_scan_fn()
            with mock.patch.object(sp_page, "load_playlist_entries",
                                   side_effect=rex.ReadTimeout("Read timed out. (read timeout=5)")):
                with self.assertRaises(RuntimeError) as ctx:
                    scan(lambda: False)
            self.assertIn("Zeitüberschreitung", str(ctx.exception))
            with mock.patch.object(sp_page, "load_playlist_entries", side_effect=ValueError("Ungültige Playlist-URL")):
                with self.assertRaises(RuntimeError) as ctx:
                    scan(lambda: False)
            self.assertEqual(str(ctx.exception), "Ungültige Playlist-URL")
        finally:
            page.stop_workers()
            page.deleteLater()
            QApplication.processEvents()


if __name__ == "__main__":
    unittest.main()
