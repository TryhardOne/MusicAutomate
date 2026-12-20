"""Extended Finder: Fortschritt der Shop-Suche beginnt bei 0/N (10.11.2026).

Gemeldet: direkt nach dem Start stand der Zaehler auf "3 / 3", erst mit dem
ersten fertig gesuchten Track sprang er auf "1 / 3". run() meldete zwei
Phasen ueber getrennte Callbacks — dedup_cb (Library-Abgleich, tickt in
Millisekunden bis N/N) und progress_cb (Shop-Suche, tickt erst, wenn ein
Track FERTIG ist, also nach Minuten) — und sagte nie, WANN die Shop-Suche
beginnt. Die GUI blieb solange auf dem letzten Stand der Vorphase stehen.

Seitdem: progress_cb(0, N) markiert den Beginn der Shop-Suche, nach dem
kompletten Library-Abgleich (inkl. Playlist-Entfernen) und bevor der erste
Track gesucht wird.

Lauf: py -m pytest tests/test_finder_phase_progress.py -q
"""

import functools
import os
import tempfile
import unittest
from unittest import mock

from musicautomate.core import extended_finder as ef_mod
from musicautomate.core import skip_list as sl_mod
from musicautomate.core.extended_finder import ExtendedFinder
from musicautomate.core.library_index import LibraryIndex


def _track(tid, name, artist):
    return {"id": tid, "name": name, "artists": [{"name": artist}], "duration_ms": 180000}


TRACKS = [
    _track("idDup", "FKN LOUD", "Kayzo"),       # liegt als Extended Mix in der Library
    _track("idB", "Beta", "ArtistB"),
    _track("idC", "Gamma", "ArtistC"),
]


class _Cfg:
    def get(self, key, default=None):
        return {"library_dedup_threshold": 85}.get(key, default)


def _run_cfg(dedup=True):
    class _RunCfg:
        _d = {
            "playlist_url": "https://open.spotify.com/playlist/x",
            "spotify_client_id": "id", "spotify_client_secret": "sec",
            "spotify_redirect_uri": "http://127.0.0.1:8888/callback",
            "finder_spotify_active": False, "finder_soundcloud_active": False,
            "finder_hypeddit_active": False, "finder_beatport_active": False,
            "finder_bandcamp_active": False, "finder_hardtunes_active": False,
            "finder_blackreaper_active": False, "finder_max_workers": 1,
            "library_dedup_enabled": dedup, "library_dedup_remove_from_playlist": True,
            "library_dedup_threshold": 85,
        }

        def __getitem__(self, key):
            return self._d.get(key, "")

        def get(self, key, default=None):
            return self._d.get(key, default)

    return _RunCfg()


class FinderPhaseProgressTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        path = os.path.join(self._tmp.name, "Hardcore", "Kayzo - FKN LOUD (Extended Mix).mp3")
        os.makedirs(os.path.dirname(path))
        open(path, "w").close()

    def _run(self, tracks, dedup=True):
        """Faehrt run() mit gefakter Shop-Suche und liefert die Ereignisfolge:
        ('dedup', c, t) / ('progress', c, t) / ('removed', id) / ('track', id)."""
        with mock.patch.object(ef_mod, "Config", return_value=_run_cfg(dedup)):
            finder = ExtendedFinder()
        finder._log = lambda msg, **k: None
        events = []
        sp = mock.Mock()
        sp.playlist_remove_all_occurrences_of_items.side_effect = (
            lambda _pl, ids: events.append(("removed", ids[0]))
        )

        def process(_sp, _pl, track, _idx, _total):
            events.append(("track", track["id"]))
            return "not_found"

        with mock.patch.object(finder, "_create_spotify", return_value=sp), \
             mock.patch.object(finder, "_fetch_playlist_tracks", return_value=list(tracks)), \
             mock.patch.object(finder, "_process_track", side_effect=process), \
             mock.patch.object(ef_mod, "LibraryIndex",
                               functools.partial(LibraryIndex, library_dir=self._tmp.name)), \
             mock.patch("musicautomate.core.config.Config", _Cfg), \
             mock.patch.object(ef_mod, "reset_selenium_slots", lambda **k: None), \
             mock.patch.object(ef_mod, "kill_all_active_drivers", lambda: 0), \
             mock.patch.object(sl_mod, "load_skip_id_set", lambda: set()), \
             mock.patch.object(sl_mod, "load_skip_entries", lambda: {}), \
             mock.patch.object(sl_mod, "load_found_id_set", lambda: set()):
            stats = finder.run(
                progress_cb=lambda c, t: events.append(("progress", c, t)),
                dedup_cb=lambda c, t: events.append(("dedup", c, t)),
            )
        return stats, events

    def test_shop_search_start_is_announced_with_zero_of_n(self):
        stats, events = self._run(TRACKS)
        self.assertEqual(stats["library_dups"], 1)
        start = events.index(("progress", 0, 3))
        first_track = next(i for i, e in enumerate(events) if e[0] == "track")
        last_dedup = max(i for i, e in enumerate(events) if e[0] == "dedup")
        removed = events.index(("removed", "idDup"))
        self.assertEqual(events[last_dedup], ("dedup", 3, 3))
        # Nach dem GANZEN Library-Abgleich (inkl. Playlist-Entfernen), vor dem ersten Track.
        self.assertLess(last_dedup, start)
        self.assertLess(removed, start)
        self.assertLess(start, first_track)

    def test_track_progress_counts_up_from_zero_without_gaps(self):
        _stats, events = self._run(TRACKS)
        progress = [e[1:] for e in events if e[0] == "progress"]
        self.assertEqual(progress, [(0, 3), (1, 3), (2, 3), (3, 3)])

    def test_start_is_announced_without_library_check_too(self):
        _stats, events = self._run(TRACKS, dedup=False)
        self.assertFalse([e for e in events if e[0] == "dedup"])
        self.assertLess(events.index(("progress", 0, 3)),
                        next(i for i, e in enumerate(events) if e[0] == "track"))

    def test_empty_playlist_reports_no_progress_at_all(self):
        stats, events = self._run([])
        self.assertEqual(stats["total"], 0)
        self.assertEqual([e for e in events if e[0] == "progress"], [])


if __name__ == "__main__":
    unittest.main()
