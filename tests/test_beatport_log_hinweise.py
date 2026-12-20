"""Beatport: zwei Logzeilen aus einem Lauf gegen die echten Shops (04.12.2026).

Anlass: Auswertung dieses Laufs. (1) einige Funde waren
Vorbestellungen (API-Feld pre_order, Erscheinungsdatum eine Woche spaeter) -
die App oeffnet den Tab wie bei jedem Fund, das Log sagte nichts dazu.
(2) C218 'Kamäleon — Hustle' (Spotify-Artists Kamäleon, AMØN; Beatport Amon,
Kamaleon): das Log schrieb "'Amon' ~ 'Kamäleon'", verglichen wurde aber
richtig gegen den zweiten Spotify-Artist AMØN.

Absicht: Der Fund bleibt ein Fund (kein Eingriff in die Fundlogik); das Log
nennt die Vorbestellung mit Datum und beim Artist-Vergleich alle
Spotify-Artists, gegen die verglichen wurde.
"""

import unittest

from musicautomate.shops.beatport import BeatportSearch


def _e(tid, name, mix, artists, length, **mehr):
    eintrag = {"id": tid, "name": name, "mix_name": mix,
               "artists": [{"name": a} for a in artists], "remixers": [],
               "length_ms": length * 1000}
    eintrag.update(mehr)
    return eintrag


def _suche(results):
    logs = []
    s = BeatportSearch(log=logs.append, auth=object())
    s._search = lambda q: list(results)
    s._search_releases = lambda q: []
    s._fetch_release_tracks = lambda rid: []
    return s, logs


class TestVorbestellungImLog(unittest.TestCase):
    def test_vorbestellung_bleibt_fund_und_steht_im_log(self):
        """Echter Fall C179: 'Dunkelheit - Extended Mix', pre_order true, erscheint 2026-12-11."""
        s, logs = _suche([_e(31000001, "Dunkelheit", "Extended Mix", ["POLTERGST"], 274,
                             pre_order=True, new_release_date="2026-12-11", publish_date="2026-12-11")])
        res = s.find_upgrade("POLTERGST", "Dunkelheit", 180, all_artists=["POLTERGST"])
        self.assertEqual(res, ("https://www.beatport.com/track/dunkelheit/31000001", 274))
        self.assertFalse(s.errored)
        hinweis = [z for z in logs if "Vorbestellung" in z]
        self.assertEqual(len(hinweis), 1, logs)
        self.assertIn("2026-12-11", hinweis[0])
        # der Hinweis steht NACH der Fundzeile
        self.assertLess(logs.index("Beatport Upgrade: https://www.beatport.com/track/dunkelheit/31000001"),
                        logs.index(hinweis[0]))

    def test_datum_faellt_auf_publish_date_zurueck(self):
        s, logs = _suche([_e(31000002, "Dunkelheit", "Extended Mix", ["POLTERGST"], 274,
                             pre_order=True, publish_date="2026-12-18")])
        self.assertIsNotNone(s.find_upgrade("POLTERGST", "Dunkelheit", 180, all_artists=["POLTERGST"]))
        self.assertTrue(any("Vorbestellung" in z and "2026-12-18" in z for z in logs), logs)

    def test_vorbestellung_ohne_datum_nennt_kein_datum(self):
        s, logs = _suche([_e(31000003, "Dunkelheit", "Extended Mix", ["POLTERGST"], 274, pre_order=True)])
        self.assertIsNotNone(s.find_upgrade("POLTERGST", "Dunkelheit", 180, all_artists=["POLTERGST"]))
        hinweis = [z for z in logs if "Vorbestellung" in z]
        self.assertEqual(len(hinweis), 1, logs)
        self.assertNotIn("None", hinweis[0])

    def test_kein_hinweis_ohne_vorbestellung(self):
        """Erschienene Tracks (pre_order false, fehlend oder ein anderer Wert als true)."""
        for mehr in ({}, {"pre_order": False, "new_release_date": "2026-11-27"},
                     {"pre_order": None}, {"pre_order": "false", "new_release_date": "2026-12-11"}):
            with self.subTest(mehr=mehr):
                s, logs = _suche([_e(31000004, "Dunkelheit", "Extended Mix", ["POLTERGST"], 274, **mehr)])
                self.assertIsNotNone(s.find_upgrade("POLTERGST", "Dunkelheit", 180, all_artists=["POLTERGST"]))
                self.assertFalse([z for z in logs if "Vorbestellung" in z], logs)

    def test_kein_hinweis_wenn_die_vorbestellung_kein_fund_ist(self):
        """Eine Vorbestellung, die nicht laenger ist, ist kein Fund - dann auch kein Hinweis."""
        s, logs = _suche([_e(31000005, "Dunkelheit", "Original Mix", ["POLTERGST"], 180,
                             pre_order=True, new_release_date="2026-12-11")])
        self.assertIsNone(s.find_upgrade("POLTERGST", "Dunkelheit", 180, all_artists=["POLTERGST"]))
        self.assertFalse([z for z in logs if "Vorbestellung" in z], logs)


class TestArtistLogNenntAlleSpotifyArtists(unittest.TestCase):
    def test_c218_zweiter_spotify_artist_steht_in_der_zeile(self):
        """Echter Fall C218: Beatport [Amon, Kamaleon], Spotify [Kamäleon, AMØN]."""
        s, logs = _suche([])
        treffer = s._filter_by_artist([_e(31328446, "Hustle", "Extended Mix", ["Amon", "Kamaleon"], 245)],
                                      "Kamäleon", ["Kamäleon", "AMØN"])
        self.assertEqual(len(treffer), 1)
        zeile = [z for z in logs if "fuzzy match" in z]
        self.assertEqual(len(zeile), 1, logs)
        self.assertIn("'Amon'", zeile[0])
        self.assertIn("AMØN", zeile[0])
        self.assertIn("Kamäleon", zeile[0])

    def test_ein_spotify_artist_zeile_wie_bisher(self):
        """Mit nur einem Spotify-Artist bleibt die Zeile, wie sie war."""
        s, logs = _suche([])
        s._filter_by_artist([_e(1, "Song", "Extended Mix", ["Exceed (UK)"], 300)], "Exceed", ["Exceed"])
        self.assertIn("BP Artist fuzzy match: 'Exceed (UK)' ~ 'Exceed'", logs)

    def test_gleicher_name_schreibt_keine_zeile(self):
        s, logs = _suche([])
        s._filter_by_artist([_e(1, "Song", "Extended Mix", ["Exceed"], 300)], "Exceed", ["Exceed", "Gast"])
        self.assertFalse([z for z in logs if "fuzzy match" in z], logs)


if __name__ == "__main__":
    unittest.main()
