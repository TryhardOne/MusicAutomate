"""Unbestaetigte Genres direkt im Dialog "Export nicht möglich" bestaetigen.

Anlass (21.11.2026): Tracks mit nicht bestaetigtem Genre blockieren den
Export (Kriterium "genre", Code "unconfirmed"). Bisher hiess das: Dialog
schliessen, ins Genre-Modul wechseln, jede Zeile dort bestaetigen, zurueck,
erneut "Ausführen". Jetzt lassen sich die Tracks im Dialog selbst abarbeiten:

  * Die Genre-Zelle zeigt das Genre, um das es geht ("✘ nicht bestätigt: Techno").
  * Doppelklick spielt den Track (Vorhoer-Player der Page).
  * "Genre bestätigen" bzw. Enter bestaetigt die markierten Zeilen — derselbe
    Schreibvorgang wie Enter im Genre-Modul (GenreDetector._write_genre_tag mit
    Marker, Quelle 'manual'), in einem eigenen Ein-Thread-Pool (Quellordner
    evtl. Cloud-Laufwerk, nie auf dem GUI-Thread; ein Thread, weil ID3-Writes volle
    Read-Modify-Writes sind).
  * Bestaetigt wird nur, wenn das Genre-Kriterium an NICHTS anderem scheitert
    (fehlendes/ungueltiges Genre, Tags passen nicht zum Dateinamen bleiben
    Sache des Genre-Moduls). Nach dem Schreiben wird das Kriterium NEU geprueft:
    die Zeile wird erst gruen, wenn die Datei es wirklich erfuellt.
  * "Erneut prüfen" schliesst den Dialog und startet den Precheck neu —
    exportiert wird wie immer nur, was frisch gescannt und geprueft wurde.

Lauf: QT_QPA_PLATFORM=offscreen py -m pytest tests/test_export_criteria_confirm.py -q
"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest import mock

import mutagen.id3

try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    _QT_OK = True
except Exception:
    _QT_OK = False

from musicautomate.core import export_criteria, i18n
from musicautomate.core.export_criteria import check_directory
from tests.test_export_criteria import (
    _FakeCriteriaWorker, _TrackDir, _action, _result, _violation,
)

MARKER = "TXXX:MUSICAUTOMATE_GENRE"


def _read(path):
    with open(path, "rb") as fh:
        return fh.read()


class ConfirmGenreCoreTests(_TrackDir):
    """core/export_criteria.confirm_genre + das Genre im 'unconfirmed'-Befund."""

    def _genre_failures(self):
        result = check_directory(self.src, ["genre"])
        return {v["filename"]: v["failed"] for v in result["violations"]}

    def test_unconfirmed_failure_names_the_genre(self):
        self._track("A - One.mp3", genre="Techno", confirmed=None)
        failed = self._genre_failures()["A - One.mp3"]
        self.assertEqual([(f["code"], f.get("genre")) for f in failed], [("unconfirmed", "Techno")])

    def test_other_genre_failures_carry_no_genre_to_confirm(self):
        self._track("A - One.mp3", genre=None)
        self._track("B - Two.mp3", genre="CONFLICT")
        for failed in self._genre_failures().values():
            self.assertNotIn("genre", failed[0])

    def test_confirm_writes_the_marker_and_the_criterion_passes(self):
        path = self._track("A - One.mp3", genre="Techno", confirmed=None)
        self.assertIsNone(export_criteria.confirm_genre(path))
        self.assertEqual(self._genre_failures(), {})
        tags = mutagen.id3.ID3(path)
        self.assertEqual(str(tags[MARKER].text[0]), "1:manual:Techno")
        self.assertEqual(str(tags["TCON"].text[0]), "Techno")
        # Harte Regel: ID3v2.3 an jeder Schreibstelle; der Rest des Tags bleibt.
        self.assertEqual(tags.version, (2, 3, 0))
        self.assertEqual(str(tags["TPE1"].text[0]), "A")
        self.assertEqual(str(tags["TIT2"].text[0]), "One")
        self.assertTrue(tags.getall("APIC"))

    def test_confirm_capitalizes_like_the_genre_module(self):
        # GenrePage._confirm_unchanged schreibt _capitalize_genre(genre): der
        # Scan haelt nur ein kapitalisiertes Tag fuer erledigt.
        path = self._track("A - One.mp3", genre="hard dance", confirmed=None)
        self.assertIsNone(export_criteria.confirm_genre(path))
        tags = mutagen.id3.ID3(path)
        self.assertEqual(str(tags["TCON"].text[0]), "Hard Dance")
        self.assertEqual(str(tags[MARKER].text[0]), "1:manual:Hard Dance")

    def test_confirm_never_writes_when_the_genre_fails_for_another_reason(self):
        cases = (
            ({"genre": None}, "missing"),
            ({"genre": "CONFLICT"}, "marker"),
            ({"artist_title": ("X", "Y"), "confirmed": None}, "tags_mismatch"),
        )
        for kwargs, code in cases:
            with self.subTest(code=code):
                path = self._track("A - One.mp3", **kwargs)
                before = _read(path)
                failure = export_criteria.confirm_genre(path)
                self.assertEqual(failure["code"], code)
                self.assertEqual(_read(path), before, "Datei wurde trotzdem geschrieben")
                os.remove(path)

    def test_confirming_a_confirmed_track_is_a_noop(self):
        path = self._track("A - One.mp3", confirmed="lastfm")
        before = _read(path)
        self.assertIsNone(export_criteria.confirm_genre(path))
        self.assertEqual(_read(path), before)

    def test_failed_write_stays_unconfirmed(self):
        # Fail-closed: scheitert der Write (Datei gesperrt, Cloud-Laufwerk weg), meldet
        # confirm_genre weiter den Befund — nichts gilt als bestaetigt.
        path = self._track("A - One.mp3", confirmed=None)
        from musicautomate.core.genre_detector import GenreDetector
        with mock.patch.object(GenreDetector, "_write_genre_tag", return_value=False):
            failure = export_criteria.confirm_genre(path)
        self.assertEqual(failure["code"], "unconfirmed")

    def test_only_the_genre_the_user_saw_is_confirmed(self):
        # Review 21.11.2026: zwischen Precheck und Enter aendert ein anderes
        # Programm (oder der Sync eines anderen Rechners) das Genre. Bestaetigt
        # wird nie etwas, das der Nutzer nicht gesehen hat: kein Write, zurueck
        # kommt der frische Befund mit dem neuen Genre.
        path = self._track("A - One.mp3", genre="Schranz", confirmed=None)
        before = _read(path)
        failure = export_criteria.confirm_genre(path, "Techno")
        self.assertEqual((failure["code"], failure["genre"]), ("unconfirmed", "Schranz"))
        self.assertEqual(_read(path), before)
        # Mit dem passenden Genre wird geschrieben.
        self.assertIsNone(export_criteria.confirm_genre(path, "Schranz"))
        self.assertEqual(str(mutagen.id3.ID3(path)[MARKER].text[0]), "1:manual:Schranz")


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class ConfirmInDialogTests(_TrackDir):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        p = mock.patch.object(i18n, "_current_language", "de")
        p.start()
        self.addCleanup(p.stop)
        self.confirmed = []
        self.failed = []
        self.previewed = []

    def _dialog(self, criteria=("genre",), **kwargs):
        from musicautomate.gui.widgets.export_criteria_dialog import ExportCriteriaDialog
        result = check_directory(self.src, list(criteria))
        kwargs.setdefault("base_dir", self.src)
        dialog = ExportCriteriaDialog(
            result["violations"], list(criteria), result["checked"], **kwargs)
        dialog.genre_confirmed.connect(lambda name, genre: self.confirmed.append((name, genre)))
        dialog.confirm_failed.connect(lambda name, reason: self.failed.append((name, reason)))
        self.addCleanup(self._close, dialog)
        return dialog

    def _close(self, dialog):
        dialog._pool.waitForDone(5000)
        dialog.deleteLater()
        self.app.processEvents()

    def _settle(self, dialog):
        """Auf die Schreib-Tasks warten und ihre Ergebnis-Signale zustellen."""
        self.assertTrue(dialog._pool.waitForDone(5000))
        self.app.processEvents()

    def _cell(self, dialog, row, col=1):
        return dialog._table.item(row, col).text()

    def _select(self, dialog, *rows):
        table = dialog._table
        table.clearSelection()
        mode = table.selectionMode()
        table.setSelectionMode(table.SelectionMode.MultiSelection)
        for row in rows:
            table.selectRow(row)
        table.setSelectionMode(mode)

    def test_unconfirmed_row_shows_the_genre_it_is_about(self):
        self._track("A - One.mp3", genre="Techno", confirmed=None)
        self._track("B - Two.mp3", genre=None)
        dialog = self._dialog()
        self.assertEqual(self._cell(dialog, 0), "\u2718 nicht bestätigt: Techno")
        self.assertEqual(self._cell(dialog, 1), "\u2718 fehlt")

    def test_confirm_button_confirms_the_selected_rows(self):
        a = self._track("A - One.mp3", genre="Techno", confirmed=None)
        b = self._track("B - Two.mp3", genre="House", confirmed=None)
        c = self._track("C - Three.mp3", genre="Trance", confirmed=None)
        dialog = self._dialog()
        self._select(dialog, 0, 2)
        self.assertTrue(dialog._confirm_btn.isEnabled())
        dialog._confirm_btn.click()
        self._settle(dialog)
        self.assertEqual(self._cell(dialog, 0), "\u2714 OK")
        self.assertEqual(self._cell(dialog, 1), "\u2718 nicht bestätigt: House")
        self.assertEqual(self._cell(dialog, 2), "\u2714 OK")
        self.assertEqual(sorted(self.confirmed), [("A - One.mp3", "Techno"), ("C - Three.mp3", "Trance")])
        remaining = check_directory(self.src, ["genre"])["violations"]
        self.assertEqual([v["filename"] for v in remaining], ["B - Two.mp3"])
        for path in (a, c):
            self.assertIn(MARKER, mutagen.id3.ID3(path))
        self.assertNotIn(MARKER, mutagen.id3.ID3(b))

    def test_enter_confirms_and_moves_on_to_the_next_open_row(self):
        self._track("A - One.mp3", genre="Techno", confirmed=None)
        self._track("B - Two.mp3", genre=None)                       # nicht bestaetigbar
        self._track("C - Three.mp3", genre="Trance", confirmed=None)
        dialog = self._dialog()
        dialog.show()
        self.app.processEvents()
        dialog._table.setFocus()
        dialog._table.selectRow(0)
        QTest.keyClick(dialog._table, Qt.Key.Key_Return)
        self._settle(dialog)
        self.assertEqual(self._cell(dialog, 0), "\u2714 OK")
        self.assertTrue(dialog.isVisible(), "Enter darf den Dialog nicht schliessen")
        self.assertEqual(dialog._table.currentRow(), 2, "naechste bestaetigbare Zeile")
        QTest.keyClick(dialog._table, Qt.Key.Key_Return)
        self._settle(dialog)
        self.assertEqual(self._cell(dialog, 2), "\u2714 OK")
        self.assertEqual([name for name, _genre in self.confirmed], ["A - One.mp3", "C - Three.mp3"])

    def test_rows_failing_for_other_reasons_cannot_be_confirmed(self):
        path = self._track("A - One.mp3", genre="CONFLICT")
        before = _read(path)
        dialog = self._dialog()
        self._select(dialog, 0)
        self.assertFalse(dialog._confirm_btn.isEnabled())
        dialog.confirm_selected()
        self._settle(dialog)
        self.assertEqual(_read(path), before)
        self.assertEqual(self.confirmed, [])

    def test_other_criteria_stay_open_after_the_genre_is_confirmed(self):
        self._track("A - One.mp3", genre="Techno", confirmed=None, gained=None)
        dialog = self._dialog(criteria=("genre", "mp3gain"))
        self._select(dialog, 0)
        dialog.confirm_selected()
        self._settle(dialog)
        self.assertEqual(self._cell(dialog, 0, 1), "\u2714 OK")
        self.assertEqual(self._cell(dialog, 0, 2), "\u2718 nicht ausgeführt")
        self.assertIn("1 von 1", dialog._summary.text())

    def test_summary_counts_the_tracks_still_open(self):
        self._track("A - One.mp3", genre="Techno", confirmed=None)
        self._track("B - Two.mp3", genre="House", confirmed=None)
        self._track("C - Three.mp3")
        dialog = self._dialog()
        self.assertIn("2 von 3", dialog._summary.text())
        self._select(dialog, 0)
        dialog.confirm_selected()
        self._settle(dialog)
        self.assertIn("1 von 3", dialog._summary.text())

    def test_recheck_is_offered_once_something_was_confirmed(self):
        """Umgestellt am 03.12.2026: mit nur EINER
        bestaetigbaren Zeile schliesst sich der Dialog inzwischen selbst — der
        Knopf wurde gar nicht mehr geprueft. Im gemischten Fall (Genre +
        MP3Gain) bleibt der Dialog offen und der Knopf ist der Weg weiter."""
        self._track("A - One.mp3", genre="Techno", confirmed=None, gained=None)
        dialog = self._dialog(criteria=("genre", "mp3gain"))
        dialog.show()
        self.app.processEvents()
        self.assertFalse(dialog._recheck_btn.isEnabled())
        self.assertFalse(dialog.recheck_requested)
        self._select(dialog, 0)
        dialog.confirm_selected()
        self._settle(dialog)
        self.assertTrue(dialog.isVisible(), "MP3Gain fehlt noch: der Dialog bleibt offen")
        self.assertFalse(dialog.all_confirmed)
        self.assertFalse(dialog.recheck_requested)
        self.assertTrue(dialog._recheck_btn.isEnabled())
        dialog._recheck_btn.click()
        self.assertTrue(dialog.recheck_requested)
        self.assertFalse(dialog.all_confirmed)
        self.assertFalse(dialog.isVisible())

    def test_double_click_previews_the_track(self):
        path = self._track("A - One.mp3", genre="Techno", confirmed=None)
        dialog = self._dialog(preview=self.previewed.append)
        dialog._table.cellDoubleClicked.emit(0, 0)
        self.assertEqual(self.previewed, [path])

    def test_failed_write_leaves_the_row_open_and_reports_it(self):
        self._track("A - One.mp3", genre="Techno", confirmed=None)
        dialog = self._dialog()
        from musicautomate.core.genre_detector import GenreDetector
        with mock.patch.object(GenreDetector, "_write_genre_tag", return_value=False):
            self._select(dialog, 0)
            dialog.confirm_selected()
            self._settle(dialog)
        self.assertEqual(self._cell(dialog, 0), "\u2718 nicht bestätigt: Techno")
        self.assertEqual(self.confirmed, [])
        self.assertEqual([name for name, _reason in self.failed], ["A - One.mp3"])
        self.assertFalse(dialog._recheck_btn.isEnabled())

    def test_a_row_is_written_only_once_while_its_write_is_pending(self):
        self._track("A - One.mp3", genre="Techno", confirmed=None)
        dialog = self._dialog()
        calls = []
        real = export_criteria.confirm_genre

        def counting(path, expected=None):
            calls.append(path)
            return real(path, expected)

        with mock.patch.object(export_criteria, "confirm_genre", counting):
            self._select(dialog, 0)
            dialog.confirm_selected()
            dialog.confirm_selected()   # zweiter Enter, bevor das Ergebnis da ist
            self._settle(dialog)
        self.assertEqual(len(calls), 1)

    def test_a_genre_changed_since_the_check_is_shown_not_confirmed(self):
        path = self._track("A - One.mp3", genre="Techno", confirmed=None)
        dialog = self._dialog()
        # Nach dem Precheck von aussen umgetaggt:
        tags = mutagen.id3.ID3(path)
        tags["TCON"] = mutagen.id3.TCON(encoding=3, text=["Schranz"])
        tags.save(path, v2_version=3)
        self._select(dialog, 0)
        dialog.confirm_selected()
        self._settle(dialog)
        self.assertNotIn(MARKER, mutagen.id3.ID3(path), "ungesehenes Genre bestaetigt")
        self.assertEqual(self.confirmed, [])
        self.assertEqual(self._cell(dialog, 0), "\u2718 nicht bestätigt: Schranz")
        self.assertEqual(len(self.failed), 1)
        self.assertIn("Schranz", self.failed[0][1])
        # Jetzt sieht der Nutzer "Schranz" — ein zweites Enter bestaetigt das.
        self._select(dialog, 0)
        dialog.confirm_selected()
        self._settle(dialog)
        self.assertEqual(self.confirmed, [("A - One.mp3", "Schranz")])

    def test_closing_drops_queued_writes_and_delivers_the_running_one(self):
        # Review 21.11.2026: Schliessen/Escape wartete auf ALLE eingereihten
        # Cloud-Writes (GUI eingefroren). Jetzt: noch nicht gestartete werden
        # verworfen, der eine laufende wird abgewartet und sein Ergebnis noch
        # VOR der Rueckkehr aus done() zugestellt (die Export-Page prueft
        # direkt danach neu).
        import threading
        for name in ("A - One.mp3", "B - Two.mp3", "C - Three.mp3"):
            self._track(name, genre="Techno", confirmed=None)
        dialog = self._dialog()
        started, go = threading.Event(), threading.Event()
        calls = []
        real = export_criteria.confirm_genre

        def slow(path, expected=None):
            calls.append(os.path.basename(path))
            started.set()
            go.wait(5)
            return real(path, expected)

        with mock.patch.object(export_criteria, "confirm_genre", slow):
            self._select(dialog, 0, 1, 2)
            dialog.confirm_selected()
            self.assertTrue(started.wait(5))      # der erste Write laeuft
            threading.Timer(0.2, go.set).start()  # ... und endet waehrend done() wartet
            dialog.reject()
        self.assertEqual(calls, ["A - One.mp3"], "eingereihte Writes liefen trotz Schliessen")
        self.assertEqual(self.confirmed, [("A - One.mp3", "Techno")],
                         "Ergebnis des laufenden Writes nicht mehr zugestellt")
        remaining = check_directory(self.src, ["genre"])["violations"]
        self.assertEqual([v["filename"] for v in remaining], ["B - Two.mp3", "C - Three.mp3"])
        # Die zwei verworfenen Zeilen werden gemeldet — nicht still fallen gelassen.
        self.assertEqual(len(self.failed), 1)
        self.assertEqual(self.failed[0][0], "")
        self.assertIn("2", self.failed[0][1])

    def test_recheck_waits_until_no_write_is_under_way(self):
        # Fehler: "Erneut prüfen" wurde nach dem ERSTEN Erfolg aktiv;
        # ein Klick verwarf dann den Rest einer grossen Markierung (done()
        # leert die Warteschlange) — der neue Precheck zeigte fast alles
        # wieder als unbestaetigt.
        import threading
        for name in ("A - One.mp3", "B - Two.mp3"):
            self._track(name, genre="Techno", confirmed=None)
        dialog = self._dialog()
        second_started, go = threading.Event(), threading.Event()
        real = export_criteria.confirm_genre

        def gated(path, expected=None):
            if os.path.basename(path) == "B - Two.mp3":
                second_started.set()
                go.wait(5)
            return real(path, expected)

        with mock.patch.object(export_criteria, "confirm_genre", gated):
            self._select(dialog, 0, 1)
            dialog.confirm_selected()
            self.assertTrue(second_started.wait(5))
            self.app.processEvents()             # Ergebnis der ersten Zeile ist da
            self.assertEqual(self._cell(dialog, 0), "\u2714 OK")
            self.assertFalse(dialog._recheck_btn.isEnabled(), "zweiter Write laeuft noch")
            go.set()
            self._settle(dialog)
        self.assertTrue(dialog._recheck_btn.isEnabled())
        self.assertEqual(self.failed, [])

    def test_no_confirming_while_another_run_changes_files(self):
        # Ein Genre-/Cover-/MP3Gain-Lauf einer anderen Seite schreibt dieselben
        # Tags: ein paralleler Read-Modify-Write verloere einen der beiden.
        path = self._track("A - One.mp3", genre="Techno", confirmed=None)
        before = _read(path)
        dialog = self._dialog(write_blocked=lambda: True)
        self._select(dialog, 0)
        dialog.confirm_selected()
        self._settle(dialog)
        self.assertEqual(_read(path), before)
        self.assertEqual(self.confirmed, [])
        self.assertEqual(len(self.failed), 1)

    # -- Export startet von selbst (02.12.2026: sofort, sobald alle noetigen
    # Tracks in diesem Dialog bestaetigt sind) --

    def test_dialog_closes_itself_once_nothing_is_open(self):
        """export_criteria_dialog.py:_on_confirm_done: nach der
        letzten Bestaetigung blieb der Dialog stehen, erst ein Klick auf
        "Erneut prüfen" ging weiter. Jetzt: nichts mehr offen -> zu, weiter
        wie "Erneut prüfen"."""
        from PySide6.QtWidgets import QDialog
        self._track("A - One.mp3", genre="Techno", confirmed=None)
        self._track("B - Two.mp3", genre="House", confirmed=None)
        dialog = self._dialog()
        dialog.show()
        self.app.processEvents()
        self._select(dialog, 0, 1)
        dialog.confirm_selected()
        self._settle(dialog)
        self.assertFalse(dialog.isVisible(), "Dialog wartet noch auf einen Klick")
        self.assertTrue(dialog.recheck_requested)
        self.assertTrue(dialog.all_confirmed)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)

    def test_dialog_stays_open_while_a_write_is_under_way(self):
        """export_criteria_dialog.py:_on_confirm_done: schloesse
        der Dialog schon nach dem ERSTEN Erfolg, verwuerfe done() die
        eingereihten Writes — der Rest der Markierung bliebe unbestaetigt."""
        import threading
        for name in ("A - One.mp3", "B - Two.mp3"):
            self._track(name, genre="Techno", confirmed=None)
        dialog = self._dialog()
        dialog.show()
        self.app.processEvents()
        second_started, go = threading.Event(), threading.Event()
        real = export_criteria.confirm_genre

        def gated(path, expected=None):
            if os.path.basename(path) == "B - Two.mp3":
                second_started.set()
                go.wait(5)
            return real(path, expected)

        with mock.patch.object(export_criteria, "confirm_genre", gated):
            self._select(dialog, 0, 1)
            dialog.confirm_selected()
            self.assertTrue(second_started.wait(5))
            self.app.processEvents()
            self.assertEqual(self._cell(dialog, 0), "✔ OK")
            self.assertTrue(dialog.isVisible(), "zu, obwohl ein Write noch laeuft")
            go.set()
            self._settle(dialog)
        self.assertFalse(dialog.isVisible())
        self.assertTrue(dialog.all_confirmed)
        self.assertEqual(len(self.confirmed), 2)

    def test_violations_the_dialog_cannot_fix_keep_it_open_and_say_what_is_missing(self):
        """export_criteria_dialog.py:_update_summary: nach den
        Bestaetigungen blieb nur MP3Gain offen — die Zusammenfassung sagte
        weiter nur "1 von 2 Tracks erfüllen die Export-Kriterien nicht", nicht,
        dass die Genres erledigt sind und WAS noch fehlt."""
        self._track("A - One.mp3", genre="Techno", confirmed=None, gained=None)
        self._track("B - Two.mp3", genre="House", confirmed=None)
        dialog = self._dialog(criteria=("genre", "mp3gain"))
        dialog.show()
        self.app.processEvents()
        self._select(dialog, 0, 1)
        dialog.confirm_selected()
        self._settle(dialog)
        self.assertTrue(dialog.isVisible(), "Export darf nicht starten: MP3Gain fehlt noch")
        self.assertFalse(dialog.recheck_requested)
        self.assertFalse(dialog.all_confirmed)
        summary = dialog._summary.text()
        self.assertIn("Hier ist alles bestätigt.", summary)
        self.assertIn("Noch offen: 1 von 2 Tracks (MP3Gain)", summary)
        self.assertTrue(dialog._recheck_btn.isEnabled(), "„Erneut prüfen“ bleibt fuer diesen Fall")

    def test_closing_while_the_last_write_runs_starts_nothing(self):
        """export_criteria_dialog.py:done: Escape mitten im
        letzten Write — dessen Ergebnis kommt noch in done() an und macht die
        Liste "leer". Der Nutzer hat aber abgebrochen: kein Export."""
        import threading
        self._track("A - One.mp3", genre="Techno", confirmed=None)
        dialog = self._dialog()
        dialog.show()
        self.app.processEvents()
        started, go = threading.Event(), threading.Event()
        real = export_criteria.confirm_genre

        def slow(path, expected=None):
            started.set()
            go.wait(5)
            return real(path, expected)

        with mock.patch.object(export_criteria, "confirm_genre", slow):
            self._select(dialog, 0)
            dialog.confirm_selected()
            self.assertTrue(started.wait(5))
            threading.Timer(0.2, go.set).start()
            dialog.reject()
        self.assertEqual(self.confirmed, [("A - One.mp3", "Techno")])
        self.assertFalse(dialog.recheck_requested)
        self.assertFalse(dialog.all_confirmed)

    def test_without_source_folder_the_dialog_only_lists(self):
        # Alter Aufruf (violations, criteria, checked): reine Anzeige wie bisher.
        from musicautomate.gui.widgets.export_criteria_dialog import ExportCriteriaDialog
        dialog = ExportCriteriaDialog(
            [_violation("A - One.mp3", ("genre", "unconfirmed", "nicht bestätigt"))], ["genre"], 1)
        self.addCleanup(self._close, dialog)
        self.assertEqual(self._cell(dialog, 0), "\u2718 nicht bestätigt")
        self.assertFalse(dialog._confirm_btn.isVisibleTo(dialog))
        self.assertFalse(dialog._recheck_btn.isVisibleTo(dialog))
        self._select(dialog, 0)
        dialog.confirm_selected()
        self.assertEqual(self.confirmed, [])


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class ExportPageRecheckTests(unittest.TestCase):
    """ExportPage: Dialog bekommt Quellordner + Vorhoeren, "Erneut prüfen"
    startet den Precheck neu."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from musicautomate.gui.pages import export_page
        self.export_page = export_page
        self.cfg = {
            "music_dir": r"X:\newTracks", "export_copy_to_dump": True,
            "export_require_genre": True, "export_require_cover": True,
            "export_require_mp3gain": True,
        }
        _FakeCriteriaWorker.instances = []
        for p in (
            mock.patch.object(export_page, "Config", return_value=self.cfg),
            mock.patch.object(export_page, "ExportCriteriaWorker", _FakeCriteriaWorker),
            mock.patch.object(export_page, "ExportWorker"),
            mock.patch.object(i18n, "_current_language", "de"),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.page = export_page.ExportPage()
        self.discoveries = []
        self.page._start_discovery = lambda: self.discoveries.append(1)
        self.page._dirty = False
        self.plan = [_action("A - One.mp3"), _action("B - Two.mp3")]
        self.page._populate_from_payload({"planned": list(self.plan), "errors": []})
        self.page._confirm_and_export = lambda *a, **k: False
        self.page.show()
        self.app.processEvents()
        self.addCleanup(self._teardown)
        self.violations = [_violation("A - One.mp3", ("genre", "unconfirmed", "nicht bestätigt"))]

    def _teardown(self):
        self.page.hide()
        self.page.deleteLater()
        self.app.processEvents()

    def _finish_with_violations(self):
        worker = _FakeCriteriaWorker.instances[-1]
        worker.finished_result.emit(_result(self.plan, self.violations))
        self.app.processEvents()

    def test_recheck_runs_the_precheck_again(self):
        answers = [True, None]
        self.page._show_criteria_violations = lambda violations, criteria, checked: answers.pop(0)
        self.page._execute()
        self._finish_with_violations()
        self.assertEqual(len(_FakeCriteriaWorker.instances), 2, "kein zweiter Precheck gestartet")
        self.assertTrue(_FakeCriteriaWorker.instances[1].started)
        self.assertTrue(self.page._is_busy())
        # Zweite Runde: Dialog ohne "Erneut prüfen" geschlossen -> Ruhe.
        self._finish_with_violations()
        self.assertEqual(len(_FakeCriteriaWorker.instances), 2)
        self.assertFalse(self.page._is_busy())

    def test_closing_without_recheck_only_reloads(self):
        self.page._show_criteria_violations = lambda violations, criteria, checked: None
        self.page._execute()
        self.page.mark_dirty()
        self._finish_with_violations()
        self.assertEqual(len(_FakeCriteriaWorker.instances), 1)
        self.assertEqual(self.discoveries, [1])

    def test_dialog_gets_source_folder_preview_and_run_guard(self):
        created = []

        class _Dialog:
            recheck_requested = True

            def __init__(self, violations, criteria, checked, parent=None, **kwargs):
                created.append(kwargs)
                self.genre_confirmed = mock.Mock()
                self.confirm_failed = mock.Mock()

            def exec(self):
                return 0

        opened = []
        self.page._open_file = opened.append
        with mock.patch.object(self.export_page, "ExportCriteriaDialog", _Dialog):
            self.page._execute()
            exporter = _FakeCriteriaWorker.instances[-1].exporter
            self._finish_with_violations()
        self.assertEqual(len(created), 1)
        kwargs = created[0]
        self.assertEqual(kwargs["base_dir"], exporter._base_dir)
        kwargs["preview"]("x.mp3")
        self.assertEqual(opened, ["x.mp3"])
        self.assertEqual(kwargs["write_blocked"], self.page._confirm_blocked)
        # recheck_requested des Dialogs -> neuer Precheck.
        self.assertEqual(len(_FakeCriteriaWorker.instances), 2)


    def test_confirming_is_blocked_by_runs_and_by_pending_genre_page_writes(self):
        # Review 21.11.2026: nicht nur ein LAUF schreibt dieselben Tags — auch
        # die Tag-Writes/Umbenennungen, die das Genre-Modul noch in der
        # Warteschlange hat (Mehrfachbearbeitung, z. B. auf einem Cloud-Laufwerk). Der Dialog
        # schreibt den ganzen Tag: parallel ginge eine der Aenderungen verloren.
        from musicautomate.gui.widgets import preview_player
        self.addCleanup(preview_player.set_run_guard, None)
        self.assertFalse(self.page._confirm_blocked())
        preview_player.set_run_guard(lambda: True)
        self.assertTrue(self.page._confirm_blocked())
        preview_player.set_run_guard(lambda: False)
        self.page.pending_file_ops = lambda: True   # die Page ist hier ihr eigenes Fenster
        self.assertTrue(self.page._confirm_blocked())
        self.page.pending_file_ops = lambda: False
        self.assertFalse(self.page._confirm_blocked())


class _RecordingBox:
    """Steht fuer QMessageBox in export_page: merkt sich die Titel der
    gezeigten Rueckfragen und antwortet "Nein"."""

    shown = []
    Icon = ButtonRole = None   # setUpClass: die echten Enums (export_page liest sie an der Klasse)

    def __init__(self, *args):
        self._title = ""
        self._buttons = []

    def setWindowTitle(self, title):
        self._title = title

    def addButton(self, text, role):
        self._buttons.append(text)
        return text

    def exec(self):
        _RecordingBox.shown.append(self._title)
        return 0

    def clickedButton(self):
        return self._buttons[1] if len(self._buttons) > 1 else None   # "Nein"

    def __getattr__(self, name):   # setText/setIcon/setDefaultButton/...
        return lambda *args, **kwargs: None


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class ExportPageAutoExportTests(unittest.TestCase):
    """ExportPage: der Dialog hat sich von selbst geschlossen (alle Genres
    bestaetigt) -> frische Pruefung, dann Export ohne die allgemeine
    Rueckfrage, solange der Plan dieselben Dateien enthaelt wie beim Klick auf
    "Ausführen" (Entscheidung vom 02.12.2026)."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        from PySide6.QtWidgets import QMessageBox
        _RecordingBox.Icon = QMessageBox.Icon
        _RecordingBox.ButtonRole = QMessageBox.ButtonRole

    def setUp(self):
        from musicautomate.gui.pages import export_page
        self.export_page = export_page
        self.cfg = {
            "music_dir": r"X:\newTracks", "export_copy_to_dump": True,
            "export_require_genre": True, "export_require_cover": True,
            "export_require_mp3gain": True,
        }
        _FakeCriteriaWorker.instances = []
        _RecordingBox.shown = []
        self.dialogs = []
        test = self

        class _Dialog:
            def __init__(self, violations, criteria, checked, parent=None, **kwargs):
                test.dialogs.append(violations)
                self.genre_confirmed = mock.Mock()
                self.confirm_failed = mock.Mock()
                self.recheck_requested, self.all_confirmed = test.dialog_outcome

            def exec(self):
                return 0

        self.dialog_outcome = (True, True)   # (recheck_requested, all_confirmed)
        for p in (
            mock.patch.object(export_page, "Config", return_value=self.cfg),
            mock.patch.object(export_page, "ExportCriteriaWorker", _FakeCriteriaWorker),
            mock.patch.object(export_page, "ExportWorker"),
            mock.patch.object(export_page, "ExportCriteriaDialog", _Dialog),
            mock.patch.object(export_page, "QMessageBox", _RecordingBox),
            mock.patch.object(i18n, "_current_language", "de"),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.page = export_page.ExportPage()
        self.page._start_discovery = lambda: None
        self.page._dirty = False
        self.plan = [_action("A - One.mp3"), _action("B - Two.mp3")]
        self.page._populate_from_payload({"planned": list(self.plan), "errors": []})
        self.started = []
        self.page._start_export = lambda *args: self.started.append(args)
        self.overwrite_asked = []

        def ask_overwrite(conflicts):
            self.overwrite_asked.append([a["filename"] for a in conflicts])
            return set()

        self.page._ask_overwrite = ask_overwrite
        self.logged = []
        self.page.log_signal.connect(lambda mod, msg, level, track: self.logged.append(msg))
        self.page.show()
        self.app.processEvents()
        self.addCleanup(self._teardown)
        self.violations = [_violation("A - One.mp3", ("genre", "unconfirmed", "nicht bestätigt"))]

    def _teardown(self):
        self.page.hide()
        self.page.deleteLater()
        self.app.processEvents()

    def _finish(self, planned, violations=()):
        worker = _FakeCriteriaWorker.instances[-1]
        worker.finished_result.emit(_result(planned, violations))
        self.app.processEvents()

    def _confirm_in_dialog(self):
        """Ausführen -> Verstoesse -> Dialog (Ausgang: self.dialog_outcome)."""
        self.page._execute()
        self._finish(self.plan, self.violations)
        self.assertEqual(len(self.dialogs), 1)

    def test_all_confirmed_starts_the_export_without_asking_again(self):
        """export_page.py:_on_criteria_checked/_confirm_and_export:
        nach dem Bestaetigen kam noch "Export bestätigen" — obwohl der
        Nutzer mit "Ausführen" den Export schon gewollt hatte."""
        self._confirm_in_dialog()
        self.assertEqual(len(_FakeCriteriaWorker.instances), 2, "keine frische Pruefung")
        self.assertIn("Alle Genres bestätigt – Export startet.", self.logged)
        self._finish(self.plan)
        self.assertEqual(_RecordingBox.shown, [], "allgemeine Rueckfrage trotz unveraendertem Plan")
        self.assertEqual(len(self.started), 1, "Export nicht gestartet")
        actions = self.started[0][0]
        self.assertEqual([a["filename"] for a in actions], ["A - One.mp3", "B - Two.mp3"])
        # Gedumpt wird weiter nur, was frisch geprueft wurde.
        self.assertEqual(self.started[0][3], {"A - One.mp3", "B - Two.mp3"})

    def test_a_different_plan_is_confirmed_as_before(self):
        self._confirm_in_dialog()
        self._finish(self.plan + [_action("C - Three.mp3")])
        self.assertEqual(_RecordingBox.shown, ["Export bestätigen"])
        self.assertEqual(self.started, [], "Nein beantwortet: kein Export")

    def test_conflicts_are_always_asked(self):
        self._confirm_in_dialog()
        conflict = dict(self.plan[0], exists=True)
        self._finish([conflict, self.plan[1]])
        self.assertEqual(self.overwrite_asked, [["A - One.mp3"]])
        self.assertEqual(_RecordingBox.shown, [])
        self.assertEqual(len(self.started), 1)

    def test_manual_recheck_still_asks(self):
        # "Erneut prüfen" mit noch offenen Zeilen: wie bisher mit Rueckfrage.
        self.dialog_outcome = (True, False)
        self._confirm_in_dialog()
        self.assertNotIn("Alle Genres bestätigt – Export startet.", self.logged)
        self._finish(self.plan)
        self.assertEqual(_RecordingBox.shown, ["Export bestätigen"])
        self.assertEqual(self.started, [])

    def test_closing_the_dialog_starts_nothing(self):
        self.dialog_outcome = (False, False)
        self._confirm_in_dialog()
        self.assertEqual(len(_FakeCriteriaWorker.instances), 1)
        self.assertEqual(self.started, [])

    def test_new_violations_bring_the_dialog_back(self):
        self._confirm_in_dialog()
        self.dialog_outcome = (False, False)
        self._finish(self.plan, self.violations)
        self.assertEqual(len(self.dialogs), 2, "frische Pruefung fand Verstoesse: Dialog wieder da")
        self.assertEqual(self.started, [])
        self.assertEqual(_RecordingBox.shown, [])

    def test_auto_cue_writing_still_blocks_the_automatic_start(self):
        self._confirm_in_dialog()
        self.page._autocue_writing = lambda: True
        self._finish(self.plan)
        self.assertEqual(self.started, [])
        self.assertIn("Auto-Cue", self.page._status.text())

    def test_log_line_only_when_the_fresh_check_really_starts(self):
        """export_page.py:521-523 mit :402-406, Gegenpruefung 02.12.2026:
        die Logzeile "Alle Genres bestätigt – Export startet." wurde
        auch geschrieben, wenn die frische Pruefung sofort wegen Auto-Cue
        abbrach — das Log meldete einen Start, den es nicht gab."""
        self.page._execute()
        self.page._autocue_writing = lambda: True
        self._finish(self.plan, self.violations)
        self.assertEqual(len(_FakeCriteriaWorker.instances), 1, "trotz Auto-Cue neu geprueft")
        self.assertNotIn("Alle Genres bestätigt – Export startet.", self.logged)
        self.assertIn("Auto-Cue", self.page._status.text())
        self.assertEqual(self.started, [])


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class PendingFileOpsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_genre_page_reports_writes_and_renames_under_way(self):
        from musicautomate.gui.pages.genre_page import GenrePage
        page = GenrePage()
        self.addCleanup(self._drop, page)
        self.assertFalse(page.has_pending_file_ops())
        page._tag_writes_in_flight = 1
        self.assertTrue(page.has_pending_file_ops())
        page._tag_writes_in_flight = 0
        page._renames_in_flight.add(3)
        self.assertTrue(page.has_pending_file_ops())
        page._renames_in_flight.clear()
        page._deferred_tag_writes[(3, "genre")] = "House"
        self.assertTrue(page.has_pending_file_ops())
        page._deferred_tag_writes.clear()
        self.assertFalse(page.has_pending_file_ops())

    def _drop(self, page):
        page.stop_workers()
        page.deleteLater()
        self.app.processEvents()

    def test_main_window_asks_every_loaded_page(self):
        from musicautomate.gui.main_window import MainWindow

        class _Page:
            def __init__(self, pending=None):
                if pending is not None:
                    self.has_pending_file_ops = lambda: pending

        win = MainWindow.__new__(MainWindow)
        win._pages = {0: _Page(), 1: _Page(False)}
        self.assertFalse(MainWindow.pending_file_ops(win))
        win._pages[2] = _Page(True)
        self.assertTrue(MainWindow.pending_file_ops(win))


class I18nParityTests(unittest.TestCase):
    def test_new_strings_have_english_mapping(self):
        from musicautomate.core.i18n import _EN
        for key in (
            "Nicht bestätigte Genres lassen sich hier bestätigen: Zeilen markieren und Enter drücken. "
            "Doppelklick spielt den Track.",
            "Genre bestätigen", "Erneut prüfen",
            "Alle Tracks erfüllen jetzt die Export-Kriterien. „Erneut prüfen“ startet den Export.",
            "Bestätigen gerade nicht möglich: ein Lauf oder ein Speichervorgang im Genre-Modul ändert "
            "noch Dateien. Bitte gleich noch einmal versuchen.",
            "Genre inzwischen geändert: {genre}",
            "{n} Bestätigungen abgebrochen – diese Genres sind nicht bestätigt.",
            "Genre konnte nicht bestätigt werden: {name} ({reason})",
            "Genre bestätigt: {name} -> {genre}",
            # 02.12.2026: Export startet von selbst
            "Alle Genres bestätigt – Export startet.",
            "Hier ist alles bestätigt. Noch offen: {n} von {total} Tracks ({criteria}) – "
            "im jeweiligen Modul nachholen, dann „Ausführen“.",
        ):
            self.assertIn(key, _EN, key)


if __name__ == "__main__":
    unittest.main()
