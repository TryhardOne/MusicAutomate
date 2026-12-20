"""Menue-Knoepfe zeigen genau EINEN Pfeil (28.11.2026).

Anlass: Im erweiterten Finder zeigte das Drop-down-Menue zwei Pfeile — der
Finder-Knopf "Listen anzeigen ▾" (QPushButton + setMenu, so seit 11.10.2026)
malte neben dem Pfeil im Text Qts eigenen Menue-Indikator, grau am rechten
Rand. Keine neuere Aenderung hat
ihn eingeschaltet: es gab nie eine ::menu-indicator-Regel, der Knopf war der
einzige Menue-Knopf der App. Der Pfeil gehoert in den Text (Schrift und Farbe
des Themes); das QSS blendet den Indikator fuer jeden QPushButton aus
(styles._WIDGETS_QSS, damit in allen drei Themes).

Beweis per Offscreen-Render: ein Knopf MIT Menue malt pixelgleich wie
derselbe Knopf OHNE Menue — und ohne die Regel eben nicht (Gegenprobe, damit
der Test nicht leer laeuft). Schrift ueber load_bundled_fonts + ui_font.

Lauf: PYTHONDONTWRITEBYTECODE=1 python -m pytest tests/test_menu_button_single_arrow.py -q -p no:cacheprovider
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import re
import unittest

try:
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QApplication, QMenu, QPushButton, QWidget
    _QT_OK = True
except Exception:
    _QT_OK = False

ARROW = "▾"
THEMES = ("beatport", "clean", "classic")
_RULE = re.compile(r"QPushButton::menu-indicator\s*\{[^}]*\}")


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class MenuButtonSingleArrowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from musicautomate.gui.styles import load_bundled_fonts, ui_font
        cls.app = QApplication.instance() or QApplication([])
        load_bundled_fonts()
        cls._old_font = cls.app.font()
        cls.app.setFont(ui_font(10))

    @classmethod
    def tearDownClass(cls):
        cls.app.setFont(cls._old_font)

    def _dispose(self, widget):
        widget.setParent(None)
        widget.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def _host(self, css):
        host = QWidget()
        host.setStyleSheet(css)
        self.addCleanup(self._dispose, host)
        return host

    @staticmethod
    def _grab(button, size=(240, 44)):
        button.resize(*size)
        button.ensurePolished()
        return button.grab().toImage().convertToFormat(QImage.Format.Format_ARGB32)

    def _pair(self, css, text):
        """(Bild mit Menue, Bild ohne Menue, sizeHint mit, sizeHint ohne)."""
        host = self._host(css)
        with_menu = QPushButton(text, host)
        menu = QMenu(with_menu)
        menu.addAction("x")
        with_menu.setMenu(menu)
        plain = QPushButton(text, host)
        return self._grab(with_menu), self._grab(plain), with_menu.sizeHint(), plain.sizeHint()

    def test_menu_button_paints_like_a_plain_button_in_every_theme(self):
        from musicautomate.core.i18n import t
        from musicautomate.gui.styles import build_theme
        for theme in THEMES:
            with self.subTest(theme=theme):
                img_menu, img_plain, hint_menu, hint_plain = self._pair(
                    build_theme(theme=theme), t("Listen anzeigen ▾"))
                self.assertTrue(img_menu == img_plain, "Qts Menue-Pfeil wird noch gemalt")
                self.assertEqual(hint_menu, hint_plain, "Platz fuer den Menue-Pfeil reserviert")

    def test_without_the_rule_the_second_arrow_is_back(self):
        """Gegenprobe: die Regel ist es, die den Pfeil wegnimmt."""
        from musicautomate.gui.styles import build_theme
        for theme in THEMES:
            with self.subTest(theme=theme):
                css, n = _RULE.subn("", build_theme(theme=theme))
                self.assertEqual(n, 1, "QPushButton::menu-indicator-Regel fehlt im Theme")
                img_menu, img_plain, _hm, _hp = self._pair(css, "Listen anzeigen ▾")
                self.assertFalse(img_menu == img_plain)

    def test_rule_hides_the_indicator_and_its_space(self):
        from musicautomate.gui.styles import build_theme
        for theme in THEMES:
            with self.subTest(theme=theme):
                rule = _RULE.search(build_theme(theme=theme)).group(0)
                self.assertIn("image: none", rule)
                self.assertIn("width: 0px", rule)

    def test_finder_list_button_has_exactly_one_arrow(self):
        from musicautomate.core import i18n
        from musicautomate.gui.pages.finder_page import FinderPage
        from musicautomate.gui.styles import build_theme
        page = FinderPage()
        self.addCleanup(self._dispose, page)
        btn = page._list_btn
        self.assertIsNotNone(btn.menu())
        self.assertEqual(btn.text().count(ARROW), 1)
        self.assertEqual(i18n._EN["Listen anzeigen ▾"].count(ARROW), 1)
        # Der echte Knopf (mit seinem echten Menue) im echten Theme malt wie
        # ein Zwilling ohne Menue: kein zweiter Pfeil.
        # Der Knopf sitzt im Seiten-Layout: grab() aktiviert es erst (der Knopf
        # bekommt dabei seine Layout-Groesse) — der Zwilling (ohne Layout)
        # danach genau dieselbe.
        page.setStyleSheet(build_theme())
        twin = QPushButton(btn.text(), page)
        btn.ensurePolished()
        img_btn = btn.grab().toImage().convertToFormat(QImage.Format.Format_ARGB32)
        img_twin = self._grab(twin, (btn.width(), btn.height()))
        self.assertEqual(img_btn.size(), img_twin.size())
        self.assertTrue(img_btn == img_twin, "Finder-Knopf malt einen zweiten Pfeil")
        self.assertEqual(btn.sizeHint(), twin.sizeHint())


if __name__ == "__main__":
    unittest.main()
