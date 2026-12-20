"""Kern: Schreibvarianten, die verschiedene Woerter gleichsetzen (Audit
04.12.2026, neunte Welle, Paket w9, Teil 2; dazu ein alter Bestand seit
dem Stand basis).

Anlass (Messung, Stand vor und nach der sechsten Welle
verglichen): seit der sechsten Welle hebt base_title_ratio jedes
Paar, das die Wortpruefung bestanden hat, auf die Zahl der kanonischen Form
(100). Damit wurden 'Hoest' / 'Host', 'Venues' / 'Venus', 'Duell' / 'Dull',
'The Statues' / 'Status', 'Thin' / 'Thing' und 'Satin' / 'Sating' in den
strengen Quellen (Hardtunes, Blackreaper, Beatport) neu zum Treffer; an basis
hielt sie die rohe Zahl (88,9 bis 92,3) auf. Dazu seit basis: 'Good Morning'
fand 'Good Mourning' desselben Artists in jeder Quelle.

Ursache: utils._same_word_spelling setzt JEDES 'e' hinter a/o/u gleich
(gedacht fuer die Umschrift 'Ueber' / 'Uber') und jedes Wort auf '-in' mit
seinem '-ing' (gedacht fuer "Rollin'" / 'Rolling'); nach normalize ist weder
Umlaut noch Apostroph zu sehen. utils._spelling_canon machte aus JEDEM 'our'
ein 'or' ('mourning' = 'morning', 'fourth' = 'forth').

Absicht: (2a) jedes Paar aus _same_word_spelling ausser den Apostroph-Formen
der festen Liste ('til' / 'till') behaelt die rohe Zahl (_keeps_raw_ratio);
die Wortpruefung bleibt. (2b) 'our' = 'or' nur bei britischer Schreibung:
im Wort steht VOR dem 'our' schon ein Vokal ('colour', 'favourite',
'neighbour'); sonst ist es ein anderes Wort (Zahl 0 wie 'Night' / 'Light').
Geprueft am Kern und ueber die echten Titelpruefungen der Shops (Blackreaper
_same_track_title, Beatport _filter_by_title, Hardtunes-Schwelle 92 aus
hardtunes.py, Bandcamp _title_problem), ohne Netz.
"""
import unittest

from rapidfuzz import fuzz

from musicautomate.shops import utils
from musicautomate.shops.bandcamp import BandcampSearch
from musicautomate.shops.beatport import BeatportSearch
from musicautomate.shops.blackreaper import _same_track_title
from musicautomate.shops.utils import base_title_ratio, clean_base_title, normalize

# Schwelle von Hardtunes (hardtunes.py: base_title_ratio(...) < 92 -> verworfen).
HARDTUNES_MIN = 92


def _n(t):
    return normalize(clean_base_title(t))


def _beatport(sp, name):
    s = BeatportSearch(log=lambda *_: None, auth=object())
    return bool(s._filter_by_title([{"name": name, "mix_name": "Extended Mix"}], sp))


def _bandcamp(sp, name):
    return BandcampSearch._title_problem(_n(sp), f"{name} (Extended Mix)")[0] is None


# (Spotify, Shop, Soll-Zahl oder "roh", Blackreaper, Bandcamp, Beatport)
ROH = "roh"
TABELLE = [
    # 2a: Umschrift-e und angehaengtes g behalten die rohe Zahl
    ("Hoest", "Host", 88.9, False, False, False),
    ("Moest", "Most", 88.9, False, False, False),
    ("Guest", "Gust", 88.9, False, False, False),
    ("Duell", "Dull", 88.9, False, False, False),
    ("Gruen", "Grun", 88.9, False, False, False),
    ("Venues", "Venus", 90.9, False, True, True),
    ("Daemon", "Damon", 90.9, False, True, True),
    ("Truest", "Trust", 90.9, False, True, True),
    ("The Statues", "Status", 70.6, False, False, False),
    ("Ueber Alles", "Uber Alles", 95.2, True, False, True),
    ("Satin", "Sating", 90.9, False, True, True),
    ("Lovin", "Loving", 90.9, False, True, True),
    ("Thin", "Thing", 88.9, False, False, False),
    ("Goin", "Going", 88.9, False, False, False),
    ("Wild Thin", "Wild Thing", 94.7, True, False, True),
    ("Rollin", "Rolling", 92.3, True, True, True),
    ("Keep On Movin", "Keep On Moving", 96.3, True, True, True),
    # die Apostroph-Form der festen Liste bleibt angehoben
    ("Til Dawn", "Till Dawn", 100.0, True, False, True),
    # 2b: 'our' ohne Vokal davor ist ein anderes Wort
    ("Good Morning", "Good Mourning", 0.0, False, False, False),
    ("Fourth", "Forth", 0.0, False, False, False),
    ("Course", "Corse", 0.0, False, False, False),
    ("Pouring Rain", "Poring Rain", 0.0, False, False, False),
    ("Scouring", "Scoring", 0.0, False, False, False),
    # britische Schreibung bleibt eine Schreibvariante
    ("Colour", "Color", 100.0, True, True, True),
    ("Armour", "Armor", 100.0, True, True, True),
    ("Favourite Song", "Favorite Song", 100.0, True, True, True),
    ("Harbour Lights", "Harbor Lights", 100.0, True, True, True),
    ("Rumours", "Rumors", 100.0, True, True, True),
    ("Saviour", "Savior", 100.0, True, True, True),
    ("Neighbour", "Neighbor", 100.0, True, True, True),
    ("Behaviour", "Behavior", 100.0, True, True, True),
    ("Hypnotized", "Hypnotised", 100.0, True, True, True),
]


class TestKernZahl(unittest.TestCase):
    """base_title_ratio: rohe Zahl (2a), 0 (2b) oder 100 (bleibt), in beiden
    Richtungen."""

    def test_zahl(self):
        for sp, shop, soll, *_ in TABELLE:
            for a, b in ((sp, shop), (shop, sp)):
                with self.subTest(a=a, b=b):
                    zahl = base_title_ratio(_n(a), _n(b))
                    self.assertEqual(round(zahl, 1), soll)

    def test_rohe_zahl_ist_token_sort_ratio(self):
        """Wo die Zahl nicht 0 oder 100 ist, ist es die rohe Zahl."""
        for sp, shop, soll, *_ in TABELLE:
            if soll in (0.0, 100.0):
                continue
            with self.subTest(sp=sp, shop=shop):
                self.assertAlmostEqual(base_title_ratio(_n(sp), _n(shop)),
                                       fuzz.token_sort_ratio(_n(sp), _n(shop)))

    def test_wortpruefung_bleibt(self):
        """2a aendert die Wortpruefung nicht: das Paar ist weiter dasselbe
        Wort, nur die Zahl bleibt roh."""
        for a, b in (("Hoest", "Host"), ("Venues", "Venus"), ("Thin", "Thing"),
                     ("Rollin", "Rolling"), ("Ueber Alles", "Uber Alles")):
            with self.subTest(a=a, b=b):
                self.assertTrue(utils._same_title_words(_n(a), _n(b)))

    def test_spelling_canon(self):
        for wort, soll in (("colour", "color"), ("favourite", "favorite"), ("rumours", "rumors"),
                           ("neighbour", "neighbor"), ("behaviour", "behavior"), ("saviour", "savior"),
                           ("harbour", "harbor"), ("armour", "armor"),
                           ("mourning", "mourning"), ("fourth", "fourth"), ("pouring", "pouring"),
                           ("scouring", "scouring"), ("course", "course")):
            with self.subTest(wort=wort):
                self.assertEqual(utils._spelling_canon(wort), soll)

    def test_spelling_variant(self):
        for a, b, soll in (("colour", "color", True), ("harbour", "harbor", True),
                           ("mourning", "morning", False), ("fourth", "forth", False),
                           ("pouring", "poring", False), ("scouring", "scoring", False),
                           ("course", "corse", False), ("hypnotized", "hypnotised", True)):
            with self.subTest(a=a, b=b):
                self.assertIs(utils._spelling_variant(a, b), soll)


class TestShopUrteile(unittest.TestCase):
    """Dieselbe Tabelle ueber die echten Titelpruefungen der Shops."""

    def test_blackreaper(self):
        for sp, shop, _z, br, _bc, _bp in TABELLE:
            with self.subTest(sp=sp, shop=shop):
                self.assertIs(_same_track_title(_n(sp), _n(shop)), br)

    def test_bandcamp(self):
        for sp, shop, _z, _br, bc, _bp in TABELLE:
            with self.subTest(sp=sp, shop=shop):
                self.assertIs(_bandcamp(sp, shop), bc)

    def test_beatport(self):
        for sp, shop, _z, _br, _bc, bp in TABELLE:
            with self.subTest(sp=sp, shop=shop):
                self.assertIs(_beatport(sp, shop), bp)

    def test_hardtunes_schwelle(self):
        """Die Titel-Schwelle von Hardtunes (92) haelt die rohe Zahl der
        Umschrift- und '-in'-Paare auf; nur die laengeren Titel bestehen."""
        for sp, shop, soll in (("Hoest", "Host", False), ("Venues", "Venus", False),
                               ("Satin", "Sating", False), ("Thin", "Thing", False),
                               ("The Statues", "Status", False), ("Good Morning", "Good Mourning", False),
                               ("Rollin", "Rolling", True), ("Ueber Alles", "Uber Alles", True),
                               ("Til Dawn", "Till Dawn", True), ("Colour", "Color", True)):
            with self.subTest(sp=sp, shop=shop):
                self.assertIs(base_title_ratio(_n(shop), _n(sp)) >= HARDTUNES_MIN, soll)


if __name__ == "__main__":
    unittest.main()
