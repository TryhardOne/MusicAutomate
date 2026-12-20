"""Genre-Modul, drei Anforderungen vom 01.11.2026:

1. Genre leeren: leere Genre-Zelle bestaetigt ENTFERNT den Tag (vorher
   "Genre darf nicht leer sein." + Revert).
2. Verbotene Dateinamen-Zeichen: der Editor der Dateinamen- und Artist-Spalte
   nimmt '<>:"/\\|?*' gar nicht erst an.
3. Autocomplete-Tippfehler: "had d" schlaegt trotzdem "Hard Dance" vor
   (vorher kein Vorschlag -> Enter legte "Had Dance" als neues Genre an).

Lauf: QT_QPA_PLATFORM=offscreen py -m pytest tests/test_genre_clear_and_filename_input.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLineEdit
    _QT_OK = True
except Exception:
    _QT_OK = False


class _FakePool:
    def __init__(self):
        self.tasks = []

    def start(self, task):
        self.tasks.append(task)


# ---------------------------------------------------------------------------
# 1. Tag loeschen (core)
# ---------------------------------------------------------------------------

class ClearGenreTagTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def _mp3_with_genre(self, genre="House") -> Path:
        import mutagen.id3
        path = Path(self._tmp.name) / "A - B.mp3"
        path.write_bytes(b"")
        tags = mutagen.id3.ID3()
        tags["TCON"] = mutagen.id3.TCON(encoding=3, text=[genre])
        tags["TIT2"] = mutagen.id3.TIT2(encoding=3, text=["B"])
        tags.save(str(path), v2_version=3)
        return path

    def test_empty_genre_removes_tcon_and_keeps_other_frames(self):
        import mutagen.id3
        from musicautomate.core.genre_detector import GenreDetector
        path = self._mp3_with_genre()
        self.assertTrue(GenreDetector.bare()._write_genre_tag(path, ""))
        tags = mutagen.id3.ID3(str(path))
        self.assertNotIn("TCON", tags)
        self.assertEqual(str(tags["TIT2"]), "B")

    def test_clear_without_tag_is_ok(self):
        from musicautomate.core.genre_detector import GenreDetector
        path = Path(self._tmp.name) / "A - B.mp3"
        path.write_bytes(b"")
        self.assertTrue(GenreDetector.bare()._write_genre_tag(path, ""))

    def test_non_empty_still_writes(self):
        import mutagen.id3
        from musicautomate.core.genre_detector import GenreDetector
        path = self._mp3_with_genre("House")
        self.assertTrue(GenreDetector.bare()._write_genre_tag(path, "Techno"))
        self.assertEqual(str(mutagen.id3.ID3(str(path))["TCON"]), "Techno")


# ---------------------------------------------------------------------------
# 2./3. Page: leere Zelle, Validator, Tippfehler-Vorschlaege
# ---------------------------------------------------------------------------

@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class GenrePageInputTests(unittest.TestCase):
    ROWS = [
        ("A - B.mp3", "House", "A", None),
        ("C - D.mp3", "Hardstyle", "C", None),
        ("Track01.mp3", "Techno", "?", None),   # ohne 'Artist - Titel'-Schema
    ]

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from musicautomate.gui.pages.genre_page import GenrePage
        self.page = GenrePage()
        self.page._populate_from_payload(list(self.ROWS))
        self.pool = _FakePool()
        self.page._threadpool = self.pool
        self.logs = []
        self.page._log = lambda msg, **k: self.logs.append(msg)
        patcher = patch.object(self.page, "_open_file")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.page.show()
        self.page.activateWindow()
        self.app.processEvents()
        self.table = self.page._table

    def tearDown(self):
        self.page.hide()
        self.page.stop_workers()
        self.page.deleteLater()
        self.app.processEvents()

    def _editor(self, row, col) -> QLineEdit:
        self.table.setCurrentCell(row, col)
        self.table.editItem(self.table.item(row, col))
        self.app.processEvents()
        editors = [e for e in self.table.findChildren(QLineEdit) if e.isVisible()]
        self.assertEqual(len(editors), 1, "Editor wurde nicht geoeffnet")
        return editors[0]

    # -- 1. Genre leeren ---------------------------------------------------

    def test_empty_genre_dispatches_clear_write(self):
        editor = self._editor(0, 2)
        editor.selectAll()
        QTest.keyClick(editor, Qt.Key.Key_Backspace)
        QTest.keyClick(editor, Qt.Key.Key_Return)
        self.app.processEvents()
        self.app.processEvents()
        self.assertEqual(len(self.pool.tasks), 1)
        task = self.pool.tasks[0]
        self.assertEqual((task._kind, task._value), ("genre", ""))
        self.assertNotIn("Genre darf nicht leer sein.", self.logs)

    def test_clear_result_shows_placeholder_and_clears_source(self):
        filepath = str(self.page._file_paths[0])
        # Wie nach _save_genre(""): die Zelle ist leer, bis der Write zurueck ist.
        self.page._populating = True
        self.table.item(0, 2).setText("")
        self.page._populating = False
        self.page._on_tag_written(0, True, "", filepath, "genre")
        item = self.table.item(0, 2)
        self.assertEqual(item.text(), "?")
        self.assertEqual(item.data(Qt.ItemDataRole.UserRole), "?")
        self.assertEqual(self.table.item(0, 3).text(), "—")
        self.assertIn("Genre entfernt: A - B.mp3", self.logs)
        self.assertNotIn("", self.page._genres)

    def test_late_clear_result_does_not_overwrite_newer_genre(self):
        # Audit 01.11.2026: Nutzer hat waehrend des Clear-Writes schon "Trance" bestaetigt.
        filepath = str(self.page._file_paths[0])
        self.page._populating = True
        self.table.item(0, 2).setText("Trance")
        self.page._populating = False
        self.page._on_tag_written(0, True, "", filepath, "genre")
        self.assertEqual(self.table.item(0, 2).text(), "Trance")

    def test_failed_clear_reverts_to_old_genre(self):
        filepath = str(self.page._file_paths[0])
        self.table.item(0, 2).setText("")
        self.app.processEvents()
        self.page._on_tag_written(0, False, "", filepath, "genre")
        self.assertEqual(self.table.item(0, 2).text(), "House")

    # -- 2. Verbotene Zeichen -----------------------------------------------

    def test_filename_editor_rejects_invalid_characters(self):
        editor = self._editor(0, 0)
        editor.selectAll()
        QTest.keyClicks(editor, 'A - B (9/10) <x>: "y" | ? *.mp3')
        self.assertEqual(editor.text(), "A - B (910) x y   .mp3")

    def test_paste_with_forbidden_character_keeps_the_rest(self):
        # Audit 01.11.2026: vorher verwarf QLineEdit den ganzen Paste still.
        editor = self._editor(0, 0)
        editor.selectAll()
        editor.insert("Artist: Title (9/10).mp3")
        self.assertEqual(editor.text(), "Artist Title (910).mp3")

    def test_prefilled_placeholder_in_artist_editor_is_cleared(self):
        editor = self._editor(0, 1)
        editor.setText("?")
        self.assertEqual(editor.text(), "")
        self.assertTrue(editor.hasAcceptableInput())

    def test_untouched_artist_editor_with_forbidden_tag_char_commits_nothing(self):
        # Audit: Tag 'AC/DC' bei Schema-Datei — Editor zeigt den Tag,
        # Enter ohne Tippen darf weder umbenennen noch den Tag umschreiben.
        item = self.table.item(0, 1)
        self.page._populating = True
        item.setText("AC/DC")
        item.setData(Qt.ItemDataRole.UserRole, "AC/DC")
        self.page._populating = False
        editor = self._editor(0, 1)
        self.assertEqual(editor.text(), "AC/DC")
        QTest.keyClick(editor, Qt.Key.Key_Return)
        self.app.processEvents()
        self.app.processEvents()
        self.assertEqual(item.text(), "AC/DC")
        self.assertEqual(self.pool.tasks, [])

    def test_confirming_untouched_placeholder_artist_is_silent(self):
        # Audit 01.11.2026: '?' wird vom Validator gestrichen; Enter darauf
        # darf keinen Fehler loggen, die Zelle zeigt wieder '?'.
        editor = self._editor(2, 1)  # Track01.mp3 hat Artist '?'
        self.assertEqual(editor.text(), "?")  # ohne Schema: kein Validator
        QTest.keyClick(editor, Qt.Key.Key_Return)
        self.app.processEvents()
        self.page._save_artist(0, self.page._file_paths[0], "")  # Schema-Zeile, Cache 'A'
        self.assertIn("Artist darf nicht leer sein.", self.logs)
        self.logs.clear()
        item = self.table.item(0, 1)
        item.setData(Qt.ItemDataRole.UserRole, "?")
        self.page._save_artist(0, self.page._file_paths[0], "")
        self.assertNotIn("Artist darf nicht leer sein.", self.logs)
        self.assertEqual(item.text(), "?")

    def test_removing_suggestions_marks_list_as_seeded(self):
        from unittest.mock import patch as _patch
        cfg = {"genres_seeded": False}

        class _Cfg:
            def get(self, k, d=None):
                return cfg.get(k, d)

            def set(self, k, v):
                cfg[k] = v

            def save(self):
                cfg["saves"] = cfg.get("saves", 0) + 1

        self.page._genres = ["Hardc"]
        with _patch("musicautomate.gui.pages.genre_page.remove_genre", return_value=True), \
             _patch("musicautomate.gui.pages.genre_page.Config", _Cfg):
            self.page._on_genre_suggestion_removed("Hardc")
            self.assertTrue(cfg["genres_seeded"])
            # Leere Liste + Flag: refresh() scannt die Library NICHT erneut.
            with _patch.object(self.page, "_scan_genres_once") as scan:
                self.page._dirty = False
                self.page.refresh()
                scan.assert_not_called()

    def test_delete_key_without_highlight_edits_text(self):
        editor = self._editor(0, 2)
        editor.selectAll()
        QTest.keyClick(editor, Qt.Key.Key_Backspace)
        for ch in "hou":
            popup = editor.completer().popup()
            QTest.keyClicks(popup if popup.isVisible() else editor, ch)
        self.app.processEvents()
        popup = editor.completer().popup()
        self.assertTrue(popup.isVisible())
        editor.setCursorPosition(1)
        QTest.keyClick(popup, Qt.Key.Key_Delete)
        self.app.processEvents()
        self.assertEqual(editor.text(), "hu")

    def test_artist_editor_rejects_invalid_characters(self):
        editor = self._editor(0, 1)
        editor.selectAll()
        QTest.keyClicks(editor, "AC/DC")
        self.assertEqual(editor.text(), "ACDC")

    def test_artist_editor_without_schema_is_a_plain_tag_edit(self):
        # Review 01.11.2026: 'Track01.mp3' -> kein Rename, 'AC/DC' bleibt erlaubt.
        editor = self._editor(2, 1)
        editor.selectAll()
        QTest.keyClicks(editor, "AC/DC")
        self.assertEqual(editor.text(), "AC/DC")

    def test_tab_does_not_take_a_fuzzy_only_suggestion(self):
        # Review 01.11.2026: "Rawstyle" + Tab wurde still zu "Hardstyle".
        editor = self._editor(0, 2)
        editor.selectAll()
        QTest.keyClick(editor, Qt.Key.Key_Backspace)
        for ch in "Rawstyle":
            popup = editor.completer().popup()
            QTest.keyClicks(popup if popup.isVisible() else editor, ch)
        self.app.processEvents()
        popup = editor.completer().popup()
        self.assertTrue(popup.isVisible())  # Fallback zeigt "Hardstyle" an ...
        QTest.keyClick(popup if popup.isVisible() else editor, Qt.Key.Key_Tab)
        self.app.processEvents()
        self.app.processEvents()
        # ... aber Tab speichert den getippten Text, nicht den Vorschlag.
        self.assertEqual(self.table.item(0, 2).text(), "Rawstyle")

    def test_delete_in_popup_removes_suggestion_from_list(self):
        # Anlass (01.11.2026): Ein Fragment stand in den Genre-Vorschlaegen - ein
        # versehentliches Enter auf ein Fragment landete dauerhaft in der
        # Liste. Entf auf dem markierten Vorschlag nimmt es wieder raus.
        self.page._genres = ["House", "Hardc", "Hardstyle"]
        removed = []
        with patch("musicautomate.gui.pages.genre_page.remove_genre",
                   side_effect=lambda g: removed.append(g) or True):
            editor = self._editor(0, 2)
            editor.selectAll()
            QTest.keyClick(editor, Qt.Key.Key_Backspace)
            for ch in "hardc":
                popup = editor.completer().popup()
                QTest.keyClicks(popup if popup.isVisible() else editor, ch)
            self.app.processEvents()
            popup = editor.completer().popup()
            self.assertTrue(popup.isVisible())
            model = popup.model()
            # Erster Vorschlag ist das Fragment (dahinter Erkennungs-Ziele wie Hardcore).
            self.assertEqual(model.index(0, 0).data(), "Hardc")
            popup.setCurrentIndex(model.index(0, 0))
            QTest.keyClick(popup, Qt.Key.Key_Delete)
            self.app.processEvents()
        self.assertEqual(removed, ["Hardc"])
        self.assertNotIn("Hardc", self.page._genres)
        self.assertIn("Genre-Vorschlag entfernt: Hardc", self.logs)
        # Liste ist neu gebaut: der Fragment-Vorschlag ist weg, Editor-Text bleibt.
        self.assertEqual(editor.text(), "hardc")
        model = editor.completer().popup().model()
        self.assertNotIn("Hardc", [model.index(r, 0).data() for r in range(model.rowCount())])

    def test_genre_editor_still_accepts_everything(self):
        editor = self._editor(0, 2)
        editor.selectAll()
        QTest.keyClicks(editor, "Drum & Bass")
        self.assertEqual(editor.text(), "Drum & Bass")

    def test_programmatic_invalid_name_is_still_rejected(self):
        # Zweite Verteidigungslinie (kein Rename-Task, Zelle zurueck).
        item = self.table.item(0, 0)
        item.setText("A - B (9/10).mp3")
        self.app.processEvents()
        self.assertEqual(item.text(), "A - B.mp3")
        self.assertEqual(self.pool.tasks, [])
        self.assertTrue(any("Ungültiger Dateiname" in l for l in self.logs))


class FuzzySuggestionTests(unittest.TestCase):
    COUNTS = {
        "Hard Dance": 0, "Hard Techno": 5, "Hardcore": 3, "Hardstyle": 2,
        "House": 4, "Tech House": 1, "Techno": 6, "Dance": 0, "HandsUp": 0,
    }

    def _rank(self, text):
        from musicautomate.gui.widgets.genre_completer import rank_genre_suggestions
        return rank_genre_suggestions(text, self.COUNTS)

    def test_typo_had_d_suggests_hard_dance_first(self):
        self.assertEqual(self._rank("had d")[0], "Hard Dance")

    def test_typo_had_suggests_hard_genres(self):
        got = self._rank("had")
        self.assertTrue(got, "kein Tippfehler-Vorschlag")
        self.assertIn("Hard Dance", got)
        self.assertTrue(all(g.casefold().startswith("ha") for g in got), got)

    def test_substring_hits_disable_fuzzy(self):
        # "hard" trifft echt — keine Fuzzy-Beimischung (HandsUp waere ~57).
        self.assertNotIn("HandsUp", self._rank("hard"))
        self.assertNotIn("House", self._rank("hard"))

    def test_short_input_has_no_fuzzy_fallback(self):
        self.assertEqual(self._rank("xq"), [])

    def test_unrelated_input_has_no_suggestions(self):
        self.assertEqual(self._rank("zzzz"), [])

    def test_word_start_typo(self):
        # "huose" ~ "house" (Wortanfang in "Tech House" und "House").
        got = self._rank("huose")
        self.assertIn("House", got)
        self.assertIn("Tech House", got)

    def test_exact_hits_get_no_fuzzy_tail(self):
        # Ein echtes Praefix ("Hards") bleibt eine saubere Liste.
        from musicautomate.gui.widgets.genre_completer import rank_genre_suggestions_detailed
        got, n_exact = rank_genre_suggestions_detailed("hards", self.COUNTS)
        self.assertEqual((got, n_exact), (["Hardstyle"], 1))

    def test_fuzzy_only_list_reports_zero_exact(self):
        from musicautomate.gui.widgets.genre_completer import rank_genre_suggestions_detailed
        got, n_exact = rank_genre_suggestions_detailed("rawstyle", self.COUNTS)
        self.assertEqual(n_exact, 0)
        self.assertIn("Hardstyle", got)


class RemoveGenreTests(unittest.TestCase):
    class _Cfg:
        def __init__(self, genres):
            self.data = {"genres": genres}
            self.saves = 0

        def get(self, key, default=None):
            return self.data.get(key, default)

        def __setitem__(self, key, value):
            self.data[key] = value

        def save(self):
            self.saves += 1

    def test_remove_genre_case_insensitive(self):
        from musicautomate.core.genre_list import remove_genre
        cfg = self._Cfg(["House", "Hardc", "Hardstyle"])
        self.assertTrue(remove_genre("hardc", cfg))
        self.assertEqual(cfg.data["genres"], ["House", "Hardstyle"])
        self.assertEqual(cfg.saves, 1)
        self.assertFalse(remove_genre("Hardc", cfg))
        self.assertFalse(remove_genre("", cfg))
        self.assertEqual(cfg.saves, 1)


class I18nParityTests(unittest.TestCase):
    def test_strings_have_english_mapping(self):
        from musicautomate.core.i18n import _EN
        for key in ("Genre entfernt: {name}", "Genre-Vorschlag entfernt: {genre}",
                    "Genre für {n} markierte Tracks entfernt"):
            self.assertIn(key, _EN, key)


if __name__ == "__main__":
    unittest.main()
