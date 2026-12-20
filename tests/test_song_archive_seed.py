"""Unit-Tests fuer das Seeding/Unseeding des Zotify-Song-Archives
(core/zotify_config.py: seed_song_archive / unseed_song_archive).

Library-Duplikate werden vor dem Zotify-Run als markierte Zeilen ins globale
.song_archive geschrieben (zotify skippt sie dann via check_skippable) und
danach wieder entfernt — echte zotify-Eintraege muessen dabei byte-genau
erhalten bleiben.

Lauf: py -m unittest tests.test_song_archive_seed -v
"""

import os
import tempfile
import unittest

from musicautomate.core.zotify_config import (
    _MA_SEED_MARKER,
    seed_song_archive,
    unseed_song_archive,
)

# Eine realistische zotify-eigene Archivzeile (utils.py::SongArchive.add_entry:
# id \t timestamp \t author \t name \t filepath).
FOREIGN_LINE = "3n3Ppam7vgaVa1iaRUc9Lp\t2026-01-01 10:00:00\tSomeArtist\tSomeTrack\tC:\\Music\\SomeArtist - SomeTrack.mp3\n"


class SongArchiveSeedTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.archive = os.path.join(self._tmp.name, ".song_archive")

    def tearDown(self):
        self._tmp.cleanup()

    def _read(self):
        with open(self.archive, encoding="utf-8") as f:
            return f.readlines()

    @staticmethod
    def _entry(track_id="4uLU6hMCjMI75M1A2tKUQC", artist="A", title="B (Extended Mix)",
               path=r"C:\Library\Techno\A - B (Extended Mix).mp3"):
        return {"id": track_id, "artist": artist, "title": title, "path": path}

    def test_seed_creates_file_with_zotify_format(self):
        n = seed_song_archive([self._entry()], archive_path=self.archive)
        self.assertEqual(n, 1)
        lines = self._read()
        self.assertEqual(len(lines), 1)
        fields = lines[0].rstrip("\n").split("\t")
        # zotify-Format: id, timestamp, author, name, filepath — ids() liest
        # Feld 1, paths() das LETZTE Feld; beides muss stimmen.
        self.assertEqual(len(fields), 5)
        self.assertEqual(fields[0], "4uLU6hMCjMI75M1A2tKUQC")
        self.assertIn(_MA_SEED_MARKER, fields[1])
        self.assertEqual(fields[2], "A")
        self.assertEqual(fields[3], "B (Extended Mix)")
        self.assertEqual(fields[4], r"C:\Library\Techno\A - B (Extended Mix).mp3")

    def test_seed_appends_to_existing_archive(self):
        with open(self.archive, "w", encoding="utf-8", newline="") as f:
            f.write(FOREIGN_LINE)
        seed_song_archive([self._entry()], archive_path=self.archive)
        lines = self._read()
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0], FOREIGN_LINE)

    def test_seed_skips_entries_without_id(self):
        n = seed_song_archive(
            [self._entry(track_id=""), self._entry(track_id=None)],
            archive_path=self.archive,
        )
        self.assertEqual(n, 0)
        self.assertFalse(os.path.exists(self.archive))

    def test_seed_strips_tabs_and_newlines_from_fields(self):
        seed_song_archive(
            [self._entry(artist="A\tB", title="C\nD")],
            archive_path=self.archive,
        )
        fields = self._read()[0].rstrip("\n").split("\t")
        # Tab/Newline im Feld wuerde das tab-separierte Format zerstoeren.
        self.assertEqual(len(fields), 5)
        self.assertEqual(fields[2], "A B")
        self.assertEqual(fields[3], "C D")

    def test_unseed_removes_only_marked_lines(self):
        with open(self.archive, "w", encoding="utf-8", newline="") as f:
            f.write(FOREIGN_LINE)
        seed_song_archive([self._entry(), self._entry(track_id="7ouMYWpwJ422jRcDASZB7P")],
                          archive_path=self.archive)
        removed = unseed_song_archive(archive_path=self.archive)
        self.assertEqual(removed, 2)
        self.assertEqual(self._read(), [FOREIGN_LINE])

    def test_unseed_roundtrip_restores_original_content(self):
        original = FOREIGN_LINE + FOREIGN_LINE.replace("3n3Ppam", "9x9Qqbn")
        with open(self.archive, "w", encoding="utf-8", newline="") as f:
            f.write(original)
        seed_song_archive([self._entry()], archive_path=self.archive)
        unseed_song_archive(archive_path=self.archive)
        with open(self.archive, encoding="utf-8") as f:
            self.assertEqual(f.read(), original)

    def test_unseed_missing_file_returns_zero(self):
        self.assertEqual(unseed_song_archive(archive_path=self.archive), 0)

    def test_unseed_without_seeds_is_noop(self):
        with open(self.archive, "w", encoding="utf-8", newline="") as f:
            f.write(FOREIGN_LINE)
        self.assertEqual(unseed_song_archive(archive_path=self.archive), 0)
        self.assertEqual(self._read(), [FOREIGN_LINE])

    def test_double_seed_then_unseed_removes_all_seeded(self):
        # Simuliert einen Crash-Run (Seeds blieben liegen) + neuen Run.
        seed_song_archive([self._entry()], archive_path=self.archive)
        seed_song_archive([self._entry(track_id="7ouMYWpwJ422jRcDASZB7P")],
                          archive_path=self.archive)
        removed = unseed_song_archive(archive_path=self.archive)
        self.assertEqual(removed, 2)
        self.assertEqual(self._read(), [])

    def test_seed_after_file_without_trailing_newline(self):
        # Hand-editiertes Archiv ohne End-Newline: die Seed-Zeile darf NICHT
        # an die letzte fremde Zeile ankleben (wuerde beide Eintraege zerstoeren).
        with open(self.archive, "w", encoding="utf-8", newline="") as f:
            f.write(FOREIGN_LINE.rstrip("\n"))
        seed_song_archive([self._entry()], archive_path=self.archive)
        lines = self._read()
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0], FOREIGN_LINE)
        unseed_song_archive(archive_path=self.archive)
        self.assertEqual(self._read(), [FOREIGN_LINE])

    def test_marker_in_foreign_track_name_is_not_removed(self):
        # Marker zaehlt NUR im Timestamp-Feld (Feld 2) — eine fremde Zeile,
        # deren Track-NAME den Marker-Text enthaelt, bleibt erhalten.
        tricky = f"1a2b3c4d5e\t2026-01-01 10:00:00\tX\tSong {_MA_SEED_MARKER}\tC:\\x.mp3\n"
        with open(self.archive, "w", encoding="utf-8", newline="") as f:
            f.write(tricky)
        self.assertEqual(unseed_song_archive(archive_path=self.archive), 0)
        self.assertEqual(self._read(), [tricky])


if __name__ == "__main__":
    unittest.main()
