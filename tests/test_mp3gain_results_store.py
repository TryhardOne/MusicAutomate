"""MP3Gain merkt sich die Messwerte (Vorher/Nachher/Anpassung) je Datei und
laedt sie beim naechsten Scan wieder — bisher stand nach einem Neustart nur
"Bereits analysiert" (Stand 01.11.2026).

Lauf: QT_QPA_PLATFORM=offscreen py -m pytest tests/test_mp3gain_results_store.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import json
import pathlib
import tempfile
import unittest
from unittest import mock

from musicautomate.core import mp3gain as mp3gain_mod
from musicautomate.core.mp3gain import MP3Gain


class _Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = os.path.join(self._tmp.name, "newTracks")
        os.makedirs(self.dir)
        for name, target in (("MP3GAIN_ANALYZED_FILE", "mp3gain_analyzed.json"),
                             ("MP3GAIN_RESULTS_FILE", "mp3gain_results.json")):
            p = mock.patch.object(mp3gain_mod, name, pathlib.Path(self._tmp.name) / target)
            p.start()
            self.addCleanup(p.stop)
        self.results_file = pathlib.Path(self._tmp.name) / "mp3gain_results.json"
        self.path = os.path.join(self.dir, "Artist - Track.mp3")
        with open(self.path, "wb") as f:
            f.write(b"\xff\xfb\x90\x00" * 2048)

    def _gainer(self, result):
        g = MP3Gain(log=lambda m: None)
        g.is_available = lambda: True
        g._write_marker = lambda fp: True
        g._has_marker = lambda fp: False
        g._run_mp3gain = lambda fp: dict(result, filepath=fp, filename=os.path.basename(fp))
        return g

    def _entry(self):
        return {"filepath": self.path, "filename": "Artist - Track.mp3"}


class ResultsStoreTests(_Base):
    def test_ok_result_is_persisted(self):
        g = self._gainer({"status": "ok", "before_db": 100.9, "after_db": 97.9, "applied_db": -3.0})
        g.process([self._entry()])
        data = json.loads(self.results_file.read_text(encoding="utf-8"))
        self.assertEqual(data[os.path.abspath(self.path)],
                         {"before_db": 100.9, "after_db": 97.9, "applied_db": -3.0, "status": "ok"})

    def test_scan_returns_stored_values_for_analyzed_file(self):
        g = self._gainer({"status": "ok", "before_db": 100.9, "after_db": 97.9, "applied_db": -3.0})
        g.process([self._entry()])
        entries = MP3Gain(log=lambda m: None).scan(self.dir)
        self.assertEqual(len(entries), 1)
        self.assertTrue(entries[0]["analyzed"])
        self.assertEqual(entries[0]["last_result"],
                         {"before_db": 100.9, "after_db": 97.9, "applied_db": -3.0, "status": "ok"})

    def test_already_run_carries_stored_values(self):
        g = self._gainer({"status": "ok", "before_db": 100.9, "after_db": 97.9, "applied_db": -3.0})
        g.process([self._entry()])
        seen = []
        g2 = self._gainer({"status": "error", "error": "darf nicht laufen"})
        out = g2.process([self._entry()], result_cb=seen.append)
        self.assertEqual(out["already"], 1)
        self.assertEqual(seen[0]["status"], "already")
        self.assertEqual(seen[0]["applied_db"], -3.0)
        self.assertEqual(seen[0]["before_db"], 100.9)

    def test_error_does_not_overwrite_previous_values(self):
        g = self._gainer({"status": "ok", "before_db": 100.9, "after_db": 97.9, "applied_db": -3.0})
        g.process([self._entry()])
        # Datei geaendert -> nicht mehr "analysiert" -> erneuter Lauf scheitert.
        with open(self.path, "ab") as f:
            f.write(b"\x00" * 16)
        os.utime(self.path, (1, 1))
        g2 = self._gainer({"status": "error", "error": "kaputt"})
        g2.process([self._entry()])
        data = json.loads(self.results_file.read_text(encoding="utf-8"))
        self.assertEqual(data[os.path.abspath(self.path)]["applied_db"], -3.0)

    def test_unanalyzed_file_has_no_last_result(self):
        entries = MP3Gain(log=lambda m: None).scan(self.dir)
        self.assertFalse(entries[0]["analyzed"])
        self.assertNotIn("last_result", entries[0])

    def test_missing_or_corrupt_store_is_tolerated(self):
        self.results_file.write_text("{kaputt", encoding="utf-8")
        self.assertEqual(MP3Gain._load_results(), {})
        entries = MP3Gain(log=lambda m: None).scan(self.dir)
        self.assertEqual(len(entries), 1)

    def test_results_are_saved_per_track_and_atomically(self):
        """Review 01.11.2026: Fenster-Schliessen terminiert den Worker nach
        3 s — die Werte muessen schon nach jedem Track auf der Platte sein,
        und zwar ueber Temp-Datei + os.replace."""
        other = os.path.join(self.dir, "Artist - Other.mp3")
        with open(other, "wb") as f:
            f.write(b"\xff\xfb\x90\x00" * 2048)
        g = self._gainer({"status": "ok", "before_db": 100.0, "after_db": 97.0, "applied_db": -3.0})
        seen_on_disk = []

        def cb(r):
            seen_on_disk.append(self.results_file.exists())

        g.process([self._entry(), {"filepath": other, "filename": "Artist - Other.mp3"}],
                  result_cb=cb)
        self.assertEqual(seen_on_disk, [True, True])
        self.assertFalse(self.results_file.with_suffix(".json.tmp").exists())
        data = json.loads(self.results_file.read_text(encoding="utf-8"))
        self.assertEqual(len(data), 2)

    def test_store_prunes_deleted_files(self):
        g = self._gainer({"status": "skipped", "before_db": 89.0, "after_db": 89.0, "applied_db": 0.0})
        g.process([self._entry()])
        os.remove(self.path)
        MP3Gain._save_results(MP3Gain._load_results())
        self.assertEqual(json.loads(self.results_file.read_text(encoding="utf-8")), {})


try:
    from PySide6.QtWidgets import QApplication
    _QT_OK = True
except Exception:
    _QT_OK = False


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class PageShowsStoredValuesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_populate_fills_columns_from_last_result(self):
        from musicautomate.gui.pages.mp3gain_page import MP3GainPage
        page = MP3GainPage()
        self.addCleanup(page.deleteLater)
        page._populate_from_payload([
            {"filepath": "C:/x/a.mp3", "filename": "a.mp3", "size_mb": 9.1, "analyzed": True,
             "last_result": {"before_db": 100.9, "after_db": 97.9, "applied_db": -3.0, "status": "ok"}},
            {"filepath": "C:/x/b.mp3", "filename": "b.mp3", "size_mb": 8.0, "analyzed": True},
            {"filepath": "C:/x/c.mp3", "filename": "c.mp3", "size_mb": 7.0, "analyzed": False},
        ])
        t = page._table
        self.assertEqual([t.item(0, c).text() for c in (2, 3, 4, 5)],
                         ["100.9", "97.9", "-3.0", "Bereits analysiert"])
        self.assertEqual([t.item(1, c).text() for c in (2, 3, 4, 5)],
                         ["-", "-", "-", "Bereits analysiert"])
        self.assertEqual([t.item(2, c).text() for c in (2, 3, 4, 5)],
                         ["-", "-", "-", "Ausstehend"])

    def test_already_result_keeps_numbers(self):
        from musicautomate.gui.pages.mp3gain_page import MP3GainPage
        page = MP3GainPage()
        self.addCleanup(page.deleteLater)
        page._populate_from_payload([
            {"filepath": "C:/x/a.mp3", "filename": "a.mp3", "size_mb": 9.1, "analyzed": True},
        ])
        page._apply_result_to_table({"filename": "a.mp3", "status": "already",
                                     "before_db": 95.0, "after_db": 92.0, "applied_db": -3.0})
        t = page._table
        self.assertEqual([t.item(0, c).text() for c in (2, 3, 4, 5)],
                         ["95.0", "92.0", "-3.0", "Bereits analysiert"])


if __name__ == "__main__":
    unittest.main()
