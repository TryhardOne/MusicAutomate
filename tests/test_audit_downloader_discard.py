"""Audit 30.11.2026, core/downloader.py:1491: _discard_corrupt_files
loeschte zuerst alle beschaedigten Dateien (gesperrte bis zu 10 x 0,5 s) und
gab erst danach ihre Eintraege im zotify-Archiv frei. Wurde der Worker beim
Schliessen (3 s, base_page.stop_workers) dazwischen abgewuergt, war die Datei
weg, ihr Archiv-Eintrag aber noch da -> jeder spaetere Lauf meldete
'DOWNLOADED PREVIOUSLY' und der Track wurde nie wieder geladen.
"""

import os
import tempfile
import unittest
from unittest import mock

from musicautomate.core import downloader as dl_mod
from musicautomate.core.downloader import Downloader
from musicautomate.core.mp3_integrity import IntegrityResult
from tests.test_downloader_integrity_retry import _Harness, _touch


class _Abgewuergt(BaseException):
    """Steht fuer QThread.terminate() mitten im Lauf."""


class DiscardTests(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name
        self.d = object.__new__(Downloader)
        self.d._log = lambda msg, track="": None
        self.d._music_dir = self.dir
        self.ereignisse = []
        self.a = self._datei("ArtistA - Alpha.mp3")
        self.b = self._datei("ArtistB - Beta.mp3")
        self.eintraege = [
            (self.a, "ArtistA - Alpha.mp3", {"id": "A" * 22}, "kaputt"),
            (self.b, "ArtistB - Beta.mp3", {"id": "B" * 22}, "kaputt"),
        ]

    def tearDown(self):
        self._tmp.cleanup()

    def _datei(self, name):
        p = os.path.join(self.dir, name)
        with open(p, "wb") as f:
            f.write(b"x")
        return p

    def _purge(self, **kw):
        self.ereignisse.append(("purge", sorted(kw.get("ids") or [])))
        return 0

    def test_archiv_wird_vor_dem_loeschen_freigegeben(self):
        """Audit 30.11.2026, core/downloader.py:1491 — vorher lief der Purge
        erst nach der Loesch-Schleife; ein Abbruch im Warten auf die gesperrte
        Datei B liess A geloescht, aber im Archiv stehend zurueck."""
        echt_remove = os.remove

        def remove(path):
            self.ereignisse.append(("remove", os.path.basename(path)))
            if path == self.b:
                raise PermissionError(13, "gesperrt")
            echt_remove(path)

        def sleep(_s):
            raise _Abgewuergt()

        with mock.patch("musicautomate.core.zotify_config.purge_song_archive_entries",
                        side_effect=self._purge), \
             mock.patch.object(dl_mod.os, "remove", side_effect=remove), \
             mock.patch.object(dl_mod.time, "sleep", side_effect=sleep):
            with self.assertRaises(_Abgewuergt):
                self.d._discard_corrupt_files(self.eintraege)
        self.assertFalse(os.path.exists(self.a))
        self.assertEqual(self.ereignisse[0], ("purge", ["A" * 22, "B" * 22]))

    def test_nach_abbruch_kein_warten_auf_gesperrte_datei(self):
        """Audit 30.11.2026, core/downloader.py:1491 — vorher wurde eine
        gesperrte Datei auch nach dem Stop 10 x 0,5 s wiederholt (5 s, mehr
        als die 3-s-Frist beim Schliessen)."""
        versuche = []

        def remove(path):
            versuche.append(path)
            raise PermissionError(13, "gesperrt")

        with mock.patch("musicautomate.core.zotify_config.purge_song_archive_entries",
                        side_effect=self._purge), \
             mock.patch.object(dl_mod.os, "remove", side_effect=remove), \
             mock.patch.object(dl_mod.time, "sleep") as sleep:
            deleted, stuck = self.d._discard_corrupt_files(
                self.eintraege[1:], cancel_check=lambda: True)
        self.assertEqual(len(versuche), 1)
        sleep.assert_not_called()
        self.assertEqual(deleted, [])
        self.assertEqual(len(stuck), 1)
        self.assertIn(("purge", ["B" * 22]), self.ereignisse)

    def test_stop_waehrend_der_wiederholungen_beendet_das_warten(self):
        """Audit 30.11.2026, core/downloader.py:1504
        — kam der Stop erst WAEHREND der Loesch-Wiederholungen, wurde weiter
        bis zu 10 x 0,5 s je gesperrter Datei gewartet, weil der Stop nur
        einmal vor der Schleife abgefragt wurde."""
        gestoppt = []
        versuche = []

        def remove(path):
            versuche.append(path)
            raise PermissionError(13, "gesperrt")

        def sleep(_s):
            gestoppt.append(1)   # Stop kommt waehrend der ersten Pause

        with mock.patch("musicautomate.core.zotify_config.purge_song_archive_entries",
                        side_effect=self._purge), \
             mock.patch.object(dl_mod.os, "remove", side_effect=remove), \
             mock.patch.object(dl_mod.time, "sleep", side_effect=sleep) as pause:
            deleted, stuck = self.d._discard_corrupt_files(
                self.eintraege, cancel_check=lambda: bool(gestoppt))
        self.assertEqual(pause.call_count, 1, "nach dem Stop keine weitere Pause")
        self.assertEqual(deleted, [])
        self.assertEqual(len(stuck), 2, "beide gesperrten Dateien gemeldet")
        self.assertIn(self.b, versuche, "B bekommt noch einen Loeschversuch")


class RunStopTests(_Harness):

    def test_stop_im_lauf_kein_warten_beim_loeschen(self):
        """Audit 30.11.2026, core/downloader.py:1491 — run() rief
        _discard_corrupt_files nach einem Stop mit vollen Loesch-
        Wiederholungen auf (10 Versuche je gesperrter Datei)."""
        gestoppt = []
        self.zotify_rounds = [[("ArtistA - Alpha.mp3", lambda p: (_touch(p, b"bad"), gestoppt.append(1)))]]
        self.verdicts = {("ArtistA - Alpha.mp3", 1): IntegrityResult(ok=False, reason="kaputt")}
        versuche = []

        def locked_remove(path):
            if path.endswith("ArtistA - Alpha.mp3"):
                versuche.append(path)
                raise PermissionError(13, "gesperrt")

        with mock.patch.object(dl_mod.os, "remove", side_effect=locked_remove):
            self._run(cancel_check=lambda: bool(gestoppt) and len(self.check_calls) > 0)
        self.assertEqual(len(versuche), 1)
        self.assertEqual(len(self.purges), 1)


if __name__ == "__main__":
    unittest.main()
