"""Das Hauptfenster erscheint erst, wenn es fertig ist (18.10.2026).

Bis dahin lud MainWindow die Startseite (Genre) per QTimer.singleShot(50) NACH
dem ersten Paint: Topbar, Log-Panel und Player-Leiste standen, der
Inhaltsbereich blieb ~0,4 s (Kaltstart: Sekunden) ein leerer Platzhalter, dann
sprang der Hero-Header hinein ("Modul-Header laden halb"). Jetzt:

* prepare_for_show() baut die Startseite synchron (run_app ruft es vor
  showMaximized) — seit 12.11.2026 ist das das ERSTE Modul der Reihenfolge
  aus den Einstellungen (Standard: Extended Finder, davor fest Genre),
* showEvent sichert das ab — auch ein show() ohne Vorbereitung malt nie einen
  Platzhalter,
* die Nach-Start-Timer (Taskleisten-Icon, Tool-Bootstrap) zaehlen erst ab dem
  ERSTEN Anzeigen,
* die Topbar entscheidet ihre Beschriftungen gegen die Ziel-Breite (beim
  Maximieren die Bildschirmbreite, nicht die 1300 px vor dem Maximieren),
* der Sortierpfeil der Tabellen steht schon vor dem ersten Scan-Ergebnis.

Isolierte Config (Temp, kein Keyring) wie tests/test_beatport_wiring.py.
Lauf: QT_QPA_PLATFORM=offscreen python -m pytest tests/test_startup_ready.py
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pathlib
import tempfile
import unittest
from unittest import mock

from musicautomate.core import config as config_mod

try:
    from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QWidget
    _QT_OK = True
except Exception:
    _QT_OK = False


if _QT_OK:
    class _PaintSpy(QObject):
        """Haelt zu jedem Paint-Event der beobachteten Widgets fest, welche
        Seite der Stack gerade zeigt — und ob das noch ein Platzhalter ist."""

        def __init__(self, window, targets):
            super().__init__()
            self._window = window
            self._targets = list(targets)
            self.snapshots: list[tuple[str, str, bool]] = []

        def eventFilter(self, obj, event):
            if event.type() == QEvent.Type.Paint and any(obj is t for t in self._targets):
                w = self._window
                current = w._stack.currentWidget()
                placeholder = any(current is ph for ph in w._placeholders.values())
                self.snapshots.append((
                    obj.objectName() or type(obj).__name__,
                    type(current).__name__,
                    placeholder,
                ))
            return False


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class _WindowBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        for p in (
            mock.patch.object(config_mod, "CONFIG_FILE", pathlib.Path(self._tmp.name) / "config.json"),
            mock.patch.object(config_mod, "_keyring", return_value=None),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self._reset_singleton)
        self._reset_singleton()
        self.addCleanup(self.app.setStyleSheet, "")
        cfg = config_mod.Config()
        for key in ("music_dir", "library_dir", "dump_dir"):
            path = pathlib.Path(self._tmp.name) / key
            path.mkdir(exist_ok=True)
            cfg[key] = str(path)
        from musicautomate.gui import styles
        self.app.setStyleSheet(styles.themed_stylesheet())

    @staticmethod
    def _reset_singleton():
        config_mod.Config._instance = None
        config_mod.Config._data = {}

    def _window(self):
        from musicautomate.gui.main_window import MainWindow
        w = MainWindow()
        self.addCleanup(self._dispose, w)
        return w

    def _spy(self, w):
        targets = [w, w.centralWidget()]
        if getattr(w, "_topbar", None) is not None:
            targets.append(w._topbar)
        spy = _PaintSpy(w, targets)
        self.app.installEventFilter(spy)
        self.addCleanup(self.app.removeEventFilter, spy)
        return spy

    @staticmethod
    def _dispose(w):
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
            QCoreApplication.processEvents()
            w.close()
            w.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


class FirstFrameTests(_WindowBase):
    """Startseite = erstes Modul der Reihenfolge (Einstellungen > Modul-
    Reihenfolge). Hier mit dem Standard: Extended Finder. Die Unterklasse
    GenreFirstFrameTests laesst dieselben Tests mit Genre als Startseite
    laufen (die Reihenfolge bis 12.11.2026)."""
    MODULE_ORDER: list | None = None      # None = Standard-Reihenfolge
    START_PAGE = "FinderPage"

    def setUp(self):
        super().setUp()
        if self.MODULE_ORDER is not None:
            from musicautomate.core import module_order
            module_order.save_module_order(self.MODULE_ORDER)

    def test_constructor_stays_cheap_no_page_built(self):
        """Der Konstruktor baut nur das Chrome — die Startseite kommt mit
        prepare_for_show()/showEvent (Tests und Skripte bauen MainWindow oft)."""
        w = self._window()
        self.assertEqual(w._pages, {})
        self.assertTrue(any(w._stack.currentWidget() is ph for ph in w._placeholders.values()))

    def test_prepare_for_show_builds_first_page_synchronously(self):
        w = self._window()
        start = w.start_page_index()
        w.prepare_for_show()
        self.assertIn(start, w._pages)
        self.assertIs(w._stack.currentWidget(), w._pages[start])
        self.assertNotIn(start, w._placeholders)
        self.assertEqual(type(w._pages[start]).__name__, self.START_PAGE)
        self.assertEqual(w._button_group.checkedId(), start, "Tab der Startseite ist markiert")

    def test_prepare_for_show_is_idempotent(self):
        w = self._window()
        start = w.start_page_index()
        w.prepare_for_show()
        page, count = w._pages[start], w._stack.count()
        w.prepare_for_show()
        self.assertIs(w._pages[start], page)
        self.assertEqual(w._stack.count(), count)
        self.assertEqual(len(w._pages), 1)

    def test_prepared_window_never_paints_a_placeholder(self):
        w = self._window()
        w.prepare_for_show()
        spy = self._spy(w)
        w.show()
        QTest.qWait(150)
        self.assertTrue(spy.snapshots, "kein Paint-Event beobachtet")
        self.assertFalse(
            [s for s in spy.snapshots if s[2]],
            f"Platzhalter gemalt: {spy.snapshots}",
        )
        self.assertTrue(all(s[1] == self.START_PAGE for s in spy.snapshots), spy.snapshots)

    def test_show_without_prepare_builds_first_page_before_first_paint(self):
        """showEvent liegt vor dem ersten Paint: wer prepare_for_show()
        vergisst, bekommt trotzdem keinen leeren Inhaltsbereich zu sehen."""
        w = self._window()
        start = w.start_page_index()
        self.assertNotIn(start, w._pages)
        spy = self._spy(w)
        w.show()
        QTest.qWait(150)
        self.assertIn(start, w._pages)
        self.assertEqual(type(w._pages[start]).__name__, self.START_PAGE)
        self.assertTrue(spy.snapshots, "kein Paint-Event beobachtet")
        self.assertFalse([s for s in spy.snapshots if s[2]], spy.snapshots)

    def test_later_show_events_keep_the_current_page(self):
        """Der Absicherungs-Pfad greift nur, solange ein Platzhalter aktuell
        ist — hide()/show() darf nicht auf die Startseite zurueckspringen."""
        w = self._window()
        w.prepare_for_show()
        w.show()
        QTest.qWait(30)
        w._switch_page(8)  # Einstellungen (seit dem Modul Auto-Cue)
        settings = w._pages[8]
        w.hide()
        w.show()
        QTest.qWait(30)
        self.assertIs(w._stack.currentWidget(), settings)


class GenreFirstFrameTests(FirstFrameTests):
    """Dieselben Tests mit Genre als erstem Modul — plus der Genre-eigene
    Erst-Frame-Test (Scan-Ergebnis aendert keine Geometrie)."""
    MODULE_ORDER = ["genre", "cover", "mp3gain", "export", "download", "finder", "watcher"]
    START_PAGE = "GenrePage"

    def test_hero_header_geometry_is_final_at_first_frame(self):
        """Der Hero-Header darf nach dem ersten Frame nicht mehr springen: das
        Scan-Ergebnis fuellt Tabelle und Statustext ('N Dateien gefunden'),
        aendert aber keine Geometrie. Erst den echten (leeren) Scan abwarten,
        dann einen Payload synchron einspielen — so haengt der Test nicht am
        Worker-Timing und der Statuswechsel ist garantiert."""
        from musicautomate.core.i18n import t
        w = self._window()
        w.prepare_for_show()
        w.show()
        QCoreApplication.processEvents()
        page = w._pages[0]
        hero = page._hero
        # PySide6 kennt kein QTest.qWaitFor — von Hand pollen.
        for _ in range(300):
            if hero.status.text() != t("Lade Dateien..."):
                break
            QTest.qWait(10)
        self.assertNotEqual(
            hero.status.text(), t("Lade Dateien..."),
            "Scan des leeren Verzeichnisses kam nicht an",
        )
        geometry = lambda: (hero.geometry(), hero.title.geometry(),
                            hero.status.geometry(), hero.stat.geometry())
        before = geometry()
        status_before = hero.status.text()
        music = pathlib.Path(config_mod.Config()["music_dir"])
        page._populate_from_payload(
            [(str(music / f"{n}.mp3"), "Techno", f"Artist {n}", None) for n in range(3)]
        )
        QTest.qWait(50)
        self.assertEqual(page._table.rowCount(), 3)
        self.assertNotEqual(hero.status.text(), status_before)
        self.assertEqual(geometry(), before)


class FinderStartPageHeaderTests(_WindowBase):
    """Standard-Startseite Extended Finder (seit 12.11.2026): auch hier darf
    der Hero-Header nach dem ersten Frame nicht mehr springen, wenn die
    Playlist-Vorschau eintrifft (Gegenstueck zum Genre-Test oben). Token und
    Playlist sind gestubbt — kein Netz, kein Vault."""

    def test_hero_header_geometry_is_final_at_first_frame(self):
        import threading
        import time
        from musicautomate.core.i18n import t
        from musicautomate.gui.pages import spotify_page as sp
        gate = threading.Event()
        tracks = [{"id": str(i), "title": f"Titel {i}", "artist": f"Artist {i}", "remixer": "",
                   "duration_ms": 200000, "cover_url": None} for i in range(40)]

        def fake_load(log=None, cancel_check=None):
            gate.wait(5)        # Event.wait gibt den GIL frei
            return tracks

        patches = (
            mock.patch.object(sp, "has_cached_spotify_token", return_value=True),
            mock.patch.object(sp, "load_playlist_entries", side_effect=fake_load),
            mock.patch.object(sp, "AppLogger"),
        )
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(gate.set)

        w = self._window()
        w.prepare_for_show()
        w.show()
        QCoreApplication.processEvents()
        page = w._pages[w.start_page_index()]
        self.assertEqual(type(page).__name__, "FinderPage")
        hero = page._hero
        self.assertEqual(page._status.text(), t("Lade Spotify-Playlist..."))
        self.assertTrue(page._is_loading(), "Lade-Animation laeuft schon im ersten Frame")
        container = page._playlist_table.parentWidget()
        geometry = lambda: (hero.geometry(), hero.title.geometry(), hero.subtitle.geometry(),
                            container.geometry().topLeft())
        before = geometry()

        gate.set()
        deadline = time.monotonic() + 5
        while page._status.text() == t("Lade Spotify-Playlist...") and time.monotonic() < deadline:
            QCoreApplication.processEvents()
            time.sleep(0.005)       # nicht QTest.qWait: der Worker braucht den GIL
        QTest.qWait(50)
        self.assertEqual(page._status.text(), t("Playlist: {count} Tracks").format(count=40))
        self.assertFalse(page._is_loading())
        self.assertEqual(geometry(), before)


class GenreStatusSettlesTests(_WindowBase):
    def _page(self):
        from musicautomate.gui.pages.genre_page import GenrePage
        page = GenrePage()

        def dispose():
            page.stop_workers()
            QCoreApplication.processEvents()
            page.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

        self.addCleanup(dispose)
        return page

    def test_empty_music_dir_status_settles_after_scan(self):
        """Vorbestehend, im Review 18.10.2026 gefunden: mit leerem music_dir
        blieb der Hero-Status fuer immer bei 'Lade Dateien...' — der leere
        Payload entsprach der leeren Tabelle, _populate_from_payload stieg vor
        dem Statustext aus. Genau dieser Zustand ist der Startbildschirm."""
        from musicautomate.core.i18n import t
        page = self._page()
        page._on_discovery_started()
        page._populate_from_payload([])
        self.assertEqual(page._status.text(), t("Keine Dateien im Verzeichnis"))

    def test_matching_rescan_keeps_run_result_text(self):
        """Der Rescan nach dem eigenen Tag-Write liefert denselben Payload wie
        die Tabelle — ein Lauf-Ergebnis in der Statuszeile darf er nicht durch
        die Dateianzahl ersetzen."""
        page = self._page()
        payload = [("a.mp3", "Techno", "A", None), ("b.mp3", None, "B", None)]
        page._populate_from_payload(payload)
        page._status.setText("Fertig: 1/2 Genres erkannt")
        page._populate_from_payload(payload)
        self.assertEqual(page._status.text(), "Fertig: 1/2 Genres erkannt")


class PostShowTimerTests(_WindowBase):
    def test_startup_timers_count_from_first_show_only(self):
        w = self._window()
        w.BOOTSTRAP_DELAY_MS = 20
        w.TASKBAR_ICON_RETRY_MS = 20
        with mock.patch.object(w, "_reapply_taskbar_icon") as icon, \
                mock.patch.object(w, "_start_tool_bootstrap") as boot:
            QTest.qWait(80)
            icon.assert_not_called()
            boot.assert_not_called()
            w.show()
            QTest.qWait(120)
            self.assertEqual(icon.call_count, 2)
            boot.assert_called_once()
            w.hide()
            w.show()
            QTest.qWait(120)
            self.assertEqual(icon.call_count, 2, "nur beim ERSTEN Anzeigen")
            boot.assert_called_once()

    def test_bootstrap_seam_still_honours_env_guard(self):
        """tests/conftest.py setzt MUSICAUTOMATE_NO_BOOTSTRAP=1 — der Guard
        muss in _start_tool_bootstrap bleiben, egal von wo es gestartet wird."""
        w = self._window()
        self.assertNotEqual(os.environ.get("MUSICAUTOMATE_NO_BOOTSTRAP", ""), "")
        w._start_tool_bootstrap()
        self.assertIsNone(getattr(w, "_tool_bootstrap_worker", None))


class TopbarTargetWidthTests(_WindowBase):
    def setUp(self):
        super().setUp()
        from musicautomate.gui import styles
        if styles.LAYOUT != "topbar":
            self.skipTest("Sidebar-Layout aktiv")

    def test_fit_topbar_accepts_explicit_width(self):
        w = self._window()
        tabs = [b for b in w._nav_buttons if b.property("i18n_key")]
        w._fit_topbar(1100)
        self.assertTrue(w._topbar_compact)
        self.assertTrue(all(b.text() == "" for b in tabs))
        w._fit_topbar(5000)
        self.assertFalse(w._topbar_compact)
        self.assertTrue(all(b.text() for b in tabs))

    def test_target_width_is_screen_width_when_maximizing(self):
        w = self._window()
        self.assertEqual(w._target_fit_width(), w.width())
        w.setWindowState(Qt.WindowState.WindowMaximized)
        screen = w.screen() or QGuiApplication.primaryScreen()
        self.assertEqual(w._target_fit_width(), screen.availableGeometry().width())


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class SortIndicatorBeforeDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_default_sort_indicator_is_visible_before_rows_arrive(self):
        """Bis 18.10.2026 erschien der Pfeil erst mit reapply_sort() nach dem
        ersten Befuellen — der Tabellenkopf sprang nach dem Scan um."""
        from musicautomate.gui.widgets.auto_row_table import AutoRowTable
        table = AutoRowTable()
        table.setColumnCount(3)
        table.enable_click_sort(default_col=1, no_sort_cols={0})
        header = table.horizontalHeader()
        self.assertTrue(header.isSortIndicatorShown())
        self.assertEqual(header.sortIndicatorSection(), 1)
        self.assertEqual(header.sortIndicatorOrder(), Qt.SortOrder.AscendingOrder)
        table.deleteLater()

    def test_no_default_means_no_indicator(self):
        from musicautomate.gui.widgets.auto_row_table import AutoRowTable
        table = AutoRowTable()
        table.setColumnCount(2)
        table.enable_click_sort()
        self.assertFalse(table.horizontalHeader().isSortIndicatorShown())
        table.deleteLater()


if __name__ == "__main__":
    unittest.main()
