"""Hardtunes: "Prüfe Hardtunes: <link>" nur fuer Kandidaten, die wirklich
geprueft werden.

Anlass (Lauf-Log 30.11.2026): 15x "Prüfe Hardtunes: <link>", aber nur bei
5 folgte ein Ergebnis — die anderen 10 (fremde Neuerscheinungen aus der
Suche) fielen direkt danach still am Slug-Vorfilter raus
(shops/hardtunes.py find_upgrade: die Logzeile stand VOR dem Filter). Das
Log las sich, als wuerden 15 Seiten abgerufen und 10 ohne Ergebnis bleiben.
"""

import unittest
from unittest import mock

from musicautomate.shops.hardtunes import HardtunesSearch

HIT = "https://www.hardtunes.com/tunes/j-root-and-how-hard-recalibrate-original-mix/15719"
FOREIGN = [
    "https://www.hardtunes.com/tunes/osiris-destroy-all-humans-angerfist-remix-original-mix/104932",
    "https://www.hardtunes.com/tunes/unexist-time-to-say-goodbye-extended-mix/105330",
]


class TestLogNurFuerGepruefteKandidaten(unittest.TestCase):
    def test_aussortierte_links_stehen_nicht_als_geprueft_im_log(self):
        lines = []
        ht = HardtunesSearch(log=lines.append)
        with mock.patch.object(ht, "_search", return_value=FOREIGN + [HIT]), \
             mock.patch.object(ht, "_parse_page", return_value=("J-Root & How Hard - Recalibrate (Original Mix)", "", 200)) as parse:
            # Seit 04.12.2026 (HT-01) prueft der Vorfilter auch den Artist: mit
            # dem Spotify-Artist 'sin:port' des Lauf-Logs fiele der J-Root-
            # Link ebenfalls am Vorfilter. Fuer den Log-Test zaehlt nur, dass
            # aussortierte Links nicht als "geprueft" erscheinen.
            ht.find_upgrade("J-Root", "Recalibrate - Original Mix", 335, all_artists=["J-Root", "How Hard"])
        checked = [line for line in lines if line.startswith("Prüfe Hardtunes: ")]
        self.assertEqual(checked, [f"Prüfe Hardtunes: {HIT}"])
        self.assertEqual([call.args[0] for call in parse.call_args_list], [HIT], "nur dieser Link wird abgerufen")
        self.assertFalse(ht.errored)


if __name__ == "__main__":
    unittest.main()
