"""Dialog "Export nicht möglich": so gross, dass die Dateinamen ganz zu lesen
sind (02.12.2026, lange Namen und unbestaetigte Genres: der Dialog war zu
klein, alle Titel wurden abgeschnitten).

export_criteria_dialog.py (showEvent/_fit_width_to_table):
der Dialog oeffnete mit fest 820 x 460 px und wuchs nur, wenn die
Kriterien-Badges sonst nicht passten — und dann hoechstens so, dass "Datei"
320 px bekam. Die Badges "NICHT BESTÄTIGT: TECHNO PEAK" nehmen bei
font_table=17 schon 276 px; fuer die Datei-Spalte blieben ~200 px, jeder
Name war abgeschnitten. Eine gemerkte (gezogene) Breite der Datei-Spalte
hielt sie zusaetzlich schmal.

Gemessen wird wie in tests/test_fixed_columns_follow_font.py: App-Schrift
und Stylesheet wie in der App (build_theme), _available_width/-height
ersetzt (die Offscreen-Plattform meldet einen 800-px-Bildschirm).

Lauf: QT_QPA_PLATFORM=offscreen python -m pytest tests/test_export_criteria_dialog_fit.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest import mock

try:
    from PySide6.QtCore import QEvent
    _QT_OK = True
except Exception:
    _QT_OK = False

from tests.test_fixed_columns_follow_font import _QtCase

CRITERIA = ["genre", "cover", "mp3gain"]
WIDTHS_KEY = "export_criteria_cover_genre_mp3gain"


def _unconfirmed(genre):
    return {"criterion": "genre", "code": "unconfirmed", "text": "nicht bestätigt", "genre": genre}


_MP3GAIN = {"criterion": "mp3gain", "code": "pending", "text": "nicht ausgeführt"}

# Lange Namen und unbestaetigte Genres, einmal MP3Gain offen.
LONG_NAMES_CASE = [
    {"filename": name, "failed": failed} for name, failed in (
        ("In Verruf - Push Your Limits (Extended Mix).mp3", [_unconfirmed("Techno Peak")]),
        ("Sian, PETER PAHN - Hypnotic State (Original Mix).mp3", [_unconfirmed("Techno Peak")]),
        ("Amelie Lens, Farrago - Higher Love (Kobosil 44 Rush Remix).mp3", [_unconfirmed("Hard Techno")]),
        ("Sara Landry - Legion of the Damned (Extended Mix).mp3", [_unconfirmed("Techno Peak"), _MP3GAIN]),
        ("Klangkuenstler, Dr. Rubinstein - Wahrheit (Charlotte de Witte Remix).mp3",
         [_unconfirmed("Techno Raw")]),
        ("999999999 - Hyperreality (Extended Mix).mp3", [_unconfirmed("Techno Peak")]),
    )
]


def _many(n):
    return [
        {"filename": f"Artist {i} - Ein ziemlich langer Titel {i} (Extended Mix).mp3",
         "failed": [_unconfirmed("Techno Peak")]}
        for i in range(n)
    ]


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class ExportCriteriaDialogFitTests(_QtCase):

    def _dialog(self, violations=None, screen=(2560, 1400), record=None):
        from musicautomate.core import i18n
        from musicautomate.gui.widgets.export_criteria_dialog import ExportCriteriaDialog
        # Echte Funktionen statt MagicMock (PySide6-Absturz, siehe
        # test_fixed_columns_follow_font.ExportCriteriaDialogWidthTests).
        for name, value in (("_available_width", screen[0]), ("_available_height", screen[1])):
            patcher = mock.patch.object(ExportCriteriaDialog, name, lambda self, v=value: v, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)
        with mock.patch.object(i18n, "_current_language", "de"):
            dialog = ExportCriteriaDialog(
                LONG_NAMES_CASE if violations is None else violations, CRITERIA, 15)
        dialog.show()
        self._pump()
        self.addCleanup(self._dispose_dialog, dialog)
        return dialog

    def _dispose_dialog(self, dialog):
        for name in ("_save_widths_timer", "_autosize_timer", "_fixed_fit_timer"):
            timer = getattr(dialog._table, name, None)
            if timer is not None:
                timer.stop()
        dialog.hide()
        dialog.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def _overflow(self, dialog):
        table = dialog._table
        return table.horizontalHeader().length() - table.viewport().width()

    def _natural(self, table, col):
        return max(table.header_width_hint(col), table.sizeHintForColumn(col))

    def _assert_criteria_columns_fit(self, dialog, where):
        table = dialog._table
        self.assertLessEqual(self._overflow(dialog), 0, f"letzte Spalte ragt heraus ({where})")
        self.assertEqual(table.horizontalScrollBar().maximum(), 0, where)
        for col in range(1, table.columnCount()):
            self.assertGreaterEqual(table.columnWidth(col), self._natural(table, col),
                                    f"Kriterien-Spalte {col} abgeschnitten ({where})")

    def test_file_column_shows_the_longest_name_in_full(self):
        for px in (12, 17):
            with self.subTest(font_table=px):
                self._theme(px)
                dialog = self._dialog()
                table = dialog._table
                self.assertGreaterEqual(table.columnWidth(0), table.sizeHintForColumn(0),
                                        f"laengster Dateiname abgeschnitten ({px} px)")
                self._assert_criteria_columns_fit(dialog, f"{px} px")
                self.assertGreater(dialog.width(), 820)
                self.assertGreaterEqual(dialog.height(), 460)

    def test_narrow_screen_gives_the_file_column_the_rest(self):
        self._theme(17)
        dialog = self._dialog(screen=(1100, 1400))
        table = dialog._table
        self.assertLessEqual(dialog.width(), 1100 - 48)
        self.assertGreater(dialog.width(), 820)
        self._assert_criteria_columns_fit(dialog, "1100-px-Bildschirm")
        self.assertLess(table.columnWidth(0), table.sizeHintForColumn(0),
                        "Voraussetzung: der Bildschirm reicht nicht fuer den ganzen Namen")
        # Der volle Name bleibt per Tooltip erreichbar.
        self.assertEqual(table.item(4, 0).toolTip(), LONG_NAMES_CASE[4]["filename"])

    def test_short_names_keep_the_old_size(self):
        self._theme(12)
        dialog = self._dialog([
            {"filename": "A - One.mp3", "failed": [_unconfirmed("Techno")]},
            {"filename": "B - Two.mp3", "failed": [_MP3GAIN]},
        ])
        self.assertEqual((dialog.width(), dialog.height()), (820, 460))

    def test_all_rows_are_visible_without_scrolling_when_the_screen_allows(self):
        self._theme(17)
        dialog = self._dialog(_many(18))
        table = dialog._table
        self.assertEqual(table.verticalScrollBar().maximum(), 0, "Zeilen nur per Scrollen sichtbar")
        self.assertGreater(dialog.height(), 460)
        self.assertLessEqual(dialog.height(), 1400 - 48)
        self.assertGreaterEqual(table.columnWidth(0), table.sizeHintForColumn(0))

    def test_low_screen_scrolls_as_before_and_still_shows_the_names(self):
        self._theme(17)
        dialog = self._dialog(_many(40), screen=(2560, 900))
        table = dialog._table
        self.assertLessEqual(dialog.height(), 900 - 48)
        self.assertGreaterEqual(dialog.height(), 460)
        self.assertGreater(table.verticalScrollBar().maximum(), 0)
        # Der senkrechte Scrollbalken darf den Namen nicht anschneiden.
        self.assertGreaterEqual(table.columnWidth(0), table.sizeHintForColumn(0))
        self._assert_criteria_columns_fit(dialog, "mit Scrollbalken")

    def test_saved_narrow_file_column_does_not_make_it_narrow_again(self):
        # Beim Oeffnen gilt die passende Breite, nicht eine frueher gezogene.
        self.cfg.data["table_column_widths"] = {WIDTHS_KEY: {"0": 180}}
        self._theme(17)
        dialog = self._dialog()
        table = dialog._table
        self.assertGreaterEqual(table.columnWidth(0), table.sizeHintForColumn(0))
        self._assert_criteria_columns_fit(dialog, "gemerkte Datei-Breite")

    def test_saved_wider_criteria_column_is_kept_and_names_still_fit(self):
        self.cfg.data["table_column_widths"] = {WIDTHS_KEY: {"1": 420}}
        self._theme(17)
        dialog = self._dialog()
        table = dialog._table
        self.assertEqual(table.columnWidth(1), 420)
        self.assertGreaterEqual(table.columnWidth(0), table.sizeHintForColumn(0))
        self.assertLessEqual(self._overflow(dialog), 0)

    def test_size_is_set_before_qt_positions_the_dialog(self):
        # QDialog.showEvent zentriert mit der AKTUELLEN Groesse und haelt den
        # Dialog auf dem Bildschirm — Breite UND Hoehe muessen vorher stehen.
        from PySide6.QtWidgets import QDialog
        self._theme(17)
        sizes = []
        original = QDialog.showEvent

        def recording_show_event(dialog, event):
            sizes.append((dialog.width(), dialog.height()))
            original(dialog, event)

        with mock.patch.object(QDialog, "showEvent", recording_show_event):
            dialog = self._dialog(_many(18))
        self.assertEqual(sizes, [(dialog.width(), dialog.height())])
        self.assertGreater(dialog.width(), 820)
        self.assertGreater(dialog.height(), 460)


if __name__ == "__main__":
    unittest.main()
