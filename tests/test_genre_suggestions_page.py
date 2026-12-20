"""Genre-Seite: Abstimmung und Vorschlaege (15.12.2026).

Die Erkennung setzt ein Genre nur noch selbst, wenn Beatport und eine zweite
Quelle sich einig sind (Quelle-Spalte 'Abgestimmt'); sonst bekommt die Datei
bis zu drei Vorschlaege in MUSICAUTOMATE_GENRE_SUGGEST, der Genre-Tag behaelt
den Platzhalter. Die Tabelle zeigt in der Genre-Zelle den besten Vorschlag,
die Quelle-Spalte 'Vorschlag'. Beim Oeffnen klappt die Liste der Alternativen
auf; Enter ohne Auswahl bestaetigt den angezeigten Vorschlag (Quelle
'manual'), Pfeil + Enter nimmt eine Alternative, Tab nimmt nie blind eine
andere. Vorschlaege zaehlen als offen (Sprung, Zaehler) und nie als benutztes
Genre in der Vervollstaendigung.

Lauf: python -X utf8 -m pytest tests/test_genre_suggestions_page.py -q -p no:cacheprovider
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import mutagen.id3

from musicautomate.core.genre_detector import GenreDetector

try:
    from PySide6.QtCore import QObject, Qt, Signal
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QAbstractItemView, QApplication, QLineEdit
    _QT_OK = True
except Exception:
    _QT_OK = False


class _FakePool:
    """Faengt QThreadPool.start(task) ab, statt wirklich zu schreiben."""

    def __init__(self):
        self.tasks = []

    def start(self, task):
        self.tasks.append(task)


def _mp3(dirpath: Path, name: str) -> Path:
    p = dirpath / name
    p.write_bytes(b"")
    return p


def _entry(target, alt, asked=("beatport", "library", "spotify")):
    return {"v": 1, "for": target, "alt": list(alt), "asked": sorted(asked)}


def _tags(p: Path):
    return mutagen.id3.ID3(str(p))


# Payload-Zeilen: (Datei, Genre-Tag, Artist, bestaetigte Quelle, Vorschlaege).
SUGGEST = ("CONFLICT", None, ("Hard Techno", "Hardcore", "Hard Dance"))
SUGGEST_B = ("CONFLICT", None, ("Hardcore", "Hard Techno"))
SUGGEST_ONE = ("CONFLICT", None, ("Techno",))
OPEN = ("House", None, ())
NONE = (None, None, ())
MANUAL = ("Techno", "manual", ())
AGREED = ("Hardstyle", "beatport+library", ())
LASTFM = ("Trance", "lastfm", ())


def _rows(*kinds):
    return [(f"{i:02d}.mp3", genre, f"Artist {i}", source, tuple(alt))
            for i, (genre, source, alt) in enumerate(kinds)]


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class _PageBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def make(self, *kinds, show=True):
        from musicautomate.gui.pages.genre_page import GenrePage
        # Bestaetigte Genres nicht in die (sitzungsweite) Genre-Liste der
        # Test-Config schreiben — sonst tauchen sie in anderen Testdateien
        # als Vorschlaege auf.
        add_patch = patch("musicautomate.gui.pages.genre_page.add_genre", return_value=False)
        add_patch.start()
        self.addCleanup(add_patch.stop)
        page = GenrePage()
        page._genres = []
        page._populate_from_payload(_rows(*kinds))
        page._threadpool = _FakePool()
        page._log = lambda msg: None
        patcher = patch.object(page, "_open_file")
        patcher.start()
        self.addCleanup(patcher.stop)
        if show:
            page.resize(900, 500)
            page.show()
            page.activateWindow()
            self.app.processEvents()

        def cleanup():
            page.hide()
            page.deleteLater()
            self.app.processEvents()
        self.addCleanup(cleanup)
        return page

    # -- Helfer -------------------------------------------------------------

    def settle(self):
        for _ in range(4):
            self.app.processEvents()

    def open_editor(self, page, row, col=2):
        page._table.setCurrentCell(row, col)
        page._table.editItem(page._table.item(row, col))
        self.settle()
        editors = [e for e in page._table.findChildren(QLineEdit) if e.isVisible()]
        self.assertEqual(len(editors), 1, "Editor wurde nicht geoeffnet")
        return editors[0]

    def popup(self, editor):
        completer = editor.completer()
        self.assertIsNotNone(completer)
        return completer.popup()

    def popup_items(self, editor):
        popup = self.popup(editor)
        if not popup.isVisible():
            return []
        model = popup.model()
        return [model.index(r, 0).data() for r in range(model.rowCount())]

    def key(self, editor, key):
        """Taste dorthin, wo Qt sie hinschickt: ans offene Popup, sonst an den Editor."""
        popup = self.popup(editor)
        QTest.keyClick(popup if popup.isVisible() else editor, key)
        self.settle()

    def writes(self, page):
        return [(t._row, t._value) for t in page._threadpool.tasks if t._kind == "genre"]

    def editing(self, page):
        return page._table.state() == QAbstractItemView.State.EditingState

    def genres(self, page):
        return [page._table.item(r, 2).text() for r in range(page._table.rowCount())]

    def sources(self, page):
        return [page._table.item(r, 3).text() for r in range(page._table.rowCount())]


class AnzeigeTests(_PageBase):
    def test_vorschlagszeile_zeigt_besten_vorschlag_und_quelle(self):
        page = self.make(SUGGEST, OPEN, NONE, MANUAL, AGREED, LASTFM, show=False)
        self.assertEqual(self.genres(page),
                         ["Hard Techno", "House", "?", "Techno", "Hardstyle", "Trance"])
        self.assertEqual(self.sources(page),
                         ["Vorschlag", "vorbelegt", "—", "manual", "Abgestimmt", "Last.fm"])
        tip = page._table.item(0, 2).toolTip()
        for genre in ("Hard Techno", "Hardcore", "Hard Dance"):
            self.assertIn(genre, tip)
        self.assertNotEqual(page._table.item(0, 3).toolTip(), "")

    def test_abgestimmt_nennt_die_quellen_im_tooltip(self):
        page = self.make(AGREED, ("Hardcore", "beatport+library+spotify", ()), show=False)
        self.assertIn("Beatport", page._table.item(0, 3).toolTip())
        self.assertIn("Library", page._table.item(0, 3).toolTip())
        tip = page._table.item(1, 3).toolTip()
        for name in ("Beatport", "Library", "Spotify"):
            self.assertIn(name, tip)

    def test_quelle_spalte_kanonisch(self):
        from musicautomate.gui.pages.genre_page import GenrePage
        cases = [
            (("Hardcore", "beatport+library", ()), "Abgestimmt"),
            (("Hardcore", "beatport+spotify", ()), "Abgestimmt"),
            (("Hardcore", "beatport+library+spotify", ()), "Abgestimmt"),
            (("CONFLICT", None, ("Hardcore",)), "Vorschlag"),
            (("Dance / Pop", None, ("House",)), "Vorschlag"),
            # bestaetigt schlaegt einen (veralteten) Vorschlag
            (("House", "manual", ("Techno",)), "manual"),
            (("CONFLICT", None, ()), "vorbelegt"),
            (("UNUSUAL", None, ()), "vorbelegt"),
        ]
        for (genre, source, alt), expected in cases:
            with self.subTest(genre=genre, source=source, alt=alt):
                self.assertEqual(GenrePage.source_cell_text(genre, source, alt), expected)

    def test_vorschlagszeile_nennt_das_echte_genre_der_datei(self):
        # 'Dance / Pop' taugt nicht als Ordner, steht aber in der Datei: wer
        # Enter drueckt oder leert, soll sehen, was er ersetzt.
        page = self.make(("Dance / Pop", None, ("House", "Techno")), SUGGEST, show=False)
        self.assertIn("Dance / Pop", page._table.item(0, 3).toolTip())
        self.assertNotIn("CONFLICT", page._table.item(1, 3).toolTip())
        from musicautomate.gui.pages.genre_page import GenrePage
        plain = GenrePage._source_tooltip("Vorschlag", None)
        for placeholder in ("?", "Unknown", "UNUSUAL", "CONFLICT"):
            with self.subTest(genre=placeholder):
                self.assertEqual(GenrePage._source_tooltip("Vorschlag", placeholder), plain)

    def test_badges_fuer_neue_quellen(self):
        from musicautomate.gui.widgets.beatport_widgets import GENRE_SOURCE_BADGES, classify_badge
        self.assertEqual(classify_badge("Abgestimmt", GENRE_SOURCE_BADGES), ("Abgestimmt", "ok"))
        label, variant = classify_badge("Vorschlag", GENRE_SOURCE_BADGES)
        self.assertEqual(label, "Vorschlag")
        # eigene Farbe: weder 'vorbelegt' (warn) noch bestaetigt (ok) noch fehlt (bad)
        self.assertNotIn(variant, ("ok", "warn", "bad", "neutral"))
        for raw in ("beatport+library", "beatport+spotify", "beatport+library+spotify"):
            self.assertEqual(classify_badge(raw, GENRE_SOURCE_BADGES), ("Abgestimmt", "ok"))
        self.assertEqual(classify_badge("suggest", GENRE_SOURCE_BADGES)[0], "Vorschlag")

    def test_kopftext_nennt_die_neuen_quellen(self):
        from musicautomate.core import i18n
        old = i18n.get_language()
        try:
            i18n.set_language("de")
            page = self.make(show=False)
            subtitle = page._hero.findChildren(type(page._status))
            texts = " ".join(lbl.text() for lbl in subtitle)
            self.assertIn("Genre aus Beatport, Spotify, deiner Library und Klang-Modell", texts)
            self.assertNotIn("Last.fm", texts)
        finally:
            i18n.set_language(old)

    def test_zaehler_zaehlt_vorschlaege_als_offen(self):
        page = self.make(SUGGEST, SUGGEST_B, OPEN, MANUAL, AGREED, show=False)
        text = page._status.text()
        self.assertIn("1 vorbelegt", text)
        self.assertIn("2 mit Vorschlag", text)
        page._tag_writes_in_flight = 1
        page._on_tag_written(0, True, "Hard Techno", str(page._file_paths[0]), "genre")
        self.assertIn("1 mit Vorschlag", page._status.text())

    def test_vierer_payload_bleibt_gueltig(self):
        from musicautomate.gui.pages.genre_page import GenrePage
        page = GenrePage()
        self.addCleanup(page.deleteLater)
        page._populate_from_payload([("a.mp3", "House", "A", None)])
        self.assertEqual(self.sources(page), ["vorbelegt"])
        self.assertTrue(page._payload_matches_table([("a.mp3", "House", "A", None)]))
        self.assertTrue(page._payload_matches_table([("a.mp3", "House", "A", None, ())]))


class NeustartTests(_PageBase):
    """Der Vorschlag steht in der Datei: nach einem Neustart (frischer Scan)
    sieht die Tabelle genauso aus — gelesen im SELBEN Dateizugriff wie Genre,
    Artist und Marker (Cloud-Laufwerk: eine Oeffnung je Datei)."""

    def _files(self, tmp: Path):
        d = GenreDetector.bare()
        p1 = _mp3(tmp, "A - One.mp3")
        self.assertTrue(d._write_genre_tag(p1, "CONFLICT", suggest=_entry("CONFLICT", ["Hard Techno", "Hardcore"])))
        self.assertTrue(d._write_artist_tag(p1, "A"))
        p2 = _mp3(tmp, "B - Two.mp3")
        self.assertTrue(d._write_genre_tag(p2, "Hardcore", source="beatport+library"))
        self.assertTrue(d._write_artist_tag(p2, "B"))
        # veralteter Vorschlag: 'for' passt nicht mehr zum Genre-Tag (in Serato geaendert)
        p3 = _mp3(tmp, "C - Three.mp3")
        self.assertTrue(d._write_genre_tag(p3, "House", suggest=_entry("CONFLICT", ["Techno"])))
        self.assertTrue(d._write_artist_tag(p3, "C"))
        return p1, p2, p3

    def _scan(self, page, tmp):
        with patch("musicautomate.gui.pages.genre_page.Config", return_value={"music_dir": str(tmp)}):
            scan = page._discovery_scan_fn()
        return scan(lambda: False)

    def test_scan_liefert_vorschlaege_und_neustart_zeigt_dasselbe(self):
        from musicautomate.gui.pages.genre_page import GenrePage
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            p1, p2, p3 = self._files(tmp)
            page = GenrePage()
            self.addCleanup(page.deleteLater)
            payload = self._scan(page, tmp)
            self.assertEqual(payload, [
                (str(p1), "CONFLICT", "A", None, ("Hard Techno", "Hardcore")),
                (str(p2), "Hardcore", "B", "beatport+library", ()),
                (str(p3), "House", "C", None, ()),
            ])
            page._populate_from_payload(payload)
            first = (self.genres(page), self.sources(page))
            self.assertEqual(first, (["Hard Techno", "Hardcore", "House"],
                                     ["Vorschlag", "Abgestimmt", "vorbelegt"]))
            # "Neustart": neue Seite, neuer Scan derselben Dateien
            page2 = GenrePage()
            self.addCleanup(page2.deleteLater)
            page2._populate_from_payload(self._scan(page2, tmp))
            self.assertEqual((self.genres(page2), self.sources(page2)), first)
            # und ein Rescan ohne Aenderung baut die Tabelle nicht neu
            self.assertTrue(page2._payload_matches_table(self._scan(page2, tmp)))

    def test_scan_oeffnet_jede_datei_nur_einmal(self):
        from musicautomate.gui.pages.genre_page import GenrePage
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            self._files(tmp)
            page = GenrePage()
            self.addCleanup(page.deleteLater)
            real = mutagen.id3.ID3
            calls = []

            def counting(*args, **kwargs):
                calls.append(args[0] if args else None)
                return real(*args, **kwargs)

            with patch.object(mutagen.id3, "ID3", side_effect=counting):
                payload = self._scan(page, tmp)
            self.assertEqual(len(payload), 3)
            self.assertEqual(len(calls), 3, calls)

    def test_rescan_mit_anderen_vorschlaegen_baut_neu(self):
        page = self.make(SUGGEST, show=False)
        same = _rows(SUGGEST)
        self.assertTrue(page._payload_matches_table(same))
        other = _rows(("CONFLICT", None, ("Hard Techno", "Uptempo")))
        self.assertFalse(page._payload_matches_table(other))


class BestaetigenTests(_PageBase):
    def test_alternativen_klappen_beim_oeffnen_auf(self):
        page = self.make(SUGGEST, OPEN)
        editor = self.open_editor(page, 0)
        self.assertEqual(editor.text(), "Hard Techno")
        self.assertEqual(self.popup_items(editor), ["Hardcore", "Hard Dance"])

    def test_ohne_alternativen_kein_aufklappen(self):
        page = self.make(SUGGEST_ONE, OPEN)
        editor = self.open_editor(page, 0)
        self.assertEqual(editor.text(), "Techno")
        self.assertFalse(self.popup(editor).isVisible())
        page._close_open_editor()
        self.settle()
        editor2 = self.open_editor(page, 1)
        self.assertFalse(self.popup(editor2).isVisible(), "normale Zeile: kein Popup vor dem Tippen")

    def test_enter_ohne_aenderung_schreibt_den_vorschlag_als_manual(self):
        page = self.make(SUGGEST, OPEN)
        editor = self.open_editor(page, 0)
        self.key(editor, Qt.Key.Key_Return)
        self.assertEqual(self.writes(page), [(0, "Hard Techno")])
        # erst nach erfolgreichem Write 'manual'
        self.assertEqual(self.sources(page)[0], "Vorschlag")
        task = page._threadpool.tasks[0]
        page._on_tag_written(task._row, True, task._value, task._filepath, "genre")
        self.assertEqual(self.sources(page)[0], "manual")
        self.assertEqual(self.genres(page)[0], "Hard Techno")
        # Zeile ist kein Vorschlag mehr: Rescan mit Marker passt ohne Neubau
        self.assertTrue(page._payload_matches_table(
            [("00.mp3", "Hard Techno", "Artist 0", "manual", ()), ("01.mp3", "House", "Artist 1", None, ())]))

    def test_tag_write_schreibt_manual_und_entfernt_vorschlag(self):
        from musicautomate.gui.pages.genre_page import _TagWriteSignals, _TagWriteTask
        with tempfile.TemporaryDirectory() as tmp:
            p = _mp3(Path(tmp), "A - One.mp3")
            d = GenreDetector.bare()
            self.assertTrue(d._write_genre_tag(p, "CONFLICT", suggest=_entry("CONFLICT", ["Hard Techno", "Hardcore"])))
            signals = _TagWriteSignals()
            try:
                _TagWriteTask(0, str(p), "Hard Techno", "genre", signals).run()
            finally:
                signals.deleteLater()
            tags = _tags(p)
            self.assertEqual(tags["TCON"].text[0], "Hard Techno")
            self.assertEqual(str(tags["TXXX:MUSICAUTOMATE_GENRE"].text[0]), "1:manual:Hard Techno")
            self.assertNotIn("TXXX:MUSICAUTOMATE_GENRE_SUGGEST", tags)
            self.assertEqual(GenreDetector.read_suggestions(p), ())

    def test_pfeil_und_enter_nimmt_die_alternative(self):
        page = self.make(SUGGEST, OPEN)
        editor = self.open_editor(page, 0)
        self.key(editor, Qt.Key.Key_Down)
        self.assertEqual(editor.text(), "Hardcore")
        self.key(editor, Qt.Key.Key_Return)
        self.assertEqual(self.genres(page)[0], "Hardcore")
        self.assertEqual(self.writes(page), [(0, "Hardcore")])

    def test_tab_nimmt_keine_alternative(self):
        page = self.make(SUGGEST, OPEN)
        editor = self.open_editor(page, 0)
        self.assertTrue(self.popup(editor).isVisible())
        self.key(editor, Qt.Key.Key_Tab)
        # Tab ohne Auswahl: der angezeigte Vorschlag, nie der oberste der Liste
        self.assertEqual(self.genres(page)[0], "Hard Techno")
        self.assertEqual(self.writes(page), [(0, "Hard Techno")])
        self.assertFalse(self.editing(page))

    def test_escape_laesst_alles_wie_es_war(self):
        page = self.make(SUGGEST, OPEN)
        editor = self.open_editor(page, 0)
        self.key(editor, Qt.Key.Key_Down)
        self.assertEqual(editor.text(), "Hardcore")
        self.key(editor, Qt.Key.Key_Escape)
        self.assertFalse(self.editing(page))
        self.assertIsNone(QApplication.activePopupWidget())
        self.assertEqual(self.genres(page)[0], "Hard Techno")
        self.assertEqual(self.sources(page)[0], "Vorschlag")
        self.assertEqual(self.writes(page), [])
        # Alternativen bleiben: erneutes Oeffnen zeigt dieselbe Liste
        editor = self.open_editor(page, 0)
        self.assertEqual(self.popup_items(editor), ["Hardcore", "Hard Dance"])

    def test_tippen_ersetzt_die_alternativen_durch_die_normale_vervollstaendigung(self):
        page = self.make(SUGGEST, OPEN)
        editor = self.open_editor(page, 0)
        # Der Editor oeffnet mit markiertem Text: Tippen ersetzt den Vorschlag,
        # das Popup reicht die Tasten an den Editor weiter.
        for ch in "hou":
            QTest.keyClicks(self.popup(editor) if self.popup(editor).isVisible() else editor, ch)
        self.settle()
        self.assertEqual(editor.text(), "hou")
        self.assertIn("House", self.popup_items(editor))
        self.assertNotIn("Hard Dance", self.popup_items(editor))
        # und Tab vervollstaendigt wieder wie gewohnt (oberster echter Treffer)
        self.key(editor, Qt.Key.Key_Tab)
        self.assertEqual(self.genres(page)[0], "House")

    def test_fehlgeschlagener_write_laesst_den_vorschlag_stehen(self):
        page = self.make(SUGGEST, OPEN)
        editor = self.open_editor(page, 0)
        self.key(editor, Qt.Key.Key_Return)
        task = page._threadpool.tasks[0]
        page._on_tag_written(task._row, False, task._value, task._filepath, "genre")
        self.assertEqual(self.genres(page)[0], "Hard Techno")
        self.assertEqual(self.sources(page)[0], "Vorschlag")

    def test_leeren_entfernt_genre_und_vorschlag(self):
        page = self.make(SUGGEST, OPEN)
        editor = self.open_editor(page, 0)
        editor.clear()
        editor.setModified(True)
        QTest.keyClick(editor, Qt.Key.Key_Return)
        self.settle()
        self.assertEqual(self.writes(page), [(0, "")])
        task = page._threadpool.tasks[0]
        page._on_tag_written(task._row, True, "", task._filepath, "genre")
        self.assertEqual((self.genres(page)[0], self.sources(page)[0]), ("?", "—"))
        self.assertTrue(page._payload_matches_table(
            [("00.mp3", None, "Artist 0", None, ()), ("01.mp3", "House", "Artist 1", None, ())]))


class SprungTests(_PageBase):
    def test_sprung_haelt_auf_vorschlaegen_und_ueberspringt_abgestimmt(self):
        page = self.make(OPEN, MANUAL, AGREED, SUGGEST, OPEN)
        editor = self.open_editor(page, 0)
        QTest.keyClick(editor, Qt.Key.Key_Return)
        self.settle()
        self.assertTrue(self.editing(page))
        self.assertEqual((page._table.currentRow(), page._table.currentColumn()), (3, 2))
        # und der Editor der Vorschlagszeile klappt die Alternativen auf
        editors = [e for e in page._table.findChildren(QLineEdit) if e.isVisible()]
        self.assertEqual(editors[-1].text(), "Hard Techno")
        self.assertEqual(self.popup_items(editors[-1]), ["Hardcore", "Hard Dance"])

    def test_enter_auf_vorschlag_springt_zur_naechsten_offenen(self):
        page = self.make(SUGGEST, AGREED, SUGGEST_B)
        editor = self.open_editor(page, 0)
        self.key(editor, Qt.Key.Key_Return)
        self.assertEqual(self.writes(page), [(0, "Hard Techno")])
        self.assertTrue(self.editing(page))
        self.assertEqual(page._table.currentRow(), 2)


class MehrfachTests(_PageBase):
    def _click(self, page, row, col, modifier=Qt.KeyboardModifier.NoModifier):
        table = page._table
        rect = table.visualRect(table.model().index(row, col))
        QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, modifier, rect.center())
        self.settle()

    def _select(self, page, *rows):
        self._click(page, rows[0], 0)
        for row in rows[1:]:
            self._click(page, row, 0, Qt.KeyboardModifier.ControlModifier)

    def test_mehrfachbearbeitung_schreibt_auf_alle(self):
        page = self.make(SUGGEST, SUGGEST_B, OPEN, MANUAL)
        self._select(page, 0, 1, 2)
        self._click(page, 0, 2)
        self.assertTrue(self.editing(page))
        editor = [e for e in page._table.findChildren(QLineEdit) if e.isVisible()][0]
        self.assertEqual(editor.text(), "Hard Techno")
        self.key(editor, Qt.Key.Key_Return)
        self.assertEqual(sorted(self.writes(page)), [(0, "Hard Techno"), (1, "Hard Techno"), (2, "Hard Techno")])
        self.assertEqual(self.genres(page)[:3], ["Hard Techno"] * 3)
        self.assertEqual(self.genres(page)[3], "Techno")

    def test_mehrfach_bestaetigt_gleichen_vorschlag_ohne_zellen_edit(self):
        page = self.make(SUGGEST, SUGGEST, OPEN)
        self._select(page, 0, 1)
        self._click(page, 1, 2)
        editor = [e for e in page._table.findChildren(QLineEdit) if e.isVisible()][0]
        self.key(editor, Qt.Key.Key_Return)
        self.assertEqual(sorted(self.writes(page)), [(0, "Hard Techno"), (1, "Hard Techno")])


class VervollstaendigungTests(_PageBase):
    def test_vorschlaege_zaehlen_nicht_als_benutztes_genre(self):
        page = self.make(("CONFLICT", None, ("Zappelcore", "House")),
                         ("CONFLICT", None, ("Zappelcore",)), OPEN, show=False)
        counts = page._genre_counts()
        self.assertNotIn("Zappelcore", counts)
        self.assertEqual(counts.get("House"), 1)   # nur die echte House-Zeile
        # nach dem Bestaetigen ist es ein benutztes Genre
        page._tag_writes_in_flight = 1
        page._on_tag_written(1, True, "Zappelcore", str(page._file_paths[1]), "genre")
        self.assertEqual(page._genre_counts().get("Zappelcore"), 1)


class LaufTests(_PageBase):
    def test_merge_zeigt_vorschlaege_und_abgestimmt(self):
        page = self.make(NONE, OPEN, OPEN, show=False)
        page._on_finished({"total": 3, "detected": 1, "results": [
            {"filepath": "00.mp3", "genre": "CONFLICT", "source": "suggest", "confirmed": False,
             "artist": "Artist 0", "suggestions": ("Hardcore", "Uptempo")},
            {"filepath": "01.mp3", "genre": "Hardcore", "source": "beatport+spotify", "confirmed": True,
             "artist": "Artist 1", "suggestions": ()},
            {"filepath": "02.mp3", "genre": "UNUSUAL", "source": "none", "confirmed": False,
             "artist": "Artist 2", "suggestions": ()},
        ]})
        self.assertEqual(self.genres(page), ["Hardcore", "Hardcore", "UNUSUAL"])
        self.assertEqual(self.sources(page), ["Vorschlag", "Abgestimmt", "vorbelegt"])
        self.assertIn("Uptempo", page._table.item(0, 2).toolTip())
        # der naechste Rescan liest dasselbe aus den Dateien: kein Neubau
        self.assertTrue(page._payload_matches_table([
            ("00.mp3", "CONFLICT", "Artist 0", None, ("Hardcore", "Uptempo")),
            ("01.mp3", "Hardcore", "Artist 1", "beatport+spotify", ()),
            ("02.mp3", "UNUSUAL", "Artist 2", None, ()),
        ]))

    def test_worker_bekommt_den_klang_dienst(self):
        page = self.make(OPEN, show=False)
        service = _FakeService()
        page.attach_genre_sound(service)
        created = {}

        class _Worker(QObject):
            log_message = Signal(str)
            progress = Signal(int, int)
            finished_result = Signal(dict)
            error = Signal(str)

            def __init__(self, directory, parent=None, **kw):
                super().__init__(parent)
                created["kw"] = kw

            def start(self):
                pass

            def isRunning(self):
                return False

        with patch("musicautomate.gui.pages.genre_page.GenreWorker", _Worker), \
                patch("musicautomate.gui.pages.genre_page.Config", return_value={"music_dir": "x"}):
            page._start()
        self.assertIs(created["kw"].get("sound_service"), service)
        page._on_finished({"total": 0, "detected": 0, "results": []})


class _FakeService(QObject if _QT_OK else object):
    if _QT_OK:
        changed = Signal()

    def __init__(self, status=None, active=None, known=True):
        super().__init__()
        self._status = dict(status or {})
        self._active = active
        self._known = known

    def status(self):
        return dict(self._status)

    def status_known(self):
        return self._known

    def active_version(self):
        return self._active

    def building(self):
        return self._status.get("state") == "laeuft"

    def set(self, status=None, active=None, known=True):
        self._status, self._active, self._known = dict(status or {}), active, known
        self.changed.emit()


class KlangHinweisTests(_PageBase):
    def _hint(self, page):
        return page._sound_hint_label.text() if not page._sound_hint.isHidden() else None

    def test_ohne_dienst_kein_hinweis(self):
        page = self.make(OPEN, show=False)
        self.assertTrue(page._sound_hint.isHidden())

    def test_ohne_modell_hinweis_einrichten(self):
        page = self.make(OPEN, show=False)
        service = _FakeService(status={"state": "bereit"}, active=None)
        page.attach_genre_sound(service)
        self.assertFalse(page._sound_hint.isHidden())
        self.assertEqual(page._btn_genreSoundBtn.text(), "Klang-Modell einrichten …")
        steps = []
        page.genre_setup_requested.connect(steps.append)
        page._btn_genreSoundBtn.click()
        self.assertEqual(steps, [""])

    def test_stand_unbekannt_kein_hinweis(self):
        page = self.make(OPEN, show=False)
        page.attach_genre_sound(_FakeService(known=False))
        self.assertTrue(page._sound_hint.isHidden())

    def test_mit_modell_kein_hinweis(self):
        page = self.make(OPEN, show=False)
        service = _FakeService(status={"state": "bereit"}, active="20261215-1")
        page.attach_genre_sound(service)
        self.assertTrue(page._sound_hint.isHidden())

    def test_baufortschritt_und_folgt_dem_dienst(self):
        from musicautomate.core import genre_setup as gs
        page = self.make(OPEN, show=False)
        service = _FakeService(status={"state": "bereit"}, active=None)
        page.attach_genre_sound(service)
        service.set(status={"state": "laeuft", "phase": "merkmale", "phase_n": 2, "phase_total": 5,
                            "done": 120, "total": 900})
        self.assertFalse(page._sound_hint.isHidden())
        self.assertIn("120/900", page._sound_hint_label.text())
        self.assertIn("Merkmale berechnen", page._sound_hint_label.text())
        steps = []
        page.genre_setup_requested.connect(steps.append)
        page._btn_genreSoundBtn.click()
        self.assertEqual(steps, [gs.STEP_BUILD])
        # fertig, aber noch nicht verwendet -> Ergebnis ansehen
        service.set(status={"state": "bereit", "last": {"result": "fertig", "version": "v2"}}, active=None)
        page._btn_genreSoundBtn.click()
        self.assertEqual(steps[-1], gs.STEP_RESULT)
        # verwendet -> Hinweis weg
        service.set(status={"state": "bereit", "last": {"result": "fertig", "version": "v2",
                                                        "activated": True}}, active="v2")
        self.assertTrue(page._sound_hint.isHidden())

    def test_attach_ist_idempotent(self):
        page = self.make(OPEN, show=False)
        service = _FakeService(status={"state": "bereit"}, active=None)
        page.attach_genre_sound(service)
        page.attach_genre_sound(service)
        self.assertEqual(service.receivers("2changed()"), 1)
        # Wechsel auf einen anderen Dienst trennt den alten
        other = _FakeService(status={"state": "bereit"}, active="v1")
        page.attach_genre_sound(other)
        self.assertEqual(service.receivers("2changed()"), 0)
        self.assertTrue(page._sound_hint.isHidden())


if __name__ == "__main__":
    unittest.main()
