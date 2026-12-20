"""GUI-Test (offscreen): Doppelklick auf einen Track, waehrend im Genre-Modul
ein Feld bearbeitet wird.

Fehlerbild (20.12.2026): Ist ein Genre-Feld im Editor und die Vorschlagsliste
offen, schliesst der ERSTE Klick eines Doppelklicks nur die Liste und wird
dabei verbraucht. Die Tabelle sieht dann allein den Doppelklick; Qt stuft ihn
zum einfachen Klick herab (sein gemerkter Press zeigt auf eine andere Zelle)
und meldet kein doubleClicked. Folge: die Datei spielt nicht — und auf einer
schon markierten Zeile startet die Klick-Bearbeitung den Dateinamen-Editor.

Jetzt: Ein Doppelklick bleibt ein Doppelklick (AutoRowTable meldet ihn selbst,
wenn Qt ihn herabstuft), und der Nachklick eines Doppelklicks auf derselben
Zelle (Dreifachklick) startet kein Umbenennen.

Die Klicks gehen ueber das Fenster (QWindow), also durch dieselbe Kette wie
echte Maus-Ereignisse: Press, Release, Press (daraus macht Qt den
Doppelklick), Release.

Lauf: QT_QPA_PLATFORM=offscreen python -m pytest tests/test_genre_double_click_while_editing.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest.mock import patch

try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QAbstractItemView, QApplication, QTableWidgetItem
    _QT_OK = True
except Exception:
    _QT_OK = False

LEFT = Qt.MouseButton.LeftButton if _QT_OK else None
NOMOD = Qt.KeyboardModifier.NoModifier if _QT_OK else None
CTRL = Qt.KeyboardModifier.ControlModifier if _QT_OK else None


class _FakePool:
    def __init__(self):
        self.tasks = []

    def start(self, task):
        self.tasks.append(task)


class _WindowClicks:
    """Maus ueber das Fenster (wie das Betriebssystem). gap_ms = Abstand zum
    vorigen Ereignis; zwei Press innerhalb der Doppelklick-Zeit ergeben einen
    Doppelklick."""

    def _wpos(self, row, col):
        center = self.table.visualRect(self.table.model().index(row, col)).center()
        return self.table.viewport().mapTo(self.top, center)

    def _press_release(self, pos, gap_ms, modifiers=None):
        mods = NOMOD if modifiers is None else modifiers
        QTest.mousePress(self.win, LEFT, mods, pos, gap_ms)
        QTest.mouseRelease(self.win, LEFT, mods, pos, 20)
        self.app.processEvents()

    def _slow_gap(self):
        return QApplication.doubleClickInterval() + 100

    def _click(self, row, col, modifiers=None):
        """Einzelner Klick, sicher KEIN Teil eines Doppelklicks."""
        self._press_release(self._wpos(row, col), self._slow_gap(), modifiers)

    def _double_click(self, row, col):
        pos = self._wpos(row, col)
        self._press_release(pos, self._slow_gap())
        self._press_release(pos, 120)

    def _editing(self) -> bool:
        return self.table.state() == QAbstractItemView.State.EditingState

    def _wait_double_click_interval(self):
        QTest.qWait(QApplication.doubleClickInterval() + 200)


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class GenreDoubleClickWhileEditingTests(_WindowClicks, unittest.TestCase):
    ROWS = [
        ("a.mp3", "House", "A", None),
        ("b.mp3", "Hardstyle", "B", None),
        ("c.mp3", "?", "C", None, ("Techno", "Trance", "House")),
        ("d.mp3", "Techno", "D", None),
    ]

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from musicautomate.gui.pages.genre_page import GenrePage
        self.page = GenrePage()
        self.page._populate_from_payload(list(self.ROWS))
        self.page._threadpool = _FakePool()
        patcher = patch.object(self.page, "_open_file")
        self.opened = patcher.start()
        self.addCleanup(patcher.stop)
        self.page.resize(1100, 600)
        self.page.show()
        self.page.activateWindow()
        QTest.qWaitForWindowActive(self.page, 2000)
        self.app.processEvents()
        self.table = self.page._table
        self.top = self.page.window()
        self.win = self.top.windowHandle()

    def tearDown(self):
        popup = QApplication.activePopupWidget()
        if popup is not None:
            popup.hide()
        self.page.hide()
        self.page.deleteLater()
        self.app.processEvents()

    # -- Helfer ---------------------------------------------------------

    def _open_genre_editor(self, row):
        self._click(row, 2)
        self._click(row, 2)
        QTest.qWait(80)   # Vorschlagsliste oeffnet nach dem Anzeigen des Editors
        self.assertTrue(self._editing(), "Genre-Editor sollte offen sein")

    def _open_suggestions(self, row=2):
        self._open_genre_editor(row)
        self.assertIsNotNone(QApplication.activePopupWidget(), "Vorschlagsliste sollte offen sein")

    def _opened_names(self):
        return [os.path.basename(str(call.args[0])) for call in self.opened.call_args_list]

    def _assert_played_and_no_editor(self, name):
        self.assertEqual(self._opened_names(), [name])
        self._wait_double_click_interval()
        self.assertFalse(self._editing(), "es darf kein Editor aufgehen")
        self.assertEqual(self._opened_names(), [name])

    # -- Vorschlagsliste offen: der Doppelklick spielt den Track -------------

    def test_other_track_plays_when_suggestions_are_open(self):
        self._open_suggestions(2)
        self._double_click(1, 0)
        self._assert_played_and_no_editor("b.mp3")
        self.assertEqual(self.table.currentRow(), 1)
        self.assertIsNone(QApplication.activePopupWidget())

    def test_same_track_plays_instead_of_filename_editor(self):
        # Die bearbeitete Zeile ist markiert: frueher ging hier der
        # Dateinamen-Editor auf.
        self._open_suggestions(2)
        self._double_click(2, 0)
        self._assert_played_and_no_editor("c.mp3")

    def test_other_selected_track_plays_instead_of_filename_editor(self):
        # Mehrfachauswahl (Genre fuer mehrere Tracks): Doppelklick auf einen
        # anderen MARKIERTEN Track.
        self._click(2, 2)
        self._click(1, 2, CTRL)
        self._click(2, 2)
        QTest.qWait(80)
        self.assertTrue(self._editing())
        self.assertIsNotNone(QApplication.activePopupWidget())
        self._double_click(1, 0)
        self._assert_played_and_no_editor("b.mp3")

    def test_other_track_plays_after_typing_in_the_genre_field(self):
        self._open_genre_editor(0)
        QTest.keyClicks(QApplication.focusWidget(), "T")
        QTest.qWait(80)
        self.assertIsNotNone(QApplication.activePopupWidget(), "Vorschlagsliste sollte offen sein")
        self._double_click(1, 0)
        self._assert_played_and_no_editor("b.mp3")
        # Halb getippter Text wird beim Klick woanders verworfen (wie bisher).
        self.assertEqual(self.table.item(0, 2).text(), "House")

    def test_genre_cell_double_click_still_means_edit(self):
        # Doppelklick auf eine Genre-Zelle heisst weiter "bearbeiten".
        self._open_suggestions(2)
        self._double_click(1, 2)
        self.assertTrue(self._editing())
        self.assertEqual((self.table.currentRow(), self.table.currentColumn()), (1, 2))
        self.opened.assert_not_called()

    def test_double_click_below_the_rows_opens_nothing(self):
        self._open_suggestions(2)
        last = self.table.visualRect(self.table.model().index(self.table.rowCount() - 1, 0))
        pos = self.table.viewport().mapTo(self.top, last.bottomLeft()) + last.bottomLeft() * 0
        pos.setY(pos.y() + 40)
        pos.setX(pos.x() + 30)
        self._press_release(pos, self._slow_gap())
        self._press_release(pos, 120)
        self._wait_double_click_interval()
        self.opened.assert_not_called()
        self.assertFalse(self._editing())

    # -- ohne Vorschlagsliste: unveraendert -------------------------------

    def test_other_track_plays_with_plain_editor(self):
        self._open_genre_editor(0)
        self.assertIsNone(QApplication.activePopupWidget())
        self._double_click(1, 0)
        self._assert_played_and_no_editor("b.mp3")

    def test_slow_second_click_on_filename_still_renames(self):
        # Explorer-Stil bleibt: zweiter, LANGSAMER Klick auf den Dateinamen
        # einer markierten Zeile oeffnet den Dateinamen-Editor.
        self._click(1, 0)
        self._click(1, 0)
        self.assertFalse(self._editing())
        self._wait_double_click_interval()
        self.assertTrue(self._editing())
        self.assertEqual(self.table.currentColumn(), 0)
        self.opened.assert_not_called()

    # -- Dreifachklick -----------------------------------------------------

    def test_triple_click_plays_once_and_does_not_rename(self):
        pos = self._wpos(1, 0)
        self._press_release(pos, self._slow_gap())
        self._press_release(pos, 120)
        self._press_release(pos, 120)
        self._assert_played_and_no_editor("b.mp3")

    def test_click_after_the_double_click_time_renames_again(self):
        self._double_click(1, 0)
        self.assertEqual(self._opened_names(), ["b.mp3"])
        self._click(1, 0)             # deutlich spaeter, eigener Klick
        self._wait_double_click_interval()
        self.assertTrue(self._editing())
        self.assertEqual(self.table.currentColumn(), 0)


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class TableDoubleClickRobustTests(_WindowClicks, unittest.TestCase):
    """AutoRowTable allein: der Doppelklick ueberlebt einen Neuaufbau der
    Tabelle zwischen den beiden Klicks (Rescan waehrend eines Laufs)."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from musicautomate.gui.widgets.auto_row_table import AutoRowTable
        self.table = AutoRowTable()
        self.table.setColumnCount(2)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.EditKeyPressed)
        self.table.enable_click_edit(columns=(0,))
        self._fill()
        self.table.resize(600, 300)
        self.table.show()
        self.table.activateWindow()
        QTest.qWaitForWindowActive(self.table, 2000)
        self.app.processEvents()
        self.top = self.table.window()
        self.win = self.top.windowHandle()
        self.double_clicked = []
        self.table.cellDoubleClicked.connect(lambda r, c: self.double_clicked.append((r, c)))

    def tearDown(self):
        self.table.hide()
        self.table.deleteLater()
        self.app.processEvents()

    def _fill(self, disabled_row=None):
        self.table.setRowCount(0)
        for row, name in enumerate(("a.mp3", "b.mp3", "c.mp3")):
            self.table.insertRow(row)
            for col, text in enumerate((name, "x")):
                item = QTableWidgetItem(text)
                if row == disabled_row:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
                self.table.setItem(row, col, item)

    def test_double_click_survives_a_rebuild_between_the_clicks(self):
        pos = self._wpos(1, 0)
        self._press_release(pos, self._slow_gap())
        self._fill()                      # Rescan: alle Zeilen neu
        self.app.processEvents()
        self._press_release(pos, 120)
        self.assertEqual(self.double_clicked, [(1, 0)])
        self._wait_double_click_interval()
        self.assertFalse(self._editing())

    def test_plain_double_click_is_reported_once(self):
        self._double_click(1, 0)
        self.assertEqual(self.double_clicked, [(1, 0)])
        self._wait_double_click_interval()
        self.assertFalse(self._editing())

    def test_disabled_row_reports_no_double_click_after_rebuild(self):
        pos = self._wpos(1, 0)
        self._press_release(pos, self._slow_gap())
        self._fill(disabled_row=1)
        self.app.processEvents()
        self._press_release(pos, 120)
        self.assertEqual(self.double_clicked, [])

    def _count_double_click_events(self):
        """Zaehlt die Doppelklick-Ereignisse, die beim Viewport ankommen —
        damit die Tests unten sicher sind, dass Qt ueberhaupt einen
        Doppelklick erzeugt hat."""
        from PySide6.QtCore import QEvent, QObject

        events = []

        class _Counter(QObject):
            def eventFilter(self, obj, event):
                if event.type() == QEvent.Type.MouseButtonDblClick:
                    events.append(event.position().toPoint())
                return False

        counter = _Counter(self.table)
        self.table.viewport().installEventFilter(counter)
        return events

    def _border_positions(self, first, second):
        """Zwei Fensterpunkte drei Pixel auseinander, der erste noch in Zelle
        `first`, der zweite schon in Zelle `second` (benachbart)."""
        model = self.table.model()
        rect = self.table.visualRect(model.index(*first))
        if first[0] != second[0]:
            a = rect.center()
            a.setY(rect.bottom() - 1)
            b = rect.center()
            b.setY(rect.bottom() + 2)
        else:
            a = rect.center()
            a.setX(rect.right() - 1)
            b = rect.center()
            b.setX(rect.right() + 2)
        vp = self.table.viewport()
        self.assertEqual(
            (self.table.indexAt(a).row(), self.table.indexAt(a).column()), first)
        self.assertEqual(
            (self.table.indexAt(b).row(), self.table.indexAt(b).column()), second)
        return vp.mapTo(self.top, a), vp.mapTo(self.top, b)

    def test_two_rows_at_their_border_are_no_double_click(self):
        # Zwei schnelle Klicks auf ZWEI Zeilen dicht an ihrer Grenze: Qt macht
        # daraus ein Doppelklick-Ereignis, stuft es aber zum einfachen Klick
        # herab (anderer Index). Dabei bleibt es: kein doubleClicked.
        events = self._count_double_click_events()
        first, second = self._border_positions((0, 0), (1, 0))
        self._press_release(first, self._slow_gap())
        self._press_release(second, 120)
        self.assertEqual(len(events), 1, "Qt sollte einen Doppelklick erzeugen")
        self.assertEqual(self.double_clicked, [])
        self.assertEqual(self.table.currentRow(), 1)

    def test_two_columns_at_their_border_are_no_double_click(self):
        events = self._count_double_click_events()
        first, second = self._border_positions((1, 0), (1, 1))
        self._press_release(first, self._slow_gap())
        self._press_release(second, 120)
        self.assertEqual(len(events), 1, "Qt sollte einen Doppelklick erzeugen")
        self.assertEqual(self.double_clicked, [])

    def test_far_apart_rows_are_no_double_click_at_all(self):
        # Weit auseinander erzeugt Qt gar keinen Doppelklick.
        events = self._count_double_click_events()
        self._press_release(self._wpos(0, 0), self._slow_gap())
        self._press_release(self._wpos(2, 0), 120)
        self.assertEqual(events, [])
        self.assertEqual(self.double_clicked, [])

if __name__ == "__main__":
    unittest.main()
