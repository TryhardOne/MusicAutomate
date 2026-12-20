"""Hardtunes: die Logzeile sagt, was nicht passt — Artist oder Titel.

Anlass (Echtlauf-Vergleich 01.12.2026, Fall HG1 "Bössels & T.M.O. - Crazy
MF"): zu "Sh1nigami - Crazy MF" und "Complex & DMRC - Crazy MF" stand
"Hardtunes: Titel passt nicht", obwohl der Titel passt und der Artist nicht.
Ebenso "Angerfist" allein gegen "Angerfist & MC Nolz - ...".

Ursache (Log irrefuehrend): shops/hardtunes.py _check_candidates loggte
bei jedem Scheitern des Titelvergleichs "Titel passt nicht" — ein fremder
Credit faellt in _candidate_title auf den Legacy-Weg (fremde Artist-Woerter
bleiben im Titel) und scheitert dort am Titel. Nur der Text aendert sich,
das Verhalten nicht.
"""

import unittest
from unittest import mock

from musicautomate.shops.hardtunes import HardtunesSearch

BASE = "https://www.hardtunes.com/tunes/"


def _run(artist, title, h1, all_artists=None):
    lines = []
    ht = HardtunesSearch(log=lines.append)
    url = BASE + "crazy-mf-angerfist-raise-and-revolt/1"
    with mock.patch.object(ht, "_search", return_value=[url]), \
         mock.patch.object(ht, "_parse_page", return_value=(h1, h1, 400)):
        result = ht.find_upgrade(artist, title, 120, all_artists=all_artists)
    return ht, result, lines


class TestHardtunesArtistLogzeile(unittest.TestCase):
    def test_fremder_artist_heisst_artist_passt_nicht(self):
        """hardtunes.py:195, INFO: HG1 und Angerfist gegen Angerfist & MC Nolz."""
        for artist, all_artists, title, h1, credit in (
            ("Bössels", ["Bössels", "T.M.O."], "Crazy MF", "Sh1nigami - Crazy MF (Original Mix)", "Sh1nigami"),
            ("Bössels", ["Bössels", "T.M.O."], "Crazy MF", "Complex & DMRC - Crazy MF (Original Mix)", "Complex & DMRC"),
            ("Angerfist", ["Angerfist"], "Raise & Revolt", "Angerfist & MC Nolz - Raise & Revolt (Extended Mix)",
             "Angerfist & MC Nolz"),
        ):
            with self.subTest(h1=h1):
                ht, result, lines = _run(artist, title, h1, all_artists)
                self.assertIsNone(result)
                self.assertFalse(ht.errored)
                self.assertIn(f"Hardtunes: Artist passt nicht ({credit})", lines)
                self.assertNotIn("Hardtunes: Titel passt nicht", lines)

    def test_anderer_titel_heisst_weiter_titel_passt_nicht(self):
        ht, result, lines = _run("Angerfist", "Raise & Revolt", "Angerfist - Crazy MF (Extended Mix)", ["Angerfist"])
        self.assertIsNone(result)
        self.assertIn("Hardtunes: Titel passt nicht", lines)
        self.assertFalse(any(line.startswith("Hardtunes: Artist passt nicht") for line in lines))


if __name__ == "__main__":
    unittest.main()
