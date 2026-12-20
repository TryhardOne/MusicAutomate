"""Unit-Tests fuer die Zuordnung "neue Dateien" im Downloader
(core/downloader.py: run / _run_zotify / _rename_files).

Hintergrund (09.08.2026): music_dir kann auf einem Cloud-Laufwerk liegen
und wird auch manuell befuellt (Beatport-/Hardtunes-Downloads). Der fruehere
Ordner-Diff (files_after - files_before) hat JEDE waehrend des Zotify-Runs
aufgetauchte Datei als "heruntergeladen" gezaehlt, umbenannt, getaggt und
gegen die Playlist gematcht — bei einem Fuzzy-Match >= 75 wuerde dadurch ein
Playlist-Track entfernt, den Zotify nie geladen hat.

Quelle der Wahrheit sind stattdessen die von Zotify selbst gemeldeten
'###   DOWNLOADED: "..."   ###'-Zeilen.

Lauf: py -m unittest tests.test_downloader_new_files -v
"""

import os
import tempfile
import unittest
from unittest import mock

from musicautomate.core.downloader import Downloader


def _make_downloader(music_dir):
    """Downloader ohne __init__ bauen — kein Zugriff auf die echte Config."""
    d = object.__new__(Downloader)
    d._log = lambda msg, track="": None
    d._music_dir = music_dir
    d._playlist_url = "https://open.spotify.com/playlist/abc123DEF456"
    d._client_id = ""
    d._client_secret = ""
    d._redirect_uri = ""
    d._sp = None
    d._proc = None
    d._last_download_ts = None
    # Die 1-Byte-Fake-Dateien dieser Tests sind keine MP3s — die
    # Integritaetspruefung (core/mp3_integrity) wird hier neutralisiert; sie
    # hat eigene Tests (test_mp3_integrity, test_downloader_integrity_retry).
    from musicautomate.core.mp3_integrity import IntegrityResult
    d._check_integrity = lambda path, expected_ms=None: IntegrityResult(ok=True)
    return d


def _touch(path):
    with open(path, "wb") as f:
        f.write(b"\x00")
    return path


PLAYLIST = [
    {"id": "id1", "artist": "ArtistA", "title": "Alpha",
     "artists": [{"id": "a1", "name": "ArtistA"}], "duration_ms": 1000, "cover_url": None},
    {"id": "id2", "artist": "ArtistB", "title": "Beta",
     "artists": [{"id": "b1", "name": "ArtistB"}], "duration_ms": 1000, "cover_url": None},
]


class RunAttributionTests(unittest.TestCase):
    """run() darf nur von Zotify gemeldete Dateien zaehlen/matchen."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.music_dir = self._tmp.name
        self.d = _make_downloader(self.music_dir)
        self.removed_ids = []

        # Vor dem Run vorhandene Datei — war schon immer geschuetzt.
        _touch(os.path.join(self.music_dir, "Old - Track.mp3"))

        self.d._get_spotify = lambda: object()
        self.d._get_playlist_tracks = lambda sp, pid: list(PLAYLIST)
        self.d._check_library_duplicates = (
            lambda tracks, dedup_cb=None, cancel_check=None: {}
        )
        self.d._remove_from_playlist = (
            lambda sp, pid, ids: self.removed_ids.extend(ids)
        )

        def fake_run_zotify(cancel_check=None, progress_cb=None, total=0,
                            playlist_tracks=None, downloaded_names=None, on_downloaded=None):
            # Zotify laedt die beiden Playlist-Tracks...
            for fname in ("ArtistA - Alpha.mp3", "ArtistB - Beta.mp3"):
                _touch(os.path.join(self.music_dir, fname))
                if downloaded_names is not None:
                    downloaded_names.add(fname)
            # ...und WAEHREND des Runs kommt eine fremde Datei an (manueller
            # Store-Download / Cloud-Sync). Der Name matcht bewusst das
            # Rename-Schema "Artist - Title - Mix", um Kollateral-Renames
            # nachzuweisen, und fuzzy-matcht auf Playlist-Track "Alpha".
            _touch(os.path.join(self.music_dir, "ArtistA - Alpha - Extended Mix.mp3"))

        self.d._run_zotify = fake_run_zotify

    def tearDown(self):
        self._tmp.cleanup()

    def _run(self):
        with mock.patch("musicautomate.core.zotify_config.seed_song_archive",
                        return_value=0), \
             mock.patch("musicautomate.core.zotify_config.unseed_song_archive",
                        return_value=0), \
             mock.patch("musicautomate.core.downloader.ArtistActivityTracker") as tracker:
            tracker.return_value.record = lambda *a, **kw: None
            return self.d.run()

    def test_only_zotify_reported_files_counted_as_downloaded(self):
        stats = self._run()
        self.assertEqual(stats["downloaded"], 2)

    def test_foreign_midrun_file_is_not_matched_against_playlist(self):
        stats = self._run()
        self.assertEqual(stats["matched"], 2)
        # id1/id2 wurden von Zotify geladen -> duerfen entfernt werden; die
        # Fremddatei darf KEINEN (weiteren) Remove ausloesen.
        self.assertEqual(sorted(self.removed_ids), ["id1", "id2"])

    def test_foreign_midrun_file_is_not_renamed(self):
        self._run()
        # Fremddatei bleibt byte-genau unangetastet liegen.
        self.assertTrue(os.path.exists(
            os.path.join(self.music_dir, "ArtistA - Alpha - Extended Mix.mp3")))
        self.assertFalse(os.path.exists(
            os.path.join(self.music_dir, "ArtistA - Alpha (Extended Mix).mp3")))


class CancelledRunForeignLogTests(unittest.TestCase):
    """Nach einem Abbruch mitten im Zotify-Run kann der Ordner-Diff auch
    FERTIGE Zotify-Downloads enthalten, deren DOWNLOADED-Zeile durch den Kill
    nie ankam (zotify schreibt die Datei final, BEVOR es die Zeile printet).
    Das Log darf dann nicht behaupten, die Datei sei extern reingelegt worden."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.music_dir = self._tmp.name
        self.logged = []
        self.d = _make_downloader(self.music_dir)
        self.d._log = lambda msg, track="": self.logged.append(msg)
        self.d._get_spotify = lambda: object()
        self.d._get_playlist_tracks = lambda sp, pid: list(PLAYLIST)
        self.d._check_library_duplicates = (
            lambda tracks, dedup_cb=None, cancel_check=None: {}
        )
        self.d._remove_from_playlist = lambda sp, pid, ids: None
        self.cancelled = False

        def fake_run_zotify(cancel_check=None, progress_cb=None, total=0,
                            playlist_tracks=None, downloaded_names=None, on_downloaded=None):
            # Track 1 wird gemeldet; Track 2 liegt fertig auf der Platte, aber
            # der Kill kam vor der DOWNLOADED-Zeile. Danach gilt der Run als
            # abgebrochen.
            _touch(os.path.join(self.music_dir, "ArtistA - Alpha.mp3"))
            if downloaded_names is not None:
                downloaded_names.add("ArtistA - Alpha.mp3")
            _touch(os.path.join(self.music_dir, "ArtistB - Beta.mp3"))
            self.cancelled = True

        self.d._run_zotify = fake_run_zotify

    def tearDown(self):
        self._tmp.cleanup()

    def test_cancelled_run_does_not_claim_files_came_from_elsewhere(self):
        with mock.patch("musicautomate.core.zotify_config.seed_song_archive",
                        return_value=0), \
             mock.patch("musicautomate.core.zotify_config.unseed_song_archive",
                        return_value=0), \
             mock.patch("musicautomate.core.downloader.ArtistActivityTracker"):
            self.d.run(cancel_check=lambda: self.cancelled)
        joined = "\n".join(self.logged)
        self.assertNotIn("extern in den Musik-Ordner gelegt", joined)
        self.assertIn("nicht zugeordnet", joined)


class RunZotifyMarkerCollectionTests(unittest.TestCase):
    """_run_zotify sammelt die Dateinamen aus DOWNLOADED:-Zeilen."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.d = _make_downloader(self._tmp.name)
        self.d.ensure_logged_in = lambda cancel_check=None: True

    def tearDown(self):
        self._tmp.cleanup()

    def _run_with_lines(self, lines):
        collected = set()

        class FakeProc:
            stdout = iter(lines)
            returncode = 0
            pid = 4711

            @staticmethod
            def wait(timeout=None):
                return 0

            @staticmethod
            def poll():
                return 0

        with mock.patch("musicautomate.core.zotify_config.write_zotify_config"), \
             mock.patch("musicautomate.core.zotify_config.sanitize_song_archives"), \
             mock.patch("musicautomate.core.zotify_config.patch_zotify_type_dispatch"), \
             mock.patch("musicautomate.core.zotify_config.patch_zotify_bulk_wait_jitter"), \
             mock.patch("musicautomate.core.downloader.resolve_executable_path",
                        return_value=None), \
             mock.patch("musicautomate.core.downloader.subprocess.Popen",
                        return_value=FakeProc()):
            self.d._run_zotify(total=0, downloaded_names=collected)
        return collected

    def test_downloaded_markers_collected_skipping_ignored(self):
        collected = self._run_with_lines([
            '###   DOWNLOADED: "ArtistA - Alpha.mp3"   ###\n',
            '###   SKIPPING:   "ArtistC - Gamma" (SONG IS UNAVAILABLE)   ###\n',
            '###   DOWNLOADED: "ArtistB - Beta.mp3"   ###\n',
        ])
        self.assertEqual(collected, {"ArtistA - Alpha.mp3", "ArtistB - Beta.mp3"})


class RenameOnlyTests(unittest.TestCase):
    """_rename_files arbeitet auf einer expliziten Datei-Menge und liefert
    das Mapping alt->neu (fuer die Pfad-Nachverfolgung in run())."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.music_dir = self._tmp.name
        self.d = _make_downloader(self.music_dir)

    def tearDown(self):
        self._tmp.cleanup()

    def test_renames_only_given_files_and_returns_mapping(self):
        inside = _touch(os.path.join(self.music_dir, "A - B - Extended Mix.mp3"))
        outside = _touch(os.path.join(self.music_dir, "C - D - Extended Mix.mp3"))

        mapping = self.d._rename_files(only={inside})

        expected = os.path.join(self.music_dir, "A - B (Extended Mix).mp3")
        self.assertEqual(mapping, {inside: expected})
        self.assertTrue(os.path.exists(expected))
        # Nicht uebergebene Datei bleibt unangetastet.
        self.assertTrue(os.path.exists(outside))

    def test_no_rename_needed_returns_empty_mapping(self):
        plain = _touch(os.path.join(self.music_dir, "A - B.mp3"))
        self.assertEqual(self.d._rename_files(only={plain}), {})
        self.assertTrue(os.path.exists(plain))


if __name__ == "__main__":
    unittest.main()
