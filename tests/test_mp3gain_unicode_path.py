# -*- coding: utf-8 -*-
"""Unit-Tests fuer ANSI-sichere Pfade beim mp3gain-Aufruf.

mp3gain.exe ist ein ANSI-Programm: Dateinamen mit Zeichen ausserhalb der
System-Codepage (z.B. japanisch "ナルト") kommen als "???" an -> "Can't open
... for reading" -> Apply-Output nicht parsebar. ansi_safe_path liefert einen
Pfad, den mp3gain oeffnen kann (Original, 8.3-Kurzpfad oder Temp-Kopie).

Lauf: py -m unittest tests.test_mp3gain_unicode_path -v
"""

import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from musicautomate.core import mp3gain as mp3gain_mod
from musicautomate.core.mp3gain import MP3Gain, ansi_safe_path, _is_ansi_safe


JAPANESE_NAME = "TRYM - Millenium Pain (ナルト Mix).mp3"


class AnsiSafePathTests(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmpdir = self._tmpdir.name

    def tearDown(self):
        self._tmpdir.cleanup()

    def _make_file(self, name: str, content: bytes = b"orig") -> str:
        path = os.path.join(self.tmpdir, name)
        with open(path, "wb") as f:
            f.write(content)
        return path

    def test_ascii_path_unchanged(self):
        path = self._make_file("plain.mp3")
        with ansi_safe_path(path) as safe:
            self.assertEqual(safe, path)

    @unittest.skipUnless(sys.platform == "win32", "ANSI-Codepage nur unter Windows")
    def test_japanese_path_yields_ansi_safe_existing_path(self):
        path = self._make_file(JAPANESE_NAME)
        with ansi_safe_path(path) as safe:
            self.assertTrue(_is_ansi_safe(safe), f"nicht ANSI-sicher: {safe!r}")
            self.assertTrue(os.path.isfile(safe))

    @unittest.skipUnless(sys.platform == "win32", "ANSI-Codepage nur unter Windows")
    def test_changes_propagate_back_to_original(self):
        # Egal ob 8.3-Kurzpfad (gleiche Datei) oder Temp-Kopie (Rueckkopie):
        # Aenderungen am safe-Pfad muessen nach Kontextende im Original stehen.
        path = self._make_file(JAPANESE_NAME, b"orig")
        with ansi_safe_path(path) as safe:
            with open(safe, "wb") as f:
                f.write(b"modified")
        with open(path, "rb") as f:
            self.assertEqual(f.read(), b"modified")

    @unittest.skipUnless(sys.platform == "win32", "ANSI-Codepage nur unter Windows")
    def test_temp_copy_branch_without_short_path(self):
        # Cloud-Laufwerke haben keine 8.3-Aliase -> Kurzpfad-Aufloesung
        # schlaegt fehl, der Fallback muss eine Temp-Kopie liefern.
        path = self._make_file(JAPANESE_NAME, b"orig")
        with mock.patch.object(mp3gain_mod, "_short_path", return_value=None):
            with ansi_safe_path(path) as safe:
                self.assertNotEqual(safe, path)
                self.assertTrue(_is_ansi_safe(safe))
                with open(safe, "wb") as f:
                    f.write(b"gained")
        with open(path, "rb") as f:
            self.assertEqual(f.read(), b"gained")
        # Temp-Kopie darf nicht liegenbleiben
        self.assertFalse(os.path.exists(safe))


class RunMp3gainUsesSafePathTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "ANSI-Codepage nur unter Windows")
    def test_subprocess_receives_ansi_safe_path(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, JAPANESE_NAME)
            with open(path, "wb") as f:
                f.write(b"mp3")

            seen_paths = []

            def fake_run(cmd, **kwargs):
                seen_paths.append(cmd[-1])
                return subprocess.CompletedProcess(
                    cmd, 0,
                    stdout="Applying mp3 gain change of 4 to file...\n",
                    stderr="",
                )

            gain = MP3Gain()
            with mock.patch.object(mp3gain_mod.subprocess, "run", side_effect=fake_run):
                result = gain._run_mp3gain(path)

            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["gain_change"], 4)
            # Original-Pfad bleibt im Result, aber mp3gain sieht ANSI-sichere Pfade
            self.assertEqual(result["filepath"], path)
            for p in seen_paths:
                self.assertTrue(_is_ansi_safe(p), f"nicht ANSI-sicher: {p!r}")


if __name__ == "__main__":
    unittest.main()
