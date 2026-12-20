"""Spaltenbreiten aller Tabellen per Maus verstellbar und ueber den
Programmschluss hinaus gemerkt (AutoRowTable.enable_persistent_widths,
Stand 01.11.2026).

Lauf: QT_QPA_PLATFORM=offscreen py -m pytest tests/test_table_column_widths.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest import mock

try:
    from PySide6.QtWidgets import QApplication, QHeaderView, QTableWidgetItem
    _QT_OK = True
except Exception:
    _QT_OK = False


class _Cfg:
    """Config-Fake: get/set/save wie core.config.Config."""

    def __init__(self):
        self.data = {}
        self.saves = 0

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value

    def save(self):
        self.saves += 1


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class PersistentWidthsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from musicautomate.gui.widgets import auto_row_table as art
        self.art = art
        self.cfg = _Cfg()
        patcher = mock.patch.object(art, "Config", lambda: self.cfg)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _dispose(self, table):
        """Tabelle SOFORT abbauen. deleteLater() allein reicht nicht: der
        DeferredDelete wird von processEvents() nicht verarbeitet, die Tabelle
        lebt in den naechsten Test hinein und ihr 400-ms-Save-Timer (nach
        resizeSection ohne flush) schreibt dort in die frische Config
        ('p': {'1': 187} in test_user_resize_is_saved_and_restored, 08.11.2026)."""
        from PySide6.QtCore import QEvent
        timer = getattr(table, "_save_widths_timer", None)
        if timer is not None:
            timer.stop()
        table.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def _table(self, key="t", saved=None):
        from musicautomate.gui.widgets.auto_row_table import AutoRowTable
        if saved is not None:
            self.cfg.data["table_column_widths"] = {key: saved}
        table = AutoRowTable()
        table.setColumnCount(4)
        table.setHorizontalHeaderLabels(["Datei", "Genre", "Quelle", "Cover"])
        h = table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        table.setColumnWidth(3, 60)
        table.enable_persistent_widths(key)
        table.resize(800, 300)
        table.show()
        self.app.processEvents()
        self.addCleanup(self._dispose, table)
        return table

    def _fill(self, table, rows):
        table.setRowCount(0)
        for r, cells in enumerate(rows):
            table.insertRow(r)
            for c, text in enumerate(cells):
                table.setItem(r, c, QTableWidgetItem(text))
        self.app.processEvents()
        self.app.processEvents()

    def test_content_columns_become_interactive_stretch_and_fixed_stay(self):
        table = self._table()
        h = table.horizontalHeader()
        self.assertEqual(h.sectionResizeMode(0), QHeaderView.ResizeMode.Stretch)
        self.assertEqual(h.sectionResizeMode(1), QHeaderView.ResizeMode.Interactive)
        self.assertEqual(h.sectionResizeMode(2), QHeaderView.ResizeMode.Interactive)
        self.assertEqual(h.sectionResizeMode(3), QHeaderView.ResizeMode.Fixed)
        self.assertEqual(table.columnWidth(3), 60)

    def _page_like_table(self, key="p", saved=None):
        """Wie die Pages: Stretch-'Datei' + ResizeToContents, letzte Spalte
        NICHT Fixed -> die Datei-Spalte wird verstellbar."""
        from musicautomate.gui.widgets.auto_row_table import AutoRowTable
        if saved is not None:
            self.cfg.data["table_column_widths"] = {key: saved}
        table = AutoRowTable()
        table.setColumnCount(3)
        table.setHorizontalHeaderLabels(["Datei", "Genre", "Quelle"])
        h = table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        table.enable_persistent_widths(key)
        table.resize(800, 300)
        table.show()
        self.app.processEvents()
        self.addCleanup(self._dispose, table)
        return table

    def test_file_column_becomes_resizable_and_fills_until_touched(self):
        # Anlass (01.11.2026): die Breite der Datei-Spalte war nicht einstellbar.
        table = self._page_like_table()
        h = table.horizontalHeader()
        self.assertEqual(h.sectionResizeMode(0), QHeaderView.ResizeMode.Interactive)
        self.assertTrue(h.stretchLastSection())
        self._fill(table, [("a.mp3", "House", "manual")])
        viewport = table.viewport().width()
        total = sum(table.columnWidth(c) for c in range(3))
        self.assertGreater(table.columnWidth(0), 200)
        self.assertLessEqual(total, viewport)
        # Fenster breiter -> Datei-Spalte waechst mit (wie Stretch frueher).
        before = table.columnWidth(0)
        table.resize(1100, 300)
        self.app.processEvents()
        self.assertGreater(table.columnWidth(0), before)

    def test_user_width_of_file_column_is_saved_and_kept_on_resize(self):
        table = self._page_like_table()
        self._fill(table, [("a.mp3", "House", "manual")])
        table.horizontalHeader().resizeSection(0, 250)
        table.flush_widths()
        self.assertEqual(self.cfg.data["table_column_widths"]["p"], {"0": 250})
        table.resize(1100, 300)
        self.app.processEvents()
        self.assertEqual(table.columnWidth(0), 250)
        table2 = self._page_like_table(saved={"0": 250})
        self._fill(table2, [("a.mp3", "House", "manual")])
        self.assertEqual(table2.columnWidth(0), 250)

    def test_dragging_another_column_refits_the_file_column(self):
        # Audit 01.11.2026: den freien Platz nimmt "Datei", nicht die letzte Spalte.
        table = self._page_like_table()
        self._fill(table, [("a.mp3", "House", "manual")])
        file_before = table.columnWidth(0)
        last_before = table.columnWidth(2)
        table.horizontalHeader().resizeSection(1, table.columnWidth(1) + 120)
        self.app.processEvents()
        self.app.processEvents()
        self.assertLess(table.columnWidth(0), file_before)
        self.assertAlmostEqual(table.columnWidth(2), last_before, delta=4)

    def test_empty_table_fits_header_text(self):
        # Review 01.11.2026: Interactive-Spalten standen vor dem ersten
        # Befuellen auf Qts 100-px-Default und schnitten lange Kopfzeilen ab.
        from musicautomate.gui.widgets.auto_row_table import AutoRowTable
        table = AutoRowTable()
        table.setColumnCount(2)
        table.setHorizontalHeaderLabels(["Datei", "Anpassung (dB) sehr lange Überschrift"])
        h = table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        table.enable_persistent_widths("empty")
        self.addCleanup(self._dispose, table)
        self.assertGreater(table.columnWidth(1), 100)

    def test_auto_columns_follow_content_until_touched(self):
        table = self._table()
        self._fill(table, [("a.mp3", "House", "manual", "")])
        narrow = table.columnWidth(1)
        self._fill(table, [("a.mp3", "Happy Hardcore Extended Edition", "manual", "")])
        self.assertGreater(table.columnWidth(1), narrow)

    def test_user_resize_is_saved_and_restored(self):
        table = self._table()
        self._fill(table, [("a.mp3", "House", "manual", "")])
        table.horizontalHeader().resizeSection(1, 333)  # wie ein Maus-Drag
        table.flush_widths()
        self.assertEqual(self.cfg.data["table_column_widths"], {"t": {"1": 333}})
        self.assertEqual(self.cfg.saves, 1)
        # Neustart: neue Tabelle, Breite kommt aus der Config.
        table2 = self._table(saved={"1": 333})
        self.assertEqual(table2.columnWidth(1), 333)
        # ... und ein Befuellen passt die Nutzer-Spalte NICHT mehr an.
        self._fill(table2, [("a.mp3", "Happy Hardcore Extended Edition", "manual", "")])
        self.assertEqual(table2.columnWidth(1), 333)

    def test_save_is_debounced_and_flushed_on_hide(self):
        table = self._table()
        table.horizontalHeader().resizeSection(2, 222)
        self.assertEqual(self.cfg.saves, 0)  # entprellt
        table.hide()
        self.assertEqual(self.cfg.data["table_column_widths"]["t"], {"2": 222})

    def test_stretch_and_fixed_columns_are_never_saved(self):
        table = self._table()
        table.horizontalHeader().resizeSection(0, 500)
        table.horizontalHeader().resizeSection(3, 90)
        table.flush_widths()
        self.assertEqual(self.cfg.data.get("table_column_widths", {}), {})

    def test_reset_clears_saved_widths_and_autosizes_again(self):
        table = self._table(saved={"1": 333})
        self._fill(table, [("a.mp3", "House", "manual", "")])
        self.assertEqual(table.columnWidth(1), 333)
        table.reset_column_widths()
        self.assertNotEqual(table.columnWidth(1), 333)
        self.assertNotIn("t", self.cfg.data.get("table_column_widths", {}))

    def test_saved_widths_of_other_tables_are_kept(self):
        self.cfg.data["table_column_widths"] = {"other": {"1": 100}}
        table = self._table()
        table.horizontalHeader().resizeSection(1, 200)
        table.flush_widths()
        self.assertEqual(self.cfg.data["table_column_widths"],
                         {"other": {"1": 100}, "t": {"1": 200}})

    def test_garbage_in_config_is_ignored(self):
        table = self._table(saved={"x": "y", "1": -5, "99": 100})
        self.assertNotIn(1, table._user_cols)
        self.assertEqual(table._user_cols, set())

    # --- Untergrenze: keine ziehbare Spalte schmaler als ihr Kopf (Stand 05.12.2026) ---

    def test_drag_below_header_stops_at_header_and_keeps_the_wish(self):
        table = self._page_like_table()
        self._fill(table, [["a.mp3", "Techno", "Beatport"]])
        need = table.header_width_hint(1)
        # Qt selbst kennt nur eine Mindestbreite fuer alle Spalten; der Wunsch liegt darueber, unter dem Kopf
        wish = max(table.horizontalHeader().minimumSectionSize(), need - 7)
        self.assertLess(wish, need)
        table.horizontalHeader().resizeSection(1, wish)   # wie ein Maus-Zug
        self.assertEqual(table.columnWidth(1), need)
        table.flush_widths()
        self.assertEqual(self.cfg.data["table_column_widths"]["p"], {"1": wish})
        # auch die Datei-Spalte (Fuell-Spalte) endet an ihrem Kopf
        table.horizontalHeader().resizeSection(0, 5)
        self.assertEqual(table.columnWidth(0), table.header_width_hint(0))
        # Zuruecksetzen verwirft auch den Wunsch
        table.reset_column_widths()
        self.app.processEvents()
        self.assertNotIn("p", self.cfg.data.get("table_column_widths", {}))
        self.assertEqual(table._user_widths, {})
        self.assertGreaterEqual(table.columnWidth(1), need)

    def test_saved_width_below_header_follows_the_header(self):
        """Eine gemerkte Breite unter dem Kopf: angezeigt wird der Kopf; wird
        der Kopftext laenger, waechst die Spalte, wird er kuerzer, gibt sie
        den Platz zurueck - nie unter die gemerkte Breite."""
        table = self._page_like_table(saved={"1": 30})
        self.assertEqual(table.columnWidth(1), table.header_width_hint(1))
        self.assertGreater(table.columnWidth(1), 30)
        table.horizontalHeaderItem(1).setText("Ein sehr langer Spaltenkopf")
        self.app.processEvents()
        self.app.processEvents()
        wide = table.header_width_hint(1)
        self.assertEqual(table.columnWidth(1), wide)
        table.horizontalHeaderItem(1).setText("")
        self.app.processEvents()
        self.app.processEvents()
        self.assertEqual(table.columnWidth(1), max(30, table.header_width_hint(1)))
        self.assertLess(table.columnWidth(1), wide)
        table.flush_widths()
        self.assertEqual(self.cfg.data["table_column_widths"]["p"], {"1": 30})

    def test_table_without_saved_widths_has_the_same_floor(self):
        """PlaylistTable im Finder: ziehbare Spalten ohne Key. Der Zug endet
        am Kopf, nichts wird gemerkt; waechst der Kopf (Schrift), waechst die
        Spalte mit. Fixed-Spalten bleiben, wie die Seite sie setzt."""
        from musicautomate.gui.widgets.auto_row_table import AutoRowTable
        table = AutoRowTable()
        table.setColumnCount(3)
        table.setHorizontalHeaderLabels(["Titel", "Artist", "Länge"])
        h = table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        table.setColumnWidth(1, 160)
        h.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        table.setColumnWidth(2, 61)
        table.resize(600, 300)
        table.show()
        self.app.processEvents()
        self.addCleanup(self._dispose, table)
        self.assertEqual(table.columnWidth(1), 160)
        need = table.header_width_hint(1)
        h.resizeSection(1, 5)
        self.assertEqual(table.columnWidth(1), need)
        h.resizeSection(1, need + 50)
        self.assertEqual(table.columnWidth(1), need + 50)
        self.assertEqual(table.columnWidth(2), 61)
        self.assertEqual(self.cfg.data, {})
        h.resizeSection(1, 5)
        table.setStyleSheet("QHeaderView::section { font-size: 40px; padding: 4px 30px; }")
        self.app.processEvents()
        self.app.processEvents()
        bigger = table.header_width_hint(1)
        self.assertGreater(bigger, need)
        self.assertEqual(table.columnWidth(1), bigger)
        self.assertEqual(self.cfg.data, {})

    def test_playlist_table_keeps_interactive_defaults_without_key(self):
        from musicautomate.gui.widgets.playlist_table import PlaylistTable
        table = PlaylistTable()
        self.addCleanup(self._dispose, table)
        self.assertIsNone(table._widths_key)
        table2 = PlaylistTable(widths_key="skip_list")
        self.addCleanup(self._dispose, table2)
        self.assertEqual(table2._widths_key, "skip_list")
        self.assertEqual(table2._default_widths, {2: 160, 3: 180})


class I18nParityTests(unittest.TestCase):
    def test_reset_label_has_english_mapping(self):
        from musicautomate.core.i18n import _EN
        self.assertIn("Spaltenbreiten zurücksetzen", _EN)


if __name__ == "__main__":
    unittest.main()
