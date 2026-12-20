"""LogPanel/AppLogger: Statuszeilen (TRANSIENT_PREFIX = '\\r', 25.10.2026).

Ein Countdown (zotify-Pause, Rate-Limit-Pause) schreibt pro Sekunde eine
Zeile. Statt 60+ Zeilen pro Pause ersetzt eine Statuszeile die vorige
Statuszeile DESSELBEN Moduls in-place, wenn diese die letzte Zeile im Log
ist — wie \\r im Terminal. Die Log-Datei bekommt Statuszeilen gar nicht.

Lauf: QT_QPA_PLATFORM=offscreen py -m pytest tests/test_log_panel_transient.py
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pathlib
import tempfile
import unittest
from unittest import mock

try:
    from PySide6.QtWidgets import QApplication
    _QT_OK = True
except Exception:
    _QT_OK = False


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class LogPanelTransientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from musicautomate.gui.widgets.log_panel import LogPanel
        self.panel = LogPanel()
        self.addCleanup(self.panel.deleteLater)

    def _lines(self):
        return [ln for ln in self.panel._text.toPlainText().split("\n") if ln]

    def test_transient_replaces_previous_transient_of_same_module(self):
        p = self.panel
        p.append_log("10:00:00", "Download", "Start")
        p.append_log("10:00:01", "Download", "\rnoch 3s")
        p.append_log("10:00:02", "Download", "\rnoch 2s")
        p.append_log("10:00:03", "Download", "\rnoch 1s")
        self.assertEqual(len(p._all_entries), 2)
        self.assertEqual(p._all_entries[-1][2], "noch 1s")
        self.assertTrue(p._all_entries[-1][5])
        lines = self._lines()
        self.assertEqual(len(lines), 2)
        self.assertIn("noch 1s", lines[-1])
        self.assertNotIn("noch 3s", p._text.toPlainText())
        self.assertNotIn("\r", p._text.toPlainText())

    def test_normal_line_after_transient_is_appended(self):
        p = self.panel
        p.append_log("10:00:01", "Download", "\rnoch 2s")
        p.append_log("10:00:02", "Download", "Weiter geht's")
        p.append_log("10:00:03", "Download", "\rneue Pause 5s")
        self.assertEqual([e[2] for e in p._all_entries],
                         ["noch 2s", "Weiter geht's", "neue Pause 5s"])
        self.assertEqual(len(self._lines()), 3)

    def test_other_module_transient_does_not_replace(self):
        p = self.panel
        p.append_log("10:00:01", "Download", "\rnoch 2s")
        p.append_log("10:00:02", "Finder", "\rSuche...")
        self.assertEqual(len(p._all_entries), 2)
        self.assertEqual(len(self._lines()), 2)

    def test_foreign_module_lines_between_ticks_do_not_break_the_chain(self):
        # Paralleler Lauf (Genre) loggt waehrend der zotify-Pause — der
        # Countdown darf trotzdem nicht pro Tick eine neue Zeile anhaengen.
        p = self.panel
        p.append_log("10:00:01", "Download", "\rnoch 3s")
        p.append_log("10:00:01", "Genre", "[1/50] a.mp3")
        p.append_log("10:00:02", "Download", "\rnoch 2s")
        p.append_log("10:00:02", "Genre", "[2/50] b.mp3")
        p.append_log("10:00:03", "Download", "\rnoch 1s")
        self.assertEqual([e[2] for e in p._all_entries],
                         ["[1/50] a.mp3", "[2/50] b.mp3", "noch 1s"])
        lines = self._lines()
        self.assertEqual(len(lines), 3)
        self.assertIn("noch 1s", lines[-1])
        self.assertNotIn("noch 2s", p._text.toPlainText())

    def test_foreign_lines_hidden_by_filter_keep_single_visible_tick(self):
        p = self.panel
        p._on_filter_changed("Download")
        p.append_log("10:00:01", "Download", "\rnoch 3s")
        p.append_log("10:00:01", "Genre", "[1/50] a.mp3")
        p.append_log("10:00:02", "Download", "\rnoch 2s")
        lines = self._lines()
        self.assertEqual(len(lines), 1)
        self.assertIn("noch 2s", lines[0])

    def test_normal_same_module_line_between_ticks_ends_the_chain(self):
        p = self.panel
        p.append_log("10:00:01", "Download", "\rnoch 2s")
        p.append_log("10:00:02", "Download", "[Zotify] Song: 0%")
        p.append_log("10:00:03", "Genre", "x")
        p.append_log("10:00:04", "Download", "\rneue Pause 5s")
        self.assertEqual(len(p._all_entries), 4)

    def test_replace_respects_active_filter(self):
        p = self.panel
        p.append_log("10:00:00", "Finder", "Finder-Zeile")
        p.append_log("10:00:01", "Download", "\rnoch 2s")
        p._on_filter_changed("Finder")  # Download-Zeilen unsichtbar
        self.assertEqual(len(self._lines()), 1)
        p.append_log("10:00:02", "Download", "\rnoch 1s")
        self.assertEqual(len(self._lines()), 1, "unsichtbare Zeile darf nichts loeschen")
        self.assertEqual(len(p._all_entries), 2)
        p._on_filter_changed("All")
        lines = self._lines()
        self.assertEqual(len(lines), 2)
        self.assertIn("noch 1s", lines[-1])

    def test_export_writes_final_state_without_prefix(self):
        p = self.panel
        p.append_log("10:00:01", "Download", "\rnoch 2s")
        p.append_log("10:00:02", "Download", "\rnoch 1s")
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d) / "log.txt"
            with mock.patch("PySide6.QtWidgets.QFileDialog.getSaveFileName",
                            return_value=(str(path), "")):
                p._export_log()
            text = path.read_text(encoding="utf-8")
        self.assertEqual(text.count("\n"), 1)
        self.assertIn("noch 1s", text)
        self.assertNotIn("\r", text)


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class AppLoggerTransientTests(unittest.TestCase):
    def test_transient_lines_skip_file_but_reach_panel(self):
        from musicautomate.core.logger import AppLogger
        logger = AppLogger()
        received = []

        def slot(ts, module, message, level, track):
            received.append((module, message))

        logger.signals.message.connect(slot)
        try:
            with mock.patch.object(logger._file_logger, "info") as info:
                logger.log("Download", "\rnoch 3s")
                logger.log("Download", "fertig")
        finally:
            logger.signals.message.disconnect(slot)
        self.assertEqual(info.call_count, 1)
        self.assertIn("fertig", info.call_args[0][0])
        self.assertEqual(received, [("Download", "\rnoch 3s"), ("Download", "fertig")])


if __name__ == "__main__":
    unittest.main()
