"""Nachtrag zu Audit 30.11.2026, hypeddit.py:319:
der neue Titelschluessel _title_key lief ueber _normalize_strict, das nur
[a-z0-9] behaelt. Kyrillische, griechische und japanische Titel schrumpften
auf ihre lateinischen Reste ('Ночь (Original Mix)' -> '', 'Любовь 2' -> '2').
Folge: fremde Titel desselben Artists galten in Pass 1 und in
resolve_gate_url als Fund, ein exakter Titel 'Страшно' dagegen nie.

Jetzt fallen nur Satzzeichen weg, Schriftzeichen jeder Schrift bleiben.
"""

import unittest
from unittest import mock

from musicautomate.shops.hypeddit import HypedditSearch

URL = "https://hypeddit.com/x/gate"


def _find(gate_artist, gate_title, artist, title):
    hs = HypedditSearch()
    tracks = [{"title": gate_title, "artist": gate_artist, "genre": "",
               "uid": "u1", "hypeddit_url": URL}]
    with mock.patch.object(hs, "search", return_value=tracks):
        return hs, hs.find_track_url(artist, title, all_artists=[artist])


def _resolve(gate_artist, gate_title, artist, title):
    hs = HypedditSearch()
    hs._fetch_track_info = lambda u: {
        "title": gate_title, "artist": gate_artist, "genre": "",
        "uid": "u1", "has_download": True,
    }
    return hs, hs.resolve_gate_url(URL, artist, title, all_artists=[artist])


FREMDE_PAARE = [
    # (Artist, Spotify-Titel, Gate-Titel)
    ("Shortparis", "Ночь (Original Mix)", "День (Original Mix)"),
    ("Shortparis", "Любовь 2", "Другое 2"),
    ("Shortparis", "Страшно (Remix)", "Весело (Remix)"),
    ("Shortparis", "Страшно 2", "Яблонный сад 2"),
    ("Kizaru", "Дежавю - Extended Mix", "Наркотики (Extended Mix)"),
    ("Kenji", "夜 (Extended Mix)", "朝 (Extended Mix)"),
    ("Kenji", "夜 - Extended Mix", "朝 (Extended Mix)"),
    ("YOASOBI", "夜に駆ける (Remix)", "アイドル (Remix)"),
    ("Kenji", "Ελπίδα VIP", "Αγάπη VIP"),
]

GLEICHE_PAARE = [
    ("Shortparis", "Страшно", "Страшно"),
    ("Shortparis", "Ночь - Original Mix", "Ночь"),
    ("Shortparis", "Ночь", "Ночь (Original Mix)"),
    ("Kizaru", "Дежавю - Extended Mix", "Дежавю (Extended Mix)"),
    ("YOASOBI", "夜に駆ける", "夜に駆ける"),
]


class TestNichtLateinischeTitel(unittest.TestCase):
    def test_fremder_titel_ist_kein_fund(self):
        """Audit 30.11.2026, hypeddit.py:319: ein fremder
        kyrillischer/japanischer/griechischer Titel desselben Artists galt
        in Pass 1 als Fund, weil nur 'original mix', '2' o.ae. uebrig blieb."""
        for artist, sp, gate in FREMDE_PAARE:
            with self.subTest(weg="find", sp=sp, gate=gate):
                hs, url = _find(artist, gate, artist, sp)
                self.assertIsNone(url)
                self.assertFalse(hs.errored)
            with self.subTest(weg="resolve", sp=sp, gate=gate):
                hs, url = _resolve(artist, gate, artist, sp)
                self.assertIsNone(url)
                self.assertFalse(hs.errored)

    def test_gleicher_titel_bleibt_fund(self):
        """Audit 30.11.2026, hypeddit.py:319: der exakte Titel
        'Страшно' ergab einen leeren Schluessel und war nie ein Fund."""
        for artist, sp, gate in GLEICHE_PAARE:
            with self.subTest(weg="find", sp=sp, gate=gate):
                _, url = _find(artist, gate, artist, sp)
                self.assertEqual(url, URL)
            with self.subTest(weg="resolve", sp=sp, gate=gate):
                _, url = _resolve(artist, gate, artist, sp)
                self.assertEqual(url, URL)

    def test_lateinische_formen_bleiben(self):
        """Gegenprobe: die Formvarianten (Bindestrich/Klammer) und die ø-Faltung
        (Trypdø/Trypdo) passen weiter."""
        faelle = [
            ("Kaiserdisco", "Recalibrate - Original Mix", "Recalibrate (Original Mix)"),
            ("Kaiserdisco", "Recalibrate - Original Mix", "Recalibrate [FREE DOWNLOAD]"),
            ("Kaiserdisco", "Don't Stop", "Don’t Stop"),
            ("Kaiserdisco", "Halloween - Sub Zero Project Remix", "Halloween [Sub-Zero Project Remix]"),
            ("Kaiserdisco", "Sub_Zero", "Sub Zero"),
        ]
        for artist, sp, gate in faelle:
            with self.subTest(sp=sp, gate=gate):
                _, url = _find(artist, gate, artist, sp)
                self.assertEqual(url, URL)
        _, url = _find("Trypdo", "The Cult", "Trypdø", "The Cult")
        self.assertEqual(url, URL)
        _, url = _find("Kaiserdisco", "Recalibrated", "Kaiserdisco", "Recalibrate")
        self.assertIsNone(url)


if __name__ == "__main__":
    unittest.main()
