"""Fixed-Spalten folgen Kopfzeilen-Text und Schriftgroesse (14.11.2026: die
Listen-Dialoge waren abgeschnitten).

Im Skip-/Fund-Listen-Dialog standen die Spalten "Cover" (60 px) und "Länge"
(64 px) auf festen Pixelbreiten. Die Kopfzeile des Beatport-Themes (fett,
Grossbuchstaben, letter-spacing, 12 px Padding) braucht schon bei der
Default-Schrift 73/71 px, bei font_table=17 sind es 89 px -> "OVE", "ÄNG",
und die Laenge selbst wurde zu "5:…" elidiert. Gleiches Muster wie beim
Zeilenhoehen-Bug (tests/test_table_font_scaling.py): ein festes Pixelmass
friert ein, waehrend die QSS-Schrift weiterwaechst.

Lauf: QT_QPA_PLATFORM=offscreen python -m pytest tests/test_fixed_columns_follow_font.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest import mock

try:
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication, QHeaderView, QTableWidgetItem
    _QT_OK = True
except Exception:
    _QT_OK = False


TRACKS = [
    {"id": "a", "title": "Unsociable Hours", "artist": "Bailey Ibbs", "duration_ms": 323000},
    {"id": "b", "title": "Ethereal (Extended Mix)", "artist": "Aphøtic", "duration_ms": 605000},
    {"id": "c", "title": "Bring It Back", "artist": "Kos:mo, Jabul", "duration_ms": 59000},
]

THEMES = ("beatport", "clean", "classic")

_FONTS_LOADED = False


class _Cfg:
    """Config-Fake: get/set/save wie core.config.Config."""

    def __init__(self):
        self.data = {}

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value

    def save(self):
        pass


class _QtCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        # Schrift wie in app.py (gebuendelte Fonts + ui_font). Ohne sie nimmt
        # Qt offscreen eine Ersatzschrift mit voellig anderen Breiten — die
        # Pixel-Grenzen der Tests (Kachel 150 px, Dialog 820 px) gelten aber
        # fuer die echte App-Schrift.
        from musicautomate.gui.styles import load_bundled_fonts, ui_font
        global _FONTS_LOADED
        if not _FONTS_LOADED:
            load_bundled_fonts()
            _FONTS_LOADED = True
        cls._old_app_font = cls.app.font()
        cls.app.setFont(ui_font(10))

    @classmethod
    def tearDownClass(cls):
        cls.app.setFont(cls._old_app_font)

    def setUp(self):
        from musicautomate.gui.widgets import auto_row_table as art
        self.cfg = _Cfg()
        patcher = mock.patch.object(art, "Config", lambda: self.cfg)
        patcher.start()
        self.addCleanup(patcher.stop)
        # App-Stylesheet nach dem Test zuruecksetzen — sonst misst jedes
        # spaetere Testmodul mit der hier gesetzten Schrift.
        self.addCleanup(self._restore_stylesheet, self.app.styleSheet())

    def _restore_stylesheet(self, css):
        self.app.setStyleSheet(css)
        self._pump()

    def _pump(self):
        for _ in range(3):
            self.app.processEvents()

    def _theme(self, px, theme="beatport", **fonts_override):
        from musicautomate.gui.styles import build_theme, FONT_DEFAULTS
        fonts = dict(FONT_DEFAULTS)
        fonts["font_table"] = px
        fonts.update(fonts_override)
        self.app.setStyleSheet(build_theme(fonts, theme=theme))
        self._pump()

    def _dispose(self, table):
        # Timer stoppen + DeferredDelete sofort verarbeiten (siehe
        # tests/test_table_column_widths.py::_dispose).
        for name in ("_save_widths_timer", "_autosize_timer", "_fixed_fit_timer"):
            timer = getattr(table, name, None)
            if timer is not None:
                timer.stop()
        shutdown = getattr(table, "shutdown_pool", None)
        if shutdown is not None:
            shutdown()
        table.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class PlaylistTableFixedColumnTests(_QtCase):
    def _table(self, widths_key=None):
        from musicautomate.gui.widgets.playlist_table import PlaylistTable
        table = PlaylistTable(widths_key=widths_key)
        table.resize(816, 400)   # SkipListDialog: 840 breit minus 2x12 Rand
        table.show()
        table.set_tracks(TRACKS)
        self._pump()
        self.addCleanup(self._dispose, table)
        return table

    def _assert_nothing_clipped(self, table, where):
        header = table.horizontalHeader()
        for col in (table.COL_COVER, table.COL_LENGTH):
            label = table.horizontalHeaderItem(col).text()
            self.assertGreaterEqual(
                table.columnWidth(col), header.sectionSizeHint(col),
                f"Kopfzeile '{label}' abgeschnitten ({where})",
            )
        self.assertGreaterEqual(
            table.columnWidth(table.COL_LENGTH),
            table.sizeHintForColumn(table.COL_LENGTH),
            f"Laenge in der Zelle elidiert ({where})",
        )
        self.assertGreaterEqual(
            table.columnWidth(table.COL_COVER), table.COVER_PX + 12,
            f"Cover-Spalte schmaler als das Cover ({where})",
        )

    def test_header_and_length_fit_in_every_theme_and_font_size(self):
        for theme in THEMES:
            for px in (12, 17, 24):
                for key in (None, "skip_list"):
                    with self.subTest(theme=theme, font_table=px, widths_key=key):
                        self._theme(px, theme)
                        table = self._table(key)
                        self._assert_nothing_clipped(table, f"{theme}, {px}px, key={key}")

    def test_user_font_17px_reproduces_the_report(self):
        # Genau der gemeldete Zustand: Beatport-Theme, font_table=17.
        self._theme(17)
        table = self._table("skip_list")
        self._assert_nothing_clipped(table, "Beatport 17px")
        # Die Fixed-Spalten bleiben Fixed (nicht per Maus verstellbar, nie
        # gespeichert) — nur ihre Breite folgt jetzt der Schrift.
        header = table.horizontalHeader()
        for col in (table.COL_COVER, table.COL_LENGTH):
            self.assertEqual(header.sectionResizeMode(col), QHeaderView.ResizeMode.Fixed)
        table.flush_widths()
        self.assertEqual(self.cfg.data.get("table_column_widths", {}), {})

    def test_live_font_change_grows_and_shrinks_fixed_columns(self):
        # Einstellungen > Schriftgroessen: nur setStyleSheet, kein Rebuild.
        self._theme(12)
        table = self._table("skip_list")
        small_cover = table.columnWidth(table.COL_COVER)
        small_length = table.columnWidth(table.COL_LENGTH)
        self._theme(28)
        self._assert_nothing_clipped(table, "live 12 -> 28px")
        self.assertGreater(table.columnWidth(table.COL_COVER), small_cover)
        self.assertGreater(table.columnWidth(table.COL_LENGTH), small_length)
        # ... und zurueck: die Spalten bleiben nicht auf der grossen Breite kleben.
        self._theme(12)
        self._assert_nothing_clipped(table, "live 28 -> 12px")
        self.assertEqual(table.columnWidth(table.COL_COVER), small_cover)
        self.assertEqual(table.columnWidth(table.COL_LENGTH), small_length)

    def test_longer_durations_widen_the_length_column(self):
        # "1:23" passt in weniger Platz als "123:45" (DJ-Set) — die Spalte
        # folgt dem breitesten Zelltext, auch nach spaeterem Nachladen.
        self._theme(17)
        table = self._table("skip_list")
        before = table.columnWidth(table.COL_LENGTH)
        table.set_tracks(TRACKS + [
            {"id": "set", "title": "Liveset", "artist": "S3RL", "duration_ms": 7_425_000},
        ])
        self._pump()
        self._assert_nothing_clipped(table, "nach Nachladen mit 123:45")
        self.assertGreaterEqual(table.columnWidth(table.COL_LENGTH), before)

    def test_long_duration_is_not_elided_where_it_exceeds_the_header(self):
        # 'clean'-Theme: schmale Kopfzeile — "123:45" ist dort breiter als
        # "Länge", die Spalte muss dem ZELLTEXT folgen (content=True).
        self._theme(17, "clean")
        table = self._table("skip_list")
        table.set_tracks(TRACKS + [
            {"id": "set", "title": "Liveset", "artist": "S3RL", "duration_ms": 7_425_000},
        ])
        self._pump()
        col = table.COL_LENGTH
        self.assertGreater(
            table.sizeHintForColumn(col), table.horizontalHeader().sectionSizeHint(col),
            "Voraussetzung: Zelltext breiter als die Kopfzeile")
        self.assertGreaterEqual(table.columnWidth(col), table.sizeHintForColumn(col))

    def test_title_column_keeps_the_remaining_space(self):
        # Breitere Fixed-Spalten duerfen keinen horizontalen Scrollbalken
        # erzeugen — die Stretch-Spalte "Titel" gibt den Platz ab.
        self._theme(17)
        table = self._table("skip_list")
        total = sum(table.columnWidth(c) for c in range(table.columnCount()))
        self.assertLessEqual(total, table.viewport().width())
        self.assertGreater(table.columnWidth(table.COL_TITLE), 150)


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class FitFixedColumnTests(_QtCase):
    """AutoRowTable.fit_fixed_column — der Baustein hinter der PlaylistTable."""

    def _table(self, labels, min_width=20, content=False):
        from musicautomate.gui.widgets.auto_row_table import AutoRowTable
        table = AutoRowTable()
        table.setColumnCount(len(labels))
        table.setHorizontalHeaderLabels(labels)
        header = table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        last = len(labels) - 1
        header.setSectionResizeMode(last, QHeaderView.ResizeMode.Fixed)
        table.setColumnWidth(last, min_width)
        table.fit_fixed_column(last, min_width, content=content)
        table.resize(600, 300)
        table.show()
        self._pump()
        self.addCleanup(self._dispose, table)
        return table

    def test_never_narrower_than_header_text(self):
        self._theme(17)
        table = self._table(["Datei", "Sehr lange Kopfzeile"])
        self.assertGreaterEqual(
            table.columnWidth(1), table.horizontalHeader().sectionSizeHint(1))

    def test_min_width_is_a_floor(self):
        self._theme(12)
        table = self._table(["Datei", "X"], min_width=140)
        self.assertEqual(table.columnWidth(1), 140)

    def test_content_is_only_fitted_when_requested(self):
        self._theme(12)
        text = "ein ziemlich langer Zellinhalt, breiter als jede Kopfzeile"
        plain = self._table(["Datei", "X"], min_width=40, content=False)
        plain.insertRow(0)
        plain.setItem(0, 1, QTableWidgetItem(text))
        self._pump()
        self.assertLess(plain.columnWidth(1), plain.sizeHintForColumn(1))

        fitted = self._table(["Datei", "X"], min_width=40, content=True)
        fitted.insertRow(0)
        fitted.setItem(0, 1, QTableWidgetItem(text))
        self._pump()
        self.assertGreaterEqual(fitted.columnWidth(1), fitted.sizeHintForColumn(1))

    def test_header_label_change_refits(self):
        # Sprachwechsel/Umbenennen der Kopfzeile zieht die Spalte nach.
        self._theme(12)
        table = self._table(["Datei", "X"])
        narrow = table.columnWidth(1)
        table.setHorizontalHeaderLabels(["Datei", "Deutlich laengere Kopfzeile"])
        self._pump()
        self.assertGreater(table.columnWidth(1), narrow)
        self.assertGreaterEqual(
            table.columnWidth(1), table.horizontalHeader().sectionSizeHint(1))


# ----------------------------------------------------------------------
# Dieselbe Fehlerklasse an anderen Stellen (Audit 14.11.2026): feste
# Pixelmasse, die der Schrift aus den Einstellungen nicht folgen.
# ----------------------------------------------------------------------

@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class ExportCriteriaDialogWidthTests(_QtCase):
    """'Export nicht möglich': die Badge-Spalten wachsen mit font_table, der
    Dialog war fest 820 px breit — bei 17 px lief die letzte Spalte bis zu
    63 px aus dem Fenster, sobald ein WAV/FLAC-Track dabei war."""

    CRITERIA = ["genre", "cover", "mp3gain"]
    NO_MP3 = {"criterion": "mp3gain", "code": "no_mp3", "text": "keine MP3 – erst Cover-Modul"}
    VIOLATIONS = [
        {"filename": "Angerfist - Raise Your Fist (Extended Mix).wav", "failed": [
            {"criterion": "genre", "code": "marker", "text": "ungültig: CONFLICT"},
            {"criterion": "cover", "code": "placeholder", "text": "Platzhalter-Cover"},
            NO_MP3,
        ]},
        {"filename": "Bailey Ibbs - Unsociable Hours.flac", "failed": [NO_MP3]},
        {"filename": "Ängste & Gejagt - Nachtschicht (Original Mix).mp3", "failed": [
            {"criterion": "mp3gain", "code": "not_run", "text": "nicht ausgeführt"}]},
    ]

    def _dialog(self, screen_width=2560):
        from musicautomate.core import i18n
        from musicautomate.gui.widgets.export_criteria_dialog import ExportCriteriaDialog
        # Klassen-Patch mit einer echten Funktion, NICHT mit return_value=
        # (MagicMock): PySide6 6.11 stuerzt mit einer Access Violation ab,
        # sobald ein Signal zum ersten Mal mit einer Methode einer Instanz
        # verbunden wird, deren Klasse einen MagicMock traegt — hier schon
        # beim ersten connect in ExportCriteriaDialog.__init__ (21.11.2026).
        patcher = mock.patch.object(
            ExportCriteriaDialog, "_available_width", lambda self: screen_width)
        patcher.start()
        self.addCleanup(patcher.stop)
        with mock.patch.object(i18n, "_current_language", "de"):
            dialog = ExportCriteriaDialog(self.VIOLATIONS, self.CRITERIA, 5)
        dialog.show()
        self._pump()
        self.addCleanup(self._dispose_dialog, dialog)
        return dialog

    def _dispose_dialog(self, dialog):
        for name in ("_save_widths_timer", "_autosize_timer", "_fixed_fit_timer"):
            timer = getattr(dialog._table, name, None)
            if timer is not None:
                timer.stop()
        dialog.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def _overflow(self, dialog):
        table = dialog._table
        return table.horizontalHeader().length() - table.viewport().width()

    def test_all_columns_visible_at_user_font(self):
        self._theme(17)
        dialog = self._dialog()
        self.assertLessEqual(self._overflow(dialog), 0, "letzte Spalte ragt aus dem Dialog")
        self.assertEqual(dialog._table.horizontalScrollBar().maximum(), 0)
        self.assertGreater(dialog.width(), 820)
        # Wenn der Dialog schon waechst, soll auch der Dateiname lesbar sein.
        self.assertGreater(dialog._table.columnWidth(0), 160)

    def test_dialog_is_widened_before_qt_positions_it(self):
        # QDialog.showEvent zentriert den Dialog mit seiner AKTUELLEN Breite
        # und haelt ihn auf dem Bildschirm. Wird erst danach verbreitert,
        # bleibt die linke Kante stehen und der Dialog waechst rechts aus dem
        # Bildschirm — samt der Spalten, die sichtbar werden sollten
        # (Review 15.11.2026).
        from PySide6.QtWidgets import QDialog
        self._theme(17)
        widths_at_positioning = []
        original = QDialog.showEvent

        def recording_show_event(dialog, event):
            widths_at_positioning.append(dialog.width())
            original(dialog, event)

        with mock.patch.object(QDialog, "showEvent", recording_show_event):
            dialog = self._dialog()
        self.assertEqual(widths_at_positioning, [dialog.width()])
        self.assertGreater(dialog.width(), 820)

    def test_default_font_grows_only_as_far_as_the_longest_name_needs(self):
        # Bis 02.12.2026 hiess dieser Test "Default-Schrift behaelt 820 px" —
        # auch mit abgeschnittenen Namen (der Dialog war zu klein fuer die
        # Titel). Jetzt waechst der Dialog fuer den
        # laengsten Namen (tests/test_export_criteria_dialog_fit.py), aber
        # nicht weiter: "Datei" bekommt genau, was der Name braucht.
        self._theme(12)
        dialog = self._dialog()
        table = dialog._table
        self.assertEqual(table.columnWidth(0), table.sizeHintForColumn(0))
        self.assertGreater(dialog.width(), 820)
        self.assertLessEqual(self._overflow(dialog), 0)

    def test_dialog_never_exceeds_the_screen_and_never_shrinks(self):
        self._theme(24)
        dialog = self._dialog(screen_width=1000)
        self.assertLessEqual(dialog.width(), 1000 - 48)
        self.assertGreaterEqual(dialog.width(), 820)
        # Bildschirm schmaler als der Dialog: bleibt bei 820, wird nie kleiner.
        small = self._dialog(screen_width=700)
        self.assertEqual(small.width(), 820)


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class LogPanelFilterComboTests(_QtCase):
    """Modul-Filter der Konsole: setMaximumWidth(150) schnitt ab
    font_status 13 den laengsten Eintrag ab ("DuplicateChecke")."""

    def _panel(self):
        from musicautomate.gui.widgets.log_panel import LogPanel
        panel = LogPanel()
        panel.resize(1160, 300)
        panel.show()
        self._pump()
        self.addCleanup(self._dispose_panel, panel)
        return panel

    def _dispose_panel(self, panel):
        panel.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_longest_module_name_fits_at_every_status_font(self):
        for px in (12, 13, 17, 22):
            with self.subTest(font_status=px):
                self._theme(12, font_status=px)
                panel = self._panel()
                combo = panel._filter_combo
                combo.setCurrentText("DuplicateChecker")
                self._pump()
                self.assertEqual(combo.currentText(), "DuplicateChecker")
                self.assertGreaterEqual(combo.width(), combo.sizeHint().width())

    def test_combo_still_shrinks_in_a_narrow_window(self):
        # Die Mindestbreite bleibt: unter ~1275 px Fensterbreite muessen die
        # Filter-Widgets schrumpfen koennen (sonst ueberlappen sie).
        self._theme(12, font_status=13)
        panel = self._panel()
        self.assertEqual(panel._filter_combo.minimumWidth(), 90)


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class TileBadgeFitTests(_QtCase):
    """Kachel-Badges: die Kachel ist TILE_W breit, die Badge-Schrift waechst
    mit der Schriftgroesse — 'NICHT VERFÜGBAR' ragte bei 17 px aus der Kachel."""

    def _base_font(self, px):
        from PySide6.QtGui import QFont
        font = QFont(self.app.font())
        font.setPixelSize(px)
        return font

    def test_long_label_is_fitted_into_the_cover(self):
        from musicautomate.gui.widgets import beatport_widgets as bw
        max_w = bw.TILE_W - 16
        badge_font = bw._badge_font(self._base_font(17))
        self.assertGreater(bw._badge_size(badge_font, "Nicht verfügbar").width(), max_w,
                           "Voraussetzung: bei 17 px zu breit")
        font, label, size = bw._fit_badge(badge_font, "Nicht verfügbar", max_w)
        self.assertLessEqual(size.width(), max_w)
        self.assertEqual(label, "Nicht verfügbar", "verkleinert, nicht gekuerzt")
        self.assertLess(font.pixelSize(), badge_font.pixelSize())

    def test_fitting_label_is_left_untouched(self):
        from musicautomate.gui.widgets import beatport_widgets as bw
        badge_font = bw._badge_font(self._base_font(13))
        font, label, size = bw._fit_badge(badge_font, "Entfernt", bw.TILE_W - 16)
        self.assertEqual(label, "Entfernt")
        self.assertEqual(font.pixelSize(), badge_font.pixelSize())
        self.assertEqual(font.letterSpacing(), badge_font.letterSpacing())
        self.assertEqual(size, bw._badge_size(badge_font, "Entfernt"))

    def test_absurdly_long_label_is_elided_as_last_resort(self):
        from musicautomate.gui.widgets import beatport_widgets as bw
        max_w = bw.TILE_W - 16
        badge_font = bw._badge_font(self._base_font(28))
        font, label, size = bw._fit_badge(
            badge_font, "Im Download-Ordner des anderen Rechners vorhanden", max_w)
        self.assertLessEqual(size.width(), max_w)
        self.assertTrue(label.endswith("…"), label)

    def test_every_run_badge_fits_at_the_user_font(self):
        # Alle Zustands-Labels, die Downloader/Finder auf Kacheln setzen.
        from musicautomate.gui.widgets import beatport_widgets as bw
        max_w = bw.TILE_W - 16
        badge_font = bw._badge_font(self._base_font(17))
        for text in ("Läuft", "Entfernt", "In Library", "Neue Tracks", "Nicht verfügbar",
                     "Unvollständig", "Abgebrochen", "Kein Match", "Übersprungen"):
            font, label, size = bw._fit_badge(badge_font, text, max_w)
            self.assertLessEqual(size.width(), max_w, text)
            self.assertEqual(label, text, f"{text}: gekuerzt statt verkleinert")

    def test_tile_delegate_uses_the_fitted_badge(self):
        # Der Helfer allein behebt nichts — die Kachel muss ihn beim Malen
        # mit der Cover-Breite (minus 8 px Rand je Seite) aufrufen.
        from musicautomate.gui.widgets import beatport_widgets as bw
        self._theme(12, font_body=17)
        tiles = bw.PlaylistTiles()
        self.addCleanup(self._dispose, tiles)
        tiles.resize(400, 320)
        tiles.set_tracks([{"id": "a", "title": "Unsociable Hours", "artist": "Bailey Ibbs",
                           "duration_ms": 323000}])
        tiles.show()
        tiles.set_track_state("a", "bad", "Nicht verfügbar")
        self._pump()
        calls = []
        real = bw._fit_badge

        def spy(font, label, max_w):
            calls.append((label, max_w))
            return real(font, label, max_w)

        with mock.patch.object(bw, "_fit_badge", spy):
            tiles.grab()
        self.assertIn(("Nicht verfügbar", bw.TILE_W - 16), calls)


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class CoverPageColumnTests(_QtCase):
    """Cover-Modul: die Fixed-Spalte (COVER_SIZE + 12) schnitt den rechten Rand
    des 100-px-Covers ab (Zell-Padding des Themes nicht eingerechnet)."""

    def test_cover_column_fits_the_cover(self):
        from PySide6.QtGui import QColor, QImage
        from musicautomate.gui.pages.cover_page import CoverPage, COVER_SIZE
        self._theme(17)
        page = CoverPage()
        try:
            page.resize(1400, 800)
            page.show()
            image = QImage(COVER_SIZE, COVER_SIZE, QImage.Format.Format_RGB32)
            image.fill(QColor("#c0392b"))
            page._populate_from_payload([
                ("C:/x/Amazingblaze - Kick Back.mp3", image),
                ("C:/x/Bailey Ibbs - Unsociable Hours.mp3", None),
            ])
            self._pump()
            table = page._table
            header = table.horizontalHeader()
            self.assertEqual(header.sectionResizeMode(0), QHeaderView.ResizeMode.Fixed)
            self.assertGreaterEqual(table.columnWidth(0), table.sizeHintForColumn(0))
            self.assertGreaterEqual(table.columnWidth(0), header.sectionSizeHint(0))
            self.assertGreaterEqual(table.columnWidth(0), COVER_SIZE + 12)
            # Kein horizontaler Ueberlauf durch die breitere Spalte.
            self.assertLessEqual(header.length(), table.viewport().width())
            # Die Programm-Breite der Cover-Spalte ist keine Nutzer-Breite:
            # die Fuell-Spalte "Datei" darf dadurch nicht als "vom Nutzer
            # gezogen" gelten (sie folgte sonst dem Fenster nicht mehr und
            # landete in der Config).
            self.assertEqual(table._user_cols, set())
            table.flush_widths()
            self.assertNotIn("cover", self.cfg.data.get("table_column_widths", {}))
            # Live-Schriftwechsel (Einstellungen): weiterhin kein Ueberlauf.
            self._theme(28)
            self.assertGreaterEqual(table.columnWidth(0), header.sectionSizeHint(0))
            self.assertLessEqual(header.length(), table.viewport().width())
            self.assertEqual(table._user_cols, set())
        finally:
            page.stop_workers()
            page.deleteLater()
            self._pump()
            self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


if __name__ == "__main__":
    unittest.main()
