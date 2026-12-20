"""Genre/Cover: der Core sagt, ob ein Lauf WIRKLICH abgebrochen wurde (10.11.2026).

Seit gestoppte Laeufe gelb als "Abgebrochen" enden, reicht das Cancel-Flag des
Workers als Beleg nicht mehr: kommt der Stop, waehrend der letzte Eintrag
schon laeuft, verarbeitet der Core trotzdem alles — der Lauf ist komplett und
soll "Fertig" melden. Deshalb melden die Cores selbst, ob ihre Schleife per
Stop endete (wie MP3Gain.process und der Finder): GenreDetector.aborted,
CoverArtFetcher.process_directory()['aborted'].

Lauf: py -m pytest tests/test_run_aborted_verdict.py -q
"""

import os
import tempfile
import types
import unittest
from unittest import mock

from musicautomate.core import cover_fetcher as cf
from musicautomate.core.cover_fetcher import CoverArtFetcher
from musicautomate.core.genre_detector import GenreDetector


class GenreDetectorAbortedTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        for i in range(3):
            open(os.path.join(self._tmp.name, f"Artist - Track {i}.mp3"), "w").close()
        self.done = []
        d = GenreDetector.__new__(GenreDetector)
        d._log = lambda *a, **k: None
        d.request_delay = 0

        def detect(f):
            self.done.append(f.name)
            return types.SimpleNamespace(filepath=f, genre="Techno")

        d.detect = detect
        d._read_artist_title_tags = lambda fp: ("Artist", "Track")
        self.detector = d

    def test_stop_between_files_is_reported_as_aborted(self):
        results = self.detector.detect_directory(
            self._tmp.name, cancel_check=lambda: len(self.done) >= 1)
        self.assertEqual(len(results), 1)
        self.assertTrue(self.detector.aborted)

    def test_stop_during_the_last_file_is_a_complete_run(self):
        # Das Flag kippt erst, wenn die letzte Datei schon verarbeitet wird.
        results = self.detector.detect_directory(
            self._tmp.name, cancel_check=lambda: len(self.done) >= 3)
        self.assertEqual(len(results), 3)
        self.assertFalse(self.detector.aborted)

    def test_regular_run_is_not_aborted(self):
        self.detector.detect_directory(self._tmp.name)
        self.assertFalse(self.detector.aborted)

    def test_second_run_resets_the_verdict(self):
        self.detector.detect_directory(self._tmp.name, cancel_check=lambda: True)
        self.assertTrue(self.detector.aborted)
        self.detector.detect_directory(self._tmp.name)
        self.assertFalse(self.detector.aborted)

    def test_genre_worker_passes_the_verdict_on(self):
        from musicautomate.gui.widgets import workers

        for verdict in (True, False):
            with self.subTest(aborted=verdict):
                class _Detector:
                    aborted = verdict

                    def __init__(self, log=None):
                        pass

                    def detect_directory(self, directory, progress_cb=None, cancel_check=None):
                        return []

                with mock.patch("musicautomate.core.genre_detector.GenreDetector", _Detector):
                    result = workers.GenreWorker("dir")._do_work()
                self.assertIs(result["aborted"], verdict)


class CoverFetcherAbortedTests(unittest.TestCase):
    FILES = ["a.mp3", "b.mp3", "c.mp3"]

    def _fetcher(self, statuses):
        self.done = []
        f = CoverArtFetcher.__new__(CoverArtFetcher)
        f._log = lambda *a, **k: None
        f._client_id = "id"
        f._client_secret = "secret"
        f._find_audio_files = lambda target: list(self.FILES)
        f._prescan = lambda files: [(fp, statuses.get(fp, "missing")) for fp in files]
        f._convert_id3_versions = lambda all_statuses: None
        f._get_spotify = lambda: None

        def process(filepath, filename, sp, prefix):
            self.done.append(filename)
            return "found"

        f._process_file = process
        return f

    def _run(self, fetcher, cancel_check=None):
        ticks = []
        with mock.patch("musicautomate.core.spotify_session.check_spotify_credentials"), \
             mock.patch.object(cf.time, "sleep"):
            result = fetcher.process_directory(
                "dir", progress_cb=lambda c, t: ticks.append((c, t)), cancel_check=cancel_check)
        return result, ticks

    def test_stop_between_files_is_reported_as_aborted(self):
        fetcher = self._fetcher({})
        result, ticks = self._run(fetcher, cancel_check=lambda: len(self.done) >= 1)
        self.assertTrue(result["aborted"])
        self.assertEqual(ticks, [(1, 3)])

    def test_stop_during_the_last_file_is_a_complete_run(self):
        fetcher = self._fetcher({})
        result, ticks = self._run(fetcher, cancel_check=lambda: len(self.done) >= 3)
        self.assertFalse(result["aborted"])
        self.assertEqual(ticks[-1], (3, 3))

    def test_regular_run_is_not_aborted(self):
        result, _ticks = self._run(self._fetcher({}))
        self.assertFalse(result["aborted"])

    def test_nothing_to_do_is_a_complete_run_even_with_stop_pressed(self):
        # Alle Cover ok: der Core hat nichts abzubrechen (Stop greift erst in
        # der Spotify-Schleife) — das Ergebnis ist vollstaendig.
        fetcher = self._fetcher({fp: "ok" for fp in self.FILES})
        result, ticks = self._run(fetcher, cancel_check=lambda: True)
        self.assertFalse(result["aborted"])
        self.assertEqual(ticks, [])

    def test_empty_directory_is_a_complete_run(self):
        fetcher = self._fetcher({})
        fetcher._find_audio_files = lambda target: []
        result, _ticks = self._run(fetcher, cancel_check=lambda: True)
        self.assertFalse(result["aborted"])


if __name__ == "__main__":
    unittest.main()
