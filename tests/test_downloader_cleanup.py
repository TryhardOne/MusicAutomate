"""Downloader: zotify-Reste (.log/.tmp) im Musikordner bleiben nicht liegen.

Anlass (30.11.2026): Es lagen wieder mehrere zotify-Logs herum, die
eigentlich automatisch geloescht werden sollten.

Ursachen (core/downloader.py, Stand vor der Aenderung):
* Downloader._cleanup lief nur NACH einer Download-Runde und am Ende eines
  normal durchgelaufenen Laufs (run(): Aufruf hinter _verify_and_match und
  hinter dem try/finally). Warf _run_zotify oder die Pruefung danach, endete
  der Lauf vor dem Laden (leere Playlist, Stop im Library-Abgleich,
  Spotify-Fehler) oder wurde der Thread beim Schliessen abgewuergt, blieben
  die Reste liegen — bis zum naechsten Lauf, der ganz durchlief.
* Eine gesperrte Datei (Cloud-Sync oder Virenscanner haelt sie kurz offen)
  wurde genau einmal versucht und dann ohne Meldung uebersprungen
  ("except OSError: pass").
* glob ohne glob.escape: ein Musikordner mit eckigen Klammern im Pfad fand
  gar nichts.
* "*.tmp" traf auch "<datei>.mp3gain.tmp" eines parallel laufenden
  MP3Gain-Laufs (core/mp3gain.py schreibt sie neben das Original).

Jetzt: aufgeraeumt wird ganz am Anfang jedes Laufs (Reste frueherer Laeufe,
auch nach hartem Abbruch — dort nur, was aelter als START_CLEANUP_MIN_AGE_S
ist) und im finally; gesperrte Dateien werden kurz wiederholt und, wenn sie
liegen bleiben, gemeldet.

Seit 01.12.2026 (Audit-Befund core/downloader.py:1762): geloescht
werden nur noch zotifys eigene Namen (an der zotify-Quelle belegt, siehe
TestNurZotifysEigeneReste) — die Bestandstests benutzen deshalb echte
zotify-Namen ("zotify_2026-11-30_08-00-00.log", "ArtistB - Beta.tmp") statt
erfundener ("zotify_alt.log", "ArtistB - Beta.mp3.tmp").

Lauf: py -m pytest tests/test_downloader_cleanup.py -q
"""

import os
import tempfile
import time
from unittest import mock

from musicautomate.core import downloader as dl_mod
from tests.test_downloader_immediate_remove import _Harness, _touch

STUCK_LINE = "1 Zotify-Rest(e) (.log/.tmp) im Musik-Ordner gesperrt — wird beim nächsten Lauf erneut versucht."


class _CleanupHarness(_Harness):
    def _left(self):
        return sorted(os.listdir(self.music_dir))

    def _old(self, name="zotify_2026-11-30_08-00-00.log", age_s=3600):
        """Ein Rest eines frueheren Laufs (Standard: eine Stunde alt)."""
        path = _touch(os.path.join(self.music_dir, name), b"alt")
        stamp = time.time() - age_s
        os.utime(path, (stamp, stamp))
        return path

    def _zotify_writes(self, *names, then=None):
        def run_zotify(cancel_check=None, progress_cb=None, total=0, playlist_tracks=None,
                       downloaded_names=None, on_downloaded=None):
            self.zotify_calls += 1
            for name in names:
                _touch(os.path.join(self.music_dir, name), b"x")
            if then is not None:
                raise then
        self.d._run_zotify = run_zotify


class TestNormalerLauf(_CleanupHarness):
    def test_log_und_tmp_sind_nach_dem_lauf_weg(self):
        self._old()
        self._zotify_writes("zotify_2026-11-30_21-15-02.log", "ArtistB - Beta.tmp")
        self._run()
        self.assertEqual(self._left(), [])
        self.assertFalse(any("gesperrt" in line for line in self.logged), self.logged)


class TestLaufEndetAnders(_CleanupHarness):
    def test_reste_weg_wenn_zotify_wirft(self):
        self._zotify_writes("zotify_2026-12-01_10-00-00.log", "ArtistA - Alpha.tmp", then=OSError("zotify weg"))
        with self.assertRaises(OSError):
            self._run()
        self.assertEqual(self._left(), [])

    def test_alte_reste_weg_bei_leerer_playlist(self):
        self._old()
        self.d._get_playlist_tracks = lambda sp, pid: []
        self._run()
        self.assertEqual(self._left(), [])
        self.assertEqual(self.zotify_calls, 0)

    def test_alte_reste_weg_auch_wenn_spotify_scheitert(self):
        self._old()

        def boom():
            raise RuntimeError("spotify nicht erreichbar")
        self.d._get_spotify = boom
        with self.assertRaises(RuntimeError):
            self._run()
        self.assertEqual(self._left(), [])

    def test_alte_reste_weg_bei_stop_im_library_abgleich(self):
        self._old()
        self._run(cancel_check=lambda: True)
        self.assertEqual(self._left(), [])


class TestGesperrteDatei(_CleanupHarness):
    def _locked(self, name, times):
        """os.remove wirft fuer `name` die ersten `times` Male PermissionError
        (None = immer); alles andere geht an das echte os.remove."""
        real = os.remove
        calls = {"n": 0}

        def remove(path, *args, **kwargs):
            if os.path.basename(str(path)) == name:
                calls["n"] += 1
                if times is None or calls["n"] <= times:
                    raise PermissionError(13, "Der Prozess kann nicht auf die Datei zugreifen", str(path))
            return real(path, *args, **kwargs)
        return mock.patch.object(dl_mod.os, "remove", side_effect=remove), calls

    def test_kurz_gesperrt_wird_wiederholt_und_geloescht(self):
        self._old()
        patcher, calls = self._locked("zotify_2026-11-30_08-00-00.log", times=2)
        with patcher:
            self._run()
        self.assertEqual(self._left(), [])
        self.assertEqual(calls["n"], 3, "zwei Fehlversuche, dann geloescht")
        self.assertFalse(any("gesperrt" in line for line in self.logged), self.logged)

    def test_dauerhaft_gesperrt_wird_gemeldet_und_haelt_den_lauf_nicht_auf(self):
        self._old()
        patcher, calls = self._locked("zotify_2026-11-30_08-00-00.log", times=None)
        with patcher:
            stats = self._run()
        self.assertEqual(self._left(), ["zotify_2026-11-30_08-00-00.log"])
        self.assertEqual(self.logged.count(STUCK_LINE), 1, self.logged)
        self.assertIsInstance(stats, dict, "der Lauf selbst endet normal")
        # Begrenzt: je Aufraeumen hoechstens CLEANUP_RETRY_SLEEPS Wartepausen
        # (sonst wuerde das Schliessen des Fensters den Thread abwuergen).
        cleanups = 3      # Laufanfang, nach der Download-Runde, finally
        self.assertLessEqual(calls["n"], cleanups * (dl_mod.CLEANUP_RETRY_SLEEPS + 1))

    def test_eine_gesperrte_datei_blockiert_die_anderen_nicht(self):
        self._old("zotify_2026-11-29_08-00-00.log")
        self._old("zotify_2026-11-28_08-00-00.log")
        patcher, _calls = self._locked("zotify_2026-11-29_08-00-00.log", times=None)
        with patcher:
            self._run()
        self.assertEqual(self._left(), ["zotify_2026-11-29_08-00-00.log"])


class TestWasNichtAngefasstWird(_CleanupHarness):
    def test_mp3gain_temp_eines_parallelen_laufs_bleibt(self):
        keep = _touch(os.path.join(self.music_dir, "ArtistA - Alpha.mp3.mp3gain.tmp"), b"mp3gain")
        self._old()
        self._run()
        self.assertEqual(self._left(), [os.path.basename(keep)])

    def test_musik_und_unterordner_bleiben(self):
        _touch(os.path.join(self.music_dir, "Fertig - Track.mp3"), b"good")
        os.mkdir(os.path.join(self.music_dir, ".musicautomate"))
        _touch(os.path.join(self.music_dir, ".musicautomate", "notiz.log"), b"x")
        self.d._get_playlist_tracks = lambda sp, pid: []
        self._run()
        self.assertEqual(self._left(), [".musicautomate", "Fertig - Track.mp3"])
        self.assertEqual(os.listdir(os.path.join(self.music_dir, ".musicautomate")), ["notiz.log"])


class TestOrdnerMitSonderzeichen(_CleanupHarness):
    def setUp(self):
        super().setUp()
        self._outer = tempfile.TemporaryDirectory()
        self.addCleanup(self._outer.cleanup)
        self.music_dir = os.path.join(self._outer.name, "Music [Cloud]")
        os.mkdir(self.music_dir)
        self.d._music_dir = self.music_dir

    def test_eckige_klammern_im_pfad(self):
        self._old()
        self.d._get_playlist_tracks = lambda sp, pid: []
        self._run()
        self.assertEqual(self._left(), [])


class TestAufraeumenBremstDenStopNicht(_CleanupHarness):
    """Audit 30.11.2026: das Aufraeumen nach der
    Download-Runde wartete seit dem Morgen des 30.11. bis zu 2 s auf gesperrte
    Dateien, das im finally noch einmal — im Stop-/Schliessen-Pfad sind das
    bis zu 4 s vor dem terminate() nach 3 s (base_page.stop_workers). Jetzt:
    nach der Runde EIN Versuch wie frueher; gewartet wird nur am Laufanfang
    und im finally, und dort nicht, wenn der Lauf abgebrochen wurde."""

    def _locked_always(self, name):
        real = os.remove

        def remove(path, *args, **kwargs):
            if os.path.basename(str(path)) == name:
                raise PermissionError(13, "gesperrt", str(path))
            return real(path, *args, **kwargs)
        return mock.patch.object(dl_mod.os, "remove", side_effect=remove)

    def test_nach_stop_wird_nicht_auf_gesperrte_dateien_gewartet(self):
        self._zotify_writes("zotify_2026-12-01_10-00-00.log")
        stop = {"now": False}

        def run_zotify(*a, **kw):
            _touch(os.path.join(self.music_dir, "zotify_2026-12-01_10-00-00.log"), b"x")
            stop["now"] = True
        self.d._run_zotify = run_zotify
        with self._locked_always("zotify_2026-12-01_10-00-00.log"), mock.patch.object(dl_mod.time, "sleep") as sleep:
            cfg = mock.MagicMock()
            cfg.return_value.get.side_effect = lambda key, default=None: default
            with mock.patch("musicautomate.core.zotify_config.seed_song_archive", return_value=0), \
                 mock.patch("musicautomate.core.zotify_config.unseed_song_archive", return_value=0), \
                 mock.patch("musicautomate.core.zotify_config.purge_song_archive_entries", return_value=0), \
                 mock.patch("musicautomate.core.downloader.ArtistActivityTracker"), \
                 mock.patch.object(dl_mod, "Config", cfg):
                self.d.run(cancel_check=lambda: stop["now"])
        waits = [c for c in sleep.call_args_list if c.args and c.args[0] == dl_mod.DELETE_RETRY_DELAY_S]
        self.assertEqual(waits, [], "abgebrochener Lauf: kein Warten auf gesperrte Reste")
        self.assertEqual(self._left(), ["zotify_2026-12-01_10-00-00.log"], "bleibt fuer den naechsten Lauf liegen")

    def test_normaler_lauf_wartet_nur_im_finally(self):
        self._zotify_writes("zotify_2026-12-01_10-00-00.log")
        with self._locked_always("zotify_2026-12-01_10-00-00.log"), mock.patch.object(dl_mod.time, "sleep") as sleep:
            cfg = mock.MagicMock()
            cfg.return_value.get.side_effect = lambda key, default=None: default
            with mock.patch("musicautomate.core.zotify_config.seed_song_archive", return_value=0), \
                 mock.patch("musicautomate.core.zotify_config.unseed_song_archive", return_value=0), \
                 mock.patch("musicautomate.core.zotify_config.purge_song_archive_entries", return_value=0), \
                 mock.patch("musicautomate.core.downloader.ArtistActivityTracker"), \
                 mock.patch.object(dl_mod, "Config", cfg):
                self.d.run()
        waits = [c for c in sleep.call_args_list if c.args and c.args[0] == dl_mod.DELETE_RETRY_DELAY_S]
        self.assertEqual(len(waits), dl_mod.CLEANUP_RETRY_SLEEPS, "ein Aufraeumen mit Warten (finally), nicht zwei")


class TestLaufanfangLaesstFrischesLiegen(_CleanupHarness):
    """Audit 30.11.2026: der Musikordner kann auf einem Cloud-Laufwerk liegen und von
    zwei Rechnern benutzt werden. Am Laufanfang (neu seit 30.11.) werden nur Reste
    geloescht, die aelter sind als START_CLEANUP_MIN_AGE_S — die .tmp eines
    Downloads, der gerade auf dem anderen Rechner laeuft, ist juenger."""

    def test_frische_tmp_bleibt_beim_fruehen_ausstieg(self):
        self._old("ArtistX - Laeuft Gerade.tmp", age_s=5)
        self._old("zotify_2026-11-30_08-00-00.log", age_s=dl_mod.START_CLEANUP_MIN_AGE_S + 60)
        self.d._get_playlist_tracks = lambda sp, pid: []       # frueher Ausstieg: nur der Laufanfang raeumt
        self._run()
        self.assertEqual(self._left(), ["ArtistX - Laeuft Gerade.tmp"])

    def test_am_ende_eines_laufs_wird_wie_bisher_alles_geraeumt(self):
        self._zotify_writes("zotify_2026-12-01_10-30-00.log", "ArtistB - Beta.tmp")
        self._run()
        self.assertEqual(self._left(), [])


class TestNurZotifysEigeneReste(_CleanupHarness):
    """core/downloader.py:1762 (_cleanup), Audit 30.11.2026, bewusst
    offen bis 01.12.: geloescht wurde JEDE "*.log" und "*.tmp" direkt im
    Musikordner — auch eine "notizen.log" oder "mix.tmp" des Nutzers.
    Ursache: die Namen der zotify-Reste waren im Repo nicht belegt.

    Belegt (Quelle Googolplexed0/zotify gelesen, 0.17.3 = Commit 211647d,
    ebenso 0.17.0 und main/0.22.0):
    * Log: ROOT_PATH / "zotify_" + ("DEBUG_") + "%Y-%m-%d_%H-%M-%S" + ".log"
      (zotify/config.py:661 und :759-763 in 0.17.3).
    * Temp: path.with_suffix(".tmp") des Zielpfads, also
      "<OUTPUT-Stamm>[_N].tmp" — mit dem von MusicAutomate erzwungenen
      OUTPUT "{artists} - {song_name}" immer mit " - " im Namen
      (zotify/api.py:928); mit TEMP_DOWNLOAD_DIR
      "zotify_<uuid4>_<track-id>.tmp" (api.py:930)."""

    REAL = [
        "zotify_2026-11-30_21-15-02.log",
        "zotify_DEBUG_2026-11-30_21-15-02.log",
        "ArtistB - Beta.tmp",
        "ArtistB, ArtistC - Beta (Extended Mix)_1.tmp",
        "zotify_0f8fad5b-d9cb-469f-a165-70867728950e_4uLU6hMCjMI75M1A2tKUQC.tmp",
    ]
    FREMD = [
        "notizen.log",
        "mix.tmp",
        "zotify_notizen.log",
        "zotify_2026-11-30.log",
        "set-2026.tmp",
        "ArtistB - Beta.TMP",
        "ArtistA - Alpha.mp3.mp3gain.tmp",
    ]

    def test_fremde_log_und_tmp_bleiben_liegen(self):
        for name in self.REAL + self.FREMD:
            self._old(name)
        self._zotify_writes("zotify_2026-12-01_09-00-00.log", "ArtistD - Delta.tmp")
        self._run()
        self.assertEqual(self._left(), sorted(self.FREMD))

    def test_fremde_bleiben_auch_beim_fruehen_ausstieg(self):
        for name in self.REAL + self.FREMD:
            self._old(name)
        self.d._get_playlist_tracks = lambda sp, pid: []
        self._run()
        self.assertEqual(self._left(), sorted(self.FREMD))

    def test_ausweichname_aus_der_track_id_wird_geraeumt(self):
        """Gegenpruefung 01.12.2026 (core/downloader.py:84): laesst sich
        zotifys OUTPUT-Vorlage nicht fuellen, heisst die Temp-Datei
        "<track-id>.tmp" (22 Zeichen Base62, ohne ' - ') — mit der neuen
        Namensregel blieb sie nach einem Abbruch liegen, vorher wurde sie
        geloescht. Nur genau diese Form zaehlt."""
        rest = "4uLU6hMCjMI75M1A2tKUQC.tmp"
        fremd = ["4uLU6hMCjMI75M1A2tKUQ.tmp", "4uLU6hMCjMI75M1A2tKUQCx.tmp", "4uLU6hMCjMI75M1A2tKU-C.tmp",
                 "4uLU6hMCjMI75M1A2tKUQC.TMP"]
        for name in [rest] + fremd:
            self._old(name)
        self._zotify_writes()
        self._run()
        self.assertEqual(self._left(), sorted(fremd))

    def test_erzwungenes_output_template_traegt_das_trennzeichen(self):
        """Die .tmp-Regel haengt am OUTPUT aus build_zotify_config: aendert
        sich das Template, muss die Regel in _is_zotify_leftover mitziehen."""
        from musicautomate.core import zotify_config as zc_mod
        cfg = mock.MagicMock()
        cfg.return_value.get.side_effect = lambda key, default=None: default
        with mock.patch.object(zc_mod, "Config", cfg):
            output = zc_mod.build_zotify_config()["OUTPUT"]
        self.assertNotIn("/", output)
        self.assertIn(dl_mod.ZOTIFY_TMP_SEPARATOR, output)


if __name__ == "__main__":
    import unittest
    unittest.main()
