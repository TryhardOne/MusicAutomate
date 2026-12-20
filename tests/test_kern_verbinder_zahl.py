"""Verbinder neben einer Zahl (Audit 04.12.2026, Welle 2, K2-offen).

Anlass: Der Nachtrag zu KT-05 liess einen Verbinder ('and', 'n', '&',
'+') nur noch wegfallen, wenn er ZWISCHEN zwei Titelwoertern steht. Im Kern
zaehlen Woerter mit Ziffer nicht als Titelwort (utils._title_words), im
Spotify-Schritt (SpotifySearch._title_words) aber schon. 'Vitamin N 2' gegen
'Vitamin 2 - Extended Mix' galt deshalb bei Spotify als derselbe Titel
('n' zwischen 'vitamin' und '2'), im Kern und allen anderen Shops nicht
('n' am Rand) — und der Spotify-Schritt tauscht direkt in der Playlist.
Der Ausgangsstand lehnte alle drei Faelle ab.

Ursache: zwei Regeln fuer 'innen' — der Verbinder-Baustein
(_drop_inner_connectors) nahm jedes Nicht-Verbinder-Wort als Nachbarn, auch
eine Zahl.

Absicht: EINE Regel. Ein Wort mit Ziffer ist kein Titelwort und verankert
keinen Verbinder; das gilt im Baustein selbst und damit in allen Wegen.
Gegenproben: Verbinder zwischen zwei Woertern passen weiter, auch mit einer
Zahl im Titel; derselbe Titel mit Zahl findet weiter seinen Extended Mix.
"""
import os
import unittest

os.environ.setdefault("PYTHON_KEYRING_BACKEND", "keyring.backends.null.Keyring")

from musicautomate.shops.utils import (
    _drop_inner_connectors, _same_word_lists, _title_words, base_title_ratio,
    clean_base_title,
)
from musicautomate.shops.spotify_search import SpotifySearch
from tests.test_kern_titel_1204 import _bc_title_ok, _hardtunes, _sc, _spotify

ARTISTS = ["Mike Test"]

# (Spotify-Titel, Titel des Kandidaten) — andere Titel desselben Artists.
ZAHL_RAND = (
    ("Vitamin N 2", "Vitamin 2"),
    ("2 And Then", "2 Then"),
    ("Rave N 2000", "Rave 2000"),
)


class TestVerbinderNebenZahlIstEinWort(unittest.TestCase):

    def test_spotify_tauscht_nicht(self):
        """Nachstellung des Befunds: 180 s gegen 300 s, gleicher Artist."""
        for a, b in ZAHL_RAND:
            with self.subTest(a=a):
                res, _q = _spotify(a, 180, [(b + " - Extended Mix", 300)], ARTISTS)
                self.assertIsNone(res)

    def test_spotify_title_ok(self):
        sps = SpotifySearch.__new__(SpotifySearch)
        for a, b in ZAHL_RAND:
            for cand in (b + " - Extended Mix", b + " (Extended Mix)"):
                with self.subTest(a=a, cand=cand):
                    self.assertFalse(sps._title_ok(a, cand))

    def test_kern_und_andere_shops(self):
        for a, b in ZAHL_RAND:
            cand = b + " (Extended Mix)"
            with self.subTest(a=a):
                self.assertEqual(base_title_ratio(clean_base_title(a), clean_base_title(cand)), 0)
                self.assertFalse(_same_word_lists(_title_words(clean_base_title(a)),
                                                  _title_words(clean_base_title(cand))))
                self.assertIsNone(_sc(a, "Mike Test - " + cand, ARTISTS))
                self.assertIsNone(_hardtunes("Mike Test", a, "Mike Test - " + cand))
                self.assertFalse(_bc_title_ok(a, cand))

    def test_baustein_zahl_verankert_nicht(self):
        self.assertEqual(_drop_inner_connectors(["vitamin", "n", "2"]), ["vitamin", "n", "2"])
        self.assertEqual(_drop_inner_connectors(["2", "and", "then"]), ["2", "and", "then"])
        self.assertEqual(_drop_inner_connectors(["2k26", "n", "2"]), ["2k26", "n", "2"])
        # zwischen zwei Woertern faellt er weiter, auch mit Zahl daneben
        self.assertEqual(_drop_inner_connectors(["hip", "n", "2", "hop"]), ["hip", "2", "hop"])
        self.assertEqual(_drop_inner_connectors(["night", "and", "day", "2"]), ["night", "day", "2"])


class TestGegenproben(unittest.TestCase):
    """Die Regel aus k2 bleibt: Verbinder zwischen zwei Woertern fallen weg,
    auch wenn der Titel eine Zahl traegt; derselbe Titel passt immer."""

    PASSEN = (
        ("Night & Day", "Night and Day"),
        ("Night and Day", "Night Day"),
        ("Hip N Hop", "Hip Hop"),
        ("Rock 'n' Roll", "Rock N Roll"),
        ("Night & Day 2", "Night Day 2"),
        ("Hip N Hop 2000", "Hip Hop 2000"),
        ("Vitamin N 2", "Vitamin N 2"),
        ("2 And Then", "2 And Then"),
        ("Rave N 2000", "Rave N 2000"),
    )

    def test_passt_in_allen_wegen(self):
        sps = SpotifySearch.__new__(SpotifySearch)
        for a, b in self.PASSEN:
            cand = b + " (Extended Mix)"
            with self.subTest(a=a, b=b):
                self.assertTrue(sps._title_ok(a, cand))
                self.assertGreaterEqual(base_title_ratio(clean_base_title(a), clean_base_title(cand)), 92)
                self.assertIsNotNone(_sc(a, "Mike Test - " + cand, ARTISTS))
                self.assertIsNotNone(_hardtunes("Mike Test", a, "Mike Test - " + cand))
                self.assertTrue(_bc_title_ok(a, cand))

    def test_spotify_findet_extended(self):
        for a, b in self.PASSEN:
            with self.subTest(a=a):
                res, _q = _spotify(a, 180, [(b + " - Extended Mix", 300)], ARTISTS)
                self.assertIsNotNone(res)

    def test_andere_zahl_bleibt_anderer_titel(self):
        sps = SpotifySearch.__new__(SpotifySearch)
        self.assertFalse(sps._title_ok("Hip N Hop 2", "Hip Hop 3 (Extended Mix)"))
        res, _q = _spotify("Night & Day 2", 180, [("Night Day 3 - Extended Mix", 300)], ARTISTS)
        self.assertIsNone(res)


class TestUndZeichenFaelltImmerWeg(unittest.TestCase):
    """Bekannte Grenze, Welle 2 (04.12.2026).

    Anlass: Die Randregel aus KT-05/K2-offen gilt nur fuer die Verbinder-
    WOERTER 'and'/'n'. '&' und '+' streicht normalize schon in
    clean_base_title, bevor der Wortvergleich laeuft — 'Vitamin & 2',
    '& Then' und 'Vitamin &' passen deshalb auf 'Vitamin 2', 'Then',
    'Vitamin' (schon so im Ausgangsstand; in einem Korpus echter Titel kommt
    die Form nicht vor).
    Ursache: normalize ersetzt jedes Sonderzeichen durch ein Leerzeichen;
    die Basis-Titel sind zugleich die Suchanfrage aller Shops.
    Absicht: bewusst NICHT geaendert (eine Aenderung an normalize/
    clean_base_title aendert Anfrage und Vergleich in allen Shops, ohne
    belegten falschen Fund). Der Waechter haelt fest, dass alle Wege gleich
    entscheiden — EINE Regel, wie bei K2-offen — und dass das README stimmt.
    Hardtunes prueft zusaetzlich mit eigener Logik und lehnt die Randformen
    ab (strenger, anderes Paket) — dort nicht Teil dieses Waechters.
    """

    PAARE = (
        ("Vitamin & 2", "Vitamin 2"),
        ("2 & Then", "2 Then"),
        ("Vitamin + 2", "Vitamin 2"),
        ("& Then", "Then"),
        ("Vitamin &", "Vitamin"),
        ("Night & Day", "Night Day"),
        ("Rock & Roll", "Rock"),
    )

    def test_alle_wege_entscheiden_gleich(self):
        sps = SpotifySearch.__new__(SpotifySearch)
        for a, b in self.PAARE:
            cand = b + " (Extended Mix)"
            with self.subTest(a=a):
                kern = _same_word_lists(_title_words(clean_base_title(a)),
                                        _title_words(clean_base_title(cand)))
                res, _q = _spotify(a, 180, [(b + " - Extended Mix", 300)], ARTISTS)
                self.assertEqual(sps._title_ok(a, cand), kern)
                self.assertEqual(res is not None, kern)
                self.assertEqual(_sc(a, "Mike Test - " + cand, ARTISTS) is not None, kern)
                self.assertEqual(_bc_title_ok(a, cand), kern)

    def test_readme_beispiel(self):
        """README: '& and + are always dropped ... Vitamin & 2 = Vitamin 2'."""
        self.assertEqual(clean_base_title("Vitamin & 2"), clean_base_title("Vitamin 2"))
        self.assertEqual(clean_base_title("Vitamin + 2"), clean_base_title("Vitamin 2"))

    def test_hardtunes_strenger_mit_und_zeichen(self):
        """Fehler (Welle 2): Das README nannte die '&'-Grenze fuer
        alle Shops, Hardtunes liest '&' aber als 'and' und lehnt '&' am Rand
        oder neben einer Zahl ab ('+' nicht). Der Waechter haelt das Verhalten
        fest und dass das README die Ausnahme nennt (sichere Seite, kein
        falscher Fund)."""
        for a, b in (("Vitamin & 2", "Vitamin 2"), ("2 & Then", "2 Then"),
                     ("& Then", "Then"), ("Vitamin &", "Vitamin")):
            with self.subTest(a=a):
                self.assertIsNone(_hardtunes("Mike Test", a, "Mike Test - " + b + " (Extended Mix)"))
        for a, b in (("Vitamin + 2", "Vitamin 2"), ("Night & Day", "Night Day")):
            with self.subTest(a=a):
                self.assertIsNotNone(_hardtunes("Mike Test", a, "Mike Test - " + b + " (Extended Mix)"))
        readme = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "README.md")
        with open(readme, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("*Vitamin & 2* = *Vitamin 2*, *& Then* = *Then*; Hardtunes reads `&` as *and* "
                      "and keeps it there", text)


if __name__ == "__main__":
    unittest.main()
