"""Downloader: Rename-Sicherheit + kill()-Robustheit (Audit).

- downloader.py:872: Die Rename-Regex matchte auch Dateinamen mit nur
  EINEM ' - ', wenn der Songtitel selbst auf ein Mix-Suffix endet
  ('Kalibra - Ibiza Summer Mix.mp3' -> 'Kalibra (Ibiza Summer Mix).mp3'
  zerstoerte die Artist-Titel-Struktur).
- downloader.py:881: os.rename ohne try/except — eine gelockte Datei
  auf dem Netzlaufwerk (Sync-Indexer) brach den kompletten Run ab, die Playlist
  wurde nicht bereinigt.
- downloader.py:73: taskkill ohne timeout + haengender proc.wait
  konnten den Stop-Button-Slot (GUI-Thread) blockieren bzw. kill()
  crashen lassen.
"""

import os
import subprocess
import tempfile
import unittest
from unittest import mock

from musicautomate.core import downloader as dl_mod
from musicautomate.core.downloader import Downloader


def _dl(music_dir):
    d = Downloader.__new__(Downloader)
    d._music_dir = music_dir
    d._log = lambda *a, **k: None
    return d


class TestRename(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def _touch(self, name):
        p = os.path.join(self.dir, name)
        open(p, "w").close()
        return p

    def test_einzelner_separator_wird_nicht_umbenannt(self):
        # 'Ibiza Summer Mix' ist der TITEL, kein Mix-Suffix.
        p = self._touch("Kalibra - Ibiza Summer Mix.mp3")
        renamed = _dl(self.dir)._rename_files(only={p})
        self.assertEqual(renamed, {})
        self.assertTrue(os.path.exists(p))

    def test_artist_titel_mix_wird_umbenannt(self):
        p = self._touch("Alan Walker - Faded - Extended Mix.mp3")
        renamed = _dl(self.dir)._rename_files(only={p})
        new_path = os.path.join(self.dir, "Alan Walker - Faded (Extended Mix).mp3")
        self.assertEqual(renamed, {p: new_path})
        self.assertTrue(os.path.exists(new_path))

    def test_gelockte_datei_bricht_run_nicht_ab(self):
        p1 = self._touch("A - T1 - Extended Mix.mp3")
        p2 = self._touch("B - T2 - Extended Mix.mp3")
        real_rename = os.rename

        def flaky(src, dst):
            if src == p1:
                raise PermissionError(32, "gesperrt")
            return real_rename(src, dst)

        with mock.patch.object(dl_mod.os, "rename", side_effect=flaky):
            renamed = _dl(self.dir)._rename_files(only={p1, p2})
        self.assertNotIn(p1, renamed)
        self.assertIn(p2, renamed)


class TestKill(unittest.TestCase):
    def test_taskkill_timeout_crasht_nicht(self):
        d = Downloader.__new__(Downloader)
        proc = mock.Mock()
        proc.poll.return_value = None
        proc.pid = 4711
        d._proc = proc
        with mock.patch.object(dl_mod.os, "name", "nt"), \
             mock.patch.object(
                 dl_mod.subprocess, "run",
                 side_effect=subprocess.TimeoutExpired("taskkill", 10),
             ):
            d.kill()  # darf nicht werfen
        proc.kill.assert_called()
        self.assertIsNone(d._proc)


if __name__ == "__main__":
    unittest.main()
