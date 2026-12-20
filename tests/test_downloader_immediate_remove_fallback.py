"""Sofortpfad — Fehlerfaelle und Randbedingungen (Review 2026-09-09).

Bestaetigter Fehler: der Batch-Fallback nach einer Exception im
Sofortpfad queue'te den ZOTIFY-Dateinamen nach — nach einem bereits
erfolgten Rename ('Artist - Titel - Extended Mix.mp3' ->
'Artist - Titel (Extended Mix).mp3') fand der Batch die Datei nicht mehr,
sie wurde weder geprueft noch gezaehlt noch aus der Playlist entfernt und
als 'extern reingelegt' gemeldet. Jetzt: Fallback ueber den AKTUELLEN Pfad
(st.renamed), und die Pruefung ist pro Datei gegen Exceptions abgeschirmt.

Lauf: py -m pytest tests/test_downloader_immediate_remove_fallback.py -q
"""

import os
import unittest
from unittest import mock

from musicautomate.core import downloader as dl_mod
from musicautomate.core.mp3_integrity import IntegrityResult
from tests.test_downloader_immediate_remove import _Harness, _touch, ID1, ID2, PLAYLIST


MIX_NAME = "ArtistA - Alpha - Extended Mix.mp3"
MIX_FINAL = "ArtistA - Alpha (Extended Mix).mp3"
MIX_PLAYLIST = [
    {"id": ID1, "artist": "ArtistA", "title": "Alpha - Extended Mix",
     "artists": [{"id": "a1", "name": "ArtistA"}], "duration_ms": 200_000, "cover_url": None},
    PLAYLIST[1],
]


class ExceptionAfterRenameTests(_Harness):
    """Exception NACH dem Rename (im Tag-Fix): Datei muss unter ihrem neuen
    Namen im Post-Run-Batch nachgezogen werden — gezaehlt, geprueft,
    gematcht, entfernt; keine 'extern'-Meldung."""

    def setUp(self):
        super().setUp()
        self.d._get_playlist_tracks = lambda sp, pid: list(MIX_PLAYLIST)
        self.zotify_rounds = [[(MIX_NAME, b"good"), ("ArtistB - Beta.mp3", b"good")]]
        real_fix = self.d._fix_title_tags
        state = {"n": 0}

        def flaky_fix(only=None):
            state["n"] += 1
            if state["n"] == 1:
                raise RuntimeError("tag writer exploded")
            return real_fix(only=only)

        self.d._fix_title_tags = flaky_fix

    def test_renamed_file_is_recovered_by_batch(self):
        stats = self._run()
        self.assertEqual(self._files(), [MIX_FINAL, "ArtistB - Beta.mp3"])
        # Beta sofort, Alpha (nach Fehler) im End-Batch — beide entfernt.
        self.assertEqual(self.remove_calls, [[ID2], [ID1]])
        self.assertEqual(self.removed_cb, [ID2, ID1])
        self.assertEqual(stats["downloaded"], 2)
        self.assertEqual(stats["matched"], 2)
        self.assertEqual(stats["removed"], 2)
        self.assertEqual(self.check_calls.get(MIX_FINAL), 1)
        joined = "\n".join(self.logged)
        self.assertIn("Sofort-Verarbeitung von 'ArtistA - Alpha - Extended Mix.mp3' fehlgeschlagen", joined)
        self.assertNotIn("extern in den Musik-Ordner gelegt", joined)
        self.assertNotIn("die Datei fehlt aber in music_dir", joined)

    def test_corrupt_renamed_file_still_gets_autofix_with_original_archive_name(self):
        # Die nachgezogene Datei ist beschaedigt: Loeschen + Archiv-Purge
        # muss den zotify-ORIGINALNAMEN kennen (Archiv-Feld 5), obwohl die
        # Datei schon umbenannt ankam. Ohne Match-ID laeuft der Purge ueber
        # Dateinamen — hier erzwungen, indem der Fuzzy-Match leer bleibt.
        self.d._get_playlist_tracks = lambda sp, pid: [PLAYLIST[1]]
        self.zotify_rounds = [[(MIX_NAME, b"bad")], [(MIX_NAME, b"good")]]
        self.verdicts = {(MIX_FINAL, 1): IntegrityResult(ok=False, reason="kaputt")}
        stats = self._run()
        self.assertEqual(self.zotify_calls, 2)
        self.assertEqual(len(self.purges), 1)
        self.assertEqual(self.purges[0]["ids"], [])
        self.assertIn(MIX_NAME, self.purges[0]["filenames"])
        self.assertIn(MIX_FINAL, self.purges[0]["filenames"])
        self.assertEqual(stats["redownloaded"], 1)
        self.assertEqual(stats["corrupt"], 0)
        self.assertEqual(self.remove_calls, [])


class PerFileExceptionTests(_Harness):
    """Exception in der Pruefung EINER Datei: diese bleibt ungeprueft (kein
    Remove), die uebrigen laufen normal weiter, der Lauf kippt nicht."""

    def setUp(self):
        super().setUp()
        self.zotify_rounds = [[("ArtistA - Alpha.mp3", b"good"), ("ArtistB - Beta.mp3", b"good")]]
        real_match = self.d._match_track

        def flaky_match(filepath, playlist_tracks, exclude_ids=None):
            if filepath.endswith("Alpha.mp3"):
                raise KeyError("artist")
            return real_match(filepath, playlist_tracks, exclude_ids=exclude_ids)

        self.d._match_track = flaky_match

    def test_failed_file_kept_unverified_others_processed(self):
        stats = self._run()
        self.assertEqual(self.remove_calls, [[ID2]])
        self.assertEqual(self.removed_cb, [ID2])
        self.assertEqual(stats["downloaded"], 2, "ungepruefte Datei zaehlt als Download")
        self.assertEqual(stats["matched"], 1)
        self.assertEqual(stats["removed"], 1)
        self.assertEqual(self._files(), ["ArtistA - Alpha.mp3", "ArtistB - Beta.mp3"])
        joined = "\n".join(self.logged)
        self.assertIn("Prüfung/Zuordnung von ArtistA - Alpha.mp3 fehlgeschlagen", joined)
        self.assertNotIn("Sofort-Verarbeitung von", joined)
        self.assertNotIn("extern in den Musik-Ordner gelegt", joined)


class ExceptionAfterMatchTests(_Harness):
    """Exception NACH dem Match (Artist-Tracker): der Match ist verbucht und
    der Track wird trotzdem sofort entfernt."""

    def setUp(self):
        super().setUp()
        self.zotify_rounds = [[("ArtistA - Alpha.mp3", b"good")]]

    def test_track_still_removed(self):
        with mock.patch("musicautomate.core.zotify_config.seed_song_archive", return_value=0), \
             mock.patch("musicautomate.core.zotify_config.unseed_song_archive", return_value=0), \
             mock.patch("musicautomate.core.zotify_config.purge_song_archive_entries", return_value=0), \
             mock.patch("musicautomate.core.downloader.ArtistActivityTracker") as tracker, \
             mock.patch.object(dl_mod, "Config") as cfg, \
             mock.patch.object(dl_mod.time, "sleep"):
            cfg.return_value.get.side_effect = lambda key, default=None: default
            tracker.return_value.record = mock.Mock(side_effect=OSError("activity file locked"))
            stats = self.d.run(track_removed_cb=lambda tid: self.removed_cb.append(tid))
        self.assertEqual(self.remove_calls, [[ID1]])
        self.assertEqual(self.removed_cb, [ID1])
        self.assertEqual(stats["matched"], 1)
        self.assertEqual(stats["removed"], 1)


class RetryRoundTotalTests(_Harness):
    """Retry-Runde: zotify liest die Playlist neu und sieht die sofort
    entfernten Tracks nicht mehr — total fuer den Early-Kill muss sie
    abziehen, sonst wartet zotify nach dem letzten Track ~70s umsonst."""

    def setUp(self):
        super().setUp()
        self.totals = []
        self.zotify_rounds = [
            [("ArtistA - Alpha.mp3", b"bad"), ("ArtistB - Beta.mp3", b"good")],
            [("ArtistA - Alpha.mp3", b"good")],
        ]
        self.verdicts = {("ArtistA - Alpha.mp3", 1): IntegrityResult(ok=False, reason="kaputt")}
        orig = self._fake_run_zotify

        def spy(cancel_check=None, progress_cb=None, total=0, playlist_tracks=None,
                downloaded_names=None, on_downloaded=None):
            self.totals.append(total)
            return orig(cancel_check=cancel_check, progress_cb=progress_cb, total=total,
                        playlist_tracks=playlist_tracks, downloaded_names=downloaded_names,
                        on_downloaded=on_downloaded)

        self.d._run_zotify = spy

    def test_retry_total_excludes_already_removed(self):
        self._run()
        self.assertEqual(self.totals, [2, 1])

    def test_retry_progress_stays_at_original_total(self):
        seen = []
        self.d._run_zotify = lambda cancel_check=None, progress_cb=None, total=0, **kw: (
            self.totals.append(total),
            progress_cb and progress_cb(0, total),
            self._fake_run_zotify(cancel_check=cancel_check, progress_cb=progress_cb,
                                  total=total, **kw),
        )
        with mock.patch("musicautomate.core.zotify_config.seed_song_archive", return_value=0), \
             mock.patch("musicautomate.core.zotify_config.unseed_song_archive", return_value=0), \
             mock.patch("musicautomate.core.zotify_config.purge_song_archive_entries", return_value=0), \
             mock.patch("musicautomate.core.downloader.ArtistActivityTracker") as tracker, \
             mock.patch.object(dl_mod, "Config") as cfg, \
             mock.patch.object(dl_mod.time, "sleep"):
            cfg.return_value.get.side_effect = lambda key, default=None: default
            tracker.return_value.record = lambda *a, **kw: None
            self.d.run(progress_cb=lambda c, t: seen.append((c, t)))
        # Der Retry-Tick meldet weiterhin N/N mit dem Original-total (Bar
        # laeuft nicht zurueck), obwohl zotify intern nur noch 1 Track sieht.
        self.assertEqual(seen[-1], (2, 2))


class ImmediatePathInvariantsTests(_Harness):
    """Invarianten, die bisher nur auf dem Batch-Pfad getestet waren."""

    def setUp(self):
        super().setUp()
        self.purge_while_zotify_alive = []

    def _run_with_zotify_flag(self):
        orig = self._fake_run_zotify
        self.zotify_alive = False

        def flagged(cancel_check=None, **kw):
            self.zotify_alive = True
            try:
                return orig(cancel_check=cancel_check, **kw)
            finally:
                self.zotify_alive = False

        self.d._run_zotify = flagged
        with mock.patch("musicautomate.core.zotify_config.seed_song_archive", return_value=0), \
             mock.patch("musicautomate.core.zotify_config.unseed_song_archive", return_value=0), \
             mock.patch("musicautomate.core.zotify_config.purge_song_archive_entries",
                        side_effect=lambda **kw: self.purge_while_zotify_alive.append(self.zotify_alive) or 0), \
             mock.patch("musicautomate.core.downloader.ArtistActivityTracker") as tracker, \
             mock.patch.object(dl_mod, "Config") as cfg, \
             mock.patch.object(dl_mod.time, "sleep"):
            cfg.return_value.get.side_effect = lambda key, default=None: default
            tracker.return_value.record = lambda *a, **kw: None
            return self.d.run(track_removed_cb=lambda tid: self.removed_cb.append(tid))

    def test_archive_purge_never_runs_while_zotify_is_alive(self):
        self.zotify_rounds = [
            [("ArtistA - Alpha.mp3", b"bad"), ("ArtistB - Beta.mp3", b"good")],
            [("ArtistA - Alpha.mp3", b"good")],
        ]
        self.verdicts = {("ArtistA - Alpha.mp3", 1): IntegrityResult(ok=False, reason="kaputt")}
        self._run_with_zotify_flag()
        self.assertEqual(self.purge_while_zotify_alive, [False])

    def test_unmatched_download_stays_in_playlist(self):
        self.zotify_rounds = [[("Totally Unrelated - Zeta.mp3", b"good"), ("ArtistB - Beta.mp3", b"good")]]
        stats = self._run()
        self.assertEqual(self.remove_calls, [[ID2]])
        self.assertEqual(self.removed_cb, [ID2])
        self.assertEqual(stats["downloaded"], 2)
        self.assertEqual(stats["matched"], 1)
        self.assertIn("[Kein Match", "\n".join(self.logged))

    def test_tag_id_match_on_immediate_path(self):
        from tests.test_downloader_integrity_retry import _write_tagged_mp3
        self.zotify_rounds = [[("Someone - Else.mp3", lambda p: _write_tagged_mp3(p, ID2))]]
        stats = self._run()
        self.assertEqual(self.remove_calls, [[ID2]])
        self.assertEqual(stats["matched"], 1)
        self.assertIn("[Match ID] Someone - Else.mp3 -> ArtistB - Beta", "\n".join(self.logged))

    def test_foreign_midrun_file_is_ignored_on_immediate_path(self):
        orig = self._fake_run_zotify

        def with_foreign(cancel_check=None, **kw):
            # Fremddatei taucht waehrend des Laufs auf, fuzzy-matcht Alpha.
            _touch(os.path.join(self.music_dir, "ArtistA - Alpha - Extended Mix.mp3"), b"x")
            return orig(cancel_check=cancel_check, **kw)

        self.d._run_zotify = with_foreign
        self.zotify_rounds = [[("ArtistB - Beta.mp3", b"good")]]
        stats = self._run()
        self.assertEqual(self.remove_calls, [[ID2]])
        self.assertEqual(stats["downloaded"], 1)
        self.assertTrue(os.path.exists(os.path.join(self.music_dir, "ArtistA - Alpha - Extended Mix.mp3")))
        self.assertIn("extern in den Musik-Ordner gelegt", "\n".join(self.logged))

    def test_ogg_fallback_is_kept_and_not_checked(self):
        self.zotify_rounds = [[("ArtistA - Alpha.ogg", b"OggS" + b"\x00" * 100)]]
        self.d._check_integrity = dl_mod.Downloader._check_integrity.__get__(self.d)
        with mock.patch("musicautomate.core.mp3_integrity.check_mp3_integrity") as chk, \
             mock.patch.object(dl_mod, "resolve_executable_path", return_value=None):
            stats = self._run()
        chk.assert_not_called()
        self.assertEqual(stats["corrupt"], 0)
        self.assertTrue(os.path.exists(os.path.join(self.music_dir, "ArtistA - Alpha.ogg")))


if __name__ == "__main__":
    unittest.main()
