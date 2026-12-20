"""Unit-Tests fuer Shift+Entf -> Papierkorb in den Datei-Tabellen.

Feature: In Tabellen, deren Zeilen lokale Dateien sind (Genre, Cover, Export,
MP3Gain, Download-Ergebnisse), verschiebt Shift+Entf die selektierten Tracks
in den Papierkorb (Send2Trash). Mechanik:
- AutoRowTable.enable_shift_delete(cb): keyPressEvent faengt Shift+Entf ab und
  ruft cb mit den ROW-KEYS der Auswahl (sortierungsfest, NICHT Zeilenindizes).
- BasePage._delete_rows_to_trash(keys, key_to_path): mappt Keys -> Pfade,
  loescht in den Papierkorb, loggt je Datei, gibt die geloeschten Keys zurueck.
  Busy-Guard: waehrend ein Haupt-Worker laeuft wird nicht geloescht.
- DownloadPage (kein WATCHES_MUSIC_DIR): entfernt geloeschte Zeilen manuell;
  die anderen Pages laden ueber den Verzeichniswaechter automatisch neu.

Lauf: py -m unittest tests.test_shift_delete_trash -v
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

# Muss VOR dem ersten Qt-Import stehen, sonst braucht der Test einen Display.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication, QTableWidgetItem
    from PySide6.QtCore import Qt, QItemSelectionModel, QEvent
    from PySide6.QtGui import QKeyEvent
    _QT_OK = True
except Exception:
    _QT_OK = False

if _QT_OK:
    from musicautomate.gui.widgets.auto_row_table import AutoRowTable


def _app():
    return QApplication.instance() or QApplication([])


def _select_rows(table, rows):
    sel = table.selectionModel()
    sel.clearSelection()
    for row in rows:
        sel.select(
            table.model().index(row, 0),
            QItemSelectionModel.SelectionFlag.Select
            | QItemSelectionModel.SelectionFlag.Rows,
        )


def _key_event(table, key, modifiers):
    # Qt cached den Modifier-Status zugestellter Key-Events GLOBAL
    # (QApplication.keyboardModifiers()) — und zwar nur von KeyPRESS-Events;
    # Releases werden ignoriert (empirisch verifiziert). Ohne Reset saehe
    # jeder spaeter laufende Test (auch in anderen Modulen!) "Shift
    # gedrueckt" — z.B. wuerde SkipListDialog.selectRow zur leeren
    # Shift-Range-Selektion. Daher nach dem Press/Release-Paar einen
    # neutralen KeyPress mit NoModifier nachschieben.
    QApplication.sendEvent(
        table, QKeyEvent(QEvent.Type.KeyPress, key, modifiers)
    )
    QApplication.sendEvent(
        table, QKeyEvent(QEvent.Type.KeyRelease, key, modifiers)
    )
    if modifiers != Qt.KeyboardModifier.NoModifier:
        # Key_unknown: reset ohne Nebenwirkung (keine Tabellen-Navigation).
        # Modifier-Tasten (Key_Shift) taugen NICHT — Qt ignoriert deren
        # Press fuer den Cache.
        for evtype in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            QApplication.sendEvent(
                table,
                QKeyEvent(evtype, Qt.Key.Key_unknown, Qt.KeyboardModifier.NoModifier),
            )


def _shift_delete(table):
    _key_event(table, Qt.Key.Key_Delete, Qt.KeyboardModifier.ShiftModifier)


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class AutoRowTableShiftDeleteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def _make_table(self, texts):
        table = AutoRowTable()
        table.setColumnCount(1)
        table.setRowCount(len(texts))
        for row, txt in enumerate(texts):
            table.setItem(row, 0, QTableWidgetItem(txt))
            table.set_row_key(row, row)
        return table

    def test_shift_delete_fires_callback_with_selected_keys(self):
        table = self._make_table(["a", "b", "c"])
        got = []
        table.enable_shift_delete(got.append)
        _select_rows(table, [0, 2])
        _shift_delete(table)
        self.assertEqual(got, [[0, 2]])

    def test_plain_delete_does_not_fire(self):
        table = self._make_table(["a", "b"])
        got = []
        table.enable_shift_delete(got.append)
        _select_rows(table, [0])
        _key_event(table, Qt.Key.Key_Delete, Qt.KeyboardModifier.NoModifier)
        self.assertEqual(got, [])

    def test_no_selection_does_not_fire(self):
        table = self._make_table(["a"])
        got = []
        table.enable_shift_delete(got.append)
        _shift_delete(table)
        self.assertEqual(got, [])

    def test_without_enable_no_crash(self):
        table = self._make_table(["a"])
        _select_rows(table, [0])
        _shift_delete(table)  # darf einfach durchfallen (super().keyPressEvent)

    def test_keys_follow_rows_after_sort(self):
        # Nach Sortierung liefert der Callback DATEN-Indizes, keine
        # Ansicht-Zeilen: "c" (Datenindex 2) steht nach Sort-Desc oben.
        table = self._make_table(["a", "b", "c"])
        table.enable_click_sort(default_col=0)
        got = []
        table.enable_shift_delete(got.append)
        # default_col=0 ist schon aktiv -> der erste Klick toggelt auf DESC.
        table.horizontalHeader().sectionClicked.emit(0)  # desc -> c, b, a
        _select_rows(table, [0])
        _shift_delete(table)
        self.assertEqual(got, [[2]])


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class GenrePageShiftDeleteTests(unittest.TestCase):
    """GenrePage als Vertreter der _file_paths-Pages (Cover analog)."""

    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def setUp(self):
        from musicautomate.gui.pages.genre_page import GenrePage
        self.tmp = tempfile.TemporaryDirectory()
        self.files = []
        for name in ("A - One.mp3", "B - Two.mp3", "C - Three.mp3"):
            p = Path(self.tmp.name) / name
            p.write_bytes(b"x")
            self.files.append(p)
        self.page = GenrePage()
        self.page._populate_from_payload([(str(p), "", "", None) for p in self.files])

    def tearDown(self):
        self.page.deleteLater()
        self.app.processEvents()
        self.tmp.cleanup()

    def test_shift_delete_sends_selected_files_to_trash(self):
        with patch("musicautomate.gui.pages.base_page.send_to_trash") as mock_trash:
            _select_rows(self.page._table, [0, 1])
            _shift_delete(self.page._table)
        sent = {Path(c.args[0]) for c in mock_trash.call_args_list}
        self.assertEqual(sent, {self.files[0], self.files[1]})

    def test_busy_guard_blocks_delete(self):
        with patch("musicautomate.gui.pages.base_page.send_to_trash") as mock_trash, \
             patch.object(self.page, "_is_busy", return_value=True):
            _select_rows(self.page._table, [0])
            _shift_delete(self.page._table)
        mock_trash.assert_not_called()

    def test_missing_file_is_skipped(self):
        self.files[0].unlink()
        with patch("musicautomate.gui.pages.base_page.send_to_trash") as mock_trash:
            _select_rows(self.page._table, [0, 2])
            _shift_delete(self.page._table)
        sent = {Path(c.args[0]) for c in mock_trash.call_args_list}
        self.assertEqual(sent, {self.files[2]})

    def test_trash_error_continues_with_next_file(self):
        def boom(path, log=None):
            if Path(path) == self.files[0]:
                raise OSError("kaputt")
        with patch("musicautomate.gui.pages.base_page.send_to_trash", side_effect=boom) as mock_trash:
            _select_rows(self.page._table, [0, 1])
            _shift_delete(self.page._table)
        self.assertEqual(mock_trash.call_count, 2)


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class DownloadPageShiftDeleteTests(unittest.TestCase):
    """DownloadPage refresht nicht ueber den Watcher — geloeschte Zeilen
    muessen manuell aus der Ergebnis-Tabelle entfernt werden."""

    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def setUp(self):
        from musicautomate.gui.pages.download_page import DownloadPage
        self.tmp = tempfile.TemporaryDirectory()
        self.page = DownloadPage()
        for name in ("A - One.mp3", "B - Two.mp3"):
            self.page._append_result_row(name, "OK", "100")
            p = Path(self.tmp.name) / name
            p.write_bytes(b"x")
            # Config-basierten Pfad durch den Temp-Pfad ersetzen
            self.page._file_paths[-1] = p
        self.files = list(self.page._file_paths)

    def tearDown(self):
        self.page.deleteLater()
        self.app.processEvents()
        self.tmp.cleanup()

    def test_deleted_row_is_removed_from_table(self):
        with patch("musicautomate.gui.pages.base_page.send_to_trash"):
            _select_rows(self.page._table, [0])
            _shift_delete(self.page._table)
        self.assertEqual(self.page._table.rowCount(), 1)
        # Verbleibende Zeile ist die zweite Datei (Row-Key 1)
        self.assertEqual(self.page._table.row_key(0), 1)

    def test_failed_delete_keeps_row(self):
        with patch(
            "musicautomate.gui.pages.base_page.send_to_trash",
            side_effect=OSError("gesperrt"),
        ):
            _select_rows(self.page._table, [0])
            _shift_delete(self.page._table)
        self.assertEqual(self.page._table.rowCount(), 2)


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class OtherPagesWiringTests(unittest.TestCase):
    """Cover/Export/MP3Gain: Shift+Entf ist verdrahtet und mappt Keys korrekt."""

    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def test_cover_page_wired(self):
        from musicautomate.gui.pages.cover_page import CoverPage
        page = CoverPage()
        try:
            self.assertIsNotNone(page._table._shift_delete_cb)
        finally:
            page.deleteLater()
            self.app.processEvents()

    def test_export_page_maps_src(self):
        from musicautomate.gui.pages.export_page import ExportPage
        page = ExportPage()
        try:
            self.assertIsNotNone(page._table._shift_delete_cb)
            with tempfile.TemporaryDirectory() as tmp:
                src = Path(tmp) / "A - One.mp3"
                src.write_bytes(b"x")
                page._planned_actions = [{"src": str(src)}]
                with patch("musicautomate.gui.pages.base_page.send_to_trash") as mock_trash:
                    page._on_delete_rows([0])
                self.assertEqual(mock_trash.call_count, 1)
                self.assertEqual(mock_trash.call_args.args[0], src)
        finally:
            page.deleteLater()
            self.app.processEvents()

    def test_mp3gain_page_maps_filepath(self):
        from musicautomate.gui.pages.mp3gain_page import MP3GainPage
        page = MP3GainPage()
        try:
            self.assertIsNotNone(page._table._shift_delete_cb)
            with tempfile.TemporaryDirectory() as tmp:
                f = Path(tmp) / "A - One.mp3"
                f.write_bytes(b"x")
                page._scanned_files = [{"filepath": str(f)}]
                with patch("musicautomate.gui.pages.base_page.send_to_trash") as mock_trash:
                    page._on_delete_rows([0])
                self.assertEqual(mock_trash.call_count, 1)
                self.assertEqual(mock_trash.call_args.args[0], f)
        finally:
            page.deleteLater()
            self.app.processEvents()


class TrashResolveCacheTests(unittest.TestCase):
    """trash.py cached das aufgeloeste send2trash-Modul. Grund: der
    Autoinstall laeuft auf dem GUI-Thread — ohne Cache/Fail-Fast wuerde ein
    fehlschlagender pip-Install PRO selektierter Datei erneut ~8-20 s
    blockieren (40 Dateien -> Minuten Freeze). Kein Qt noetig."""

    def setUp(self):
        import musicautomate.core.trash as trash
        self.trash = trash
        trash._send2trash = None
        trash._resolve_failed = False

    def tearDown(self):
        self.trash._send2trash = None
        self.trash._resolve_failed = False

    def test_resolve_happens_once(self):
        fake = Mock()
        with patch("musicautomate.bootstrap.run_with_autoinstall", return_value=fake) as rwa:
            self.trash.send_to_trash("a")
            self.trash.send_to_trash("b")
        self.assertEqual(rwa.call_count, 1)
        fake.send2trash.assert_any_call("a")
        fake.send2trash.assert_any_call("b")

    def test_failed_resolve_fails_fast_for_rest_of_batch(self):
        with patch(
            "musicautomate.bootstrap.run_with_autoinstall",
            side_effect=ImportError("kein pip"),
        ) as rwa:
            with self.assertRaises(ImportError):
                self.trash.send_to_trash("a")
            # Zweiter Aufruf: KEIN erneuter Install-Versuch (fail fast).
            with self.assertRaises(RuntimeError):
                self.trash.send_to_trash("b")
        self.assertEqual(rwa.call_count, 1)


if __name__ == "__main__":
    unittest.main()
