"""SoundCloud Artist-Checks: Subset-sicher statt Substring/token_set_ratio.

Audit 2026-08-30: _artist_matches gab bei
Substring-Containment ('mbk' in 'mbk heem') True zurueck, und
_title_contains_artist bestand, sobald alle Artist-Tokens irgendwo im
SC-Titel vorkamen — ein fremder Uploader 'MBK Heem' mit gleichnamigem
Titel passierte beide Checks und sein Free-DL waere als Upgrade fuer
'MBK' geladen worden.
"""

import unittest

from musicautomate.shops.soundcloud import SoundCloudSearch


class TestArtistMatches(unittest.TestCase):
    def setUp(self):
        self.sc = SoundCloudSearch()

    def test_token_teilmenge_wird_verworfen(self):
        self.assertFalse(self.sc._artist_matches("MBK Heem", "MBK"))

    def test_exakt_gleich_matcht(self):
        self.assertTrue(self.sc._artist_matches("MBK", "MBK"))

    def test_uploader_handle_variante_matcht(self):
        # 'itsrestricted' vs 'Restricted' — realer Fall aus found_upgrades.
        self.assertTrue(self.sc._artist_matches("itsrestricted", "Restricted"))


class TestTitleContainsArtist(unittest.TestCase):
    def setUp(self):
        self.sc = SoundCloudSearch()

    def test_fremder_artist_mit_gleichem_token_wird_verworfen(self):
        # Titel nennt 'Mbk Heem', gesucht ist 'MBK' — kein Match.
        self.assertFalse(self.sc._title_contains_artist("Mbk Heem - Paranoia", "MBK"))

    def test_artist_segment_vor_dem_titel_matcht(self):
        self.assertTrue(self.sc._title_contains_artist("MBK - Paranoia", "MBK"))

    def test_artist_segment_nach_dem_titel_matcht(self):
        self.assertTrue(self.sc._title_contains_artist("Paranoia - MBK", "MBK"))

    def test_titel_ohne_artist_matcht_nicht(self):
        self.assertFalse(self.sc._title_contains_artist("Paranoia (FREE DL)", "MBK"))


if __name__ == "__main__":
    unittest.main()
