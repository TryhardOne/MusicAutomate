"""Rechtsklick auf den Tabellenkopf: Spalten ein- und ausblenden.

Anforderung (30.11.2026): ein Rechtsklick auf den Tabellenkopf zeigt eine
Liste der Spalten zum Auswaehlen, damit sich nicht benoetigte Spalten
ausblenden lassen - das schafft auch Platz fuer die Waveform-Spalte.

AutoRowTable (gui/widgets/auto_row_table.py), fuer jede Tabelle mit
enable_persistent_widths(key):
* Das Kopf-Menue listet jede Spalte ankreuzbar, darunter wie bisher
  "Spaltenbreiten zurücksetzen".
* Ausgeblendete Spalten stehen in der Config ("table_hidden_columns", je
  Tabellen-Key eine Liste stabiler Spalten-IDs — nicht Index, nicht Kopftext:
  die Auswahl ueberlebt Sprachwechsel und eine spaeter eingefuegte Spalte).
* Die Hauptspalte (Datei/Track, die Fuell-Spalte) bleibt immer sichtbar.
* Programm (set_column_visible, z.B. "Rechner" im Verlauf) und Nutzer blenden
  unabhaengig voneinander aus: sichtbar ist eine Spalte nur, wenn beide sie
  zeigen.
* Breiten stehen jetzt ebenfalls unter der Spalten-ID; alte Eintraege unter
  der Spaltennummer werden gelesen.

Dazu der Fehler, den das Menue erst ausloest (vor dem Fix
auto_row_table.py _apply_saved_widths/_fit_fill_col/_on_section_resized:
"col == self.columnCount() - 1"): Qt streckt die letzte SICHTBARE Spalte;
war die letzte Spalte ausgeblendet, galt die gestreckte Breite der Nachbarin
als vom Nutzer gezogen, landete in der Config, und die Hauptspalte bekam
keinen Restplatz mehr.

Lauf: QT_QPA_PLATFORM=offscreen py -m pytest tests/test_table_column_menu.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest import mock

try:
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication, QHeaderView, QTableWidgetItem, QWidget
    _QT_OK = True
except Exception:
    _QT_OK = False

from tests.test_table_column_widths import _Cfg

IDS = ("file", "genre", "source", "status")
LABELS = ["Datei", "Genre", "Quelle", "Status"]
FILE, GENRE, SOURCE, STATUS = range(4)
RESET = "Spaltenbreiten zurücksetzen"


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class _Base(unittest.TestCase):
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

    def _dispose(self, widget):
        timer = getattr(widget, "_save_widths_timer", None)
        if timer is not None:
            timer.stop()
        widget.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def _table(self, key="m", ids=IDS, labels=LABELS, width=800, **kw):
        """Wie die Seiten: Stretch-Hauptspalte + ResizeToContents, die letzte
        Spalte wird gestreckt."""
        table = self.art.AutoRowTable()
        table.setColumnCount(len(labels))
        table.setHorizontalHeaderLabels(labels)
        h = table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in range(1, len(labels)):
            h.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        if ids is None:
            table.enable_persistent_widths(key, **kw)
        else:
            table.enable_persistent_widths(key, ids, **kw)
        table.resize(width, 300)
        table.show()
        self.app.processEvents()
        self.addCleanup(self._dispose, table)
        return table

    def _fill(self, table, rows=(("Artist - Track.mp3", "Hardcore", "Last.fm", "ok"),)):
        table.setRowCount(0)
        for r, cells in enumerate(rows):
            table.insertRow(r)
            for c, text in enumerate(cells):
                table.setItem(r, c, QTableWidgetItem(text))
        self.app.processEvents()
        self.app.processEvents()

    def _menu(self, table):
        parent = QWidget()
        self.addCleanup(self._dispose, parent)
        return table.build_header_menu(parent)

    def _action(self, table, text):
        for action in self._menu(table).actions():
            if action.text() == text:
                return action
        self.fail(f"kein Menue-Eintrag {text!r}")

    def _hidden(self):
        return self.cfg.data.get("table_hidden_columns")

    def _widths(self):
        return self.cfg.data.get("table_column_widths")

    def _drag(self, table, col, width):
        table.horizontalHeader().resizeSection(col, width)
        self.app.processEvents()


class HeaderMenuTests(_Base):
    def test_menu_lists_every_column_checkable_then_reset(self):
        table = self._table()
        actions = self._menu(table).actions()
        self.assertEqual([a.text() for a in actions[:4]], LABELS)
        self.assertTrue(all(a.isCheckable() and a.isChecked() for a in actions[:4]))
        self.assertTrue(actions[4].isSeparator())
        self.assertEqual(actions[5].text(), RESET)
        self.assertFalse(actions[5].isCheckable())
        self.assertEqual(len(actions), 6)

    def test_unchecking_hides_the_column_and_saves_its_id(self):
        table = self._table()
        self._action(table, "Genre").trigger()
        self.assertTrue(table.isColumnHidden(GENRE))
        self.assertEqual(self._hidden(), {"m": ["genre"]})
        self.assertGreater(self.cfg.saves, 0, "sofort gespeichert")
        self.assertFalse(self._action(table, "Genre").isChecked())
        self.assertEqual([table.isColumnHidden(c) for c in range(4)], [False, True, False, False])

    def test_checking_again_shows_the_column_and_clears_the_entry(self):
        table = self._table()
        self._action(table, "Genre").trigger()
        self._action(table, "Genre").trigger()
        self.assertFalse(table.isColumnHidden(GENRE))
        self.assertNotIn("m", self._hidden() or {})

    def test_several_hidden_columns_are_saved_in_column_order(self):
        table = self._table()
        self._action(table, "Status").trigger()
        self._action(table, "Genre").trigger()
        self.assertEqual(self._hidden(), {"m": ["genre", "status"]})

    def test_hidden_columns_of_other_tables_are_kept(self):
        self.cfg.data["table_hidden_columns"] = {"other": ["x"]}
        table = self._table()
        self._action(table, "Quelle").trigger()
        self.assertEqual(self._hidden(), {"other": ["x"], "m": ["source"]})
        self._action(table, "Quelle").trigger()
        self.assertEqual(self._hidden(), {"other": ["x"]})

    def test_the_main_column_cannot_be_hidden(self):
        table = self._table()
        action = self._action(table, "Datei")
        self.assertTrue(action.isChecked())
        self.assertFalse(action.isEnabled(), "Hauptspalte bleibt immer sichtbar")
        table.set_column_user_visible(FILE, False)
        self.assertFalse(table.isColumnHidden(FILE))
        self.assertIsNone(self._hidden())
        self.assertTrue(all(self._action(table, text).isEnabled() for text in LABELS[1:]))

    def test_reset_widths_does_not_show_hidden_columns_again(self):
        table = self._table()
        self._action(table, "Genre").trigger()
        self._action(table, RESET).trigger()
        self.assertTrue(table.isColumnHidden(GENRE))
        self.assertEqual(self._hidden(), {"m": ["genre"]})

    def test_a_column_without_header_text_is_not_listed(self):
        table = self._table(labels=["Datei", "", "Quelle", "Status"])
        self.assertEqual([a.text() for a in self._menu(table).actions() if a.isCheckable()],
                         ["Datei", "Quelle", "Status"])

    def test_a_table_without_key_has_no_header_menu(self):
        table = self.art.AutoRowTable()
        self.addCleanup(self._dispose, table)
        table.setColumnCount(2)
        from PySide6.QtCore import Qt
        self.assertNotEqual(table.horizontalHeader().contextMenuPolicy(),
                            Qt.ContextMenuPolicy.CustomContextMenu)


class RestoreTests(_Base):
    def test_hidden_columns_are_hidden_again_on_the_next_start(self):
        self.cfg.data["table_hidden_columns"] = {"m": ["source"]}
        table = self._table()
        self.assertEqual([table.isColumnHidden(c) for c in range(4)], [False, False, True, False])
        self.assertFalse(self._action(table, "Quelle").isChecked())

    def test_hidden_survives_a_language_switch(self):
        """Gleiche IDs, englische Kopftexte: dieselbe Spalte bleibt weg."""
        self.cfg.data["table_hidden_columns"] = {"m": ["source"]}
        table = self._table(labels=["File", "Genre", "Source", "Status"])
        self.assertTrue(table.isColumnHidden(SOURCE))
        self.assertFalse(self._action(table, "Source").isChecked())

    def test_hidden_survives_a_column_inserted_later(self):
        """Neue Version mit einer Spalte mittendrin (die Waveform): ausgeblendet
        bleibt 'status', nicht die Spalte, die jetzt an seiner alten Stelle steht."""
        self.cfg.data["table_hidden_columns"] = {"m": ["status"]}
        table = self._table(ids=("file", "wave", "genre", "source", "status"),
                            labels=["Datei", "Waveform", "Genre", "Quelle", "Status"])
        self.assertEqual([table.isColumnHidden(c) for c in range(5)], [False, False, False, False, True])

    def test_garbage_in_the_config_is_ignored(self):
        for garbage in ("genre", {"m": "genre"}, {"m": ["gibtsnicht", 7, None, "file"]}, {"m": {"genre": 1}}, 5):
            with self.subTest(garbage=garbage):
                self.cfg.data["table_hidden_columns"] = garbage
                table = self._table()
                self.assertEqual([table.isColumnHidden(c) for c in range(4)], [False] * 4,
                                 "Unbekanntes ignoriert, Hauptspalte bleibt sichtbar")

    def test_without_ids_the_column_number_is_the_id(self):
        table = self._table(ids=None)
        self._action(table, "Quelle").trigger()
        self.assertEqual(self._hidden(), {"m": ["2"]})

    def test_ids_that_do_not_fit_the_columns_fall_back_to_numbers(self):
        """Zu wenige oder doppelte IDs (Programmierfehler): kein Absturz."""
        for ids in (("a", "b"), ("a", "a", "b", "c"), ("a", "", "b", "c")):
            with self.subTest(ids=ids):
                table = self._table(key="x", ids=ids)
                self._action(table, "Quelle").trigger()
                self.assertEqual(self._hidden()["x"], ["2"])
                self._action(table, "Quelle").trigger()


class ProgramAndUserTests(_Base):
    def test_program_cannot_show_what_the_user_hid(self):
        table = self._table()
        table.set_column_user_visible(SOURCE, False)
        table.set_column_visible(SOURCE, True)
        self.assertTrue(table.isColumnHidden(SOURCE))
        table.set_column_visible(SOURCE, False)
        table.set_column_user_visible(SOURCE, True)
        self.assertTrue(table.isColumnHidden(SOURCE), "das Programm blendet sie gerade aus")
        table.set_column_visible(SOURCE, True)
        self.assertFalse(table.isColumnHidden(SOURCE))

    def test_a_column_the_program_hides_is_not_in_the_menu(self):
        table = self._table()
        table.set_column_visible(GENRE, False)
        self.assertEqual([a.text() for a in self._menu(table).actions() if a.isCheckable()],
                         ["Datei", "Quelle", "Status"])
        self.assertIsNone(self._hidden(), "das Programm speichert nichts")
        table.set_column_visible(GENRE, True)
        self.assertEqual([a.text() for a in self._menu(table).actions() if a.isCheckable()], LABELS)

    def test_set_column_visible_without_key_works_as_before(self):
        table = self.art.AutoRowTable()
        self.addCleanup(self._dispose, table)
        table.setColumnCount(3)
        table.set_column_visible(1, False)
        self.assertTrue(table.isColumnHidden(1))
        table.set_column_visible(1, True)
        self.assertFalse(table.isColumnHidden(1))


class StretchColumnTests(_Base):
    """Die gestreckte Spalte ist die letzte SICHTBARE."""

    def test_hiding_the_last_column_does_not_save_the_stretched_neighbour(self):
        table = self._table()
        self._fill(table)
        table.set_column_user_visible(STATUS, False)
        table.resize(1100, 300)
        self.app.processEvents()
        table.flush_widths()
        self.assertFalse(self._widths(), "die gestreckte 'Quelle' ist keine Nutzer-Breite")
        self.assertEqual(table._user_cols, set())
        natural = max(table.horizontalHeader().sectionSizeHint(SOURCE), table.sizeHintForColumn(SOURCE))
        self.assertGreater(table.columnWidth(FILE), table.FILL_COL_MIN + 100,
                           "die Hauptspalte bekommt den Restplatz")
        self.assertLess(table.columnWidth(SOURCE), natural + 40, "Quelle bleibt bei ihrer natuerlichen Breite")

    def test_a_dragged_column_that_becomes_the_stretched_one_keeps_its_saved_width(self):
        table = self._table()
        self._fill(table)
        self._drag(table, SOURCE, 200)
        table.flush_widths()
        self.assertEqual(self._widths(), {"m": {"source": 200}})
        table.set_column_user_visible(STATUS, False)
        table.resize(1100, 300)
        self.app.processEvents()
        table.flush_widths()
        self.assertEqual(self._widths(), {"m": {"source": 200}}, "gestreckte Breite ueberschreibt die gezogene nicht")
        self.assertGreater(table.columnWidth(FILE), table.FILL_COL_MIN + 100)
        table.set_column_user_visible(STATUS, True)
        self.app.processEvents()
        self.assertEqual(table.columnWidth(SOURCE), 200, "wieder die gezogene Breite")
        table.flush_widths()
        self.assertEqual(self._widths(), {"m": {"source": 200}})

    def test_saved_width_is_kept_while_its_column_is_the_stretched_one_across_restarts(self):
        self.cfg.data["table_column_widths"] = {"m": {"source": 200}}
        self.cfg.data["table_hidden_columns"] = {"m": ["status"]}
        table = self._table()
        self._fill(table)
        table.flush_widths()
        self.assertEqual(self._widths(), {"m": {"source": 200}})
        table.set_column_user_visible(STATUS, True)
        self.app.processEvents()
        self.assertEqual(table.columnWidth(SOURCE), 200)

    def test_the_real_last_column_is_still_never_saved(self):
        self.cfg.data["table_column_widths"] = {"m": {"status": 333, "genre": 150}}
        table = self._table()
        self._fill(table)
        self.assertEqual(table.columnWidth(GENRE), 150)
        table.flush_widths()
        self.assertEqual(self._widths(), {"m": {"genre": 150}}, "Altlast der letzten Spalte faellt weg")

    def test_a_user_hidden_column_keeps_its_saved_width(self):
        self.cfg.data["table_column_widths"] = {"m": {"genre": 150}}
        self.cfg.data["table_hidden_columns"] = {"m": ["genre"]}
        table = self._table()
        self._fill(table)
        table.flush_widths()
        self.assertEqual(self._widths(), {"m": {"genre": 150}})
        table.set_column_user_visible(GENRE, True)
        self.app.processEvents()
        self.assertEqual(table.columnWidth(GENRE), 150)


class StretchKeepsViewportTests(_Base):
    """Audit 30.11.2026: Qt laesst eine gestreckte Spalte
    nie schmaler werden als ihre zuletzt gesetzte Breite. War die Spalte, die
    durch das Ausblenden zur gestreckten wird, vorher breit gezogen, blieb sie
    so breit — die Tabelle war breiter als das Fenster und scrollte seitwaerts."""

    def test_hiding_the_last_column_never_makes_the_table_wider_than_the_view(self):
        table = self._table(width=1000)
        self._fill(table)
        self._drag(table, SOURCE, 300)
        table.flush_widths()
        table.set_column_user_visible(STATUS, False)
        self.app.processEvents()
        total = sum(table.columnWidth(c) for c in range(4) if not table.isColumnHidden(c))
        self.assertLessEqual(total, table.viewport().width())
        self.assertEqual(table.horizontalScrollBar().maximum(), 0, "kein Seitwaerts-Scrollen")
        self.assertGreater(table.columnWidth(FILE), table.FILL_COL_MIN + 100, "die Hauptspalte bekommt den Platz")
        table.resize(1300, 300)
        self.app.processEvents()
        self.assertEqual(table.horizontalScrollBar().maximum(), 0)
        table.set_column_user_visible(STATUS, True)
        self.app.processEvents()
        self.assertEqual(table.columnWidth(SOURCE), 300, "die gezogene Breite kommt zurueck")
        self.assertEqual(self._widths(), {"m": {"source": 300}})


    def test_a_column_dragged_narrow_does_not_overflow_when_it_becomes_the_stretched_one(self):
        """Nachtrag zur Korrektur (30.11.2026): die erste Fassung
        setzte die neue gestreckte Spalte auf ihre INHALTSBREITE. Hatte der
        Nutzer eine Spalte mit langem Inhalt schmal gezogen, lief die Tabelle
        dadurch erst recht ueber (2740 px bei 987 px Platz)."""
        table = self._table(width=1000)
        self._fill(table, rows=[("Artist - Track.mp3", "Hardcore", "x" * 400, "ok")])
        self._drag(table, SOURCE, 120)
        table.flush_widths()
        table.set_column_user_visible(STATUS, False)
        self.app.processEvents()
        total = sum(table.columnWidth(c) for c in range(4) if not table.isColumnHidden(c))
        self.assertLessEqual(total, table.viewport().width())
        self.assertEqual(table.horizontalScrollBar().maximum(), 0, "kein Seitwaerts-Scrollen")
        table.set_column_user_visible(STATUS, True)
        self.app.processEvents()
        self.assertEqual(table.columnWidth(SOURCE), 120, "die gezogene Breite kommt zurueck")
        self.assertEqual(self._widths(), {"m": {"source": 120}})

    def test_start_with_a_hidden_last_column_and_a_saved_neighbour_width_fits_the_view(self):
        """Nachtrag zur Korrektur (30.11.2026): derselbe Fehler nach
        einem Neustart — die letzte Spalte ist gespeichert ausgeblendet, ihre
        Nachbarin hat eine gemerkte Breite. Die Nachbarin blieb auf Qts
        Vorgabe (100 px) statt auf dem Restplatz: 49 px Seitwaerts-Scrollen
        bei jeder Fenstergroesse."""
        self.cfg.data["table_hidden_columns"] = {"m": ["status"]}
        self.cfg.data["table_column_widths"] = {"m": {"source": 300}}
        table = self._table(width=1000)
        self._fill(table)
        for width in (1000, 700, 1300):
            with self.subTest(width=width):
                table.resize(width, 300)
                self.app.processEvents()
                total = sum(table.columnWidth(c) for c in range(4) if not table.isColumnHidden(c))
                self.assertLessEqual(total, table.viewport().width())
                self.assertEqual(table.horizontalScrollBar().maximum(), 0)
        table.set_column_user_visible(STATUS, True)
        self.app.processEvents()
        self.assertEqual(table.columnWidth(SOURCE), 300, "die gemerkte Breite gilt wieder")
        self.assertEqual(self._widths(), {"m": {"source": 300}})


    def test_a_legacy_width_of_the_last_column_is_dropped_even_when_it_starts_hidden(self):
        """Zweiter Nachtrag (01.12.2026): der Waechter "die letzte
        Spalte hat nie eine Nutzer-Breite" stand nur im Zweig der gestreckten
        Spalte. War die letzte Spalte beim Start ausgeblendet (dann ist eine
        andere gestreckt), wurde ihre Alt-Breite uebernommen, blieb in der
        Config und machte die Tabelle nach dem Einblenden breiter als das
        Fenster."""
        self.cfg.data["table_hidden_columns"] = {"m": ["status"]}
        self.cfg.data["table_column_widths"] = {"m": {"status": 333, "genre": 150}}
        table = self._table(width=1000)
        self._fill(table)
        table.set_column_user_visible(STATUS, True)
        self.app.processEvents()
        total = sum(table.columnWidth(c) for c in range(4))
        self.assertLessEqual(total, table.viewport().width())
        self.assertEqual(table.horizontalScrollBar().maximum(), 0)
        table.flush_widths()
        self.assertEqual(self._widths(), {"m": {"genre": 150}})


class StaticWidthColumnTests(_Base):
    """Audit 30.11.2026: jede Datenaenderung startete das
    Neuanpassen ALLER Auto-Spalten ueber alle Zeilen. Die Waveform-Spalte
    bekommt ihre Daten Zeile fuer Zeile nachgereicht (ein Ergebnis je Datei) —
    bei 400 Zeilen 400 volle Durchlaeufe. Eine Spalte mit fester natuerlicher
    Breite (set_static_width_columns) loest das nicht mehr aus."""

    def _autosize_runs(self, table):
        """Zaehlt, wie oft das (entprellte) Neuanpassen angestossen wird."""
        runs = []
        table._autosize_timer.start = lambda *a: runs.append(1)
        return runs

    def test_changes_in_a_static_column_do_not_refit_the_columns(self):
        table = self._table()
        self._fill(table, rows=[(f"A - {i}.mp3", "Hardcore", "Last.fm", "ok") for i in range(30)])
        table.set_static_width_columns({SOURCE})
        self.app.processEvents()
        runs = self._autosize_runs(table)
        for r in range(30):
            table.item(r, SOURCE).setData(0x0100 + 77, object())
            table.item(r, SOURCE).setToolTip(f"tip {r}")
            self.app.processEvents()
        self.assertEqual(runs, [], "kein Neuanpassen fuer die statische Spalte")

    def test_changes_elsewhere_still_refit(self):
        table = self._table()
        self._fill(table, rows=[("A - 1.mp3", "Hardcore", "Last.fm", "ok")])
        table.set_static_width_columns({SOURCE})
        self.app.processEvents()
        runs = self._autosize_runs(table)
        table.item(0, GENRE).setText("Industrial Hardcore Terror")
        self.app.processEvents()
        self.assertTrue(runs, "eine normale Spalte folgt weiter ihrem Inhalt")


class WidthsByIdTests(_Base):
    def test_widths_are_saved_under_the_column_id(self):
        table = self._table()
        self._fill(table)
        self._drag(table, GENRE, 187)
        table.flush_widths()
        self.assertEqual(self._widths(), {"m": {"genre": 187}})

    def test_old_entries_under_the_column_number_are_read_and_rewritten(self):
        self.cfg.data["table_column_widths"] = {"m": {"1": 150}}
        table = self._table()
        self._fill(table)
        self.assertEqual(table.columnWidth(GENRE), 150)
        table.flush_widths()
        self.assertEqual(self._widths(), {"m": {"genre": 150}})

    def test_widths_follow_their_column_when_one_is_inserted(self):
        self.cfg.data["table_column_widths"] = {"m": {"genre": 150}}
        table = self._table(ids=("file", "wave", "genre", "source", "status"),
                            labels=["Datei", "Waveform", "Genre", "Quelle", "Status"])
        self._fill(table, rows=(("A - B.mp3", "", "Hardcore", "Last.fm", "ok"),))
        self.assertEqual(table.columnWidth(2), 150, "Genre steht jetzt an Stelle 2")
        self.assertNotEqual(table.columnWidth(1), 150)

    def test_old_numbers_are_mapped_through_the_old_column_order(self):
        """Eine Tabelle, die eine Spalte MITTENDRIN bekommen hat, nennt die
        frueheren Spalten: die alte Nummer 1 war 'genre'."""
        self.cfg.data["table_column_widths"] = {"m": {"1": 150, "2": 170}}
        table = self._table(ids=("file", "wave", "genre", "source", "status"),
                            labels=["Datei", "Waveform", "Genre", "Quelle", "Status"],
                            legacy_ids=("file", "genre", "source", "status"))
        self._fill(table, rows=(("A - B.mp3", "", "Hardcore", "Last.fm", "ok"),))
        self.assertEqual(table.columnWidth(2), 150)
        self.assertEqual(table.columnWidth(3), 170)
        table.flush_widths()
        self.assertEqual(self._widths(), {"m": {"genre": 150, "source": 170}})

    def test_without_ids_the_format_stays_as_it_was(self):
        table = self._table(ids=None)
        self._fill(table)
        self._drag(table, GENRE, 187)
        table.flush_widths()
        self.assertEqual(self._widths(), {"m": {"1": 187}})


if __name__ == "__main__":
    unittest.main()


from tests.test_main_window_module_order import _WindowBase  # noqa: E402


class EveryModuleTableHasColumnIdsTests(_WindowBase):
    """Jede Tabelle der Module nennt feste Spalten-IDs — passen sie nicht zu
    den Spalten, faellt AutoRowTable still auf Spaltennummern zurueck, und
    ausgeblendete Spalten/Breiten wuerden verrutschen, sobald eine Spalte
    dazukommt. Dieser Test faengt eine vergessene oder falsch lange ID-Liste."""

    def test_tables_of_all_modules_carry_ids_that_fit_their_columns(self):
        from musicautomate.gui.widgets.auto_row_table import AutoRowTable
        w = self._window()
        seen = {}
        for idx in range(8):
            page = w._ensure_page(idx)
            for table in page.findChildren(AutoRowTable):
                key = table._widths_key
                if key is None:
                    continue
                ids = table._column_ids
                self.assertEqual(len(ids), table.columnCount(), key)
                self.assertFalse(any(i.isdigit() for i in ids), f"{key}: nur Spaltennummern {ids}")
                self.assertEqual(len(set(ids)), len(ids), key)
                self.assertFalse(table.can_hide_column(table._main_col), key)
                seen[key] = ids
        self.assertTrue({"genre", "cover", "export", "export_history", "mp3gain",
                         "download", "watcher", "autocue"} <= set(seen), sorted(seen))
        self.assertEqual(seen["autocue"][0], "track")
        self.assertEqual(seen["export_history"], ("when", "file", "genre", "host", "status"))
