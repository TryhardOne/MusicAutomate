"""ansi_safe_path: Rueckkopieren darf das Original nie zerstoeren.

Audit 2026-08-30: Im Temp-Kopie-Zweig (Cloud-Laufwerk: kein
8.3-Alias) schrieb shutil.copy2(tmp, filepath) direkt auf das Original.
Brach ein Cloud-Laufwerk mitten im Schreiben ab, war das Original eine halbe Ruine —
und das finally loeschte mit dem Temp-Verzeichnis die einzige heile
Kopie. Fix: erst als Nachbar-Datei hochladen, dann atomar os.replace.
"""

import os
import tempfile
import unittest
from unittest import mock

from musicautomate.core import mp3gain as mp3gain_mod


class TestWriteback(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.filepath = os.path.join(self._tmp.name, "track.mp3")
        with open(self.filepath, "wb") as f:
            f.write(b"ORIGINAL" * 100)
        # Branch 3 (Temp-Kopie) erzwingen.
        self._p1 = mock.patch.object(mp3gain_mod, "_is_ansi_safe", lambda p: False)
        self._p2 = mock.patch.object(mp3gain_mod, "_short_path", lambda p: None)
        self._p1.start()
        self._p2.start()

    def tearDown(self):
        self._p1.stop()
        self._p2.stop()
        self._tmp.cleanup()

    def test_abbruch_beim_rueckkopieren_laesst_original_intakt(self):
        real_copy2 = mp3gain_mod.shutil.copy2
        calls = {"n": 0}

        def flaky_copy2(src, dst, **kw):
            calls["n"] += 1
            if calls["n"] == 1:
                return real_copy2(src, dst, **kw)
            # Netzabbruch mitten im Schreiben simulieren: Ziel anreissen,
            # dann Fehler.
            with open(dst, "wb") as f:
                f.write(b"RUINE")
            raise OSError("Laufwerk weg")

        with mock.patch.object(mp3gain_mod.shutil, "copy2", side_effect=flaky_copy2):
            with self.assertRaises(OSError):
                with mp3gain_mod.ansi_safe_path(self.filepath) as tmp:
                    with open(tmp, "ab") as f:
                        f.write(b"GAINED")
        with open(self.filepath, "rb") as f:
            content = f.read()
        self.assertEqual(content, b"ORIGINAL" * 100)
        # Keine .tmp-Leiche neben dem Original.
        leftovers = [x for x in os.listdir(self._tmp.name) if x != "track.mp3"]
        self.assertEqual(leftovers, [])

    def test_normaler_verlauf_uebernimmt_aenderung(self):
        with mp3gain_mod.ansi_safe_path(self.filepath) as tmp:
            with open(tmp, "wb") as f:
                f.write(b"GAINED")
        with open(self.filepath, "rb") as f:
            self.assertEqual(f.read(), b"GAINED")
        leftovers = [x for x in os.listdir(self._tmp.name) if x != "track.mp3"]
        self.assertEqual(leftovers, [])


if __name__ == "__main__":
    unittest.main()
