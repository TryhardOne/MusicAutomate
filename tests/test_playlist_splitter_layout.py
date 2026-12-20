"""Finder/Downloader: Splitter Playlist <-> unteres Panel (22.09.2026).

Anlass: Das Upgrades-Panel des Finders wurde beim Vergroessern viel zu
gross, liess sich dann nicht mehr verkleinern, sondern verschwand ganz;
die Playlist war abgeschnitten und nicht scrollbar.

Ursache (offscreen vermessen): Der Page-Splitter war kollabierbar (Qt-
Default) und die Kacheln hatten eine harte Mindesthoehe von EINER ganzen
Reihe (~247 px). In einem 800-px-Fenster bleiben dem Splitter ~330 px —
Playlist-Minimum (270) + Handle + Upgrades-Minimum (101) passen kaum
hinein: jenseits der ~30 px Spielraum sprang der Splitter auf 0 (Panel
weg) bzw. auf "alles" (Panel riesig), und weil die Kacheln ihr Minimum
nicht unterschreiten durften, ragten sie unten aus ihrem Container heraus
(abgeschnitten, Scrollbar-Ende unsichtbar, letzte Reihe nie erreichbar).

Fix: Splitter nicht kollabierbar (wie der Content-Splitter im MainWindow),
Kachel-Mindesthoehe = halbe Kachel (scrollt), Upgrades-Panel ~3 Zeilen,
Auto-Beenden-Kaestchen NICHT in einer eigenen Zeile unter dem Splitter.
Geprueft in zwei Geometrien: 1300x536 (800-px-Fenster) und 1052x496 — das
ist die Seite bei der App-Mindestfenstergroesse 1100x750, wo der Hero-
Untertitel des Finders dreizeilig umbricht (Review 22.09.2026).

Seit 19.12.2026 ist das untere Panel beider Seiten eingeklappt (nur seine
Kopfzeile ist sichtbar, tests/test_collapsed_bottom_panels.py). Dieselben
Pruefungen laufen deshalb je Seite zweimal: eingeklappt (der Startzustand)
und ausgeklappt (…AusgeklapptTests) — ausgeklappt ist die Seite so hoch
besetzt wie vor dem Umbau, und genau dort ragten die Kacheln einmal heraus.

Lauf: QT_QPA_PLATFORM=offscreen py -m pytest tests/test_playlist_splitter_layout.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest

try:
    from PySide6.QtWidgets import QApplication, QSplitter
    from PySide6.QtTest import QTest
    _QT_OK = True
except Exception:
    _QT_OK = False


TRACKS = [
    {"id": f"id{i}", "title": f"Track {i} - Extended Mix", "artist": f"Artist {i}",
     "duration_ms": 200_000, "cover_url": None}
    for i in range(40)
]

# (Breite, Hoehe) der Seite: 800-px-Fenster und App-Mindestfenster 1100x750.
GEOMETRIES = ((1300, 536), (1052, 496))


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class _SplitterBase(unittest.TestCase):
    PAGE_MODULE = ""
    PAGE_CLASS = ""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        # Echtes App-Stylesheet: Schrift-/Paddingwerte bestimmen, wie hoch
        # Hero, Statuszeile und Kacheltext werden.
        from musicautomate.gui import styles
        cls.app.setStyleSheet(styles.themed_stylesheet())

    @classmethod
    def tearDownClass(cls):
        cls.app.setStyleSheet("")

    def _make_page(self, width, height):
        import importlib
        module = importlib.import_module(self.PAGE_MODULE)
        page = getattr(module, self.PAGE_CLASS)()
        page.resize(width, height)
        page.show()
        QTest.qWait(50)
        page._playlist_table.set_tracks([dict(t) for t in TRACKS])
        QTest.qWait(250)   # QListView (IconMode/Adjust) layoutet verzoegert
        self.addCleanup(self._teardown, page)
        return page

    def _teardown(self, page):
        page.close()
        page.stop_workers()
        page.setParent(None)
        page.deleteLater()
        self.app.processEvents()

    @staticmethod
    def _bottom_in(page, widget) -> int:
        return widget.mapTo(page, widget.rect().bottomLeft()).y()

    def _each(self):
        for width, height in GEOMETRIES:
            page = self._make_page(width, height)
            with self.subTest(geometry=f"{width}x{height}"):
                yield page, page.findChild(QSplitter)

    def test_splitter_kollabiert_nicht(self):
        for page, splitter in self._each():
            self.assertFalse(splitter.childrenCollapsible())

    def test_playlist_ragt_nicht_aus_ihrem_container(self):
        for page, splitter in self._each():
            tiles = page._playlist_table
            container = splitter.widget(0)
            self.assertLessEqual(
                self._bottom_in(page, tiles), self._bottom_in(page, container),
                "Kacheln ragen unten aus dem Playlist-Container (abgeschnitten)")
            self.assertLessEqual(self._bottom_in(page, container), page.height())
            self.assertEqual(tiles.visibleRegion().boundingRect().height(), tiles.height(),
                             "Kacheln teilweise unsichtbar (geclippt)")

    def test_beide_bereiche_passen_in_die_seite(self):
        for page, splitter in self._each():
            total = splitter.height()
            mins = sum(splitter.widget(i).minimumSizeHint().height() for i in range(splitter.count()))
            self.assertLessEqual(mins + splitter.handleWidth(), total,
                                 f"Mindesthoehen ({mins}) passen nicht in den Splitter ({total})")
            lower = splitter.widget(splitter.count() - 1)
            self.assertLessEqual(self._bottom_in(page, lower), page.height(),
                                 "unterer Bereich ragt aus der Seite")

    def test_ziehen_laesst_kein_panel_verschwinden(self):
        for page, splitter in self._each():
            total = splitter.height()
            for pos in (total - 5, total // 2, 60, 5):
                splitter.moveSplitter(pos, 1)
                self.app.processEvents()
                sizes = splitter.sizes()
                self.assertTrue(all(s > 0 for s in sizes), f"Panel kollabiert bei pos={pos}: {sizes}")
            # Nach ganz oben und wieder runter: beide Bereiche noch da, Playlist scrollbar.
            splitter.moveSplitter(total // 2, 1)
            QTest.qWait(250)
            tiles = page._playlist_table
            self.assertTrue(all(s > 0 for s in splitter.sizes()))
            self.assertLessEqual(self._bottom_in(page, tiles), self._bottom_in(page, splitter.widget(0)))
            self.assertGreater(tiles.verticalScrollBar().maximum(), 0, "Playlist nicht scrollbar")


class FinderSplitterTests(_SplitterBase):
    PAGE_MODULE = "musicautomate.gui.pages.finder_page"
    PAGE_CLASS = "FinderPage"


class DownloadSplitterTests(_SplitterBase):
    PAGE_MODULE = "musicautomate.gui.pages.download_page"
    PAGE_CLASS = "DownloadPage"


class _Ausgeklappt:
    """Unteres Panel ausgeklappt: Kopfzeile + Inhalt wie vor dem 19.12.2026."""
    TOGGLE = ""
    CONTENT = ""

    def _make_page(self, width, height):
        page = super()._make_page(width, height)
        from PySide6.QtCore import Qt
        QTest.mouseClick(getattr(page, self.TOGGLE), Qt.MouseButton.LeftButton)
        QTest.qWait(250)
        self.assertTrue(getattr(page, self.CONTENT).isVisible(), "Vorbedingung: Panel ausgeklappt")
        return page

    def test_das_panel_hat_kopfzeile_und_inhalt(self):
        for page, splitter in self._each():
            lower = splitter.widget(1)
            self.assertGreaterEqual(getattr(page, self.CONTENT).height(), 60)
            self.assertGreaterEqual(lower.height(), getattr(page, self.TOGGLE).height() + 60)


class FinderSplitterAusgeklapptTests(_Ausgeklappt, FinderSplitterTests):
    TOGGLE = "_upgrades_toggle"
    CONTENT = "_upgrades_text"


class DownloadSplitterAusgeklapptTests(_Ausgeklappt, DownloadSplitterTests):
    TOGGLE = "_results_toggle"
    CONTENT = "_table"


del _SplitterBase


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class TilesMinimumHeightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_mindesthoehe_ist_eine_halbe_kachel_nicht_eine_reihe(self):
        from musicautomate.gui.widgets.beatport_widgets import PlaylistTiles, TILE_W
        tiles = PlaylistTiles()
        self.addCleanup(tiles.deleteLater)
        self.assertGreaterEqual(tiles.minimumHeight(), TILE_W // 2)
        self.assertLess(tiles.minimumHeight(), tiles.gridSize().height())


if __name__ == "__main__":
    unittest.main()
