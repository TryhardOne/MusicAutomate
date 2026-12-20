"""GUI-Test (offscreen): Genre-Mehrfachbearbeitung im Genre-Modul wie in
Serato DJ Pro (gewuenscht 23.10.2026).

Mehrere Tracks markieren (Strg/Shift+Klick), dann in die Genre-Zelle EINES
markierten Tracks klicken: die Markierung bleibt komplett stehen, der Editor
oeffnet, und das bestaetigte Genre (Enter, Tab oder Fokuswechsel) wird auf
ALLE markierten Tracks geschrieben. Enter springt dabei NICHT in die naechste
Zeile (das wuerfe die Auswahl weg) — bei einer Einzelauswahl bleibt der
Enter-Sprung wie gehabt.

Nicht betroffen: Artist (Spalte 1) und Dateiname (Spalte 0) — ein Klick dort
zieht die Auswahl wie bisher auf die geklickte Zeile zusammen (Artist-Edits
benennen Dateien um, das soll nie auf viele Zeilen gleichzeitig wirken).

Der eigene Tag-Write loest auf music_dir den Verzeichniswaechter aus; ein
Rescan, der waehrend der (seriellen, Cloud-langsamen) Writes eintrifft, darf
die Tabelle NICHT neu bauen (das wuerfe die Auswahl weg und zeigte halb
geschriebene Werte). Er wird geparkt und nach dem letzten Write durch einen
frischen Scan ersetzt.

Lauf: python -m pytest tests/test_genre_multi_edit.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest.mock import patch

try:
    from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
    from PySide6.QtGui import QKeyEvent, QMouseEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import (
        QAbstractItemView, QApplication, QLineEdit, QTableWidgetItem,
    )
    _QT_OK = True
except Exception:
    _QT_OK = False


class _FakePool:
    def __init__(self):
        self.tasks = []

    def start(self, task):
        self.tasks.append(task)


def _click(table, row, col, modifier=None):
    if modifier is None:
        modifier = Qt.KeyboardModifier.NoModifier
    rect = table.visualRect(table.model().index(row, col))
    QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, modifier, rect.center())
    QApplication.instance().processEvents()


def _move(vp, pos):
    """MouseMove bei gehaltener linker Taste an den Viewport schicken."""
    pos_f = QPointF(pos)
    move = QMouseEvent(
        QEvent.Type.MouseMove, pos_f, vp.mapToGlobal(pos_f),
        Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(vp, move)


def _jitter_click(table, row, col, dx=1):
    """Klick mit 1-px-Wackler: Press, MouseMove bei gehaltener Taste, Release
    auf derselben Zelle — so sieht ein echter Maus-/Touchpad-Klick oft aus."""
    vp = table.viewport()
    p = table.visualRect(table.model().index(row, col)).center()
    QTest.mousePress(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, p)
    p2 = QPoint(p.x() + dx, p.y())
    _move(vp, p2)
    QTest.mouseRelease(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, p2)
    QApplication.instance().processEvents()


def _make_keep_table(rows: int, height: int):
    """AutoRowTable mit 4 Spalten (2 = keep) wie im Genre-Modul konfiguriert."""
    from musicautomate.gui.widgets.auto_row_table import AutoRowTable
    table = AutoRowTable()
    table.setColumnCount(4)
    table.setRowCount(rows)
    for row in range(rows):
        for col in range(4):
            table.setItem(row, col, QTableWidgetItem(f"{row}-{col}"))
        table.set_row_key(row, row)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setEditTriggers(QAbstractItemView.EditTrigger.EditKeyPressed)
    table.enable_click_edit(columns=(1, 2), instant=(1, 2), keep_selection=(2,))
    # Breit genug, dass alle Spalten ganz sichtbar sind: sonst scrollt Qt
    # beim Drag per scrollTo(current) horizontal, und ein 'zurueck zur
    # gedrueckten Zelle' landet auf einer anderen.
    table.resize(700, height)
    return table


def _selected_rows(table):
    return sorted(i.row() for i in table.selectionModel().selectedRows())


def _editing(table) -> bool:
    return table.state() == QAbstractItemView.State.EditingState


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class AutoRowTableKeepSelectionTests(unittest.TestCase):
    """Widget-Ebene: enable_click_edit(keep_selection=...) laesst die
    Mehrfachauswahl beim Klick auf eine markierte Zeile stehen."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        # 4 Spalten: 2 = keep-Spalte, 3 = Nachbar fuer den Tab-Sprung.
        self.table = _make_keep_table(rows=3, height=300)
        self.table.show()
        self.app.processEvents()

    def tearDown(self):
        self.table.hide()
        self.table.deleteLater()
        self.app.processEvents()

    def _select(self, *rows):
        _click(self.table, rows[0], 0)
        for row in rows[1:]:
            _click(self.table, row, 0, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(_selected_rows(self.table), sorted(rows))

    def test_click_on_keep_column_keeps_multi_selection_and_edits(self):
        self._select(0, 1)
        _click(self.table, 1, 2)
        self.assertTrue(_editing(self.table))
        self.assertEqual(_selected_rows(self.table), [0, 1])
        self.assertEqual((self.table.currentRow(), self.table.currentColumn()), (1, 2))

    def test_click_on_other_edit_column_collapses_selection(self):
        self._select(0, 1)
        _click(self.table, 1, 1)
        self.assertTrue(_editing(self.table))
        self.assertEqual(_selected_rows(self.table), [1])

    def test_click_on_unselected_row_in_keep_column_only_selects_it(self):
        self._select(0, 1)
        _click(self.table, 2, 2)
        self.assertFalse(_editing(self.table))
        self.assertEqual(_selected_rows(self.table), [2])

    def test_keep_column_without_multi_selection_behaves_as_before(self):
        _click(self.table, 0, 2)
        _click(self.table, 0, 2)
        self.assertTrue(_editing(self.table))
        self.assertEqual(_selected_rows(self.table), [0])

    def test_tab_in_keep_column_with_multi_selection_commits_without_moving(self):
        # Qt's EditNextItem-Hint zoege die Auswahl per ClearAndSelect zusammen.
        self._select(0, 1)
        _click(self.table, 1, 2)
        editor = self.table.findChild(QLineEdit)
        editor.setText("neu")
        QTest.keyClick(editor, Qt.Key.Key_Tab)
        self.app.processEvents()
        self.assertFalse(_editing(self.table))
        self.assertEqual(self.table.item(1, 2).text(), "neu")
        self.assertEqual(_selected_rows(self.table), [0, 1])
        self.assertEqual(self.table.currentRow(), 1)

    def test_tab_in_keep_column_with_single_selection_moves_on(self):
        _click(self.table, 0, 2)
        _click(self.table, 0, 2)
        self.assertTrue(_editing(self.table))
        editor = self.table.findChild(QLineEdit)
        QTest.keyClick(editor, Qt.Key.Key_Tab)
        self.app.processEvents()
        # Einzelauswahl: Tab aus der keep-Spalte 2 wandert wie gehabt nach 3.
        self.assertEqual((self.table.currentRow(), self.table.currentColumn()), (0, 3))
        self.assertTrue(_editing(self.table))

    def test_tab_in_other_column_moves_on(self):
        _click(self.table, 0, 1)
        _click(self.table, 0, 1)
        self.assertTrue(_editing(self.table))
        editor = self.table.findChild(QLineEdit)
        QTest.keyClick(editor, Qt.Key.Key_Tab)
        self.app.processEvents()
        self.assertEqual((self.table.currentRow(), self.table.currentColumn()), (0, 2))
        self.assertTrue(_editing(self.table))

    def test_jitter_click_in_keep_column_keeps_shift_range(self):
        # Qt geht bei JEDER Mausbewegung mit gehaltener Taste in die
        # Drag-Auswahl (SelectCurrent) — ohne Schwelle. Ein Klick mit 1 px
        # Wackler darf die Bereichsauswahl trotzdem nicht zusammenziehen.
        _click(self.table, 0, 0)
        _click(self.table, 2, 0, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(_selected_rows(self.table), [0, 1, 2])
        _jitter_click(self.table, 1, 2)
        self.assertEqual(_selected_rows(self.table), [0, 1, 2])
        self.assertTrue(_editing(self.table))
        self.assertEqual((self.table.currentRow(), self.table.currentColumn()), (1, 2))

    def test_jitter_click_in_keep_column_keeps_ctrl_selection(self):
        self._select(0, 2)
        _jitter_click(self.table, 0, 2)
        self.assertEqual(_selected_rows(self.table), [0, 2])
        self.assertTrue(_editing(self.table))

    def test_drag_out_and_back_is_not_a_click(self):
        # Press auf der keep-Zelle, Zeiger verlaesst die Zelle (echter Drag)
        # und kommt zurueck: kein Editor, und die Auswahl ist Qt-Standard
        # (Drag-Bereich = gedrueckte Zeile), nicht der Mehrfach-Stand.
        self._select(0, 2)
        vp = self.table.viewport()
        p = self.table.visualRect(self.table.model().index(2, 2)).center()
        q = self.table.visualRect(self.table.model().index(1, 2)).center()
        QTest.mousePress(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, p)
        for pos in (q, p):
            _move(vp, pos)
        QTest.mouseRelease(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, p)
        self.app.processEvents()
        self.assertFalse(_editing(self.table))
        self.assertEqual(_selected_rows(self.table), [2])

    def test_wobble_into_neighbour_column_and_back_is_still_a_click(self):
        # 2 px ueber die Zellgrenze in die Nachbarspalte DERSELBEN Zeile und
        # zurueck ist ein Wackler, kein Drag: Editor oeffnet, Auswahl bleibt.
        self._select(0, 2)
        vp = self.table.viewport()
        rect = self.table.visualRect(self.table.model().index(2, 2))
        p = QPoint(rect.left() + 1, rect.center().y())
        self.assertEqual(self.table.indexAt(p).column(), 2)
        q = QPoint(rect.left() - 2, rect.center().y())
        self.assertEqual(self.table.indexAt(q).column(), 1)
        QTest.mousePress(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, p)
        for pos in (q, p):
            _move(vp, pos)
        QTest.mouseRelease(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, p)
        self.app.processEvents()
        self.assertEqual(_selected_rows(self.table), [0, 2])
        self.assertTrue(_editing(self.table))

    def test_wobble_across_row_border_and_back_is_still_a_click(self):
        # Klick 1 px ueber der unteren Zeilenkante, 2 px Wackler in die
        # naechste Zeile und zurueck: unter der Drag-Schwelle, also ein
        # Klick — Auswahl bleibt, Editor oeffnet.
        self._select(0, 1, 2)
        vp = self.table.viewport()
        rect = self.table.visualRect(self.table.model().index(1, 2))
        p = QPoint(rect.center().x(), rect.bottom())
        self.assertEqual(self.table.indexAt(p).row(), 1)
        q = QPoint(p.x(), p.y() + 2)
        self.assertEqual(self.table.indexAt(q).row(), 2)
        QTest.mousePress(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, p)
        for pos in (q, p):
            _move(vp, pos)
        QTest.mouseRelease(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, p)
        self.app.processEvents()
        self.assertEqual(_selected_rows(self.table), [0, 1, 2])
        self.assertTrue(_editing(self.table))

    def test_wobble_released_in_next_row_keeps_selection_without_editor(self):
        self._select(0, 1, 2)
        vp = self.table.viewport()
        rect = self.table.visualRect(self.table.model().index(1, 2))
        p = QPoint(rect.center().x(), rect.bottom())
        q = QPoint(p.x(), p.y() + 2)
        QTest.mousePress(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, p)
        _move(vp, q)
        QTest.mouseRelease(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, q)
        self.app.processEvents()
        self.assertEqual(_selected_rows(self.table), [0, 1, 2])
        self.assertFalse(_editing(self.table))

    def test_jitter_click_on_edge_row_survives_autoscroll_delay(self):
        # Oberste sichtbare Zeile einer gescrollten Liste liegt in Qts
        # Autoscroll-Zone (16 px). Haelt man die Taste > 150 ms, scrollt Qt
        # im Drag-Modus eine Zeile weiter und der Klick wird zum Drag — die
        # Mehrfachauswahl waere weg. Ein Wackler-Klick darf gar nicht erst in
        # den Drag-Modus.
        table = _make_keep_table(rows=40, height=200)
        table.show()
        self.app.processEvents()
        self.addCleanup(table.deleteLater)
        self.addCleanup(table.hide)
        table.verticalScrollBar().setValue(10)
        self.app.processEvents()
        top = table.rowAt(0)
        self.assertGreater(top, 0)
        _click(table, top, 0)
        _click(table, top + 2, 0, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(_selected_rows(table), [top, top + 2])
        vp = table.viewport()
        rect = table.visualRect(table.model().index(top, 2))
        p = QPoint(rect.center().x(), max(rect.top() + 2, 2))  # in der Autoscroll-Zone
        self.assertEqual(table.indexAt(p).row(), top)
        QTest.mousePress(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, p)
        p2 = QPoint(p.x() + 1, p.y())
        _move(vp, p2)
        QTest.qWait(300)  # Autoscroll-Timer (150 ms) haette laengst gefeuert
        QTest.mouseRelease(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, p2)
        self.app.processEvents()
        self.assertEqual(_selected_rows(table), [top, top + 2])
        self.assertTrue(_editing(table))

    def test_shift_click_after_keep_click_extends_ctrl_selection(self):
        # Nach einem keep-Klick darf ein spaeterer Shift+Klick die vorher per
        # Strg gewaehlten Zeilen nicht verlieren (Qt haelt die letzte
        # Strg-Zeile als 'aktuellen Bereich', den Shift sonst ersetzt).
        self._select(0, 2)
        _click(self.table, 0, 2)
        self.assertTrue(_editing(self.table))
        QTest.keyClick(self.table.findChild(QLineEdit), Qt.Key.Key_Escape)
        self.app.processEvents()
        self.assertFalse(_editing(self.table))
        self.assertEqual(_selected_rows(self.table), [0, 2])
        _click(self.table, 1, 0, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(_selected_rows(self.table), [0, 1, 2])

    def test_enter_open_ignored_with_multi_selection(self):
        opened = []
        self.table.enable_enter_open(opened.append)
        self._select(0, 1)
        QTest.keyClick(self.table, Qt.Key.Key_Return)
        self.app.processEvents()
        self.assertEqual(opened, [])
        _click(self.table, 1, 0)
        self.assertEqual(_selected_rows(self.table), [1])
        QTest.keyClick(self.table, Qt.Key.Key_Return)
        self.app.processEvents()
        self.assertEqual(opened, [1])


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class GenreMultiEditTests(unittest.TestCase):
    # (Pfad, Genre, Artist, Quelle) — Datenindex = Position.
    ROWS = [
        ("a.mp3", "House", "A", None),
        ("b.mp3", "Hardstyle", "B", None),
        ("c.mp3", "Trance", "C", None),
    ]
    GENRE_COL = 2
    SOURCE_COL = 3

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from musicautomate.gui.pages.genre_page import GenrePage
        self.page = GenrePage()
        self.page._populate_from_payload(list(self.ROWS))
        self.pool = _FakePool()
        self.page._threadpool = self.pool
        self.logged = []
        patcher = patch.object(self.page, "_log", side_effect=self.logged.append)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.page.show()
        self.page.activateWindow()
        self.app.processEvents()
        self.table = self.page._table

    def tearDown(self):
        self.page.hide()
        self.page.deleteLater()
        self.app.processEvents()

    # -- Helfer ---------------------------------------------------------

    def _select(self, *rows):
        _click(self.table, rows[0], 0)
        for row in rows[1:]:
            _click(self.table, row, 0, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(_selected_rows(self.table), sorted(rows))

    def _open_genre_editor_by_click(self, row) -> QLineEdit:
        _click(self.table, row, self.GENRE_COL)
        self.assertTrue(_editing(self.table), "Genre-Editor nicht geoeffnet")
        editor = self.table.findChild(QLineEdit)
        self.assertIsNotNone(editor)
        return editor

    def _key(self, widget, key):
        QTest.keyClick(widget, key)
        self.app.processEvents()
        self.app.processEvents()

    def _genre(self, row) -> str:
        return self.table.item(row, self.GENRE_COL).text()

    def _source(self, row) -> str:
        return self.table.item(row, self.SOURCE_COL).text()

    def _writes(self):
        """(Dateiname, Wert) aller dispatchten Genre-Writes."""
        return sorted(
            (os.path.basename(t._filepath), t._value)
            for t in self.pool.tasks if t._kind == "genre"
        )

    # -- Auswahl bleibt, Editor oeffnet ---------------------------------

    def test_click_on_genre_of_multi_selected_row_keeps_selection(self):
        self._select(0, 1)
        self._open_genre_editor_by_click(1)
        self.assertEqual(_selected_rows(self.table), [0, 1])
        self.assertEqual((self.table.currentRow(), self.table.currentColumn()), (1, self.GENRE_COL))

    def test_click_on_artist_of_multi_selected_row_collapses_selection(self):
        # Artist-Edits benennen um — nie auf viele Zeilen; Verhalten wie bisher.
        self._select(0, 1)
        _click(self.table, 1, 1)
        self.assertTrue(_editing(self.table))
        self.assertEqual(_selected_rows(self.table), [1])

    # -- Bestaetigen schreibt auf alle markierten Zeilen -----------------

    def test_enter_applies_genre_to_all_selected_rows(self):
        self._select(0, 1)
        editor = self._open_genre_editor_by_click(1)
        editor.setText("Techno")
        self._key(editor, Qt.Key.Key_Return)
        self.assertEqual([self._genre(0), self._genre(1), self._genre(2)],
                         ["Techno", "Techno", "Trance"])
        self.assertEqual(self._writes(), [("a.mp3", "Techno"), ("b.mp3", "Techno")])

    def test_enter_with_multi_selection_keeps_selection_and_does_not_advance(self):
        self._select(0, 1)
        editor = self._open_genre_editor_by_click(0)
        editor.setText("Techno")
        self._key(editor, Qt.Key.Key_Return)
        self.assertFalse(_editing(self.table), "Enter darf bei Mehrfachauswahl nicht weiterspringen")
        self.assertEqual(_selected_rows(self.table), [0, 1])
        self.assertEqual(self.table.currentRow(), 0)

    def test_tab_applies_genre_to_all_selected_rows(self):
        self._select(0, 2)
        editor = self._open_genre_editor_by_click(2)
        editor.setText("Techno")
        self._key(editor, Qt.Key.Key_Tab)
        self.assertEqual([self._genre(0), self._genre(1), self._genre(2)],
                         ["Techno", "Hardstyle", "Techno"])
        self.assertEqual(self._writes(), [("a.mp3", "Techno"), ("c.mp3", "Techno")])
        self.assertEqual(_selected_rows(self.table), [0, 2])

    def test_click_elsewhere_discards_the_typed_genre(self):
        # Seit 01.11.2026: Fokusverlust (Klick auf eine andere Zeile) ist
        # ABBRECHEN — gespeichert wird nur per Enter/Tab oder gewaehltem
        # Vorschlag. Vorher landete ein halb getippter Text als Genre.
        self._select(0, 1)
        editor = self._open_genre_editor_by_click(1)
        editor.setText("Techno")
        _click(self.table, 2, self.GENRE_COL)
        self.assertFalse(_editing(self.table))
        self.assertEqual([self._genre(0), self._genre(1), self._genre(2)],
                         ["House", "Hardstyle", "Trance"])
        self.assertEqual(self._writes(), [])
        self.assertEqual(_selected_rows(self.table), [2])

    def test_shift_click_range_is_edited_as_a_whole(self):
        _click(self.table, 0, 0)
        _click(self.table, 2, 0, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(_selected_rows(self.table), [0, 1, 2])
        editor = self._open_genre_editor_by_click(1)
        editor.setText("Techno")
        self._key(editor, Qt.Key.Key_Return)
        self.assertEqual([self._genre(0), self._genre(1), self._genre(2)],
                         ["Techno", "Techno", "Techno"])
        self.assertEqual(self._writes(),
                         [("a.mp3", "Techno"), ("b.mp3", "Techno"), ("c.mp3", "Techno")])
        self.assertEqual(_selected_rows(self.table), [0, 1, 2])

    def test_click_elsewhere_with_unchanged_value_copies_nothing(self):
        # Editor nur geoeffnet (z.B. versehentlich), nichts getippt, woanders
        # hingeklickt: das ist Abbrechen, kein 'Genre auf alle uebertragen'.
        self._select(0, 1)
        self._open_genre_editor_by_click(0)
        _click(self.table, 2, self.GENRE_COL)
        self.assertFalse(_editing(self.table))
        self.assertEqual([self._genre(0), self._genre(1)], ["House", "Hardstyle"])
        self.assertEqual(self._writes(), [])
        self.assertEqual(_selected_rows(self.table), [2])

    def test_tab_with_unchanged_value_copies_to_other_selected_rows(self):
        # Tab ist wie Enter eine ausdrueckliche Bestaetigung.
        self._select(0, 1)
        editor = self._open_genre_editor_by_click(0)
        self._key(editor, Qt.Key.Key_Tab)
        self.assertEqual([self._genre(0), self._genre(1)], ["House", "House"])
        # a.mp3 ist 'vorbelegt' und wird mitbestaetigt (Write mit Marker).
        self.assertEqual(self._writes(), [("a.mp3", "House"), ("b.mp3", "House")])
        self.assertEqual(_selected_rows(self.table), [0, 1])

    def test_backtab_applies_genre_to_all_selected_rows(self):
        self._select(0, 2)
        editor = self._open_genre_editor_by_click(2)
        editor.setText("Techno")
        self._key(editor, Qt.Key.Key_Backtab)
        self.assertFalse(_editing(self.table))
        self.assertEqual([self._genre(0), self._genre(1), self._genre(2)],
                         ["Techno", "Hardstyle", "Techno"])
        self.assertEqual(self._writes(), [("a.mp3", "Techno"), ("c.mp3", "Techno")])
        self.assertEqual(_selected_rows(self.table), [0, 2])
        self.assertEqual(self.table.currentRow(), 2)

    def test_placeholder_is_never_copied_to_other_rows(self):
        # Zeile ohne Genre zeigt '?'. Unveraendert bestaetigt darf der
        # Platzhalter nicht als Tag auf die anderen markierten Tracks gehen.
        self.page._populate_from_payload([("a.mp3", "", "A", None), ("b.mp3", "Hardstyle", "B", None)])
        self.assertEqual(self._genre(0), "?")
        self._select(0, 1)
        editor = self._open_genre_editor_by_click(0)
        self.assertEqual(editor.text(), "?")
        self._key(editor, Qt.Key.Key_Return)
        self.assertEqual([self._genre(0), self._genre(1)], ["?", "Hardstyle"])
        self.assertEqual(self._writes(), [])

    def test_typed_marker_is_rejected_everywhere(self):
        # 'Unknown'/'UNUSUAL'/'CONFLICT' sind Marker der Erkennung, nie Genres.
        self._select(0, 1)
        editor = self._open_genre_editor_by_click(1)
        editor.setText("Unknown")
        self._key(editor, Qt.Key.Key_Return)
        self.assertEqual([self._genre(0), self._genre(1)], ["House", "Hardstyle"])
        self.assertEqual(self._writes(), [])

    def test_unchanged_confirm_copies_genre_to_other_selected_rows(self):
        # 'Diese 3 sollen das Genre von dem hier bekommen': Genre-Zelle des
        # Tracks, der es schon hat, anklicken und ohne Tippen bestaetigen.
        self._select(0, 1, 2)
        editor = self._open_genre_editor_by_click(0)
        self.assertEqual(editor.text(), "House")
        self._key(editor, Qt.Key.Key_Return)
        self.assertEqual([self._genre(0), self._genre(1), self._genre(2)],
                         ["House", "House", "House"])
        # a.mp3 hat House schon, ist aber 'vorbelegt' — der unveraenderte
        # Enter bestaetigt es (ein Write mit Marker); dazu die beiden anderen.
        self.assertEqual(self._writes(),
                         [("a.mp3", "House"), ("b.mp3", "House"), ("c.mp3", "House")])

    def test_capitalization_applies_to_all_rows(self):
        self._select(0, 1)
        editor = self._open_genre_editor_by_click(1)
        editor.setText("techno")
        self._key(editor, Qt.Key.Key_Return)
        self.assertEqual([self._genre(0), self._genre(1)], ["Techno", "Techno"])
        self.assertEqual(self._writes(), [("a.mp3", "Techno"), ("b.mp3", "Techno")])

    def test_multi_apply_logs_summary(self):
        self._select(0, 1, 2)
        editor = self._open_genre_editor_by_click(1)
        editor.setText("Techno")
        self._key(editor, Qt.Key.Key_Return)
        self.assertTrue(
            any("3" in msg and "Techno" in msg for msg in self.logged),
            f"Keine Sammel-Logzeile fuer 3 Tracks: {self.logged}",
        )

    # -- Nichts passiert bei Abbruch / leer / Einzelauswahl ---------------

    def test_escape_applies_nothing(self):
        self._select(0, 1)
        editor = self._open_genre_editor_by_click(1)
        editor.setText("Techno")
        self._key(editor, Qt.Key.Key_Escape)
        self.assertEqual([self._genre(0), self._genre(1)], ["House", "Hardstyle"])
        self.assertEqual(self._writes(), [])
        self.assertEqual(_selected_rows(self.table), [0, 1])

    def test_empty_genre_clears_all_selected_rows(self):
        """Seit 01.11.2026: leer bestaetigt ENTFERNT das Genre — wie jeder
        andere Wert auf ALLE markierten Zeilen (Clear-Write mit "")."""
        self._select(0, 1)
        editor = self._open_genre_editor_by_click(1)
        editor.setText("   ")
        self._key(editor, Qt.Key.Key_Return)
        # Zellen leer, bis die Clear-Writes zurueck sind (dann '?').
        self.assertEqual([self._genre(0), self._genre(1)], ["", ""])
        self.assertEqual(self._writes(), [("a.mp3", ""), ("b.mp3", "")])
        self.assertEqual(_selected_rows(self.table), [0, 1])

    def test_single_selection_writes_only_that_row_and_advances(self):
        _click(self.table, 0, self.GENRE_COL)
        editor = self._open_genre_editor_by_click(0)
        editor.setText("Techno")
        self._key(editor, Qt.Key.Key_Return)
        self.assertEqual(self._writes(), [("a.mp3", "Techno")])
        self.assertEqual(self._genre(1), "Hardstyle")
        self.assertTrue(_editing(self.table), "Enter-Sprung bei Einzelauswahl muss bleiben")
        self.assertEqual(self.table.currentRow(), 1)

    def test_edited_row_outside_selection_writes_only_itself(self):
        # Strg+Klick auf die aktuelle Zeile nimmt sie aus der Auswahl, sie
        # bleibt aber 'current'; F2 editiert sie dann. Die anderen markierten
        # Zeilen duerfen davon nichts abbekommen.
        self._select(0, 1)
        _click(self.table, 1, self.GENRE_COL, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(_selected_rows(self.table), [0])
        self.assertEqual(self.table.currentRow(), 1)
        self._key(self.table, Qt.Key.Key_F2)
        self.assertTrue(_editing(self.table))
        editor = self.table.findChild(QLineEdit)
        editor.setText("Techno")
        self._key(editor, Qt.Key.Key_Return)
        self.assertEqual(self._writes(), [("b.mp3", "Techno")])
        self.assertEqual(self._genre(0), "House")

    # -- Sortierung, Rename, Write-Ergebnis -------------------------------

    def test_multi_apply_follows_row_keys_when_sorted(self):
        # Nach Genre sortiert: Hardstyle(b) | House(a) | Trance(c).
        self.table._on_sort_section_clicked(self.GENRE_COL)
        self.app.processEvents()
        self.assertEqual([self.table.row_key(r) for r in range(3)], [1, 0, 2])
        self._select(0, 2)  # Ansichts-Zeilen 0 und 2 = b.mp3 und c.mp3
        editor = self._open_genre_editor_by_click(2)
        editor.setText("Techno")
        self._key(editor, Qt.Key.Key_Return)
        self.assertEqual(self._writes(), [("b.mp3", "Techno"), ("c.mp3", "Techno")])
        self.assertEqual([self._genre(0), self._genre(1), self._genre(2)],
                         ["Techno", "House", "Techno"])

    def test_row_with_rename_in_flight_gets_deferred_write(self):
        self.page._renames_in_flight.add(0)
        self._select(0, 1)
        editor = self._open_genre_editor_by_click(1)
        editor.setText("Techno")
        self._key(editor, Qt.Key.Key_Return)
        self.assertEqual(self._writes(), [("b.mp3", "Techno")])
        self.assertEqual(self.page._deferred_tag_writes.get((0, "genre")), "Techno")
        self.assertEqual(self._genre(0), "Techno")

    def test_failed_write_reverts_only_that_row(self):
        self._select(0, 1)
        editor = self._open_genre_editor_by_click(1)
        editor.setText("Techno")
        self._key(editor, Qt.Key.Key_Return)
        self.page._on_tag_written(0, False, "Techno", "a.mp3", "genre")
        self.page._on_tag_written(1, True, "Techno", "b.mp3", "genre")
        self.assertEqual([self._genre(0), self._genre(1)], ["House", "Techno"])
        self.assertEqual(self._source(1), "manual")
        self.assertNotEqual(self._source(0), "manual")

    # -- Rescan waehrend der Writes ---------------------------------------

    def test_rescan_during_writes_is_parked_and_replaced_by_fresh_scan(self):
        from musicautomate.gui.pages.genre_page import _NO_PENDING
        self._select(0, 1)
        editor = self._open_genre_editor_by_click(1)
        editor.setText("Techno")
        self._key(editor, Qt.Key.Key_Return)
        self.assertEqual(len(self._writes()), 2)
        # Watcher-Rescan mit halb geschriebenem Stand (a schon Techno, b noch nicht).
        stale = [("a.mp3", "Techno", "A", None), ("b.mp3", "Hardstyle", "B", None), ("c.mp3", "Trance", "C", None)]
        with patch.object(self.page, "mark_dirty") as mark_dirty:
            self.page._populate_from_payload(stale)
            # Nicht neu gebaut: Zellen + Auswahl stehen noch.
            self.assertEqual([self._genre(0), self._genre(1)], ["Techno", "Techno"])
            self.assertEqual(_selected_rows(self.table), [0, 1])
            self.page._on_tag_written(0, True, "Techno", "a.mp3", "genre")
            mark_dirty.assert_not_called()
            self.page._on_tag_written(1, True, "Techno", "b.mp3", "genre")
            # Letzter Write zurueck: geparkten (veralteten) Stand verwerfen,
            # frisch einlesen lassen.
            mark_dirty.assert_called_once()
        self.assertIs(self.page._pending_payload, _NO_PENDING)
        self.assertEqual(_selected_rows(self.table), [0, 1])

    def test_matching_parked_payload_is_dropped_without_rescan(self):
        from musicautomate.core.i18n import t
        from musicautomate.gui.pages.genre_page import _NO_PENDING
        self._select(0, 1)
        editor = self._open_genre_editor_by_click(1)
        editor.setText("Techno")
        self._key(editor, Qt.Key.Key_Return)
        # Watcher-Scan startet ('Lade Dateien...') und liefert den ENDSTAND,
        # waehrend die Rueckrufe der Writes noch ausstehen.
        self.page._on_discovery_started()
        final = [("a.mp3", "Techno", "A", "manual"), ("b.mp3", "Techno", "B", "manual"), ("c.mp3", "Trance", "C", None)]
        with patch.object(self.page, "mark_dirty") as mark_dirty:
            self.page._populate_from_payload(final)
            self.page._on_tag_written(0, True, "Techno", "a.mp3", "genre")
            self.page._on_tag_written(1, True, "Techno", "b.mp3", "genre")
            mark_dirty.assert_not_called()
        self.assertIs(self.page._pending_payload, _NO_PENDING)
        self.assertEqual(_selected_rows(self.table), [0, 1])
        self.assertEqual(self._source(1), "manual")
        # Statuszeile abgeschlossen, nicht fuer immer 'Lade Dateien...'.
        self.assertNotEqual(self.page._status.text(), t("Lade Dateien..."))

    def test_scan_started_during_writes_is_not_applied_after_last_write(self):
        # Der Scan beginnt, waehrend Writes laufen, und endet erst NACH dem
        # letzten Rueckruf: sein Stand ist veraltet, obwohl beim Eintreffen
        # kein Write mehr unterwegs ist. Kein Rebuild — frisch einlesen.
        self._select(0, 1)
        editor = self._open_genre_editor_by_click(1)
        editor.setText("Techno")
        self._key(editor, Qt.Key.Key_Return)
        self.page._on_discovery_started()  # Scan-Start mitten in der Write-Serie
        self.page._on_tag_written(0, True, "Techno", "a.mp3", "genre")
        self.page._on_tag_written(1, True, "Techno", "b.mp3", "genre")
        stale = [("a.mp3", "Techno", "A", None), ("b.mp3", "Hardstyle", "B", None), ("c.mp3", "Trance", "C", None)]
        with patch.object(self.page, "mark_dirty") as mark_dirty:
            self.page._populate_from_payload(stale)
            mark_dirty.assert_called_once()
        self.assertEqual([self._genre(0), self._genre(1)], ["Techno", "Techno"])
        self.assertEqual(_selected_rows(self.table), [0, 1])
        self.assertEqual(self._source(0), "manual")

    def test_scan_overlapping_writes_with_final_state_is_simply_accepted(self):
        from musicautomate.core.i18n import t
        self._select(0, 1)
        editor = self._open_genre_editor_by_click(1)
        editor.setText("Techno")
        self._key(editor, Qt.Key.Key_Return)
        self.page._on_discovery_started()
        self.page._on_tag_written(0, True, "Techno", "a.mp3", "genre")
        self.page._on_tag_written(1, True, "Techno", "b.mp3", "genre")
        final = [("a.mp3", "Techno", "A", "manual"), ("b.mp3", "Techno", "B", "manual"), ("c.mp3", "Trance", "C", None)]
        with patch.object(self.page, "mark_dirty") as mark_dirty:
            self.page._populate_from_payload(final)
            mark_dirty.assert_not_called()
        self.assertEqual(_selected_rows(self.table), [0, 1])
        self.assertNotEqual(self.page._status.text(), t("Lade Dateien..."))

    def test_write_counter_tracks_sync_and_deferred_writes_after_rename(self):
        self.page._renames_in_flight.add(0)
        self._select(0, 1)
        editor = self._open_genre_editor_by_click(1)
        editor.setText("Techno")
        self._key(editor, Qt.Key.Key_Return)
        self.assertEqual(self.page._tag_writes_in_flight, 1)  # nur b.mp3
        # Rename von a.mp3 auf Schema-Namen zurueck: Tag-Sync + zurueckgestellter
        # Genre-Write werden dispatcht und muessen beide mitgezaehlt werden.
        self.page._on_file_renamed(0, "ok", "a.mp3", "A - x.mp3", "")
        kinds = sorted((os.path.basename(t._filepath), t._kind) for t in self.pool.tasks)
        self.assertEqual(kinds, [("A - x.mp3", "genre"), ("A - x.mp3", "sync"), ("b.mp3", "genre")])
        self.assertEqual(self.page._tag_writes_in_flight, 3)
        stale = [("A - x.mp3", "House", "A", None), ("b.mp3", "Hardstyle", "B", None), ("c.mp3", "Trance", "C", None)]
        with patch.object(self.page, "mark_dirty") as mark_dirty:
            self.page._populate_from_payload(stale)  # geparkt
            self.page._on_tag_written(0, True, "", "A - x.mp3", "sync")
            self.page._on_tag_written(1, True, "Techno", "b.mp3", "genre")
            mark_dirty.assert_not_called()
            self.page._on_tag_written(0, True, "Techno", "A - x.mp3", "genre")
            mark_dirty.assert_called_once()
        self.assertEqual(self.page._tag_writes_in_flight, 0)
        self.assertEqual(_selected_rows(self.table), [0, 1])

    def test_overlapped_scan_with_queued_rescan_requests_no_extra_scan(self):
        # Hat der Watcher waehrend des Scans schon einen Neustart angefordert
        # (_scan_pending), deckt der den veralteten Stand ab — kein weiterer
        # voller Cloud-Scan per mark_dirty.
        self._select(0, 1)
        editor = self._open_genre_editor_by_click(1)
        editor.setText("Techno")
        self._key(editor, Qt.Key.Key_Return)
        self.page._on_discovery_started()
        self.page._on_tag_written(0, True, "Techno", "a.mp3", "genre")
        self.page._on_tag_written(1, True, "Techno", "b.mp3", "genre")
        self.page._scan_pending = True
        stale = [("a.mp3", "Techno", "A", None), ("b.mp3", "Hardstyle", "B", None), ("c.mp3", "Trance", "C", None)]
        with patch.object(self.page, "mark_dirty") as mark_dirty:
            self.page._populate_from_payload(stale)
            mark_dirty.assert_not_called()
        self.assertEqual([self._genre(0), self._genre(1)], ["Techno", "Techno"])
        self.assertEqual(_selected_rows(self.table), [0, 1])

    def test_write_callback_does_not_clobber_reopened_editor(self):
        # Writes laufen noch (Cloud-Laufwerk). Nutzer oeffnet den Genre-Editor
        # derselben markierten Zeile erneut und tippt — der Rueckruf des
        # ersten Writes darf den getippten Text nicht ueberschreiben (Qt
        # spiegelt JEDE Datenaenderung der Zelle per setEditorData zurueck).
        self._select(0, 1)
        editor = self._open_genre_editor_by_click(1)
        editor.setText("Techno")
        self._key(editor, Qt.Key.Key_Return)
        editor = self._open_genre_editor_by_click(1)
        editor.setText("Tech")
        self.page._on_tag_written(1, True, "Techno", "b.mp3", "genre")
        self.assertTrue(_editing(self.table))
        self.assertEqual(editor.text(), "Tech")
        editor.setText("Tech House")
        self._key(editor, Qt.Key.Key_Return)
        self.assertEqual([self._genre(0), self._genre(1)], ["Tech House", "Tech House"])
        self.assertIn(("a.mp3", "Tech House"), self._writes())
        self.assertIn(("b.mp3", "Tech House"), self._writes())
        self.assertEqual(self._source(1), "manual")

    def test_failed_write_revert_does_not_clobber_reopened_editor(self):
        # Wie oben, nur schlaegt der Write fehl: der Revert auf den alten
        # Wert darf den getippten Text nicht ersetzen — sonst kopierte das
        # naechste Enter den ALTEN Wert auf alle markierten Zeilen.
        self._select(0, 1)
        editor = self._open_genre_editor_by_click(1)
        editor.setText("Techno")
        self._key(editor, Qt.Key.Key_Return)
        self.page._on_tag_written(0, True, "Techno", "a.mp3", "genre")
        editor = self._open_genre_editor_by_click(1)
        editor.setText("Tech House")
        self.page._on_tag_written(1, False, "Techno", "b.mp3", "genre")
        self.assertTrue(_editing(self.table))
        self.assertEqual(editor.text(), "Tech House")
        self.assertEqual(self._genre(1), "Hardstyle")  # Zelle selbst ist zurueckgesetzt
        self._key(editor, Qt.Key.Key_Return)
        self.assertEqual([self._genre(0), self._genre(1)], ["Tech House", "Tech House"])
        self.assertIn(("a.mp3", "Tech House"), self._writes())
        self.assertIn(("b.mp3", "Tech House"), self._writes())
        self.assertNotIn(("a.mp3", "Hardstyle"), self._writes())

    def test_parked_payload_keeps_its_own_scan_start_generation(self):
        # S1 startet vor den Writes, sein (veralteter) Stand wird waehrend
        # des Editierens geparkt. Danach startet S2 (Startstand = nach allen
        # Writes). Wird der geparkte S1-Stand nach Editier-Ende angewendet,
        # muss er gegen SEINEN Startstand geprueft werden — nicht gegen den
        # von S2 — sonst baut er die Tabelle mit alten Genres neu.
        self.page._on_discovery_started()  # S1
        self._select(0, 1)
        editor = self._open_genre_editor_by_click(1)
        editor.setText("Techno")
        self._key(editor, Qt.Key.Key_Return)
        self.page._on_tag_written(0, True, "Techno", "a.mp3", "genre")
        self.page._on_tag_written(1, True, "Techno", "b.mp3", "genre")
        editor = self._open_genre_editor_by_click(1)  # Nutzer editiert wieder
        stale = [("a.mp3", "House", "A", None), ("b.mp3", "Hardstyle", "B", None), ("c.mp3", "Trance", "C", None)]
        self.page._populate_from_payload(stale)  # S1-Ergebnis: geparkt (EditingState)
        self.page._on_discovery_started()  # S2 startet (Watcher-Neustart)
        self._key(editor, Qt.Key.Key_Escape)
        self.assertFalse(_editing(self.table))
        with patch.object(self.page, "mark_dirty") as mark_dirty:
            self.page._apply_pending_payload()
            mark_dirty.assert_called_once()
        self.assertEqual([self._genre(0), self._genre(1)], ["Techno", "Techno"])
        self.assertEqual(_selected_rows(self.table), [0, 1])

    def test_result_of_superseded_scan_worker_is_dropped(self):
        # Das Ergebnis eines Discovery-Workers kommt als queued Signal.
        # Startete dazwischen schon ein neuer Scan (isRunning() ist direkt
        # nach run() False, das Ergebnis liegt aber noch in der Queue), ist
        # das alte Ergebnis veraltet: nicht anwenden — sonst Rebuild mit
        # alten Genres und die Auswahl ist weg.
        self.page._scan_seq = 5  # der aktuelle (neue) Scan
        self.page._deliver_discovery_result(4, {"payload": [("a.mp3", "Techno", "A", None)]})
        self.assertEqual(self.table.rowCount(), 3)
        self.page._deliver_discovery_result(5, {"payload": [("a.mp3", "Techno", "A", None)]})
        self.assertEqual(self.table.rowCount(), 1)
        self.assertEqual(self._genre(0), "Techno")

    def test_rescan_without_writes_in_flight_still_rebuilds(self):
        # Kein Write unterwegs -> ein abweichender Payload baut wie bisher neu.
        self.page._populate_from_payload([("a.mp3", "Techno", "A", None)])
        self.assertEqual(self.table.rowCount(), 1)
        self.assertEqual(self._genre(0), "Techno")


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class GenrePageLifetimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_page_is_released_after_discovery_connection(self):
        # Die Verbindung finished_result -> Page darf die Page nicht stark
        # halten: beim Sprachwechsel (stop_workers + deleteLater) bliebe
        # sonst jede Discovery-Page samt Daten dauerhaft im Speicher.
        import gc
        import weakref
        from PySide6.QtCore import QCoreApplication
        from musicautomate.gui.pages.genre_page import GenrePage
        page = GenrePage()
        page._discovery_scan_fn = lambda: (lambda cancel: [])
        page._start_discovery()
        page._scan_worker.wait(5000)
        for _ in range(5):
            self.app.processEvents()
        ref = weakref.ref(page)
        page.stop_workers()
        page.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        del page
        for _ in range(3):
            gc.collect()
        self.assertIsNone(ref(), "GenrePage lebt nach deleteLater + gc weiter (Leak)")


if __name__ == "__main__":
    unittest.main()
