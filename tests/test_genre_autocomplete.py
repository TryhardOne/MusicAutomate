"""GUI-Test (offscreen): Autocomplete beim Bearbeiten des Genres.

Beim Tippen im Genre-Editor klappt eine Vorschlagsliste auf (Genres der
Bibliothek + die Ziel-Genres der Erkennung). Pfeil hoch/runter waehlt einen
Vorschlag, Enter oder Tab uebernimmt ihn DIREKT — die Taste behaelt dabei ihre
Bedeutung aus dem Editor (Enter = speichern + naechste Zeile, Tab = speichern +
Zeile behalten). Ohne gewaehlten Vorschlag gilt der getippte Text.

Tastatur-Routing wie in der echten App: solange das Popup offen ist, gehen die
Tasten ans POPUP (Qt leitet sie an das aktive Popup-Fenster), sonst an den
Editor.

Lauf: python -m pytest tests/test_genre_autocomplete.py -q
"""

import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication, QLineEdit, QAbstractItemView
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    _QT_OK = True
except Exception:
    _QT_OK = False


class RankGenreSuggestionsTests(unittest.TestCase):
    """Reine Ranking-Funktion — kein Qt noetig."""

    COUNTS = {
        "Tech House": 5,
        "House": 3,
        "Hardstyle": 9,
        "Deep House": 1,
        "Techno Peak": 2,
    }

    def _rank(self, text, counts=None):
        from musicautomate.gui.widgets.genre_completer import rank_genre_suggestions
        return rank_genre_suggestions(text, self.COUNTS if counts is None else counts)

    def test_prefix_before_word_start_before_infix(self):
        # "h": Genre beginnt damit (Hardstyle 9, House 3), dann ein WORT
        # beginnt damit (Tech House 5, Deep House 1), dann nur enthalten
        # (TecHno Peak).
        self.assertEqual(
            self._rank("h"),
            ["Hardstyle", "House", "Tech House", "Deep House", "Techno Peak"],
        )

    def test_more_frequent_genre_first_within_group(self):
        self.assertEqual(self._rank("ho"), ["House", "Tech House", "Deep House"])

    def test_equal_frequency_falls_back_to_alphabet(self):
        self.assertEqual(
            self._rank("t", {"Trance": 2, "Techno": 2, "Tech House": 2}),
            ["Tech House", "Techno", "Trance"],
        )

    def test_match_ignores_case(self):
        self.assertEqual(self._rank("HARDS"), ["Hardstyle"])

    def test_multi_word_input_matches(self):
        self.assertEqual(self._rank("tech h"), ["Tech House"])

    def test_surrounding_whitespace_is_ignored(self):
        self.assertEqual(self._rank("  hards "), ["Hardstyle"])

    def test_empty_input_suggests_nothing(self):
        self.assertEqual(self._rank(""), [])
        self.assertEqual(self._rank("   "), [])

    def test_no_match_suggests_nothing(self):
        self.assertEqual(self._rank("xyz"), [])


class _FakePool:
    """Faengt QThreadPool.start(task) ab, statt wirklich Tags zu schreiben."""

    def __init__(self):
        self.tasks = []

    def start(self, task):
        self.tasks.append(task)


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class GenreAutocompleteTests(unittest.TestCase):
    ROWS = [
        ("a.mp3", "House", "A", None),
        ("b.mp3", "Hardstyle", "B", None),
        ("c.mp3", "Hardstyle", "C", None),
        ("d.mp3", "Hard Dance", "D", None),
    ]

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from musicautomate.gui.pages.genre_page import GenrePage
        self.page = GenrePage()
        self.page._populate_from_payload(list(self.ROWS))
        self.page._threadpool = _FakePool()
        patcher = patch.object(self.page, "_open_file")  # nie echt oeffnen
        self.opened = patcher.start()
        self.addCleanup(patcher.stop)
        # Sichtbar + aktiv: der Editor braucht echten Fokus, sonst schliesst
        # QCompleter das Popup bei der ersten weitergereichten Taste wieder.
        self.page.show()
        self.page.activateWindow()
        self.app.processEvents()

    def tearDown(self):
        self.page.hide()
        self.page.deleteLater()
        self.app.processEvents()

    # -- Helfer ---------------------------------------------------------

    def _open_editor(self, row, col=2):
        table = self.page._table
        table.setCurrentCell(row, col)
        table.editItem(table.item(row, col))
        self.app.processEvents()
        editors = [e for e in table.findChildren(QLineEdit) if e.isVisible()]
        self.assertEqual(len(editors), 1, "Editor wurde nicht geoeffnet")
        return editors[0]

    def _popup(self, editor):
        completer = editor.completer()
        self.assertIsNotNone(completer, "Genre-Editor hat keinen Completer")
        return completer.popup()

    def _key(self, editor, key, modifier=None):
        """Taste dorthin, wo Qt sie hinschickt: ans offene Popup, sonst an den
        Editor."""
        popup = self._popup(editor)
        target = popup if popup.isVisible() else editor
        if modifier is None:
            QTest.keyClick(target, key)
            return
        QTest.keyClick(target, key, modifier)
        # Qt cached den Modifier-Status zugestellter KeyPress-Events global
        # (siehe test_shift_delete_trash._key_event) — neutral zuruecksetzen.
        QTest.keyClick(self.page, Qt.Key.Key_unknown)

    def _type(self, editor, text):
        for ch in text:
            popup = self._popup(editor)
            QTest.keyClicks(popup if popup.isVisible() else editor, ch)
        self.app.processEvents()

    def _suggestions(self, editor):
        popup = self._popup(editor)
        if not popup.isVisible():
            return []
        model = popup.model()
        return [model.index(r, 0).data() for r in range(model.rowCount())]

    def _settle(self):
        self.app.processEvents()
        self.app.processEvents()

    def _editing(self) -> bool:
        return self.page._table.state() == QAbstractItemView.State.EditingState

    def _genre_writes(self):
        return [(t._row, t._value) for t in self.page._threadpool.tasks if t._kind == "genre"]

    # -- Vorschlaege ----------------------------------------------------

    def test_typing_suggests_library_genres_most_used_first(self):
        editor = self._open_editor(0)
        self._type(editor, "hard")
        # Bibliothek: Hardstyle 2x, Hard Dance 1x. Danach die Ziel-Genres der
        # Erkennung, die "hard" enthalten (nie vergeben -> hinten); Hardtekk und Hard House
        # kamen mit den Regeln der Genre-Abstimmung dazu (Dezember 2026).
        self.assertEqual(
            self._suggestions(editor),
            ["Hardstyle", "Hard Dance", "Hard House", "Hard Techno", "Hardcore", "Hardtekk", "Happy Hardcore"],
        )

    def test_suggestions_follow_further_typing(self):
        editor = self._open_editor(0)
        self._type(editor, "hard")
        self._type(editor, "s")
        self.assertEqual(self._suggestions(editor), ["Hardstyle"])

    def test_no_popup_before_typing(self):
        editor = self._open_editor(0)
        self.assertFalse(self._popup(editor).isVisible())

    def test_detector_genres_are_suggested_in_untagged_library(self):
        self.page._populate_from_payload([("a.mp3", "", "A", None), ("b.mp3", "", "B", None)])
        editor = self._open_editor(0)
        self._type(editor, "tra")
        # Psy-Trance ist seit den Regeln der Genre-Abstimmung (15.12.2026) ein Ziel-Genre.
        self.assertEqual(self._suggestions(editor), ["Trance", "Psy-Trance"])

    def test_placeholder_and_marker_genres_are_not_suggested(self):
        self.page._populate_from_payload([
            ("a.mp3", "", "A", None),           # Zelle zeigt "?"
            ("b.mp3", "UNUSUAL", "B", None),
            ("c.mp3", "CONFLICT", "C", None),
            ("d.mp3", "Unknown", "D", None),
        ])
        editor = self._open_editor(0)
        self._type(editor, "u")
        self.assertNotIn("UNUSUAL", self._suggestions(editor))
        self.assertNotIn("Unknown", self._suggestions(editor))
        self._key(editor, Qt.Key.Key_Backspace)
        self._type(editor, "c")
        self.assertNotIn("CONFLICT", self._suggestions(editor))
        self._key(editor, Qt.Key.Key_Backspace)
        self._type(editor, "?")
        self.assertEqual(self._suggestions(editor), [])

    def test_popup_is_wide_enough_for_the_longest_suggestion(self):
        # Die Genre-Spalte ist schmal (ResizeToContents) und der Editor
        # waechst nur mit dem getippten Text — ein Popup in Editor-Breite
        # schnitt laengere Genres ab ("Happy ...").
        editor = self._open_editor(0)
        self._type(editor, "h")
        popup = self._popup(editor)
        self.assertIn("Happy Hardcore", self._suggestions(editor))
        needed = popup.fontMetrics().horizontalAdvance("Happy Hardcore")
        self.assertGreaterEqual(popup.viewport().width(), needed)

    def test_case_variants_of_a_genre_are_one_suggestion(self):
        # "hardstyle" aus fremden Tags und "Hardstyle": gespeichert wird
        # ohnehin kapitalisiert — also EIN Vorschlag mit gemeinsamer Zaehlung.
        self.page._populate_from_payload([
            ("a.mp3", "hardstyle", "A", None), ("b.mp3", "hardstyle", "B", None),
            ("c.mp3", "Hardstyle", "C", None), ("d.mp3", "Hard Dance", "D", None),
            ("e.mp3", "Hard Dance", "E", None),
        ])
        editor = self._open_editor(3)
        self._type(editor, "hard")
        self.assertEqual(self._suggestions(editor)[:2], ["Hardstyle", "Hard Dance"])
        self.assertNotIn("hardstyle", self._suggestions(editor))

    def test_spelling_variants_collapse_to_the_most_used_one(self):
        self.page._populate_from_payload([
            ("a.mp3", "HARDSTYLE", "A", None), ("b.mp3", "Hardstyle", "B", None),
            ("c.mp3", "Hardstyle", "C", None), ("d.mp3", "hard techno", "D", None),
        ])
        editor = self._open_editor(0)
        self._type(editor, "hard")
        suggestions = self._suggestions(editor)
        self.assertEqual(suggestions[0], "Hardstyle")
        self.assertNotIn("HARDSTYLE", suggestions)
        # Schreibweise der Erkennung gewinnt ("hard techno" -> "Hard Techno").
        self.assertEqual(suggestions.count("Hard Techno"), 1)

    def test_genres_the_export_rejects_are_not_suggested(self):
        # Roher Store-Tag (als Ordnername unbrauchbar) und Marker in fremder
        # Schreibweise: wer sie uebernimmt, scheitert am Export-Kriterium.
        self.page._populate_from_payload([
            ("a.mp3", "Hard Dance / Hardcore / Neo Rave", "A", None),
            ("b.mp3", "unknown", "B", None), ("c.mp3", "conflict", "C", None),
            ("d.mp3", "House", "D", None),
        ])
        editor = self._open_editor(3)
        self._type(editor, "hard")
        self.assertNotIn("Hard Dance / Hardcore / Neo Rave", self._suggestions(editor))
        for typed, marker in (("unk", "Unknown"), ("conf", "Conflict")):
            for _ in range(len(editor.text())):
                self._key(editor, Qt.Key.Key_Backspace)
            self._type(editor, typed)
            self.assertNotIn(marker, self._suggestions(editor))

    def test_artist_editor_has_no_genre_suggestions(self):
        editor = self._open_editor(0, col=1)
        self.assertIsNone(editor.completer())

    # -- Uebernehmen ----------------------------------------------------

    def test_arrow_down_then_enter_takes_suggestion_and_advances(self):
        editor = self._open_editor(0)
        self._type(editor, "hard")
        self._key(editor, Qt.Key.Key_Down)   # Hardstyle
        self._key(editor, Qt.Key.Key_Down)   # Hard Dance
        self._key(editor, Qt.Key.Key_Return)
        self._settle()
        self.assertEqual(self.page._table.item(0, 2).text(), "Hard Dance")
        self.assertEqual(self._genre_writes(), [(0, "Hard Dance")])
        # Enter behaelt seine Bedeutung: weiter in den Editor der naechsten Zeile.
        self.assertEqual(self.page._table.currentRow(), 1)
        self.assertTrue(self._editing())
        self.opened.assert_not_called()

    def test_arrow_up_selects_from_the_bottom(self):
        editor = self._open_editor(0)
        self._type(editor, "hard")
        self._key(editor, Qt.Key.Key_Up)     # letzter Vorschlag
        self._key(editor, Qt.Key.Key_Return)
        self._settle()
        self.assertEqual(self.page._table.item(0, 2).text(), "Happy Hardcore")

    def test_arrow_down_then_tab_takes_suggestion_and_keeps_row(self):
        editor = self._open_editor(0)
        self._type(editor, "hard")
        self._key(editor, Qt.Key.Key_Down)   # Hardstyle
        self._key(editor, Qt.Key.Key_Tab)
        self._settle()
        self.assertEqual(self.page._table.item(0, 2).text(), "Hardstyle")
        self.assertEqual(self._genre_writes(), [(0, "Hardstyle")])
        # Tab behaelt seine Bedeutung: speichern, Zeile bleibt markiert, kein
        # neuer Editor.
        self.assertEqual(self.page._table.currentRow(), 0)
        self.assertFalse(self._editing())
        self.assertFalse(self._popup_visible_anywhere())

    def test_enter_without_selection_keeps_typed_text(self):
        editor = self._open_editor(0)
        self._type(editor, "Hards")          # Popup offen, nichts gewaehlt
        self.assertEqual(self._suggestions(editor), ["Hardstyle"])
        self._key(editor, Qt.Key.Key_Return)
        self._settle()
        self.assertEqual(self.page._table.item(0, 2).text(), "Hards")
        self.assertEqual(self._genre_writes(), [(0, "Hards")])
        self.assertEqual(self.page._table.currentRow(), 1)
        self.assertTrue(self._editing())

    def test_tab_without_selection_takes_first_suggestion(self):
        # Tab = vervollstaendigen (11.10.2026): ohne markierten Vorschlag
        # nimmt Tab den OBERSTEN, behaelt aber seine Tab-Bedeutung (speichern,
        # Zeile bleibt, kein neuer Editor).
        editor = self._open_editor(0)
        self._type(editor, "Hards")
        self.assertEqual(self._suggestions(editor), ["Hardstyle"])
        self._key(editor, Qt.Key.Key_Tab)
        self._settle()
        self.assertEqual(self.page._table.item(0, 2).text(), "Hardstyle")
        self.assertEqual(self._genre_writes(), [(0, "Hardstyle")])
        self.assertEqual(self.page._table.currentRow(), 0)
        self.assertFalse(self._editing())
        self.assertFalse(self._popup_visible_anywhere())

    def test_tab_takes_the_top_ranked_of_several_suggestions(self):
        editor = self._open_editor(0)
        self._type(editor, "hard")   # Hardstyle (2x) vor Hard Dance (1x) ...
        self.assertEqual(self._suggestions(editor)[0], "Hardstyle")
        self._key(editor, Qt.Key.Key_Tab)
        self._settle()
        self.assertEqual(self.page._table.item(0, 2).text(), "Hardstyle")

    def test_tab_without_any_suggestion_keeps_typed_text(self):
        editor = self._open_editor(0)
        self._type(editor, "Zzz")    # kein Treffer -> kein Popup
        self.assertEqual(self._suggestions(editor), [])
        self._key(editor, Qt.Key.Key_Tab)
        self._settle()
        self.assertEqual(self.page._table.item(0, 2).text(), "Zzz")
        self.assertFalse(self._editing())

    def test_click_on_suggestion_takes_it(self):
        editor = self._open_editor(0)
        self._type(editor, "hard")
        popup = self._popup(editor)
        rect = popup.visualRect(popup.model().index(1, 0))  # Hard Dance
        QTest.mouseClick(popup.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
        self._settle()
        self.assertEqual(self.page._table.item(0, 2).text(), "Hard Dance")
        self.assertEqual(self._genre_writes(), [(0, "Hard Dance")])
        # Klick = wie Enter: weiter in den Editor der naechsten Zeile.
        self.assertEqual(self.page._table.currentRow(), 1)
        self.assertTrue(self._editing())

    def test_keypad_enter_takes_suggestion_and_advances(self):
        editor = self._open_editor(0)
        self._type(editor, "hard")
        self._key(editor, Qt.Key.Key_Down)   # Hardstyle
        self._key(editor, Qt.Key.Key_Enter, Qt.KeyboardModifier.KeypadModifier)
        self._settle()
        self.assertEqual(self.page._table.item(0, 2).text(), "Hardstyle")
        self.assertEqual(self._genre_writes(), [(0, "Hardstyle")])
        self.assertEqual(self.page._table.currentRow(), 1)
        self.assertTrue(self._editing())

    def test_shift_tab_with_open_popup_saves_and_opens_artist_editor(self):
        # Wie ohne Popup: Shift+Tab speichert und oeffnet den Editor der Zelle
        # davor (Artist). QCompleter reichte die Taste am Delegate vorbei —
        # gespeichert wurde, aber der Editor ging verloren.
        editor = self._open_editor(0)
        self._type(editor, "hou")
        self.assertTrue(self._popup(editor).isVisible())
        self._key(editor, Qt.Key.Key_Backtab, Qt.KeyboardModifier.ShiftModifier)
        self._settle()
        self.assertEqual(self.page._table.item(0, 2).text(), "Hou")
        self.assertEqual(
            (self.page._table.currentRow(), self.page._table.currentColumn()), (0, 1)
        )
        self.assertTrue(self._editing(), "Artist-Editor nicht geoeffnet")

    def test_escape_cancels_the_edit_also_with_open_popup(self):
        # Esc = Bearbeitung abbrechen, wie ohne Vorschlagsliste — EIN
        # Tastendruck. Weder der getippte Text noch ein per Pfeiltaste
        # markierter Vorschlag (steht schon im Editor) wird gespeichert.
        editor = self._open_editor(0)
        self._type(editor, "hard")
        self._key(editor, Qt.Key.Key_Down)   # Hardstyle
        self.assertEqual(editor.text(), "Hardstyle")
        self._key(editor, Qt.Key.Key_Escape)
        self._settle()
        self.assertFalse(self._popup_visible_anywhere())
        self.assertFalse(self._editing(), "Esc muss die Bearbeitung abbrechen")
        self.assertEqual(self.page._table.item(0, 2).text(), "House")
        self.assertEqual(self._genre_writes(), [])
        self.opened.assert_not_called()

    def test_taken_suggestion_is_offered_in_the_next_row_with_new_count(self):
        # House 1x -> nach der Uebernahme in Zeile 1 (vorher Hardstyle) 2x und
        # damit vor Hardstyle (dann nur noch 1x).
        editor = self._open_editor(1)
        self._type(editor, "h")
        self.assertEqual(self._suggestions(editor)[:2], ["Hardstyle", "Hard Dance"])
        self._type(editor, "o")              # "ho" -> House
        self._key(editor, Qt.Key.Key_Down)
        self._key(editor, Qt.Key.Key_Return)
        self._settle()
        self.assertEqual(self.page._table.item(1, 2).text(), "House")
        next_editor = [e for e in self.page._table.findChildren(QLineEdit) if e.isVisible()][-1]
        self._type(next_editor, "h")
        self.assertEqual(self._suggestions(next_editor)[0], "House")

    def _popup_visible_anywhere(self) -> bool:
        return QApplication.activePopupWidget() is not None


if __name__ == "__main__":
    unittest.main()
