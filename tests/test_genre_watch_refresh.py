"""GUI-Test (offscreen): ein Verzeichniswaechter-Rescan darf den offenen
Genre-Editor NICHT zerstoeren.

Hintergrund: Beim Anpassen eines Genres schreibt die Page den ID3-Tag async auf
music_dir (evtl. Cloud-Laufwerk). Dieser Datei-Write feuert den QFileSystemWatcher des
MainWindows -> mark_dirty() -> refresh() -> _start_discovery() ->
_on_discovery_done() -> _populate_from_payload(). Baute das die Tabelle
komplett neu auf (setRowCount(0)+rebuild), WAEHREND der Enter-Sprung bereits den
Genre-Editor der naechsten Zeile geoeffnet hat, wurde der Editor zerstoert und
der Cursor 'sprang aus der Spalte raus'. Zusaetzlich sprang die Quelle-Spalte
von 'manual' zurueck auf 'vorhanden'.

Lauf: QT_QPA_PLATFORM=offscreen py -m pytest tests/test_genre_watch_refresh.py
"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest

try:
    from PySide6.QtWidgets import QApplication, QLineEdit, QAbstractItemView
    from PySide6.QtCore import Qt
    _QT_OK = True
except Exception:
    _QT_OK = False


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class GenreWatchRefreshTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _make_page(self, rows):
        from musicautomate.gui.pages.genre_page import GenrePage
        page = GenrePage()
        page._populate_from_payload(rows)
        return page

    def _open_editor(self, page, row):
        # Genre-Spalte = 2 (0 Datei | 1 Artist | 2 Genre | 3 Quelle).
        page._table.setCurrentCell(row, 2)
        page._table.editItem(page._table.item(row, 2))
        self.app.processEvents()
        return page._table.findChild(QLineEdit)

    def _editing(self, page) -> bool:
        return page._table.state() == QAbstractItemView.State.EditingState

    # ---- Kern-Regression: Rescan waehrend des Editierens ----

    def test_rescan_while_editing_keeps_editor_open(self):
        rows = [("a.mp3", "House", "A", None), ("b.mp3", "Techno", "B", None), ("c.mp3", "Trance", "C", None)]
        page = self._make_page(rows)
        editor = self._open_editor(page, 1)
        self.assertIsNotNone(editor, "Editor wurde nicht geoeffnet")
        self.assertTrue(self._editing(page))

        # Watcher-Rescan mit denselben Dateien landet mitten im Editieren.
        page._populate_from_payload(list(rows))
        self.app.processEvents()

        self.assertTrue(self._editing(page),
                        "Rescan hat den offenen Genre-Editor zerstoert (Fokus verloren)")
        self.assertEqual(page._table.currentRow(), 1,
                         "Rescan hat die aktuelle Zelle zurueckgesetzt")

    def test_rescan_while_editing_preserves_manual_source(self):
        # Die Quelle kommt jetzt mit dem Rescan (Marker in der Datei): eine
        # bestaetigte Zeile bleibt 'manual', solange der Rescan sie so liest.
        rows = [("a.mp3", "House", "A", None), ("b.mp3", "Techno", "B", "manual")]
        page = self._make_page(rows)
        item_before = page._table.item(1, 2)

        self._open_editor(page, 1)
        page._populate_from_payload(list(rows))
        self.app.processEvents()

        self.assertEqual(page._table.item(1, 3).text(), "manual",
                         "Rescan hat die Quelle von 'manual' zurueckgesetzt")
        self.assertIs(page._table.item(1, 2), item_before,
                      "identischer Rescan haette die Tabelle nicht neu bauen duerfen")

    # ---- Idle: identischer Payload = kein Rebuild ----

    def test_identical_payload_when_idle_does_not_rebuild(self):
        rows = [("a.mp3", "House", "A", None), ("b.mp3", "Techno", "B", "manual")]
        page = self._make_page(rows)
        item_before = page._table.item(1, 2)  # gleiche QTableWidgetItem-Instanz?

        page._populate_from_payload(list(rows))  # nicht editierend, identisch

        self.assertIs(page._table.item(1, 2), item_before,
                      "identischer Payload haette die Tabelle nicht neu bauen duerfen")
        self.assertEqual(page._table.item(1, 3).text(), "manual",
                         "identischer Payload hat die Quelle zurueckgesetzt")

    def test_rescan_without_marker_rebuilds_manual_row_to_unverified(self):
        # Marker weg (z.B. Fremd-Tool hat das Genre ueberschrieben): der
        # Rescan liest 'vorbelegt' -> Quelle weicht ab -> Rebuild.
        page = self._make_page([("a.mp3", "House", "A", "manual")])
        before = page._table.item(0, 2)
        page._populate_from_payload([("a.mp3", "House", "A", None)])
        self.assertIsNot(page._table.item(0, 2), before)
        self.assertEqual(page._table.item(0, 3).text(), "vorbelegt")

    # ---- Idle: echte Aenderung = weiterhin Rebuild ----

    def test_changed_payload_when_idle_rebuilds(self):
        rows = [("a.mp3", "House", "A", None), ("b.mp3", "Techno", "B", None)]
        page = self._make_page(rows)
        changed = rows + [("c.mp3", "Trance", "C", None)]
        page._populate_from_payload(changed)
        self.assertEqual(page._table.rowCount(), 3,
                         "echte Verzeichnis-Aenderung muss die Tabelle aktualisieren")
        self.assertEqual(len(page._file_paths), 3)

    # ---- Aufgeschobener Rescan wird nach Editier-Ende angewendet ----

    def test_pending_rescan_applied_after_editing_ends(self):
        rows = [("a.mp3", "House", "A", None), ("b.mp3", "Techno", "B", None)]
        page = self._make_page(rows)
        self._open_editor(page, 0)
        # Echte Aenderung waehrend des Editierens -> aufgeschoben, NICHT sofort.
        changed = rows + [("c.mp3", "Trance", "C", None)]
        page._populate_from_payload(changed)
        self.assertEqual(page._table.rowCount(), 2,
                         "Rescan haette waehrend des Editierens aufgeschoben werden muessen")

        # Editieren beendet -> aufgeschobener Payload wird angewendet.
        page._table.closePersistentEditor(page._table.item(0, 2))
        page._table.setCurrentCell(-1, -1)
        self.app.processEvents()
        page._apply_pending_payload()
        self.assertEqual(page._table.rowCount(), 3,
                         "aufgeschobener Rescan wurde nach Editier-Ende nicht angewendet")


if __name__ == "__main__":
    unittest.main()
