"""Einstellungs-Suche (18.10.2026): Suchleiste im Settings-Modul mit
Vorschlaegen, die interpretierend (Synonyme DE/EN, Fuellwoerter, fuzzy)
Einstellungen finden und per Enter/Klick zur Zeile springen.

- core/settings_search.py: Index (SettingsEntry) + search() — Qt-frei.
- gui/widgets/settings_search.py: SettingsSearchBar (Feld + Popup).
- gui/pages/settings_page.py: Index aus den Formularzeilen, _jump_to_setting.

Lauf: QT_QPA_PLATFORM=offscreen py -m pytest tests/test_settings_search.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pathlib
import tempfile
import unittest
from unittest import mock

from musicautomate.core.settings_search import (
    KEY_SYNONYMS, GROUP_SYNONYMS, SettingsEntry, normalize, query_tokens, search,
)
from musicautomate.core import config as config_mod
from musicautomate.core import i18n

try:
    from PySide6.QtWidgets import QApplication
    from PySide6.QtTest import QTest
    from PySide6.QtCore import Qt
    _QT_OK = True
except Exception:
    _QT_OK = False


def _e(key, label, group, group_source=None, terms=()):
    return SettingsEntry(key=key, label=label, group=group,
                         group_source=group_source if group_source is not None else group, terms=tuple(terms))


ENTRIES = [
    _e("font_table", "Tabellen", "Schriftgrößen"),
    _e("font_menu", "Menü / Sidebar", "Schriftgrößen"),
    _e("mp3gain_path", "mp3gain.exe", "Externe Tools", terms=("leer = automatisch suchen",)),
    _e("music_dir", "Neue Tracks Verzeichnis", "Pfade"),
    _e("spotify_client_secret", "Client Secret", "Spotify API"),
    _e("beatport_password", "Beatport Passwort", "Extended Finder"),
    _e("zotify_bulk_wait_time", "Basis-Pause pro Track", "Spotify Downloader"),
    _e("library_dedup_enabled", "Playlist vor Download/Finder mit Library abgleichen (Duplikate überspringen)", "Library-Abgleich"),
    _e("artist_stale_days", "Artist-Stale-Schwelle", "Artist Watcher"),
    _e("export_copy_to_dump", "Handy Lokal Speicher nutzen", "Pfade"),
    _e("finder_remove_on_found", "Track aus Playlist entfernen wenn gefunden", "Extended Finder"),
    _e("finder_save_no_match", "Tracks ohne Ersatz merken (Skip-Liste)", "Extended Finder"),
    _e("spotify_client_id", "Client ID", "Spotify API"),
    _e("library_dir", "Library-Verzeichnis", "Pfade"),
    _e("export_require_cover", "Cover vorhanden und gültig (Cover-Modul)", "Export"),
    _e("dump_dir", "Handy Lokal Speicher", "Pfade"),
]


class NormalizeTests(unittest.TestCase):
    def test_umlauts_and_case(self):
        self.assertEqual(normalize("Schriftgrößen ÄÖÜ"), "schriftgroessen aeoeue")

    def test_query_tokens_drop_stopwords_and_short(self):
        self.assertEqual(query_tokens("wo liegt meine Musik?"), ["liegt", "musik"])
        self.assertEqual(query_tokens("a"), [])
        self.assertEqual(query_tokens("the my"), [])


class SearchTests(unittest.TestCase):
    def _keys(self, q, limit=5):
        return [h.key for h in search(q, ENTRIES, limit=limit)]

    def test_label_match_ranks_first(self):
        self.assertEqual(self._keys("tabellen")[0], "font_table")
        self.assertEqual(self._keys("Beatport Passwort")[0], "beatport_password")

    def test_synonym_is_interpreted_and_reported(self):
        hits = search("lautstärke", ENTRIES)
        self.assertEqual(hits[0].key, "mp3gain_path")
        self.assertIn("lautstaerke", hits[0].reason)

    def test_colloquial_question_finds_music_dir(self):
        self.assertEqual(self._keys("wo liegt meine musik"), ["music_dir"])

    def test_password_finds_all_secrets_english_too(self):
        keys = self._keys("passwort")
        self.assertIn("beatport_password", keys)
        self.assertIn("spotify_client_secret", keys)
        keys_en = self._keys("password")
        self.assertIn("spotify_client_secret", keys_en)

    def test_rate_limit_finds_wait_time(self):
        self.assertEqual(self._keys("rate limit")[0], "zotify_bulk_wait_time")

    def test_typo_is_tolerated(self):
        self.assertIn("spotify_client_secret", self._keys("spotfy secret"))

    def test_noise_word_does_not_kill_hit(self):
        self.assertEqual(self._keys("lauter machen")[0], "mp3gain_path")

    def test_hyphenated_labels_and_queries_split_into_words(self):
        self.assertEqual(self._keys("library")[0], "library_dir")
        self.assertEqual(self._keys("wo ist meine library")[0], "library_dir")
        self.assertIn("spotify_client_id", self._keys("client-id"))
        self.assertEqual(search("passwort.", ENTRIES)[0].score, search("passwort", ENTRIES)[0].score)

    def test_negation_is_not_a_stopword(self):
        self.assertEqual(self._keys("nicht gefunden")[0], "finder_save_no_match")
        self.assertEqual(self._keys("not found")[0], "finder_save_no_match")
        self.assertEqual(self._keys("gefunden")[0], "finder_remove_on_found")

    def test_group_synonyms_do_not_outrank_key_synonyms(self):
        self.assertEqual(self._keys("watcher")[0], "artist_stale_days")
        self.assertEqual(self._keys("kriterien")[0], "export_require_cover")

    def test_partial_fallback_when_words_hit_different_settings(self):
        keys = self._keys("cover handy")
        self.assertTrue(keys)
        self.assertIn("export_require_cover", keys)
        self.assertIn("dump_dir", keys)

    def test_nothing_matches_gives_empty(self):
        self.assertEqual(self._keys("qwertzuiop"), [])
        self.assertEqual(self._keys(""), [])

    def test_group_synonym_hits_every_key_of_group(self):
        self.assertEqual(set(self._keys("schrift")), {"font_table", "font_menu"})

    def test_limit(self):
        self.assertEqual(len(search("schrift", ENTRIES, limit=1)), 1)

    def test_every_default_key_has_synonyms_or_is_font(self):
        """Jeder Settings-Key, den die Seite anlegt, braucht Synonyme — sonst
        findet die Suche ihn nur ueber das Label."""
        from musicautomate.gui.styles import FONT_GROUPS
        font_keys = {k for k, _ in FONT_GROUPS}
        page_keys = {
            "ui_gradients", "music_dir", "library_dir", "dump_dir", "spotify_client_id",
            "spotify_client_secret", "spotify_redirect_uri", "playlist_url", "zotify_bulk_wait_time",
            "library_dedup_enabled",
            "library_dedup_threshold", "library_dedup_remove_from_playlist",
            "genre_spotify_fallback", "genre_sound_enabled", "finder_max_workers", "finder_max_browsers",
            "finder_spotify_active", "finder_soundcloud_active", "finder_hypeddit_active",
            "finder_beatport_active", "beatport_username", "beatport_password",
            "finder_bandcamp_active", "finder_hardtunes_active", "finder_blackreaper_active",
            "finder_remove_on_found", "finder_save_no_match", "export_copy_to_dump", "export_require_genre",
            "export_require_cover", "export_require_mp3gain", "artist_stale_days",
            "autocue_enabled", "autocue_dir", "autocue_auto_write", "autocue_auto_learn",
            "autocue_learn_threshold",
            "ffmpeg_path", "mp3gain_path",
            "geckodriver_path", "zotify_path", "python_path",
        }
        extras = {"spotify_login", "genre_setup"}   # Pseudo-Keys (Widgets ohne Config-Wert)
        self.assertEqual(sorted((page_keys | font_keys) - set(KEY_SYNONYMS)), [])
        self.assertEqual(sorted(set(KEY_SYNONYMS) - (page_keys | font_keys | extras)), [],
                         "tote Synonyme")
        for key in KEY_SYNONYMS:
            if key not in extras:
                self.assertIn(key, config_mod.DEFAULTS, key)


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class _PageBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        cfg_file = pathlib.Path(self._tmp.name) / "config.json"
        for p in (mock.patch.object(config_mod, "CONFIG_FILE", cfg_file),
                  mock.patch.object(config_mod.Config, "_instance", None),
                  mock.patch.object(config_mod.Config, "_data", {}),
                  mock.patch.object(i18n, "_current_language", "de")):
            p.start()
            self.addCleanup(p.stop)
        from musicautomate.gui.pages.settings_page import SettingsPage
        self.page = SettingsPage()
        self.addCleanup(self._dispose)

    def _dispose(self):
        self.page._search.close_popup()
        self.page.stop_workers()
        self.page.deleteLater()
        QApplication.processEvents()


class SettingsPageSearchTests(_PageBase):
    def test_index_covers_every_input_with_label_and_group(self):
        entries = {e.key: e for e in self.page._search.entries()}
        self.assertEqual(set(entries), set(self.page._inputs) | {"spotify_login", "genre_setup"})
        self.assertEqual(entries["spotify_login"].label, "Spotify-Login")
        self.assertEqual([h.key for h in search("anmelden", self.page._search.entries())][0], "spotify_login")
        for key, e in entries.items():
            self.assertTrue(e.label, key)
            self.assertTrue(e.group, key)
            self.assertIn(e.group_source, GROUP_SYNONYMS, key)
        # Checkbox-Zeile: Label = Checkbox-Text; Pfad-Zeile: Zeilen-Label ohne Doppelpunkt
        self.assertIn("Duplikate", entries["library_dedup_enabled"].label)
        self.assertEqual(entries["music_dir"].label, "Neue Tracks Verzeichnis")
        self.assertEqual(entries["music_dir"].group, "Pfade")
        # Tooltip wandert in die Begriffe
        self.assertTrue(any("False-Positive" in term for term in entries["library_dedup_threshold"].terms))

    def test_typing_shows_popup_and_enter_jumps(self):
        page = self.page
        page.show()
        bar = page._search
        bar.set_text("lautstärke")
        self.assertTrue(bar._popup.isVisible())
        keys = [h.key for h in bar.hits()]
        self.assertIn("mp3gain_path", keys)
        jumped = []
        bar.activated.connect(jumped.append)
        QTest.keyClick(bar._edit, Qt.Key.Key_Return)
        self.assertEqual(len(jumped), 1)
        self.assertFalse(bar._popup.isVisible())
        QTest.keyClick(bar._edit, Qt.Key.Key_unknown)  # Modifier-Cache zuruecksetzen

    def test_arrow_keys_move_selection(self):
        page = self.page
        page.show()
        bar = page._search
        bar.set_text("schrift")
        self.assertGreater(bar._popup.count(), 1)
        self.assertEqual(bar._popup.currentRow(), 0)
        QTest.keyClick(bar._edit, Qt.Key.Key_Down)
        self.assertEqual(bar._popup.currentRow(), 1)
        QTest.keyClick(bar._edit, Qt.Key.Key_Up)
        self.assertEqual(bar._popup.currentRow(), 0)
        QTest.keyClick(bar._edit, Qt.Key.Key_Escape)
        self.assertFalse(bar._popup.isVisible())
        QTest.keyClick(bar._edit, Qt.Key.Key_unknown)

    def test_jump_highlights_row_and_focuses_widget(self):
        page = self.page
        page.show()
        page._jump_to_setting("library_dedup_threshold")
        widget = page._inputs["library_dedup_threshold"]
        self.assertTrue(widget.property("searchHit"))
        self.assertTrue(page._search_hit_timer.isActive())
        self.assertTrue(any(w.property("searchHit") for w in page._search_hits if w is not widget),
                        "Zeilen-Label nicht hervorgehoben")
        page._clear_search_highlight()
        self.assertFalse(widget.property("searchHit"))
        self.assertEqual(page._search_hits, [])

    def test_hidden_rows_are_not_suggested(self):
        page = self.page
        page.show()
        switch = page._inputs["export_copy_to_dump"]
        switch.setChecked(False)
        QApplication.processEvents()
        self.assertFalse(page._inputs["dump_dir"].isVisibleTo(page))
        page._search.set_text("handy ordner")
        self.assertNotIn("dump_dir", [h.key for h in page._search.hits()])
        switch.setChecked(True)
        QApplication.processEvents()
        page._search.set_text("handy ordner")
        self.assertIn("dump_dir", [h.key for h in page._search.hits()])

    def test_enter_during_debounce_uses_current_text(self):
        page = self.page
        page.show()
        bar = page._search
        bar.set_text("spot")
        bar._edit.setText("spotify secret")
        bar._debounce.start()           # Entprellung laeuft noch
        jumped = []
        bar.activated.connect(jumped.append)
        QTest.keyClick(bar._edit, Qt.Key.Key_Return)
        self.assertEqual(jumped, ["spotify_client_secret"])
        QTest.keyClick(bar._edit, Qt.Key.Key_unknown)

    def test_jump_to_unknown_key_is_noop(self):
        self.page._jump_to_setting("gibt_es_nicht")
        self.assertEqual(self.page._search_hits, [])

    def test_english_labels_are_indexed_in_english(self):
        i18n._current_language = "en"
        try:
            from musicautomate.gui.pages.settings_page import SettingsPage
            page = SettingsPage()
            try:
                entries = {e.key: e for e in page._search.entries()}
                self.assertEqual(entries["music_dir"].group, "Paths")
                self.assertEqual(entries["music_dir"].group_source, "Pfade")
                self.assertEqual([h.key for h in search("loudness", page._search.entries())][0], "mp3gain_path")
            finally:
                page._search.close_popup()
                page.deleteLater()
                QApplication.processEvents()
        finally:
            i18n._current_language = "de"


if __name__ == "__main__":
    unittest.main()
