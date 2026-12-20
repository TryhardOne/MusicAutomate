"""Obere Leiste: Modulnamen so lange wie moeglich zeigen (06.12.2026).

Anlass (06.12.2026): bei schmalem Fenster (z. B. auf einem Laptop) standen
in der Leiste keine Modulnamen, nur Symbole, und die waren relativ klein
und nahmen wenig Platz ein. Bis dahin kannte die Leiste nur alles oder nichts: passten die
vollen Namen nicht, verschwanden alle — bei rund 1440 px Fensterbreite blieb
ein Drittel der Leiste leer.

Jetzt in Stufen, jeweils gemessen an der echten Breite:
  volle Namen -> volle Namen mit engem Abstand -> kurze Namen ("Finder",
  "Watcher", "Export" ...) -> kurze Namen mit engem Abstand -> nur Symbole
  (dann groesser: 22 statt 18 px).

Dazu ein alter Rechenfehler: _topbar_required_width zaehlte die vier festen
36-px-Quadrate nur mit ihrem sizeHint (~22 px) und den festen Abstand hinter
dem Titel gar nicht — die Leiste rechnete sich 64 px zu schmal und quetschte
die Namen in diesem Bereich.

Die Tests messen den Bedarf selbst (unabhaengig von der Schrift); nur der
Laptop-Fall braucht die mitgelieferte Schrift und wird sonst uebersprungen.

Lauf: QT_QPA_PLATFORM=offscreen python -m pytest tests/test_topbar_fit_levels.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pathlib
import unittest

from PySide6.QtCore import QSize
from PySide6.QtGui import QFontDatabase
from PySide6.QtTest import QTest

from tests.test_beatport_wiring import _WindowBase

FULL = ["Extended Finder", "Downloader", "Artist Watcher", "Genre", "Cover", "MP3Gain", "Export to Library", "Auto-Cue"]
SHORT = {"Extended Finder": "Finder", "Downloader": "Download", "Artist Watcher": "Watcher",
         "Export to Library": "Export", "Auto-Cue": "Cue"}
FONT_DIR = pathlib.Path(__file__).resolve().parents[1] / "musicautomate" / "resources" / "fonts"


def _tabs(w):
    return [b for b in w._nav_buttons if b.property("i18n_key")]


def _full_names(w):
    """Voller Name je Tab, egal in welcher Stufe die Leiste gerade steht."""
    from musicautomate.core.i18n import t
    from musicautomate.gui.icons import strip_label
    return [strip_label(t(b.property("i18n_key"))) for b in _tabs(w)]


def _need(w, texts, spacing, icon_px=18):
    """Bedarf der Leiste fuer diese Beschriftung — danach steht alles wie vorher."""
    layout = w._topbar.layout()
    tabs = _tabs(w)
    before = [(b.text(), b.iconSize()) for b in tabs], layout.spacing()
    layout.setSpacing(spacing)
    for b, text in zip(tabs, texts):
        b.setText(text)
        b.setIconSize(QSize(icon_px, icon_px))
    need = w._topbar_required_width()
    for b, (text, size) in zip(tabs, before[0]):
        b.setText(text)
        b.setIconSize(size)
    layout.setSpacing(before[1])
    return need


def _squeezed(w):
    layout = w._topbar.layout()
    out = []
    for i in range(layout.count()):
        widget = layout.itemAt(i).widget()
        if widget is None or not widget.isVisibleTo(w._topbar):
            continue
        want = max(widget.sizeHint().width(), widget.minimumWidth())
        if widget.width() < want:
            out.append((type(widget).__name__, getattr(widget, "text", lambda: "")(), widget.width(), want))
    return out


class TopbarLevelTests(_WindowBase):
    def setUp(self):
        super().setUp()
        from musicautomate.gui import styles
        if styles.LAYOUT != "topbar":
            self.skipTest("Sidebar-Layout aktiv")

    def _fit(self, w, width):
        w.resize(width, 900)
        QTest.qWait(60)
        return w._topbar_level

    def _needs(self, w):
        full = _full_names(w)
        short = [SHORT.get(name, name) for name in full]
        normal, tight = w.TOPBAR_SPACING, w.TOPBAR_SPACING_TIGHT
        return {
            "full": _need(w, full, normal), "full_tight": _need(w, full, tight),
            "short": _need(w, short, normal), "short_tight": _need(w, short, tight),
        }

    def test_module_names_are_the_ones_the_short_forms_are_made_for(self):
        w = self._window(2600, 900)
        self.assertEqual(sorted(_full_names(w)), sorted(FULL))
        self.assertEqual(w.TOPBAR_SHORT_CAPTIONS, SHORT)
        self.assertGreater(w.TOPBAR_SPACING, w.TOPBAR_SPACING_TIGHT)

    def test_required_width_is_the_width_at_which_nothing_is_squeezed(self):
        """Der alte Wert lag 64 px zu tief: 3 Ordner-Quadrate + Zahnrad (je 36 px
        fest, sizeHint ~22) und der feste Abstand hinter dem Titel fehlten."""
        w = self._window(2600, 900)
        need = self._needs(w)["full"]
        self.assertEqual(self._fit(w, need), "full")
        self.assertEqual(_squeezed(w), [])
        self.assertEqual([b.text() for b in _tabs(w)], _full_names(w))
        # Ein Pixel weniger: die vollen Namen passen mit normalem Abstand nicht mehr.
        self._fit(w, need - 1)
        self.assertEqual(_squeezed(w), [])
        self.assertEqual(w._topbar.layout().spacing(), w.TOPBAR_SPACING_TIGHT)

    def test_levels_follow_the_window_width(self):
        w = self._window(2600, 900)
        n = self._needs(w)
        self.assertGreater(n["full"], n["full_tight"])
        self.assertGreater(n["full_tight"], n["short"])
        self.assertGreater(n["short"], n["short_tight"])
        layout = w._topbar.layout()
        full = _full_names(w)
        short = [SHORT.get(name, name) for name in full]
        cases = [
            (n["full"] + 40, "full", w.TOPBAR_SPACING, full),
            (n["full_tight"], "full", w.TOPBAR_SPACING_TIGHT, full),
            (n["full_tight"] - 1, "short", w.TOPBAR_SPACING, short),
            (n["short"], "short", w.TOPBAR_SPACING, short),
            (n["short"] - 1, "short", w.TOPBAR_SPACING_TIGHT, short),
            (n["short_tight"], "short", w.TOPBAR_SPACING_TIGHT, short),
            (n["short_tight"] - 1, "icons", w.TOPBAR_SPACING, [""] * len(full)),
        ]
        for width, level, spacing, texts in cases:
            with self.subTest(width=width, level=level):
                self.assertEqual(self._fit(w, width), level)
                self.assertEqual(layout.spacing(), spacing)
                self.assertEqual([b.text() for b in _tabs(w)], texts)
                self.assertEqual(w._topbar_compact, level == "icons")
                self.assertEqual(_squeezed(w), [])

    def test_short_names_keep_the_full_name_as_tooltip(self):
        w = self._window(2600, 900)
        n = self._needs(w)
        self.assertEqual(self._fit(w, n["short"]), "short")
        for button, name in zip(_tabs(w), _full_names(w)):
            if name in SHORT:
                self.assertEqual((button.text(), button.toolTip()), (SHORT[name], name))
            else:
                self.assertEqual((button.text(), button.toolTip()), (name, ""))
        self.assertEqual(self._fit(w, n["full"] + 40), "full")
        self.assertTrue(all(b.toolTip() == "" for b in _tabs(w)))

    def test_icons_only_are_larger_and_names_return_with_small_icons(self):
        w = self._window(2600, 900)
        full = _full_names(w)
        small, large = w.TOPBAR_ICON_PX, w.TOPBAR_ICON_ONLY_PX
        self.assertEqual((small, large), (18, 22))
        self.assertTrue(all(b.iconSize() == QSize(small, small) for b in _tabs(w)))
        self.assertEqual(self._fit(w, 1100), "icons")
        self.assertTrue(w._topbar_compact)
        self.assertTrue(all(b.iconSize() == QSize(large, large) for b in _tabs(w)))
        # Neu gezeichnet in der grossen Groesse, nicht das 18er-Bild hochskaliert.
        self.assertTrue(all(b.icon().availableSizes() == [QSize(large, large)] for b in _tabs(w)))
        self.assertEqual([b.toolTip() for b in _tabs(w)], full)
        self.assertEqual(_squeezed(w), [])
        gear = w._page_buttons[max(w._page_buttons)]
        self.assertEqual(gear.objectName(), "topbarGear")
        self.assertEqual(gear.iconSize(), QSize(small, small), "das Zahnrad bleibt, wie es ist")
        self.assertEqual(self._fit(w, 2600), "full")
        self.assertTrue(all(b.iconSize() == QSize(small, small) for b in _tabs(w)))
        self.assertTrue(all(b.icon().availableSizes() == [QSize(small, small)] for b in _tabs(w)))
        self.assertEqual([b.text() for b in _tabs(w)], full)

    def test_language_switch_and_reorder_keep_the_level(self):
        from musicautomate.core import i18n
        w = self._window(2600, 900)
        n = self._needs(w)
        self.assertEqual(self._fit(w, n["short"]), "short")
        try:
            i18n.set_language("en")
            QTest.qWait(60)
            self.assertEqual(w._topbar_level, "short")
            self.assertIn("Finder", [b.text() for b in _tabs(w)])
        finally:
            i18n.set_language("de")
            QTest.qWait(30)
        w._fit_topbar()
        self.assertEqual(w._topbar_level, "short")

    def test_explicit_target_width_decides_before_the_resize(self):
        """showEvent beim Maximieren: entschieden wird gegen die Ziel-Breite."""
        w = self._window(2600, 900)
        n = self._needs(w)
        w._fit_topbar(n["short"])
        self.assertEqual(w._topbar_level, "short")
        w._fit_topbar(1100)
        self.assertEqual(w._topbar_level, "icons")
        w._fit_topbar(n["full"] + 40)
        self.assertEqual(w._topbar_level, "full")


@unittest.skipUnless((FONT_DIR / "Aeonik-Medium.ttf").is_file(), "mitgelieferte Schrift fehlt (liegt nicht im Repo)")
class LaptopWidthTests(_WindowBase):
    """Mit der Schrift der App: bei 1440 px Fensterbreite und bei
    1366 px stehen Namen in der Leiste, nicht nur Symbole."""

    def setUp(self):
        ids = [QFontDatabase.addApplicationFont(str(f)) for f in sorted(FONT_DIR.glob("*.ttf"))]
        self.addCleanup(lambda: [QFontDatabase.removeApplicationFont(i) for i in ids if i >= 0])
        super().setUp()
        from musicautomate.gui import styles
        if styles.LAYOUT != "topbar":
            self.skipTest("Sidebar-Layout aktiv")

    def test_names_are_shown_at_laptop_widths(self):
        w = self._window(2600, 900)
        if _tabs(w)[0].fontInfo().family() != "Aeonik":
            self.skipTest("Schrift nicht aktiv: " + _tabs(w)[0].fontInfo().family())
        for width in (1440, 1366):
            with self.subTest(width=width):
                w.resize(width, 900)
                QTest.qWait(60)
                self.assertEqual(w._topbar_level, "short", f"Bedarf {w._topbar_required_width()} bei {width}")
                self.assertEqual(_squeezed(w), [])
                self.assertIn("Finder", [b.text() for b in _tabs(w)])
        w.resize(1920, 900)
        QTest.qWait(60)
        self.assertEqual(w._topbar_level, "full")
