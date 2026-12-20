"""Regression-Test: ein waehrend des Editierens geparkter Watcher-Rescan
(GenrePage._pending_payload) muss auch dann angewendet werden, wenn der
blockierende Editor der DATEINAMEN-Spalte (Spalte 0, Default-Delegate) war.

Bug (historisch): der Unpark-Trigger (heute _on_editor_closed) hing nur am
closeEditor des Genre-Spalten-Delegates. Schloss der User den Spalte-0-Editor per
Escape (kein Rename, kein Watcher-Event), blieb der Payload fuer unbegrenzte
Zeit geparkt — die Seite zeigte eine veraltete Dateiliste.

Lauf: py -m pytest tests/test_genre_editor_unpark.py
"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    _QT_OK = True
except Exception:  # pragma: no cover
    _QT_OK = False


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class GenreEditorUnparkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_closing_filename_editor_unparks_pending_rescan(self):
        from musicautomate.gui.pages.genre_page import GenrePage
        page = GenrePage()
        page._populate_from_payload([("C:/music/a.mp3", "GenreA", "ArtistA", None)])
        page.show()
        self.app.processEvents()

        # Editor der Dateinamen-Spalte oeffnen (Default-Delegate, NICHT der
        # Genre-Delegate) ...
        page._table.setCurrentCell(0, 0)
        page._table.editItem(page._table.item(0, 0))
        self.app.processEvents()

        # ... waehrenddessen kommt ein Rescan an -> wird geparkt.
        payload = [
            ("C:/music/a.mp3", "GenreA", "ArtistA", None),
            ("C:/music/b.mp3", "GenreB", "ArtistB", None),
        ]
        page._populate_from_payload(payload)
        self.assertIs(page._pending_payload, payload)

        # Editor per Escape schliessen (kein Rename, kein Watcher-Event).
        editor = page._table.focusWidget()
        self.assertIsNotNone(editor)
        QTest.keyClick(editor, Qt.Key.Key_Escape)
        self.app.processEvents()

        # Der Unpark-Timer muss jetzt laufen; sein Ablauf wendet den Payload an.
        self.assertTrue(page._pending_apply_timer.isActive())
        page._apply_pending_payload()
        self.assertEqual(page._table.rowCount(), 2)

        page.deleteLater()
        self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
