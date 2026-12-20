"""Skip-Listen-Integritaet des Extended Finders (Audit 2026-08-31).

Vier bestaetigte Fehler mit derselben Folge — Tracks landen nach
transienten/strukturellen Fehlern dauerhaft in no_replacement_track_ids.txt:

- hypeddit.py:259/302 + extended_finder.py:592: find_track_url setzt
  errored=False zurueck und loescht damit den Fehlerstatus des vorher
  gelaufenen resolve_gate_url (der Finder ruft BEIDE auf derselben
  Instanz auf).
- beatport.py:160: Release-Fallback wertet das None von
  _fetch_release_tracks (Netz-/Auth-Fehler) wie "Release ohne Tracks".
- extended_finder.py:97: still abgeschaltetes Beatport (keine
  Credentials) macht jede Suche unvollstaendig, ohne dass ein Flag das
  Skip-Listen-Schreiben verhindert.
- extended_finder.py:475: _swap_in_playlist verschluckt API-Fehler,
  der Aufrufer meldet den Track trotzdem als "found".
"""

import threading
import unittest
from unittest import mock

import requests

from musicautomate.core import extended_finder as ef_mod
from musicautomate.core.extended_finder import ExtendedFinder
from musicautomate.shops import hypeddit as hyp_mod
from musicautomate.shops.beatport import BeatportSearch
from musicautomate.shops.hypeddit import HypedditSearch

GATE = "https://hypeddit.com/artist/track"


class TestHypedditErroredAkkumuliert(unittest.TestCase):
    def test_zweiter_aufruf_loescht_fehlerstatus_nicht(self):
        hs = HypedditSearch()
        fake = mock.Mock(status_code=429, text="")
        fake.raise_for_status.side_effect = requests.HTTPError("429")
        with mock.patch.object(hyp_mod.requests, "get", return_value=fake):
            self.assertIsNone(hs.resolve_gate_url(GATE))
        self.assertTrue(hs.errored)
        # Fallback-Suche laeuft sauber durch (keine Kandidaten) — der
        # Fehlerstatus des Gate-Versuchs muss ueberleben.
        with mock.patch.object(hs, "_ddg_search", return_value=[]):
            self.assertIsNone(hs.find_track_url("MBK", "Paranoia"))
        self.assertTrue(hs.errored)


class TestBeatportReleaseFetchNone(unittest.TestCase):
    def test_none_von_fetch_release_tracks_setzt_errored(self):
        bp = BeatportSearch(auth=object())
        release = {"release_id": 1, "name": "Paranoia", "release_date": "2023",
                   "artists": [{"artist_name": "MBK"}]}
        with mock.patch.object(bp, "_search", return_value=[]), \
             mock.patch.object(bp, "_search_releases", return_value=[release]), \
             mock.patch.object(bp, "_fetch_release_tracks", return_value=None):
            result = bp.find_upgrade("MBK", "Paranoia", 157)
        self.assertIsNone(result)
        self.assertTrue(bp.errored)


class _FakeCfg:
    def __init__(self, extra=None):
        self._d = {
            "playlist_url": "https://open.spotify.com/playlist/x",
            "spotify_client_id": "id", "spotify_client_secret": "sec",
            "spotify_redirect_uri": "http://127.0.0.1:8888/callback",
        }
        self._d.update(extra or {})

    def __getitem__(self, key):
        return self._d.get(key, "")

    def get(self, key, default=None):
        return self._d.get(key, default)


class TestBeatportAutoDisableFlag(unittest.TestCase):
    def _finder(self, extra):
        with mock.patch.object(ef_mod, "Config", return_value=_FakeCfg(extra)):
            return ExtendedFinder()

    # Umgestellt 01.12.2026 (Skip-Liste je Quellen-Satz): statt eines Flags
    # "Suche unvollstaendig" fehlt Beatport im Quellen-Satz des Eintrags und
    # der Track wird nachgesucht, sobald Beatport aktiv ist.
    def test_fehlende_credentials_nehmen_beatport_aus_dem_quellen_satz(self):
        finder = self._finder({"beatport_username": "", "beatport_password": ""})
        self.assertFalse(finder._beatport_active)
        self.assertNotIn("beatport", finder._active_sources())

    def test_mit_credentials_sucht_beatport_mit(self):
        finder = self._finder({"beatport_username": "u", "beatport_password": "p"})
        self.assertIn("beatport", finder._active_sources())


class TestSwapInPlaylist(unittest.TestCase):
    def _finder(self):
        f = ExtendedFinder.__new__(ExtendedFinder)
        f._playlist_lock = threading.Lock()
        f._remove_on_found = True
        f._log = lambda *a, **k: None
        return f

    def test_api_fehler_liefert_false(self):
        sp = mock.Mock()
        sp.playlist_items.side_effect = requests.ConnectionError("weg")
        ok = self._finder()._swap_in_playlist(sp, "pl", "old", "new")
        self.assertFalse(ok)

    def test_erfolg_liefert_true(self):
        sp = mock.Mock()
        sp.playlist_items.return_value = {
            "items": [{"track": {"id": "old"}}], "next": None,
        }
        ok = self._finder()._swap_in_playlist(sp, "pl", "old", "new")
        self.assertTrue(ok)
        sp.playlist_add_items.assert_called_once()
        sp.playlist_remove_all_occurrences_of_items.assert_called_once()


if __name__ == "__main__":
    unittest.main()
