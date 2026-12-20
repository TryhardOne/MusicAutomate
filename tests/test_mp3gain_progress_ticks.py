"""MP3Gain: der Zaehler meldet FERTIGE Tracks (10.11.2026).

process() tickte progress_cb(i + 1, total) VOR der Arbeit am Track: waehrend
der erste Track noch lief, stand "1 / N" da, und waehrend des letzten (der
2-Pass-Subprozess dauert) schon "N / N" mit voller Leiste — die Anzeige
behauptete "fertig", obwohl noch gearbeitet wurde. Alle anderen Module
zaehlen erledigte Eintraege. Seitdem: 0/N vor dem ersten Track, +1 NACH
jedem Track; ein per Stop abgebrochener Lauf meldet aborted=True.

Lauf: py -m pytest tests/test_mp3gain_progress_ticks.py -q
"""

import os
import pathlib
import tempfile
import unittest
from unittest import mock

from musicautomate.core import mp3gain as mp3gain_mod
from musicautomate.core.mp3gain import MP3Gain


class Mp3GainProgressTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        for name, target in (("MP3GAIN_ANALYZED_FILE", "mp3gain_analyzed.json"),
                             ("MP3GAIN_RESULTS_FILE", "mp3gain_results.json")):
            p = mock.patch.object(mp3gain_mod, name, pathlib.Path(self._tmp.name) / target)
            p.start()
            self.addCleanup(p.stop)
        self.files = []
        for i in range(3):
            path = os.path.join(self._tmp.name, f"Artist - Track {i}.mp3")
            with open(path, "wb") as f:
                f.write(b"\xff\xfb\x90\x00" * 512 + bytes([i]))
            self.files.append({"filepath": path, "filename": os.path.basename(path)})

    def _gainer(self, events, analyzed=()):
        g = MP3Gain(log=lambda m: None)
        g.is_available = lambda: True
        g._write_marker = lambda fp: True
        g._has_marker = lambda fp: True
        g._is_analyzed = lambda fp, index: os.path.basename(fp) in analyzed

        def run(fp):
            events.append(("work", os.path.basename(fp)))
            return {"filepath": fp, "filename": os.path.basename(fp), "status": "ok",
                    "before_db": 99.0, "after_db": 97.5, "applied_db": -1.5}

        g._run_mp3gain = run
        return g

    def test_tick_comes_after_the_track_is_done(self):
        events = []
        g = self._gainer(events)
        g.process(self.files, progress_cb=lambda c, t: events.append(("tick", c, t)))
        self.assertEqual(events, [
            ("tick", 0, 3),
            ("work", "Artist - Track 0.mp3"), ("tick", 1, 3),
            ("work", "Artist - Track 1.mp3"), ("tick", 2, 3),
            ("work", "Artist - Track 2.mp3"), ("tick", 3, 3),
        ])

    def test_already_analyzed_tracks_tick_too(self):
        events = []
        g = self._gainer(events, analyzed=("Artist - Track 0.mp3", "Artist - Track 2.mp3"))
        out = g.process(self.files, progress_cb=lambda c, t: events.append(("tick", c, t)))
        self.assertEqual(out["already"], 2)
        self.assertEqual([e for e in events if e[0] == "tick"],
                         [("tick", 0, 3), ("tick", 1, 3), ("tick", 2, 3), ("tick", 3, 3)])
        # Voll erst, wenn auch der letzte Track durch ist.
        self.assertEqual(events[-1], ("tick", 3, 3))

    def test_failing_track_still_counts_as_handled(self):
        events = []
        g = self._gainer(events)

        def boom(fp):
            raise RuntimeError("kaputt")

        g._run_mp3gain = boom
        out = g.process(self.files[:1], progress_cb=lambda c, t: events.append(("tick", c, t)))
        self.assertEqual(len(out["errors"]), 1)
        self.assertEqual(events, [("tick", 0, 1), ("tick", 1, 1)])

    def test_stop_keeps_the_count_of_finished_tracks_and_reports_aborted(self):
        events = []
        g = self._gainer(events)
        done = []

        def cancel():
            return len(done) >= 1

        orig = g._run_mp3gain

        def run(fp):
            result = orig(fp)
            done.append(fp)
            return result

        g._run_mp3gain = run
        out = g.process(self.files, progress_cb=lambda c, t: events.append(("tick", c, t)),
                        cancel_check=cancel)
        self.assertTrue(out["aborted"])
        self.assertEqual(events[-1], ("tick", 1, 3))

    def test_regular_run_is_not_aborted(self):
        out = self._gainer([]).process(self.files)
        self.assertFalse(out["aborted"])

    def test_no_files_no_tick(self):
        events = []
        self._gainer(events).process([], progress_cb=lambda c, t: events.append(("tick", c, t)))
        self.assertEqual(events, [])


if __name__ == "__main__":
    unittest.main()
