"""Shift+Entf: Loeschen darf den GUI-Thread nicht blockieren.

Audit (base_page.py:272): _delete_rows_to_trash lief
komplett synchron im GUI-Thread — is_file() + send2trash auf einem
Cloud-Laufwerk blockten pro Datei sekundenlang (inkl. moeglichem
pip-Install von send2trash). Jetzt laufen die FS-Operationen in einem
TrashDeleteWorker; der Aufrufer wartet in einer lokalen QEventLoop,
waehrend Qt-Events weiter verarbeitet werden. Die synchrone API
(Rueckgabe der geloeschten Keys) bleibt erhalten.
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

try:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    _QT_OK = True
except Exception:
    _QT_OK = False


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class TestResponsivesLoeschen(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _page(self):
        from PySide6.QtWidgets import QWidget
        from musicautomate.gui.pages.base_page import BasePage

        class _TestPage(BasePage):
            def __init__(self):
                # Qt-Basis initialisieren, BasePage-UI-Setup ueberspringen.
                QWidget.__init__(self)
                self._worker = None
                self._alerts = []

            def _log(self, *a, **k):
                pass

            def _log_alert(self, msg):
                self._alerts.append(msg)

        return _TestPage()

    def test_events_laufen_waehrend_des_loeschens(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        paths = []
        for n in ("a.mp3", "b.mp3"):
            p = Path(tmp.name) / n
            p.write_bytes(b"x")
            paths.append(p)

        timer_fired = []
        QTimer.singleShot(30, lambda: timer_fired.append(time.monotonic()))

        def slow_trash(path, log=None):
            time.sleep(0.15)  # Cloud-Latenz simulieren
            os.remove(path)

        page = self._page()
        with mock.patch("musicautomate.core.trash.send_to_trash", slow_trash), \
             mock.patch("musicautomate.gui.pages.base_page.send_to_trash", slow_trash, create=True):
            start = time.monotonic()
            deleted = page._delete_rows_to_trash(
                ["a", "b"],
                {"a": str(paths[0]), "b": str(paths[1])}.get,
            )
            end = time.monotonic()

        self.assertEqual(deleted, ["a", "b"])
        for p in paths:
            self.assertFalse(p.exists())
        # Der 30-ms-Timer MUSS waehrend der ~300 ms Loeschzeit gefeuert
        # haben — sonst war der GUI-Thread blockiert.
        self.assertTrue(timer_fired, "GUI-Event-Loop stand still")
        self.assertLess(timer_fired[0], end)
        self.assertGreater(end - start, 0.2)

    def test_reentranz_wird_abgewiesen(self):
        page = self._page()
        page.__dict__["_trash_worker_running"] = True
        deleted = page._delete_rows_to_trash(["a"], lambda k: None)
        self.assertEqual(deleted, [])
        self.assertTrue(page._alerts)


if __name__ == "__main__":
    unittest.main()
