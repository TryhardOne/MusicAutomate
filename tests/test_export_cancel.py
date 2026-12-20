"""Export-Abbruch: cancel_check zwischen Dateien statt terminate() mitten im Kopieren.

Audit 2026-08-30: stop_workers() rief cancel() (wirkungslos,
weil ExportWorker keinen cancel_check an Exporter.execute durchreichte),
wartete 3 s und terminate()te dann den Thread — mitten in shutil.copy2 (z. B. auf
ein Cloud-Laufwerk). Ergebnis: halbe Datei in der Library, und die
Duplikat-Erkennung war fuer den Track fortan blind.

Fix: Exporter.execute prueft cancel_check ZWISCHEN den Dateien (nie mitten
in einer Datei) und ueberspringt bei Abbruch Dump- und Loesch-Phase
komplett (Quellen bleiben, Re-Run ist idempotent). ExportWorker reicht den
Check durch und deklariert eine lange Graceful-Wartezeit, damit
stop_workers nicht vorschnell terminiert.
"""

import itertools
import os
import tempfile
import unittest
from unittest import mock

from musicautomate.core.exporter import Exporter
from musicautomate.gui.widgets.workers import ExportWorker, WorkerBase


def _exporter(base, lib, dump):
    ex = Exporter.__new__(Exporter)
    ex._log = lambda *a, **k: None
    ex._base_dir = base
    ex._library_dir = lib
    ex._dump_dir = dump
    ex._reduce_dump_cover = False
    ex._dump_cover_max_px = 300
    ex._run_genre_title_name_adder = lambda: None
    return ex


class TestExecuteCancel(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = self._tmp.name
        self.src = os.path.join(root, "src")
        self.lib = os.path.join(root, "lib")
        self.dump = os.path.join(root, "dump")
        for d in (self.src, self.lib, self.dump):
            os.makedirs(d)

    def tearDown(self):
        self._tmp.cleanup()

    def _action(self, name):
        src = os.path.join(self.src, name)
        open(src, "w").close()
        return {
            "filename": name, "src": src,
            "dst": os.path.join(self.lib, "Techno", name),
            "genre": "Techno",
            "target_dir": os.path.join(self.lib, "Techno"),
            "target_dir_exists": False, "exists": False,
        }

    def test_abbruch_zwischen_dateien_ohne_loeschen(self):
        actions = [self._action(f"t{i}.mp3") for i in range(3)]
        ex = _exporter(self.src, self.lib, self.dump)
        # Erster Check False (Datei 1 wird kopiert), danach True.
        flags = itertools.chain([False], itertools.repeat(True))
        stats = ex.execute(
            actions, copy_to_dump=False,
            cancel_check=lambda: next(flags),
        )
        self.assertTrue(stats.get("cancelled"))
        self.assertTrue(os.path.exists(actions[0]["dst"]))
        self.assertFalse(os.path.exists(actions[1]["dst"]))
        # KEINE Quelle geloescht — Re-Run ist idempotent.
        for a in actions:
            self.assertTrue(os.path.exists(a["src"]))
        self.assertEqual(stats["deleted"], 0)

    def test_ohne_abbruch_unveraendertes_verhalten(self):
        actions = [self._action(f"t{i}.mp3") for i in range(2)]
        ex = _exporter(self.src, self.lib, self.dump)
        stats = ex.execute(actions, copy_to_dump=False)
        self.assertFalse(stats.get("cancelled"))
        self.assertEqual(stats["copied"], 2)
        self.assertEqual(stats["deleted"], 2)
        for a in actions:
            self.assertFalse(os.path.exists(a["src"]))


class TestWorkerDurchreichung(unittest.TestCase):
    def test_exportworker_reicht_cancel_check_durch(self):
        w = ExportWorker.__new__(ExportWorker)
        w._planned_actions = []
        w._copy_to_dump = False
        w._skip_filenames = set()
        w._dump_filenames = {"t0.mp3"}
        w._exporter = None
        w._cancelled = False
        with mock.patch("musicautomate.core.exporter.Exporter") as ex_cls:
            ex_cls.return_value.execute.return_value = {}
            w._do_work()
            kwargs = ex_cls.return_value.execute.call_args.kwargs
        self.assertIn("cancel_check", kwargs)
        self.assertTrue(callable(kwargs["cancel_check"]))
        # Auch die von den Export-Kriterien gepruefte Dateimenge kommt an.
        self.assertEqual(kwargs["dump_filenames"], {"t0.mp3"})

    def test_exportworker_nutzt_den_exporter_des_prechecks(self):
        # Gleiche Verzeichnisse wie bei der Pruefung — kein zweiter Exporter
        # aus einer inzwischen geaenderten Config.
        prechecked = mock.Mock()
        prechecked.execute.return_value = {}
        w = ExportWorker([], copy_to_dump=False, exporter=prechecked)
        with mock.patch("musicautomate.core.exporter.Exporter") as ex_cls:
            w._do_work()
        ex_cls.assert_not_called()
        prechecked.execute.assert_called_once()

    def test_exportworker_deklariert_lange_graceful_wartezeit(self):
        self.assertGreaterEqual(ExportWorker.graceful_wait_ms, 30000)
        self.assertEqual(WorkerBase.graceful_wait_ms, 3000)


if __name__ == "__main__":
    unittest.main()
