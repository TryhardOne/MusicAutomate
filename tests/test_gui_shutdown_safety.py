"""GUI-Robustheit: Ordner-Buttons und Cover-Pool (Audit 2026-08-31).

- main_window.py:376: _open_folder machte isdir+makedirs synchron im
  GUI-Thread — bei nicht gemountetem Netzlaufwerk legte makedirs ein FALSCHES
  lokales Verzeichnis an (bzw. blockierte auf dem Netzlaufwerk) und
  ungefangene OSError crashten den Click-Handler.
- playlist_table.py:148: Der Cover-QThreadPool ist Kind der Tabelle —
  sein Destruktor wartet auf ALLE gequeueten Downloads (je 10 s Timeout)
  und fror die GUI beim Page-Abbau ein. shutdown_pool() verwirft die
  Warteschlange; BasePage.stop_workers() ruft es mit auf.
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest import mock

try:
    from PySide6.QtWidgets import QApplication
    _QT_OK = True
except Exception:
    _QT_OK = False

from musicautomate.gui import main_window as mw_mod


class TestOpenFolder(unittest.TestCase):
    def test_fehlendes_verzeichnis_wird_nicht_angelegt(self):
        with mock.patch.object(mw_mod.os.path, "isdir", return_value=False), \
             mock.patch.object(mw_mod.os, "makedirs") as makedirs, \
             mock.patch.object(mw_mod.os, "startfile", create=True) as startfile:
            mw_mod.MainWindow._open_folder(r"N:\Music\newTracks")
        makedirs.assert_not_called()
        startfile.assert_not_called()

    def test_oserror_beim_oeffnen_crasht_nicht(self):
        with mock.patch.object(mw_mod.os.path, "isdir", return_value=True), \
             mock.patch.object(mw_mod.os, "startfile", create=True,
                               side_effect=OSError("kein Handler")):
            mw_mod.MainWindow._open_folder(r"C:\Windows")  # darf nicht werfen


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class TestCoverPoolShutdown(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_shutdown_pool_verwirft_warteschlange(self):
        from musicautomate.gui.widgets.playlist_table import PlaylistTable
        table = PlaylistTable()
        with mock.patch.object(table._pool, "clear") as clear:
            table.shutdown_pool()
        clear.assert_called_once()

    def test_stop_workers_ruft_shutdown_pool(self):
        from musicautomate.gui.pages.base_page import BasePage
        page = BasePage.__new__(BasePage)
        called = []

        class _Widget:
            def shutdown_pool(self):
                called.append(True)

        page.__dict__["_playlist_table"] = _Widget()
        page.stop_workers()
        self.assertEqual(called, [True])


if __name__ == "__main__":
    unittest.main()
