"""Unit-Tests fuer zotify_config.purge_song_archive_entries (Autofix:
beschaedigte Downloads muessen aus dem globalen .song_archive raus, sonst
skippt zotify sie beim Re-Download als 'DOWNLOADED PREVIOUSLY').

Lauf: py -m unittest tests.test_zotify_config_purge -v
"""

import os
import tempfile
import unittest

from musicautomate.core import zotify_config as zc


def _line(track_id, name, path):
    return "\t".join((track_id, "2026-09-06 21:56:56", "Artist", name, path)) + "\n"


class PurgeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.archive = os.path.join(self._tmp.name, ".song_archive")
        self.lines = [
            _line("id_good", "Good", r"C:\music\Artist - Good - Extended Mix.mp3"),
            _line("id_bad", "Bad", r"C:\music\Artist - Bad - Extended Mix.mp3"),
            _line("id_unknown", "Nameonly", r"C:\music\Artist - Nameonly.mp3"),
            "id_seed\t2026-09-06 [MusicAutomate:library-dup]\tA\tSeed\tC:\\lib\\x.mp3\n",
        ]
        with open(self.archive, "w", encoding="utf-8", newline="") as f:
            f.writelines(self.lines)

    def tearDown(self):
        self._tmp.cleanup()

    def _read(self):
        with open(self.archive, encoding="utf-8") as f:
            return f.read()

    def test_purge_by_id(self):
        n = zc.purge_song_archive_entries(ids=["id_bad"], archive_path=self.archive)
        self.assertEqual(n, 1)
        content = self._read()
        self.assertNotIn("id_bad", content)
        self.assertIn("id_good", content)
        self.assertIn("id_seed", content)

    def test_purge_by_filename_case_insensitive(self):
        n = zc.purge_song_archive_entries(
            filenames=["artist - nameonly.MP3"], archive_path=self.archive,
        )
        self.assertEqual(n, 1)
        self.assertNotIn("id_unknown", self._read())

    def test_purge_by_id_and_filename_together(self):
        n = zc.purge_song_archive_entries(
            ids=["id_bad"], filenames=["Artist - Nameonly.mp3"], archive_path=self.archive,
        )
        self.assertEqual(n, 2)
        content = self._read()
        self.assertEqual(content.count("\n"), 2)
        self.assertIn("id_good", content)

    def test_nothing_to_purge_leaves_file_untouched(self):
        before = self._read()
        self.assertEqual(zc.purge_song_archive_entries(ids=["nope"], archive_path=self.archive), 0)
        self.assertEqual(zc.purge_song_archive_entries(archive_path=self.archive), 0)
        self.assertEqual(self._read(), before)

    def test_seed_lines_are_never_purged(self):
        # Library-Duplikat-Seeds schuetzen Tracks, die schon in der Library
        # liegen — weder per ID noch per Dateiname anfassen.
        n = zc.purge_song_archive_entries(
            ids=["id_seed"], filenames=["x.mp3"], archive_path=self.archive,
        )
        self.assertEqual(n, 0)
        self.assertIn("id_seed", self._read())

    def test_missing_archive_is_zero(self):
        self.assertEqual(zc.purge_song_archive_entries(
            ids=["id_bad"], archive_path=os.path.join(self._tmp.name, "missing")), 0)

    def test_logs_removed_count(self):
        logged = []
        zc.purge_song_archive_entries(ids=["id_bad"], log=logged.append, archive_path=self.archive)
        self.assertTrue(any("1" in m and "entfernt" in m for m in logged), logged)


if __name__ == "__main__":
    unittest.main()
