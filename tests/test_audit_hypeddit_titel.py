"""Audit 30.11.2026, hypeddit.py:319: Pass 1 verglich die Titel nur
mit _normalize, also mit Klammern, Bindestrichen und Apostrophen. Die
Spotify-Schreibweise 'Recalibrate - Original Mix' traf das richtige Gate
'Recalibrate (Original Mix)' nie; der Track landete still in der Skip-Liste.

Jetzt: strikte Normalisierung (Satzzeichen weg, Woerter und Reihenfolge
bleiben) und ein reines ' original mix' am Ende zaehlt auf beiden Seiten nicht.
"""

import unittest
from unittest import mock

from musicautomate.shops.hypeddit import HypedditSearch

URL = "https://hypeddit.com/kaiserdisco/x"


def _find(gate_title, sp_title, gate_artist="Kaiserdisco", artist="Kaiserdisco"):
    hs = HypedditSearch()
    tracks = [{"title": gate_title, "artist": gate_artist, "genre": "",
               "uid": "u1", "hypeddit_url": URL}]
    with mock.patch.object(hs, "search", return_value=tracks):
        return hs, hs.find_track_url(artist, sp_title, all_artists=[artist])


class TestTitelSchreibweisen(unittest.TestCase):
    def test_bindestrich_gegen_klammerform(self):
        """Audit 30.11.2026, hypeddit.py:319: Bindestrich- und Klammerform
        derselben Fassung galten als verschiedene Titel."""
        faelle = [
            ("Recalibrate (Original Mix)", "Recalibrate - Original Mix"),
            ("Recalibrate", "Recalibrate - Original Mix"),
            ("Recalibrate [FREE DOWNLOAD]", "Recalibrate - Original Mix"),
            ("Recalibrate (Original Mix)", "Recalibrate"),
            ("Recalibrate (Extended Mix)", "Recalibrate - Extended Mix"),
            ("Recalibrate [Extended Mix]", "Recalibrate - Extended Mix"),
            ("Halloween (Sub Zero Project Remix)", "Halloween - Sub Zero Project Remix"),
            ("Halloween [Sub Zero Project Remix]", "Halloween - Sub Zero Project Remix"),
            ("Halloween - Sub Zero Project Remix", "Halloween (Sub Zero Project Remix)"),
            ("Don’t Stop", "Don't Stop"),
        ]
        for gate, sp in faelle:
            with self.subTest(gate=gate, sp=sp):
                hs, url = _find(gate, sp)
                self.assertEqual(url, URL)
                self.assertFalse(hs.errored)

    def test_pass_2_mit_original_mix(self):
        """Audit 30.11.2026, hypeddit.py:319: 'Kaiserdisco - Halloween (Original
        Mix)' als Gate-Titel traf Spotify 'Halloween' nicht."""
        _, url = _find("Kaiserdisco - Halloween (Original Mix)", "Halloween", gate_artist="Uploader")
        self.assertEqual(url, URL)

    def test_andere_woerter_bleiben_verschieden(self):
        """Praezision: andere Fassung, anderer Titel oder anderer Remixer bleibt
        kein Match."""
        faelle = [
            ("Recalibrate (Extended Mix)", "Recalibrate"),
            ("Recalibrate", "Recalibrate - Extended Mix"),
            ("Recalibrated", "Recalibrate"),
            ("Halloween (Other Remix)", "Halloween - Sub Zero Project Remix"),
            ("Halloween (Sub Zero Project Remix)", "Halloween"),
            ("Halloween Night", "Halloween"),
            ("Original Mix", "Recalibrate - Original Mix"),
        ]
        for gate, sp in faelle:
            with self.subTest(gate=gate, sp=sp):
                _, url = _find(gate, sp)
                self.assertIsNone(url)


if __name__ == "__main__":
    unittest.main()
