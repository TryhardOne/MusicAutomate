"""Hypeddit: Netz-/HTTP-Fehler muessen errored setzen, nicht "kein Treffer" —
ausser 404/410 (Seite weg, endgueltig; siehe _is_gone, 13.10.2026).

Audit 2026-08-30: _fetch_track_info fing
RequestException intern ab und gab bei status != 200 ebenfalls None
zurueck — die errored-Handler in search() und resolve_gate_url() waren
toter Code. Ein 429/Timeout galt als "keine Track-Seite" und der Track
landete dauerhaft in der Skip-Liste.
"""

import unittest
from unittest import mock

import requests

from musicautomate.shops import hypeddit as hyp_mod
from musicautomate.shops.hypeddit import HypedditSearch

GATE = "https://hypeddit.com/artist/track"


class TestErroredPropagation(unittest.TestCase):
    def _gate(self, **request_mock):
        hs = HypedditSearch()
        with mock.patch.object(hyp_mod.requests, "get", **request_mock):
            result = hs.resolve_gate_url(GATE)
        return hs, result

    def test_verbindungsfehler_setzt_errored(self):
        hs, result = self._gate(side_effect=requests.ConnectionError("weg"))
        self.assertIsNone(result)
        self.assertTrue(hs.errored)

    def test_http_429_setzt_errored(self):
        fake = mock.Mock(status_code=429, text="")
        fake.raise_for_status.side_effect = requests.HTTPError("429")
        hs, result = self._gate(return_value=fake)
        self.assertIsNone(result)
        self.assertTrue(hs.errored)

    def test_echte_seite_ohne_gate_ist_kein_fehler(self):
        # Umgestellt 04.12.2026: eine Hypeddit-Seite (og:site_name)
        # ohne Gate-Daten bleibt "keine Track-Seite"; eine Seite ohne den
        # Rahmen von Hypeddit ist seitdem unvollstaendig (errored).
        fake = mock.Mock(status_code=200, text='<html><head><meta property="og:site_name" content="Hypeddit">'
                                               "</head>nur eine Seite</html>")
        fake.raise_for_status = mock.Mock()
        hs, result = self._gate(return_value=fake)
        self.assertIsNone(result)
        self.assertFalse(hs.errored)

    def test_search_setzt_errored_bei_http_fehler(self):
        hs = HypedditSearch()
        fake = mock.Mock(status_code=503, text="")
        fake.raise_for_status.side_effect = requests.HTTPError("503")
        with mock.patch.object(hs, "_ddg_search", return_value=[GATE]), \
             mock.patch.object(hyp_mod.requests, "get", return_value=fake):
            tracks = hs.search("MBK Paranoia")
        self.assertEqual(tracks, [])
        self.assertTrue(hs.errored)

    def test_http_404_kandidat_ist_kein_transienter_fehler(self):
        """13.10.2026: DDG listet geloeschte Gates weiter (hypeddit.com/cczjz9,
        SMAC-U - Cloud 9). Ein 404 eines Kandidaten ist endgueltig, die Suche
        war vollstaendig — errored=True jagte den Track jeden Lauf erneut als
        "Unvollständig" durch alle Shops, statt ihn in die Skip-Liste zu lassen."""
        hs = HypedditSearch()
        fake = mock.Mock(status_code=404, text="")
        fake.raise_for_status.side_effect = requests.HTTPError(
            "404 Client Error: Not Found for url: https://hypeddit.com/cczjz9", response=fake)
        with mock.patch.object(hs, "_ddg_search", return_value=[GATE]), \
             mock.patch.object(hyp_mod.requests, "get", return_value=fake):
            tracks = hs.search("SMAC-U Cloud 9")
        self.assertEqual(tracks, [])
        self.assertFalse(hs.errored, "404 = Seite weg, kein transienter Fehler")

    def test_gate_404_ist_kein_transienter_fehler(self):
        fake = mock.Mock(status_code=404, text="")
        fake.raise_for_status.side_effect = requests.HTTPError("404", response=fake)
        hs, result = self._gate(return_value=fake)
        self.assertIsNone(result)
        self.assertFalse(hs.errored)

    def test_http_403_bleibt_transient(self):
        # Bot-Sperre/Rate-Limit o.ae.: weiter als unvollstaendig behandeln
        fake = mock.Mock(status_code=403, text="")
        fake.raise_for_status.side_effect = requests.HTTPError("403", response=fake)
        hs, result = self._gate(return_value=fake)
        self.assertIsNone(result)
        self.assertTrue(hs.errored)


if __name__ == "__main__":
    unittest.main()
