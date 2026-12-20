"""Blackreaper: 404/410 einer Produktseite ist "kein Treffer", kein
transienter Fehler (utils.is_gone, 13.10.2026).

errored=True heisst fuer den ExtendedFinder "Suche unvollstaendig": der Track
landet nicht in der Skip-Liste und wird jeden Lauf erneut durch alle Shops
geschickt. Ein geloeschtes Produkt ist endgueltig weg.
"""

import unittest
from unittest import mock

import requests

from musicautomate.shops import blackreaper as br_mod
from musicautomate.shops.blackreaper import BlackreaperSearch

URL = "https://blackreaper.nl/products/123"
URL2 = "https://blackreaper.nl/products/456"


def _http_response(status):
    fake = mock.Mock(status_code=status, text="")
    fake.raise_for_status.side_effect = requests.HTTPError(
        f"{status} Error for url: {URL}", response=fake)
    return fake


def _ok_page(h1):
    fake = mock.Mock(status_code=200,
                     text=f"<html><body><h1>{h1}</h1></body></html>")
    fake.raise_for_status = mock.Mock()
    return fake


def _find(links, log=None, **get_mock):
    br = BlackreaperSearch(log=log)
    with mock.patch.object(br, "_search", return_value=links), \
         mock.patch.object(br_mod.requests, "get", **get_mock), \
         mock.patch.object(br_mod.traceback, "print_exc"):
        result = br.find_upgrade("Artist A", "Paranoia", 200)
    return br, result


class TestProduktGone(unittest.TestCase):
    def test_404_ist_kein_transienter_fehler(self):
        br, result = _find([URL], return_value=_http_response(404))
        self.assertIsNone(result)
        self.assertFalse(br.errored, "404 = Seite weg, Suche vollstaendig")

    def test_410_ist_kein_transienter_fehler(self):
        br, result = _find([URL], return_value=_http_response(410))
        self.assertIsNone(result)
        self.assertFalse(br.errored)

    def test_503_bleibt_transient(self):
        br, result = _find([URL], return_value=_http_response(503))
        self.assertIsNone(result)
        self.assertTrue(br.errored)

    def test_verbindungsfehler_bleibt_transient(self):
        br, result = _find([URL], side_effect=requests.ConnectionError("weg"))
        self.assertIsNone(result)
        self.assertTrue(br.errored)

    def test_naechster_link_wird_nach_404_geprueft(self):
        br, result = _find(
            [URL, URL2],
            side_effect=[_http_response(404), _ok_page("Artist A - Paranoia (Extended Mix)")],
        )
        self.assertEqual(result, URL2)
        self.assertFalse(br.errored)

    def test_log_nennt_http_status(self):
        lines = []
        _find([URL], log=lines.append, return_value=_http_response(410))
        self.assertTrue(any("existiert nicht mehr (HTTP 410)" in l for l in lines), lines)


if __name__ == "__main__":
    unittest.main()
