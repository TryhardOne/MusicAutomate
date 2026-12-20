"""Vorhoer-Player: dateigenau freigeben statt pauschal beim Lauf-Start.

Anlass (21.11.2026): Der Player wurde unterbrochen bzw. geschlossen, sobald
Tracks verarbeitet wurden - auch wenn diese schon verarbeitet waren und es
keinen Grund gab, den Player zu schliessen.

Root-Cause (musicautomate/gui/pages/base_page.py, _set_run_state, Stand vor
dem Umbau): beim START jedes Laufs einer dateiveraendernden Page rief die
BasePage pauschal preview_player.release_file() — egal, welcher Track geladen
war und ob der Lauf ihn ueberhaupt anfasst — und _open_file sperrte das
Vorhoeren fuer die ganze Laufdauer. Der Export schloss den Player sogar schon
fuer die rein lesende Kriterien-Pruefung.

Neu: eine Datei wird genau dann freigegeben, wenn SIE umbenannt, ersetzt oder
geloescht wird (preview_player.claim_files). Der Rest spielt weiter und laesst
sich auch waehrend eines Laufs vorhoeren. Der Schutz aus dem Review 01.11.2026
(eine geladene Datei ist unter Windows gesperrt: WinError 32; der Export
konnte eine geladene Quelle nicht loeschen -> Track doppelt) haengt jetzt an
den dateigenauen Sperren:
  * Export: der eingefrorene Plan wird VOR dem Start beansprucht.
  * Genre / Cover / MP3Gain: der Core meldet die Datei unmittelbar vor
    rename / replace / delete an (core.file_claim, ueber die Worker).

Lauf: QT_QPA_PLATFORM=offscreen py -m pytest tests/test_preview_player_claims.py -q
"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import threading
import time
import unittest
from unittest import mock

try:
    from PySide6.QtMultimedia import QMediaPlayer
    from PySide6.QtWidgets import QApplication
    _QT_OK = True
except Exception:
    _QT_OK = False

from tests.test_preview_player import _Base


def _spin(app, thread, timeout=5.0):
    """Event-Loop drehen, bis der Thread fertig ist (queued Signale zustellen)."""
    deadline = time.monotonic() + timeout
    while thread.is_alive() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.005)
    app.processEvents()


@unittest.skipUnless(_QT_OK, "PySide6/QtMultimedia nicht verfuegbar")
class ClaimFilesTests(_Base):
    def setUp(self):
        super().setUp()
        self.player = self._player()
        self.pp.set_active_player(self.player)
        self.addCleanup(self.pp.unlock_paths, [self.a, self.b, self.c] * 4)

    def test_claim_of_another_file_keeps_the_player_running(self):
        self.player.play(self.a)
        self.pp.claim_files([self.b, self.c])
        self.assertEqual(self.player.current_path(), self.a)
        self.assertTrue(self.player.is_playing())
        self.assertFalse(self.player.isHidden())
        self.assertTrue(self.pp.is_locked(self.b))
        self.assertFalse(self.pp.is_locked(self.a))
        self.pp.unlock_paths([self.b, self.c])
        self.assertFalse(self.pp.is_locked(self.b))

    def test_claim_of_the_loaded_file_releases_and_locks_it(self):
        self.player.play(self.a)
        self.pp.claim_files([self.a, self.b])
        self.assertEqual(self.player.current_path(), "")
        self.assertTrue(self.player.isHidden())
        self.assertEqual(self.fake.source.toLocalFile(), "")
        self.assertTrue(self.pp.is_locked(self.a))
        self.assertFalse(self.pp.preview_file(self.a), "beanspruchte Datei wieder geladen")
        self.pp.unlock_paths([self.a, self.b])
        self.assertTrue(self.pp.preview_file(self.a))

    def test_claim_without_player_only_locks(self):
        self.pp.set_active_player(None)
        self.pp.claim_files([self.a])
        self.assertTrue(self.pp.is_locked(self.a))

    def test_locks_are_counted(self):
        # Lauf einer Page und Papierkorb einer anderen sperren dieselbe Datei:
        # das erste unlock darf die Sperre des anderen nicht mit aufheben.
        self.pp.lock_paths([self.a])
        self.pp.claim_files([self.a])
        self.pp.unlock_paths([self.a])
        self.assertTrue(self.pp.is_locked(self.a))
        self.pp.unlock_paths([self.a])
        self.assertFalse(self.pp.is_locked(self.a))
        self.pp.unlock_paths([self.a])   # ein unlock zu viel schadet nicht
        self.assertFalse(self.pp.is_locked(self.a))

    def test_next_skips_a_claimed_file(self):
        # Bis 01.12.2026 lief das ueber das automatische Weiterspielen am
        # Track-Ende; das gibt es nicht mehr, Weiter von Hand ueberspringt
        # eine beanspruchte Datei weiterhin.
        self.player.play(self.a, [self.a, self.b, self.c])
        self.pp.claim_files([self.b])
        self.assertTrue(self.player.next_track())
        self.assertEqual(self.player.current_path(), self.c)

    def test_end_of_media_stays_on_the_track_even_with_a_free_next_file(self):
        self.player.play(self.a, [self.a, self.b, self.c])
        self.fake.mediaStatusChanged.emit(QMediaPlayer.MediaStatus.EndOfMedia)
        self.assertEqual(self.player.current_path(), self.a)
        self.assertEqual(self.player._held_paths(), [self.a])

    def test_load_refuses_a_file_claimed_in_the_meantime(self):
        # play() prueft die Sperre frueh; zwischen dieser Pruefung und dem
        # Oeffnen kann ein Worker die Datei beanspruchen — _load prueft unter
        # demselben Lock wie claim_files noch einmal.
        self.player.play(self.a)
        self.pp.lock_paths([self.b])
        self.assertFalse(self.player._load(self.b))
        self.assertEqual(self.player.current_path(), self.a)
        self.assertEqual(self.player._held_paths(), [self.a])

    def test_a_file_being_opened_already_counts_as_held(self):
        self.player.play(self.a)
        seen = []
        real = self.fake.setSource

        def spy(url):
            seen.append(list(self.player._held_paths()))
            real(url)

        self.fake.setSource = spy
        self.player.play(self.b)
        self.assertEqual(seen, [[self.a, self.b]])
        self.assertEqual(self.player._held_paths(), [self.b])

    def test_file_claim_bridges_to_claim_and_unlock(self):
        self.player.play(self.a)
        cancel = lambda: False
        claim = self.pp.FileClaim(cancel)
        with mock.patch.object(self.pp, "claim_files", wraps=self.pp.claim_files) as claimed:
            claim.acquire([self.a])
        claimed.assert_called_once()
        self.assertEqual(claimed.call_args.args, ([self.a], cancel))
        self.assertEqual(self.player.current_path(), "")
        self.assertTrue(self.pp.is_locked(self.a))
        claim.release([self.a])
        self.assertFalse(self.pp.is_locked(self.a))

    def test_abandon_drops_what_a_killed_worker_still_held(self):
        # Review 21.11.2026: ein per terminate() beendeter Worker fuehrt sein
        # finally nicht mehr aus — ohne abandon() blieben seine Sperren bis
        # zum App-Ende stehen (Track kommentarlos nicht mehr vorhoerbar).
        claim = self.pp.FileClaim()
        self.pp.lock_paths([self.b])          # fremde Sperre (z. B. Papierkorb)
        claim.acquire([self.a, self.b])
        claim.acquire([self.c])
        claim.release([self.c])               # regulaer abgemeldet
        claim.abandon()
        self.assertFalse(self.pp.is_locked(self.a))
        self.assertFalse(self.pp.is_locked(self.c))
        self.assertTrue(self.pp.is_locked(self.b), "fremde Sperre mit aufgehoben")
        claim.abandon()                       # zweimal schadet nicht
        self.assertTrue(self.pp.is_locked(self.b))
        self.pp.unlock_paths([self.b])


@unittest.skipUnless(_QT_OK, "PySide6/QtMultimedia nicht verfuegbar")
class ClaimFromWorkerThreadTests(_Base):
    """claim_files aus einem Worker-Thread: freigegeben wird im GUI-Thread
    (QMediaPlayer gehoert ihm), der Worker wartet darauf."""

    def setUp(self):
        super().setUp()
        self.player = self._player()
        self.pp.set_active_player(self.player)
        self.addCleanup(self.pp.unlock_paths, [self.a, self.b, self.c] * 4)
        self.released_on = []
        real = self.player.release

        def spy(path=None):
            self.released_on.append(threading.get_ident())
            return real(path)

        self.player.release = spy

    def _worker(self, *args, **kwargs):
        state = {}

        def run():
            self.pp.claim_files(*args, **kwargs)
            # Was der Worker direkt nach dem Anmelden sieht:
            state["path_after_claim"] = self.player.current_path()

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        return thread, state

    def test_loaded_file_is_released_on_the_gui_thread_before_the_worker_goes_on(self):
        self.player.play(self.a)
        thread, state = self._worker([self.a])
        _spin(self.app, thread)
        self.assertFalse(thread.is_alive())
        self.assertEqual(self.released_on, [threading.get_ident()], "nicht im GUI-Thread freigegeben")
        self.assertEqual(state["path_after_claim"], "", "Worker lief weiter, bevor die Datei frei war")
        self.assertTrue(self.pp.is_locked(self.a))

    def test_other_files_need_no_round_trip_to_the_gui_thread(self):
        # Der Normalfall (die Datei laeuft nicht): kein Warten, kein Event-Loop.
        self.player.play(self.a)
        thread, _state = self._worker([self.b])
        thread.join(2.0)
        self.assertFalse(thread.is_alive())
        self.assertEqual(self.released_on, [])
        self.assertEqual(self.player.current_path(), self.a)
        self.assertTrue(self.pp.is_locked(self.b))

    def test_cancel_ends_the_wait_at_once(self):
        # stop_workers: cancel(), dann wartet der GUI-Thread auf den Worker —
        # der darf dann nicht seinerseits auf den GUI-Thread warten.
        self.player.play(self.a)
        started = time.monotonic()
        thread, _state = self._worker([self.a], cancel_check=lambda: True)
        thread.join(1.5)                      # KEIN processEvents: GUI "blockiert"
        self.assertFalse(thread.is_alive())
        self.assertLess(time.monotonic() - started, 1.5)
        self.assertTrue(self.pp.is_locked(self.a), "Sperre muss trotzdem stehen")
        self.app.processEvents()              # die Freigabe kommt nachtraeglich an

    def test_wait_is_bounded_when_the_gui_thread_never_answers(self):
        self.player.play(self.a)
        with mock.patch.object(self.pp, "CLAIM_TIMEOUT_S", 0.15):
            thread, _state = self._worker([self.a])
            thread.join(2.0)                  # KEIN processEvents
        self.assertFalse(thread.is_alive())
        self.app.processEvents()

    def test_timeout_stays_below_the_graceful_worker_wait(self):
        from musicautomate.gui.widgets.workers import WorkerBase
        self.assertLess(self.pp.CLAIM_TIMEOUT_S * 1000, WorkerBase.graceful_wait_ms)


@unittest.skipUnless(_QT_OK, "PySide6/QtMultimedia nicht verfuegbar")
class PageRunTests(_Base):
    """BasePage: Lauf-Start laesst den Player in Ruhe, Vorhoeren geht auch im
    Lauf, nur beanspruchte Dateien sind gesperrt."""

    def setUp(self):
        super().setUp()
        from musicautomate.gui.pages.base_page import BasePage
        self.BasePage = BasePage
        self.player = self._player()
        self.pp.set_active_player(self.player)
        self.addCleanup(self.pp.unlock_paths, [self.a, self.b, self.c] * 4)
        self.page = BasePage()            # PREVIEW_DURING_RUN False = Datei-Page
        self.addCleanup(self.page.deleteLater)
        self.alerts = []
        self.page._log_alert = self.alerts.append

    def _external_spy(self):
        """BasePage._open_file_external als echte Funktion patchen; die Aufrufe
        landen im zurueckgegebenen Mock. Kein MagicMock auf der Klasse: PySide6
        6.11 stuerzt ab (Access Violation), sobald ein Signal erstmals mit einer
        Methode einer Instanz verbunden wird, deren Klasse einen MagicMock traegt."""
        ext = mock.Mock()
        patcher = mock.patch.object(self.BasePage, "_open_file_external",
                                    staticmethod(lambda filepath: ext(filepath)))
        return patcher, ext

    def test_run_start_keeps_the_player(self):
        self.player.play(self.a)
        self.page._set_run_state("running", 0, 0)
        self.assertEqual(self.player.current_path(), self.a)
        self.assertTrue(self.player.is_playing())
        self.page._set_run_state("running", 3, 10)
        self.page._set_run_state("done", 10, 10)
        self.assertEqual(self.player.current_path(), self.a)

    def test_preview_works_during_a_run(self):
        self.page._is_busy = lambda: True
        self.pp.set_run_guard(lambda: True)
        patcher, ext = self._external_spy()
        with patcher:
            self.page._open_file(self.a)
            ext.assert_not_called()
        self.assertEqual(self.player.current_path(), self.a)
        self.assertEqual(self.alerts, [])

    def test_a_file_the_run_is_working_on_cannot_be_previewed(self):
        self.pp.claim_files([self.a])
        for busy, guard in ((True, False), (False, True)):
            with self.subTest(busy=busy, guard=guard):
                self.alerts.clear()
                self.page._is_busy = lambda: busy
                self.pp.set_run_guard(lambda: guard)
                patcher, ext = self._external_spy()
                with patcher:
                    self.page._open_file(self.a)
                    ext.assert_not_called()   # auch kein externer Player: gleiche Sperre
                self.assertEqual(self.player.current_path(), "")
                self.assertEqual(len(self.alerts), 1)
                self.assertIn("Artist - Alpha.mp3", self.alerts[0])

    def test_a_file_being_renamed_is_refused_without_a_message(self):
        # Rename/Papierkorb sperren nur fuer einen Augenblick — kein Alert.
        self.pp.lock_paths([self.a])
        patcher, ext = self._external_spy()
        with patcher:
            self.page._open_file(self.a)
            ext.assert_not_called()
        self.assertEqual(self.player.current_path(), "")
        self.assertEqual(self.alerts, [])

    def test_run_claims_release_the_loaded_file_and_end_with_the_run(self):
        self.player.play(self.a)
        self.page._claim_run_files([self.a, self.b])
        self.assertEqual(self.player.current_path(), "")
        self.page._set_run_state("running", 0, 0)
        self.page._set_run_state("running", 1, 2)
        self.assertTrue(self.pp.is_locked(self.a))
        self.assertTrue(self.pp.is_locked(self.b))
        self.page._set_run_state("done", 2, 2)
        self.assertFalse(self.pp.is_locked(self.a))
        self.assertFalse(self.pp.is_locked(self.b))

    def test_run_claims_leave_other_files_playing(self):
        self.player.play(self.c)
        self.page._claim_run_files([self.a, self.b])
        self.assertEqual(self.player.current_path(), self.c)
        self.assertTrue(self.player.is_playing())

    def test_aborted_run_and_page_teardown_drop_the_claims(self):
        for end in ("stopped", "idle", "teardown"):
            with self.subTest(end=end):
                self.page._claim_run_files([self.a])
                self.page._set_run_state("running", 0, 0)
                if end == "teardown":
                    self.page.stop_workers()
                else:
                    self.page._set_run_state(end, 0, 0)
                self.assertFalse(self.pp.is_locked(self.a))


@unittest.skipUnless(_QT_OK, "PySide6/QtMultimedia nicht verfuegbar")
class TeardownTests(_Base):
    """Abbau laufender Worker (Sprachwechsel): keine haengenden Sperren, keine
    Datei-Operation gegen eine noch geladene Datei."""

    def setUp(self):
        super().setUp()
        self.player = self._player()
        self.pp.set_active_player(self.player)
        self.addCleanup(self.pp.unlock_paths, [self.a, self.b, self.c] * 4)

    def test_stop_workers_abandons_the_claims_of_a_terminated_worker(self):
        from PySide6.QtCore import QThread
        from musicautomate.gui.pages.base_page import BasePage

        class _StuckWorker(QThread):
            """Laeuft "ewig" in einer angemeldeten Operation (ffmpeg/mp3gain):
            cancel() greift nicht, stop_workers muss terminieren."""
            graceful_wait_ms = 1

            def __init__(inner):
                super().__init__()
                inner._claim = self.pp.FileClaim()
                inner._claim.acquire([self.a])
                inner.terminated = False

            def isRunning(inner):
                return not inner.terminated

            def cancel(inner):
                pass

            def wait(inner, *_args):
                return inner.terminated

            def terminate(inner):
                inner.terminated = True

        page = BasePage()
        self.addCleanup(page.deleteLater)
        page._worker = worker = _StuckWorker()
        self.assertTrue(self.pp.is_locked(self.a))
        page.stop_workers()
        self.assertTrue(worker.terminated)
        self.assertFalse(self.pp.is_locked(self.a))

    def test_workers_keep_their_claim_for_the_teardown(self):
        from musicautomate.gui.widgets.workers import WorkerBase
        worker = WorkerBase()
        self.assertIsNone(worker._claim)
        claim = worker._file_claim()
        self.assertIs(worker._claim, claim)

    def _window(self, running):
        from musicautomate.gui.main_window import MainWindow

        class _Page:
            PREVIEW_DURING_RUN = False
            _run_state = "running" if running else "idle"

        win = MainWindow.__new__(MainWindow)
        win._pages = {0: _Page()}
        win._preview_player = self.player
        return MainWindow, win

    def test_language_switch_releases_the_player_while_a_run_changes_files(self):
        # stop_workers wartet im GUI-Thread auf die Worker: in dieser Zeit
        # bekaeme keiner mehr eine Freigabe (claim_files gibt nach Abbruch
        # auf) und arbeitete gegen die noch geladene Datei.
        self.player.play(self.a)
        MainWindow, win = self._window(running=True)
        MainWindow._release_preview_before_stopping_runs(win)
        self.assertEqual(self.player.current_path(), "")

    def test_language_switch_without_a_run_keeps_the_playback(self):
        self.player.play(self.a)
        MainWindow, win = self._window(running=False)
        MainWindow._release_preview_before_stopping_runs(win)
        self.assertEqual(self.player.current_path(), self.a)

    def test_language_switch_releases_before_it_stops_the_workers(self):
        import inspect
        from musicautomate.gui.main_window import MainWindow
        source = inspect.getsource(MainWindow._on_language_changed)
        release = source.index("self._release_preview_before_stopping_runs()")
        self.assertLess(release, source.index("page.stop_workers()"))


@unittest.skipUnless(_QT_OK, "PySide6/QtMultimedia nicht verfuegbar")
class ExportClaimsTests(_Base):
    """Export: der Precheck liest nur (Player bleibt), der Export beansprucht
    genau die Quellen, die er loescht."""

    def setUp(self):
        super().setUp()
        from musicautomate.core import i18n
        from musicautomate.gui.pages import export_page
        self.export_page = export_page
        self.cfg = {"music_dir": self._tmp.name, "export_copy_to_dump": False}
        self.criteria_workers = []

        class _CriteriaWorker:
            def __init__(inner, criteria, copy_to_dump, exporter, parent=None):
                inner.progress = mock.Mock()
                inner.finished_result = mock.Mock()
                inner.error = mock.Mock()
                self.criteria_workers.append(inner)

            def start(inner):
                pass

            def isRunning(inner):
                return False

            def _is_cancelled(inner):
                return False

        for p in (
            mock.patch.object(export_page, "Config", return_value=self.cfg),
            mock.patch.object(export_page, "ExportCriteriaWorker", _CriteriaWorker),
            mock.patch.object(export_page, "ExportWorker"),
            mock.patch.object(i18n, "_current_language", "de"),
        ):
            started = p.start()
            self.addCleanup(p.stop)
            if p.attribute == "ExportWorker":
                self.export_worker_cls = started
        self.export_worker_cls.return_value.isRunning.return_value = False
        self.player = self._player()
        self.pp.set_active_player(self.player)
        self.addCleanup(self.pp.unlock_paths, [self.a, self.b, self.c] * 4)
        self.page = export_page.ExportPage()
        self.page._start_discovery = lambda: None
        self.page._dirty = False
        self.addCleanup(self._teardown)
        self.actions = [self._action(self.a), self._action(self.b)]
        self.page._populate_from_payload({"planned": list(self.actions), "errors": []})

    def _teardown(self):
        self.page.deleteLater()
        self.app.processEvents()

    @staticmethod
    def _action(src):
        name = os.path.basename(src)
        return {
            "filename": name, "genre": "Techno", "src": src,
            "target_dir": "L:/Library/Techno", "dst": "L:/Library/Techno/" + name,
            "exists": False, "target_dir_exists": True,
        }

    def test_criteria_check_leaves_the_player_alone(self):
        # Die Pruefung liest nur Tags und Cover — bis 21.11.2026 schloss schon
        # ihr Start den Player, auch wenn danach gar nichts exportiert wurde.
        self.player.play(self.a)
        self.page._execute()
        self.assertEqual(len(self.criteria_workers), 1)
        self.assertEqual(self.player.current_path(), self.a)
        self.assertFalse(self.pp.is_locked(self.a))

    def test_export_claims_the_planned_sources_before_the_worker_starts(self):
        self.player.play(self.a)
        seen = {}
        worker = self.export_worker_cls.return_value
        worker.start.side_effect = lambda: seen.update(
            loaded=self.player.current_path(),
            locked=[self.pp.is_locked(p) for p in (self.a, self.b, self.c)],
        )
        self.page._start_export(self.actions, False, set(), None, None)
        worker.start.assert_called_once()
        self.assertEqual(seen["loaded"], "", "Quelle beim Start noch im Player -> nicht loeschbar")
        self.assertEqual(seen["locked"], [True, True, False])

    def test_a_track_outside_the_plan_keeps_playing_through_the_export(self):
        self.player.play(self.c)
        self.page._start_export(self.actions, False, set(), None, None)
        self.assertEqual(self.player.current_path(), self.c)
        self.assertTrue(self.player.is_playing())

    def test_skipped_conflicts_are_not_claimed(self):
        # Geskippte Dateien bleiben unveraendert in der Quelle liegen.
        self.player.play(self.b)
        self.page._start_export(self.actions, False, {os.path.basename(self.b)}, None, None)
        self.assertEqual(self.player.current_path(), self.b)
        self.assertFalse(self.pp.is_locked(self.b))
        self.assertTrue(self.pp.is_locked(self.a))

    def test_claims_end_with_the_export(self):
        for ending in ("finalize", "error"):
            with self.subTest(ending=ending):
                self.page._start_export(self.actions, False, set(), None, None)
                self.assertTrue(self.pp.is_locked(self.a))
                if ending == "finalize":
                    self.page._export_result = {}
                    self.page._finalize_export()
                else:
                    self.page._on_error("Laufwerk weg")
                self.assertFalse(self.pp.is_locked(self.a))
                self.assertFalse(self.pp.is_locked(self.b))
                self.page._populate_from_payload({"planned": list(self.actions), "errors": []})


if __name__ == "__main__":
    unittest.main()
