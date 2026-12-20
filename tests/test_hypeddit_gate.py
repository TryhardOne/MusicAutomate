"""Tests fuer HypedditSearch.resolve_gate_url — die Validierung einer BEKANNTEN
Gate-URL (aus SoundClouds purchase_url) ohne DDG-Discovery.

Hintergrund (Trypdø - The Cult): DuckDuckGo liefert die Track-Gate-Seite gar
nicht zurueck, obwohl SoundCloud exakt darauf verlinkt. resolve_gate_url nutzt
die von SoundCloud gelieferte purchase_url direkt und bestaetigt nur, dass es ein
echtes Free-Download-Gate ist.

Lauf: py -m unittest tests.test_hypeddit_gate -v
"""

import unittest

from musicautomate.shops.hypeddit import HypedditSearch

GATE = "https://hypeddit.com/trypd/thecult"


class ResolveGateUrlTests(unittest.TestCase):
    def test_returns_url_when_gate_has_free_download(self):
        hs = HypedditSearch()
        hs._fetch_track_info = lambda u: {
            "title": "The Cult", "artist": "Trypdø", "genre": "",
            "uid": "z", "has_download": True,
        }
        # Audit 30.11.2026, hypeddit.py:383: ohne Artist/Titel ist das Gate
        # nicht pruefbar (fail-closed) — der Fund braucht den gesuchten Track.
        self.assertEqual(hs.resolve_gate_url(GATE, "Trypdø", "The Cult"), GATE)
        self.assertFalse(hs.errored)

    def test_none_when_page_has_no_download(self):
        hs = HypedditSearch()
        hs._fetch_track_info = lambda u: {"has_download": False}
        self.assertIsNone(hs.resolve_gate_url(GATE))

    def test_none_and_no_fetch_for_non_hypeddit_url(self):
        hs = HypedditSearch()
        calls = []
        hs._fetch_track_info = lambda u: calls.append(u) or {"has_download": True}
        self.assertIsNone(hs.resolve_gate_url("https://toneden.io/foo/bar"))
        self.assertEqual(calls, [])  # darf fremde Domains gar nicht erst laden

    def test_none_when_fetch_returns_none(self):
        hs = HypedditSearch()
        hs._fetch_track_info = lambda u: None
        self.assertIsNone(hs.resolve_gate_url(GATE))

    def test_errored_set_on_fetch_exception(self):
        hs = HypedditSearch()
        def boom(u):
            raise RuntimeError("netz")
        hs._fetch_track_info = boom
        self.assertIsNone(hs.resolve_gate_url(GATE))
        self.assertTrue(hs.errored)

    def test_empty_url_returns_none(self):
        hs = HypedditSearch()
        self.assertIsNone(hs.resolve_gate_url(""))


if __name__ == "__main__":
    unittest.main()
