"""Sofortpfad des Downloaders (core/downloader.py, 2026-09-09):

Jeder von zotify per '###   DOWNLOADED: "..."'-Zeile gemeldete Track wird
DIREKT verarbeitet (Rename, Tag-Fix, Integritaetspruefung, Playlist-Match)
und bei Erfolg SOFORT aus der Spotify-Playlist entfernt — nicht erst am Ende
des Laufs. Die GUI wird pro entferntem Track per track_removed_cb informiert.

Der bisherige Post-Run-Batch bleibt Fallback (Callback-Fehler, Fake-Zotify
ohne Callback) und traegt weiterhin den Autofix beschaedigter Downloads;
seine Tests liegen in test_downloader_integrity_retry / _new_files.

Lauf: py -m pytest tests/test_downloader_immediate_remove.py -q
"""

import os
import tempfile
import unittest
from unittest import mock

from musicautomate.core import downloader as dl_mod
from musicautomate.core.downloader import Downloader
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


class _Harness(unittest.TestCase):
    """Downloader ohne __init__; Fake-Zotify ruft on_downloaded pro Datei
    SOFORT auf (wie der echte stdout-Reader) und protokolliert, was zum
    Zeitpunkt jedes Callbacks bereits aus der Playlist entfernt war."""

    zotify_rounds: list = []
    verdicts: dict = {}

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.music_dir = self._tmp.name
        self.logged = []
        self.remove_calls = []       # jede _remove_from_playlist-Liste, in Reihenfolge
        self.removed_cb = []         # track_removed_cb-Aufrufe, in Reihenfolge
        self.removed_at_download = []  # (Dateiname, Kopie removed_cb) je DOWNLOADED
        self.zotify_calls = 0
        self.check_calls = {}
        self.purges = []
        self.fail_remove_once = set()  # IDs, deren erster Sofort-Remove wirft
        self.fail_remove_always = set()  # IDs, deren Remove IMMER wirft (403 o.ae.)
        self.zotify_totals = []       # total-Argument jedes _run_zotify-Aufrufs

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
        d._remove_from_playlist = self._fake_remove
        d._run_zotify = self._fake_run_zotify
        d._check_integrity = self._fake_check
        d._wait_rate_limit_gap = lambda cancel_check=None: True
        self.d = d

    def tearDown(self):
        self._tmp.cleanup()

    def _fake_remove(self, sp, pid, ids):
        for tid in list(ids):
            if tid in self.fail_remove_always:
                raise RuntimeError("spotify 403")
            if tid in self.fail_remove_once:
                self.fail_remove_once.discard(tid)
                raise RuntimeError("spotify 502")
        self.remove_calls.append(list(ids))

    def _fake_run_zotify(self, cancel_check=None, progress_cb=None, total=0,
                         playlist_tracks=None, downloaded_names=None, on_downloaded=None):
        self.zotify_totals.append(total)
        rounds = self.zotify_rounds
        files = rounds[self.zotify_calls] if self.zotify_calls < len(rounds) else []
        self.zotify_calls += 1
        for fname, payload in files:
            if cancel_check and cancel_check():
                return
            if callable(payload):
                payload(os.path.join(self.music_dir, fname))
            else:
                _touch(os.path.join(self.music_dir, fname), payload)
            self.removed_at_download.append((fname, list(self.removed_cb)))
            # Wie der echte Reader: Callback sofort, sonst ins Sammel-Set.
            self.d._dispatch_downloaded(fname, downloaded_names, on_downloaded)

    def _fake_check(self, path, expected_ms=None):
        base = os.path.basename(path)
        n = self.check_calls.get(base, 0) + 1
        self.check_calls[base] = n
        return self.verdicts.get((base, n), IntegrityResult(ok=True))

    def _run(self, cancel_check=None, config_get=None):
        cfg = mock.MagicMock()
        cfg.return_value.get.side_effect = config_get or (lambda key, default=None: default)
        with mock.patch("musicautomate.core.zotify_config.seed_song_archive", return_value=0), \
             mock.patch("musicautomate.core.zotify_config.unseed_song_archive", return_value=0), \
             mock.patch("musicautomate.core.zotify_config.purge_song_archive_entries",
                        side_effect=lambda **kw: self.purges.append(kw) or 0), \
             mock.patch("musicautomate.core.downloader.ArtistActivityTracker") as tracker, \
             mock.patch.object(dl_mod, "Config", cfg), \
             mock.patch.object(dl_mod.time, "sleep"):
            tracker.return_value.record = lambda *a, **kw: None
            return self.d.run(cancel_check=cancel_check,
                              track_removed_cb=lambda tid: self.removed_cb.append(tid))

    def _files(self):
        return sorted(f for f in os.listdir(self.music_dir) if f.endswith(".mp3"))


class ImmediateRemoveTests(_Harness):
    """Zwei intakte Downloads: jeder wird einzeln und SOFORT entfernt."""

    def setUp(self):
        super().setUp()
        self.zotify_rounds = [[("ArtistA - Alpha.mp3", b"good"), ("ArtistB - Beta.mp3", b"good")]]

    def test_each_track_removed_right_after_its_download(self):
        stats = self._run()
        # Ein API-Call pro Track, in Download-Reihenfolge — kein End-Batch.
        self.assertEqual(self.remove_calls, [[ID1], [ID2]])
        self.assertEqual(self.removed_cb, [ID1, ID2])
        # Beim Download von Beta war Alpha BEREITS entfernt (nicht erst am Ende).
        self.assertEqual(self.removed_at_download[1], ("ArtistB - Beta.mp3", [ID1]))
        self.assertEqual(stats["downloaded"], 2)
        self.assertEqual(stats["matched"], 2)
        self.assertEqual(stats["removed"], 2)

    def test_per_track_log_line_with_track_label(self):
        self._run()
        joined = "\n".join(self.logged)
        self.assertIn("[Playlist] ArtistA - Alpha entfernt", joined)
        self.assertIn("[Playlist] ArtistB - Beta entfernt", joined)
        # Keine Summen-Zeile des End-Batches, wenn alles sofort lief.
        self.assertNotIn("Track(s) aus Playlist entfernt.", joined)

    def test_batch_path_still_works_without_callback(self):
        # Fake-Zotify ohne on_downloaded (alte Tests / Callback fehlt):
        # alles landet im Post-Run-Batch und wird gesammelt entfernt.
        def legacy(cancel_check=None, progress_cb=None, total=0, playlist_tracks=None,
                   downloaded_names=None, on_downloaded=None):
            for fname in ("ArtistA - Alpha.mp3", "ArtistB - Beta.mp3"):
                _touch(os.path.join(self.music_dir, fname), b"good")
                downloaded_names.add(fname)
        self.d._run_zotify = legacy
        stats = self._run()
        self.assertEqual(self.remove_calls, [[ID1, ID2]])
        self.assertEqual(self.removed_cb, [ID1, ID2])
        self.assertEqual(stats["removed"], 2)
        self.assertIn("2 Track(s) aus Playlist entfernt.", self.logged)


class TmpFilesUntouchedDuringRunTests(_Harness):
    """Waehrend zotify laeuft, darf der Sofortpfad KEINE .tmp-Dateien
    loeschen — das koennte der gerade ladende naechste Track sein (ohne
    Bulk-Wait-Pause startet zotify sofort). Aufgeraeumt wird erst danach."""

    def setUp(self):
        super().setUp()
        self.tmp_seen_after_callback = None

        def run_zotify(cancel_check=None, progress_cb=None, total=0, playlist_tracks=None,
                       downloaded_names=None, on_downloaded=None):
            self.zotify_calls += 1
            _touch(os.path.join(self.music_dir, "ArtistA - Alpha.mp3"), b"good")
            next_tmp = _touch(os.path.join(self.music_dir, "ArtistB - Beta.mp3.tmp"), b"partial")
            self.d._dispatch_downloaded("ArtistA - Alpha.mp3", downloaded_names, on_downloaded)
            self.tmp_seen_after_callback = os.path.exists(next_tmp)

        self.d._run_zotify = run_zotify

    def test_tmp_survives_immediate_processing_and_is_cleaned_after_run(self):
        self._run()
        self.assertTrue(self.tmp_seen_after_callback, ".tmp des naechsten Tracks wurde mitten im Lauf geloescht")
        self.assertFalse(os.path.exists(os.path.join(self.music_dir, "ArtistB - Beta.mp3.tmp")))
        self.assertEqual(self.remove_calls, [[ID1]])


class ImmediateRemoveFailureTests(_Harness):
    """Scheitert der Sofort-Remove (Netz/Token), kippt der Lauf nicht: die
    ID wandert in den End-Batch und wird dort nachgeholt."""

    def setUp(self):
        super().setUp()
        self.zotify_rounds = [[("ArtistA - Alpha.mp3", b"good"), ("ArtistB - Beta.mp3", b"good")]]
        self.fail_remove_once = {ID1}

    def test_failed_immediate_remove_is_retried_in_end_batch(self):
        stats = self._run()
        self.assertEqual(self.remove_calls, [[ID2], [ID1]])
        self.assertEqual(self.removed_cb, [ID2, ID1])
        self.assertEqual(stats["removed"], 2)
        self.assertEqual(stats["matched"], 2)
        joined = "\n".join(self.logged)
        self.assertIn("Playlist-Entfernung für ArtistA - Alpha fehlgeschlagen", joined)
        self.assertIn("1 Track(s) aus Playlist entfernt.", joined)


class CallbackExceptionFallsBackToBatchTests(_Harness):
    """Wirft die Sofort-Verarbeitung selbst, faellt die Datei in den
    Post-Run-Batch — der Zotify-Lauf darf davon nichts merken."""

    def setUp(self):
        super().setUp()
        self.zotify_rounds = [[("ArtistA - Alpha.mp3", b"good"), ("ArtistB - Beta.mp3", b"good")]]
        real_verify = self.d._verify_and_match
        state = {"n": 0}

        def flaky_verify(reported, st):
            state["n"] += 1
            if state["n"] == 1:
                raise RuntimeError("mutagen exploded")
            return real_verify(reported, st)

        self.d._verify_and_match = flaky_verify

    def test_file_is_processed_in_batch_after_callback_error(self):
        stats = self._run()
        # Beta sofort, Alpha (Callback-Fehler) im End-Batch.
        self.assertEqual(self.remove_calls, [[ID2], [ID1]])
        self.assertEqual(stats["downloaded"], 2)
        self.assertEqual(stats["removed"], 2)
        joined = "\n".join(self.logged)
        self.assertIn("Sofort-Verarbeitung von 'ArtistA - Alpha.mp3' fehlgeschlagen", joined)


class CancelAfterFirstTrackTests(_Harness):
    """Stop nach dem ersten Track: Alpha ist (gewollt) schon entfernt, Beta
    wird nach dem Stop weder geprueft noch entfernt — keine weitere
    Spotify-Mutation nach einem User-Abbruch."""

    def setUp(self):
        super().setUp()
        self.cancelled = False
        self.zotify_rounds = [[("ArtistA - Alpha.mp3", b"good"), ("ArtistB - Beta.mp3", b"good")]]

        def run_zotify(cancel_check=None, progress_cb=None, total=0, playlist_tracks=None,
                       downloaded_names=None, on_downloaded=None):
            self.zotify_calls += 1
            _touch(os.path.join(self.music_dir, "ArtistA - Alpha.mp3"), b"good")
            self.d._dispatch_downloaded("ArtistA - Alpha.mp3", downloaded_names, on_downloaded)
            self.cancelled = True  # User drueckt Stop
            _touch(os.path.join(self.music_dir, "ArtistB - Beta.mp3"), b"good")
            self.d._dispatch_downloaded("ArtistB - Beta.mp3", downloaded_names, on_downloaded)

        self.d._run_zotify = run_zotify

    def test_tracks_after_stop_stay_in_playlist(self):
        stats = self._run(cancel_check=lambda: self.cancelled)
        self.assertEqual(self.remove_calls, [[ID1]])
        self.assertEqual(self.removed_cb, [ID1])
        self.assertEqual(stats["removed"], 1)
        # Beta blieb ungeprueft liegen (Abbruch-Regel), Datei ist da.
        self.assertEqual(self.check_calls.get("ArtistB - Beta.mp3", 0), 0)
        self.assertEqual(self._files(), ["ArtistA - Alpha.mp3", "ArtistB - Beta.mp3"])
        self.assertEqual(stats["downloaded"], 2)


class CancelBeforeRemoveTests(_Harness):
    """Stop kommt zwischen Pruefung und Remove eines verifizierten Tracks:
    kein Sofort-Remove, End-Batch meldet den Abbruch."""

    def setUp(self):
        super().setUp()
        self.cancelled = False
        self.zotify_rounds = [[("ArtistA - Alpha.mp3", b"good")]]
        orig = self._fake_check

        def check_then_cancel(path, expected_ms=None):
            result = orig(path, expected_ms)
            self.cancelled = True
            return result

        self.d._check_integrity = check_then_cancel

    def test_no_remove_after_stop(self):
        stats = self._run(cancel_check=lambda: self.cancelled)
        self.assertEqual(self.remove_calls, [])
        self.assertEqual(self.removed_cb, [])
        self.assertEqual(stats["removed"], 0)
        self.assertEqual(stats["matched"], 1)
        self.assertIn("Download abgebrochen — Playlist nicht verändert.", self.logged)


class CancelMessageMentionsAlreadyRemovedTests(_Harness):
    """Nach einem Stop mit bereits entfernten Tracks darf das Log nicht
    'Playlist nicht verändert' behaupten."""

    def setUp(self):
        super().setUp()
        self.cancelled = False

        def run_zotify(cancel_check=None, progress_cb=None, total=0, playlist_tracks=None,
                       downloaded_names=None, on_downloaded=None):
            self.zotify_calls += 1
            _touch(os.path.join(self.music_dir, "ArtistA - Alpha.mp3"), b"good")
            self.d._dispatch_downloaded("ArtistA - Alpha.mp3", downloaded_names, on_downloaded)
            # Beta faellt (Callback-Fehler simuliert) in den Batch, Stop danach.
            _touch(os.path.join(self.music_dir, "ArtistB - Beta.mp3"), b"good")
            downloaded_names.add("ArtistB - Beta.mp3")

        self.d._run_zotify = run_zotify
        orig = self._fake_check

        def check_then_cancel(path, expected_ms=None):
            result = orig(path, expected_ms)
            if path.endswith("Beta.mp3"):
                self.cancelled = True
            return result

        self.d._check_integrity = check_then_cancel

    def test_log_reports_already_removed_count(self):
        stats = self._run(cancel_check=lambda: self.cancelled)
        self.assertEqual(self.remove_calls, [[ID1]])
        self.assertEqual(stats["removed"], 1)
        joined = "\n".join(self.logged)
        self.assertNotIn("Playlist nicht verändert", joined)
        self.assertIn("1 vor dem Stop geladene Track(s) sind bereits aus der Playlist entfernt", joined)


class CorruptOnImmediatePathTests(_Harness):
    """Runde 1: Alpha beschaedigt (NICHT entfernt), Beta ok (sofort entfernt).
    Autofix: Alpha wird geloescht, Archiv per ID freigegeben, neu geladen —
    und dann ebenfalls sofort per Callback entfernt."""

    def setUp(self):
        super().setUp()
        self.zotify_rounds = [
            [("ArtistA - Alpha.mp3", b"bad"), ("ArtistB - Beta.mp3", b"good")],
            [("ArtistA - Alpha.mp3", b"good-now")],
        ]
        self.verdicts = {("ArtistA - Alpha.mp3", 1): IntegrityResult(ok=False, reason="Frame-Kette bricht ab")}

    def test_corrupt_track_removed_only_after_successful_redownload(self):
        stats = self._run()
        self.assertEqual(self.zotify_calls, 2)
        # Beta sofort in Runde 1, Alpha erst nach dem intakten Re-Download.
        self.assertEqual(self.remove_calls, [[ID2], [ID1]])
        self.assertEqual(self.removed_cb, [ID2, ID1])
        # Beim Re-Download von Alpha war Beta bereits entfernt, Alpha nicht.
        self.assertEqual(self.removed_at_download[-1], ("ArtistA - Alpha.mp3", [ID2]))
        self.assertEqual(stats["redownloaded"], 1)
        self.assertEqual(stats["corrupt"], 0)
        self.assertEqual(stats["removed"], 2)
        self.assertEqual(stats["matched"], 2)
        self.assertEqual(len(self.purges), 1)
        self.assertEqual(self.purges[0]["ids"], [ID1])
        with open(os.path.join(self.music_dir, "ArtistA - Alpha.mp3"), "rb") as f:
            self.assertEqual(f.read(), b"good-now")

    def test_persistently_corrupt_track_is_never_removed(self):
        self.zotify_rounds = [
            [("ArtistA - Alpha.mp3", b"bad"), ("ArtistB - Beta.mp3", b"good")],
        ] + [[("ArtistA - Alpha.mp3", b"bad")]] * dl_mod.MAX_REDOWNLOAD_ROUNDS
        self.verdicts = {("ArtistA - Alpha.mp3", n): IntegrityResult(ok=False, reason="kaputt")
                         for n in range(1, dl_mod.MAX_REDOWNLOAD_ROUNDS + 2)}
        stats = self._run()
        self.assertEqual(self.remove_calls, [[ID2]])
        self.assertEqual(self.removed_cb, [ID2])
        self.assertEqual(stats["corrupt"], 1)
        self.assertEqual(stats["removed"], 1)
        self.assertEqual(self._files(), ["ArtistB - Beta.mp3"])


class LibraryDuplicateRemoveTests(_Harness):
    """Library-Duplikate fliegen SOFORT (vor zotify) aus der Playlist
    (Einstellung library_dedup_remove_from_playlist, Default an), die GUI wird per Callback
    informiert und das Log nennt die Library-Datei. Scheitert der API-Call,
    uebernimmt der End-Batch. Ein Duplikat, das trotz Seeding geladen wird,
    wird nicht doppelt entfernt/gezaehlt."""

    def _dups(self, *ids):
        by_id = {tr["id"]: tr for tr in PLAYLIST}
        self.d._check_library_duplicates = lambda tracks, dedup_cb=None, cancel_check=None: {
            tid: {"artist": by_id[tid]["artist"], "title": by_id[tid]["title"],
                  "path": f"/lib/{tid}.mp3", "filename": f"{tid}.mp3", "score": 100}
            for tid in ids
        }

    def test_duplicates_removed_before_zotify_and_reported_to_gui(self):
        # Beta liegt in der Library (Teilmenge -> zotify laeuft fuer Alpha).
        self._dups(ID2)
        self.zotify_rounds = [[("ArtistA - Alpha.mp3", b"good")]]
        stats = self._run()
        self.assertEqual(self.remove_calls, [[ID2], [ID1]])
        self.assertEqual(self.removed_cb, [ID2, ID1])
        # Beim Download von Alpha war Beta schon raus.
        self.assertEqual(self.removed_at_download[0], ("ArtistA - Alpha.mp3", [ID2]))
        self.assertEqual(stats["removed"], 2)
        self.assertEqual(stats["library_dups"], 1)
        self.assertIn("1 Library-Duplikat(e) werden aus der Playlist entfernt.", self.logged)
        self.assertIn(f"  [Playlist] ArtistB - Beta entfernt — bereits in Library: {ID2}.mp3", self.logged)
        self.assertNotIn("Track(s) aus Playlist entfernt.", "\n".join(self.logged))

    def test_failed_immediate_duplicate_remove_is_retried_at_end(self):
        self._dups(ID2)
        self.fail_remove_once = {ID2}
        self.zotify_rounds = [[("ArtistA - Alpha.mp3", b"good")]]
        stats = self._run()
        self.assertEqual(self.remove_calls, [[ID1], [ID2]])
        self.assertEqual(self.removed_cb, [ID1, ID2])
        self.assertEqual(stats["removed"], 2)
        self.assertIn("1 Track(s) aus Playlist entfernt.", self.logged)

    def test_zotify_total_excludes_removed_duplicates(self):
        """zotify liest die Playlist neu und sieht die entfernten Duplikate
        nicht mehr — sein total muss der Rest sein, sonst feuert der
        Early-Kill nie (~70s BULK_WAIT_TIME nach dem letzten Track)."""
        self._dups(ID2)
        self.zotify_rounds = [[("ArtistA - Alpha.mp3", b"good")]]
        progress = []
        cfg = mock.MagicMock()
        cfg.return_value.get.side_effect = lambda key, default=None: default
        with mock.patch("musicautomate.core.zotify_config.seed_song_archive", return_value=0) as seed, \
             mock.patch("musicautomate.core.zotify_config.unseed_song_archive", return_value=0), \
             mock.patch("musicautomate.core.zotify_config.purge_song_archive_entries", return_value=0), \
             mock.patch("musicautomate.core.downloader.ArtistActivityTracker") as tracker, \
             mock.patch.object(dl_mod, "Config", cfg), \
             mock.patch.object(dl_mod.time, "sleep"):
            tracker.return_value.record = lambda *a, **kw: None
            self.d.run(progress_cb=lambda c, t: progress.append((c, t)),
                       track_removed_cb=lambda tid: self.removed_cb.append(tid))
        self.assertEqual(self.zotify_totals, [1])          # 2 Tracks - 1 entferntes Duplikat
        seed.assert_not_called()                           # entfernte Duplikate nicht seeden
        self.assertIn((1, 2), progress)                    # GUI: Duplikat zaehlt als erledigt, Basis = ganze Playlist

    def test_all_tracks_duplicates_skips_zotify_even_with_repeated_id(self):
        self.d._get_playlist_tracks = lambda sp, pid: [PLAYLIST[0], PLAYLIST[0], PLAYLIST[1]]
        self._dups(ID1, ID2)
        self.zotify_rounds = [[("ArtistA - Alpha.mp3", b"good")]]
        stats = self._run()
        self.assertEqual(self.zotify_totals, [])
        self.assertEqual(self.remove_calls, [[ID1], [ID2]])
        self.assertIn("Alle 3 Tracks bereits in der Library — Zotify-Download übersprungen.", self.logged)
        self.assertEqual(stats["removed"], 2)

    def test_stop_during_duplicate_loop_stops_mutations(self):
        self._dups(ID1, ID2)
        self.zotify_rounds = [[]]
        stopped = []

        def cancel():
            return bool(self.remove_calls)   # Stop nach dem ersten Remove
        stats = self._run(cancel_check=cancel)
        self.assertEqual(len(self.remove_calls), 1)
        self.assertEqual(stats["removed"], 1)
        self.assertIn("Download abgebrochen — 1 Library-Duplikat(e) sind bereits aus der Playlist entfernt, weitere Playlist-Änderungen unterbleiben.", self.logged)

    def test_persistent_remove_error_does_not_crash_run(self):
        self._dups(ID2)
        self.fail_remove_always = {ID2}
        self.zotify_rounds = [[("ArtistA - Alpha.mp3", b"good")]]
        stats = self._run()
        self.assertEqual(self.remove_calls, [[ID1]])
        self.assertEqual(stats["removed"], 1)
        self.assertEqual(stats["downloaded"], 1)
        self.assertTrue(any("Playlist-Entfernung am Ende fehlgeschlagen" in m for m in self.logged))

    def test_no_playlist_mutation_for_duplicates_after_stop(self):
        self._dups(ID2)
        self.zotify_rounds = [[("ArtistA - Alpha.mp3", b"good")]]
        stats = self._run(cancel_check=lambda: True)
        self.assertEqual(self.remove_calls, [])
        self.assertEqual(self.removed_cb, [])
        self.assertEqual(stats["removed"], 0)

    def test_immediately_removed_duplicate_is_not_removed_twice(self):
        # Alpha ist Library-Duplikat, wird aber (Seeding wirkungslos) trotzdem
        # geladen und sofort entfernt — der End-Batch darf es nicht nochmal
        # entfernen/zaehlen.
        self._dups(ID1)
        self.zotify_rounds = [[("ArtistA - Alpha.mp3", b"good"), ("ArtistB - Beta.mp3", b"good")]]
        stats = self._run()
        self.assertEqual(self.remove_calls, [[ID1], [ID2]])
        self.assertEqual(self.removed_cb, [ID1, ID2])
        self.assertEqual(stats["removed"], 2)
        self.assertNotIn("Track(s) aus Playlist entfernt.", "\n".join(self.logged))

    def test_duplicates_stay_when_setting_disabled(self):
        """Schalter aus: Duplikat bleibt in der Playlist, wird nur per
        Archiv-Seed uebersprungen; zotify bekommt das volle total."""
        self._dups(ID2)
        self.zotify_rounds = [[("ArtistA - Alpha.mp3", b"good")]]
        stats = self._run(config_get=lambda key, default=None:
                          False if key == "library_dedup_remove_from_playlist" else default)
        self.assertEqual(self.remove_calls, [[ID1]])
        self.assertEqual(self.removed_cb, [ID1])
        self.assertEqual(stats["removed"], 1)
        self.assertEqual(self.zotify_totals, [2])
        self.assertNotIn("1 Library-Duplikat(e) werden aus der Playlist entfernt.", self.logged)


class RunZotifyCallbackTests(unittest.TestCase):
    """_run_zotify ruft on_downloaded pro DOWNLOADED-Zeile SOFORT — noch
    waehrend zotify weiterlaeuft — und loggt die Zotify-Zeile vorher."""

    def _run_lines(self, lines, on_downloaded, total=0):
        d = object.__new__(Downloader)
        self.logged = []
        d._log = lambda msg, track="": self.logged.append(msg)
        d._music_dir = "."
        d._playlist_url = "https://open.spotify.com/playlist/abc123DEF456"
        d._proc = None
        d._last_download_ts = None
        d.ensure_logged_in = lambda cancel_check=None: True
        d.kill = lambda: None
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
             mock.patch.object(dl_mod, "resolve_executable_path", return_value=None), \
             mock.patch.object(dl_mod.subprocess, "Popen", return_value=FakeProc()), \
             mock.patch.object(dl_mod.time, "sleep"):
            d._run_zotify(total=total, playlist_tracks=[], downloaded_names=collected,
                          on_downloaded=on_downloaded)
        return collected

    def test_callback_fires_immediately_and_names_not_collected(self):
        seen = []

        def cb(name):
            # Zum Zeitpunkt des Callbacks ist die DOWNLOADED-Zeile schon im Log.
            seen.append((name, any("DOWNLOADED" in m and name in m for m in self.logged)))

        collected = self._run_lines([
            '###   DOWNLOADED: "ArtistA - Alpha.mp3"   ###\n',
            'Total Progress:  50%|#####     |\n',
            '###   SKIPPING:   "ArtistC - Gamma" (SONG IS UNAVAILABLE)   ###\n',
            '###   DOWNLOADED: "ArtistB - Beta.mp3"   ###\n',
        ], cb)
        self.assertEqual(seen, [("ArtistA - Alpha.mp3", True), ("ArtistB - Beta.mp3", True)])
        self.assertEqual(collected, set())

    def test_callback_error_falls_back_to_collected_set(self):
        def cb(name):
            if name.startswith("ArtistA"):
                raise RuntimeError("boom")

        collected = self._run_lines([
            '###   DOWNLOADED: "ArtistA - Alpha.mp3"   ###\n',
            '###   DOWNLOADED: "ArtistB - Beta.mp3"   ###\n',
        ], cb)
        self.assertEqual(collected, {"ArtistA - Alpha.mp3"})
        self.assertTrue(any("Sofort-Verarbeitung von 'ArtistA - Alpha.mp3' fehlgeschlagen" in m
                            for m in self.logged))

    def test_last_track_callback_runs_before_early_kill(self):
        seen = []

        def cb(name):
            # Beim Callback des letzten Tracks ist der Early-Kill noch NICHT
            # ausgeloest (Datei wird verarbeitet, bevor zotify beendet wird).
            seen.append((name, any("Alle Tracks durch" in m for m in self.logged)))

        collected = self._run_lines(['###   DOWNLOADED: "ArtistA - Alpha.mp3"   ###\n'], cb, total=1)
        self.assertEqual(seen, [("ArtistA - Alpha.mp3", False)])
        self.assertEqual(collected, set())
        self.assertTrue(any("Alle Tracks durch" in m for m in self.logged))


if __name__ == "__main__":
    unittest.main()
