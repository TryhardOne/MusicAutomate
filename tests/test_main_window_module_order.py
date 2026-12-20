"""Hauptfenster: Navigation folgt der Modul-Reihenfolge (12.11.2026).

* Die Tabs oben (bzw. die Seitenleiste) stehen in der Reihenfolge aus der
  Config (module_order); Standard: Extended Finder, Downloader, Artist
  Watcher, Genre, Cover, MP3Gain, Export, Auto-Cue (seit 29.11.2026; auch
  in einer gespeicherten aelteren Reihenfolge direkt hinter Export). Das
  Zahnrad (Einstellungen) bleibt an seinem Platz.
* Das erste Modul ist die Startseite (prepare_for_show/showEvent).
* apply_module_order() sortiert live um — nur die Nav-Buttons; Seiten, Stack,
  aktive Seite und ihr markierter Tab bleiben.
* Seit 30.11.2026 zieht man die Module direkt in der Navigation an ihren
  Platz (gui/widgets/nav_drag.py); beim Loslassen wird gespeichert. Die Liste
  in den Einstellungen (Einstellungen > Modul-Reihenfolge) gibt es nicht mehr.
* Die Page-Indices (_PAGE_SPECS) sind die Identitaet der Seiten und aendern
  sich nie.

Isolierte Config wie tests/test_startup_ready.py.
Lauf: QT_QPA_PLATFORM=offscreen python -m pytest tests/test_main_window_module_order.py
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import json
import pathlib
import tempfile
import unittest
from unittest import mock

from musicautomate.core import config as config_mod
from musicautomate.core import module_order as mo

try:
    from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication, QGroupBox, QLabel, QPushButton
    from tests.test_nav_drag import center, move, press, release
    _QT_OK = True
except Exception:
    _QT_OK = False

DEFAULT_LABELS = ["Extended Finder", "Downloader", "Artist Watcher", "Genre", "Cover",
                  "MP3Gain", "Export to Library", "Auto-Cue"]
# Reihenfolge von vor dem 12.11.2026 (7 Keys, ohne Auto-Cue): Auto-Cue landet
# beim Bereinigen hinter Export (core/module_order.NEW_MODULE_ANCHORS).
LEGACY = ["genre", "cover", "mp3gain", "export", "download", "finder", "watcher"]
LEGACY_LABELS = ["Genre", "Cover", "MP3Gain", "Export to Library", "Auto-Cue", "Downloader",
                 "Extended Finder", "Artist Watcher"]
FINDER, GENRE, DOWNLOAD, AUTOCUE, SETTINGS = 5, 0, 4, 7, 8


class RegistryTests(unittest.TestCase):
    """Qt-frei pruefbare Zuordnungen in gui/main_window.py."""

    def test_module_keys_match_the_page_specs(self):
        from musicautomate.gui import main_window as mw
        expected = {
            "genre": "GenrePage", "cover": "CoverPage", "export": "ExportPage",
            "mp3gain": "MP3GainPage", "download": "DownloadPage", "finder": "FinderPage",
            "watcher": "WatcherPage", "autocue": "AutoCuePage", "settings": "SettingsPage",
        }
        self.assertEqual(len(mw._PAGE_KEYS), len(mw._PAGE_SPECS))
        for idx, key in enumerate(mw._PAGE_KEYS):
            self.assertEqual(mw._PAGE_SPECS[idx][2], expected[key], key)
        self.assertEqual(mw._PAGE_KEYS[:-1], mo.MODULE_KEYS)
        self.assertEqual(mw._SETTINGS_INDEX, SETTINGS)

    def test_module_indices_for_an_explicit_order(self):
        from musicautomate.gui import main_window as mw
        self.assertEqual(mw.module_indices(mo.DEFAULT_MODULE_ORDER), [5, 4, 6, 0, 1, 3, 2, 7])
        self.assertEqual(mw.module_indices(LEGACY), [0, 1, 3, 2, 7, 4, 5, 6])
        self.assertEqual(mw.module_indices(["export", "kaputt"])[:2], [2, AUTOCUE])
        self.assertEqual(sorted(mw.module_indices(["export"])), list(range(8)))

    def test_sidebar_sections_group_neighbouring_modules(self):
        from musicautomate.gui import main_window as mw
        self.assertEqual(
            mw.sidebar_sections(mw.module_indices(mo.DEFAULT_MODULE_ORDER)),
            [("SPOTIFY", [5, 4, 6]), ("VERARBEITUNG", [0, 1, 3]), ("EXPORT", [2, 7]), (None, [8])],
        )
        # Die fruehere Reihenfolge ergibt das fruehere feste Layout, Auto-Cue
        # steht im Abschnitt EXPORT hinter Export.
        self.assertEqual(
            mw.sidebar_sections(mw.module_indices(LEGACY)),
            [("VERARBEITUNG", [0, 1, 3]), ("EXPORT", [2, 7]), ("SPOTIFY", [4, 5, 6]), (None, [8])],
        )

    def test_sidebar_sections_repeat_a_header_when_modules_are_interleaved(self):
        from musicautomate.gui import main_window as mw
        sections = mw.sidebar_sections(mw.module_indices(
            ["genre", "finder", "cover", "download", "watcher", "mp3gain", "export"]))
        self.assertEqual(
            sections,
            [("VERARBEITUNG", [0]), ("SPOTIFY", [5]), ("VERARBEITUNG", [1]),
             ("SPOTIFY", [4, 6]), ("VERARBEITUNG", [3]), ("EXPORT", [2, 7]), (None, [8])],
        )
        flat = [idx for _h, indices in sections for idx in indices]
        self.assertEqual(sorted(flat), list(range(9)), "jede Seite genau einmal")


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class _WindowBase(unittest.TestCase):
    LAYOUT = "topbar"

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        from musicautomate.gui import main_window as mw
        for p in (
            mock.patch.object(config_mod, "CONFIG_FILE", pathlib.Path(self._tmp.name) / "config.json"),
            mock.patch.object(config_mod, "_keyring", return_value=None),
            mock.patch.object(mw, "LAYOUT", self.LAYOUT),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self._reset_singleton)
        self._reset_singleton()
        self.addCleanup(self.app.setStyleSheet, "")
        cfg = config_mod.Config()
        for key in ("music_dir", "library_dir", "dump_dir"):
            path = pathlib.Path(self._tmp.name) / key
            path.mkdir(exist_ok=True)
            cfg[key] = str(path)
        from musicautomate.gui import styles
        self.app.setStyleSheet(styles.themed_stylesheet())
        # Kein echter Zotify-Erstlogin (Subprozess + Browser), falls eine
        # Reihenfolge den Downloader oeffnet: Credentials "vorhanden".
        creds = mock.patch("musicautomate.core.zotify_config.zotify_credentials_path")
        creds.start().return_value.exists.return_value = True
        self.addCleanup(creds.stop)

    @staticmethod
    def _reset_singleton():
        config_mod.Config._instance = None
        config_mod.Config._data = {}

    def _window(self):
        from musicautomate.gui.main_window import MainWindow
        w = MainWindow()
        self.addCleanup(self._dispose, w)
        return w

    @staticmethod
    def _dispose(w):
        from musicautomate.core import i18n
        try:
            for page in list(w._pages.values()):
                if hasattr(page, "stop_workers"):
                    page.stop_workers()
            try:
                i18n.signals.language_changed.disconnect(w._on_language_changed)
            except (RuntimeError, TypeError):
                pass
        finally:
            QCoreApplication.processEvents()
            w.close()
            w.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    @staticmethod
    def _tab_labels(w) -> list[str]:
        """Sichtbare Modul-Namen in der Reihenfolge, in der sie im Layout der
        Navigation stehen (nicht nur in der _nav_buttons-Liste)."""
        from musicautomate.gui.icons import strip_label
        layout = w._topbar.layout() if w._topbar is not None else w._sidebar_nav
        labels = []
        for i in range(layout.count()):
            widget = layout.itemAt(i).widget()
            if isinstance(widget, QPushButton) and widget.property("i18n_key") \
                    and w._button_group.id(widget) != SETTINGS:
                labels.append(strip_label(widget.property("i18n_key")))
        return labels

    @staticmethod
    def _nav_list_labels(w) -> list[str]:
        from musicautomate.gui.icons import strip_label
        return [strip_label(b.property("i18n_key")) for b in w._nav_buttons
                if b.property("i18n_key") and w._button_group.id(b) != SETTINGS]


class DefaultOrderTests(_WindowBase):
    def test_tabs_stand_in_the_default_workflow_order(self):
        w = self._window()
        self.assertEqual(self._tab_labels(w), DEFAULT_LABELS)
        self.assertEqual(self._nav_list_labels(w), DEFAULT_LABELS)
        self.assertIs(w._nav_buttons[-1], w._page_buttons[SETTINGS], "Zahnrad bleibt zuletzt")
        self.assertEqual(len(w._nav_buttons), 9)

    def test_start_page_is_the_first_module(self):
        w = self._window()
        self.assertEqual(w.start_page_index(), FINDER)
        self.assertEqual(w._pages, {}, "Konstruktor bleibt billig")
        self.assertTrue(w._page_buttons[FINDER].isChecked())
        self.assertEqual(w._button_group.checkedId(), FINDER)
        w.prepare_for_show()
        self.assertEqual(list(w._pages), [FINDER])
        self.assertEqual(type(w._pages[FINDER]).__name__, "FinderPage")
        self.assertIs(w._stack.currentWidget(), w._pages[FINDER])

    def test_finder_start_page_starts_no_login_and_no_preview_without_token(self):
        """Temp-APPDATA ohne Token: die Startseite zeigt nur den Login-Hinweis
        — kein Browser, kein Netzwerk, kein Worker."""
        from musicautomate.gui.pages import spotify_page as sp
        w = self._window()
        with mock.patch.object(sp, "load_playlist_entries") as load:
            w.prepare_for_show()
            QCoreApplication.processEvents()
        page = w._pages[FINDER]
        self.assertFalse(load.called)
        self.assertIsNone(page._scan_worker)
        self.assertIn("Spotify-Login", page._status.text())

    def test_page_indices_stay_stable(self):
        """Die Reihenfolge aendert nur die Navigation — Seiten behalten ihren
        Index (Stack, PAGE_ICONS, _switch_page)."""
        w = self._window()
        self.assertEqual(type(w._ensure_page(GENRE)).__name__, "GenrePage")
        self.assertEqual(type(w._ensure_page(AUTOCUE)).__name__, "AutoCuePage")
        self.assertEqual(type(w._ensure_page(SETTINGS)).__name__, "SettingsPage")
        for idx, btn in w._page_buttons.items():
            self.assertEqual(w._button_group.id(btn), idx)


class StoredOrderTests(_WindowBase):
    def test_stored_order_is_used_for_tabs_and_start_page(self):
        mo.save_module_order(LEGACY)
        w = self._window()
        self.assertEqual(self._tab_labels(w), LEGACY_LABELS)
        self.assertEqual(w.start_page_index(), GENRE)
        self.assertTrue(w._page_buttons[GENRE].isChecked())
        w.prepare_for_show()
        self.assertEqual(type(w._stack.currentWidget()).__name__, "GenrePage")

    def test_a_stored_order_from_before_the_module_shows_auto_cue_after_export(self):
        """Die config.json des Nutzers (7 Keys, vor dem Modul gespeichert):
        der Tab Auto-Cue steht direkt hinter Export, nicht am Ende."""
        cfg = config_mod.Config()
        cfg["module_order"] = ["finder", "download", "watcher", "genre", "cover", "mp3gain", "export"]
        cfg.save()
        w = self._window()
        self.assertEqual(self._tab_labels(w), DEFAULT_LABELS)
        self.assertEqual(w.start_page_index(), FINDER)

    def test_broken_stored_order_falls_back_to_the_default(self):
        cfg = config_mod.Config()
        cfg["module_order"] = "kaputt"
        cfg.save()
        w = self._window()
        self.assertEqual(self._tab_labels(w), DEFAULT_LABELS)


class LiveApplyTests(_WindowBase):
    def test_apply_reorders_the_tabs_without_touching_pages(self):
        w = self._window()
        w.prepare_for_show()
        finder_page = w._pages[FINDER]
        buttons_before = dict(w._page_buttons)
        count_before = w._topbar.layout().count()
        mo.save_module_order(LEGACY)
        w.apply_module_order()
        self.assertEqual(self._tab_labels(w), LEGACY_LABELS)
        self.assertEqual(self._nav_list_labels(w), LEGACY_LABELS)
        self.assertEqual(w._topbar.layout().count(), count_before, "nichts verloren, nichts doppelt")
        self.assertEqual(len(w._nav_buttons), 9)
        self.assertIs(w._nav_buttons[-1], w._page_buttons[SETTINGS])
        self.assertEqual(w._page_buttons, buttons_before, "dieselben Button-Objekte")
        # Aktive Seite und ihr markierter Tab bleiben.
        self.assertIs(w._stack.currentWidget(), finder_page)
        self.assertEqual(w._button_group.checkedId(), FINDER)
        self.assertEqual(list(w._pages), [FINDER])

    def test_tabs_stay_between_title_and_tool_buttons(self):
        w = self._window()
        layout = w._topbar.layout()

        def positions():
            return sorted(layout.indexOf(w._page_buttons[i]) for i in range(8))

        before = positions()
        self.assertEqual(before, list(range(before[0], before[0] + 8)), "Tabs stehen zusammen")
        w.apply_module_order(["export", "genre"])
        self.assertEqual(positions(), before)
        self.assertEqual(layout.indexOf(w._page_buttons[2]), before[0], "Export steht jetzt vorn")

    def test_apply_with_explicit_order_and_noop(self):
        w = self._window()
        w.apply_module_order(LEGACY)
        self.assertEqual(self._tab_labels(w), LEGACY_LABELS)
        nav = list(w._nav_buttons)
        w.apply_module_order(LEGACY)
        self.assertEqual(w._nav_buttons, nav)

    def test_clicking_a_moved_tab_opens_its_own_page(self):
        w = self._window()
        w.apply_module_order(LEGACY)
        w._page_buttons[SETTINGS].click()
        self.assertEqual(type(w._stack.currentWidget()).__name__, "SettingsPage")
        w._page_buttons[GENRE].click()
        self.assertEqual(type(w._stack.currentWidget()).__name__, "GenrePage")

    def test_fit_topbar_and_retranslate_work_after_reorder(self):
        w = self._window()
        w.apply_module_order(LEGACY)
        w._fit_topbar(1100)
        self.assertTrue(w._topbar_compact)
        w._fit_topbar(5000)
        self.assertFalse(w._topbar_compact)
        self.assertEqual([b.text() for b in w._nav_buttons[:8]], LEGACY_LABELS)
        # _retranslate_chrome entscheidet die Beschriftungen gegen die echte
        # Fensterbreite (1300 px -> kompakt): der Name steht dann im Tooltip.
        w._retranslate_chrome()
        self.assertEqual([b.text() or b.toolTip() for b in w._nav_buttons[:8]], LEGACY_LABELS)

    def test_language_switch_keeps_order_and_current_page(self):
        from musicautomate.core import i18n
        w = self._window()
        w.prepare_for_show()
        w.apply_module_order(LEGACY)
        self.addCleanup(i18n.set_language, "de")
        i18n.set_language("en")
        QCoreApplication.processEvents()
        self.assertEqual(self._tab_labels(w), LEGACY_LABELS)
        self.assertEqual(type(w._stack.currentWidget()).__name__, "FinderPage")
        i18n.set_language("de")
        QCoreApplication.processEvents()

    def test_language_switch_retranslates_the_gear_tooltip(self):
        """Das Zahnrad der Topbar (Icon-only, ohne i18n_key) nimmt seinen
        Tooltip beim Sprachwechsel mit (Review 29.11.2026: nach DE->EN stand
        weiter "Einstellungen", nach EN->DE weiter "Settings")."""
        from musicautomate.core import i18n
        w = self._window()
        w.prepare_for_show()
        gear = w.findChild(QPushButton, "topbarGear")
        self.assertIsNotNone(gear)
        self.assertEqual(gear.toolTip(), "Einstellungen")
        self.addCleanup(i18n.set_language, "de")
        i18n.set_language("en")
        QCoreApplication.processEvents()
        self.assertEqual(gear.toolTip(), "Settings")
        self.assertEqual(gear.text(), "")  # bleibt Icon-only
        i18n.set_language("de")
        QCoreApplication.processEvents()
        self.assertEqual(gear.toolTip(), "Einstellungen")

    def test_tab_key_order_follows_the_display_order(self):
        w = self._window()
        w.apply_module_order(LEGACY)
        chain = [w._page_buttons[i] for i in w._module_order]
        for first, second in zip(chain, chain[1:]):
            self.assertIs(first.nextInFocusChain(), second)


class DragOrderTests(_WindowBase):
    """Module direkt in der Leiste ziehen (Anforderung vom 30.11.2026: die
    Module in der Leiste oben direkt verschieben, die Reihenfolge dauerhaft
    speichern, statt ueber die Einstellungen). Vor dem Umbau gab es dafuer nur die Liste in Einstellungen >
    Modul-Reihenfolge; gui/main_window.py hatte keinen Zieh-Pfad
    (kein NavDrag, kein _save_dragged_module_order)."""

    MOVED = ["download", "finder", "watcher", "genre", "cover", "mp3gain", "export", "autocue"]

    def _shown(self, width=1700):
        w = self._window()
        w.resize(width, 900)
        w.show()
        QCoreApplication.processEvents()
        return w

    def _stored(self):
        path = pathlib.Path(self._tmp.name) / "config.json"
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8")).get("module_order")

    @staticmethod
    def _beyond(btn, dx=6):
        """Globale Stelle knapp hinter (dx > 0) bzw. vor (dx < 0) der Mitte
        eines Tabs."""
        c = center(btn)
        return QPoint(c.x() + dx, c.y())

    def _drag_finder_behind_downloader(self, w):
        finder = w._page_buttons[FINDER]
        press(finder)
        target = self._beyond(w._page_buttons[DOWNLOAD])
        move(finder, target)
        return finder, target

    def test_dragging_a_tab_reorders_live_and_saves_on_drop(self):
        w = self._shown()
        pages_before = list(w._pages)
        finder, target = self._drag_finder_behind_downloader(w)
        self.assertEqual(self._tab_labels(w)[:3], ["Downloader", "Extended Finder", "Artist Watcher"])
        self.assertEqual(self._nav_list_labels(w)[:2], ["Downloader", "Extended Finder"])
        self.assertEqual(mo.configured_module_order(), list(mo.DEFAULT_MODULE_ORDER),
                         "gespeichert wird erst beim Loslassen")
        self.assertIn(self._stored(), (None, list(mo.DEFAULT_MODULE_ORDER)))
        release(finder, target)
        self.assertEqual(mo.configured_module_order(), self.MOVED)
        self.assertEqual(self._stored(), self.MOVED, "steht in der config.json")
        self.assertEqual(self._tab_labels(w)[:2], ["Downloader", "Extended Finder"])
        # Umsortieren ist kein Klick: keine Seite geladen, aktive Seite bleibt.
        self.assertEqual(list(w._pages), pages_before)
        self.assertEqual(w._button_group.checkedId(), FINDER)
        self.assertFalse(finder.isDown())

    def test_the_dragged_order_is_what_the_next_start_reads(self):
        from musicautomate.gui import main_window as mw
        w = self._shown()
        finder, target = self._drag_finder_behind_downloader(w)
        release(finder, target)
        self._reset_singleton()          # wie ein Neustart: Config frisch von der Platte
        self.assertEqual(mo.configured_module_order(), self.MOVED)
        self.assertEqual(mw.module_indices()[:2], [DOWNLOAD, FINDER])
        self.assertEqual(mo.start_module_key(), "download")

    def test_dragging_on_top_of_an_older_stored_order_saves_what_the_bar_shows(self):
        """Gespeicherte Reihenfolge aus der Zeit vor dem Modul Auto-Cue (7
        Keys) + Ziehen + Neustart: auf der Platte steht genau, was die Leiste
        zeigt (Review 30.11.2026: der Fall war ungetestet)."""
        from musicautomate.gui import main_window as mw
        mo.save_module_order(LEGACY)
        w = self._shown()
        self.assertEqual(self._tab_labels(w), LEGACY_LABELS)
        finder = w._page_buttons[FINDER]
        press(finder)
        far = center(w._page_buttons[SETTINGS])
        move(finder, far)
        release(finder, far)
        shown = [mw._PAGE_KEYS[i] for i in w._module_order]
        self.assertEqual(shown, ["genre", "cover", "mp3gain", "export", "autocue", "download", "watcher", "finder"])
        self._reset_singleton()              # wie ein Neustart
        self.assertEqual(mo.configured_module_order(), shown)
        self.assertEqual(self._stored(), shown)

    def test_a_click_with_a_small_wobble_still_opens_the_module(self):
        """Review 30.11.2026: ein Klick, bei dem die Maus ein paar Pixel
        rutscht (Windows-Zieh-Schwelle: wenige Pixel), wechselte die Seite
        nicht mehr."""
        w = self._shown()
        autocue = w._page_buttons[AUTOCUE]
        where = press(autocue)
        wobble = QPoint(where.x() + QApplication.startDragDistance() + 2, where.y())
        move(autocue, wobble)
        release(autocue, wobble)
        self.assertEqual(w._button_group.checkedId(), AUTOCUE)
        self.assertEqual(type(w._stack.currentWidget()).__name__, "AutoCuePage")
        self.assertEqual(self._tab_labels(w), DEFAULT_LABELS)
        self.assertIn(self._stored(), (None, list(mo.DEFAULT_MODULE_ORDER)))

    def test_repeated_escape_while_dragging_does_not_ask_to_quit(self):
        """Review 30.11.2026: das zweite Esc (Tastenwiederholung) oeffnete
        "Programm beenden?", waehrend die Maustaste noch unten war."""
        w = self._shown()
        finder = w._page_buttons[FINDER]
        finder.setFocus()
        with mock.patch.object(w, "_confirm_quit") as quit_dialog:
            press(finder)
            move(finder, self._beyond(w._page_buttons[GENRE]))
            for _ in range(3):
                QApplication.sendEvent(finder, QKeyEvent(
                    QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))
            self.assertEqual(quit_dialog.call_count, 0)
            release(finder, center(finder))
        self.assertEqual(self._tab_labels(w), DEFAULT_LABELS)

    def test_dragging_does_not_open_the_dragged_module(self):
        w = self._shown()
        genre = w._page_buttons[GENRE]
        press(genre)
        target = self._beyond(w._page_buttons[FINDER], dx=-6)   # vor den ersten Tab
        move(genre, target)
        release(genre, target)
        self.assertEqual(self._tab_labels(w)[:2], ["Genre", "Extended Finder"])
        self.assertNotIn(GENRE, w._pages, "die gezogene Seite wird nicht geladen")
        self.assertEqual(w._button_group.checkedId(), FINDER)
        self.assertFalse(genre.isChecked())
        self.assertEqual(mo.configured_module_order()[0], "genre")

    def test_a_click_without_dragging_still_opens_the_module(self):
        w = self._shown()
        autocue = w._page_buttons[AUTOCUE]
        where = press(autocue)
        release(autocue, where)
        self.assertEqual(w._button_group.checkedId(), AUTOCUE)
        self.assertEqual(type(w._stack.currentWidget()).__name__, "AutoCuePage")
        self.assertEqual(self._tab_labels(w), DEFAULT_LABELS)
        self.assertIn(self._stored(), (None, list(mo.DEFAULT_MODULE_ORDER)))

    def test_a_tab_dragged_past_the_last_module_becomes_the_last_module(self):
        w = self._shown()
        layout = w._topbar.layout()

        def positions():
            return sorted(layout.indexOf(w._page_buttons[i]) for i in range(8))

        before = positions()
        finder = w._page_buttons[FINDER]
        press(finder)
        far = center(w._page_buttons[SETTINGS])     # ueber dem Zahnrad, rechts von allen Modulen
        move(finder, far)
        release(finder, far)
        self.assertEqual(self._tab_labels(w)[-1], "Extended Finder")
        self.assertEqual(positions(), before, "Tabs bleiben zwischen Titel und Ordner-Knoepfen")
        self.assertIs(w._nav_buttons[-1], w._page_buttons[SETTINGS], "Zahnrad bleibt zuletzt")
        self.assertEqual(mo.configured_module_order()[-1], "finder")

    def test_the_settings_gear_is_not_draggable(self):
        w = self._shown()
        gear = w._page_buttons[SETTINGS]
        press(gear)
        over_first = center(w._page_buttons[FINDER])
        move(gear, over_first)
        release(gear, over_first)
        self.assertEqual(self._tab_labels(w), DEFAULT_LABELS)
        self.assertIs(w._nav_buttons[-1], gear)
        self.assertNotIn(SETTINGS, w._pages, "ausserhalb losgelassen: kein Klick")
        self.assertIn(self._stored(), (None, list(mo.DEFAULT_MODULE_ORDER)))

    def test_dragging_works_with_icon_only_tabs(self):
        """Schmales Fenster: die Tabs zeigen nur Icons (_fit_topbar) — ziehen
        geht genauso, und die Beschriftungen bleiben ausgeblendet."""
        w = self._shown(width=1100)
        self.assertTrue(w._topbar_compact, "1100 px: Beschriftungen ausgeblendet")
        finder, target = self._drag_finder_behind_downloader(w)
        release(finder, target)
        self.assertEqual(self._tab_labels(w)[:2], ["Downloader", "Extended Finder"])
        self.assertTrue(w._topbar_compact)
        self.assertEqual(finder.text(), "")
        self.assertEqual(finder.toolTip(), "Extended Finder")
        self.assertEqual(mo.configured_module_order(), self.MOVED)

    def test_escape_puts_the_tab_back_and_saves_nothing(self):
        w = self._shown()
        finder = w._page_buttons[FINDER]
        press(finder)
        move(finder, self._beyond(w._page_buttons[GENRE]))
        self.assertEqual(self._tab_labels(w)[:4], ["Downloader", "Artist Watcher", "Genre", "Extended Finder"])
        QApplication.sendEvent(finder, QKeyEvent(
            QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))
        self.assertEqual(self._tab_labels(w), DEFAULT_LABELS)
        self.assertEqual(self._nav_list_labels(w), DEFAULT_LABELS)
        release(finder, center(finder))
        self.assertEqual(mo.configured_module_order(), list(mo.DEFAULT_MODULE_ORDER))
        self.assertIn(self._stored(), (None, list(mo.DEFAULT_MODULE_ORDER)))
        self.assertEqual(w._button_group.checkedId(), FINDER)

    def test_tab_key_order_follows_a_dragged_order(self):
        w = self._shown()
        finder, target = self._drag_finder_behind_downloader(w)
        release(finder, target)
        chain = [w._page_buttons[i] for i in w._module_order]
        self.assertEqual(chain[:2], [w._page_buttons[DOWNLOAD], finder])
        for first, second in zip(chain, chain[1:]):
            self.assertIs(first.nextInFocusChain(), second)

    def test_drop_logs_the_saved_order(self):
        w = self._shown()
        with mock.patch.object(w._logger, "log") as log:
            finder, target = self._drag_finder_behind_downloader(w)
            self.assertEqual(log.call_args_list, [], "beim Ziehen noch keine Meldung")
            release(finder, target)
        self.assertEqual(
            [call.args for call in log.call_args_list],
            [("App", "Modul-Reihenfolge gespeichert: Downloader · Extended Finder · Artist Watcher · "
                     "Genre · Cover · MP3Gain · Export to Library · Auto-Cue")],
        )

    def test_a_failed_save_is_reported_and_the_bar_keeps_the_dragged_order(self):
        """Config nicht schreibbar: die Leiste zeigt die neue Reihenfolge, das
        Log sagt rot, dass sie nicht gespeichert ist — kein Absturz."""
        from musicautomate.gui import main_window as mw
        w = self._shown()
        with mock.patch.object(mw, "save_module_order", side_effect=OSError("Platte voll")), \
                mock.patch.object(w._logger, "log") as log:
            finder, target = self._drag_finder_behind_downloader(w)
            release(finder, target)
        self.assertEqual(self._tab_labels(w)[:2], ["Downloader", "Extended Finder"])
        self.assertEqual(
            [call.args for call in log.call_args_list],
            [("App", "Modul-Reihenfolge konnte nicht gespeichert werden: Platte voll", "alert")],
        )
        self.assertIn(self._stored(), (None, list(mo.DEFAULT_MODULE_ORDER)))

    def test_settings_page_has_no_module_order_group_any_more(self):
        """Die Reihenfolge aendert man nur noch in der Leiste selbst."""
        w = self._window()
        w._switch_page(SETTINGS)
        page = w._pages[SETTINGS]
        self.assertNotIn("Modul-Reihenfolge", [g.title() for g in page.findChildren(QGroupBox)])
        self.assertFalse(hasattr(page, "_module_order_list"))
        self.assertNotIn("module_order", {e.key for e in page._search.entries()})


class SidebarLayoutTests(_WindowBase):
    """Klassische Seitenleiste (styles.LAYOUT = "sidebar"): gleiche
    Reihenfolge, Abschnitts-Ueberschriften folgen ihr."""
    LAYOUT = "sidebar"

    def _headers(self, w) -> list[str]:
        layout = w._sidebar_nav
        out = []
        for i in range(layout.count()):
            widget = layout.itemAt(i).widget()
            if isinstance(widget, QLabel) and widget.objectName() == "sidebarHeader":
                out.append(widget.text())
        return out

    def test_sidebar_follows_the_default_order(self):
        w = self._window()
        self.assertIsNone(w._topbar)
        self.assertEqual(self._tab_labels(w), DEFAULT_LABELS)
        self.assertEqual(self._headers(w), ["SPOTIFY", "VERARBEITUNG", "EXPORT"])
        self.assertEqual([key for _l, key in w._section_headers], ["SPOTIFY", "VERARBEITUNG", "EXPORT"])
        layout = w._sidebar_nav
        self.assertEqual(layout.indexOf(w._page_buttons[AUTOCUE]), layout.indexOf(w._page_buttons[2]) + 1,
                         "Auto-Cue unter Export, ohne eigene Ueberschrift")
        self.assertIs(w._nav_buttons[-1], w._page_buttons[SETTINGS])
        self.assertEqual(w._sidebar_nav.indexOf(w._page_buttons[SETTINGS]), w._sidebar_nav.count() - 1)
        self.assertTrue(w._page_buttons[FINDER].isChecked())

    def test_apply_rebuilds_sections_and_keeps_buttons(self):
        w = self._window()
        w.prepare_for_show()
        buttons_before = dict(w._page_buttons)
        w.apply_module_order(LEGACY)
        # Noch BEVOR der Event-Loop die alten Ueberschriften/Trenner loescht,
        # darf keine von ihnen mehr sichtbar sein (sie stuenden sonst ohne
        # Layout ueber den neuen Eintraegen).
        in_layout = [w._sidebar_nav.itemAt(i).widget() for i in range(w._sidebar_nav.count())]
        stale = [
            label for label in w.findChildren(QLabel)
            if label.objectName() in ("sidebarHeader", "sidebarSeparator")
            and not label.isHidden() and not any(label is x for x in in_layout)
        ]
        self.assertEqual(stale, [], "alte Abschnitts-Ueberschriften bleiben sichtbar stehen")
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertEqual(self._tab_labels(w), LEGACY_LABELS)
        self.assertEqual(self._headers(w), ["VERARBEITUNG", "EXPORT", "SPOTIFY"])
        self.assertEqual(w._page_buttons, buttons_before)
        self.assertEqual(w._button_group.checkedId(), FINDER)
        self.assertEqual(len(w._section_headers), 3, "alte Ueberschriften sind ausgetragen")
        w._retranslate_chrome()   # darf keine geloeschten Labels anfassen
        # Kein verwaister Trenner/keine doppelte Ueberschrift im Layout.
        separators = [
            w._sidebar_nav.itemAt(i).widget() for i in range(w._sidebar_nav.count())
            if isinstance(w._sidebar_nav.itemAt(i).widget(), QLabel)
            and w._sidebar_nav.itemAt(i).widget().objectName() == "sidebarSeparator"
        ]
        self.assertEqual(len(separators), 3)

    def test_interleaved_order_repeats_headers(self):
        w = self._window()
        w.apply_module_order(["genre", "finder", "cover", "download", "watcher", "mp3gain", "export"])
        self.assertEqual(self._headers(w),
                         ["VERARBEITUNG", "SPOTIFY", "VERARBEITUNG", "SPOTIFY", "VERARBEITUNG", "EXPORT"])


class SidebarDragTests(_WindowBase):
    """Seitenleiste (styles.LAYOUT = "sidebar"): dieselbe Zieh-Logik entlang
    der Senkrechten; die Abschnitts-Ueberschriften folgen der Reihenfolge."""
    LAYOUT = "sidebar"

    def _headers(self, w) -> list[str]:
        layout = w._sidebar_nav
        return [layout.itemAt(i).widget().text() for i in range(layout.count())
                if isinstance(layout.itemAt(i).widget(), QLabel)
                and layout.itemAt(i).widget().objectName() == "sidebarHeader"]

    def test_dragging_in_the_sidebar_moves_along_y_and_saves(self):
        w = self._window()
        w.resize(1400, 900)
        w.show()
        QCoreApplication.processEvents()
        finder, download = w._page_buttons[FINDER], w._page_buttons[DOWNLOAD]
        start = press(finder)
        move(finder, QPoint(start.x() + 400, start.y()))          # quer zur Leiste: kein Ziehen
        self.assertEqual(self._tab_labels(w), DEFAULT_LABELS)
        c = center(download)
        target = QPoint(c.x(), c.y() + 4)
        move(finder, target)
        self.assertEqual(self._tab_labels(w)[:2], ["Downloader", "Extended Finder"])
        release(finder, target)
        self.assertEqual(mo.configured_module_order()[:2], ["download", "finder"])
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertEqual(self._headers(w), ["SPOTIFY", "VERARBEITUNG", "EXPORT"])
        self.assertEqual(w._button_group.checkedId(), FINDER)

    def test_new_section_headers_are_laid_out_before_the_next_mouse_move(self):
        """Review 30.11.2026: neu erzeugte Abschnitts-Ueberschriften blieben
        bis zur naechsten Runde der Ereignisschleife versteckt — das sofortige
        Nachziehen des Layouts rechnete ohne sie, der Zug mass danach an
        falschen Knopf-Positionen."""
        w = self._window()
        w.resize(1400, 900)
        w.show()
        QCoreApplication.processEvents()
        finder, genre = w._page_buttons[FINDER], w._page_buttons[GENRE]
        press(finder)
        c = center(genre)
        move(finder, QPoint(c.x(), c.y() + 4))          # KEIN processEvents danach
        layout = w._sidebar_nav
        labels = [layout.itemAt(i).widget() for i in range(layout.count())
                  if isinstance(layout.itemAt(i).widget(), QLabel)]
        self.assertTrue(labels)
        self.assertFalse([lab.objectName() for lab in labels if lab.isHidden()],
                         "Ueberschriften/Trenner sofort sichtbar")
        y_now = finder.geometry().y()
        QCoreApplication.processEvents()
        self.assertEqual(finder.geometry().y(), y_now, "Position stimmte schon vor der Ereignisschleife")
        release(finder, QPoint(c.x(), c.y() + 4))

    def test_dragging_into_another_section_rebuilds_the_headers(self):
        w = self._window()
        w.resize(1400, 900)
        w.show()
        QCoreApplication.processEvents()
        finder, genre = w._page_buttons[FINDER], w._page_buttons[GENRE]
        press(finder)
        c = center(genre)
        target = QPoint(c.x(), c.y() + 4)
        move(finder, target)
        release(finder, target)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertEqual(self._tab_labels(w)[:4], ["Downloader", "Artist Watcher", "Genre", "Extended Finder"])
        self.assertEqual(self._headers(w), ["SPOTIFY", "VERARBEITUNG", "SPOTIFY", "VERARBEITUNG", "EXPORT"])
        self.assertEqual(mo.configured_module_order()[:4], ["download", "watcher", "genre", "finder"])


if __name__ == "__main__":
    unittest.main()
