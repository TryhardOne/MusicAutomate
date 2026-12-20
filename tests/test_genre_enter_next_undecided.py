"""GUI-Test (offscreen): Enter in der Genre-Spalte springt zum naechsten Track,
dessen Genre noch eine Entscheidung braucht (12.12.2026).

Anlass (12.12.2026): Nach dem Auswaehlen bzw. Bestaetigen eines Genres im
Modul Genre soll der Editor automatisch in die Zelle des naechsten Tracks
springen, dessen Genre weder schon auf "Manual" steht noch automatisch bezogen
wurde - also nur zu "vorbelegten" Tracks oder Tracks ohne Genre.

Vorher oeffnete Enter immer den Editor der direkt folgenden Zeile - auch wenn
deren Genre laengst von Hand gesetzt oder vom Lauf bezogen war. Jetzt
ueberspringt der Sprung diese Zeilen: Ziel ist die naechste Zeile darunter
mit Quelle 'vorbelegt' oder ohne Genre. Gibt es keine, oeffnet sich nichts.
Die Artist-Spalte springt weiter in die direkt folgende Zeile.

Lauf: QT_QPA_PLATFORM=offscreen py -m unittest tests.test_genre_enter_next_undecided -v
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest

try:
    from PySide6.QtWidgets import QApplication, QLineEdit, QAbstractItemView
    from PySide6.QtCore import Qt, QEvent
    from PySide6.QtGui import QKeyEvent
    _QT_OK = True
except Exception:
    _QT_OK = False


class _FakePool:
    """Faengt QThreadPool.start(task) ab, statt wirklich zu schreiben."""

    def __init__(self):
        self.tasks = []

    def start(self, task):
        self.tasks.append(task)


# Zeilen der Tabelle: (Datei, Genre, Artist, bestaetigte Quelle). Die Ansicht
# sortiert nach Dateiname - die Namen stehen hier schon in dieser Reihenfolge.
OPEN = ("House", None)            # Quelle 'vorbelegt'
NONE = ("?", None)                # kein Genre, Quelle '—'
MANUAL = ("Techno", "manual")
LASTFM = ("Trance", "lastfm")
SPOTIFY = ("Hardstyle", "spotify_artist")


def _rows(*kinds):
    return [(f"{i:02d}.mp3", genre, f"Artist {i}", source) for i, (genre, source) in enumerate(kinds)]


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class _Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def make(self, *kinds):
        from musicautomate.gui.pages.genre_page import GenrePage
        page = GenrePage()
        page._populate_from_payload(_rows(*kinds))
        page._threadpool = _FakePool()
        self.assertEqual([page._table.item(r, 0).text() for r in range(page._table.rowCount())],
                         [f"{i:02d}.mp3" for i in range(len(kinds))], "Ansicht in Namens-Reihenfolge")
        return page

    def open_editor(self, page, row, col=2):
        page._table.setCurrentCell(row, col)
        page._table.editItem(page._table.item(row, col))
        self.app.processEvents()
        editor = page._table.findChild(QLineEdit)
        self.assertIsNotNone(editor, "Editor wurde nicht geoeffnet")
        return editor

    def press_enter(self, widget):
        QApplication.sendEvent(widget, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier))
        for _ in range(4):
            self.app.processEvents()

    def editing(self, page):
        return page._table.state() == QAbstractItemView.State.EditingState

    def enter_in(self, page, row, col=2):
        self.press_enter(self.open_editor(page, row, col))

    def assert_editor_at(self, page, row, col=2):
        self.assertTrue(self.editing(page), "kein Editor offen")
        self.assertEqual((page._table.currentRow(), page._table.currentColumn()), (row, col))


class TestSprungZumNaechstenOffenenGenre(_Base):
    def test_die_quelle_spalte_zeigt_was_der_test_annimmt(self):
        page = self.make(OPEN, NONE, MANUAL, LASTFM, SPOTIFY)
        self.assertEqual([page._table.item(r, 3).text() for r in range(5)],
                         ["vorbelegt", "—", "manual", "Last.fm", "Spotify"])

    def test_ueberspringt_manual_und_bezogene_genres(self):
        page = self.make(OPEN, MANUAL, LASTFM, SPOTIFY, OPEN, OPEN)
        self.enter_in(page, 0)
        self.assert_editor_at(page, 4)

    def test_track_ohne_genre_ist_ein_ziel(self):
        page = self.make(OPEN, MANUAL, NONE, OPEN)
        self.enter_in(page, 0)
        self.assert_editor_at(page, 2)

    def test_direkt_folgende_offene_zeile_wie_bisher(self):
        page = self.make(OPEN, OPEN, MANUAL)
        self.enter_in(page, 0)
        self.assert_editor_at(page, 1)

    def test_platzhalter_der_erkennung_ist_ein_ziel(self):
        """'UNUSUAL' mit Marker steht in der Quelle-Spalte als 'vorbelegt'."""
        page = self.make(OPEN, MANUAL, ("UNUSUAL", "lastfm"), OPEN)
        self.assertEqual(page._table.item(2, 3).text(), "vorbelegt")
        self.enter_in(page, 0)
        self.assert_editor_at(page, 2)

    def test_nichts_offenes_mehr_darunter_kein_editor(self):
        page = self.make(OPEN, OPEN, MANUAL, LASTFM, SPOTIFY)
        self.enter_in(page, 1)
        self.assertFalse(self.editing(page), "darunter braucht kein Track eine Entscheidung")

    def test_offene_zeilen_darueber_zaehlen_nicht(self):
        """Der Sprung geht nur nach unten, nicht zurueck an den Anfang."""
        page = self.make(OPEN, NONE, OPEN, MANUAL)
        self.enter_in(page, 2)
        self.assertFalse(self.editing(page))

    def test_auch_von_einer_schon_entschiedenen_zeile_aus(self):
        page = self.make(MANUAL, LASTFM, OPEN)
        self.enter_in(page, 0)
        self.assert_editor_at(page, 2)

    def test_auch_nach_geaendertem_wert(self):
        page = self.make(OPEN, SPOTIFY, NONE)
        saved = []
        page._save_genre = lambda row, fp, genre: saved.append((row, genre))
        editor = self.open_editor(page, 0)
        editor.setText("Hardcore")
        self.press_enter(editor)
        self.assertEqual(saved, [(0, "Hardcore")])
        self.assert_editor_at(page, 2)

    def test_kette_durch_die_liste(self):
        """Enter, Enter, Enter: nur die offenen Zeilen kommen dran."""
        page = self.make(OPEN, MANUAL, OPEN, LASTFM, NONE, SPOTIFY)
        self.enter_in(page, 0)
        visited = []
        while self.editing(page) and len(visited) < 10:
            visited.append(page._table.currentRow())
            self.press_enter(page._table.findChild(QLineEdit))
        self.assertEqual(visited, [2, 4])

    def test_gerade_bestaetigte_zeile_bleibt_nicht_ziel_der_folgezeile(self):
        """Zeile 0 bestaetigt (Write laeuft noch, Quelle zeigt noch 'vorbelegt'):
        der Sprung sucht nur darunter."""
        page = self.make(OPEN, MANUAL)
        self.enter_in(page, 0)
        self.assertFalse(self.editing(page))
        self.assertEqual(len(page._threadpool.tasks), 1, "die Bestaetigung selbst laeuft wie bisher")


class TestKlickAufVorschlag(_Base):
    def test_klick_auf_einen_vorschlag_springt_ebenso(self):
        """Auswaehlen gilt wie Bestaetigen: der Klick auf einen Vorschlag schickt
        ein Enter an den Editor - derselbe Sprung."""
        from PySide6.QtTest import QTest
        page = self.make(("Hardstyle", None), ("Hardstyle", "manual"), ("Hard Dance", "lastfm"), ("Hardstyle", None))
        # Sichtbar + aktiv: der Editor braucht echten Fokus, sonst schliesst
        # QCompleter das Popup wieder (wie test_genre_autocomplete).
        page.show()
        page.activateWindow()
        self.app.processEvents()
        self.addCleanup(lambda: (page.hide(), page.deleteLater(), self.app.processEvents()))
        table = page._table
        table.setCurrentCell(0, 2)
        table.editItem(table.item(0, 2))
        self.app.processEvents()
        editor, = [e for e in table.findChildren(QLineEdit) if e.isVisible()]
        popup = editor.completer().popup()
        for ch in "hard":
            QTest.keyClicks(popup if popup.isVisible() else editor, ch)
        self.app.processEvents()
        model = popup.model()
        self.assertEqual([model.index(r, 0).data() for r in range(2)], ["Hardstyle", "Hard Dance"])
        QTest.mouseClick(popup.viewport(), Qt.MouseButton.LeftButton, pos=popup.visualRect(model.index(1, 0)).center())
        for _ in range(4):
            self.app.processEvents()
        self.assertEqual(table.item(0, 2).text(), "Hard Dance")
        self.assert_editor_at(page, 3)


class TestUnveraendert(_Base):
    def test_artist_spalte_springt_in_die_direkt_folgende_zeile(self):
        page = self.make(OPEN, MANUAL, OPEN)
        page._save_artist = lambda *a, **k: None
        self.enter_in(page, 0, col=1)
        self.assert_editor_at(page, 1, col=1)

    def test_mehrfachauswahl_springt_nicht(self):
        page = self.make(OPEN, OPEN, OPEN)
        page._table.selectRow(0)
        page._table.selectionModel().select(
            page._table.model().index(1, 0),
            page._table.selectionModel().SelectionFlag.Select | page._table.selectionModel().SelectionFlag.Rows)
        self.assertEqual(len(page._multi_edit_keys(0)), 1)
        page._on_tag_enter(0, 2)
        for _ in range(4):
            self.app.processEvents()
        self.assertFalse(self.editing(page))

    def test_sprung_nach_sortierung_folgt_der_ansicht(self):
        """Nach Genre absteigend sortiert: Ziel ist die naechste offene Zeile
        der ANSICHT, nicht die naechste Datei im Speicher."""
        page = self.make(("Alpha", None), ("Zulu", None), ("Mike", "manual"), ("Bravo", None))
        page._table.sortItems(2, Qt.SortOrder.DescendingOrder)
        order = [page._table.item(r, 2).text() for r in range(4)]
        self.assertEqual(order, ["Zulu", "Mike", "Bravo", "Alpha"])
        self.enter_in(page, 0)
        self.assert_editor_at(page, 2)
        self.assertEqual(page._table.item(2, 2).text(), "Bravo")


if __name__ == "__main__":
    unittest.main()
