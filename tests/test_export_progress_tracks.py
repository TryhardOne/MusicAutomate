"""Export-Fortschritt zaehlt TRACKS, nicht Arbeitsschritte.

Fehlerbild: 17 Tracks exportiert, Anzeige "51/51". Exporter.execute
durchlaeuft pro Track bis zu drei Phasen (Library-Kopie, Dump-Kopie, Quelle
loeschen) und meldete den rohen Schrittzaehler — Hero-Kennzahl und
Player-Leiste zeigen den 1:1 an. Der Fortschritt laeuft weiter ueber alle
Phasen, wird aber in Tracks umgerechnet.
"""

import os
import tempfile
import unittest
from unittest import mock

# Muss VOR dem ersten Qt-Import stehen, sonst braucht der Test einen Display.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication
    _QT_OK = True
except Exception:
    _QT_OK = False

from musicautomate.core.exporter import Exporter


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


class ExportProgressCountsTracksTests(unittest.TestCase):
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

    def _run(self, actions, **kwargs):
        calls = []
        ex = _exporter(self.src, self.lib, self.dump)
        stats = ex.execute(
            actions, progress_cb=lambda cur, total: calls.append((cur, total)), **kwargs
        )
        return stats, calls

    def test_total_is_the_number_of_tracks_with_dump(self):
        actions = [self._action(f"t{i}.mp3") for i in range(3)]
        stats, calls = self._run(actions, copy_to_dump=True)
        self.assertEqual((stats["copied"], stats["dumped"], stats["deleted"]), (3, 3, 3))
        self.assertEqual({total for _cur, total in calls}, {3})
        self.assertEqual(calls[-1], (3, 3))

    def test_total_is_the_number_of_tracks_without_dump(self):
        actions = [self._action(f"t{i}.mp3") for i in range(3)]
        _stats, calls = self._run(actions, copy_to_dump=False)
        self.assertEqual({total for _cur, total in calls}, {3})
        self.assertEqual(calls[-1], (3, 3))

    def test_progress_never_runs_backwards_and_is_full_only_at_the_end(self):
        actions = [self._action(f"t{i}.mp3") for i in range(3)]
        _stats, calls = self._run(actions, copy_to_dump=True)
        currents = [cur for cur, _total in calls]
        self.assertEqual(currents, sorted(currents))
        # "3/3" erst, wenn auch die letzte Quelle geloescht ist — nicht schon
        # nach der Library-Phase.
        self.assertEqual(currents.count(3), 1)

    def test_extra_audio_file_in_source_does_not_inflate_the_total(self):
        # Der Dump sichert ALLE Audio-Dateien der Quelle, auch solche ohne
        # Export-Aktion (z.B. ohne Genre). Die Anzeige bleibt bei den Tracks
        # des Plans.
        actions = [self._action(f"t{i}.mp3") for i in range(2)]
        open(os.path.join(self.src, "ohne-genre.mp3"), "w").close()
        stats, calls = self._run(actions, copy_to_dump=True)
        self.assertEqual(stats["dumped"], 3)
        self.assertEqual({total for _cur, total in calls}, {2})
        self.assertEqual(calls[-1], (2, 2))

    # --- Nachbearbeitung des Dumps ist eine eigene Phase (10.11.2026) -------
    # genreTitleNameAdder.pyw laeuft NACH dem letzten Tick (n/n) im selben
    # Worker und kann auf dem Netzlaufwerk lange dauern — die Anzeige stand
    # solange auf "17 / 17" mit voller Leiste.

    def _run_with_phases(self, actions, script=True, **kwargs):
        if script:
            open(os.path.join(self.dump, "genreTitleNameAdder.pyw"), "w").close()
        events = []
        ex = _exporter(self.src, self.lib, self.dump)
        ex._run_genre_title_name_adder = lambda: events.append("script")
        ex.execute(actions, progress_cb=lambda cur, total: events.append((cur, total)),
                   phase_cb=events.append, **kwargs)
        return events

    def test_title_adder_is_announced_after_the_last_tick_and_before_it_runs(self):
        actions = [self._action(f"t{i}.mp3") for i in range(2)]
        events = self._run_with_phases(actions, copy_to_dump=True)
        self.assertEqual(events[-3:], [(2, 2), "title_adder", "script"])

    def test_no_phase_when_the_script_is_missing(self):
        actions = [self._action(f"t{i}.mp3") for i in range(2)]
        events = self._run_with_phases(actions, script=False, copy_to_dump=True)
        self.assertNotIn("title_adder", events)

    def test_no_phase_when_nothing_was_dumped(self):
        actions = [self._action(f"t{i}.mp3") for i in range(2)]
        events = self._run_with_phases(actions, copy_to_dump=False)
        self.assertNotIn("title_adder", events)
        self.assertNotIn("script", events)

    def test_failing_phase_callback_never_stops_the_title_adder(self):
        actions = [self._action("t0.mp3")]
        open(os.path.join(self.dump, "genreTitleNameAdder.pyw"), "w").close()
        ran, logged = [], []
        ex = _exporter(self.src, self.lib, self.dump)
        ex._log = lambda msg, **k: logged.append(msg)
        ex._run_genre_title_name_adder = lambda: ran.append(True)

        def boom(_key):
            raise RuntimeError("GUI weg")

        stats = ex.execute(actions, copy_to_dump=True, phase_cb=boom)
        self.assertEqual(ran, [True])
        self.assertEqual(stats["dumped"], 1)
        self.assertTrue(any("phase_cb" in m and "GUI weg" in m for m in logged), logged)

    def test_execute_still_works_without_a_phase_callback(self):
        actions = [self._action("t0.mp3")]
        open(os.path.join(self.dump, "genreTitleNameAdder.pyw"), "w").close()
        stats, calls = self._run(actions, copy_to_dump=True)
        self.assertEqual(stats["dumped"], 1)
        self.assertEqual(calls[-1], (1, 1))


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class ExportPageFinalCountTests(unittest.TestCase):
    """Nach dem Export laeuft der Duplikat-Check ueber DENSELBEN Balken — mit
    seinem eigenen Zaehler (Library-Dateien). Als Endstand ("fertig") zaehlen
    die exportierten Tracks. Der Artist-Watcher laeuft seit 08.11.2026 nicht
    mehr nach dem Export."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from musicautomate.gui.pages.export_page import ExportPage
        self.page = ExportPage()
        self.page._start_discovery = lambda: None  # kein echter Verzeichnis-Scan
        self.events = []
        self.page.run_changed.connect(lambda *args: self.events.append(args))

    def tearDown(self):
        self.page.deleteLater()
        self.app.processEvents()

    def _finish(self):
        self.page._export_result = {"copied": 17, "dumped": 17, "deleted": 17}
        self.page._finalize_export()
        self.app.processEvents()
        _module, _status, current, total, state = self.events[-1]
        return current, total, state

    def test_done_state_shows_exported_tracks_after_dupe_check(self):
        page = self.page
        page._progress_reset(page._progress)
        page._on_export_progress(17, 17)
        page._on_dupe_progress(3000, 3000)   # Duplikat-Check: Library-Dateien
        self.assertEqual(self._finish(), (17, 17, "done"))

    def test_dupe_check_finishes_export_without_starting_the_watcher(self):
        from musicautomate.gui.widgets import workers
        page = self.page
        page._export_result = {"copied": 1}
        page._busy = True
        # Echte Funktion statt MagicMock auf der QThread-Klasse: PySide6 6.11
        # stuerzt ab (Access Violation), sobald ein Signal erstmals mit einer
        # Methode einer Instanz verbunden wird, deren Klasse einen MagicMock
        # traegt — ein Rueckfall, der den Worker doch baut, risse sonst die
        # ganze Suite mit, statt hier sauber durchzufallen.
        start = mock.Mock()
        with mock.patch.object(workers.ArtistActivityWorker, "start",
                               lambda worker, *args, **kwargs: start(*args, **kwargs)):
            page._on_dupes_finished({"duplicates": []})
        start.assert_not_called()
        self.assertFalse(page._busy)
        self.assertFalse(hasattr(page, "_activity_worker"))

    def _start_export(self):
        """Startet den Export ueber den echten Weg (_confirm_and_export) —
        Rueckfrage mit "Ja" beantwortet, ExportWorker ersetzt. Liefert den
        Fake-Worker, ueber dessen Signale der Test den Lauf steuert."""
        from musicautomate.gui.pages import export_page

        class _Signal:
            def __init__(self):
                self.slots = []

            def connect(self, slot):
                self.slots.append(slot)

            def emit(self, *args):
                for slot in list(self.slots):
                    slot(*args)

        class _Worker:
            def __init__(self, *args, **kwargs):
                self.log_message = _Signal()
                self.progress = _Signal()
                self.phase = _Signal()
                self.finished_result = _Signal()
                self.error = _Signal()

            def start(self):
                pass

            def isRunning(self):
                return False

        class _YesBox:
            Icon = export_page.QMessageBox.Icon
            ButtonRole = export_page.QMessageBox.ButtonRole

            def __init__(self, *args):
                self._buttons = []

            def addButton(self, text, role):
                self._buttons.append(text)
                return text

            def clickedButton(self):
                return self._buttons[0]  # "Ja"

            def __getattr__(self, name):  # setText/setIcon/exec/...
                return lambda *args, **kwargs: None

        action = {
            "filename": "A - One.mp3", "src": "src/A - One.mp3", "dst": "lib/A - One.mp3",
            "genre": "Techno", "target_dir": "lib", "target_dir_exists": True, "exists": False,
        }
        with mock.patch.object(export_page, "ExportWorker", _Worker), \
                mock.patch.object(export_page, "QMessageBox", _YesBox):
            self.page._confirm_and_export([action], copy_to_dump=False)
        return self.page._worker

    def test_export_worker_progress_feeds_the_final_count(self):
        worker = self._start_export()
        worker.progress.emit(17, 17)
        self.page._on_dupe_progress(3000, 3000)
        self.assertEqual(self._finish(), (17, 17, "done"))

    # --- Phasen ausserhalb des Export-Zaehlers (10.11.2026) -----------------

    def _settle(self):
        for _ in range(3):
            self.app.processEvents()

    def test_dupe_check_label_stays_visible_next_to_its_counter(self):
        """Der Duplikat-Check zaehlt Library-Dateien ueber denselben Balken.
        Sein Statustext trug den Zaehler ('Checking Duplicates... 57/2300')
        und wurde deshalb von der Zaehler-Regel ausgeblendet — sichtbar blieb
        eine nackte Zahl, die nach Export-Tracks aussah."""
        page = self.page
        page._progress_reset(page._progress)
        page._on_export_progress(17, 17)
        with mock.patch("musicautomate.gui.pages.export_page.DuplicateCheckWorker"):
            page._on_finished({"copied": 17})
        page._on_dupe_progress(57, 2300)
        self._settle()
        self.assertEqual(page._hero.stat.text(), "57 / 2300")
        self.assertEqual(page._status.text(), "Checking Duplicates...")
        self.assertFalse(page._status.isHidden())
        _module, status, current, total, state = self.events[-1]
        self.assertEqual((status, current, total, state),
                         ("Checking Duplicates...", 57, 2300, "running"))

    def test_title_adder_phase_replaces_the_full_counter(self):
        page = self.page
        page._progress_reset(page._progress)
        page._on_export_progress(17, 17)
        self._settle()
        self.assertEqual(page._hero.stat.text(), "17 / 17")
        page._on_export_phase("title_adder")
        self._settle()
        self.assertEqual(page._hero.stat.text(), "…")
        self.assertIn("genreTitleNameAdder", page._status.text())
        self.assertFalse(page._status.isHidden())
        # Der Endstand bleibt der Export.
        page._on_dupe_progress(3000, 3000)
        self.assertEqual(self._finish(), (17, 17, "done"))

    def test_export_worker_phase_signal_reaches_the_page(self):
        worker = self._start_export()
        worker.progress.emit(17, 17)
        worker.phase.emit("title_adder")
        self._settle()
        self.assertEqual(self.page._hero.stat.text(), "…")

    def test_export_worker_forwards_the_phase_of_the_exporter(self):
        from musicautomate.gui.widgets.workers import ExportWorker

        class _Exporter:
            _log = None

            def execute(self, actions, progress_cb=None, phase_cb=None, **kwargs):
                phase_cb("title_adder")
                return {}

        worker = ExportWorker([], exporter=_Exporter())
        seen = []
        worker.phase.connect(seen.append)
        worker._do_work()
        self.assertEqual(seen, ["title_adder"])

    def test_next_export_does_not_inherit_the_previous_count(self):
        worker = self._start_export()
        worker.progress.emit(17, 17)
        self._finish()
        self._start_export()              # zweiter Export, meldet keinen Fortschritt
        self.page._on_dupe_progress(3000, 3000)
        current, total, state = self._finish()
        self.assertNotEqual((current, total), (17, 17))
        self.assertEqual(state, "done")


if __name__ == "__main__":
    unittest.main()
