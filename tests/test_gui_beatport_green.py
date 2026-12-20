"""GUI-Farben: Gruen ist ueberall das Beatport-Gruen (#01ff95).

Anforderung (05.09.2026): alle Gruentoene im Programm durch das Beatport-Gruen
ersetzen. Die Farbe steht EINMAL in gui/styles.py (BEATPORT_GREEN); Pages und
Widgets nutzen die Konstante, das QSS-Template den Literal. Dieser Test ist
die Regressionsbremse: kein Alt-Gruen darf in den GUI-Quellen zurueckbleiben,
und die bekannten Gruen-Stellen muessen die Konstante verwenden.

Lauf: py -m pytest tests/test_gui_beatport_green.py
"""

import os
import re
import unittest

GUI_DIR = os.path.join(os.path.dirname(__file__), "..", "musicautomate", "gui")

# Vor der Umstellung verwendete Gruentoene (Cover-Log, Finder-Marker,
# Export-Tabelle, Progress-Done, Start-Button des Alt-Themes).
LEGACY_GREENS = ("#9bc53d", "#3ac569", "#1b6b3a", "#228b4a", "#1b3a28", "#b8d0c0")


def _gui_sources():
    for root, _, files in os.walk(GUI_DIR):
        for f in files:
            if f.endswith(".py"):
                yield os.path.join(root, f)


class BeatportGreenTests(unittest.TestCase):
    def test_constant_is_beatport_green(self):
        from musicautomate.gui.styles import BEATPORT_GREEN
        self.assertEqual(BEATPORT_GREEN.lower(), "#01ff95")

    def test_no_legacy_green_left_in_gui_sources(self):
        hits = []
        for path in _gui_sources():
            with open(path, encoding="utf-8", errors="replace") as fh:
                for no, line in enumerate(fh, 1):
                    for legacy in LEGACY_GREENS:
                        if re.search(re.escape(legacy), line, re.IGNORECASE):
                            hits.append(f"{os.path.relpath(path, GUI_DIR)}:{no}: {legacy}")
        self.assertEqual(hits, [], "Alt-Gruen in GUI-Quellen:\n" + "\n".join(hits))

    def test_module_colors_use_beatport_green(self):
        from musicautomate.gui.styles import BEATPORT_GREEN
        from musicautomate.gui.widgets.log_panel import MODULE_COLORS
        self.assertEqual(MODULE_COLORS["Cover"], BEATPORT_GREEN)

    def test_progress_done_uses_beatport_green(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from PySide6.QtWidgets import QApplication, QProgressBar
        except Exception:
            self.skipTest("PySide6 nicht verfuegbar")
        QApplication.instance() or QApplication([])
        from musicautomate.gui.pages.base_page import BasePage
        from musicautomate.gui.styles import BEATPORT_GREEN
        # Echte Page statt __new__: _progress_done emittiert seit dem Beatport-
        # Redesign run_changed (Player-Leiste) — ohne QObject-Init kein Signal.
        page = BasePage()
        self.addCleanup(page.deleteLater)
        bar = QProgressBar()
        page._progress_done(bar, success=True)
        self.assertIn(BEATPORT_GREEN, bar.styleSheet())

    def test_legacy_theme_start_button_is_beatport_green(self):
        from musicautomate.gui import styles
        from musicautomate.gui.styles import BEATPORT_GREEN
        src = open(styles.__file__, encoding="utf-8").read()
        m = re.search(r"QPushButton#startBtn\s*\{\s*background-color:\s*(#[0-9a-fA-F]{6})", src)
        self.assertIsNotNone(m, "Alt-Theme startBtn-Regel nicht gefunden")
        self.assertEqual(m.group(1).lower(), BEATPORT_GREEN.lower())


if __name__ == "__main__":
    unittest.main()
