"""Gemeinsame Längen-Obergrenze für alle Shops (Audit 04.12.2026, QU-05).

Anlass: Die Grenze „höchstens das 2,5-fache der Quelle oder 10 Minuten mehr"
stand nur im Spotify-Schritt (spotify_search.py). Bandcamp, Hardtunes und
Blackreaper kannten keine Obergrenze: ein gleichnamiger DJ-Mix oder
Album-Stream galt dort als „längere Fassung".
Ursache: Die Regel war eine lokale Rechnung in SpotifySearch.find_upgrade.
Absicht: EINE Regel im Kern (utils.exceeds_max_len) mit denselben Konstanten,
die der Spotify-Schritt unverändert benutzt und die die Shops übernehmen
können, ohne eine zweite Grenze zu erfinden.
"""
import unittest

from musicautomate.shops import spotify_search, utils


class TestExceedsMaxLen(unittest.TestCase):
    def test_grenze_ist_das_groessere_von_faktor_und_zuschlag(self):
        """Kurze Quelle: die 10 Minuten Zuschlag bestimmen die Grenze (180 s → 780 s)."""
        self.assertFalse(utils.exceeds_max_len(180, 400))
        self.assertFalse(utils.exceeds_max_len(180, 780))
        self.assertTrue(utils.exceeds_max_len(180, 781))

    def test_lange_quelle_faktor_bestimmt(self):
        """Lange Quelle: der Faktor 2,5 bestimmt die Grenze (600 s → 1500 s)."""
        self.assertFalse(utils.exceeds_max_len(600, 1500))
        self.assertTrue(utils.exceeds_max_len(600, 1501))

    def test_dj_mix_ist_zu_lang(self):
        """Der Fall aus dem Audit vom 30.11.2026: gleichnamiger 60-Minuten-Track."""
        self.assertTrue(utils.exceeds_max_len(200, 3600))

    def test_kandidat_ohne_laenge_keine_aussage(self):
        """Ohne Kandidatenlänge gibt es keine Aussage – das entscheidet der Aufrufer."""
        self.assertFalse(utils.exceeds_max_len(200, 0))
        self.assertFalse(utils.exceeds_max_len(200, None))

    def test_quelle_ohne_laenge_zaehlt_als_null(self):
        """Wie bisher im Spotify-Schritt: ohne Quelllänge gilt der Zuschlag allein."""
        self.assertFalse(utils.exceeds_max_len(0, 600))
        self.assertTrue(utils.exceeds_max_len(0, 601))
        self.assertTrue(utils.exceeds_max_len(None, 601))


class TestEineRegelFuerAlle(unittest.TestCase):
    def test_konstanten_stehen_im_kern_und_bleiben_im_spotify_modul_erreichbar(self):
        self.assertEqual(utils.MAX_LEN_FACTOR, 2.5)
        self.assertEqual(utils.MAX_EXTRA_SECONDS, 600)
        self.assertIs(spotify_search.MAX_LEN_FACTOR, utils.MAX_LEN_FACTOR)
        self.assertIs(spotify_search.MAX_EXTRA_SECONDS, utils.MAX_EXTRA_SECONDS)

    def test_spotify_schritt_benutzt_die_regel_des_kerns(self):
        """Wird die Regel im Kern verschärft, folgt der Spotify-Schritt – es gibt keine zweite Rechnung."""
        class _Sp:
            def search(self, q, type="track", limit=50, **kw):
                return {"tracks": {"items": [{
                    "id": "c1", "name": "Paranoia - Extended Mix", "duration_ms": 300_000,
                    "artists": [{"name": "Mike Test"}],
                    "external_urls": {"spotify": "https://open.spotify.com/track/c1"},
                }]}}

        def find():
            s = spotify_search.SpotifySearch(_Sp(), log=lambda *_a, **_k: None)
            return s.find_upgrade("Mike Test", "Paranoia", 200, exclude_id="x", all_artists=["Mike Test"])

        self.assertIsNotNone(find())
        original = utils.exceeds_max_len
        self.addCleanup(setattr, spotify_search, "exceeds_max_len", original)
        spotify_search.exceeds_max_len = lambda src, cand: True
        self.assertIsNone(find())


if __name__ == "__main__":
    unittest.main()
