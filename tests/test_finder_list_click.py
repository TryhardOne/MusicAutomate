"""Extended Finder: Tracks der Playlist-Ansicht anklicken und von der Skip-
oder Fund-Liste nehmen (01.12.2026).

Anforderung: Im Extended Finder einen Track anklicken, der schon verarbeitet
wurde und auf der Skip- oder Nicht-gefunden-Liste steht, und ihn damit von
der jeweiligen Liste nehmen.

- core.skip_list.remove_list_id: entfernt alle Vorkommen einer ID atomar
  unter dem Lock und meldet, ob etwas entfernt wurde.
- PlaylistTiles/PlaylistTable: allgemeine Markierung (set_track_marks) und
  ein Klick-Signal (track_clicked) nur mit track_clicks=True — der
  Downloader bleibt unveraendert nicht anklickbar.
- FinderPage: Markierung nach dem Laden/Lauf, Menue aus dem frischen
  Listenstand, Entfernen mit Logzeile, Zaehler und Zustands-Reset.

Die Listen-Dateien liegen in jedem Test in einem tmp-Ordner
(mock.patch.object(skip_list, "NO_REPLACEMENT_FILE"/"FOUND_IDS_FILE", ...)).
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pathlib
import tempfile
import unittest
from unittest import mock

from musicautomate.core import skip_list

try:
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QAbstractItemView, QApplication, QMenu
    _QT_OK = True
except Exception:  # pragma: no cover
    _QT_OK = False


TRACKS = [
    {"id": "idA", "title": "Alpha - Extended Mix", "artist": "ArtistA", "duration_ms": 200_000, "cover_url": None},
    {"id": "idB", "title": "Beta", "artist": "ArtistB", "duration_ms": 180_000, "cover_url": None},
    {"id": "idA", "title": "Alpha - Extended Mix", "artist": "ArtistA", "duration_ms": 200_000, "cover_url": None},
    {"id": "idC", "title": "Gamma", "artist": "ArtistC", "duration_ms": 100_000, "cover_url": None},
    {"id": "", "title": "Local", "artist": "X", "duration_ms": 1000, "cover_url": None},
]


class _TmpLists:
    """Biegt beide Listen-Dateien auf einen tmp-Ordner (nie die echten)."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = pathlib.Path(tmp.name)
        self.skip_file = self.dir / "no_replacement_track_ids.txt"
        self.found_file = self.dir / "found_track_ids.txt"
        for name, path in (("NO_REPLACEMENT_FILE", self.skip_file), ("FOUND_IDS_FILE", self.found_file)):
            patcher = mock.patch.object(skip_list, name, path)
            patcher.start()
            self.addCleanup(patcher.stop)

    def write(self, path, lines):
        path.write_text("".join(line + "\n" for line in lines), encoding="utf-8")


# ---------------------------------------------------------------------------
# core.skip_list.remove_list_id
# ---------------------------------------------------------------------------

class RemoveListIdTests(_TmpLists, unittest.TestCase):
    def test_entfernt_alle_vorkommen_und_meldet_true(self):
        """Alle Vorkommen der ID fallen weg, die uebrigen Zeilen bleiben in
        ihrer Reihenfolge; keine .tmp-Datei bleibt liegen."""
        self.write(self.skip_file, ["a", "x", "b", "x", "c"])
        self.assertTrue(skip_list.remove_list_id("skip", "x"))
        self.assertEqual(self.skip_file.read_text(encoding="utf-8"), "a\nb\nc\n")
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), [self.skip_file.name])

    def test_nur_die_genannte_liste(self):
        """Die andere Liste bleibt unberuehrt."""
        self.write(self.skip_file, ["x"])
        self.write(self.found_file, ["x", "y"])
        self.assertTrue(skip_list.remove_list_id("found", "x"))
        self.assertEqual(self.skip_file.read_text(encoding="utf-8"), "x\n")
        self.assertEqual(skip_list.load_found_ids(), ["y"])

    def test_nicht_vorhanden_meldet_false_und_schreibt_nicht(self):
        """Fehlt die ID (oder die Datei), wird nichts geschrieben."""
        self.write(self.skip_file, ["a", "b"])
        with mock.patch.object(skip_list.os, "replace") as replace:
            self.assertFalse(skip_list.remove_list_id("skip", "x"))
            self.assertFalse(skip_list.remove_list_id("found", "x"))
            self.assertFalse(skip_list.remove_list_id("skip", ""))
        replace.assert_not_called()
        self.assertFalse(self.found_file.exists())
        self.assertEqual(self.skip_file.read_text(encoding="utf-8"), "a\nb\n")

    def test_schreibfehler_wird_gemeldet_und_aendert_nichts(self):
        """OSError beim Ersetzen geht an den Aufrufer, die Liste bleibt."""
        self.write(self.skip_file, ["a", "x"])
        with mock.patch.object(skip_list.os, "replace", side_effect=PermissionError("gesperrt")):
            with self.assertRaises(OSError):
                skip_list.remove_list_id("skip", "x")
        self.assertEqual(self.skip_file.read_text(encoding="utf-8"), "a\nx\n")
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), [self.skip_file.name])

    def test_unbekannter_key(self):
        """Ein unbekannter Listen-Schluessel ist ein KeyError."""
        with self.assertRaises(KeyError):
            skip_list.remove_list_id("nope", "x")

    def test_laeuft_unter_dem_lock(self):
        """Lesen und Schreiben passieren unter dem prozessweiten Lock."""
        self.write(self.skip_file, ["x"])
        seen = []
        real_replace = os.replace

        def spy(src, dst):
            # RLock: _is_owned() verraet, ob dieser Thread es haelt.
            seen.append(skip_list._LOCK._is_owned())
            real_replace(src, dst)
        with mock.patch.object(skip_list.os, "replace", spy):
            skip_list.remove_list_id("skip", "x")
        self.assertEqual(seen, [True])


# ---------------------------------------------------------------------------
# Widgets: Markierung + Klick-Signal
# ---------------------------------------------------------------------------

class _WidgetMixin:
    """Gemeinsame Tests fuer PlaylistTiles und PlaylistTable."""

    def make(self, **kwargs):
        raise NotImplementedError

    def pos_of(self, widget, n):
        raise NotImplementedError

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def build(self, **kwargs):
        widget = self.make(**kwargs)
        widget._pool.start = lambda runnable: None
        widget.resize(900, 700)
        widget.set_tracks(TRACKS)
        widget.show()
        QApplication.processEvents()

        def cleanup():
            widget.hide()
            widget.deleteLater()
            QApplication.processEvents()
        self.addCleanup(cleanup)
        return widget

    def clicks(self, widget):
        got = []
        widget.track_clicked.connect(lambda tid, pos: got.append((tid, pos)))
        return got

    def test_ohne_track_clicks_kein_signal_kein_handzeiger(self):
        """Default (Downloader): ein Klick sendet nichts, kein Hand-Zeiger,
        auch wenn eine Markierung gesetzt waere."""
        widget = self.build()
        widget.set_track_marks({"idA": ("Skip-Liste", "tip")})
        got = self.clicks(widget)
        QTest.mouseClick(widget.viewport(), Qt.MouseButton.LeftButton, pos=self.pos_of(widget, 0))
        widget._update_hover_cursor(self.pos_of(widget, 0))
        self.assertEqual(got, [])
        self.assertNotEqual(widget.viewport().cursor().shape(), Qt.CursorShape.PointingHandCursor)
        self.assertEqual(widget.selectionMode(), QAbstractItemView.SelectionMode.NoSelection)

    def test_links_und_rechtsklick_senden_die_track_id(self):
        """track_clicks=True: Links- und Rechtsklick auf einen Track mit ID
        senden (ID, globale Mausposition); Track ohne ID sendet nichts."""
        widget = self.build(track_clicks=True)
        got = self.clicks(widget)
        QTest.mouseClick(widget.viewport(), Qt.MouseButton.LeftButton, pos=self.pos_of(widget, 1))
        QTest.mouseClick(widget.viewport(), Qt.MouseButton.RightButton, pos=self.pos_of(widget, 3))
        QTest.mouseClick(widget.viewport(), Qt.MouseButton.LeftButton, pos=self.pos_of(widget, 4))
        self.assertEqual([tid for tid, _ in got], ["idB", "idC"])
        self.assertIsInstance(got[0][1], QPoint)
        # Keine Auswahl-Hervorhebung, kein Fokus.
        self.assertEqual(widget.selectionMode(), QAbstractItemView.SelectionMode.NoSelection)
        self.assertEqual(widget.focusPolicy(), Qt.FocusPolicy.NoFocus)
        self.assertEqual(widget.selectedItems(), [])

    def test_handzeiger_nur_ueber_markierten_tracks(self):
        """Hand-Mauszeiger ueber markierten Tracks, sonst nicht."""
        widget = self.build(track_clicks=True)
        widget.set_track_marks({"idA": ("Skip-Liste", "tip")})
        widget._update_hover_cursor(self.pos_of(widget, 2))
        self.assertEqual(widget.viewport().cursor().shape(), Qt.CursorShape.PointingHandCursor)
        widget._update_hover_cursor(self.pos_of(widget, 1))
        self.assertNotEqual(widget.viewport().cursor().shape(), Qt.CursorShape.PointingHandCursor)

    def test_handzeiger_folgt_der_markierung_ohne_mausbewegung(self):
        """Gegenpruefung 01.12.2026 (finder_page.py:520): nach dem
        Entfernen blieb der Hand-Zeiger ueber dem Track stehen, bis sich die
        Maus bewegte — set_track_marks bestimmte den Zeiger nicht neu."""
        widget = self.build(track_clicks=True)
        widget._hover_pos = lambda: self.pos_of(widget, 2)     # Maus steht ueber idA
        widget.set_track_marks({"idA": ("Skip-Liste", "tip")})
        self.assertEqual(widget.viewport().cursor().shape(), Qt.CursorShape.PointingHandCursor)
        widget.set_track_marks({})
        self.assertNotEqual(widget.viewport().cursor().shape(), Qt.CursorShape.PointingHandCursor)

    def test_ohne_track_clicks_bleibt_der_zeiger_auch_beim_markieren(self):
        """Waechter (Downloader-Seite): ohne track_clicks aendert
        set_track_marks den Zeiger nie."""
        widget = self.build()
        widget._hover_pos = lambda: self.pos_of(widget, 2)
        widget.set_track_marks({"idA": ("Skip-Liste", "tip")})
        self.assertNotEqual(widget.viewport().cursor().shape(), Qt.CursorShape.PointingHandCursor)

    def test_markierung_setzen_und_wegnehmen(self):
        """set_track_marks markiert alle Vorkommen der ID; ein neuer Aufruf
        ersetzt die Markierung komplett."""
        widget = self.build(track_clicks=True)
        widget.set_track_marks({"idA": ("Skip-Liste", "Auf der Skip-Liste"), "idX": ("F", "f")})
        self.assertEqual(widget.track_mark("idA"), ("Skip-Liste", "Auf der Skip-Liste"))
        self.assertIsNone(widget.track_mark("idB"))
        self.assertIn("Auf der Skip-Liste", self.tooltip(widget, 0))
        self.assertIn("Auf der Skip-Liste", self.tooltip(widget, 2))
        self.assertNotIn("Auf der Skip-Liste", self.tooltip(widget, 1))
        widget.set_track_marks({})
        self.assertIsNone(widget.track_mark("idA"))
        self.assertNotIn("Auf der Skip-Liste", self.tooltip(widget, 0))

    def test_markierung_stoert_die_lauf_zustaende_nicht(self):
        """set_track_state/finish_active/override=False verhalten sich mit
        Markierung wie ohne; die Markierung bleibt dabei stehen."""
        widget = self.build(track_clicks=True)
        widget.set_track_marks({"idA": ("Skip-Liste", "tip"), "idB": ("Fund-Liste", "tip2")})
        self.assertEqual(widget.set_track_state("idA", "active", "Läuft"), 2)
        self.assertEqual(widget.track_state("idA"), "active")
        widget.set_track_state("idB", "bad", "Kein Ersatz")
        self.assertEqual(widget.set_track_state("idB", "done", "Entfernt", override=False), 0)
        self.assertEqual(widget.track_state("idB"), "bad")
        self.assertEqual(widget.finish_active("warn", "Abgebrochen"), 2)
        self.assertEqual(widget.track_state("idA"), "warn")
        self.assertEqual(widget.track_mark("idA"), ("Skip-Liste", "tip"))
        widget.set_track_state("idA", "")
        self.assertEqual(widget.track_state("idA"), "")
        self.assertEqual(widget.track_mark("idA"), ("Skip-Liste", "tip"))

    def test_neu_befuellt_vergisst_markierung(self):
        """set_tracks/clear_tracks: alte Markierungen gelten nicht weiter."""
        widget = self.build(track_clicks=True)
        widget.set_track_marks({"idA": ("Skip-Liste", "tip")})
        widget.clear_tracks()
        widget.set_tracks(TRACKS)
        self.assertIsNone(widget.track_mark("idA"))


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class TilesMarkTests(_WidgetMixin, unittest.TestCase):
    def make(self, **kwargs):
        from musicautomate.gui.widgets.beatport_widgets import PlaylistTiles
        return PlaylistTiles(**kwargs)

    def pos_of(self, widget, n):
        return widget.visualItemRect(widget.item(n)).center()

    def tooltip(self, widget, n):
        return widget.item(n).toolTip()

    def test_badge_nur_ohne_lauf_ergebnis(self):
        """Die Kachel zeigt das Listen-Badge, solange kein Lauf-Badge da ist;
        ein Lauf-Ergebnis hat Vorrang, nach dem Reset kommt es zurueck."""
        from musicautomate.gui.widgets.beatport_widgets import tile_badge
        widget = self.build(track_clicks=True)
        widget.set_track_marks({"idA": ("Skip-Liste", "tip")})
        self.assertEqual(tile_badge(widget.indexFromItem(widget.item(0)))[0], "Skip-Liste")
        self.assertEqual(tile_badge(widget.indexFromItem(widget.item(1)))[0], "")
        widget.set_track_state("idA", "bad", "Kein Ersatz")
        self.assertEqual(tile_badge(widget.indexFromItem(widget.item(0)))[0], "Kein Ersatz")
        widget.set_track_state("idA", "")
        self.assertEqual(tile_badge(widget.indexFromItem(widget.item(0)))[0], "Skip-Liste")

    def test_tooltip_behaelt_artist_und_titel(self):
        """Der bisherige Tooltip (Artist - Titel) bleibt, die Markierung kommt
        als eigene Zeile dazu und geht wieder."""
        widget = self.build(track_clicks=True)
        base = widget.item(0).toolTip()
        widget.set_track_marks({"idA": ("Skip-Liste", "tip")})
        self.assertEqual(widget.item(0).toolTip(), base + "\ntip")
        widget.set_track_marks({})
        self.assertEqual(widget.item(0).toolTip(), base)

    def test_eingefuegte_kachel_ohne_alte_markierung(self):
        """insert_track: die neue Kachel traegt die Markierung ihrer ID."""
        widget = self.build(track_clicks=True)
        widget.set_track_marks({"idN": ("Fund-Liste", "tip")})
        index = widget.insert_track("idB", {"id": "idN", "title": "N", "artist": "Y"})
        self.assertEqual(widget.track_mark("idN"), ("Fund-Liste", "tip"))
        self.assertEqual(widget.item(index).toolTip().splitlines()[-1], "tip")


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class TableMarkTests(_WidgetMixin, unittest.TestCase):
    def make(self, **kwargs):
        from musicautomate.gui.widgets.playlist_table import PlaylistTable
        return PlaylistTable(selectable=False, **kwargs)

    def pos_of(self, widget, n):
        row = widget.row_for_key(n)
        return widget.visualItemRect(widget.item(row, widget.COL_ARTIST)).center()

    def tooltip(self, widget, n):
        row = widget.row_for_key(n)
        return widget.item(row, widget.COL_ARTIST).toolTip()

    def test_titel_tooltip_behaelt_lauf_label(self):
        """Die Titel-Zelle zeigt weiter das Lauf-Label, die Markierung kommt
        als eigene Zeile dazu."""
        widget = self.build(track_clicks=True)
        widget.set_track_state("idA", "bad", "Kein Ersatz")
        widget.set_track_marks({"idA": ("Skip-Liste", "tip")})
        row = widget.row_for_key(0)
        self.assertEqual(widget.item(row, widget.COL_TITLE).toolTip(), "Kein Ersatz\ntip")
        widget.set_track_state("idA", "")
        self.assertEqual(widget.item(row, widget.COL_TITLE).toolTip(), "tip")
        widget.set_track_marks({})
        self.assertEqual(widget.item(row, widget.COL_TITLE).toolTip(), "")


# ---------------------------------------------------------------------------
# FinderPage
# ---------------------------------------------------------------------------

@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class _PageBase(_TmpLists):
    page_path = "musicautomate.gui.pages.finder_page.FinderPage"

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def make_page(self, tracks=TRACKS):
        module, name = self.page_path.rsplit(".", 1)
        page_cls = getattr(__import__(module, fromlist=[name]), name)
        page = page_cls()
        page._playlist_table._pool.start = lambda runnable: None
        self.logs = []
        page.log_signal.connect(lambda mod, msg, level, track: self.logs.append((msg, level)))

        def cleanup():
            page.stop_workers()
            page.deleteLater()
            QApplication.processEvents()
        self.addCleanup(cleanup)
        with mock.patch("musicautomate.gui.pages.spotify_page.AppLogger") as logger:
            logger.return_value.announce_tracks = lambda names: None
            page._on_playlist_loaded(tracks)
        return page


class FinderPageMarkTests(_PageBase, unittest.TestCase):
    def test_finder_widget_ist_anklickbar_und_verbunden(self):
        """Die Finder-Ansicht hat track_clicks an, das Signal fuehrt zum
        Klick-Handler der Seite."""
        page = self.make_page()
        widget = page._playlist_table
        self.assertTrue(widget.track_clicks)
        with mock.patch.object(page, "_exec_menu") as exec_:
            self.write(self.skip_file, ["idB"])
            widget.track_clicked.emit("idB", QPoint(5, 5))
        exec_.assert_called_once()

    def test_vorschau_markiert_tracks_der_listen(self):
        """Nach dem Laden der Playlist sind Tracks beider Listen markiert."""
        self.write(self.skip_file, ["idA"])
        self.write(self.found_file, ["idC", "fremd"])
        page = self.make_page()
        widget = page._playlist_table
        self.assertEqual(widget.track_mark("idA")[0], "Skip-Liste")
        self.assertIn("Auf der Skip-Liste – klicken zum Entfernen", widget.track_mark("idA")[1])
        self.assertEqual(widget.track_mark("idC")[0], "Fund-Liste")
        self.assertIn("Auf der Fund-Liste – klicken zum Entfernen", widget.track_mark("idC")[1])
        self.assertIsNone(widget.track_mark("idB"))

    def test_beide_listen(self):
        """Steht ein Track auf beiden Listen, nennt die Markierung beide."""
        self.write(self.skip_file, ["idB"])
        self.write(self.found_file, ["idB"])
        page = self.make_page()
        badge, tip = page._playlist_table.track_mark("idB")
        self.assertIn("Skip", badge)
        self.assertIn("Fund", badge)
        self.assertIn("Skip-Liste", tip)
        self.assertIn("Fund-Liste", tip)

    def test_lauf_ende_markiert_neu_gesetzte_tracks(self):
        """Tracks, die der Lauf neu auf eine Liste gesetzt hat, sind nach dem
        Lauf markiert."""
        page = self.make_page()
        self.assertIsNone(page._playlist_table.track_mark("idB"))
        skip_list.append_skip_id("idB")
        page._worker = mock.Mock(_is_cancelled=lambda: False, isRunning=lambda: False)
        page._on_finished({"total": 4, "found": 0})
        self.assertEqual(page._playlist_table.track_mark("idB")[0], "Skip-Liste")


class FinderPageMenuTests(_PageBase, unittest.TestCase):
    def texts(self, menu):
        return [a.text() for a in menu.actions()]

    def test_menue_nur_mit_zutreffenden_eintraegen(self):
        """Das Menue hat genau die Eintraege der Listen, auf denen der Track
        steht."""
        self.write(self.skip_file, ["idA", "idB"])
        self.write(self.found_file, ["idB"])
        page = self.make_page()
        self.assertEqual(self.texts(page._build_list_menu("idA")), ["Von der Skip-Liste entfernen"])
        self.assertEqual(self.texts(page._build_list_menu("idB")),
                         ["Von der Skip-Liste entfernen", "Von der Fund-Liste entfernen"])
        self.assertIsNone(page._build_list_menu("idC"))
        self.assertIsNone(page._build_list_menu(""))

    def test_menue_liest_frisch(self):
        """Entscheidend ist der Dateistand beim Klick, nicht die Markierung."""
        self.write(self.skip_file, ["idA"])
        page = self.make_page()
        self.write(self.skip_file, [])
        self.write(self.found_file, ["idB"])
        self.assertIsNone(page._build_list_menu("idA"))
        self.assertEqual(self.texts(page._build_list_menu("idB")), ["Von der Fund-Liste entfernen"])

    def test_klick_ohne_liste_tut_nichts(self):
        """Klick auf einen Track ohne Liste: kein Menue, keine Aenderung."""
        page = self.make_page()
        with mock.patch.object(page, "_exec_menu") as exec_:
            page._on_list_track_clicked("idB", QPoint(1, 1))
            page._on_list_track_clicked("", QPoint(1, 1))
        exec_.assert_not_called()
        self.assertEqual(self.logs, [])

    def test_klick_allein_entfernt_nichts(self):
        """Ein Klick oeffnet das Menue — ohne Auswahl bleibt die Liste."""
        self.write(self.skip_file, ["idA"])
        page = self.make_page()
        with mock.patch.object(page, "_exec_menu") as exec_:
            page._on_list_track_clicked("idA", QPoint(3, 4))
        exec_.assert_called_once()
        menu, pos = exec_.call_args.args
        self.assertIsInstance(menu, QMenu)
        self.assertEqual(pos, QPoint(3, 4))
        self.assertEqual(skip_list.load_skip_ids(), ["idA"])

    def test_menue_auswahl_entfernt(self):
        """Die Menue-Aktion nimmt die ID aus genau dieser Liste."""
        self.write(self.skip_file, ["idA"])
        self.write(self.found_file, ["idA"])
        page = self.make_page()
        menu = page._build_list_menu("idA")
        menu.actions()[1].trigger()
        self.assertEqual(skip_list.load_found_ids(), [])
        self.assertEqual(skip_list.load_skip_ids(), ["idA"])


class FinderPageRemoveTests(_PageBase, unittest.TestCase):
    def test_entfernen_ohne_lauf(self):
        """Ohne Lauf: ID raus, Markierung an allen Kacheln weg, Zustand
        zurueck auf unberuehrt, Zaehler neu, Logzeile mit Artist und Titel."""
        self.write(self.skip_file, ["idA", "x1"])
        self.write(self.found_file, ["f1"])
        page = self.make_page()
        widget = page._playlist_table
        widget.set_track_state("idA", "bad", "Kein Ersatz")
        self.assertTrue(page._remove_from_list("idA", "skip"))
        self.assertEqual(skip_list.load_skip_ids(), ["x1"])
        self.assertIsNone(widget.track_mark("idA"))
        self.assertEqual(widget.track_state("idA"), "")
        self.assertIn("Übersprungen: 1 · Funde: 1", page._skip_label.text())
        msg = self.logs[-1][0]
        self.assertIn("ArtistA", msg)
        self.assertIn("Alpha", msg)
        self.assertIn("Skip-Liste", msg)
        self.assertIn("nächsten Lauf wieder gesucht", msg)

    def test_andere_liste_bleibt_markiert(self):
        """Steht der Track noch auf der anderen Liste, bleibt deren Markierung."""
        self.write(self.skip_file, ["idA"])
        self.write(self.found_file, ["idA"])
        page = self.make_page()
        page._remove_from_list("idA", "skip")
        self.assertEqual(page._playlist_table.track_mark("idA")[0], "Fund-Liste")

    def test_entfernen_waehrend_eines_laufs(self):
        """Waehrend eines Laufs bleibt der Lauf-Zustand; die Logzeile sagt,
        dass es ab dem naechsten Lauf wirkt."""
        self.write(self.skip_file, ["idA"])
        page = self.make_page()
        widget = page._playlist_table
        widget.set_track_state("idA", "bad", "Kein Ersatz")
        page._worker = mock.Mock(isRunning=lambda: True)
        self.assertTrue(page._remove_from_list("idA", "skip"))
        page._worker = None
        self.assertEqual(widget.track_state("idA"), "bad")
        self.assertIsNone(widget.track_mark("idA"))
        self.assertEqual(skip_list.load_skip_ids(), [])
        self.assertIn("ab dem nächsten Lauf", self.logs[-1][0])

    def test_schreibfehler_aendert_nichts_und_meldet(self):
        """OSError: Liste, Markierung und Zustand bleiben; das Log meldet."""
        self.write(self.skip_file, ["idA"])
        page = self.make_page()
        widget = page._playlist_table
        widget.set_track_state("idA", "bad", "Kein Ersatz")
        with mock.patch.object(skip_list.os, "replace", side_effect=PermissionError("gesperrt")):
            self.assertFalse(page._remove_from_list("idA", "skip"))
        self.assertEqual(skip_list.load_skip_ids(), ["idA"])
        self.assertEqual(widget.track_mark("idA")[0], "Skip-Liste")
        self.assertEqual(widget.track_state("idA"), "bad")
        msg, level = self.logs[-1]
        self.assertIn("gesperrt", msg)
        self.assertIn("ArtistA", msg)

    def test_schon_entfernt_meldet_und_gleicht_ab(self):
        """Stand die ID inzwischen nicht mehr auf der Liste: Hinweis im Log,
        die veraltete Markierung verschwindet."""
        self.write(self.skip_file, ["idA"])
        page = self.make_page()
        self.write(self.skip_file, [])
        self.assertFalse(page._remove_from_list("idA", "skip"))
        self.assertIsNone(page._playlist_table.track_mark("idA"))
        self.assertIn("ArtistA", self.logs[-1][0])


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class DownloadPageUnchangedTests(_PageBase, unittest.TestCase):
    page_path = "musicautomate.gui.pages.download_page.DownloadPage"

    def test_downloader_bleibt_nicht_anklickbar(self):
        """Downloader: keine Klicks, keine Markierung, auch wenn der Track auf
        einer Liste steht."""
        self.write(self.skip_file, ["idA"])
        page = self.make_page()
        widget = page._playlist_table
        self.assertFalse(widget.track_clicks)
        self.assertIsNone(widget.track_mark("idA"))
        self.assertFalse(widget.viewport().hasMouseTracking())


if __name__ == "__main__":
    unittest.main()
