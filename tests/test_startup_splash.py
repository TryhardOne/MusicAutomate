"""Startbildschirm mit Ladeanimation + Startsequenz (gui/startup.py, 18.10.2026).

Das Hauptfenster erscheint erst fertig gebaut (siehe tests/test_startup_ready.py);
damit der Nutzer in der Zwischenzeit nicht ins Leere schaut, zeigt run_app sofort
einen framelosen Splash mit Spinner und Statuszeile. StartupSequence laedt die
schweren Module im Thread vor, baut das Fenster, ruft prepare_for_show() +
before_show() + showMaximized() und schliesst den Splash erst danach.

Lauf: QT_QPA_PLATFORM=offscreen python -m pytest tests/test_startup_splash.py
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pathlib
import tempfile
import unittest
from unittest import mock

from musicautomate.core import config as config_mod

try:
    from PySide6.QtCore import QCoreApplication, QEvent, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMainWindow
    _QT_OK = True
except Exception:
    _QT_OK = False


def _wait_until(predicate, timeout_ms: int = 5000) -> bool:
    """Events verarbeiten und dem Vorlade-Thread Luft lassen.

    NICHT QTest.qWait: das haelt den GIL waehrend des Wartens, der
    Import-Thread der StartupSequence kommt dann praktisch nicht voran (ein
    400-ms-Import war nach 20 s noch nicht fertig, 18.10.2026). time.sleep gibt
    den GIL frei — so wie app.exec() in der echten App."""
    import time
    deadline = time.monotonic() + timeout_ms / 1000.0
    while True:
        QCoreApplication.processEvents()
        if predicate():
            return True
        if time.monotonic() >= deadline:
            return predicate()
        time.sleep(0.005)


if _QT_OK:
    class _FakeWindow(QMainWindow):
        """Hauptfenster-Attrappe: zeichnet die Reihenfolge der Schritte auf."""

        def __init__(self):
            super().__init__()
            self.calls: list[str] = []
            self.paints = 0

        def prepare_for_show(self):
            self.calls.append("prepare")

        def showMaximized(self):
            self.calls.append("show")
            self.show()

        def paintEvent(self, event):
            self.paints += 1
            super().paintEvent(event)

    class _NeverPaintedWindow(_FakeWindow):
        """Bleibt unsichtbar: kein Paint-Event — nur der Fallback-Timer kann
        den Splash schliessen."""

        def showMaximized(self):
            self.calls.append("show")


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class _Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _splash(self, icon_path=None):
        from musicautomate.gui.startup import StartupSplash
        splash = StartupSplash(icon_path)
        self.addCleanup(self._dispose_widget, splash)
        return splash

    @staticmethod
    def _dispose_widget(widget):
        try:
            widget.close()
            widget.deleteLater()
        except RuntimeError:
            return  # C++-Objekt schon weg (Sequenz hat deleteLater gerufen)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


class SplashTests(_Base):
    def test_is_frameless_splash_window_without_stays_on_top(self):
        """Wie QSplashScreen: kein StaysOnTop — beim Kaltstart soll ein
        Alt-Tab zu einer anderen App die Karte verdecken koennen."""
        splash = self._splash()
        self.assertTrue(splash.isWindow())
        flags = splash.windowFlags()
        self.assertTrue(flags & Qt.WindowType.FramelessWindowHint)
        self.assertFalse(flags & Qt.WindowType.WindowStaysOnTopHint)
        self.assertEqual(flags & Qt.WindowType.WindowType_Mask, Qt.WindowType.SplashScreen)

    def test_animation_runs_only_while_visible(self):
        splash = self._splash()
        self.assertFalse(splash.is_animating())
        splash.show()
        self.assertTrue(splash.is_animating())
        a1 = splash.angle()
        QTest.qWait(120)
        self.assertNotEqual(splash.angle(), a1, "Spinner-Winkel muss mit der Zeit laufen")
        splash.hide()
        self.assertFalse(splash.is_animating())

    def test_paints_with_and_without_icon(self):
        from musicautomate.app import _ICON_PATH
        for icon in (None, _ICON_PATH):
            with self.subTest(icon=bool(icon)):
                splash = self._splash(icon)
                splash.set_status("Module werden geladen...")
                pm = splash.grab()  # laeuft durch paintEvent
                self.assertFalse(pm.isNull())
                self.assertEqual((pm.width(), pm.height()),
                                 (splash.width(), splash.height()))

    def test_status_roundtrip(self):
        splash = self._splash()
        splash.set_status("Fenster wird geöffnet...")
        self.assertEqual(splash.status(), "Fenster wird geöffnet...")
        splash.set_status(None)
        self.assertEqual(splash.status(), "")


class SequenceTests(_Base):
    def _sequence(self, factory=_FakeWindow if _QT_OK else None, preload=("json",), before_show=None):
        from musicautomate.gui.startup import StartupSequence
        splash = self._splash()
        seq = StartupSequence(splash, factory, before_show=before_show, preload=preload)
        self.addCleanup(lambda: seq.window is not None and self._dispose_widget(seq.window))
        return seq, splash

    def test_splash_is_visible_before_the_window_exists(self):
        seq, splash = self._sequence()
        seq.start()
        self.assertTrue(splash.isVisible())
        self.assertIsNone(seq.window, "Fenster entsteht erst im Event-Loop")
        self.assertIn(splash.status(), ("Oberfläche wird aufgebaut...",))

    def test_runs_prepare_before_show_then_shows_and_closes_splash(self):
        """Reihenfolge prepare -> before_show -> show; der Splash schliesst erst,
        wenn das Hauptfenster seinen ersten Frame gemalt hat (Paint-Pfad —
        der Fallback-Timer ist hier so gross, dass er nicht helfen kann)."""
        from musicautomate.gui.startup import StartupSequence
        order = []
        seq, splash = self._sequence(before_show=lambda w: w.calls.append("before_show"))
        seq.finished.connect(lambda: order.append(
            ("finished", seq.window.paints > 0, splash.isVisible())))
        with mock.patch.object(StartupSequence, "FIRST_PAINT_TIMEOUT_MS", 60_000):
            seq.start()
            self.assertTrue(_wait_until(lambda: bool(order)))
        self.assertEqual(order, [("finished", True, False)],
                         "finished erst nach dem ersten Paint, Splash dann schon zu")
        self.assertIsNone(seq.error)
        self.assertEqual(seq.window.calls, ["prepare", "before_show", "show"])
        self.assertTrue(seq.window.isVisible())
        self.assertEqual(seq.preload_errors, {})

    def test_fallback_timer_closes_splash_when_no_paint_arrives(self):
        from musicautomate.gui.startup import StartupSequence
        order = []
        seq, splash = self._sequence(factory=_NeverPaintedWindow)
        seq.finished.connect(lambda: order.append("finished"))
        with mock.patch.object(StartupSequence, "FIRST_PAINT_TIMEOUT_MS", 50):
            seq.start()
            self.assertTrue(_wait_until(lambda: order == ["finished"], 3000))
        self.assertEqual(seq.window.paints, 0)
        self.assertFalse(splash.isVisible())
        self.assertIsNone(seq.error)

    def test_slow_preload_shows_module_status_and_delays_the_window(self):
        """Vorladen langsamer als der Fensteraufbau (Kaltstart): Status wechselt
        nach der Schonfrist auf 'Module werden geladen...', das Fenster kommt
        erst, wenn der Thread fertig ist."""
        import threading
        gate = threading.Event()
        seq, splash = self._sequence()
        seq._run_preload = lambda: gate.wait(5)   # Event.wait gibt den GIL frei
        seen = []
        original = splash.set_status

        def record(text):
            if not seen or seen[-1] != text:
                seen.append(text)
            original(text)
        splash.set_status = record
        seq.start()
        self.assertTrue(_wait_until(lambda: "Module werden geladen..." in seen, 3000))
        self.assertIsNotNone(seq.window)
        self.assertFalse(seq.window.isVisible(), "Fenster wartet auf das Vorladen")
        self.assertTrue(splash.isVisible())
        gate.set()
        self.assertTrue(_wait_until(lambda: seq.window.isVisible(), 3000))
        self.assertEqual(seen, ["Oberfläche wird aufgebaut...",
                                "Module werden geladen...",
                                "Fenster wird geöffnet..."])

    def test_status_progression(self):
        seq, splash = self._sequence()
        seen = []
        original = splash.set_status

        def record(text):
            if not seen or seen[-1] != text:
                seen.append(text)
            original(text)
        splash.set_status = record
        seq.start()
        self.assertTrue(_wait_until(lambda: seq.window is not None and seq.window.isVisible()))
        self.assertEqual(seen[0], "Oberfläche wird aufgebaut...")
        self.assertEqual(seen[-1], "Fenster wird geöffnet...")

    def test_preload_failure_is_logged_but_does_not_block_startup(self):
        seq, splash = self._sequence(preload=("musicautomate.gibt_es_nicht_xyz", "json"))
        with self.assertLogs("musicautomate.gui.startup", level="WARNING") as logs:
            seq.start()
            self.assertTrue(_wait_until(lambda: seq.window is not None and seq.window.isVisible()))
        self.assertIsNone(seq.error)
        self.assertIn("musicautomate.gibt_es_nicht_xyz", seq.preload_errors)
        self.assertTrue(any("gibt_es_nicht_xyz" in line for line in logs.output))

    def test_window_factory_error_is_stored_and_splash_closed(self):
        def boom():
            raise ImportError("kaputtes Paket")
        seq, splash = self._sequence(factory=boom)
        with mock.patch.object(QApplication, "quit") as quit_:
            seq.start()
            self.assertTrue(_wait_until(lambda: seq.error is not None, 3000))
            self.assertTrue(quit_.called, "Event-Loop muss verlassen werden, damit run_app werfen kann")
        self.assertIsInstance(seq.error, ImportError)
        self.assertIsNone(seq.window)
        self.assertFalse(splash.isVisible())

    def test_prepare_error_is_stored(self):
        class Broken(_FakeWindow):
            def prepare_for_show(self):
                raise RuntimeError("Seite kaputt")
        seq, splash = self._sequence(factory=Broken)
        with mock.patch.object(QApplication, "quit") as quit_:
            seq.start()
            self.assertTrue(_wait_until(lambda: seq.error is not None, 3000))
            self.assertTrue(quit_.called)
        self.assertIsInstance(seq.error, RuntimeError)
        self.assertFalse(seq.window.isVisible())
        self.assertFalse(splash.isVisible())


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class RealMainWindowSequenceTests(unittest.TestCase):
    """Echte MainWindow + echter Vorlade-Plan (startup_plan) in isolierter Config."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        for p in (
            mock.patch.object(config_mod, "CONFIG_FILE", pathlib.Path(self._tmp.name) / "config.json"),
            mock.patch.object(config_mod, "_keyring", return_value=None),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self._reset_singleton)
        self._reset_singleton()
        self.addCleanup(self.app.setStyleSheet, "")
        cfg = config_mod.Config()
        for key in ("music_dir", "library_dir", "dump_dir"):
            path = pathlib.Path(self._tmp.name) / key
            path.mkdir(exist_ok=True)
            cfg[key] = str(path)
        from musicautomate.gui import styles
        self.app.setStyleSheet(styles.themed_stylesheet())

    @staticmethod
    def _reset_singleton():
        config_mod.Config._instance = None
        config_mod.Config._data = {}

    @staticmethod
    def _dispose(w):
        from musicautomate.core import i18n
        try:
            for page in list(w._pages.values()):
                if hasattr(page, "stop_workers"):
                    page.stop_workers()
            try:
                i18n.signals.language_changed.disconnect(w._on_language_changed)
            except (RuntimeError, TypeError):
                pass
        finally:
            QCoreApplication.processEvents()
            w.close()
            w.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_sequence_shows_main_window_with_first_page_built(self):
        from musicautomate.gui.main_window import MainWindow
        from musicautomate.gui.startup import StartupSequence, StartupSplash, startup_plan
        splash = StartupSplash()
        self.addCleanup(lambda: (splash.close(), splash.deleteLater()))
        before = []
        done = []
        # Wie run_app: Vorladen der Startseite (Standard seit 12.11.2026: der
        # Extended Finder, Page-Index 5). Das Aufwaermen der uebrigen Seiten
        # bleibt hier aus — es liefe in andere Tests hinein
        # (tests/test_startup_warmup.py deckt es ab).
        preload, _warmup = startup_plan()
        self.assertIn("musicautomate.core.spotify_playlist", preload)
        self.assertNotIn("musicautomate.core.spotify_session", preload,
                         "der Splash wartet nicht auf spotipy")
        seq = StartupSequence(
            splash, MainWindow,
            before_show=lambda w: before.append(w.start_page_index() in w._pages),
            preload=preload)
        seq.finished.connect(lambda: done.append(True))
        self.addCleanup(lambda: seq.window is not None and self._dispose(seq.window))
        # Fallback-Timer ausschalten: finished muss aus dem Paint-Pfad kommen.
        with mock.patch.object(StartupSequence, "FIRST_PAINT_TIMEOUT_MS", 60_000):
            seq.start()
            self.assertTrue(_wait_until(lambda: bool(done), 15000), f"error={seq.error!r}")
        self.assertIsNone(seq.error)
        self.assertEqual(seq.preload_errors, {})
        w = seq.window
        self.assertEqual(before, [True], "before_show laeuft NACH prepare_for_show")
        start = w.start_page_index()
        self.assertEqual(type(w._pages[start]).__name__, "FinderPage")
        self.assertIs(w._stack.currentWidget(), w._pages[start])
        self.assertFalse(splash.isVisible())
        self.assertIsNone(seq._warmup_thread, "ohne warmup= startet kein Aufwaerm-Thread")


if __name__ == "__main__":
    unittest.main()
