"""Fund-Liste des Extended Finders (Audit, extended_finder.py:616).

Gefundene Tracks wurden nirgends als erledigt vermerkt: bei
finder_remove_on_found=False meldete JEDER Lauf denselben Fund erneut —
inklusive Doppelzeile in found_upgrades.txt und erneut geoeffnetem
Browser-Tab. Jetzt wird jede gemeldete Track-ID in found_track_ids.txt
persistiert (analog zur Skip-Liste) und vor der Suche geprueft.
"""

import pathlib
import tempfile
import threading
import unittest
from threading import Event
from unittest import mock

from musicautomate.core import skip_list as sl_mod
from musicautomate.core.extended_finder import ExtendedFinder


class TestFoundListPersistenz(unittest.TestCase):
    def test_roundtrip(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        f = pathlib.Path(tmp.name) / "found_track_ids.txt"
        with mock.patch.object(sl_mod, "FOUND_IDS_FILE", f):
            sl_mod.append_found_id("A" * 22)
            sl_mod.append_found_id("B" * 22)
            self.assertEqual(sl_mod.load_found_id_set(), {"A" * 22, "B" * 22})


class TestFinderWiring(unittest.TestCase):
    def _finder(self):
        finder = ExtendedFinder.__new__(ExtendedFinder)
        finder._log = lambda *a, **k: None
        finder._stop_event = Event()
        finder._no_replacement_ids = set()
        finder._library_dup_ids = {}
        finder._found_ids = {"T1"}
        finder._found_lock = threading.Lock()
        finder._remove_on_found = False
        return finder

    def test_bereits_gemeldeter_fund_wird_uebersprungen(self):
        track = {"id": "T1", "name": "Paranoia",
                 "artists": [{"name": "MBK"}], "duration_ms": 180000}
        result = self._finder()._process_track(None, "pl", track, 1, 1)
        self.assertEqual(result, "skipped")

    def test_mark_found_persistiert_einmal(self):
        finder = self._finder()
        with mock.patch.object(sl_mod, "append_found_id") as append:
            finder._mark_found("T2")
            finder._mark_found("T2")
        append.assert_called_once_with("T2")
        self.assertIn("T2", finder._found_ids)


if __name__ == "__main__":
    unittest.main()
