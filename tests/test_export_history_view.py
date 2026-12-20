"""Verlauf auf der Export-Seite (28.11.2026).

Kein eigenes Modul: die Export-Seite bekommt den Knopf "Verlauf", der ihre
Tabelle gegen die Verlaufs-Ansicht tauscht (gui/widgets/export_history_view).
Die Ansicht zeigt jeden Export (Zeit, Datei, Genre, neu/ueberschrieben,
Rechner), juengste zuerst, mit Suchfeld. Sie ist eine reine Liste: aus ihr
wird nichts abgespielt (28.11.2026: Abspielen aus der Library per Klick ist
nicht erwuenscht). Geladen wird im Worker
(core/export_history.load_history).

Lauf: python -m pytest tests/test_export_history_view.py -q
"""

import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QPushButton
    _QT_OK = True
except Exception:  # pragma: no cover
    _QT_OK = False

from musicautomate.core import export_history as eh
from musicautomate.core import i18n
from musicautomate.core.i18n import t

NOW = datetime(2026, 11, 28, 12, 0, 0)


def _row(name, *, days=0, minutes=0, genre="Techno", host="STUDIOPC", overwritten=False,
         exists=True, lib="/lib", ts=None):
    when = NOW - timedelta(days=days, minutes=minutes)
    path = os.path.join(lib, genre, name)
    return eh.HistoryRow(
        ts=when.isoformat(timespec="seconds") if ts is None else ts,
        filename=name, genre=genre, dst=path, path=path, host=host,
        overwritten=overwritten, source="export", exists=exists,
    )


def _texts(table, col):
    return [table.item(r, col).text() for r in range(table.rowCount()) if not table.isRowHidden(r)]


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class _QtCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        patcher = mock.patch.object(i18n, "_current_language", "de")
        patcher.start()
        self.addCleanup(patcher.stop)


# ----------------------------------------------------------------------
# Die Ansicht
# ----------------------------------------------------------------------

class HistoryViewTests(_QtCase):
    def setUp(self):
        super().setUp()
        from musicautomate.gui.widgets.export_history_view import ExportHistoryView
        self.view = ExportHistoryView()
        self.addCleanup(self.view.deleteLater)
        self.table = self.view.table
        # Wie core.history_rows liefert: juengste zuerst.
        self.rows = [
            _row("Zeta - Neu (Extended Mix).mp3", minutes=1, genre="Trance"),
            _row("Alpha - Mitte.mp3", days=1, overwritten=True),
            _row("Mike - Alt.mp3", days=9, genre="Hard Techno"),
        ]

    def test_columns_and_content(self):
        self.view.set_rows(self.rows)
        V = self.view
        headers = [self.table.horizontalHeaderItem(c).text() for c in range(self.table.columnCount())]
        # "Rechner" steht VOR "Status": die letzte Spalte streckt sich und ist
        # nie ausgeblendet (die Rechner-Spalte schon, solange es nur einen gibt).
        self.assertEqual(headers, [t("Exportiert"), t("Datei"), t("Genre"), t("Rechner"), t("Status")])
        self.assertEqual(self.table.rowCount(), 3)
        self.assertEqual(_texts(self.table, V.COL_FILE),
                         ["Zeta - Neu (Extended Mix).mp3", "Alpha - Mitte.mp3", "Mike - Alt.mp3"])
        self.assertEqual(_texts(self.table, V.COL_WHEN),
                         ["28.11.2026 11:59", "27.11.2026 12:00", "19.11.2026 12:00"])
        self.assertEqual(_texts(self.table, V.COL_GENRE), ["Trance", "Techno", "Hard Techno"])
        self.assertEqual(_texts(self.table, V.COL_STATUS), [t("Neu"), t("Überschrieben"), t("Neu")])

    def test_english_date_format(self):
        with mock.patch.object(i18n, "_current_language", "en"):
            self.view.set_rows(self.rows[:1])
            self.assertEqual(_texts(self.table, self.view.COL_WHEN), ["2026-11-28 11:59"])

    def test_default_sort_is_newest_first_with_arrow(self):
        # Befuellt in fremder Reihenfolge: die Tabelle sortiert selbst.
        self.view.set_rows(self.rows)
        header = self.table.horizontalHeader()
        self.assertTrue(header.isSortIndicatorShown())
        self.assertEqual(header.sortIndicatorSection(), self.view.COL_WHEN)
        self.assertEqual(header.sortIndicatorOrder(), Qt.SortOrder.DescendingOrder)

    def test_same_second_stays_in_core_order(self):
        rows = [_row(f"T - {i}.mp3") for i in (3, 2, 1)]     # gleiche Sekunde, Core-Reihenfolge
        self.view.set_rows(rows)
        self.assertEqual(_texts(self.table, self.view.COL_FILE), ["T - 3.mp3", "T - 2.mp3", "T - 1.mp3"])

    def test_time_column_sorts_by_time_not_by_its_text(self):
        # "05.12.2025" > "01.11.2026" als Text — sortiert wird nach der Zeit.
        rows = [
            _row("Neu.mp3", ts="2026-11-01T10:00:00"),
            _row("Mitte.mp3", ts="2026-02-20T10:00:00"),
            _row("Alt.mp3", ts="2025-12-05T10:00:00"),
        ]
        self.view.set_rows(rows)
        self.assertEqual(_texts(self.table, self.view.COL_FILE), ["Neu.mp3", "Mitte.mp3", "Alt.mp3"])
        self.table.horizontalHeader().sectionClicked.emit(self.view.COL_WHEN)    # aufsteigend
        self.assertEqual(_texts(self.table, self.view.COL_FILE), ["Alt.mp3", "Mitte.mp3", "Neu.mp3"])
        self.table.horizontalHeader().sectionClicked.emit(self.view.COL_WHEN)    # wieder absteigend
        self.assertEqual(_texts(self.table, self.view.COL_FILE), ["Neu.mp3", "Mitte.mp3", "Alt.mp3"])

    def test_unknown_time_shows_a_dash_and_sorts_last(self):
        rows = [self.rows[0], _row("Ohne Zeit.mp3", ts="kaputt")]
        self.view.set_rows(rows)
        self.assertEqual(_texts(self.table, self.view.COL_WHEN), ["28.11.2026 11:59", "—"])

    def test_click_sort_by_file_keeps_rows_together(self):
        self.view.set_rows(self.rows)
        self.table.horizontalHeader().sectionClicked.emit(self.view.COL_FILE)
        self.assertEqual(_texts(self.table, self.view.COL_FILE),
                         ["Alpha - Mitte.mp3", "Mike - Alt.mp3", "Zeta - Neu (Extended Mix).mp3"])
        self.assertEqual(_texts(self.table, self.view.COL_GENRE), ["Techno", "Hard Techno", "Trance"])

    def test_host_column_only_with_more_than_one_machine(self):
        self.view.set_rows(self.rows)
        self.assertTrue(self.table.isColumnHidden(self.view.COL_HOST))
        self.view.set_rows(self.rows + [_row("Laptop - Track.mp3", days=2, host="STUDIOLAPTOP")])
        self.assertFalse(self.table.isColumnHidden(self.view.COL_HOST))
        self.assertIn("STUDIOLAPTOP", _texts(self.table, self.view.COL_HOST))
        self.view.set_rows(self.rows)
        self.assertTrue(self.table.isColumnHidden(self.view.COL_HOST))

    def test_showing_the_host_column_is_not_a_user_resize(self):
        # Qt meldet das Einblenden als sectionResized — das darf nicht als
        # vom Nutzer gezogene Breite gelten (die Spalte bliebe sonst auf einer
        # Zufallsbreite stehen, die auch noch in der Config landet).
        from musicautomate.core.config import Config
        from musicautomate.gui.widgets.auto_row_table import COLUMN_WIDTHS_KEY
        self.view.resize(1000, 500)
        self.view.show()
        self.view.set_rows(self.rows + [_row("Laptop - Track.mp3", days=2, host="STUDIOLAPTOP")])
        self.app.processEvents()
        self.assertNotIn(self.view.COL_HOST, self.table._user_cols)
        needed = self.table.fontMetrics().horizontalAdvance("STUDIOLAPTOP")
        self.assertGreaterEqual(self.table.columnWidth(self.view.COL_HOST), needed)
        self.table.flush_widths()
        self.assertNotIn("export_history", Config().get(COLUMN_WIDTHS_KEY, {}) or {})
        # Aus- und wieder einblenden: weiter am Inhalt, weiter keine Nutzer-Breite.
        self.view.set_rows(self.rows)
        self.view.set_rows(self.rows + [_row("Laptop - Track.mp3", days=2, host="STUDIOLAPTOP")])
        self.app.processEvents()
        self.assertNotIn(self.view.COL_HOST, self.table._user_cols)
        self.assertGreaterEqual(self.table.columnWidth(self.view.COL_HOST), needed)

    def test_missing_file_dims_the_genre_pill_too(self):
        from musicautomate.gui.widgets.beatport_widgets import PILL_COLOR_ROLE
        self.view.set_rows([self.rows[0], _row("Weg - Track.mp3", days=3, exists=False)])
        there = self.table.item(0, self.view.COL_GENRE)
        gone = self.table.item(1, self.view.COL_GENRE)
        self.assertIsNone(there.data(PILL_COLOR_ROLE))
        self.assertEqual(gone.data(PILL_COLOR_ROLE), "#6b6b6b")

    def test_filter_matches_every_word_anywhere(self):
        self.view.set_rows(self.rows)
        self.view.set_filter("alpha")
        self.assertEqual(_texts(self.table, self.view.COL_FILE), ["Alpha - Mitte.mp3"])
        self.assertEqual(self.view.info_text(), t("{shown} von {n} Exporten").format(shown=1, n=3))
        self.view.set_filter("hard  ALT")                  # Genre + Titel, Gross/Klein egal
        self.assertEqual(_texts(self.table, self.view.COL_FILE), ["Mike - Alt.mp3"])
        self.view.set_filter("27.11.")                     # Datum
        self.assertEqual(_texts(self.table, self.view.COL_FILE), ["Alpha - Mitte.mp3"])
        self.view.set_filter("alpha trance")               # JEDES Wort muss passen (Alpha ist Techno)
        self.assertEqual(_texts(self.table, self.view.COL_FILE), [])
        self.view.set_filter("gibtsnicht")
        self.assertEqual(_texts(self.table, self.view.COL_FILE), [])
        self.view.set_filter("")
        self.assertEqual(len(_texts(self.table, self.view.COL_FILE)), 3)
        self.assertEqual(self.view.info_text(), t("{n} Exporte").format(n=3))

    def test_filter_survives_sorting_and_reload(self):
        self.view.set_rows(self.rows)
        self.view.set_filter("techno")
        self.assertEqual(_texts(self.table, self.view.COL_FILE), ["Alpha - Mitte.mp3", "Mike - Alt.mp3"])
        self.table.horizontalHeader().sectionClicked.emit(self.view.COL_FILE)
        self.table.horizontalHeader().sectionClicked.emit(self.view.COL_FILE)   # absteigend
        self.assertEqual(_texts(self.table, self.view.COL_FILE), ["Mike - Alt.mp3", "Alpha - Mitte.mp3"])
        self.view.set_rows(self.rows + [_row("Neu - Techno Track.mp3", genre="Techno")])
        self.assertEqual(sorted(_texts(self.table, self.view.COL_FILE)),
                         ["Alpha - Mitte.mp3", "Mike - Alt.mp3", "Neu - Techno Track.mp3"])

    def test_info_line(self):
        self.view.set_loading()
        self.assertEqual(self.view.info_text(), t("Lade Verlauf..."))
        self.view.set_rows([])
        self.assertEqual(self.view.info_text(), t("Noch keine Exporte aufgezeichnet."))
        self.view.set_rows(self.rows[:1])
        self.assertEqual(self.view.info_text(), t("1 Export"))
        self.view.set_rows(self.rows + [_row("Weg - Track.mp3", days=3, exists=False)])
        self.assertEqual(
            self.view.info_text(),
            t("{n} Exporte").format(n=4) + " · " + t("1 Datei liegt nicht mehr dort"),
        )
        self.view.set_error("kaputt")
        self.assertEqual(self.view.info_text(), t("Verlauf nicht lesbar: {msg}").format(msg="kaputt"))
        self.assertEqual(self.table.rowCount(), 0)

    def test_unreachable_library_is_named_in_the_info_line(self):
        # Kein Ordner liess sich pruefen (Cloud-Laufwerk nicht eingebunden): das sagen,
        # statt eine ungepruefte Liste kommentarlos zu zeigen.
        rows = [_row("A - 1.mp3", exists=None), _row("A - 2.mp3", days=1, exists=None)]
        self.view.set_rows(rows)
        self.assertEqual(
            self.view.info_text(),
            t("{n} Exporte").format(n=2) + " · " + t("Library nicht erreichbar – Dateien nicht geprüft"),
        )
        # Ein einzelner unlesbarer Ordner ist noch keine fehlende Library.
        self.view.set_rows(rows + [_row("A - 3.mp3", days=2, exists=True)])
        self.assertEqual(self.view.info_text(), t("{n} Exporte").format(n=3))

    def test_unchanged_rows_keep_selection_and_scroll(self):
        # Neu geladen, nichts dazugekommen: die Tabelle wird nicht neu gebaut.
        self.view.set_rows(self.rows)
        self.table.selectRow(1)
        kept = self.table.item(1, self.view.COL_FILE)
        self.view.set_loading()
        self.assertFalse(self.view.set_rows(list(self.rows)))
        self.assertIs(self.table.item(1, self.view.COL_FILE), kept)
        self.assertEqual([i.row() for i in self.table.selectionModel().selectedRows()], [1])
        self.assertEqual(self.view.info_text(), t("{n} Exporte").format(n=3))
        # Etwas dazugekommen: neu gebaut.
        self.assertTrue(self.view.set_rows([_row("Neu - Dazu.mp3")] + self.rows))
        self.assertEqual(self.table.rowCount(), 4)
        # Nach einem Fehler zaehlt auch derselbe Stand als neu.
        self.view.set_error("kaputt")
        self.assertTrue(self.view.set_rows(self.rows))
        self.assertEqual(self.table.rowCount(), 3)

    def test_missing_file_is_marked(self):
        self.view.set_rows([self.rows[0], _row("Weg - Track.mp3", days=3, exists=False)])
        V = self.view
        there = self.table.item(0, V.COL_FILE)
        gone = self.table.item(1, V.COL_FILE)
        self.assertEqual(gone.text(), "Weg - Track.mp3")
        self.assertEqual(gone.toolTip(), t("Die Datei liegt nicht mehr an diesem Ort (verschoben, umbenannt oder gelöscht)."))
        self.assertEqual(there.toolTip(), "")
        self.assertNotEqual(gone.foreground().color().name(), there.foreground().color().name())

    def test_dragged_host_width_survives_while_the_column_is_hidden(self):
        from musicautomate.core.config import Config
        from musicautomate.gui.widgets.auto_row_table import COLUMN_WIDTHS_KEY
        two_hosts = self.rows + [_row("Laptop - Track.mp3", days=2, host="STUDIOLAPTOP")]
        self.view.resize(1000, 500)
        self.view.show()
        self.view.set_rows(two_hosts)
        self.app.processEvents()
        V = self.view
        self.table._on_section_resized(V.COL_HOST, self.table.columnWidth(V.COL_HOST), 222)   # Nutzer zieht
        self.table.setColumnWidth(V.COL_HOST, 222)
        self.table.flush_widths()
        self.addCleanup(lambda: (Config().set(COLUMN_WIDTHS_KEY, {}), Config().save()))
        self.assertEqual(Config().get(COLUMN_WIDTHS_KEY)["export_history"].get("host"), 222)
        self.view.set_rows(self.rows)                      # nur noch ein Rechner: Spalte weg
        self.table._on_section_resized(V.COL_GENRE, self.table.columnWidth(V.COL_GENRE), 150)
        self.table.setColumnWidth(V.COL_GENRE, 150)
        self.table.flush_widths()
        saved = Config().get(COLUMN_WIDTHS_KEY)["export_history"]
        self.assertEqual(saved.get("host"), 222)  # nicht mit 0 ueberschrieben
        self.assertEqual(saved.get("genre"), 150)

    def test_a_host_column_the_user_hid_stays_hidden_with_two_hosts(self):
        """Kopf-Menue (30.11.2026): blendet der Nutzer "Rechner" aus, bleibt
        die Spalte weg — auch wenn das Programm sie bei zwei Rechnern
        einblenden will (set_column_visible ueberstimmt den Nutzer nicht)."""
        from musicautomate.core.config import Config
        from musicautomate.gui.widgets.auto_row_table import HIDDEN_COLUMNS_KEY
        self.addCleanup(lambda: (Config().set(HIDDEN_COLUMNS_KEY, {}), Config().save()))
        V = self.view
        two_hosts = self.rows + [_row("Laptop - Track.mp3", days=2, host="STUDIOLAPTOP")]
        self.view.resize(1000, 500)
        self.view.show()
        self.view.set_rows(two_hosts)
        self.app.processEvents()
        self.assertFalse(self.table.isColumnHidden(V.COL_HOST))
        self.table.set_column_user_visible(V.COL_HOST, False)
        self.assertTrue(self.table.isColumnHidden(V.COL_HOST))
        self.assertEqual(Config().get(HIDDEN_COLUMNS_KEY), {"export_history": ["host"]})
        self.view.set_rows(self.rows)        # ein Rechner: das Programm blendet aus
        self.view.set_rows(two_hosts)        # wieder zwei: das Programm blendet ein
        self.assertTrue(self.table.isColumnHidden(V.COL_HOST), "der Wunsch des Nutzers gilt weiter")
        self.table.set_column_user_visible(V.COL_HOST, True)
        self.assertFalse(self.table.isColumnHidden(V.COL_HOST))

    def test_the_host_column_is_not_offered_while_only_one_computer_exported(self):
        from PySide6.QtWidgets import QWidget
        V = self.view
        self.view.resize(1000, 500)
        self.view.show()
        self.view.set_rows(self.rows)
        self.app.processEvents()
        parent = QWidget()
        labels = [a.text() for a in self.table.build_header_menu(parent).actions() if a.isCheckable()]
        self.assertEqual(labels, ["Exportiert", "Datei", "Genre", "Status"])
        self.assertTrue(self.table.isColumnHidden(V.COL_HOST))
        parent.deleteLater()

    def test_freshly_dragged_width_is_saved_before_the_column_disappears(self):
        # Gezogen und sofort (vor dem entprellten Speichern) ausgeblendet:
        # die neue Breite darf nicht verloren gehen.
        from musicautomate.core.config import Config
        from musicautomate.gui.widgets.auto_row_table import COLUMN_WIDTHS_KEY
        self.addCleanup(lambda: (Config().set(COLUMN_WIDTHS_KEY, {}), Config().save()))
        V = self.view
        self.view.resize(1000, 500)
        self.view.show()
        self.view.set_rows(self.rows + [_row("Laptop - Track.mp3", days=2, host="STUDIOLAPTOP")])
        self.app.processEvents()
        self.table.setColumnWidth(V.COL_HOST, 233)
        self.table._on_section_resized(V.COL_HOST, 100, 233)        # Nutzer zieht (Timer laeuft)
        self.assertTrue(self.table._save_widths_timer.isActive())
        self.view.set_rows(self.rows)                               # sofort: nur noch ein Rechner
        saved = (Config().get(COLUMN_WIDTHS_KEY) or {}).get("export_history") or {}
        self.assertEqual(saved.get("host"), 233)

    def test_table_is_read_only_and_never_deletes(self):
        from PySide6.QtWidgets import QTableWidget
        self.assertEqual(self.table.editTriggers(), QTableWidget.EditTrigger.NoEditTriggers)
        self.assertIsNone(self.table._shift_delete_cb)

    def test_view_plays_nothing(self):
        # Seit 28.11.2026: Abspielen aus der Library per Klick ist nicht
        # erwuenscht. Die Ansicht meldet weder Doppelklick noch Enter weiter
        # und liefert dem Player keine Liste.
        from PySide6.QtTest import QTest
        self.assertIsNone(self.table._enter_open_cb)
        for name in ("open_requested", "queue", "row_at"):
            self.assertFalse(hasattr(self.view, name), name)
        self.view.set_rows(self.rows)
        self.view.show()
        self.table.selectRow(0)
        self.table.setFocus()
        self.table.cellDoubleClicked.emit(0, self.view.COL_FILE)
        QTest.keyClick(self.table, Qt.Key.Key_Return)
        self.assertEqual(self.table.rowCount(), 3)         # nichts passiert

    def test_search_field_has_a_placeholder(self):
        self.assertEqual(self.view.search_field.placeholderText(), t("Suchen (Artist, Titel, Genre) ..."))


# ----------------------------------------------------------------------
# Die Export-Seite
# ----------------------------------------------------------------------

class ExportPageHistoryTests(_QtCase):
    def setUp(self):
        super().setUp()
        from musicautomate.gui.pages import export_page
        self.export_page = export_page
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.lib = Path(self._tmp.name) / "Library"
        (self.lib / "Techno").mkdir(parents=True)
        self.cfg = {"library_dir": str(self.lib), "export_copy_to_dump": False}
        self.loads = []
        self.rows = [
            _row("B - Neu.mp3", minutes=1, lib=str(self.lib)),
            _row("A - Alt.mp3", days=2, lib=str(self.lib)),
        ]
        for r in self.rows:
            Path(r.path).write_bytes(b"AUDIO")

        def fake_load(library_dir, **kwargs):
            self.loads.append(library_dir)
            return list(self.rows)

        for p in (
            mock.patch.object(export_page, "Config", return_value=self.cfg),
            mock.patch.object(export_page.export_history, "load_history", fake_load),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.page = export_page.ExportPage()
        self.discoveries = []
        self.page._start_discovery = lambda: self.discoveries.append(1)
        self.page._dirty = False
        self.logs = []
        self.page.log_signal.connect(lambda module, msg, level, track: self.logs.append((msg, level)))
        self.page.show()
        self.app.processEvents()
        self.addCleanup(self._teardown)

    def _teardown(self):
        self.page.stop_workers()
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()

    def _wait_loaded(self, n_loads):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            self.app.processEvents()
            worker = self.page._history_worker
            if len(self.loads) >= n_loads and worker is not None and not worker.isRunning():
                self.app.processEvents()
                if self.page._history_view.info_text() != t("Lade Verlauf..."):
                    return
            time.sleep(0.01)
        self.fail("Verlauf wurde nicht geladen")

    def test_page_starts_on_the_export_table_with_a_history_button(self):
        btn = self.page._btn_historyBtn
        self.assertIsInstance(btn, QPushButton)
        self.assertEqual(btn.text(), t("Verlauf"))
        self.assertTrue(btn.isCheckable())
        self.assertFalse(btn.isChecked())
        self.assertEqual(btn.toolTip(), t("Verlauf: was wann in die Library exportiert wurde"))
        self.assertFalse(self.page.history_visible())
        self.assertTrue(self.page._table.isVisible())
        self.assertFalse(self.page._history_view.isVisible())
        self.assertEqual(self.loads, [])                   # nichts geladen, solange niemand hinsieht

    def test_button_switches_to_the_history_and_back(self):
        self.page._btn_historyBtn.click()
        self.assertTrue(self.page.history_visible())
        self.assertTrue(self.page._history_view.isVisible())
        self.assertFalse(self.page._table.isVisible())
        # Gleicher Text, nur eingerastet: die Kopfzeile verschiebt sich nicht.
        self.assertTrue(self.page._btn_historyBtn.isChecked())
        self.assertEqual(self.page._btn_historyBtn.text(), t("Verlauf"))
        self._wait_loaded(1)
        self.assertEqual(self.loads, [str(self.lib)])
        self.assertEqual(_texts(self.page._history_view.table, self.page._history_view.COL_FILE),
                         ["B - Neu.mp3", "A - Alt.mp3"])
        self.page._btn_historyBtn.click()
        self.assertFalse(self.page.history_visible())
        self.assertTrue(self.page._table.isVisible())
        self.assertFalse(self.page._btn_historyBtn.isChecked())
        self.assertEqual(len(self.loads), 1)               # zurueckschalten laedt nichts

    def test_every_look_reloads_in_the_background_without_rebuilding(self):
        # Der andere Rechner kann inzwischen exportiert haben: jeder Blick auf
        # den Verlauf liest neu (im Worker). Hat sich nichts geaendert, bleibt
        # die Tabelle samt Auswahl stehen.
        view = self.page._history_view
        self.page._btn_historyBtn.click()
        self._wait_loaded(1)
        view.table.selectRow(1)
        self.page._btn_historyBtn.click()                  # weg
        self.page._btn_historyBtn.click()                  # wieder hin
        self._wait_loaded(2)
        self.assertEqual([i.row() for i in view.table.selectionModel().selectedRows()], [1])
        # Inzwischen kam vom Laptop etwas dazu: es erscheint ohne "Neu laden".
        self.rows.insert(0, _row("L - Vom Laptop.mp3", host="STUDIOLAPTOP", lib=str(self.lib)))
        self.page._btn_historyBtn.click()
        self.page._btn_historyBtn.click()
        self._wait_loaded(3)
        self.assertEqual(_texts(view.table, view.COL_FILE)[0], "L - Vom Laptop.mp3")

    def test_coming_back_to_the_page_reloads_a_visible_history(self):
        self.page.hide()
        self.page.show()                                   # Export-Tabelle sichtbar: nichts laden
        self.app.processEvents()
        self.assertEqual(self.loads, [])
        self.page._btn_historyBtn.click()
        self._wait_loaded(1)
        self.page.hide()                                   # anderes Modul ...
        self.page.show()                                   # ... und zurueck
        self._wait_loaded(2)

    def test_reload_button_reloads_what_is_shown(self):
        self.page._btn_reloadBtn.click()
        self.assertEqual((len(self.discoveries), len(self.loads)), (1, 0))
        self.page._btn_historyBtn.click()
        self._wait_loaded(1)
        self.rows.insert(0, _row("C - Ganz neu.mp3", lib=str(self.lib)))
        self.page._btn_reloadBtn.click()
        self._wait_loaded(2)
        self.assertEqual(len(self.discoveries), 1)         # die Export-Tabelle bleibt in Ruhe
        self.assertEqual(_texts(self.page._history_view.table, self.page._history_view.COL_FILE)[0],
                         "C - Ganz neu.mp3")

    def test_execute_returns_to_the_export_table(self):
        self.page._planned_actions = [{"filename": "X - Y.mp3", "src": "s", "dst": "d", "genre": "Techno",
                                       "target_dir": "t", "target_dir_exists": True, "exists": False}]
        self.page._btn_historyBtn.click()
        self._wait_loaded(1)
        with mock.patch.object(self.export_page, "ExportCriteriaWorker") as worker_cls, \
                mock.patch.object(self.export_page, "Exporter"), \
                mock.patch.object(self.export_page, "enabled_criteria", return_value=[]):
            self.page._execute()
        self.assertTrue(worker_cls.called)
        self.assertFalse(self.page.history_visible())
        self.assertFalse(self.page._btn_historyBtn.isChecked())
        self.page._busy = False

    def test_finished_export_refreshes_a_visible_history(self):
        self.page._btn_historyBtn.click()
        self._wait_loaded(1)
        self.rows.insert(0, _row("C - Gerade exportiert.mp3", lib=str(self.lib)))
        self.page._export_result = {"copied": 1}
        self.page._finalize_export()
        self._wait_loaded(2)
        self.assertEqual(_texts(self.page._history_view.table, self.page._history_view.COL_FILE)[0],
                         "C - Gerade exportiert.mp3")

    def test_finished_export_does_not_load_a_hidden_history(self):
        self.page._btn_historyBtn.click()
        self._wait_loaded(1)
        self.page._btn_historyBtn.click()                  # zurueck zur Export-Tabelle
        self.page._export_result = {"copied": 1}
        self.page._finalize_export()
        self.app.processEvents()
        self.assertEqual(len(self.loads), 1)               # unsichtbar: kein Lauf
        self.page._btn_historyBtn.click()
        self._wait_loaded(2)

    def test_failed_export_also_refreshes_a_visible_history(self):
        # Was vor dem Fehler kopiert war, steht schon in der Exportliste.
        self.page._btn_historyBtn.click()
        self._wait_loaded(1)
        self.page._on_error("Platte voll")
        self._wait_loaded(2)

    def test_reload_wish_survives_a_result_that_arrives_before_the_thread_ended(self):
        # Review 28.11.2026: finished_result kommt an, waehrend der Worker-
        # Thread noch laeuft (isRunning() True). Der Nachlade-Wunsch darf dann
        # nicht verpuffen — sonst bliebe die Ansicht auf "Lade Verlauf...".
        class _StillRunning:
            running = True

            def isRunning(self):
                return self.running

        self.page._btn_historyBtn.click()
        self._wait_loaded(1)
        real = self.page._history_worker
        stub = _StillRunning()
        self.page._history_worker = stub                   # ein Laden "laeuft"
        self.page._btn_reloadBtn.click()                   # Wunsch: danach noch einmal
        self.assertEqual(len(self.loads), 1)
        # Sein Ergebnis trifft ein, der Thread laeuft aber noch:
        self.page._on_history_loaded({"payload": {
            "seq": self.page._history_seq, "rows": [_row("Alt.mp3")], "notes": [], "errors": []}})
        self.assertEqual(len(self.loads), 1)
        # Jetzt ist der Thread wirklich zu Ende:
        stub.running = False
        self.page._on_history_worker_finished()
        self._wait_loaded(2)
        view = self.page._history_view
        self.assertEqual(_texts(view.table, view.COL_FILE), ["B - Neu.mp3", "A - Alt.mp3"])
        del real

    def test_no_load_starts_once_the_page_is_being_torn_down(self):
        # Sprachwechsel/Schliessen: stop_workers wartet auf den Worker; dessen
        # Ende darf danach kein neues Laden auf der abgebauten Seite starten
        # ("QThread: Destroyed while thread is still running").
        self.page._btn_historyBtn.click()
        self._wait_loaded(1)
        self.page._history_pending = True                  # ein Nachlade-Wunsch steht noch aus
        self.page.stop_workers()
        self.page._on_history_worker_finished()
        self.page._btn_reloadBtn.click()
        self.page._history_changed()
        for _ in range(20):
            self.app.processEvents()
            time.sleep(0.005)
        self.assertEqual(len(self.loads), 1)
        self.assertFalse(self.page._history_worker.isRunning())

    def test_nothing_is_played_from_the_history(self):
        # Seit 28.11.2026 ist Abspielen aus der Library per Klick nicht
        # erwuenscht — Doppelklick und Enter im Verlauf starten keinen Track,
        # weder im Vorhoer-Player noch extern.
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QTableWidgetItem
        from musicautomate.gui.pages import base_page
        opened = []
        self.page._open_file = opened.append
        self.page._btn_historyBtn.click()
        self._wait_loaded(1)
        view = self.page._history_view
        with mock.patch.object(base_page.preview_player, "preview_file") as preview, \
                mock.patch.object(base_page.BasePage, "_open_file_external") as external:
            view.table.cellDoubleClicked.emit(0, view.COL_FILE)
            view.table.selectRow(1)
            view.table.setFocus()
            QTest.keyClick(view.table, Qt.Key.Key_Return)
            self.app.processEvents()
        self.assertEqual(opened, [])
        self.assertFalse(preview.called)
        self.assertFalse(external.called)
        # Die Liste fuer Weiter/Zurueck bleibt die der Export-Tabelle (Quellen)
        # — auch waehrend der Verlauf zu sehen ist.
        self.page._planned_actions = [{"filename": "X - Y.mp3", "src": "/src/X - Y.mp3"}]
        self.page._table.setRowCount(1)
        self.page._table.setItem(0, 0, QTableWidgetItem("X - Y.mp3"))
        self.page._table.set_row_key(0, 0)
        self.assertEqual(self.page._preview_queue(), ["/src/X - Y.mp3"])

    def test_export_claims_only_its_sources_as_before(self):
        # Aus der Library spielt nichts — der Export beansprucht im Player wie
        # bisher nur die Quellen, die er gleich loescht.
        claimed = []
        self.page._claim_run_files = lambda paths: claimed.extend(paths)
        actions = [
            {"filename": "A.mp3", "src": "/src/A.mp3", "dst": "/lib/Techno/A.mp3"},
            {"filename": "B.mp3", "src": "/src/B.mp3", "dst": "/lib/Techno/B.mp3"},
        ]
        with mock.patch.object(self.export_page, "ExportWorker"):
            self.page._start_export(actions, False, {"B.mp3"}, None, mock.Mock())
        self.assertEqual(claimed, ["/src/A.mp3"])
        self.page._busy = False

    def test_shift_delete_stays_with_the_export_table(self):
        # Der Verlauf loescht nie etwas aus der Library.
        self.assertIsNotNone(self.page._table._shift_delete_cb)
        self.assertIsNone(self.page._history_view.table._shift_delete_cb)

    def test_stale_result_of_a_replaced_load_is_dropped(self):
        self.page._btn_historyBtn.click()
        self._wait_loaded(1)
        view = self.page._history_view
        old_seq = self.page._history_seq
        self.page._history_seq += 1                        # inzwischen wurde neu geladen
        # Das Ergebnis traegt seine Nummer selbst — der sendende Worker kann
        # laengst ersetzt sein (hier: direkt zugestellt, ohne Sender).
        self.page._on_history_loaded({"payload": {
            "seq": old_seq, "rows": [_row("Veraltet.mp3")], "notes": [], "errors": []}})
        self.assertNotIn("Veraltet.mp3", _texts(view.table, view.COL_FILE))
        self.page._on_history_loaded({"payload": {
            "seq": self.page._history_seq, "rows": [_row("Aktuell.mp3")], "notes": [], "errors": []}})
        self.assertEqual(_texts(view.table, view.COL_FILE), ["Aktuell.mp3"])

    def test_reload_during_a_running_load_shows_only_the_newer_result(self):
        import threading
        gate = threading.Event()
        calls = []

        def slow(library_dir, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                gate.wait(5)
                return [_row("Erster Stand.mp3")]
            return [_row("Zweiter Stand.mp3")]

        with mock.patch.object(self.export_page.export_history, "load_history", slow):
            self.page._btn_historyBtn.click()              # Laden 1 haengt im Worker
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and not calls:
                time.sleep(0.01)
            self.page._btn_reloadBtn.click()               # waehrenddessen: neu laden
            self.assertEqual(len(calls), 1)                # kein zweiter Thread daneben
            gate.set()
            view = self.page._history_view
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and _texts(view.table, view.COL_FILE) != ["Zweiter Stand.mp3"]:
                self.app.processEvents()
                self.assertNotEqual(_texts(view.table, view.COL_FILE), ["Erster Stand.mp3"])
                time.sleep(0.01)
        self.assertEqual(_texts(view.table, view.COL_FILE), ["Zweiter Stand.mp3"])
        self.assertEqual(len(calls), 2)

    def test_failed_load_is_retried_on_the_next_look(self):
        def broken(library_dir, **kwargs):
            raise RuntimeError("kaputt")

        view = self.page._history_view
        with mock.patch.object(self.export_page.export_history, "load_history", broken):
            self.page._btn_historyBtn.click()
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and not view.info_text().endswith("kaputt"):
                self.app.processEvents()
                time.sleep(0.01)
        self.assertTrue(view.info_text().endswith("kaputt"))
        self.page._btn_historyBtn.click()                  # weg ...
        self.page._btn_historyBtn.click()                  # ... und wieder hin: neuer Versuch
        self._wait_loaded(1)
        self.assertEqual(_texts(view.table, view.COL_FILE), ["B - Neu.mp3", "A - Alt.mp3"])

    def test_load_error_is_shown_in_the_view(self):
        def broken(library_dir, **kwargs):
            raise RuntimeError("kaputt")

        with mock.patch.object(self.export_page.export_history, "load_history", broken):
            self.page._btn_historyBtn.click()
            deadline = time.monotonic() + 5
            expected = t("Verlauf nicht lesbar: {msg}").format(msg="kaputt")
            while time.monotonic() < deadline and self.page._history_view.info_text() != expected:
                self.app.processEvents()
                time.sleep(0.01)
        self.assertEqual(self.page._history_view.info_text(), expected)

    def test_notes_and_share_errors_reach_the_log(self):
        def noisy(library_dir, log=None, on_error=None, **kwargs):
            log("Exportliste aus dem Log übernommen: 3 Tracks.")
            on_error(OSError("Platte voll"))
            return list(self.rows)

        with mock.patch.object(self.export_page.export_history, "load_history", noisy):
            self.page._btn_historyBtn.click()
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and len(self.logs) < 2:
                self.app.processEvents()
                time.sleep(0.01)
        messages = [m for m, _level in self.logs]
        self.assertIn("Exportliste aus dem Log übernommen: 3 Tracks.", messages)
        self.assertIn(t("Verlauf nicht mit den anderen Rechnern geteilt: {err}").format(err="Platte voll"), messages)


class HistoryStringsTests(unittest.TestCase):
    def test_every_new_string_has_an_english_mapping(self):
        keys = [
            "\U0001f552  Verlauf", "Verlauf", "Verlauf: was wann in die Library exportiert wurde",
            "Exportiert", "Rechner", "Überschrieben",
            "Suchen (Artist, Titel, Genre) ...", "Lade Verlauf...", "Noch keine Exporte aufgezeichnet.",
            "1 Export", "{n} Exporte", "{shown} von {n} Exporten", "1 Datei liegt nicht mehr dort",
            "{n} Dateien liegen nicht mehr dort", "Verlauf nicht lesbar: {msg}",
            "Die Datei liegt nicht mehr an diesem Ort (verschoben, umbenannt oder gelöscht).",
            "Library nicht erreichbar – Dateien nicht geprüft",
            "Verlauf nicht mit den anderen Rechnern geteilt: {err}",
        ]
        for key in keys:
            self.assertIn(key, i18n._EN, key)
            self.assertNotEqual(i18n._EN[key], key, key)

    def test_no_untranslated_literal_in_the_new_code(self):
        import ast
        root = Path(__file__).resolve().parent.parent / "musicautomate"
        missing = []
        for rel in ("gui/widgets/export_history_view.py", "gui/pages/export_page.py",
                    "core/export_history.py", "core/exporter.py"):
            tree = ast.parse((root / rel).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                        and node.func.id in ("t", "_tr") and node.args
                        and isinstance(node.args[0], ast.Constant)
                        and isinstance(node.args[0].value, str)
                        and node.args[0].value not in i18n._EN):
                    missing.append((rel, node.args[0].value))
        self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
