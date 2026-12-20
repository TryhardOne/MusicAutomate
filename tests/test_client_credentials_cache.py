"""Client-Credentials-Clients (Cover-Fetcher, Genre-Detector), 26.09.2026:

- kein .cache im Arbeitsverzeichnis (spotipy-Default CacheFileHandler mit
  cwd-relativem Pfad; im Repo-Root lag ein abgelaufenes Access-Token) —
  MemoryCacheHandler wie in skip_list_dialog.
- Zugangsdaten-Vorpruefung (check_spotify_credentials) statt Platzhalter an
  accounts.spotify.com zu schicken; invalid_client wird nicht mehr still zu
  "NICHT GEFUNDEN" pro Datei, sondern einmal klar gemeldet.
- Last.fm: der Platzhalter-Key gilt als "nicht gesetzt".

Lauf: python -m pytest tests/test_client_credentials_cache.py -q
"""

import unittest
from unittest import mock

from spotipy.cache_handler import MemoryCacheHandler
from spotipy.oauth2 import SpotifyOauthError

from musicautomate.core.config import DEFAULTS
from musicautomate.core.spotify_session import SpotifyCredentialsError

HEX = "0123456789abcdef0123456789abcdef"
_PARSED = {"artists": ["A"], "base_title": "T", "is_remix": False, "remix_artist": None}


def _invalid_client():
    return SpotifyOauthError("invalid_client", error="invalid_client", error_description="Invalid client secret")


class CoverFetcherTests(unittest.TestCase):
    def _fetcher(self, client_id=HEX, client_secret=HEX):
        from musicautomate.core import cover_fetcher as cf
        fetcher = cf.CoverArtFetcher.__new__(cf.CoverArtFetcher)
        fetcher._sp = None
        fetcher._client_id = client_id
        fetcher._client_secret = client_secret
        fetcher.logs = []
        fetcher._log = fetcher.logs.append
        return fetcher

    def test_memory_cache_handler(self):
        from musicautomate.core import cover_fetcher as cf
        fetcher = self._fetcher()
        with mock.patch.object(cf, "SpotifyClientCredentials") as scc, \
             mock.patch.object(cf.spotipy, "Spotify"):
            fetcher._get_spotify()
        self.assertIsInstance(scc.call_args.kwargs.get("cache_handler"), MemoryCacheHandler)

    def test_platzhalter_wird_vor_dem_client_abgelehnt(self):
        from musicautomate.core import cover_fetcher as cf
        fetcher = self._fetcher(client_secret=DEFAULTS["spotify_client_secret"])
        with mock.patch.object(cf, "SpotifyClientCredentials") as scc:
            with self.assertRaises(SpotifyCredentialsError):
                fetcher._get_spotify()
        self.assertFalse(scc.called)

    def test_invalid_client_bei_der_suche_bricht_mit_hinweis_ab(self):
        fetcher = self._fetcher()
        sp = mock.Mock()
        sp.search.side_effect = _invalid_client()
        with self.assertRaises(SpotifyCredentialsError) as cm:
            fetcher._search_spotify(sp, _PARSED)
        self.assertIn("Einstellungen", str(cm.exception))

    def test_andere_suchfehler_werden_weiter_uebersprungen(self):
        fetcher = self._fetcher()
        sp = mock.Mock()
        sp.search.side_effect = RuntimeError("netz")
        self.assertIsNone(fetcher._search_spotify(sp, _PARSED))


class GenreDetectorTests(unittest.TestCase):
    def _detector(self, client_id=HEX, client_secret=HEX):
        from musicautomate.core import genre_detector as gd
        det = gd.GenreDetector.__new__(gd.GenreDetector)
        det._spotify_client = None
        det.spotify_client_id = client_id
        det.spotify_client_secret = client_secret
        det.logs = []
        det._log = det.logs.append
        return det

    def test_memory_cache_handler(self):
        det = self._detector()
        with mock.patch("spotipy.oauth2.SpotifyClientCredentials") as scc, \
             mock.patch("spotipy.Spotify"):
            det._get_spotify_client()
        self.assertTrue(scc.called, "Client muss gebaut werden")
        self.assertIsInstance(scc.call_args.kwargs.get("cache_handler"), MemoryCacheHandler)

    def test_platzhalter_deaktiviert_spotify_mit_einer_logzeile(self):
        det = self._detector(client_secret=DEFAULTS["spotify_client_secret"])
        with mock.patch("spotipy.oauth2.SpotifyClientCredentials") as scc:
            self.assertIsNone(det._get_spotify_client())
            self.assertIsNone(det._get_spotify_client())
        self.assertFalse(scc.called)
        self.assertEqual(len(det.logs), 1)
        self.assertIn("Einstellungen", det.logs[0])
        self.assertTrue(det._spotify_disabled)

    def test_invalid_client_bei_der_suche_deaktiviert_spotify(self):
        det = self._detector()
        sp = mock.Mock()
        sp.search.side_effect = _invalid_client()
        det._spotify_client = sp
        self.assertEqual(det._search_spotify_genres("A", "T"), [])
        self.assertTrue(det._spotify_disabled)
        self.assertIsNone(det._get_spotify_client(), "kein neuer Client nach invalid_client")
        self.assertEqual(len(det.logs), 1)

    def test_spotify_platzhalter_gilt_als_nicht_verfuegbar(self):
        # Last.fm ist seit 15.12.2026 raus; dieselbe Regel gilt fuer Spotify:
        # ein Platzhalter ist keine Quelle, die ein Vorschlag erneut braeuchte.
        det = self._detector(client_secret=DEFAULTS["spotify_client_secret"])
        det.spotify_fallback = True
        self.assertFalse(det._spotify_configured())
        self.assertNotIn("spotify", det._available_sources())
        det = self._detector()
        det.spotify_fallback = True
        self.assertTrue(det._spotify_configured())


class StartupSeamTests(unittest.TestCase):
    def test_tool_bootstrap_skip_per_umgebungsvariable(self):
        from musicautomate.gui.main_window import MainWindow
        dummy = mock.Mock()
        with mock.patch.dict("os.environ", {"MUSICAUTOMATE_NO_BOOTSTRAP": "1"}):
            MainWindow._start_tool_bootstrap(dummy)
        self.assertFalse(dummy._logger.log.called)
        self.assertEqual(dummy.mock_calls, [])


class RequestsTimeoutTests(unittest.TestCase):
    def test_client_credentials_builder_setzen_timeout(self):
        from musicautomate.core import cover_fetcher as cf
        fetcher = cf.CoverArtFetcher.__new__(cf.CoverArtFetcher)
        fetcher._sp = None
        fetcher._client_id = HEX
        fetcher._client_secret = HEX
        fetcher._log = lambda m: None
        with mock.patch.object(cf, "SpotifyClientCredentials") as scc, mock.patch.object(cf.spotipy, "Spotify"):
            fetcher._get_spotify()
        self.assertEqual(scc.call_args.kwargs.get("requests_timeout"), 15)
        from musicautomate.core import genre_detector as gd
        det = gd.GenreDetector.__new__(gd.GenreDetector)
        det._spotify_client = None
        det.spotify_client_id = HEX
        det.spotify_client_secret = HEX
        det._log = lambda m: None
        with mock.patch("spotipy.oauth2.SpotifyClientCredentials") as scc, mock.patch("spotipy.Spotify"):
            det._get_spotify_client()
        self.assertEqual(scc.call_args.kwargs.get("requests_timeout"), 15)

    def test_cover_run_prueft_zugangsdaten_vor_dem_scan(self):
        from musicautomate.core import cover_fetcher as cf
        fetcher = cf.CoverArtFetcher.__new__(cf.CoverArtFetcher)
        fetcher._sp = None
        fetcher._client_id = HEX
        fetcher._client_secret = DEFAULTS["spotify_client_secret"]
        fetcher._log = lambda m: None
        fetcher._find_audio_files = mock.Mock(side_effect=AssertionError("kein Scan ohne Zugangsdaten"))
        with self.assertRaises(SpotifyCredentialsError):
            fetcher.process_directory("x")


class SkipListResolveTests(unittest.TestCase):
    def _run(self, client_secret):
        from musicautomate.gui.widgets import skip_list_dialog as sld
        signals = mock.Mock()
        runnable = sld._ResolveRunnable.__new__(sld._ResolveRunnable)
        runnable._gen = 1
        runnable._ids = ["abc"]
        runnable._signals = signals
        fake_cfg = mock.Mock()
        fake_cfg.get.side_effect = lambda k, d=None: {"spotify_client_id": HEX, "spotify_client_secret": client_secret}.get(k, d)
        with mock.patch.object(sld, "Config", return_value=fake_cfg), \
             mock.patch("spotipy.oauth2.SpotifyClientCredentials") as scc, \
             mock.patch("spotipy.Spotify") as sp_cls:
            sp_cls.return_value.tracks.side_effect = _invalid_client()
            runnable.run()
        return signals, scc

    def test_platzhalter_wird_vor_dem_client_abgelehnt(self):
        signals, scc = self._run(DEFAULTS["spotify_client_secret"])
        self.assertFalse(scc.called)
        self.assertTrue(signals.failed.emit.called)
        self.assertIn("Einstellungen", signals.failed.emit.call_args.args[1])

    def test_invalid_client_wird_mit_hinweis_gemeldet(self):
        signals, scc = self._run(HEX)
        self.assertTrue(scc.called)
        self.assertEqual(scc.call_args.kwargs.get("requests_timeout"), 15)
        self.assertIn("Einstellungen", signals.failed.emit.call_args.args[1])


if __name__ == "__main__":
    import sys
    import pytest
    sys.exit(pytest.main([__file__, "-q"]))
