"""Leerer Basistitel ist nie ein Titel-Match (Audit 30.11.2026, bandcamp.py:215).

normalize leert kyrillische und japanische Schrift; rapidfuzz bewertet
token_sort_ratio('', '') mit 100. Bandcamp, SoundCloud, Blackreaper,
Hardtunes und Hypeddit (Pass 2) werteten so einen ANDEREN Track desselben
Artists als Fund ('Shortparis - Страшно' gegen 'Яблонный сад'), der
Spotify-Track wurde aus der Playlist entfernt. Beatport und Spotify hatten
den Leer-Guard schon.
"""

import unittest
from unittest import mock

from musicautomate.core.genre_detector import GenreDetector
from musicautomate.shops import blackreaper as br_mod
from musicautomate.shops.bandcamp import BandcampSearch
from musicautomate.shops.blackreaper import BlackreaperSearch
from musicautomate.shops.hardtunes import HardtunesSearch
from musicautomate.shops.hypeddit import HypedditSearch
from musicautomate.shops.soundcloud import SoundCloudSearch
from musicautomate.shops.utils import base_title_ratio, clean_base_title, normalize

PAARE = (
    ("Shortparis", "Страшно", "Яблонный сад"),
    ("Kizaru", "Дежавю", "Наркотики"),
    ("YOASOBI", "夜に駆ける", "アイドル"),
)


class TestBaseTitleRatio(unittest.TestCase):
    """Audit 30.11.2026, bandcamp.py:215: token_sort_ratio('', '') ist 100."""

    def test_leere_seite_ist_nie_ein_treffer(self):
        self.assertEqual(base_title_ratio("", ""), 0)
        self.assertEqual(base_title_ratio("fire", ""), 0)
        self.assertEqual(base_title_ratio("  ", "fire"), 0)
        self.assertEqual(base_title_ratio(None, "fire"), 0)

    def test_sonst_token_sort_ratio(self):
        self.assertEqual(base_title_ratio("fire", "fire"), 100)
        self.assertEqual(base_title_ratio("rages on fire", "fire rages on"), 100)
        self.assertLess(base_title_ratio("fire", "water"), 50)


class TestShopsLeererTitel(unittest.TestCase):
    def test_bandcamp(self):
        for artist, sp_title, cand in PAARE:
            with self.subTest(sp_title=sp_title):
                bc = BandcampSearch()
                data = {"title": cand, "artist": artist, "track_artist": None,
                        "page_artist": artist, "length": 400, "mix": None}
                with mock.patch.object(bc, "_search", return_value=["https://x.bandcamp.com/track/o"]), \
                     mock.patch.object(bc, "_parse_page", return_value=data):
                    self.assertIsNone(bc.find_upgrade(artist, sp_title, 200, all_artists=[artist]))

    def test_soundcloud(self):
        for artist, sp_title, cand in PAARE:
            with self.subTest(sp_title=sp_title):
                sc = SoundCloudSearch()
                url = "https://soundcloud.com/a/other"
                with mock.patch.object(sc, "_search", return_value=[url]), \
                     mock.patch.object(sc, "_parse_page", return_value=(f"{artist} - {cand}", artist)), \
                     mock.patch.object(sc, "_check_download", return_value=url):
                    self.assertIsNone(sc.find_download(artist, sp_title, all_artists=[artist]))

    def test_blackreaper(self):
        for artist, sp_title, cand in PAARE:
            with self.subTest(sp_title=sp_title):
                br = BlackreaperSearch()
                resp = mock.Mock(status_code=200,
                                 text=f"<html><h1>{artist} - {cand} (Extended Mix)</h1></html>")
                resp.raise_for_status = lambda: None
                with mock.patch.object(br, "_search", return_value=["https://blackreaper.nl/products/o"]), \
                     mock.patch.object(br_mod.requests, "get", return_value=resp):
                    self.assertIsNone(br.find_upgrade(artist, sp_title, 200, all_artists=[artist]))

    def test_hardtunes(self):
        """Audit 30.11.2026: der bisherige Test pruefte den Fix nicht – mit
        lateinischem Artist blieb der Artist im Kandidaten-Titel stehen, der
        Fall war schon vorher abgelehnt. Mit kyrillischem Artist ('Кино')
        war der Basistitel auf BEIDEN Seiten leer und galt als Treffer; der
        Link traegt Artist und Spotify-Titel, damit der Slug-Vorfilter
        durchlaesst (seit 04.12.2026 prueft er auch den Artist, HT-01)."""
        for artist, sp_title, cand in PAARE + (("Кино", "Группа крови", "Звезда по имени Солнце"),):
            with self.subTest(sp_title=sp_title):
                ht = HardtunesSearch()
                slug = normalize(clean_base_title(sp_title)).replace(" ", "-")
                artist_slug = normalize(artist).replace(" ", "-")
                with mock.patch.object(ht, "_search", return_value=[f"https://www.hardtunes.com/tunes/1-{artist_slug}-{slug}"]), \
                     mock.patch.object(ht, "_parse_page",
                                       return_value=(f"{artist} - {cand} (Extended Mix)", "", 400)) as pp:
                    self.assertIsNone(ht.find_upgrade(artist, sp_title, 200, all_artists=[artist]))
                pp.assert_called_once()

    def test_hypeddit_pass_2(self):
        for artist, sp_title, cand in PAARE:
            with self.subTest(sp_title=sp_title):
                h = HypedditSearch(log=lambda *_: None)
                tracks = [{"artist": "DJ Uploader", "title": f"{artist} - {cand}",
                           "hypeddit_url": "https://hypeddit.com/x/other"}]
                with mock.patch.object(h, "search", return_value=tracks):
                    self.assertIsNone(h.find_track_url(artist, sp_title, all_artists=[artist]))

    def test_hypeddit_pass_2_findet_weiter_den_echten_gate(self):
        h = HypedditSearch(log=lambda *_: None)
        tracks = [{"artist": "DJ Uploader", "title": "Angerfist - Raise Destroy", "hypeddit_url": "u"}]
        with mock.patch.object(h, "search", return_value=tracks):
            self.assertEqual(h.find_track_url("Angerfist", "Raise & Destroy", all_artists=["Angerfist"]), "u")

    def test_genre_detector_verifiziert_keinen_leeren_titel(self):
        gd = GenreDetector.__new__(GenreDetector)
        sp = mock.Mock()
        sp.artist.return_value = {"genres": ["russian post-punk"]}
        with mock.patch.object(gd, "_matches_any_rule", return_value=True, create=True):
            item = {"name": "Яблонный сад", "artists": [{"name": "Shortparis", "id": "x"}]}
            self.assertIsNone(gd._verified_hit_genres(sp, item, None, "Страшно"))
            item = {"name": "Paranoia", "artists": [{"name": "MBK", "id": "x"}]}
            self.assertEqual(gd._verified_hit_genres(sp, item, None, "Paranoia"),
                             ["russian post-punk"])


if __name__ == "__main__":
    unittest.main()
