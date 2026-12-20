"""MainWindow <-> Beatport-Bausteine: Player-Leiste, Stop-Routing, Topbar-Fit,
Genre-Quellen-Badges, Settings-Gruppe (Review 06.09.2026).

Isolierte Config (Temp-Datei, kein Keyring), damit MainWindow keine echten
Pfade (z. B. Cloud-Laufwerk) anfasst. Lauf: QT_QPA_PLATFORM=offscreen py -m pytest tests/test_beatport_wiring.py
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pathlib
import tempfile
import unittest
from unittest import mock

from musicautomate.core import config as config_mod

try:
    from PySide6.QtWidgets import QApplication, QGroupBox
    from PySide6.QtTest import QTest
    _QT_OK = True
except Exception:
    _QT_OK = False


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class _WindowBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        # Cleanups laufen LIFO und NACH tearDown: die Fenster (_dispose, spaeter
        # registriert) werden entsorgt, solange CONFIG_FILE noch gepatcht ist —
        # vorher schrieben stehengebliebene Fenster (Timer, Signal-Verbindungen)
        # die echte config.json (Review 26.09.2026).
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._patches = [
            mock.patch.object(config_mod, "CONFIG_FILE", pathlib.Path(self._tmp.name) / "config.json"),
            mock.patch.object(config_mod, "_keyring", return_value=None),
        ]
        for p in self._patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self._reset_singleton)
        self._reset_singleton()
        # Prozessweites Stylesheet nach dem Test zuruecksetzen, sonst laufen
        # spaetere GUI-Module mit dem Beatport-Theme (Groessen-Assertions!).
        self.addCleanup(self.app.setStyleSheet, "")
        cfg = config_mod.Config()
        cfg["music_dir"] = str(pathlib.Path(self._tmp.name) / "music")
        cfg["library_dir"] = str(pathlib.Path(self._tmp.name) / "lib")
        cfg["dump_dir"] = str(pathlib.Path(self._tmp.name) / "dump")
        os.makedirs(cfg["music_dir"], exist_ok=True)
        from musicautomate.gui import styles
        self.app.setStyleSheet(styles.themed_stylesheet())

    @staticmethod
    def _reset_singleton():
        config_mod.Config._instance = None
        config_mod.Config._data = {}

    def _window(self, width=1400, height=900):
        from musicautomate.gui.main_window import MainWindow
        w = MainWindow()
        w.resize(width, height)
        w.show()
        QTest.qWait(150)
        self.addCleanup(self._dispose, w)
        return w

    @staticmethod
    def _dispose(w):
        from PySide6.QtCore import QCoreApplication, QEvent
        from musicautomate.core import i18n
        try:
            for page in list(w._pages.values()):
                if hasattr(page, "stop_workers"):
                    page.stop_workers()
            try:
                i18n.signals.language_changed.disconnect(w._on_language_changed)
            except (RuntimeError, TypeError):
                pass
        finally:
            # Ausstehende singleShot(0)-Timer der Seiten VOR dem Loeschen
            # feuern lassen (sonst treffen sie spaeter tote C++-Objekte).
            QCoreApplication.processEvents()
            w.close()
            w.deleteLater()
            # DeferredDelete sofort abarbeiten — sonst lebt das Fenster (mit
            # Timern/Signal-Verbindungen) in die naechsten Tests hinein.
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    @staticmethod
    def _dispose_widget(widget):
        """Eigenstaendige Pages wirklich loeschen (deleteLater allein tut das
        auf Event-Loop-Ebene 0 nicht) — solange die Patches noch gelten."""
        from PySide6.QtCore import QCoreApplication, QEvent
        try:
            if hasattr(widget, "stop_workers"):
                widget.stop_workers()
        finally:
            QCoreApplication.processEvents()  # ausstehende singleShot(0)-Timer
            widget.setParent(None)
            widget.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


class PlayerBarWiringTests(_WindowBase):
    def _run(self, page, current, total, status):
        page._set_running(True)
        page._progress_reset(page._progress)
        page._progress.setMaximum(total)
        page._progress.setValue(current)
        page._status.setText(status)
        QTest.qWait(40)

    def test_bar_follows_the_running_page_and_stop_hits_exactly_that_page(self):
        from musicautomate.gui.widgets.beatport_widgets import PlayerBar
        w = self._window()
        self.assertIsInstance(w._player_bar, PlayerBar)
        genre = w._ensure_page(0)
        cover = w._ensure_page(1)
        self._run(cover, 1, 5, "Cover 1/5")
        self._run(genre, 3, 10, "Verarbeite 3/10...")
        self.assertIs(w._running_page, genre)
        self.assertEqual(w._player_bar._sub.text(), "Genre")
        self.assertEqual(w._player_bar._right.text(), "10")
        # Stop trifft die laufende Genre-Page, nicht die zuerst besuchte Cover-Page
        clicks = []
        genre._btn_stopBtn.clicked.connect(lambda: clicks.append("genre"))
        cover._btn_stopBtn.clicked.connect(lambda: clicks.append("cover"))
        w._player_bar._stop.click()
        self.assertEqual(clicks, ["genre"])

    def test_done_of_another_page_does_not_reset_a_running_bar(self):
        w = self._window()
        genre = w._ensure_page(0)
        cover = w._ensure_page(1)
        self._run(genre, 3, 10, "Verarbeite 3/10...")
        # Cover war nie 'running' in der Leiste, meldet aber fertig
        cover._progress_done(cover._progress, success=True)
        QTest.qWait(40)
        self.assertEqual(w._player_bar._badge.text(), "LÄUFT")
        self.assertEqual(w._player_bar._sub.text(), "Genre")
        genre._progress_done(genre._progress, success=True)
        genre._status.setText("Fertig: 10/10")
        QTest.qWait(40)
        self.assertEqual(w._player_bar._badge.text(), "FERTIG")
        self.assertIsNone(w._running_page)

    def test_export_run_offers_no_stop(self):
        w = self._window()
        export = w._ensure_page(2)
        self.assertIsNone(getattr(export, "_btn_stopBtn", None))
        export._progress_reset(export._progress)
        export._progress.setMaximum(9)
        export._progress.setValue(2)
        QTest.qWait(40)
        self.assertEqual(w._player_bar._badge.text(), "LÄUFT")
        self.assertFalse(w._player_bar._stop.isEnabled())

    def test_language_switch_resets_bar(self):
        from musicautomate.core import i18n
        w = self._window()
        genre = w._ensure_page(0)
        self._run(genre, 3, 10, "Verarbeite 3/10...")
        self.assertTrue(w._player_bar._stop.isEnabled())
        try:
            i18n.set_language("en")      # emittiert language_changed -> MainWindow-Handler
            QTest.qWait(60)
            self.assertIsNone(w._running_page)
            self.assertFalse(w._player_bar._stop.isEnabled())
            self.assertEqual(w._player_bar._badge.text(), "READY")
            self.assertEqual(w._player_bar._title.text(), "No run active")
        finally:
            i18n.set_language("de")
            QTest.qWait(30)


class TopbarFitTests(_WindowBase):
    def test_captions_hidden_at_minimum_width_and_shown_when_wide(self):
        from musicautomate.gui import styles
        if styles.LAYOUT != "topbar":
            self.skipTest("Sidebar-Layout aktiv")
        w = self._window(1100, 750)
        QTest.qWait(80)
        tabs = [b for b in w._nav_buttons if b.property("i18n_key")]
        self.assertTrue(w._topbar_compact, "bei 1100px muessen die Beschriftungen weichen")
        self.assertTrue(all(b.text() == "" for b in tabs))
        self.assertTrue(all(b.toolTip() for b in tabs), "Tooltip traegt die Beschriftung")
        # Breit genug fuer alle Beschriftungen (Default-Schrift 17px braucht
        # deutlich mehr als 1375px) -> Beschriftungen wieder da.
        for b in tabs:
            b.setText(b.toolTip())
        need = w._topbar_required_width()
        self.assertGreater(need, 1100)
        w.resize(need + 80, 900)
        QTest.qWait(80)
        self.assertFalse(w._topbar_compact, f"need={need}, width={w.width()}")
        self.assertTrue(all(b.text() for b in tabs))
        self.assertTrue(all(b.toolTip() == "" for b in tabs))


class GenreSourceBadgeTests(_WindowBase):
    def test_scan_sources_map_to_design_labels(self):
        from musicautomate.gui.pages.genre_page import GenrePage
        from musicautomate.gui.widgets.beatport_widgets import classify_badge, GENRE_SOURCE_BADGES
        page = GenrePage()
        self.addCleanup(self._dispose_widget, page)
        page._on_finished({"total": 5, "detected": 3, "results": [
            {"filepath": "a.mp3", "genre": "Techno", "source": "existing", "artist": "A"},
            {"filepath": "b.mp3", "genre": "Hard Techno", "source": "lastfm", "confirmed": True, "artist": "B"},
            {"filepath": "c.mp3", "genre": "Trance", "source": "spotify_artist", "confirmed": True, "artist": "C"},
            {"filepath": "d.mp3", "genre": None, "source": "none", "artist": None},
            {"filepath": "e.mp3", "genre": "CONFLICT", "source": "lastfm", "confirmed": False, "artist": "E"},
        ]})
        cells = [page._table.item(r, 3).text() for r in range(5)]
        self.assertEqual(cells, ["vorbelegt", "Last.fm", "Spotify", "—", "vorbelegt"])
        variants = [classify_badge(c, GENRE_SOURCE_BADGES)[1] for c in cells]
        self.assertEqual(variants, ["warn", "ok", "ok", "bad", "warn"])
        self.assertEqual(classify_badge("manual", GENRE_SOURCE_BADGES), ("Manual", "ok"))


class SettingsSingleAppearanceGroupTests(_WindowBase):
    def test_only_one_appearance_group(self):
        from musicautomate.gui.pages.settings_page import SettingsPage
        from musicautomate.core.i18n import t
        page = SettingsPage()
        self.addCleanup(self._dispose_widget, page)
        groups = [g for g in page.findChildren(QGroupBox) if g.title() == t("Darstellung")]
        self.assertEqual(len(groups), 1, "Installer-Doppelanwendung hatte die Gruppe dupliziert")
        combos = [c for c in page.findChildren(type(page._inputs["ui_gradients"]))
                  if c.count() == 3 and c.itemData(0) == "kräftig"]
        self.assertEqual(len(combos), 1)


if __name__ == "__main__":
    import sys
    import pytest
    sys.exit(pytest.main([__file__, "-q"]))  # nur via pytest: conftest-Isolation
