"""Library-Abgleich sieht auch den Download-Ordner (music_dir).

Bug 01.11.2026: 'Aphøtic - Ethereal.mp3' lag seit dem 25.10. in newTracks
(geladen, noch nicht exportiert), war aber wieder in der Playlist. Der
Abgleich indexierte nur library_dir -> "keine Duplikate", zotify meldete
dann 'FILE ALREADY EXISTS' (SKIPPING, kein DOWNLOADED) -> kein Sofortpfad,
kein Playlist-Remove, Track bleibt bei jedem Lauf in der Playlist haengen.
Der Finder nutzt denselben Index und hatte dieselbe blinde Stelle.

Lauf: py -m pytest tests/test_library_index_music_dir.py -v
"""

import functools
import os
import tempfile
import threading
import unittest
from threading import Event
from types import SimpleNamespace
from unittest import mock

from musicautomate.core import extended_finder as ef_mod
from musicautomate.core.extended_finder import ExtendedFinder
from musicautomate.core.library_index import LibraryIndex

INTEGRITY = "musicautomate.core.mp3_integrity.check_mp3_integrity"


def _ok(path, **kwargs):
    return SimpleNamespace(ok=True, reason="")


def _corrupt(path, **kwargs):
    return SimpleNamespace(ok=False, reason="Frame-Kette reißt bei 1234")


def _touch(*parts):
    path = os.path.join(*parts)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "w").close()
    return path


def _track(track_id, artist, title):
    return {"id": track_id, "artist": artist, "title": title, "duration_ms": 0}


class _Cfg:
    def __init__(self, values):
        self._values = values

    def get(self, key, default=None):
        return self._values.get(key, default)

    def __getitem__(self, key):
        return self._values[key]


class LibraryIndexMusicDirTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.library_dir = os.path.join(self._tmp.name, "Library")
        self.music_dir = os.path.join(self._tmp.name, "newTracks")
        os.makedirs(self.library_dir)
        os.makedirs(self.music_dir)
        # Leere Test-Dateien wuerden den Frame-Check nie bestehen — Default
        # "intakt", die Integritaets-Tests patchen gezielt um.
        from musicautomate.core import mp3_integrity
        self._real_check = mp3_integrity.check_mp3_integrity
        patcher = mock.patch(INTEGRITY, _ok)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _index(self, **kw):
        index = LibraryIndex(library_dir=self.library_dir, **kw)
        index.scan()
        return index

    def test_music_dir_file_is_a_duplicate_with_source(self):
        _touch(self.music_dir, "Aphøtic - Ethereal.mp3")
        index = self._index(music_dir=self.music_dir)
        dups = index.match_tracks([_track("t1", "Aphøtic", "Ethereal")], threshold=85)
        self.assertIn("t1", dups)
        self.assertEqual(dups["t1"]["source"], "music_dir")
        self.assertEqual(dups["t1"]["filename"], "Aphøtic - Ethereal.mp3")

    def test_library_file_has_source_library(self):
        _touch(self.library_dir, "Techno", "A - B.mp3")
        index = self._index(music_dir=self.music_dir)
        dups = index.match_tracks([_track("t1", "A", "B")], threshold=85)
        self.assertEqual(dups["t1"]["source"], "library")

    def test_scan_counts_both_folders(self):
        _touch(self.library_dir, "A - B.mp3")
        _touch(self.music_dir, "C - D.mp3")
        _touch(self.music_dir, "noschema.mp3")
        index = self._index(music_dir=self.music_dir)
        self.assertEqual(index.size, 2)
        self.assertEqual(index.music_dir_size, 1)

    def test_explicit_library_dir_without_music_dir_scans_library_only(self):
        _touch(self.music_dir, "C - D.mp3")
        index = self._index()
        dups = index.match_tracks([_track("t1", "C", "D")], threshold=85)
        self.assertEqual(dups, {})
        self.assertEqual(index.music_dir_size, 0)

    def test_music_dir_inside_library_dir_is_not_walked_twice(self):
        inner = os.path.join(self.library_dir, "Inbox")
        _touch(inner, "C - D.mp3")
        index = self._index(music_dir=inner)
        self.assertEqual(index.size, 1)
        self.assertEqual(index.music_dir_size, 0)
        dups = index.match_tracks([_track("t1", "C", "D")], threshold=85)
        self.assertEqual(dups["t1"]["source"], "library")

    def test_same_folder_is_not_walked_twice(self):
        _touch(self.library_dir, "C - D.mp3")
        index = self._index(music_dir=self.library_dir + os.sep)
        self.assertEqual(index.size, 1)

    def test_missing_music_dir_is_ignored(self):
        _touch(self.library_dir, "A - B.mp3")
        index = self._index(music_dir=os.path.join(self._tmp.name, "gibtsnicht"))
        self.assertEqual(index.size, 1)

    def test_default_constructor_takes_music_dir_from_config(self):
        _touch(self.music_dir, "Aphøtic - Ethereal.mp3")
        cfg = _Cfg({"library_dir": self.library_dir, "music_dir": self.music_dir})
        with mock.patch("musicautomate.core.config.Config", lambda: cfg):
            index = LibraryIndex()
            index.scan()
        dups = index.match_tracks([_track("t1", "Aphøtic", "Ethereal")], threshold=85)
        self.assertEqual(dups["t1"]["source"], "music_dir")

    def test_exact_library_hit_wins_over_music_dir_hit(self):
        _touch(self.library_dir, "A - B.mp3")
        _touch(self.music_dir, "A - B.mp3")
        index = self._index(music_dir=self.music_dir)
        dups = index.match_tracks([_track("t1", "A", "B")], threshold=85)
        self.assertEqual(dups["t1"]["source"], "library")

    def test_scan_logs_music_dir_count(self):
        logs = []
        _touch(self.library_dir, "A - B.mp3")
        _touch(self.music_dir, "C - D.mp3")
        index = LibraryIndex(library_dir=self.library_dir, music_dir=self.music_dir, log=logs.append)
        index.scan()
        self.assertTrue(any("Download-Ordner" in l and "1" in l for l in logs), logs)

    # --- Integritaets-Gate: beschaedigte Leiche in newTracks zaehlt NICHT ---
    # (Review 01.11.2026: der Downloader konnte eine korrupte Datei nicht
    # loeschen (gesperrt), liess den Track bewusst in der Playlist — der
    # naechste Lauf haette ihn wegen genau dieser Datei entfernt.)

    def test_corrupt_music_dir_file_is_not_a_duplicate(self):
        logs = []
        _touch(self.music_dir, "A - B.mp3")
        with mock.patch(INTEGRITY, _corrupt):
            index = LibraryIndex(library_dir=self.library_dir, music_dir=self.music_dir, log=logs.append)
            index.scan()
            dups = index.match_tracks([_track("t1", "A", "B")], threshold=85)
        self.assertEqual(dups, {})
        line = next(l for l in logs if "A - B.mp3" in l)
        self.assertIn("beschädigt", line)
        self.assertIn("Frame-Kette", line)

    def test_unreadable_music_dir_file_is_not_a_duplicate(self):
        _touch(self.music_dir, "A - B.mp3")

        def locked(path, **kwargs):
            raise PermissionError("gesperrt")

        with mock.patch(INTEGRITY, locked):
            index = self._index(music_dir=self.music_dir)
            dups = index.match_tracks([_track("t1", "A", "B")], threshold=85)
        self.assertEqual(dups, {})

    def test_corrupt_music_dir_file_falls_back_to_library_hit(self):
        _touch(self.library_dir, "A - B.mp3")
        _touch(self.music_dir, "A - B.mp3")
        with mock.patch(INTEGRITY, _corrupt):
            index = self._index(music_dir=self.music_dir)
            dups = index.match_tracks([_track("t1", "A", "B")], threshold=85)
        self.assertEqual(dups["t1"]["source"], "library")

    def test_exact_mix_gate_uses_duration_and_ffmpeg(self):
        # Audit: beim exakten Mix zaehlt die Spotify-Laufzeit mit (ein
        # abgeschnittener Download ist nicht "vorhanden"); ffmpeg-Decode dazu.
        _touch(self.music_dir, "A - B.mp3")
        seen = {}

        def spy(path, expected_ms=None, ffmpeg_exe=None):
            seen.update(expected_ms=expected_ms, ffmpeg_exe=ffmpeg_exe)
            return _ok(path)

        with mock.patch(INTEGRITY, spy), \
             mock.patch.object(LibraryIndex, "_ffmpeg_exe", staticmethod(lambda: "C:/ff/ffmpeg.exe")):
            index = self._index(music_dir=self.music_dir)
            track = dict(_track("t1", "A", "B"), duration_ms=247_431)
            dups = index.match_tracks([track], threshold=85)
        self.assertIn("t1", dups)
        self.assertEqual(seen, {"expected_ms": 247_431, "ffmpeg_exe": "C:/ff/ffmpeg.exe"})

    def test_longer_version_gate_ignores_duration(self):
        # Audit: Extended Mix im Ordner vs. Radio-Edit-Laenge der
        # Playlist ist keine Beschaedigung — Finder-Fallback ohne Laufzeit.
        _touch(self.music_dir, "A - B (Extended Mix).mp3")
        seen = []

        def spy(path, expected_ms=None, ffmpeg_exe=None):
            seen.append(expected_ms)
            return _ok(path)

        with mock.patch(INTEGRITY, spy):
            index = self._index(music_dir=self.music_dir)
            track = dict(_track("t1", "A", "B"), duration_ms=180_000)
            dups = index.match_tracks([track], threshold=85, accept_longer_version=True)
        self.assertTrue(dups["t1"]["longer_version"])
        self.assertEqual(seen, [None])

    def test_library_subfolder_inside_music_dir_is_not_walked_twice(self):
        # music_dir = Elternordner der Library (Audit 01.11.2026).
        lib_inside = os.path.join(self.music_dir, "Library")
        _touch(lib_inside, "A - B.mp3")
        _touch(self.music_dir, "C - D.mp3")
        index = LibraryIndex(library_dir=lib_inside, music_dir=self.music_dir)
        index.scan()
        self.assertEqual(index.size, 2)
        self.assertEqual(index.music_dir_size, 1)

    def test_library_files_are_never_integrity_checked(self):
        _touch(self.library_dir, "A - B.mp3")
        calls = []

        def spy(path, **kwargs):
            calls.append(path)
            return _ok(path)

        with mock.patch(INTEGRITY, spy):
            index = self._index(music_dir=self.music_dir)
            index.match_tracks([_track("t1", "A", "B")], threshold=85)
        self.assertEqual(calls, [])

    def test_integrity_check_only_runs_for_scoring_candidates_and_is_cached(self):
        _touch(self.music_dir, "A - B.mp3")
        _touch(self.music_dir, "X - Y.mp3")
        calls = []

        def spy(path, **kwargs):
            calls.append(os.path.basename(path))
            return _ok(path)

        with mock.patch(INTEGRITY, spy):
            index = self._index(music_dir=self.music_dir)
            index.match_tracks([_track("t1", "A", "B"), _track("t2", "A", "B")], threshold=85)
        self.assertEqual(calls, ["A - B.mp3"])

    def test_non_mp3_in_music_dir_skips_integrity_check(self):
        _touch(self.music_dir, "A - B.flac")
        with mock.patch(INTEGRITY, _corrupt):
            index = self._index(music_dir=self.music_dir)
            dups = index.match_tracks([_track("t1", "A", "B")], threshold=85)
        self.assertEqual(dups["t1"]["source"], "music_dir")

    def test_real_integrity_check_rejects_empty_file(self):
        """Ohne Patch: eine leere/kaputte MP3 in newTracks zaehlt nicht."""
        _touch(self.music_dir, "A - B.mp3")
        with mock.patch(INTEGRITY, self._real_check):
            index = self._index(music_dir=self.music_dir)
            dups = index.match_tracks([_track("t1", "A", "B")], threshold=85)
        self.assertEqual(dups, {})


class FinderMusicDirTests(unittest.TestCase):
    """Finder: Treffer im Download-Ordner -> Kachel grau, Skip-/Remove-Zeile
    nennt den Download-Ordner statt der Library."""

    ETHEREAL = {
        "id": "7x", "name": "Ethereal",
        "artists": [{"name": "Aphøtic"}], "duration_ms": 180000,
    }

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.library_dir = os.path.join(self._tmp.name, "Library")
        self.music_dir = os.path.join(self._tmp.name, "newTracks")
        os.makedirs(self.library_dir)
        _touch(self.music_dir, "Aphøtic - Ethereal.mp3")

        self.logs: list[str] = []
        self.states: list[tuple] = []
        finder = ExtendedFinder.__new__(ExtendedFinder)
        finder._log = lambda msg, **k: self.logs.append(msg)
        finder._stop_event = Event()
        finder._no_replacement_ids = set()
        finder._found_ids = set()
        finder._library_dup_ids = {}
        finder._track_state_cb = lambda tid, state, label: self.states.append((tid, state, label))
        finder._track_removed_cb = None
        finder._playlist_lock = threading.Lock()
        self.finder = finder

        cfg = _Cfg({"library_dedup_threshold": 85})
        for target in (
            mock.patch(INTEGRITY, _ok),
            mock.patch.object(ef_mod, "LibraryIndex",
                              functools.partial(LibraryIndex, library_dir=self.library_dir,
                                                music_dir=self.music_dir)),
            mock.patch("musicautomate.core.config.Config", lambda: cfg),
        ):
            target.start()
            self.addCleanup(target.stop)

    def test_check_reports_music_dir_hit(self):
        dups = self.finder._check_library_duplicates([self.ETHEREAL])
        self.assertEqual(dups["7x"]["source"], "music_dir")
        line = next(l for l in self.logs if "Aphøtic - Ethereal.mp3" in l)
        self.assertIn("Download-Ordner", line)

    def test_badge_is_neue_tracks_and_fits_the_tile(self):
        self.finder._library_dup_ids = self.finder._check_library_duplicates([self.ETHEREAL])
        self.finder._process_track(None, "pl", self.ETHEREAL, 1, 1)
        self.assertEqual(self.states[-1], ("7x", "skip", "Neue Tracks"))

    def test_skip_line_names_the_download_folder(self):
        self.finder._library_dup_ids = self.finder._check_library_duplicates([self.ETHEREAL])
        self.logs.clear()
        result = self.finder._process_track(None, "pl", self.ETHEREAL, 1, 1)
        self.assertEqual(result, "skipped")
        self.assertIn("Download-Ordner", self.logs[-1])
        self.assertNotIn("bereits in Library", self.logs[-1])

    def test_remove_line_names_the_download_folder(self):
        sp = mock.Mock()
        self.finder._remove_track_from_playlist(
            sp, "pl", "7x", track="Aphøtic - Ethereal",
            library_file="Aphøtic - Ethereal.mp3", source="music_dir",
        )
        sp.playlist_remove_all_occurrences_of_items.assert_called_once_with("pl", ["7x"])
        self.assertIn("Download-Ordner", self.logs[-1])
        self.assertIn("Aphøtic - Ethereal.mp3", self.logs[-1])


class I18nParityTests(unittest.TestCase):
    def test_new_strings_have_english_mapping(self):
        from musicautomate.core.i18n import _EN
        for key in (
            "Neue Tracks",
            "Library-Abgleich: {file} im Download-Ordner ist beschädigt oder nicht lesbar ({reason}) — zählt nicht als vorhanden.",
            "  Bereits im Download-Ordner: {artist} - {title} -> {file} (Score {score})",
            "  Längere Version bereits im Download-Ordner: {artist} - {title} -> {file} (Score {score})",
            "  [Playlist] {label} entfernt — bereits im Download-Ordner: {file}",
            "  [Playlist] {label} entfernt — längere Version bereits im Download-Ordner: {file}",
            "{prefix} Übersprungen (bereits im Download-Ordner: {file})",
            "{prefix} Übersprungen (längere Version bereits im Download-Ordner: {file})",
            "Library-Abgleich: zusätzlich {n} Datei(en) im Download-Ordner indexiert.",
        ):
            self.assertIn(key, _EN, key)


if __name__ == "__main__":
    unittest.main()
