"""Extended Finder: die lange Version liegt schon in der Library -> nicht suchen.

Bug 19.09.2026 (siehe test_library_index_longer_version.py), Beispiel: 'Kayzo,
Manji - FKN LOUD' wird in allen Shops gesucht und auf Beatport geoeffnet,
obwohl 'Manji, Kayzo - FKN LOUD (Extended Mix).mp3' schon in der Library
liegt. Der Finder muss den Library-Abgleich im Finder-Modus
(accept_longer_version) fahren und im Log sagen, WARUM er ueberspringt — der
Downloader bleibt bei der exakten Mix-Regel.

Lauf: py -m pytest tests/test_finder_library_longer_version.py -v
"""

import functools
import os
import tempfile
import unittest
from threading import Event
from unittest import mock

from musicautomate.core import extended_finder as ef_mod
from musicautomate.core import downloader as dl_mod
from musicautomate.core.extended_finder import ExtendedFinder
from musicautomate.core.library_index import LibraryIndex

FKN_LOUD = {
    "id": "6KefiS7DtDW4XGNrXzMhrk", "name": "FKN LOUD",
    "artists": [{"name": "Kayzo"}, {"name": "Manji"}], "duration_ms": 180000,
}


class _Cfg:
    def get(self, key, default=None):
        return {"library_dedup_threshold": 85}.get(key, default)


class FinderLongerVersionTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        path = os.path.join(self._tmp.name, "Hardcore",
                            "Manji, Kayzo - FKN LOUD (Extended Mix).mp3")
        os.makedirs(os.path.dirname(path))
        open(path, "w").close()

        self.logs: list[str] = []
        finder = ExtendedFinder.__new__(ExtendedFinder)
        finder._log = lambda msg, **k: self.logs.append(msg)
        finder._stop_event = Event()
        finder._no_replacement_ids = set()
        finder._found_ids = set()
        finder._library_dup_ids = {}
        self.finder = finder

        for target in (
            mock.patch.object(ef_mod, "LibraryIndex",
                              functools.partial(LibraryIndex, library_dir=self._tmp.name)),
            mock.patch("musicautomate.core.config.Config", _Cfg),
        ):
            target.start()
            self.addCleanup(target.stop)

    def test_extended_mix_in_library_counts_for_the_finder(self):
        dups = self.finder._check_library_duplicates([FKN_LOUD])
        self.assertIn(FKN_LOUD["id"], dups)
        self.assertTrue(dups[FKN_LOUD["id"]]["longer_version"])

    def test_log_names_the_reason(self):
        self.finder._check_library_duplicates([FKN_LOUD])
        line = next(l for l in self.logs if "FKN LOUD (Extended Mix).mp3" in l)
        self.assertIn("längere version", line.lower())

    def test_skip_line_names_the_reason_too(self):
        self.finder._library_dup_ids = self.finder._check_library_duplicates([FKN_LOUD])
        self.logs.clear()
        self.finder._process_track(None, "pl", FKN_LOUD, 1, 1)
        self.assertIn("längere Version bereits in Library", self.logs[-1])

    def test_process_track_skips_without_any_shop_search(self):
        self.finder._library_dup_ids = self.finder._check_library_duplicates([FKN_LOUD])
        # sp=None: jede Shop-/Spotify-Suche wuerde hier sofort crashen.
        self.assertEqual(self.finder._process_track(None, "pl", FKN_LOUD, 1, 1), "skipped")


class _RunCfg:
    """Alle Quellen aus, Library-Abgleich + Playlist-Entfernen an."""
    _d = {
        "playlist_url": "https://open.spotify.com/playlist/x",
        "spotify_client_id": "id", "spotify_client_secret": "sec",
        "spotify_redirect_uri": "http://127.0.0.1:8888/callback",
        "finder_spotify_active": False, "finder_soundcloud_active": False,
        "finder_hypeddit_active": False, "finder_beatport_active": False,
        "finder_bandcamp_active": False, "finder_hardtunes_active": False,
        "finder_blackreaper_active": False, "finder_max_workers": 1,
        "library_dedup_enabled": True, "library_dedup_remove_from_playlist": True,
        "library_dedup_threshold": 85,
    }

    def __getitem__(self, key):
        return self._d.get(key, "")

    def get(self, key, default=None):
        return self._d.get(key, default)


class FinderRunEndToEndTests(unittest.TestCase):
    """Der gemeldete Ablauf komplett: Finder-Lauf, Langversion liegt in der
    Library -> Track fliegt aus der Spotify-Playlist, KEINE Shop-Suche."""

    def test_run_removes_the_track_and_says_why(self):
        from musicautomate.core import skip_list as sl_mod
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "Hardcore", "Manji, Kayzo - FKN LOUD (Extended Mix).mp3")
        os.makedirs(os.path.dirname(path))
        open(path, "w").close()

        with mock.patch.object(ef_mod, "Config", return_value=_RunCfg()):
            finder = ExtendedFinder()
        logs, removed = [], []
        finder._log = lambda msg, **k: logs.append(msg)
        sp = mock.Mock()

        with mock.patch.object(finder, "_create_spotify", return_value=sp), \
             mock.patch.object(finder, "_fetch_playlist_tracks", return_value=[FKN_LOUD]), \
             mock.patch.object(ef_mod, "LibraryIndex",
                               functools.partial(LibraryIndex, library_dir=tmp.name)), \
             mock.patch("musicautomate.core.config.Config", _Cfg), \
             mock.patch.object(ef_mod, "reset_selenium_slots", lambda **k: None), \
             mock.patch.object(ef_mod, "kill_all_active_drivers", lambda: 0), \
             mock.patch.object(sl_mod, "load_skip_id_set", lambda: set()), \
             mock.patch.object(sl_mod, "load_skip_entries", lambda: {}), \
             mock.patch.object(sl_mod, "load_found_id_set", lambda: set()):
            stats = finder.run(track_removed_cb=removed.append)

        self.assertEqual(stats["library_dups"], 1)
        self.assertEqual(removed, [FKN_LOUD["id"]])
        sp.playlist_remove_all_occurrences_of_items.assert_called_once_with("x", [FKN_LOUD["id"]])
        # Die Sammelzeile darf nicht mehr pauschal "Duplikat" behaupten.
        line = next(l for l in logs if "aus der Playlist entfernt" in l)
        self.assertIn("längere Version", line)
        self.assertNotIn("Duplikat", line)


class DownloaderStaysExactTests(unittest.TestCase):
    def test_downloader_does_not_opt_in(self):
        """Fuer Zotify sind Radio Edit und Extended Mix verschiedene Dateien —
        der Downloader darf den Finder-Modus nie einschalten."""
        import inspect
        self.assertNotIn("accept_longer_version", inspect.getsource(dl_mod))


if __name__ == "__main__":
    unittest.main()
