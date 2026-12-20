"""Export-Verlauf: Rechtsklick -> "Im Ordner anzeigen" (02.12.2026).

Anforderung (02.12.2026): Ein Rechtsklick auf einen Track im Export-Verlauf
oeffnet den Ordner, die Datei darin zentriert ausgewaehlt.

Befund (fehlende Funktion, kein Fehlverhalten):
gui/widgets/export_history_view.py:79 — die Verlaufs-Tabelle hatte kein
Kontextmenue. Wer eine exportierte Datei in der Library sehen wollte, musste
Genre-Ordner und Datei im Explorer selbst suchen.

Was die Ansicht jetzt tut:
- Rechtsklick auf eine Zeile -> Menue an der Maus mit "Im Ordner anzeigen";
  es gilt die Zeile UNTER DER MAUS (nicht die Auswahl). Kontextmenue-Taste
  bzw. Shift+F10 (Qt meldet beide als Tastatur-Kontextmenue) -> dasselbe Menue
  fuer die aktuelle Zeile.
- Liegt die Datei nicht mehr dort (exists False) bzw. ist sie ein Export eines
  anderen Rechners, der hier fehlt: Eintrag deaktiviert, der Grund steht im
  Text und im Tooltip (kein Explorer, der stattdessen "Dokumente" oeffnet).
  exists None (nicht pruefbar): versuchen.
- Die Ansicht bleibt eine reine Liste: Doppelklick/Enter tun weiter nichts.

reveal_in_folder (Windows): SHOpenFolderAndSelectItems ueber ctypes —
waehlt die Datei aus und scrollt sie in den sichtbaren Bereich; mittig
ausrichten bietet Windows dafuer nicht an. Faellt das aus: EINE Befehlszeile
explorer /select,"<pfad>". Alles in einem Hintergrund-Thread: der GUI-Thread
fasst die Library (evtl. Cloud-Laufwerk) nicht an und wartet auf nichts. Sonst (Entwicklung
unter Linux): der Ordner per QDesktopServices.openUrl.

Lauf: python -m pytest tests/test_export_history_reveal.py -q
"""

import logging
import os
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QPoint, Qt, QUrl
    from PySide6.QtGui import QContextMenuEvent
    from PySide6.QtWidgets import QApplication, QTableWidgetSelectionRange
    _QT_OK = True
except Exception:  # pragma: no cover
    _QT_OK = False

from musicautomate.core import export_history as eh
from musicautomate.core import i18n
from musicautomate.core.i18n import t

NOW = datetime(2026, 12, 2, 12, 0, 0)
LIB = os.path.join(os.sep, "lib")


def _row(name, *, minutes=0, genre="Techno", host="STUDIOPC", exists=True, foreign=False):
    when = NOW - timedelta(minutes=minutes)
    path = os.path.join(LIB, genre, name)
    return eh.HistoryRow(
        ts=when.isoformat(timespec="seconds"), filename=name, genre=genre, dst=path, path=path,
        host=host, overwritten=False, source="export", exists=exists, foreign=foreign,
    )


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class _QtCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        patcher = mock.patch.object(i18n, "_current_language", "de")
        patcher.start()
        self.addCleanup(patcher.stop)


class HistoryContextMenuTests(_QtCase):
    def setUp(self):
        super().setUp()
        from musicautomate.gui.widgets import export_history_view as ehv
        self.ehv = ehv
        self.view = ehv.ExportHistoryView()
        self.addCleanup(self.view.deleteLater)
        self.table = self.view.table
        # Core-Reihenfolge: juengste zuerst.
        self.rows = [
            _row("Charlotte de Witte, Avalon, GMS, Age of Acid - The Portal (Techno Version).mp3", minutes=1),
            _row("Alpha - Weg.mp3", minutes=2, exists=False),
            _row("Beta - Laptop.mp3", minutes=3, host="STUDIOLAPTOP", exists=False, foreign=True),
            _row("Gamma - Ungeprueft.mp3", minutes=4, exists=None),
            _row("Delta - Laptop hier.mp3", minutes=5, host="STUDIOLAPTOP", exists=True, foreign=True),
        ]
        self.view.set_rows(self.rows)
        self.view.resize(1000, 500)
        self.view.show()
        self.app.processEvents()
        self.menus = []
        self.view._exec_menu = lambda menu, pos: self.menus.append((menu, QPoint(pos)))
        reveal = mock.patch.object(ehv, "reveal_in_folder")
        self.reveal = reveal.start()
        self.addCleanup(reveal.stop)

    def _view_row(self, filename):
        V = self.view
        for r in range(self.table.rowCount()):
            if self.table.item(r, V.COL_FILE).text() == filename:
                return r
        self.fail(filename)

    def _right_click(self, view_row):
        rect = self.table.visualRect(self.table.model().index(view_row, self.view.COL_FILE))
        pos = rect.center()
        global_pos = self.table.viewport().mapToGlobal(pos)
        event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, pos, global_pos)
        QApplication.sendEvent(self.table.viewport(), event)
        return global_pos

    def _keyboard_menu(self):
        event = QContextMenuEvent(QContextMenuEvent.Reason.Keyboard, QPoint(5, 5),
                                  self.table.mapToGlobal(QPoint(5, 5)))
        QApplication.sendEvent(self.table, event)

    def _only_action(self):
        self.assertEqual(len(self.menus), 1, "genau ein Menue erwartet")
        actions = [a for a in self.menus[0][0].actions() if not a.isSeparator()]
        self.assertEqual(len(actions), 1)
        return actions[0]

    def test_right_click_offers_show_in_folder_at_the_mouse(self):
        row = self._view_row(self.rows[0].filename)
        global_pos = self._right_click(row)
        action = self._only_action()
        self.assertEqual(action.text(), t("Im Ordner anzeigen"))
        self.assertTrue(action.isEnabled())
        self.assertEqual(self.menus[0][1], global_pos)
        action.trigger()
        self.reveal.assert_called_once_with(self.rows[0].path)

    def test_the_row_under_the_mouse_counts_not_the_selection(self):
        a, b = self._view_row(self.rows[0].filename), self._view_row(self.rows[4].filename)
        self.table.clearSelection()
        self.table.setRangeSelected(QTableWidgetSelectionRange(a, 0, a, self.table.columnCount() - 1), True)
        self.table.setCurrentCell(a, self.view.COL_FILE)
        self._right_click(b)
        self._only_action().trigger()
        self.reveal.assert_called_once_with(self.rows[4].path)

    def test_after_sorting_the_menu_still_names_the_right_file(self):
        self.table.horizontalHeader().sectionClicked.emit(self.view.COL_FILE)     # A..Z
        self.assertEqual(self.table.item(0, self.view.COL_FILE).text(), "Alpha - Weg.mp3")
        self._right_click(1)                                                      # Beta
        self.assertFalse(self._only_action().isEnabled())
        self.menus.clear()
        self._right_click(2)                                                      # Charlotte
        self._only_action().trigger()
        self.reveal.assert_called_once_with(self.rows[0].path)

    def test_a_file_that_is_gone_is_greyed_out_with_the_reason(self):
        self._right_click(self._view_row("Alpha - Weg.mp3"))
        action = self._only_action()
        self.assertFalse(action.isEnabled())
        self.assertEqual(action.text(), t("Im Ordner anzeigen – Datei liegt nicht mehr dort"))
        self.assertEqual(action.toolTip(),
                         t("Die Datei liegt nicht mehr an diesem Ort (verschoben, umbenannt oder gelöscht)."))
        self.assertTrue(self.menus[0][0].toolTipsVisible())
        action.trigger()
        self.reveal.assert_not_called()

    def test_a_foreign_export_missing_here_is_greyed_out_with_the_reason(self):
        self._right_click(self._view_row("Beta - Laptop.mp3"))
        action = self._only_action()
        self.assertFalse(action.isEnabled())
        self.assertEqual(action.text(), t("Im Ordner anzeigen – nicht in der Library dieses Rechners"))
        self.assertEqual(action.toolTip(),
                         t("Auf {host} exportiert – liegt nicht in der Library dieses Rechners.").format(
                             host="STUDIOLAPTOP"))
        action.trigger()
        self.reveal.assert_not_called()

    def test_an_unchecked_file_is_tried(self):
        self._right_click(self._view_row("Gamma - Ungeprueft.mp3"))
        action = self._only_action()
        self.assertTrue(action.isEnabled())
        action.trigger()
        self.reveal.assert_called_once_with(self.rows[3].path)

    def test_a_foreign_export_that_is_here_can_be_shown(self):
        self._right_click(self._view_row("Delta - Laptop hier.mp3"))
        self._only_action().trigger()
        self.reveal.assert_called_once_with(self.rows[4].path)

    def test_right_click_below_the_last_row_opens_nothing(self):
        pos = QPoint(20, self.table.viewport().height() - 2)
        self.assertEqual(self.table.rowAt(pos.y()), -1)
        event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, pos, self.table.viewport().mapToGlobal(pos))
        QApplication.sendEvent(self.table.viewport(), event)
        self.assertEqual(self.menus, [])

    def test_menu_key_and_shift_f10_open_the_menu_of_the_current_row(self):
        # Qt meldet beide Tasten als Kontextmenue-Ereignis mit Grund
        # "Keyboard" an das Widget mit dem Fokus — die Position darin ist
        # nicht die der aktuellen Zeile, also zaehlt die aktuelle Zeile.
        row = self._view_row("Delta - Laptop hier.mp3")
        self.table.setCurrentCell(row, self.view.COL_FILE)
        self._keyboard_menu()
        action = self._only_action()
        action.trigger()
        self.reveal.assert_called_once_with(self.rows[4].path)
        rect = self.table.visualRect(self.table.model().index(row, self.view.COL_FILE))
        self.assertTrue(rect.contains(self.table.viewport().mapFromGlobal(self.menus[0][1])))

    def test_keyboard_menu_without_a_visible_current_row_opens_nothing(self):
        self.table.setCurrentCell(-1, -1)
        self._keyboard_menu()
        self.assertEqual(self.menus, [])
        row = self._view_row("Alpha - Weg.mp3")
        self.table.setCurrentCell(row, self.view.COL_FILE)
        self.view.set_filter("Charlotte")                  # die aktuelle Zeile ist ausgeblendet
        self.assertTrue(self.table.isRowHidden(row))
        self._keyboard_menu()
        self.assertEqual(self.menus, [])

    def test_the_list_still_plays_and_opens_nothing(self):
        # Seit 28.11.2026: aus dem Verlauf wird nichts abgespielt.
        from PySide6.QtTest import QTest
        self.table.selectRow(0)
        self.table.setFocus()
        self.table.cellDoubleClicked.emit(0, self.view.COL_FILE)
        QTest.keyClick(self.table, Qt.Key.Key_Return)
        self.reveal.assert_not_called()
        self.assertEqual(self.menus, [])

    def test_english_texts(self):
        with mock.patch.object(i18n, "_current_language", "en"):
            self._right_click(self._view_row("Alpha - Weg.mp3"))
            self.assertEqual(self._only_action().text(), "Show in folder – file is no longer there")


# ----------------------------------------------------------------------
# reveal_in_folder: der Aufruf ins Betriebssystem
# ----------------------------------------------------------------------

@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class RevealInFolderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from musicautomate.gui.widgets import export_history_view as ehv
        self.ehv = ehv
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.folder = os.path.join(self._tmp.name, "Techno")
        os.mkdir(self.folder)
        self.path = os.path.join(
            self.folder, "Charlotte de Witte, Avalon, GMS, Age of Acid - The Portal (Techno Version).mp3")
        open(self.path, "wb").close()

    def test_windows_returns_at_once_and_works_in_a_background_thread(self):
        ehv = self.ehv
        release = threading.Event()
        seen = []

        def slow(path):
            seen.append((path, threading.current_thread() is threading.main_thread()))
            release.wait(5)                                # Cloud-Laufwerk haengt

        def no_fs(*_a, **_k):
            raise AssertionError("Dateizugriff im GUI-Thread")

        with mock.patch.object(ehv, "_WINDOWS", True), \
                mock.patch.object(ehv, "_reveal_windows", slow), \
                mock.patch.object(ehv.os.path, "exists", no_fs), \
                mock.patch.object(ehv.os.path, "isdir", no_fs):
            started = time.monotonic()
            ehv.reveal_in_folder(self.path)
            self.assertLess(time.monotonic() - started, 1.0)
            deadline = time.monotonic() + 5
            while not seen and time.monotonic() < deadline:
                time.sleep(0.01)
        release.set()
        self.assertEqual(seen, [(self.path, False)])

    def test_windows_selects_the_file_through_the_shell(self):
        ehv = self.ehv
        with mock.patch.object(ehv, "_shell_select", return_value=True) as shell, \
                mock.patch.object(ehv, "_explorer_select") as explorer:
            ehv._reveal_windows(self.path)
        shell.assert_called_once_with(os.path.normpath(self.path))
        explorer.assert_not_called()

    def test_windows_falls_back_to_explorer_select(self):
        ehv = self.ehv
        for failure in (mock.Mock(return_value=False), mock.Mock(side_effect=OSError("COM"))):
            with self.subTest(failure=failure):
                with mock.patch.object(ehv, "_shell_select", failure), \
                        mock.patch.object(ehv, "_explorer_select") as explorer:
                    ehv._reveal_windows(self.path)
                explorer.assert_called_once_with(os.path.normpath(self.path))

    def test_explorer_select_is_one_command_line_with_the_path_quoted(self):
        ehv = self.ehv
        path = r"N:\Music\Library\Techno\Charlotte de Witte, Avalon, GMS, Age of Acid - The Portal (Techno Version).mp3"
        with mock.patch.object(ehv.subprocess, "Popen") as popen:
            ehv._explorer_select(path)
        popen.assert_called_once()
        args, _kwargs = popen.call_args
        self.assertEqual(args, ('explorer /select,"' + path + '"',))

    def test_a_missing_file_opens_only_its_folder(self):
        # exists None in der Liste, die Datei ist aber weg: kein /select (der
        # Explorer oeffnete sonst "Dokumente"), nur der Ordner.
        ehv = self.ehv
        os.remove(self.path)
        with mock.patch.object(ehv, "_shell_select") as shell, \
                mock.patch.object(ehv, "_explorer_select") as explorer, \
                mock.patch.object(ehv.os, "startfile", create=True) as startfile:
            ehv._reveal_windows(self.path)
        shell.assert_not_called()
        explorer.assert_not_called()
        startfile.assert_called_once_with(os.path.normpath(self.folder))

    def test_nothing_reachable_opens_nothing_and_is_logged(self):
        ehv = self.ehv
        gone = os.path.join(self._tmp.name, "Weg", "A - B.mp3")
        with mock.patch.object(ehv, "_shell_select") as shell, \
                mock.patch.object(ehv, "_explorer_select") as explorer, \
                mock.patch.object(ehv.os, "startfile", create=True) as startfile, \
                self.assertLogs(ehv.__name__, logging.WARNING):
            ehv._reveal_windows(gone)
        shell.assert_not_called()
        explorer.assert_not_called()
        startfile.assert_not_called()

    def test_a_failing_explorer_is_logged_not_raised(self):
        ehv = self.ehv
        with mock.patch.object(ehv, "_shell_select", return_value=False), \
                mock.patch.object(ehv.subprocess, "Popen", side_effect=OSError("kaputt")), \
                self.assertLogs(ehv.__name__, logging.WARNING):
            ehv._reveal_windows(self.path)                 # wirft nicht

    def test_other_systems_open_the_folder(self):
        ehv = self.ehv
        with mock.patch.object(ehv, "_WINDOWS", False), \
                mock.patch.object(ehv.QDesktopServices, "openUrl") as open_url, \
                mock.patch.object(ehv, "_reveal_windows") as windows:
            ehv.reveal_in_folder(self.path)
        windows.assert_not_called()
        open_url.assert_called_once_with(QUrl.fromLocalFile(self.folder))


class RevealStringsTests(unittest.TestCase):
    def test_every_new_string_has_an_english_mapping(self):
        for key in ("Im Ordner anzeigen", "Im Ordner anzeigen – Datei liegt nicht mehr dort",
                    "Im Ordner anzeigen – nicht in der Library dieses Rechners"):
            self.assertIn(key, i18n._EN, key)
            self.assertNotEqual(i18n._EN[key], key, key)


if __name__ == "__main__":
    unittest.main()
