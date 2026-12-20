"""Unit-Tests fuer den Download-Autofix in Downloader.run():
beschaedigte Downloads erkennen -> loeschen -> Archiv freigeben ->
Rate-Limit-Pause -> erneut laden (max. MAX_REDOWNLOAD_ROUNDS Runden).

Die Integritaetspruefung selbst (core/mp3_integrity) wird hier gemockt und
hat eigene Tests (test_mp3_integrity). Zotify wird durch fake_run_zotify
ersetzt, das pro Aufruf Dateien anlegt und per DOWNLOADED meldet.

Lauf: py -m unittest tests.test_downloader_integrity_retry -v
"""

import os
import tempfile
import unittest
from unittest import mock

from musicautomate.core import downloader as dl_mod
from musicautomate.core.downloader import Downloader, MAX_REDOWNLOAD_ROUNDS
from musicautomate.core.mp3_integrity import IntegrityResult


PLAYLIST = [
    {"id": "id1aaaaaaaaaaaaaaaaaaa", "artist": "ArtistA", "title": "Alpha",
     "artists": [{"id": "a1", "name": "ArtistA"}], "duration_ms": 200_000, "cover_url": None},
    {"id": "id2bbbbbbbbbbbbbbbbbbb", "artist": "ArtistB", "title": "Beta",
     "artists": [{"id": "b1", "name": "ArtistB"}], "duration_ms": 180_000, "cover_url": None},
]
ID1, ID2 = PLAYLIST[0]["id"], PLAYLIST[1]["id"]


def _touch(path, payload=b"\x00"):
    with open(path, "wb") as f:
        f.write(payload)
    return path


def _write_tagged_mp3(path, track_id):
    """Echte ID3v2 mit TXXX:TRACKID (wie zotify) + ein bisschen Pseudo-Audio."""
    from mutagen.id3 import ID3, TXXX, TIT2
    _touch(path, b"\x00" * 64)
    tags = ID3()
    tags.add(TIT2(encoding=3, text="x"))
    tags.add(TXXX(encoding=3, desc="TRACKID", text=track_id))
    tags.add(TXXX(encoding=3, desc="URI", text=f"track:{track_id}"))
    tags.save(path, v2_version=3)
    return path


class _Harness(unittest.TestCase):
    """Gemeinsamer Aufbau: Downloader ohne __init__, Zotify + Spotify gemockt."""

    # Pro Zotify-Aufruf: Liste von (Dateiname, Inhalt) die "geladen" werden.
    zotify_rounds: list = []
    # Pro (Basename, Aufruf-Nr. der Pruefung) -> IntegrityResult; Default OK.
    verdicts: dict = {}

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.music_dir = self._tmp.name
        self.logged = []
        self.removed_ids = []
        self.zotify_calls = 0
        self.zotify_progress_cbs = []
        self.waits = 0
        self.purges = []
        self.check_calls = {}
        self.expected_seen = {}

        d = object.__new__(Downloader)
        d._log = lambda msg, track="": self.logged.append(msg)
        d._music_dir = self.music_dir
        d._playlist_url = "https://open.spotify.com/playlist/abc123DEF456"
        d._client_id = d._client_secret = d._redirect_uri = ""
        d._sp = None
        d._proc = None
        d._last_download_ts = None
        d._get_spotify = lambda: object()
        d._get_playlist_tracks = lambda sp, pid: list(PLAYLIST)
        d._check_library_duplicates = lambda tracks, dedup_cb=None, cancel_check=None: {}
        d._remove_from_playlist = lambda sp, pid, ids: self.removed_ids.extend(ids)
        d._run_zotify = self._fake_run_zotify
        d._check_integrity = self._fake_check
        d._wait_rate_limit_gap = self._fake_wait
        self.d = d

    def tearDown(self):
        self._tmp.cleanup()

    def _fake_run_zotify(self, cancel_check=None, progress_cb=None, total=0,
                         playlist_tracks=None, downloaded_names=None, on_downloaded=None):
        rounds = self.zotify_rounds
        files = rounds[self.zotify_calls] if self.zotify_calls < len(rounds) else []
        self.zotify_calls += 1
        self.zotify_progress_cbs.append(progress_cb)
        for fname, payload in files:
            if callable(payload):
                payload(os.path.join(self.music_dir, fname))
            else:
                _touch(os.path.join(self.music_dir, fname), payload)
            downloaded_names.add(fname)

    def _fake_check(self, path, expected_ms=None):
        base = os.path.basename(path)
        n = self.check_calls.get(base, 0) + 1
        self.check_calls[base] = n
        self.expected_seen[(base, n)] = expected_ms
        self.last_expected = (base, expected_ms)
        return self.verdicts.get((base, n), IntegrityResult(ok=True))

    def _fake_wait(self, cancel_check=None):
        self.waits += 1
        return not (cancel_check and cancel_check())

    def _run(self, cancel_check=None, progress_cb=None):
        with mock.patch("musicautomate.core.zotify_config.seed_song_archive", return_value=0), \
             mock.patch("musicautomate.core.zotify_config.unseed_song_archive", return_value=0), \
             mock.patch("musicautomate.core.zotify_config.purge_song_archive_entries",
                        side_effect=lambda **kw: self.purges.append(kw) or 0), \
             mock.patch("musicautomate.core.downloader.ArtistActivityTracker") as tracker, \
             mock.patch.object(dl_mod.time, "sleep"):
            tracker.return_value.record = lambda *a, **kw: None
            return self.d.run(cancel_check=cancel_check, progress_cb=progress_cb)

    def _files(self):
        return sorted(f for f in os.listdir(self.music_dir) if f.endswith(".mp3"))


class RedownloadRepairsCorruptFileTests(_Harness):
    """Runde 1: Alpha beschaedigt, Beta ok. Runde 2: Alpha kommt intakt."""

    def setUp(self):
        super().setUp()
        self.zotify_rounds = [
            [("ArtistA - Alpha.mp3", b"bad"), ("ArtistB - Beta.mp3", b"good")],
            [("ArtistA - Alpha.mp3", b"good-now")],
        ]
        self.verdicts = {("ArtistA - Alpha.mp3", 1): IntegrityResult(ok=False, reason="Frame-Kette bricht bei 11.6% ab")}

    def test_corrupt_file_is_redownloaded_and_counted(self):
        stats = self._run()
        self.assertEqual(self.zotify_calls, 2)
        self.assertEqual(self.waits, 1, "Rate-Limit-Pause muss vor dem Re-Download eingehalten werden")
        self.assertEqual(stats["downloaded"], 2)
        self.assertEqual(stats["matched"], 2)
        self.assertEqual(stats["redownloaded"], 1)
        self.assertEqual(stats["corrupt"], 0)
        self.assertEqual(sorted(self.removed_ids), sorted([ID1, ID2]))
        self.assertEqual(stats["removed"], 2)
        with open(os.path.join(self.music_dir, "ArtistA - Alpha.mp3"), "rb") as f:
            self.assertEqual(f.read(), b"good-now")

    def test_archive_is_purged_by_id_for_matched_file(self):
        self._run()
        self.assertEqual(len(self.purges), 1)
        self.assertEqual(self.purges[0]["ids"], [ID1])
        # Mit Track-ID KEIN Dateinamen-Purge (wuerde fremde/historische
        # Archivzeilen mit gleichem Namen treffen).
        self.assertEqual(self.purges[0]["filenames"], [])

    def test_expected_duration_comes_from_matched_track(self):
        self._run()
        # Die letzte Pruefung war der Re-Download von Alpha -> duration_ms von id1.
        self.assertEqual(self.last_expected, ("ArtistA - Alpha.mp3", 200_000))

    def test_good_file_is_checked_only_once(self):
        self._run()
        self.assertEqual(self.check_calls["ArtistB - Beta.mp3"], 1)
        self.assertEqual(self.check_calls["ArtistA - Alpha.mp3"], 2)

    def test_log_mentions_corruption_and_repair(self):
        self._run()
        joined = "\n".join(self.logged)
        self.assertIn("[Beschädigt] ArtistA - Alpha.mp3", joined)
        self.assertIn("Beschädigte Datei gelöscht: ArtistA - Alpha.mp3", joined)
        self.assertIn("repariert", joined)

    def test_retry_round_keeps_progress_bar_at_total(self):
        seen = []
        self._run(progress_cb=lambda c, t: seen.append((c, t)))
        retry_cb = self.zotify_progress_cbs[1]
        self.assertIsNotNone(retry_cb)
        retry_cb(1, 2)
        self.assertEqual(seen[-1], (2, 2), "Bar darf im Retry nicht zuruecklaufen")


class PersistentlyCorruptTests(_Harness):
    """Alpha bleibt in jeder Runde kaputt -> nach MAX_REDOWNLOAD_ROUNDS
    Re-Downloads geloescht, NICHT aus der Playlist entfernt."""

    def setUp(self):
        super().setUp()
        self.zotify_rounds = [
            [("ArtistA - Alpha.mp3", b"bad"), ("ArtistB - Beta.mp3", b"good")],
        ] + [[("ArtistA - Alpha.mp3", b"bad")]] * MAX_REDOWNLOAD_ROUNDS
        self.verdicts = {("ArtistA - Alpha.mp3", n): IntegrityResult(ok=False, reason="kaputt")
                         for n in range(1, MAX_REDOWNLOAD_ROUNDS + 2)}

    def test_gives_up_after_max_rounds(self):
        stats = self._run()
        self.assertEqual(self.zotify_calls, 1 + MAX_REDOWNLOAD_ROUNDS)
        self.assertEqual(self.waits, MAX_REDOWNLOAD_ROUNDS)
        self.assertEqual(stats["downloaded"], 1)
        self.assertEqual(stats["matched"], 1)
        self.assertEqual(stats["corrupt"], 1)
        self.assertEqual(stats["redownloaded"], 0)
        self.assertEqual(self.removed_ids, [ID2])
        self.assertEqual(self._files(), ["ArtistB - Beta.mp3"])
        self.assertIn("blieben beschädigt", "\n".join(self.logged))

    def test_every_round_purges_archive(self):
        self._run()
        self.assertEqual(len(self.purges), 1 + MAX_REDOWNLOAD_ROUNDS)


class RetryYieldsNothingTests(_Harness):
    """Re-Download liefert keine Datei (zotify 429/Crash) -> keine
    Endlosschleife, Track bleibt in der Playlist, Datei ist weg."""

    def setUp(self):
        super().setUp()
        self.zotify_rounds = [[("ArtistA - Alpha.mp3", b"bad")]]
        self.verdicts = {("ArtistA - Alpha.mp3", 1): IntegrityResult(ok=False, reason="kaputt")}

    def test_no_file_from_retry_ends_loop(self):
        stats = self._run()
        self.assertEqual(self.zotify_calls, 2)
        self.assertEqual(stats["downloaded"], 0)
        self.assertEqual(stats["corrupt"], 1)
        self.assertEqual(self.removed_ids, [])
        self.assertEqual(self._files(), [])
        self.assertIn("Keine neuen Dateien heruntergeladen.", self.logged)


class UnmatchedCorruptFileTests(_Harness):
    """Datei ohne Playlist-Match (kein Tag, Fuzzy < 75): Laufzeit-Referenz
    fehlt, Archiv-Purge laeuft ueber den Dateinamen, Bilanz bleibt konsistent."""

    def setUp(self):
        super().setUp()
        self.zotify_rounds = [
            [("Totally Unrelated - Zeta - Extended Mix.mp3", b"bad")],
            [("Totally Unrelated - Zeta - Extended Mix.mp3", b"good")],
        ]
        self.verdicts = {("Totally Unrelated - Zeta (Extended Mix).mp3", 1):
                         IntegrityResult(ok=False, reason="kaputt")}

    def test_filename_purge_and_repair_bookkeeping(self):
        stats = self._run()
        self.assertEqual(self.zotify_calls, 2)
        self.assertEqual(stats, {"downloaded": 1, "matched": 0, "removed": 0, "library_dups": 0,
                                 "corrupt": 0, "redownloaded": 1})
        self.assertEqual(self.purges[0]["ids"], [])
        self.assertIn("Totally Unrelated - Zeta - Extended Mix.mp3", self.purges[0]["filenames"])
        self.assertIn("Totally Unrelated - Zeta (Extended Mix).mp3", self.purges[0]["filenames"])
        self.assertIsNone(self.expected_seen[("Totally Unrelated - Zeta (Extended Mix).mp3", 1)])
        self.assertEqual(self.removed_ids, [])


class TagIdReferenceTests(_Harness):
    """Spotify-ID aus TXXX:TRACKID schlaegt den Fuzzy-Match: Laufzeit-Referenz
    und Playlist-Zuordnung kommen vom exakten Track."""

    def setUp(self):
        super().setUp()
        # Dateiname passt fuzzy auf NICHTS in der Playlist, Tag sagt: id2.
        self.zotify_rounds = [[("Someone - Else.mp3", lambda p: _write_tagged_mp3(p, ID2))]]

    def test_tag_id_provides_duration_and_match(self):
        stats = self._run()
        self.assertEqual(self.expected_seen[("Someone - Else.mp3", 1)], 180_000)
        self.assertEqual(stats["matched"], 1)
        self.assertEqual(self.removed_ids, [ID2])
        self.assertIn("[Match ID] Someone - Else.mp3 -> ArtistB - Beta", "\n".join(self.logged))

    def test_tag_id_outside_playlist_means_no_reference(self):
        # Playlist waehrend des Runs geaendert: ID unbekannt -> KEINE
        # (moeglicherweise falsche) Fuzzy-Laufzeit als Referenz nehmen.
        self.zotify_rounds = [[("ArtistA - Alpha.mp3", lambda p: _write_tagged_mp3(p, "zzzzzzzzzzzzzzzzzzzzzz"))]]
        stats = self._run()
        self.assertIsNone(self.expected_seen[("ArtistA - Alpha.mp3", 1)])
        # Fuzzy-Match fuer die Playlist-Zuordnung bleibt erlaubt.
        self.assertEqual(stats["matched"], 1)
        self.assertEqual(self.removed_ids, [ID1])


class DeleteFailureTests(_Harness):
    """os.remove scheitert (Datei gesperrt): kein Re-Download, keine
    'geloescht'-Behauptung, Datei wird nicht als 'extern' gemeldet, Warnung."""

    def setUp(self):
        super().setUp()
        self.zotify_rounds = [
            [("ArtistA - Alpha.mp3", b"bad"), ("ArtistB - Beta.mp3", b"good")],
            [("ArtistA - Alpha.mp3", b"good")],
        ]
        self.verdicts = {("ArtistA - Alpha.mp3", 1): IntegrityResult(ok=False, reason="kaputt")}

    def test_locked_file_is_reported_not_retried(self):
        real_remove = os.remove
        attempts = []

        def locked_remove(path):
            if path.endswith("ArtistA - Alpha.mp3"):
                attempts.append(path)
                raise PermissionError(13, "locked by sync client")
            real_remove(path)

        with mock.patch.object(dl_mod.os, "remove", side_effect=locked_remove):
            stats = self._run()
        self.assertEqual(len(attempts), dl_mod.DELETE_RETRIES, "Loeschen wird wiederholt")
        self.assertEqual(self.zotify_calls, 1, "ohne Loeschung kein Re-Download")
        self.assertEqual(self.waits, 0)
        self.assertEqual(stats["downloaded"], 1)
        self.assertEqual(stats["corrupt"], 1)
        self.assertEqual(stats["redownloaded"], 0)
        self.assertEqual(self.removed_ids, [ID2])
        self.assertEqual(self._files(), ["ArtistA - Alpha.mp3", "ArtistB - Beta.mp3"])
        joined = "\n".join(self.logged)
        self.assertIn("manuell löschen", joined)
        self.assertNotIn("wurden gelöscht", joined)
        self.assertNotIn("extern in den Musik-Ordner gelegt", joined)
        # Archiv wird trotzdem freigegeben, damit nach manuellem Loeschen der
        # naechste Run den Track neu laedt.
        self.assertEqual(self.purges[0]["ids"], [ID1])

    def test_transient_lock_is_survived(self):
        real_remove = os.remove
        state = {"n": 0}

        def flaky_remove(path):
            if path.endswith("ArtistA - Alpha.mp3") and state["n"] < 2:
                state["n"] += 1
                raise PermissionError(13, "busy")
            real_remove(path)

        with mock.patch.object(dl_mod.os, "remove", side_effect=flaky_remove):
            stats = self._run()
        self.assertEqual(self.zotify_calls, 2)
        self.assertEqual(stats["redownloaded"], 1)
        self.assertEqual(stats["corrupt"], 0)


class CancelDuringPauseTests(_Harness):
    """Abbruch waehrend der Rate-Limit-Pause: kein zweiter Zotify-Lauf,
    Playlist unveraendert (bestehende Abbruch-Regel)."""

    def setUp(self):
        super().setUp()
        self.zotify_rounds = [
            [("ArtistA - Alpha.mp3", b"bad"), ("ArtistB - Beta.mp3", b"good")],
            [("ArtistA - Alpha.mp3", b"good")],
        ]
        self.verdicts = {("ArtistA - Alpha.mp3", 1): IntegrityResult(ok=False, reason="kaputt")}
        self.cancelled = False

        def wait_then_cancel(cancel_check=None):
            self.waits += 1
            self.cancelled = True
            return False

        self.d._wait_rate_limit_gap = wait_then_cancel

    def test_cancel_stops_retry_and_keeps_playlist(self):
        stats = self._run(cancel_check=lambda: self.cancelled)
        self.assertEqual(self.zotify_calls, 1)
        self.assertEqual(stats["corrupt"], 1)
        self.assertEqual(stats["matched"], 1)
        self.assertEqual(self.removed_ids, [])
        self.assertIn("Download abgebrochen — Playlist nicht verändert.", self.logged)


class CancelDuringVerifyTests(_Harness):
    """Stop waehrend der Pruefung: restliche Dateien bleiben ungeprueft
    liegen, nichts wird mehr geloescht."""

    def setUp(self):
        super().setUp()
        self.zotify_rounds = [[("ArtistA - Alpha.mp3", b"x"), ("ArtistB - Beta.mp3", b"y")]]
        self.cancelled = False
        self.verdicts = {("ArtistB - Beta.mp3", 1): IntegrityResult(ok=False, reason="kaputt")}
        orig = self._fake_check

        def check_then_cancel(path, expected_ms=None):
            self.cancelled = True  # nach der ersten Pruefung drueckt der User Stop
            return orig(path, expected_ms)

        self.d._check_integrity = check_then_cancel

    def test_remaining_files_are_kept_unchecked(self):
        stats = self._run(cancel_check=lambda: self.cancelled)
        self.assertEqual(self.check_calls.get("ArtistB - Beta.mp3", 0), 0)
        self.assertEqual(self._files(), ["ArtistA - Alpha.mp3", "ArtistB - Beta.mp3"])
        self.assertEqual(stats["downloaded"], 2)
        self.assertEqual(stats["corrupt"], 0)
        self.assertTrue(any("ungeprüft" in m for m in self.logged))


class CheckFailureIsFailOpenTests(_Harness):
    """Wirft die Pruefung selbst (Datei gesperrt), gilt die Datei als OK;
    Nicht-MP3s (zotify-.ogg-Fallback ohne ffmpeg) werden nie geprueft."""

    def setUp(self):
        super().setUp()
        self.zotify_rounds = [[("ArtistA - Alpha.mp3", b"x")]]
        # echte _check_integrity, aber check_mp3_integrity wirft
        self.d._check_integrity = Downloader._check_integrity.__get__(self.d)

    def test_exception_in_check_keeps_file(self):
        with mock.patch("musicautomate.core.mp3_integrity.check_mp3_integrity",
                        side_effect=PermissionError("locked")), \
             mock.patch.object(dl_mod, "resolve_executable_path", return_value=None):
            stats = self._run()
        self.assertEqual(stats["downloaded"], 1)
        self.assertEqual(stats["corrupt"], 0)
        self.assertEqual(self.zotify_calls, 1)
        self.assertEqual(self._files(), ["ArtistA - Alpha.mp3"])
        self.assertTrue(any("nicht möglich" in m for m in self.logged), self.logged)

    def test_ogg_fallback_is_never_checked_or_deleted(self):
        self.zotify_rounds = [[("ArtistA - Alpha.ogg", b"OggS" + b"\x00" * 100)]]
        with mock.patch("musicautomate.core.mp3_integrity.check_mp3_integrity") as chk, \
             mock.patch.object(dl_mod, "resolve_executable_path", return_value=None):
            stats = self._run()
        chk.assert_not_called()
        self.assertEqual(stats["corrupt"], 0)
        self.assertTrue(os.path.exists(os.path.join(self.music_dir, "ArtistA - Alpha.ogg")))


class SpotifyIdFromTagsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self._tmp.cleanup()

    def test_reads_trackid(self):
        p = _write_tagged_mp3(os.path.join(self._tmp.name, "a.mp3"), ID1)
        self.assertEqual(Downloader._spotify_id_from_tags(p), ID1)

    def test_no_tag_is_none(self):
        p = _touch(os.path.join(self._tmp.name, "b.mp3"), b"\x00" * 10)
        self.assertIsNone(Downloader._spotify_id_from_tags(p))
        self.assertIsNone(Downloader._spotify_id_from_tags(os.path.join(self._tmp.name, "missing.mp3")))


class RateLimitGapTests(unittest.TestCase):
    """_wait_rate_limit_gap misst ab der letzten DOWNLOADED-Zeile."""

    def setUp(self):
        d = object.__new__(Downloader)
        self.logged = []
        d._log = lambda msg, track="": self.logged.append(msg)
        d._rate_limit_gap_seconds = lambda: 80.0
        self.d = d

    def test_elapsed_time_since_last_download_counts(self):
        with mock.patch.object(dl_mod.time, "monotonic", side_effect=[1000.0, 1000.0, 1000.0, 1100.0]), \
             mock.patch.object(dl_mod.time, "sleep") as sleep:
            self.d._last_download_ts = 1000.0 - 79.0  # 79s her -> 1s Rest
            self.assertTrue(self.d._wait_rate_limit_gap())
        self.assertTrue(sleep.called)
        self.assertTrue(any("Rate-Limit-Pause" in m for m in self.logged))

    def test_no_wait_when_gap_already_elapsed(self):
        with mock.patch.object(dl_mod.time, "monotonic", return_value=5000.0), \
             mock.patch.object(dl_mod.time, "sleep") as sleep:
            self.d._last_download_ts = 5000.0 - 500.0
            self.assertTrue(self.d._wait_rate_limit_gap())
        sleep.assert_not_called()

    def test_full_gap_without_known_last_download(self):
        with mock.patch.object(dl_mod.time, "monotonic", side_effect=[0.0, 0.0, 0.5, 80.0, 80.0]), \
             mock.patch.object(dl_mod.time, "sleep"):
            self.d._last_download_ts = None
            self.assertTrue(self.d._wait_rate_limit_gap())

    def test_cancel_during_wait(self):
        with mock.patch.object(dl_mod.time, "monotonic", return_value=0.0), \
             mock.patch.object(dl_mod.time, "sleep"):
            self.d._last_download_ts = None
            self.assertFalse(self.d._wait_rate_limit_gap(cancel_check=lambda: True))
        self.assertIn("Download abgebrochen.", self.logged)

    def test_gap_uses_bulk_wait_plus_jitter(self):
        d = object.__new__(Downloader)
        with mock.patch.object(dl_mod, "Config") as cfg:
            cfg.return_value.get.return_value = 70
            gap = d._rate_limit_gap_seconds()
        self.assertGreaterEqual(gap, 75.0)
        self.assertLessEqual(gap, 95.0)

    def test_gap_zero_when_pause_disabled(self):
        d = object.__new__(Downloader)
        with mock.patch.object(dl_mod, "Config") as cfg:
            cfg.return_value.get.return_value = 0
            self.assertEqual(d._rate_limit_gap_seconds(), 0.0)


class RunZotifyRecordsLastDownloadTests(unittest.TestCase):
    """_run_zotify setzt _last_download_ts bei jeder DOWNLOADED-Zeile."""

    def test_timestamp_set_on_downloaded_line(self):
        d = object.__new__(Downloader)
        d._log = lambda msg, track="": None
        d._music_dir = "."
        d._playlist_url = "https://open.spotify.com/playlist/abc123DEF456"
        d._proc = None
        d._last_download_ts = None
        d.ensure_logged_in = lambda cancel_check=None: True
        d.kill = lambda: None

        class FakeProc:
            stdout = iter(['###   DOWNLOADED: "ArtistA - Alpha.mp3"   ###\n'])
            returncode = 0
            pid = 4711

            @staticmethod
            def wait(timeout=None):
                return 0

        names = set()
        with mock.patch("musicautomate.core.zotify_config.write_zotify_config"), \
             mock.patch("musicautomate.core.zotify_config.sanitize_song_archives"), \
             mock.patch("musicautomate.core.zotify_config.patch_zotify_type_dispatch"), \
             mock.patch("musicautomate.core.zotify_config.patch_zotify_bulk_wait_jitter"), \
             mock.patch.object(dl_mod, "resolve_executable_path", return_value=None), \
             mock.patch.object(dl_mod.subprocess, "Popen", return_value=FakeProc()), \
             mock.patch.object(dl_mod.time, "monotonic", return_value=4242.0), \
             mock.patch.object(dl_mod.time, "sleep"):
            d._run_zotify(total=1, playlist_tracks=[], downloaded_names=names)
        self.assertEqual(names, {"ArtistA - Alpha.mp3"})
        self.assertEqual(d._last_download_ts, 4242.0)


if __name__ == "__main__":
    unittest.main()
