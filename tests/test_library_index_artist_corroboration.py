"""Library-Dedup: Artist-Korroboration statt token_set_ratio.

Audit 2026-08-30: _match_one verglich Artists mit
fuzz.token_set_ratio — bei Token-Teilmengen immer 100. Playlist
'MBK - Paranoia' galt als Duplikat der Library-Datei
'MBK Heem - Paranoia.mp3' (anderer Song) und wurde bei
library_dedup_remove_from_playlist=True OHNE Download aus der
Spotify-Playlist geloescht. Gleiches bei Solo vs. Collab
('Rebelion' vs 'Rebelion, Warface').

Fix: bidirektionale Korroboration ueber Einzelnamen (utils
artist_names_match) — die dokumentierte Reihenfolge-Toleranz
('A1, A2' vs 'A2, A1') bleibt erhalten.
"""

import os
import tempfile
import unittest

from musicautomate.core.library_index import LibraryIndex


class TestArtistKorroboration(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.library_dir = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def _touch(self, name):
        path = os.path.join(self.library_dir, name)
        open(path, "w").close()
        return path

    def _match(self, artist, title):
        index = LibraryIndex(library_dir=self.library_dir)
        index.scan()
        return index.match_tracks(
            [{"id": "t1", "artist": artist, "title": title, "duration_ms": 0}],
            threshold=85,
        )

    def test_namens_teilmenge_ist_kein_duplikat(self):
        self._touch("MBK Heem - Paranoia.mp3")
        self.assertEqual(self._match("MBK", "Paranoia"), {})

    def test_solo_ist_kein_duplikat_der_collab(self):
        self._touch("Rebelion, Warface - Bassline.mp3")
        self.assertEqual(self._match("Rebelion", "Bassline"), {})

    def test_gleiche_besetzung_in_anderer_reihenfolge_ist_duplikat(self):
        path = self._touch("WetNLoud, MBK - Paranoia.mp3")
        dups = self._match("MBK, WetNLoud", "Paranoia")
        self.assertIn("t1", dups)
        self.assertEqual(dups["t1"]["path"], path)


if __name__ == "__main__":
    unittest.main()
