"""Hardtunes/Blackreaper: Vorfilter am Link (Audit 30.11.2026).

hardtunes.py:94: der Hardtunes-Vorfilter verlangte
normalize(Basistitel) mit '-' statt Leerzeichen als Teilstring des Links.
Hardtunes schreibt '&' als 'and' und laesst Punkte/Apostrophe weg — 'Raise &
Revolt' ('raise-revolt'), 'Mr. Brightside' ('mr.-brightside'), 'Brutal 8.0'
fielen ohne errored durch, der Track kam still in die Skip-Liste.
Zusatz 1 (blackreaper.py:104): die unscharfe Regel (b) liess bei Titeln wie
'Reapers'/'Blacks'/'Hoodies' das ganze Merch des Shops durch.
"""

import unittest
from unittest import mock

from musicautomate.shops import blackreaper as br_mod
from musicautomate.shops.blackreaper import BlackreaperSearch
from musicautomate.shops.hardtunes import HardtunesSearch

HT_BASE = "https://www.hardtunes.com/tunes/"
BR_BASE = "https://blackreaper.nl/products/"


def _hardtunes(title, slug, h1_title=None, artist="Angerfist"):
    ht = HardtunesSearch()
    url = f"{HT_BASE}{slug}/1"
    h1 = f"{artist} - {h1_title or title} (Extended Mix)"
    with mock.patch.object(ht, "_search", return_value=[url]), \
         mock.patch.object(ht, "_parse_page", return_value=(h1, h1, 330)) as parse:
        result = ht.find_upgrade(artist, title, 200)
    return ht, result, url, parse


class TestHardtunesVorfilter(unittest.TestCase):
    def test_sonderzeichen_im_titel_verwerfen_den_treffer_nicht(self):
        """Audit 30.11.2026, hardtunes.py:94: '&' (Slug 'and'), Punkt und
        Apostroph im Titel liessen die Nadel nie im Link stehen — der richtige
        Extended Mix wurde nie abgerufen, errored blieb False."""
        for title, slug in (
            ("Raise & Revolt", "angerfist-raise-and-revolt-extended-mix"),
            ("Rise & Fall", "angerfist-rise-and-fall-extended-mix"),
            ("Love & Hate", "angerfist-love-and-hate-extended-mix"),
            ("Lost & Found", "angerfist-lost-and-found-extended-mix"),
            ("Mr. Brightside", "angerfist-mr-brightside-extended-mix"),
            ("Mr. Bombastic", "angerfist-mr-bombastic-extended-mix"),
            ("Brutal 8.0", "angerfist-brutal-8-0-extended-mix"),
            ("Don't Stop", "angerfist-dont-stop-extended-mix"),
            ("Credit Card", "angerfist-credit-card-extended-mix"),
        ):
            with self.subTest(title=title):
                ht, result, url, _parse = _hardtunes(title, slug)
                self.assertEqual(result, (url, 330))
                self.assertFalse(ht.errored)

    def test_mix_wort_im_titelwort_verwirft_den_treffer_nicht(self):
        """Audit 30.11.2026, hardtunes.py:94: 'Meditation' wurde
        zur Nadel 'm-ation', 'Executioner' zu 'exe-ioner'."""
        for title, slug in (
            ("Meditation", "angerfist-meditation-extended-mix"),
            ("Executioner", "angerfist-executioner-extended-mix"),
            ("Persecution", "angerfist-persecution-extended-mix"),
        ):
            with self.subTest(title=title):
                _ht, result, url, _parse = _hardtunes(title, slug)
                self.assertEqual(result, (url, 330))

    def test_nicht_ascii_titel_wird_nicht_vorgefiltert(self):
        """Wie Hardtunes Umlaute im Link schreibt,
        ist unbekannt — im Zweifel abrufen."""
        _ht, _result, _url, parse = _hardtunes("Höllenfeuer", "angerfist-h-llenfeuer-extended-mix",
                                               h1_title="Hoellenfeuer")
        self.assertEqual(parse.call_count, 1)

    def test_fremde_links_bleiben_draussen(self):
        for title, slug in (
            ("Raise & Revolt", "unexist-time-to-say-goodbye-extended-mix"),
            ("Mr. Brightside", "osiris-destroy-all-humans-angerfist-remix-original-mix"),
        ):
            with self.subTest(title=title):
                _ht, result, _url, parse = _hardtunes(title, slug)
                self.assertIsNone(result)
                self.assertEqual(parse.call_count, 0)


def _br_fetched(title, handle, artist="Artist"):
    br = BlackreaperSearch()
    page = mock.Mock(status_code=200, text="<html><body><h1>Fremd - Anderes</h1></body></html>")
    page.raise_for_status = mock.Mock()
    with mock.patch.object(br, "_search", return_value=[BR_BASE + handle]), \
         mock.patch.object(br_mod.requests, "get", return_value=page) as get:
        br.find_upgrade(artist, title, 200)
    return get.call_count == 1


class TestBlackreaperShopVokabular(unittest.TestCase):
    MERCH = ("black-reaper-comic-hoodie-black", "deadly-guns-hardcore-nation-hoodie-black",
             "black-reaper-logo-beanie", "black-reaper-flag", "reaper-crew-shirt",
             "black-reaper-vinyl-bundle", "angerfist-poster", "artist-bomber-jacket")

    def test_plural_eines_shop_worts_holt_das_merch_nicht(self):
        """Audit 30.11.2026, Zusatz 1 (blackreaper.py:104): 'Reapers' gegen
        'reaper' (ratio 92.3) liess jedes Black-Reaper-Produkt durch — dieselbe
        Abruf-Flut, gegen die der Vorfilter gebaut wurde."""
        for title in ("Reapers", "Blacks", "Shirts", "Hoodies", "Flags", "Jackets", "Bombers",
                      "Posters", "Vinyls", "Bundled"):
            for handle in self.MERCH:
                with self.subTest(title=title, handle=handle):
                    self.assertFalse(_br_fetched(title, handle))

    def test_rettung_anderer_schreibungen_bleibt(self):
        for title, handle in (
            ("Hypnotized", "artist-hypnotised-extended-mix"),
            ("Colour", "artist-color-extended"),
            ("Kaleidoscope", "artist-kaleidescope"),
            ("Reapers", "artist-reapers-extended-mix"),
        ):
            with self.subTest(title=title):
                self.assertTrue(_br_fetched(title, handle))


if __name__ == "__main__":
    unittest.main()
