"""Beatport Artist-Filter: Subset-sicherer Namensvergleich.

Audit 2026-08-30: _filter_by_artist und
_filter_releases_by_artist nutzten fuzz.token_set_ratio>=85, das bei
Token-Teilmengen immer 100 liefert — 'MBK' matchte 'Mbk Heem' und der
Finder haette den falschen Beatport-Track als Upgrade geoeffnet und das
Original aus der Playlist entfernt.

Bewusst KEINE volle all_artists-Korroboration bei Beatport: laut
Code-Kommentar in find_upgrade sind Beatports Artist-Listen oft kuerzer
als Spotifys — ein Muss auf alle Artists wuerde normale Collabs killen.
Der Fix ist der Subset-sichere Einzelnamen-Vergleich.
"""

import unittest

from musicautomate.shops.beatport import BeatportSearch


def _track(*artists):
    return {"track_id": 1, "track_name": "Paranoia",
            "artists": [{"artist_name": a} for a in artists]}


def _release(*artists):
    return {"release_id": 1, "name": "Paranoia", "release_date": "2023-10-31",
            "artists": [{"artist_name": a} for a in artists]}


class TestFilterByArtist(unittest.TestCase):
    def setUp(self):
        self.bp = BeatportSearch(auth=object())

    def test_token_teilmenge_wird_verworfen(self):
        out = self.bp._filter_by_artist([_track("Mbk Heem")], "MBK")
        self.assertEqual(out, [])

    def test_exakter_artist_bleibt(self):
        results = [_track("MBK", "WetNLoud")]
        out = self.bp._filter_by_artist(results, "MBK")
        self.assertEqual(out, results)

    def test_country_suffix_bleibt(self):
        results = [_track("Eminem")]
        out = self.bp._filter_by_artist(results, "Eminem UK")
        self.assertEqual(out, results)


class TestFilterReleasesByArtist(unittest.TestCase):
    def setUp(self):
        self.bp = BeatportSearch(auth=object())

    def test_token_teilmenge_wird_verworfen(self):
        out = self.bp._filter_releases_by_artist([_release("Mbk Heem")], "MBK")
        self.assertEqual(out, [])

    def test_exakter_artist_bleibt(self):
        releases = [_release("MBK")]
        out = self.bp._filter_releases_by_artist(releases, "MBK")
        self.assertEqual(out, releases)


if __name__ == "__main__":
    unittest.main()
