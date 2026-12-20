"""Zentrale Skip-Listen-Zugriffe mit gemeinsamem Lock (Audit).

skip_list_dialog.py:226: Der Dialog machte ein Read-Modify-Write der
Skip-Liste (load + komplettes Neuschreiben), waehrend der Finder-Worker
parallel Zeilen anhaengte — einer von beiden verlor seine Aenderung.
Jetzt laufen alle Zugriffe ueber musicautomate/core/skip_list.py mit
einem prozessweiten Lock und atomarem Rewrite.
"""

import pathlib
import tempfile
import unittest
from unittest import mock

from musicautomate.core import skip_list as sl_mod
from musicautomate.core.extended_finder import ExtendedFinder


class TestZentralerZugriff(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.file = pathlib.Path(self._tmp.name) / "no_replacement_track_ids.txt"
        self._patch = mock.patch.object(sl_mod, "NO_REPLACEMENT_FILE", self.file)
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        self._tmp.cleanup()

    def test_alle_zugriffe_nutzen_dasselbe_lock(self):
        acquired = []
        real = sl_mod._LOCK

        class _Spy:
            def __enter__(self):
                acquired.append(True)
                return real.__enter__()

            def __exit__(self, *a):
                return real.__exit__(*a)

        with mock.patch.object(sl_mod, "_LOCK", _Spy()):
            sl_mod.append_skip_id("A" * 22)
            sl_mod.rewrite_skip_ids(["B" * 22])
            sl_mod.load_skip_ids()
        self.assertEqual(len(acquired), 3)

    def test_rewrite_ist_atomar(self):
        self.file.write_text("ALT\n", encoding="utf-8")
        with mock.patch.object(sl_mod.os, "replace", side_effect=OSError("boom")):
            with self.assertRaises(OSError):
                sl_mod.rewrite_skip_ids(["NEU"])
        self.assertEqual(self.file.read_text(encoding="utf-8"), "ALT\n")

    def test_dialog_nutzt_zentrale_funktionen(self):
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from musicautomate.gui.widgets import skip_list_dialog as dlg
        self.assertIs(dlg.load_skip_ids, sl_mod.load_skip_ids)
        self.assertIs(dlg.rewrite_skip_ids, sl_mod.rewrite_skip_ids)

    def test_finder_append_nutzt_zentrale_funktion(self):
        finder = ExtendedFinder.__new__(ExtendedFinder)
        finder._save_no_match = True
        # Seit 01.12.2026 mit Quellen-Satz (record_skip_search).
        with mock.patch.object(sl_mod, "record_skip_search") as record:
            finder._save_no_replacement_id("X" * 22, frozenset({"spotify"}))
        record.assert_called_once_with("X" * 22, frozenset({"spotify"}))


if __name__ == "__main__":
    unittest.main()
