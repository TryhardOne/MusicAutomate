"""Audit 04.12.2026, Nachtrag vom 05.12.2026: gleich lange
Woerter, bei denen nur ein ANDERER Buchstabe doppelt steht, sind verschiedene
Woerter.

Anlass: Die Anleitung sagte, ab sieben Buchstaben sei ein Doppelbuchstabe
eine Schreibvariante, deren Zeichen schon vorher fuer jede Schwelle aehnlich
genug waren. Fuer 'Staring' / 'Starring' stimmt das (93,3). Die Wortpruefung
setzte aber auch 'Feeling' / 'Felling', 'Wedding' / 'Weeding', 'Dropping' /
'Drooping' gleich - gleich lange Woerter mit dem Doppelbuchstaben an anderer
Stelle. Ihre rohe Zahl lag bei 85,7 bis 87,5; die Anhebung im Audit auf
die kanonische Form machte daraus 100 und damit neue Funde bei Blackreaper
und Beatport (bei Titeln aus mehreren Woertern auch bei Hardtunes), mit
Attrappen nachgestellt. Am veroeffentlichten Stand war das Paar schon bei
SoundCloud ein Fund, 'My Wedding Day' / 'My Weeding Day' (92,9) auch bei
Blackreaper und Beatport.

Ursache: _spelling_canon zieht jeden Doppelbuchstaben zusammen; zwei Woerter
mit Doppelbuchstaben an verschiedenen Stellen bekommen dieselbe Form.

Absicht: Ein Doppelbuchstabe ist nur dort eine Schreibvariante, wo das
laengere Wort GENAU EINEN Buchstaben mehr hat, der seinen Nachbarn
verdoppelt ('Staring' / 'Starring', 'Rebellion' / 'Rebelion', 'Travelling' /
'Traveling'). Die uebrigen Varianten ('z' / 's', 'our' / 'or', 're' / 'er')
bleiben. Preis: zwei verschiedene Falschschreibungen desselben Worts
('Millenium' / 'Milennium') gelten nicht mehr als dasselbe Wort.

Zweiter Nachtrag 05.12.2026: der eine Buchstabe mehr galt auch
ZUSAMMEN mit einer zweiten Variante als Schreibvariante mit der Zahl 100 -
'Organisation' / 'Organizzation' (roh 88,0), ueber das 'ss' fuer 'ß' aber
auch verschiedene deutsche Woerter: 'Aufreissend' / 'Aufreizend' (85,7),
'Rechtsseitig' / 'Rechtzeitig' und 'Schweisserin' / 'Schweizerin' (87,0).
Am veroeffentlichten Stand liess die Wortpruefung solche Paare gelten, die
rohe Zahl hielt sie aber bei Hardtunes, Blackreaper (92) und Beatport (ueber
90) draussen; die Anhebung im Audit machte sie dort zum Fund, und der
Satz der Anleitung ('whose characters were similar enough for every
threshold before as well') stimmte fuer sie nicht. Absicht: ein
verdoppelter Buchstabe zusammen mit 'z' / 's', 'our' / 'or' oder 're' /
'er' behaelt bei jeder Wortlaenge die rohe Zahl - das Urteil des
veroeffentlichten Stands.

Kein Netz: alle Shops ueber Attrappen.
"""

import os
import tempfile
import unittest

from rapidfuzz import fuzz

from musicautomate.core.library_index import LibraryIndex
from musicautomate.shops.hypeddit import _gate_match_pass
from musicautomate.shops.utils import _same_title_words, _spelling_variant, base_title_ratio
from tests.test_audit_w6_beatport_titeltor import ART, _e, _fake_search, _tid
from tests.test_audit_w6_kuerzel_am_namen import _bc, _br, _ht, _sc, _sp

# Gleich lang, der Doppelbuchstabe steht an anderer Stelle: verschiedene Woerter.
ANDERES_WORT = (
    ("Feeling", "Felling"), ("Wedding", "Weeding"), ("Popping", "Pooping"), ("Dropping", "Drooping"),
    ("Stopping", "Stooping"), ("Looping", "Lopping"), ("Peppers", "Peepers"), ("Hooping", "Hopping"),
    ("Millenium", "Milennium"), ("Occured", "Ocurred"),
    # ein dreifacher Buchstabe ist kein Doppelbuchstabe weniger (zweiter Nachtrag, Hinweis Kern 3)
    ("Annabell", "Annnabel"), ("Doppelklicktt", "Dopppelklickt"),
)
# Genau ein Buchstabe mehr, der seinen Nachbarn verdoppelt: Schreibvariante.
EIN_BUCHSTABE_MEHR = (
    ("Staring", "Starring"), ("Planing", "Planning"), ("Rebelion", "Rebellion"), ("Traveling", "Travelling"),
    ("Comitted", "Committed"), ("Hapiness", "Happiness"), ("Canceled", "Cancelled"), ("Milenium", "Millenium"),
    ("Millenium", "Millennium"), ("Guitare", "Guitarre"),
)
# Ein verdoppelter Buchstabe UND eine zweite Variante ('z' / 's', 'our' / 'or'): die Wortpruefung laesst das Paar
# gelten wie am veroeffentlichten Stand, die Zahl bleibt roh (85,7 bis 89,7). Die beiden letzten Paare haben 13
# und mehr Buchstaben: die Regel kennt keine Laengengrenze (dritter Nachtrag 05.12.2026).
MIT_ZWEITER_VARIANTE = (
    ("Organisation", "Organizzation"), ("Favourite", "Favvorite"), ("Aufreissend", "Aufreizend"),
    ("Rechtsseitig", "Rechtzeitig"), ("Schweisserin", "Schweizerin"), ("Verheissend", "Verheizend"),
    ("Auszureissende", "Auszureizende"), ("Auszureissender", "Auszureizender"),
)
# Die uebrigen Varianten der kanonischen Form, gleich lang oder mit 'our'.
ANDERE_VARIANTE = (
    ("Hypnotized", "Hypnotised"), ("Theatre", "Theater"), ("Colour", "Color"), ("Favourite", "Favorite"),
    ("Realize", "Realise"),
)


def _bp(titel, name, mix="Extended Mix"):
    s, logs = _fake_search([_e(1, name, mix)])
    return _tid(s.find_upgrade(ART, titel, 200, all_artists=[ART])), logs


def _hy(titel, gate_titel):
    return _gate_match_pass("X", gate_titel, "X", titel, ["X"])


def _lib(titel, datei_titel):
    with tempfile.TemporaryDirectory() as tmp:
        open(os.path.join(tmp, f"X - {datei_titel}.mp3"), "wb").close()
        idx = LibraryIndex(library_dir=tmp)
        idx.scan()
        return idx.match_tracks([{"id": "x", "artist": "X", "title": titel}], threshold=85,
                                accept_longer_version=True).get("x")


class KernTests(unittest.TestCase):

    def test_gleich_lang_ist_ein_anderes_wort(self):
        for a, b in ANDERES_WORT:
            for x, y in ((a, b), (b, a)):
                with self.subTest(a=x, b=y):
                    self.assertFalse(_spelling_variant(x.lower(), y.lower()))
                    self.assertFalse(_same_title_words(x, y))
                    self.assertFalse(_same_title_words(f"{x} Good", f"{y} Good"))
                    # Die Zahl ist die rohe, keine Anhebung auf 100.
                    self.assertLess(base_title_ratio(x, y), 90)

    def test_ein_buchstabe_mehr_bleibt_variante(self):
        for a, b in EIN_BUCHSTABE_MEHR:
            for x, y in ((a, b), (b, a)):
                with self.subTest(a=x, b=y):
                    self.assertTrue(_spelling_variant(x.lower(), y.lower()))
                    self.assertTrue(_same_title_words(x, y))
                    self.assertEqual(base_title_ratio(x, y), 100)

    def test_doppelbuchstabe_mit_zweiter_variante_behaelt_die_rohe_zahl(self):
        """Zweiter Nachtrag 05.12.2026: die Wortpruefung laesst
        das Paar gelten, die Zahl bleibt die rohe - bei jeder Wortlaenge."""
        for a, b in MIT_ZWEITER_VARIANTE:
            for x, y in ((a, b), (b, a)):
                with self.subTest(a=x, b=y):
                    self.assertTrue(_spelling_variant(x.lower(), y.lower()))
                    self.assertTrue(_same_title_words(x, y))
                    roh = fuzz.token_sort_ratio(x.lower(), y.lower())
                    self.assertEqual(base_title_ratio(x.lower(), y.lower()), roh)
                    self.assertGreaterEqual(roh, 85)
                    self.assertLess(roh, 90)
        # Auch im laengeren Titel bleibt es die rohe Zahl (hier ueber 92).
        self.assertEqual(base_title_ratio("aufreissend schoen heute", "aufreizend schoen heute"),
                         fuzz.token_sort_ratio("aufreissend schoen heute", "aufreizend schoen heute"))
        # Unter sieben Buchstaben gibt es so ein Paar nicht: zwei Abweichungen liegen dort unter der
        # Aehnlichkeit 85, die eine Schreibvariante verlangt ('Colour' / 'Collor' 83,3).
        self.assertFalse(_spelling_variant("colour", "collor"))
        self.assertEqual(base_title_ratio("colour", "collor"), 0)

    def test_re_am_wortende_trennt_den_doppelbuchstaben_nicht(self):
        """'re' am Wortende zaehlt wie 'er'; die beiden 'r' von 'Bizarre'
        bleiben trotzdem ein Doppelbuchstabe. Unter sieben Buchstaben bleibt
        die Zahl roh."""
        for a, b in (("Bizare", "Bizarre"), ("Bizarre", "Bizare")):
            with self.subTest(a=a, b=b):
                self.assertTrue(_spelling_variant(a.lower(), b.lower()))
                self.assertTrue(_same_title_words(a, b))
                self.assertLess(base_title_ratio(a, b), 93)

    def test_andere_varianten_bleiben(self):
        for a, b in ANDERE_VARIANTE:
            for x, y in ((a, b), (b, a)):
                with self.subTest(a=x, b=y):
                    self.assertTrue(_spelling_variant(x.lower(), y.lower()))
                    self.assertEqual(base_title_ratio(x, y), 100)

    def test_kurzes_wort_behaelt_die_rohe_zahl(self):
        """Unter sieben Buchstaben bleibt alles wie zuvor: die Wortpruefung
        laesst das Paar gelten, die Zahl bleibt roh."""
        for a, b in (("Later", "Latter"), ("Diner", "Dinner"), ("Desert", "Dessert")):
            with self.subTest(a=a, b=b):
                self.assertTrue(_same_title_words(a, b))
                self.assertLess(base_title_ratio(a, b), 93)

    def test_gegenprobe_ganz_anderes_wort(self):
        for a, b in (("Feeling", "Fleeing"), ("Fighter", "Lighter"), ("Evolution", "Revolution")):
            with self.subTest(a=a, b=b):
                self.assertFalse(_same_title_words(a, b))


class ShopTests(unittest.TestCase):
    """Dieselben Paare ueber find_upgrade / find_download jeder Quelle."""

    def test_anderes_wort_ist_nirgends_ein_fund(self):
        """Alle Paare in allen sieben Quellen und im Library-Abgleich. Bei
        Hardtunes scheitert ein Titel aus EINEM Wort schon am Link-Filter
        (der Link des Ergebnisses muss ein Wort des Titels tragen); das
        Titeltor von Hardtunes prueft der naechste Test mit laengeren
        Titeln. Hypeddit kam mit dem dritten Nachtrag dazu (05.12.2026)."""
        for a, b in ANDERES_WORT:
            for quelle, findet in (
                ("Blackreaper", lambda: _br("X", a, f"X - {b} (Extended Mix)")),
                ("Beatport", lambda: _bp(a, b)[0]),
                ("SoundCloud", lambda: _sc("X", a, f"{b} (Extended Mix)", "X")),
                ("Bandcamp", lambda: _bc("X", a, f"{b} (Extended Mix)")),
                ("Hardtunes", lambda: _ht("X", a, f"X - {b} (Extended Mix)")),
                ("Hypeddit", lambda: _hy(a, b)),
                ("Spotify", lambda: _sp(a, f"{b} - Extended Mix")),
                ("Library", lambda: _lib(a, b)),
            ):
                with self.subTest(a=a, b=b, quelle=quelle):
                    self.assertIsNone(findet())

    def test_gegenprobe_dasselbe_wort_ist_bei_hypeddit_ein_fund(self):
        """Damit der Hypeddit-Fall oben nicht an der Attrappe haengt."""
        for a, _ in ANDERES_WORT:
            with self.subTest(a=a):
                self.assertIsNotNone(_hy(a, a))

    def test_anderes_wort_im_laengeren_titel(self):
        """Die rohe Zahl dieser Titel liegt ueber den Schwellen (91,7, 92,9
        und 96,0) - die Wortpruefung entscheidet."""
        for a, b in (("Feeling Good", "Felling Good"), ("My Wedding Day", "My Weeding Day"),
                     ("Stopping The Rain Tonight", "Stooping The Rain Tonight")):
            with self.subTest(a=a, b=b):
                self.assertIsNone(_br("X", a, f"X - {b} (Extended Mix)"))
                self.assertIsNone(_bp(a, b)[0])
                self.assertIsNone(_sc("X", a, f"{b} (Extended Mix)", "X"))
                self.assertIsNone(_bc("X", a, f"{b} (Extended Mix)"))
                self.assertIsNone(_ht("X", a, f"X - {b} (Extended Mix)"))
                self.assertIsNone(_hy(a, b))
                self.assertIsNone(_sp(a, f"{b} - Extended Mix"))
                # Gegenprobe: derselbe Titel kommt durch den Link-Filter und das Titeltor von Hardtunes
                self.assertIsNotNone(_ht("X", a, f"X - {a} (Extended Mix)"))

    def test_beatport_nennt_den_grund(self):
        tid, logs = _bp("Feeling", "Felling")
        self.assertIsNone(tid)
        self.assertTrue(any("Beatport: kein exakter Titel" in line for line in logs), logs)

    def test_ein_buchstabe_mehr_bleibt_fund(self):
        for a, b in (("Staring", "Starring"), ("Planing", "Planning"), ("Rebellion", "Rebelion")):
            with self.subTest(a=a, b=b):
                self.assertIsNotNone(_br("X", a, f"X - {b} (Extended Mix)"))
                self.assertEqual(_bp(a, b)[0], 1)
                self.assertIsNotNone(_sc("X", a, f"{b} (Extended Mix)", "X"))
                self.assertIsNotNone(_bc("X", a, f"{b} (Extended Mix)"))
        self.assertIsNotNone(_ht("X", "Staring Contest", "X - Starring Contest (Extended Mix)"))

    def test_doppelbuchstabe_mit_zweiter_variante_wie_am_veroeffentlichten_stand(self):
        """Zweiter Nachtrag 05.12.2026: SoundCloud (85) nimmt das
        Paar wie zuvor; Blackreaper (92) und Beatport (ueber 90) nicht, und
        Bandcamp nicht, weil sein zweiter Wortvergleich 90 verlangt."""
        for a, b in MIT_ZWEITER_VARIANTE:
            with self.subTest(a=a, b=b):
                self.assertIsNone(_br("X", a, f"X - {b} (Extended Mix)"))
                self.assertIsNone(_bp(a, b)[0])
                self.assertIsNone(_bc("X", a, f"{b} (Extended Mix)"))
                self.assertIsNotNone(_sc("X", a, f"{b} (Extended Mix)", "X"))

    def test_andere_variante_bleibt_fund(self):
        for a, b in (("Hypnotized", "Hypnotised"), ("Colour", "Color")):
            with self.subTest(a=a, b=b):
                self.assertIsNotNone(_br("X", a, f"X - {b} (Extended Mix)"))
                self.assertEqual(_bp(a, b)[0], 1)


if __name__ == "__main__":
    unittest.main()
