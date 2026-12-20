"""Zahlen-Tokens im Titel sind identitaetsrelevant (11.10.2026).

Fehlerbild: Der Spotify-Schritt tauschte 'TNT - MINDCONTROLLER 2K26' (167s) gegen
'Mindcontroller 2k20' (199s) — ein ANDERER Track. Der Basis-Titel-Vergleich
war rein fuzzy (token_sort_ratio > 90): 'mindcontroller 2k26' vs
'mindcontroller 2k20' unterscheidet sich in EINEM Zeichen und scort 94,7.
Dasselbe Gate steckt in allen Shop-Matchern (Beatport/Hardtunes/Blackreaper/
Bandcamp/SoundCloud) und im Library-Abgleich.

Regel: Nach clean_base_title muessen die Zahlen-Tokens beider Titel (Tokens mit
mindestens einer Ziffer: '2k26', '2.0', '2024', '2') als Menge identisch sein.
Fehlt eine Zahl auf einer Seite ('Toxic 2k20' vs 'Toxic'), ist es ebenfalls
kein Match — Praezision vor Recall (Modul-Docstring spotify_search.py).

Lauf: python -m pytest tests/test_numeric_title_tokens.py -q
"""

import unittest
from unittest import mock

from musicautomate.shops import utils
from musicautomate.shops.spotify_search import SpotifySearch


class TestNumericTokens(unittest.TestCase):
    def test_extrahiert_tokens_mit_ziffern(self):
        self.assertEqual(utils.numeric_tokens("Mindcontroller 2K26"), frozenset({"2k26"}))
        self.assertEqual(utils.numeric_tokens("Track 2.0"), frozenset({"2.0"}))
        self.assertEqual(utils.numeric_tokens("Anthem 2024"), frozenset({"2024"}))
        self.assertEqual(utils.numeric_tokens("Paranoia"), frozenset())
        self.assertEqual(utils.numeric_tokens(""), frozenset())

    def test_gleiche_zahlen_matchen_schreibweise_egal(self):
        self.assertTrue(utils.numeric_tokens_match("Mindcontroller 2K26", "mindcontroller 2k26"))
        self.assertTrue(utils.numeric_tokens_match("Paranoia", "Paranoia"))
        self.assertTrue(utils.numeric_tokens_match("Part 2", "Pt. 2"))
        # Zahl ab der ersten Ziffer: 'No.1' und 'No. 1' sind dieselbe Zahl.
        self.assertTrue(utils.numeric_tokens_match("Anthem No.1", "Anthem No. 1"))
        self.assertEqual(utils.numeric_tokens("Anthem No.1"), frozenset({"1"}))
        self.assertEqual(utils.numeric_tokens("Volume 2."), frozenset({"2"}))

    def test_andere_zahl_matcht_nicht(self):
        self.assertFalse(utils.numeric_tokens_match("Mindcontroller 2K26", "Mindcontroller 2k20"))
        self.assertFalse(utils.numeric_tokens_match("Track 2.0", "Track 3.0"))
        self.assertFalse(utils.numeric_tokens_match("Anthem 2024", "Anthem 2025"))
        self.assertFalse(utils.numeric_tokens_match("Song Part 2", "Song Part 1"))

    def test_fehlende_zahl_auf_einer_seite_matcht_nicht(self):
        self.assertFalse(utils.numeric_tokens_match("Toxic 2k20", "Toxic"))
        self.assertFalse(utils.numeric_tokens_match("Toxic", "Toxic 2k20"))


def _item(tid, name, dur_s, artists):
    return {
        "id": tid,
        "name": name,
        "duration_ms": dur_s * 1000,
        "artists": [{"name": a} for a in artists],
        "external_urls": {"spotify": f"https://open.spotify.com/track/{tid}"},
    }


class _FakeSpotify:
    def __init__(self, items):
        self._items = items

    def search(self, q, type="track", limit=50):
        return {"tracks": {"items": self._items}}


class TestSpotifyMindcontroller(unittest.TestCase):
    """Der Ausgangsfall, wie im Log (Spotify Treffer 2k20, 199s)."""

    def test_2k20_ist_kein_upgrade_von_2k26(self):
        sp = _FakeSpotify([
            _item("30a85KsU2OsEOcSGUj4wdM", "Mindcontroller 2k20", 199,
                  ["TNT", "Ruffneck", "Technoboy", "Tuneboy"]),
        ])
        sps = SpotifySearch(sp)
        self.assertIsNone(sps.find_upgrade("TNT", "MINDCONTROLLER 2K26", 167,
                                           all_artists=["TNT"]))
        # Kein Near-Miss: es war nie derselbe Track.
        self.assertIsNone(sps.not_longer_len)

    def test_echter_extended_derselben_zahl_passiert(self):
        sp = _FakeSpotify([
            _item("cand1", "Mindcontroller 2k26 - Extended Mix", 199, ["TNT"]),
        ])
        sps = SpotifySearch(sp)
        result = sps.find_upgrade("TNT", "MINDCONTROLLER 2K26", 167, all_artists=["TNT"])
        self.assertIsNotNone(result)
        self.assertEqual(result[2], "cand1")

    def test_title_ok_blockt_zahlenwechsel_direkt(self):
        sps = SpotifySearch(None)
        self.assertFalse(sps._title_ok("MINDCONTROLLER 2K26", "Mindcontroller 2k20"))
        self.assertTrue(sps._title_ok("MINDCONTROLLER 2K26", "Mindcontroller 2k26 - Extended Mix"))


class TestBeatportTitelfilter(unittest.TestCase):
    def test_andere_zahl_faellt_durch(self):
        from musicautomate.shops.beatport import BeatportSearch
        bp = BeatportSearch(auth=object())
        cands = [
            {"id": 1, "track_name": "Mindcontroller 2k20", "mix_name": "Extended Mix"},
            {"id": 2, "track_name": "Mindcontroller 2k26", "mix_name": "Extended Mix"},
        ]
        kept = bp._filter_by_title(cands, "MINDCONTROLLER 2K26")
        self.assertEqual([c["id"] for c in kept], [2])


class TestHardtunesTitelfilter(unittest.TestCase):
    # Slug passt zum Quelltitel (Hardtunes-Vorfilter) — entscheiden soll der
    # H1-Titelvergleich.
    URL = "https://www.hardtunes.com/tunes/1-tnt-mindcontroller-2k26"

    def _find(self, h1, title):
        from musicautomate.shops.hardtunes import HardtunesSearch
        ht = HardtunesSearch()
        with mock.patch.object(ht, "_search", return_value=[self.URL]), \
             mock.patch.object(ht, "_parse_page", return_value=(h1, h1, 310)):
            return ht.find_upgrade("TNT", title, 200)

    def test_andere_zahl_wird_verworfen(self):
        self.assertIsNone(self._find("TNT - Mindcontroller 2k20 (Extended Mix)",
                                     "Mindcontroller 2k26"))

    def test_gleiche_zahl_passiert(self):
        self.assertEqual(self._find("TNT - Mindcontroller 2k26 (Extended Mix)",
                                    "Mindcontroller 2k26"), (self.URL, 310))


class TestBlackreaperTitelfilter(unittest.TestCase):
    URL = "https://blackreaper.nl/products/123"

    def _find(self, h1, title):
        from musicautomate.shops import blackreaper as br_mod
        from musicautomate.shops.blackreaper import BlackreaperSearch
        br = BlackreaperSearch()
        html = f"<html><body><h1>{h1}</h1></body></html>"
        fake = mock.Mock(text=html, status_code=200)
        fake.raise_for_status = mock.Mock()
        with mock.patch.object(br, "_search", return_value=[self.URL]), \
             mock.patch.object(br_mod.requests, "get", return_value=fake):
            return br.find_upgrade("TNT", title, 200)

    def test_andere_zahl_wird_verworfen(self):
        self.assertIsNone(self._find("TNT - Mindcontroller 2k20 (Extended Mix)",
                                     "Mindcontroller 2k26"))

    def test_gleiche_zahl_passiert(self):
        self.assertEqual(self._find("TNT - Mindcontroller 2k26 (Extended Mix)",
                                    "Mindcontroller 2k26"), self.URL)


class TestBandcampTitelfilter(unittest.TestCase):
    URL = "https://x.bandcamp.com/track/mindcontroller"

    def _find(self, page_title, title):
        from musicautomate.shops.bandcamp import BandcampSearch
        bc = BandcampSearch()
        page = {"title": page_title, "artist": "TNT", "page_artist": None,
                "length": 400, "mix": None}
        with mock.patch.object(bc, "_search", return_value=[self.URL]), \
             mock.patch.object(bc, "_parse_page", return_value=page):
            return bc.find_upgrade("TNT", title, 190)

    def test_andere_zahl_wird_verworfen(self):
        self.assertIsNone(self._find("Mindcontroller 2k20", "Mindcontroller 2k26"))

    def test_gleiche_zahl_passiert(self):
        self.assertIsNotNone(self._find("Mindcontroller 2k26", "Mindcontroller 2k26"))


class TestSoundcloudTitelfilter(unittest.TestCase):
    URL = "https://soundcloud.com/tnt/mindcontroller"

    def _find(self, sc_title, title):
        from musicautomate.shops.soundcloud import SoundCloudSearch
        sc = SoundCloudSearch()
        with mock.patch.object(sc, "_search", return_value=[self.URL]), \
             mock.patch.object(sc, "_parse_page", return_value=(sc_title, "TNT")), \
             mock.patch.object(sc, "_check_download", return_value=self.URL + "/download"):
            return sc.find_download("TNT", title)

    def test_andere_zahl_wird_verworfen(self):
        self.assertIsNone(self._find("TNT - Mindcontroller 2k20 (Extended Mix)",
                                     "Mindcontroller 2k26"))

    def test_gleiche_zahl_passiert(self):
        self.assertIsNotNone(self._find("TNT - Mindcontroller 2k26 (Extended Mix)",
                                        "Mindcontroller 2k26"))

    def test_zahlen_in_klammer_qualifiern_blockieren_nicht(self):
        # SC-Uploads: Jahr/BPM/Katalognummer in Klammern sind kein Titelteil
        # (Review 11.10.2026).
        for sc_title in ("Bad Boys On The Dancefloor [FREE DL 2024]",
                         "TNT - Bad Boys On The Dancefloor (FREE DOWNLOAD 2024)",
                         "TNT - Bad Boys On The Dancefloor [200 BPM]",
                         "TNT - Bad Boys On The Dancefloor [HN042]"):
            with self.subTest(sc_title=sc_title):
                self.assertIsNotNone(self._find(sc_title, "Bad Boys On The Dancefloor"))

    def test_versionszahl_in_klammern_bleibt_gesperrt(self):
        self.assertIsNone(self._find("TNT - Mindcontroller (2k20)", "Mindcontroller 2k26"))
        self.assertIsNone(self._find("TNT - Mindcontroller 2k20 [FREE DL]", "Mindcontroller 2k26"))


if __name__ == "__main__":
    unittest.main()
