"""GUI-Test (offscreen): Tabellen-Zeilenhöhe folgt der font_table-Größe, damit
größere Tabellenschrift den Zellentext nicht am Zeilenrand abschneidet.

Regression für den Genre-Modul-Bug: bei vergrößerter Tabellenschrift wurden
Dateinamen oben/unten abgeschnitten, weil die Zeilenhöhe auf dem beim Bau
eingefrorenen Qt-Default (30px) stehen blieb.

Lauf: QT_QPA_PLATFORM=offscreen py -m unittest tests.test_table_font_scaling -v
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest

try:
    from PySide6.QtWidgets import QApplication, QTableWidgetItem
    from PySide6.QtGui import QFont, QFontMetrics
    _QT_OK = True
except Exception:
    _QT_OK = False


def _needed_height(table) -> int:
    """Mindest-Zeilenhöhe, damit der Text (bei aktueller Schrift) plus das
    QSS-::item-Padding (5px oben + 5px unten) nicht abgeschnitten wird."""
    return QFontMetrics(table.font()).height() + 10


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class TableFontScalingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setFont(QFont("Segoe UI", 10))  # wie musicautomate/app.py

    def _apply_font_table(self, px: int):
        from musicautomate.gui.styles import build_theme, FONT_DEFAULTS
        fonts = dict(FONT_DEFAULTS)
        fonts["font_table"] = px
        self.app.setStyleSheet(build_theme(fonts))
        self.app.processEvents()

    # ------------------------------------------------------------------

    def test_auto_row_table_grows_and_never_clips(self):
        from musicautomate.gui.widgets.auto_row_table import AutoRowTable

        self._apply_font_table(12)
        t = AutoRowTable()
        t.setColumnCount(1)
        t.insertRow(0)
        t.setItem(0, 0, QTableWidgetItem("Andy C - Nightlife (Extended Mix)"))
        t.resize(400, 200)
        t.show()
        self.app.processEvents()

        small = t.rowHeight(0)
        self.assertGreaterEqual(small, _needed_height(t), "schon bei 12px zu niedrig")

        # Live-Schriftwechsel (wie die Settings-Page: nur setStyleSheet, kein Rebuild)
        for px in (20, 28, 40):
            self._apply_font_table(px)
            self.assertGreaterEqual(
                t.rowHeight(0), _needed_height(t),
                f"Zeile bei font_table={px} zu niedrig -> Text abgeschnitten",
            )

        self.assertGreater(t.rowHeight(0), small, "Zeile wuchs nicht mit der Schrift")

    def test_min_row_height_is_respected(self):
        from musicautomate.gui.widgets.auto_row_table import AutoRowTable
        self._apply_font_table(12)
        t = AutoRowTable(min_row_height=106)  # wie Cover-Tabelle
        t.insertRow(0)
        t.show()
        self.app.processEvents()
        self.assertEqual(t.rowHeight(0), 106)

    def test_genre_page_rows_track_font(self):
        """Der echte Bug-Report: GenrePage-Zeilen bei großer Schrift."""
        from musicautomate.gui.pages.genre_page import GenrePage

        self._apply_font_table(12)
        page = GenrePage()
        page._populate_from_payload([
            ("C:/music/Andy C - Nightlife.mp3", "Hardcore", "Andy C", None),
            ("C:/music/CULT, Angerfist - X.mp3", "Hardcore", "CULT, Angerfist", None),
        ])
        page.resize(700, 400)
        page.show()
        self.app.processEvents()

        self._apply_font_table(28)
        self.assertGreaterEqual(
            page._table.rowHeight(0), _needed_height(page._table),
            "GenrePage-Zeile bei font_table=28 abgeschnitten",
        )
        page.deleteLater()
        self.app.processEvents()

    @classmethod
    def tearDownClass(cls):
        # Stylesheet zuruecksetzen, damit andere Tests unbeeinflusst bleiben.
        if _QT_OK and cls.app is not None:
            cls.app.setStyleSheet("")


class ThemeDerivedScalingTests(unittest.TestCase):
    """build_theme leitet GroupBox-Titelabstand + Checkbox-Kästchen aus der
    Schriftgröße ab, damit größere Schrift den Titel nicht über den Rahmen
    schiebt bzw. das Kästchen winzig neben großem Text steht. Reine Funktion —
    kein Qt nötig."""

    def _no_placeholders(self, css: str):
        import re
        self.assertFalse(re.findall(r"__[A-Z_]+__", css), "unaufgelöste Platzhalter im QSS")

    def test_defaults_preserve_original_look(self):
        from musicautomate.gui.styles import build_theme, FONT_DEFAULTS
        for theme in ("clean", "classic"):
            css = build_theme(FONT_DEFAULTS, theme=theme)
            self._no_placeholders(css)
            self.assertIn("margin-top: 10px", css)   # font_body=13 -> 10
            self.assertIn("padding-top: 18px", css)   # -> 18
            self.assertIn("width: 16px", css)          # font_input=13 -> 16

    def test_derived_values_grow_with_font(self):
        import re
        from musicautomate.gui.styles import build_theme, FONT_DEFAULTS
        for theme in ("clean", "classic"):
            css = build_theme(
                {**FONT_DEFAULTS, "font_body": 28, "font_input": 40}, theme=theme
            )
            self._no_placeholders(css)
            margin = int(re.search(r"margin-top: (\d+)px", css).group(1))
            padtop = int(re.search(r"padding-top: (\d+)px", css).group(1))
            self.assertGreater(margin, 10, "GroupBox-Rand wächst nicht mit font_body")
            self.assertGreaterEqual(padtop, margin + 8)
            indicator = int(re.search(r"width: (\d+)px", css).group(1))
            self.assertGreater(indicator, 16, "Checkbox-Kästchen wächst nicht mit font_input")

    def test_robust_against_broken_config_values(self):
        from musicautomate.gui.styles import build_theme
        css = build_theme({"font_body": "oops", "font_input": None})
        self._no_placeholders(css)  # fällt auf Defaults zurück, keine Platzhalter


if __name__ == "__main__":
    unittest.main()
