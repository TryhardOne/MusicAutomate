"""Unit-Tests fuer den zentralen Library-Abgleich (core/library_index.py).

Der Abgleich laeuft VOR dem Zotify-Download bzw. der Extended-Finder-Suche
in EINEM Batch-Schritt ueber alle Playlist-Tracks. Ein False-Positive wuerde
einen gewollten Track stillschweigend nie herunterladen — darum testen die
Faelle hier vor allem die konservative Match-Regel (Mix exakt, Artist UND
Basis-Titel beide ueber der Schwelle).

Lauf: py -m unittest tests.test_library_index -v
"""

import os
import tempfile
import unittest

from musicautomate.core.library_index import (
    LibraryIndex,
    normalize_mix,
    split_artist_title,
    split_mix,
)


class SplitArtistTitleTests(unittest.TestCase):
    def test_standard_schema(self):
        self.assertEqual(
            split_artist_title("Artist1, Artist2 - Title (Extended Mix)"),
            ("Artist1, Artist2", "Title (Extended Mix)"),
        )

    def test_split_at_first_separator_only(self):
        # Gleiche Konvention wie GenreDetector._sync_tags_from_filename: ERSTES ' - '.
        self.assertEqual(
            split_artist_title("A - B - Extended Mix"),
            ("A", "B - Extended Mix"),
        )

    def test_no_separator(self):
        self.assertEqual(split_artist_title("JustATitle"), ("", "JustATitle"))


class SplitMixTests(unittest.TestCase):
    def test_bracket_form(self):
        self.assertEqual(split_mix("Title (Extended Mix)"), ("Title", "Extended Mix"))

    def test_dash_form_spotify_style(self):
        self.assertEqual(split_mix("Title - Extended Mix"), ("Title", "Extended Mix"))

    def test_no_mix(self):
        self.assertEqual(split_mix("Title"), ("Title", ""))

    def test_feat_bracket_is_not_a_mix(self):
        self.assertEqual(split_mix("Title (feat. X)"), ("Title (feat. X)", ""))

    def test_feat_plus_mix_bracket(self):
        self.assertEqual(
            split_mix("Title (feat. X) (Club Mix)"),
            ("Title (feat. X)", "Club Mix"),
        )

    def test_dash_tail_without_mix_suffix_stays(self):
        # 'B - Part 2' ist KEIN Mix-Suffix -> bleibt Teil des Titels.
        self.assertEqual(split_mix("B - Part 2"), ("B - Part 2", ""))

    def test_case_insensitive_suffix(self):
        self.assertEqual(split_mix("Title (EXTENDED MIX)"), ("Title", "EXTENDED MIX"))


class NormalizeMixTests(unittest.TestCase):
    def test_original_mix_equals_no_mix(self):
        # Beatport-Konvention: der Original Mix IST der Track.
        self.assertEqual(normalize_mix("Original Mix"), "")
        self.assertEqual(normalize_mix("Original"), "")
        self.assertEqual(normalize_mix(""), "")

    def test_distinct_mixes_stay_distinct(self):
        self.assertNotEqual(normalize_mix("Radio Edit"), normalize_mix("Extended Mix"))

    def test_case_and_punctuation_folded(self):
        self.assertEqual(normalize_mix("EXTENDED MIX"), normalize_mix("Extended Mix"))


class LibraryIndexMatchTests(unittest.TestCase):
    """Index + Batch-Match gegen ein temporaeres Library-Verzeichnis."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.library_dir = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def _touch(self, *relparts):
        path = os.path.join(self.library_dir, *relparts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "w").close()
        return path

    def _index(self):
        index = LibraryIndex(library_dir=self.library_dir)
        index.scan()
        return index

    @staticmethod
    def _track(track_id, artist, title):
        return {"id": track_id, "artist": artist, "title": title, "duration_ms": 0}

    def test_exact_duplicate_bracket_vs_spotify_dash(self):
        # Library: 'A - B (Extended Mix).mp3', Spotify-Titel: 'B - Extended Mix'.
        path = self._touch("Techno", "A - B (Extended Mix).mp3")
        dups = self._index().match_tracks(
            [self._track("t1", "A", "B - Extended Mix")], threshold=85,
        )
        self.assertIn("t1", dups)
        self.assertEqual(dups["t1"]["path"], path)

    def test_different_mix_is_not_a_duplicate(self):
        # Gleicher Basis-Titel, anderer Mix -> verschiedene Versionen.
        self._touch("Techno", "A - B (Club Mix).mp3")
        dups = self._index().match_tracks(
            [self._track("t1", "A", "B - Extended Mix")], threshold=85,
        )
        self.assertEqual(dups, {})

    def test_original_mix_matches_plain_library_file(self):
        # Library ohne Mix-Suffix == Spotify 'Original Mix'.
        self._touch("Trance", "A - B.mp3")
        dups = self._index().match_tracks(
            [self._track("t1", "A", "B - Original Mix")], threshold=85,
        )
        self.assertIn("t1", dups)

    def test_plain_title_does_not_match_extended(self):
        # Kein Mix (== Original) vs. Extended Mix -> KEIN Duplikat.
        self._touch("Trance", "A - B (Extended Mix).mp3")
        dups = self._index().match_tracks(
            [self._track("t1", "A", "B")], threshold=85,
        )
        self.assertEqual(dups, {})

    def test_different_artist_same_title_no_match(self):
        self._touch("Trance", "William Orbit - Adagio For Strings.mp3")
        dups = self._index().match_tracks(
            [self._track("t1", "Tiësto", "Adagio For Strings")], threshold=85,
        )
        self.assertEqual(dups, {})

    def test_multi_artist_order_insensitive(self):
        # token_set_ratio: 'A1, A2' matcht 'A2, A1'.
        self._touch("Techno", "A2, A1 - B.mp3")
        dups = self._index().match_tracks(
            [self._track("t1", "A1, A2", "B")], threshold=85,
        )
        self.assertIn("t1", dups)

    def test_unsupported_extension_ignored(self):
        self._touch("Techno", "A - B.txt")
        index = self._index()
        self.assertEqual(index.size, 0)

    def test_non_schema_filename_ignored(self):
        # Ohne 'Artist - Title'-Schema kein Index-Eintrag (kein Ratespiel).
        self._touch("Techno", "loose_track.mp3")
        index = self._index()
        self.assertEqual(index.size, 0)
        dups = index.match_tracks(
            [self._track("t1", "loose", "track")], threshold=85,
        )
        self.assertEqual(dups, {})

    def test_missing_library_dir_scans_zero(self):
        index = LibraryIndex(library_dir=os.path.join(self.library_dir, "gibtsnicht"))
        self.assertEqual(index.scan(), 0)

    def test_progress_cb_ticks_once_per_track(self):
        self._touch("Techno", "A - B.mp3")
        ticks = []
        tracks = [
            self._track("t1", "A", "B"),
            self._track("t2", "C", "D"),
            self._track("t3", "E", "F"),
        ]
        self._index().match_tracks(
            tracks, threshold=85,
            progress_cb=lambda c, t: ticks.append((c, t)),
        )
        self.assertEqual(ticks, [(1, 3), (2, 3), (3, 3)])

    def test_cancel_check_stops_matching(self):
        self._touch("Techno", "A - B.mp3")
        dups = self._index().match_tracks(
            [self._track("t1", "A", "B")], threshold=85,
            cancel_check=lambda: True,
        )
        self.assertEqual(dups, {})

    def test_threshold_is_respected(self):
        # Die Schwelle wirkt seit dem Audit 30.11.2026 nur noch auf den
        # Artist: der Basis-Titel muss WORTGLEICH sein ('Bx' != 'B') — auch
        # eine sehr niedrige Schwelle macht daraus keinen Treffer mehr (vorher
        # matchte 'Bx' bei Schwelle 50). Wortgleiche Titel treffen weiter.
        self._touch("Techno", "A - Bx.mp3")
        strict = self._index().match_tracks(
            [self._track("t1", "A", "B")], threshold=85,
        )
        self.assertEqual(strict, {})
        loose = self._index().match_tracks(
            [self._track("t1", "A", "B")], threshold=50,
        )
        self.assertEqual(loose, {})
        same = self._index().match_tracks(
            [self._track("t1", "A", "BX")], threshold=85,
        )
        self.assertIn("t1", same)

    def test_track_without_id_never_matches(self):
        self._touch("Techno", "A - B.mp3")
        dups = self._index().match_tracks(
            [self._track(None, "A", "B")], threshold=85,
        )
        self.assertEqual(dups, {})

    def test_best_of_multiple_candidates_wins(self):
        self._touch("Techno", "A - B.mp3")
        best = self._touch("Trance", "A - B.mp3")
        # Beide Kandidaten sind gleich gut — Ergebnis muss EINER der beiden
        # Pfade sein (deterministisch pro Lauf, kein Crash bei Mehrfach-Match).
        dups = self._index().match_tracks(
            [self._track("t1", "A", "B")], threshold=85,
        )
        self.assertIn("t1", dups)
        self.assertTrue(dups["t1"]["path"].endswith("A - B.mp3"))
        self.assertEqual(dups["t1"]["score"], 100.0)
        self.assertEqual(dups["t1"]["filename"], os.path.basename(best))


if __name__ == "__main__":
    unittest.main()
