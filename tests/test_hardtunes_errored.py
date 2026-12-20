"""Hardtunes: 404/410 eines Kandidaten ist "kein Treffer", kein transienter
Fehler (utils.is_gone, 13.10.2026).

errored=True heisst fuer den ExtendedFinder "Suche unvollstaendig": der Track
landet nicht in der Skip-Liste und wird jeden Lauf erneut durch alle Shops
geschickt. Eine geloeschte Tunes-Seite (Suchindex listet sie noch) ist aber
endgueltig weg — die Suche war vollstaendig.
"""

import unittest
from unittest import mock

import requests

from musicautomate.shops import hardtunes as ht_mod
from musicautomate.shops.hardtunes import HardtunesSearch

URL = "https://www.hardtunes.com/tunes/12345-nightbreed-fire"
URL2 = "https://www.hardtunes.com/tunes/67890-nightbreed-fire"


def _http_response(status):
    fake = mock.Mock(status_code=status, text="")
    fake.raise_for_status.side_effect = requests.HTTPError(
        f"{status} Error for url: {URL}", response=fake)
    return fake


def _find_with_get(**get_mock):
    ht = HardtunesSearch()
    with mock.patch.object(ht, "_search", return_value=[URL]), \
         mock.patch.object(ht_mod.requests, "get", **get_mock), \
         mock.patch.object(ht_mod.traceback, "print_exc"):
        result = ht.find_upgrade("Nightbreed", "Fire", 200)
    return ht, result


class TestKandidatGone(unittest.TestCase):
    def test_404_ist_kein_transienter_fehler(self):
        ht, result = _find_with_get(return_value=_http_response(404))
        self.assertIsNone(result)
        self.assertFalse(ht.errored, "404 = Seite weg, Suche vollstaendig")

    def test_410_ist_kein_transienter_fehler(self):
        ht, result = _find_with_get(return_value=_http_response(410))
        self.assertIsNone(result)
        self.assertFalse(ht.errored)

    def test_503_bleibt_transient(self):
        ht, result = _find_with_get(return_value=_http_response(503))
        self.assertIsNone(result)
        self.assertTrue(ht.errored)

    def test_403_bleibt_transient(self):
        ht, result = _find_with_get(return_value=_http_response(403))
        self.assertIsNone(result)
        self.assertTrue(ht.errored)

    def test_verbindungsfehler_bleibt_transient(self):
        ht, result = _find_with_get(side_effect=requests.ConnectionError("weg"))
        self.assertIsNone(result)
        self.assertTrue(ht.errored)

    def test_naechster_kandidat_wird_nach_404_geprueft(self):
        ht = HardtunesSearch()
        gone = requests.HTTPError("404", response=_http_response(404))
        h1 = "Nightbreed - Fire (Extended Mix)"
        with mock.patch.object(ht, "_search", return_value=[URL, URL2]), \
             mock.patch.object(ht, "_parse_page", side_effect=[gone, (h1, h1, 310)]):
            result = ht.find_upgrade("Nightbreed", "Fire", 200)
        self.assertEqual(result, (URL2, 310))
        self.assertFalse(ht.errored)

    def test_log_nennt_http_status(self):
        lines = []
        ht = HardtunesSearch(log=lines.append)
        with mock.patch.object(ht, "_search", return_value=[URL]), \
             mock.patch.object(ht_mod.requests, "get", return_value=_http_response(404)):
            ht.find_upgrade("Nightbreed", "Fire", 200)
        self.assertTrue(any("existiert nicht mehr (HTTP 404)" in l for l in lines), lines)


if __name__ == "__main__":
    unittest.main()
