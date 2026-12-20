"""MP3Gain: die Spalte "Anpassung (dB)" ist farbig, wenn etwas passiert ist
(11.10.2026): Anhebung (+) gruen, Absenkung (-) bernstein, 0.0 dB sowie
"-" (bereits analysiert / Fehler) bleiben in der Standardfarbe.

Lauf: QT_QPA_PLATFORM=offscreen python -m pytest tests/test_mp3gain_change_colors.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest

try:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    _QT_OK = True
except Exception:
    _QT_OK = False


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class MP3GainChangeColorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from musicautomate.gui.pages import mp3gain_page
        self.mod = mp3gain_page
        self.page = mp3gain_page.MP3GainPage()
        self.page._populate_from_payload([
            {"filename": n, "filepath": f"C:/m/{n}", "size_mb": 9.9}
            for n in ("up.mp3", "down.mp3", "zero.mp3", "already.mp3", "err.mp3")
        ])
        self.addCleanup(lambda: (self.page.deleteLater(), self.app.processEvents()))

    def _apply(self, filename, **result):
        self.page._apply_result_to_table({"filename": filename, **result})

    def _row(self, filename):
        for row in range(self.page._table.rowCount()):
            if self.page._table.item(row, 0).text() == filename:
                return row
        self.fail(f"{filename} nicht in der Tabelle")

    def _change_color(self, filename):
        item = self.page._table.item(self._row(filename), 4)
        brush = item.foreground()
        if brush.style() == Qt.BrushStyle.NoBrush:
            return None  # Standardfarbe
        return brush.color().name().lower()

    def test_positive_change_is_green(self):
        self._apply("up.mp3", status="ok", before_db=89.0, after_db=92.0, applied_db=3.0)
        self.assertEqual(self._change_color("up.mp3"), self.mod.GAIN_UP_COLOR.lower())
        self.assertEqual(self.page._table.item(self._row("up.mp3"), 4).text(), "+3.0")

    def test_negative_change_is_amber(self):
        self._apply("down.mp3", status="ok", before_db=101.3, after_db=97.0, applied_db=-4.3)
        self.assertEqual(self._change_color("down.mp3"), self.mod.GAIN_DOWN_COLOR.lower())
        self.assertNotEqual(self.mod.GAIN_DOWN_COLOR.lower(), self.mod.GAIN_UP_COLOR.lower())

    def test_zero_change_keeps_default_color(self):
        self._apply("zero.mp3", status="skipped", before_db=97.0, after_db=97.0, applied_db=0.0)
        self.assertIsNone(self._change_color("zero.mp3"))

    def test_already_and_error_keep_default_color(self):
        # "already" OHNE gemerkte Messwerte: Standardfarbe, "-". Seit
        # 01.11.2026 traegt ein "already"-Result die gespeicherten Werte des
        # letzten Laufs mit — DANN wird die Anpassung wie damals eingefaerbt.
        self._apply("already.mp3", status="already")
        self._apply("err.mp3", status="error", error="boom", applied_db=5.0)
        self.assertIsNone(self._change_color("already.mp3"))
        self.assertIsNone(self._change_color("err.mp3"))
        self._apply("already.mp3", status="already", before_db=99.0, after_db=97.0, applied_db=-2.0)
        self.assertEqual(self._change_color("already.mp3"), self.mod.GAIN_DOWN_COLOR.lower())
        self.assertEqual(self.page._table.item(self._row("already.mp3"), 4).text(), "-2.0")
        self.assertEqual(self.page._table.item(self._row("err.mp3"), 4).text(), "-")

    def test_rerun_resets_color(self):
        # Erst Anhebung (gruen), danach "Keine Aenderung" -> wieder Standard.
        self._apply("up.mp3", status="ok", before_db=89.0, after_db=92.0, applied_db=3.0)
        self._apply("up.mp3", status="skipped", before_db=92.0, after_db=92.0, applied_db=0.0)
        self.assertIsNone(self._change_color("up.mp3"))


if __name__ == "__main__":
    unittest.main()
