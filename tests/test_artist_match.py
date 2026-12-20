"""Zentrale Subset-sichere Artist-Vergleichslogik in shops/utils.py.

Nach dem 'MBK' ~ 'Mbk Heem'-Fall (Audit 2026-08-30) wird die in
spotify_search gefixte Logik nach utils gezogen, damit Beatport,
SoundCloud, Bandcamp, Hardtunes, Blackreaper, LibraryIndex und der
Downloader denselben Vergleich nutzen.
"""

import unittest

from musicautomate.shops.utils import artist_names_match, artists_corroborate


class TestArtistNamesMatch(unittest.TestCase):
    def test_exakt_gleich(self):
        self.assertTrue(artist_names_match("Gaga", "Gaga"))

    def test_token_teilmenge_ist_kein_match(self):
        # Der Original-Bug: 'MBK' darf 'Mbk Heem' nicht matchen.
        self.assertFalse(artist_names_match("MBK", "Mbk Heem"))
        self.assertFalse(artist_names_match("Mbk Heem", "MBK"))

    def test_country_suffix_matcht(self):
        self.assertTrue(artist_names_match("Eminem UK", "Eminem"))
        self.assertTrue(artist_names_match("DubVibe (HU)", "DubVibe"))

    def test_the_praefix_matcht(self):
        self.assertTrue(artist_names_match("The YellowHeads", "YellowHeads"))

    def test_leichte_schreibvariante_matcht(self):
        self.assertTrue(artist_names_match("Blastoyz", "Blastoys"))

    def test_leere_namen_matchen_nie(self):
        self.assertFalse(artist_names_match("", "MBK"))
        self.assertFalse(artist_names_match("MBK", ""))


class TestArtistsCorroborate(unittest.TestCase):
    def test_fehlender_feature_artist_scheitert(self):
        self.assertFalse(artists_corroborate(["MBK", "WetNLoud"], ["Mbk Heem"]))
        self.assertFalse(artists_corroborate(["MBK", "WetNLoud"], ["MBK"]))

    def test_gleiche_besetzung_passt(self):
        self.assertTrue(artists_corroborate(["MBK", "WetNLoud"], ["WetNLoud", "MBK"]))

    def test_zusatz_artists_im_kandidaten_sind_ok(self):
        self.assertTrue(artists_corroborate(["MBK"], ["MBK", "WetNLoud"]))

    def test_leere_listen_scheitern(self):
        self.assertFalse(artists_corroborate([], ["MBK"]))
        self.assertFalse(artists_corroborate(["MBK"], []))


if __name__ == "__main__":
    unittest.main()
