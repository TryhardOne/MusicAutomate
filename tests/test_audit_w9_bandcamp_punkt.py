"""Bandcamp: ein Punkt im Wort machte ein anderes Wort (Audit 04.12.2026,
neunte Welle, Paket w9, Teil 4; Luecke im Recall).

Anlass (Messung an mehreren Staenden): 'Mr. Brightside'
fand 'Mr Brightside (Extended Mix)' bei Bandcamp nicht ("Bandcamp: Titel passt
nicht"), ebenso 'Dr. Who' / 'Dr Who', 'Vol. 2' / 'Vol 2', 'S.O.S' / 'SOS',
'U.K. Rave' / 'UK Rave', 'Good vs. Evil' / 'Good vs Evil' und die umgekehrte
Richtung (Punkt auf der Bandcamp-Seite) - waehrend jede andere Quelle und der
Kern (Zahl 100) diese Paare annehmen. Seit dem Stand basis so, unbeabsichtigt.

Ursache: die zweite Wortpruefung von Bandcamp (bandcamp._title_words_match,
innere Funktion words) trennt nur an Leerzeichen; 'mr.' ist dort ein anderes
Wort als 'mr'.

Absicht: words behandelt den Punkt wie der Kern (utils._title_words): in
einem Wort ohne Ziffer fallen die Punkte weg ('mr.' = 'mr', 's.o.s' = 'sos',
'u.k.' = 'uk'); ein Token mit Ziffer behaelt sie ('Trip 2.0' ist weder
'Trip 20' noch 'Trip 2' noch 'Trip 2 0'). Alles andere an Bandcamps Strenge
bleibt: dieselbe Wortfolge, zusammen/getrennt, Slang, 'Mr.' ist nicht 'Mrs'.
Geprueft ueber das echte _title_problem und ueber das echte find_upgrade mit
Attrappe der Track-Seite (ohne Netz).
"""
import unittest

from musicautomate.shops.bandcamp import BandcampSearch, _title_words_match
from musicautomate.shops.utils import clean_base_title, normalize
from tests.test_audit_bandcamp_seite import URL, _find

PASST = [
    ("Mr. Brightside", "Mr Brightside"),
    ("Dr. Who", "Dr Who"),
    ("Vol. 2", "Vol 2"),
    ("S.O.S", "SOS"),
    ("S.O.S.", "SOS"),
    ("U.K. Rave", "UK Rave"),
    ("Good vs. Evil", "Good vs Evil"),
    ("Mr Brightside", "Mr. Brightside"),
    ("Rave...", "Rave"),
]
ANDERS = [
    ("Trip 2.0", "Trip 20"),
    ("Trip 2.0", "Trip 2"),
    ("Trip 2.0", "Trip 2 0"),
    ("Mr. Brightside", "Mrs Brightside"),
    ("R.I.P.", "R I P"),
    ("Day Night", "Night Day"),
    ("Hard Style", "Hardstyle"),
    ("Tha Night", "The Night"),
]


def _problem(sp, bc_titel):
    return BandcampSearch._title_problem(normalize(clean_base_title(sp)), f"{bc_titel} (Extended Mix)")[0]


class TestTitelPruefung(unittest.TestCase):

    def test_punkt_macht_kein_anderes_wort(self):
        for sp, bc in PASST:
            with self.subTest(sp=sp, bc=bc):
                self.assertIsNone(_problem(sp, bc))

    def test_strenge_bleibt(self):
        for sp, bc in ANDERS:
            with self.subTest(sp=sp, bc=bc):
                self.assertEqual(_problem(sp, bc), "anders")

    def test_zahl_mit_punkt_bleibt_ein_token(self):
        """Direkt an der Wortpruefung: der Punkt in '2.0' bleibt."""
        self.assertFalse(_title_words_match("trip 2.0", "trip 20"))
        self.assertFalse(_title_words_match("trip 2.0", "trip 2 0"))
        self.assertTrue(_title_words_match("trip 2.0", "trip 2.0"))
        self.assertTrue(_title_words_match("mr. brightside", "mr brightside"))


class TestSucheMitAttrappe(unittest.TestCase):
    """Ein Fund entsteht nur, wenn auch Artist, Fassung und Laenge passen."""

    def test_fund_ueber_find_upgrade(self):
        for sp, bc in PASST:
            with self.subTest(sp=sp, bc=bc):
                result, errored, lines = _find(f"{bc} (Extended Mix)", spotify_title=sp)
                self.assertEqual(result, (URL, 400), lines)
                self.assertFalse(errored, lines)

    def test_kein_fund_ueber_find_upgrade(self):
        for sp, bc in ANDERS:
            with self.subTest(sp=sp, bc=bc):
                result, errored, lines = _find(f"{bc} (Extended Mix)", spotify_title=sp)
                self.assertIsNone(result, lines)
                self.assertFalse(errored, lines)

    def test_andere_fassung_bleibt_kein_fund(self):
        result, _, lines = _find("Mr Brightside (Live)", spotify_title="Mr. Brightside")
        self.assertIsNone(result, lines)

    def test_nicht_laenger_bleibt_kein_fund(self):
        result, _, lines = _find("Mr Brightside (Extended Mix)", spotify_title="Mr. Brightside", spotify_len=420)
        self.assertIsNone(result, lines)


if __name__ == "__main__":
    unittest.main()
