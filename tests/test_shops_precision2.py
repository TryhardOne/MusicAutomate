"""Shop-Praezision (Audit 2026-08-31).

- spotify_search.py:169: Remixer-Korroboration war ein Substring-Test
  gegen den ganzen Kandidatentitel — 'MBK Remix' matchte
  'Mbk Heem Remix' (fremder Remixer).
- beatport.py:305: leerer Basistitel auf beiden Seiten ergab
  token_sort_ratio 100 — fehlender Leer-Guard (Schwestermodule haben ihn).
- beatport_auth.py:163: _try_refresh verwarf den Refresh-Token bei JEDEM
  Nicht-200 — auch bei 429/5xx, wo der Token weiterhin gueltig ist; die
  Folge war ein unnoetiger voller Passwort-Login pro Lauf.
"""

import unittest
from unittest import mock

from musicautomate.shops import beatport_auth as ba_mod
from musicautomate.shops.beatport import BeatportSearch
from musicautomate.shops.beatport_auth import BeatportAuth
from musicautomate.shops.spotify_search import SpotifySearch


class TestRemixerKorroboration(unittest.TestCase):
    def setUp(self):
        self.sps = SpotifySearch(None)

    def test_fremder_remixer_mit_namens_teilmenge_wird_verworfen(self):
        self.assertFalse(self.sps._same_version(
            "Paranoia - MBK Remix", "Paranoia - Mbk Heem Remix",
        ))

    def test_gleicher_remixer_extended_passiert(self):
        self.assertTrue(self.sps._same_version(
            "Paranoia - MBK Remix", "Paranoia - MBK Extended Remix",
        ))


class TestBeatportLeerGuard(unittest.TestCase):
    def test_leerer_basistitel_bricht_ohne_suche_ab(self):
        bp = BeatportSearch(auth=object())
        with mock.patch.object(bp, "_search") as search:
            result = bp.find_upgrade("MBK", "Extended Mix", 100)
        self.assertIsNone(result)
        self.assertFalse(bp.errored)
        search.assert_not_called()


class TestRefreshTokenErhalt(unittest.TestCase):
    def _auth(self):
        a = BeatportAuth.__new__(BeatportAuth)
        a._log = lambda *aa, **k: None
        a._refresh_token = "RT"
        a._access_token = None
        a._expires_at = 0
        return a

    def test_503_behaelt_refresh_token(self):
        a = self._auth()
        fake = mock.Mock(status_code=503, text="Service Unavailable")
        with mock.patch.object(ba_mod.requests, "post", return_value=fake):
            self.assertFalse(a._try_refresh())
        self.assertEqual(a._refresh_token, "RT")

    def test_401_verwirft_refresh_token(self):
        a = self._auth()
        fake = mock.Mock(status_code=401, text="invalid_grant")
        with mock.patch.object(ba_mod.requests, "post", return_value=fake):
            self.assertFalse(a._try_refresh())
        self.assertIsNone(a._refresh_token)


if __name__ == "__main__":
    unittest.main()
