"""Bandcamp: Artist-Korroboration muss ein hartes Kriterium sein.

Audit 2026-08-30: Der Artist-Score wurde nur geloggt
('Bandcamp: Artist unsicher'), nie als Filter angewandt — und weil
_parse_page den Artist nur aus 'Artist - Titel'-H2s zog, war der Check
meist gar nicht erreichbar. Effektiv matchte Bandcamp allein auf dem
Titel (Schwelle 80): ein fremder 'Paranoia'-Track haette als Upgrade
gegolten und das Original waere aus der Playlist entfernt worden.
"""

import unittest
from unittest import mock

from musicautomate.shops.bandcamp import BandcampSearch

URL = "https://x.bandcamp.com/track/paranoia"


def _find(page_data):
    bc = BandcampSearch()
    with mock.patch.object(bc, "_search", return_value=[URL]), \
         mock.patch.object(bc, "_parse_page", return_value=page_data):
        return bc.find_upgrade("MBK", "Paranoia", 190)


class TestArtistGate(unittest.TestCase):
    def test_fremder_seiten_artist_wird_verworfen(self):
        result = _find({"title": "Paranoia", "artist": None,
                        "page_artist": "Mbk Heem", "length": 400, "mix": None})
        self.assertIsNone(result)

    def test_fremder_h2_artist_wird_verworfen(self):
        result = _find({"title": "Paranoia", "artist": "Mbk Heem",
                        "page_artist": None, "length": 400, "mix": None})
        self.assertIsNone(result)

    def test_ohne_artist_information_wird_verworfen(self):
        # Kein Artist auf der Seite ermittelbar -> Titel allein reicht nicht.
        result = _find({"title": "Paranoia", "artist": None,
                        "page_artist": None, "length": 400, "mix": None})
        self.assertIsNone(result)

    def test_passender_artist_liefert_upgrade(self):
        result = _find({"title": "Paranoia", "artist": "MBK",
                        "page_artist": None, "length": 400, "mix": None})
        self.assertEqual(result, (URL, 400))

    def test_passender_seiten_artist_liefert_upgrade(self):
        result = _find({"title": "Paranoia", "artist": None,
                        "page_artist": "MBK", "length": 400, "mix": None})
        self.assertEqual(result, (URL, 400))


if __name__ == "__main__":
    unittest.main()
