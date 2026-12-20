"""Kein Widget darf waehrend der Page-Konstruktion als eigenes Fenster aufblitzen.

Bug 19.09.2026: Beim ERSTEN Oeffnen jedes Moduls (und der Einstellungen)
erschien kurz ein winziges Fenster und verschwand sofort. Ursache: HeroHeader
erzeugte das Eyebrow-QLabel OHNE Parent und rief setVisible(True) auf, BEVOR
es ins Layout kam — ein sichtbares, elternloses QWidget ist ein echtes
Top-Level-Fenster (144x12 px), bis addWidget() es umhaengt. MainWindow baut
Pages lazy (page_cls() ohne Parent, _ensure_page), darum genau einmal pro Page.

Der Waechter ist ein App-weiter Event-Filter: jedes Show-Event eines Widgets
mit isWindow() waehrend der Konstruktion ist ein Aufblitzer.

Lauf: QT_QPA_PLATFORM=offscreen py -m pytest tests/test_no_toplevel_flash.py
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import importlib
import unittest

try:
    from PySide6.QtCore import QEvent, QObject
    from PySide6.QtWidgets import QApplication, QWidget
    _QT_OK = True
except Exception:
    _QT_OK = False


if _QT_OK:
    class _TopLevelShowSpy(QObject):
        """Sammelt jedes Widget, das als Top-Level-Fenster ein Show-Event bekommt."""

        def __init__(self):
            super().__init__()
            self.shown: list[str] = []

        def eventFilter(self, obj, event):
            if (event.type() == QEvent.Type.Show
                    and isinstance(obj, QWidget) and obj.isWindow()):
                text = obj.text() if hasattr(obj, "text") else ""
                self.shown.append(f"{type(obj).__name__}#{obj.objectName()}({text!r})")
            return False


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class NoTopLevelFlashTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _spy(self):
        spy = _TopLevelShowSpy()
        self.app.installEventFilter(spy)
        self.addCleanup(self.app.removeEventFilter, spy)
        return spy

    def _keep(self, widget):
        self.addCleanup(lambda: (widget.setParent(None), widget.deleteLater()))
        return widget

    def test_hero_header_construction_shows_no_window(self):
        from musicautomate.gui.widgets.beatport_widgets import HeroHeader
        spy = self._spy()
        self._keep(HeroHeader("Titel", "Untertitel", eyebrow="Verarbeitung"))
        self.assertEqual(spy.shown, [])

    def test_hero_header_runtime_toggles_show_no_window(self):
        """Auch spaetere Sichtbarkeitswechsel am (noch ungezeigten) Hero duerfen
        kein Fenster erzeugen — Kinder eines versteckten Parents merken sich
        den Wunsch nur."""
        from musicautomate.gui.widgets.beatport_widgets import HeroHeader
        hero = self._keep(HeroHeader("Titel"))
        spy = self._spy()
        hero.set_title("Neu", "Jetzt mit Untertitel", eyebrow="Spotify")
        hero.set_state("running", 1, 5)
        hero.set_state("done", 5, 5)
        hero.set_status_visible(True)
        self.assertEqual(spy.shown, [])

    def test_lazy_page_construction_shows_no_window(self):
        """Alle Pages exakt so bauen wie MainWindow._ensure_page: ohne Parent."""
        from musicautomate.gui.main_window import _PAGE_SPECS
        for _label, module_name, class_name in _PAGE_SPECS:
            with self.subTest(page=class_name):
                page_cls = getattr(importlib.import_module(module_name), class_name)
                spy = self._spy()
                self._keep(page_cls())
                self.assertEqual(spy.shown, [])


if __name__ == "__main__":
    unittest.main()
