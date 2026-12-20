"""Tests fuer die klickbare Spalten-Sortierung aller GUI-Tabellen
(gui/widgets/auto_row_table.py: enable_click_sort/Row-Keys/SortKeyItem und
die Verdrahtung in den Pages).

Kernanforderungen:
* Klick auf einen Spalten-Header sortiert aufsteigend, der zweite Klick auf
  dieselbe Spalte absteigend, der dritte hebt die Sortierung auf und stellt
  die Standardsortierung wieder her (Stand 01.12.2026).
  Auf der Standard-Spalte selbst wechseln die Klicks nur die Richtung.
* Default-Sortierung ueber die "Datei"-Spalte (wo vorhanden) — wie gehabt.
* Zeilen-Identitaet: alle Stellen, die bisher per Zeilenindex in parallele
  Listen griffen (_file_paths, _displayed, ...), muessen nach dem Sortieren
  weiterhin die RICHTIGE Datei treffen (Row-Keys statt Index).
* Numerische Spalten (Score, dB, Laenge) sortieren numerisch, nicht
  lexikographisch ("9" < "100").

Lauf: py -m unittest tests.test_table_sorting -v
"""

import os
import unittest
from pathlib import Path
from unittest import mock

# Offscreen-Platform VOR dem Qt-Import setzen (gleiches Muster wie
# test_table_font_scaling).
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import Qt, QBuffer
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QApplication, QTableWidgetItem
    _QT_OK = True
except Exception:  # pragma: no cover
    _QT_OK = False


def _app():
    return QApplication.instance() or QApplication([])


def _column_texts(table, col=0):
    return [table.item(row, col).text() for row in range(table.rowCount())]


def _click_header(table, col):
    table.horizontalHeader().sectionClicked.emit(col)


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class SortableTableBasicsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def _make_table(self, texts=("b", "a", "c"), **kwargs):
        from musicautomate.gui.widgets.auto_row_table import AutoRowTable
        table = AutoRowTable()
        table.setColumnCount(1)
        table.setRowCount(len(texts))
        for row, text in enumerate(texts):
            table.setItem(row, 0, QTableWidgetItem(text))
            table.set_row_key(row, row)
        table.enable_click_sort(**kwargs)
        return table

    def test_header_click_sorts_then_toggles_then_restores(self):
        """Umgestellt 01.12.2026 (bis dahin kehrte jeder Klick nur die
        Richtung um): aufsteigend, absteigend, dritter Klick = wieder die
        Reihenfolge, in der die Tabelle befuellt wurde."""
        table = self._make_table()
        _click_header(table, 0)
        self.assertEqual(_column_texts(table), ["a", "b", "c"])
        _click_header(table, 0)
        self.assertEqual(_column_texts(table), ["c", "b", "a"])
        _click_header(table, 0)
        self.assertEqual(_column_texts(table), ["b", "a", "c"])
        _click_header(table, 0)
        self.assertEqual(_column_texts(table), ["a", "b", "c"])

    def test_sort_indicator_follows_clicks(self):
        table = self._make_table()
        _click_header(table, 0)
        header = table.horizontalHeader()
        self.assertTrue(header.isSortIndicatorShown())
        self.assertEqual(header.sortIndicatorSection(), 0)
        self.assertEqual(header.sortIndicatorOrder(), Qt.SortOrder.AscendingOrder)
        _click_header(table, 0)
        self.assertEqual(header.sortIndicatorOrder(), Qt.SortOrder.DescendingOrder)

    def test_row_keys_follow_their_rows(self):
        table = self._make_table()  # keys: b->0, a->1, c->2
        _click_header(table, 0)     # a, b, c
        self.assertEqual(table.row_key(0), 1)
        self.assertEqual(table.row_key(1), 0)
        self.assertEqual(table.row_for_key(2), 2)
        _click_header(table, 0)     # c, b, a
        self.assertEqual(table.row_for_key(2), 0)

    def test_no_sort_cols_are_ignored(self):
        table = self._make_table(no_sort_cols={0})
        _click_header(table, 0)
        self.assertEqual(_column_texts(table), ["b", "a", "c"])

    def test_indicator_stays_on_sorted_column_after_click_on_excluded(self):
        # QHeaderView verschiebt den Indikator-Pfeil intern schon VOR dem
        # sectionClicked-Signal (flipSortIndicator) — auch auf ausgeschlossene
        # Spalten. Der Handler muss den echten Zustand wiederherstellen,
        # sonst zeigt der Pfeil auf eine Spalte, nach der NICHT sortiert ist.
        from PySide6.QtCore import QPoint
        from PySide6.QtTest import QTest
        from musicautomate.gui.widgets.auto_row_table import AutoRowTable
        table = AutoRowTable()
        table.setColumnCount(2)
        table.setRowCount(2)
        for row, (a, b) in enumerate((("x", "b"), ("y", "a"))):
            table.setItem(row, 0, QTableWidgetItem(a))
            table.setItem(row, 1, QTableWidgetItem(b))
            table.set_row_key(row, row)
        table.enable_click_sort(default_col=1, no_sort_cols={0})
        table.reapply_sort()
        table.resize(400, 200)
        table.show()
        self.app.processEvents()

        header = table.horizontalHeader()
        self.assertEqual(header.sortIndicatorSection(), 1)
        pos = QPoint(
            header.sectionViewportPosition(0) + header.sectionSize(0) // 2,
            header.height() // 2,
        )
        QTest.mouseClick(header.viewport(), Qt.MouseButton.LeftButton, pos=pos)
        self.app.processEvents()

        self.assertEqual(header.sortIndicatorSection(), 1)
        self.assertEqual(header.sortIndicatorOrder(), Qt.SortOrder.AscendingOrder)
        self.assertEqual(_column_texts(table, 1), ["a", "b"])
        table.deleteLater()
        self.app.processEvents()

    def test_sort_key_item_sorts_numerically(self):
        from musicautomate.gui.widgets.auto_row_table import (
            AutoRowTable, SortKeyItem, SORT_KEY_ROLE,
        )
        table = AutoRowTable()
        table.setColumnCount(1)
        values = ["9", "100", "25"]
        table.setRowCount(len(values))
        for row, text in enumerate(values):
            item = SortKeyItem(text)
            item.setData(SORT_KEY_ROLE, float(text))
            table.setItem(row, 0, item)
        table.enable_click_sort()
        _click_header(table, 0)
        self.assertEqual(_column_texts(table), ["9", "25", "100"])
        _click_header(table, 0)
        self.assertEqual(_column_texts(table), ["100", "25", "9"])

    def test_sort_key_item_ohne_schluessel_sortiert_nach_text(self):
        """Befund 01.12.2026 (gui/widgets/auto_row_table.py:84, SortKeyItem.__lt__).
        Root-Cause: ohne Sortier-Schluessel rief der Vergleich
        super().__lt__(other) — unter PySide 6.12 landet das wieder in dieser
        Ueberschreibung ("Error calling Python override of
        QTableWidgetItem::__lt__(): RecursionError"), jeder Vergleich ergab
        False und die Spalte blieb unsortiert. Sichtbar im Watcher beim Klick
        auf "Quelle" (Badge-Zellen ohne Schluessel)."""
        import contextlib
        import io
        from musicautomate.gui.widgets.auto_row_table import (
            AutoRowTable, SortKeyItem, SORT_KEY_ROLE,
        )
        a, b = SortKeyItem("finder"), SortKeyItem("zotify")
        self.assertTrue(a < b)
        self.assertFalse(b < a)
        mit = SortKeyItem("export")
        mit.setData(SORT_KEY_ROLE, 5.0)
        self.assertTrue(mit < b)           # gemischt: einer ohne Schluessel -> Text
        self.assertFalse(b < mit)
        table = AutoRowTable()
        self.addCleanup(table.deleteLater)
        table.setColumnCount(1)
        values = ["zotify", "finder", "export"]
        table.setRowCount(len(values))
        for row, text in enumerate(values):
            table.setItem(row, 0, SortKeyItem(text))
        table.enable_click_sort()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            _click_header(table, 0)
            self.assertEqual(_column_texts(table), ["export", "finder", "zotify"])
            _click_header(table, 0)
            self.assertEqual(_column_texts(table), ["zotify", "finder", "export"])
        self.assertNotIn("RecursionError", err.getvalue())

    def test_watcher_sortiert_nach_quelle(self):
        """Derselbe Fehler ueber die echte Watcher-Seite: ein Klick auf den
        Kopf "Quelle" sortiert die Badge-Spalte nach ihrem Text."""
        from datetime import datetime, timedelta
        from musicautomate.core.artist_watch_status import ANCHOR_SEEN, ArtistStatus, STATE_OK
        from musicautomate.gui.pages.watcher_page import WatcherPage
        page = WatcherPage()
        self.addCleanup(page.deleteLater)
        now = datetime(2026, 12, 1, 12, 0, 0)

        def status(name, days, source):
            return ArtistStatus(
                artist_id=f"id-{name}", name=name, followed=True,
                last_seen=now - timedelta(days=days), source=source,
                anchor=now - timedelta(days=days), anchor_kind=ANCHOR_SEEN,
                days_silent=days, days_left=180 - days, grace_count=0,
                grace_granted_at=None, grace_left=1, state=STATE_OK)

        page._populate_from_payload({
            "artists": [status("Delta", 30, "zotify"), status("Alpha", 5, "finder"), status("Beta", 9, "export")],
            "followed": "ok", "error": None,
            "settings": {"stale_days": 180, "grace_days": 90, "grace_max": 1},
            "tracker_start": now - timedelta(days=400)})
        table = page._table
        col = next(c for c in range(table.columnCount())
                   if table.horizontalHeaderItem(c).text() in ("Quelle", "Source"))
        texts = [table.item(r, col).text() for r in range(table.rowCount())]
        self.assertGreater(len(set(texts)), 1, "Testdaten brauchen verschiedene Quellen")
        _click_header(table, col)
        self.assertEqual([table.item(r, col).text() for r in range(table.rowCount())], sorted(texts))

    def test_reapply_sort_after_repopulate_keeps_user_choice(self):
        table = self._make_table()
        _click_header(table, 0)
        _click_header(table, 0)  # absteigend
        # Repopulate in unsortierter Reihenfolge (wie ein Watcher-Rescan).
        table.setRowCount(0)
        for row, text in enumerate(["a", "c", "b"]):
            table.insertRow(row)
            table.setItem(row, 0, QTableWidgetItem(text))
            table.set_row_key(row, row)
        table.reapply_sort()
        self.assertEqual(_column_texts(table), ["c", "b", "a"])


def _arrow(table):
    """Pfeil im Tabellenkopf: (Spalte, Richtung) oder None (kein Pfeil)."""
    header = table.horizontalHeader()
    if not header.isSortIndicatorShown() or header.sortIndicatorSection() < 0:
        return None
    return header.sortIndicatorSection(), header.sortIndicatorOrder()


_ASC = Qt.SortOrder.AscendingOrder if _QT_OK else None
_DESC = Qt.SortOrder.DescendingOrder if _QT_OK else None


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class ThirdClickRestoresDefaultTests(unittest.TestCase):
    """Anforderung (01.12.2026): ein Klick auf eine Spalte sortiert die Tabelle
    nach ihr, abwechselnd auf- und absteigend; der dritte Klick hebt die
    Sortierung auf und stellt die Standardsortierung wieder her."""

    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def _make_table(self, rows=(("b", "2"), ("a", "3"), ("c", "1")), **kwargs):
        from musicautomate.gui.widgets.auto_row_table import AutoRowTable
        table = AutoRowTable()
        self.addCleanup(table.deleteLater)
        table.setColumnCount(2)
        self._fill(table, rows)
        table.enable_click_sort(**kwargs)
        table.reapply_sort()
        return table

    @staticmethod
    def _fill(table, rows):
        table.setRowCount(0)
        for row, texts in enumerate(rows):
            table.insertRow(row)
            for col, text in enumerate(texts):
                table.setItem(row, col, QTableWidgetItem(text))
            table.set_row_key(row, texts[0])

    def test_ohne_standard_spalte_dritter_klick_fuellreihenfolge_ohne_pfeil(self):
        """Ohne Standard-Spalte: dritter Klick = Reihenfolge wie befuellt,
        kein Pfeil im Kopf (wie ohne jeden Klick)."""
        table = self._make_table()
        self.assertIsNone(_arrow(table))
        _click_header(table, 1)
        self.assertEqual(_column_texts(table), ["c", "b", "a"])
        self.assertEqual(_arrow(table), (1, _ASC))
        _click_header(table, 1)
        self.assertEqual(_column_texts(table), ["a", "b", "c"])
        self.assertEqual(_arrow(table), (1, _DESC))
        _click_header(table, 1)
        self.assertEqual(_column_texts(table), ["b", "a", "c"])
        self.assertIsNone(_arrow(table))
        # Danach beginnt dieselbe Spalte wieder mit aufsteigend.
        _click_header(table, 1)
        self.assertEqual(_column_texts(table), ["c", "b", "a"])
        self.assertEqual(_arrow(table), (1, _ASC))

    def test_mit_standard_spalte_dritter_klick_sortiert_nach_standard(self):
        """Mit Standard-Spalte: dritter Klick = nach default_col in
        default_order, Pfeil dort."""
        table = self._make_table(default_col=0)
        self.assertEqual(_column_texts(table), ["a", "b", "c"])
        _click_header(table, 1)
        _click_header(table, 1)
        self.assertEqual(_column_texts(table), ["a", "b", "c"])  # 3, 2, 1
        _click_header(table, 1)
        self.assertEqual(_column_texts(table), ["a", "b", "c"])
        self.assertEqual(_arrow(table), (0, _ASC))
        _click_header(table, 1)
        self.assertEqual(_column_texts(table), ["c", "b", "a"])
        self.assertEqual(_arrow(table), (1, _ASC))

    def test_standard_spalte_wechselt_nur_die_richtung(self):
        """Standard-Spalte absteigend (wie der Export-Verlauf): Klick =
        aufsteigend, Klick = wieder absteigend — nie ein Klick ohne Wirkung."""
        table = self._make_table(default_col=0, default_order=_DESC)
        self.assertEqual(_column_texts(table), ["c", "b", "a"])
        self.assertEqual(_arrow(table), (0, _DESC))
        _click_header(table, 0)
        self.assertEqual(_column_texts(table), ["a", "b", "c"])
        self.assertEqual(_arrow(table), (0, _ASC))
        _click_header(table, 0)
        self.assertEqual(_column_texts(table), ["c", "b", "a"])
        self.assertEqual(_arrow(table), (0, _DESC))
        _click_header(table, 0)
        self.assertEqual(_arrow(table), (0, _ASC))

    def test_standard_spalte_aufsteigend_wechselt_nur_die_richtung(self):
        table = self._make_table(default_col=0)
        _click_header(table, 0)
        self.assertEqual(_arrow(table), (0, _DESC))
        _click_header(table, 0)
        self.assertEqual(_arrow(table), (0, _ASC))
        _click_header(table, 0)
        self.assertEqual(_column_texts(table), ["c", "b", "a"])

    def test_andere_spalte_beginnt_aufsteigend(self):
        table = self._make_table()
        _click_header(table, 0)
        _click_header(table, 0)
        self.assertEqual(_arrow(table), (0, _DESC))
        _click_header(table, 1)
        self.assertEqual(_column_texts(table, 1), ["1", "2", "3"])
        self.assertEqual(_arrow(table), (1, _ASC))
        # Von der Standard-Spalte weg ebenso.
        table = self._make_table(default_col=0, default_order=_DESC)
        _click_header(table, 1)
        self.assertEqual(_arrow(table), (1, _ASC))
        _click_header(table, 0)
        self.assertEqual(_arrow(table), (0, _ASC))

    def test_mit_standard_spalte_gleiche_werte_dritter_klick_exakt(self):
        """Ort: AutoRowTable._on_sort_section_clicked/_apply_sort (Zweig
        "zurueck zur Standard-Spalte"). Ursache: der dritte
        Klick rief nur sortItems(default_col) auf; das sortiert stabil von der
        Nutzer-Sortierung aus, gleiche Werte der Standard-Spalte blieben in der
        Reihenfolge der zuletzt sortierten Spalte statt in der Fuell-
        Reihenfolge. Anforderung: dritter Klick = Standardsortierung, genau
        wie ohne jeden Klick."""
        rows = (("a", "1"), ("a", "2"), ("a", "3"), ("b", "0"))
        table = self._make_table(rows=rows, default_col=0)
        start = [table.item(r, 1).text() for r in range(table.rowCount())]
        self.assertEqual(start, ["1", "2", "3", "0"])
        for _ in range(3):
            _click_header(table, 1)
        self.assertEqual([table.item(r, 1).text() for r in range(table.rowCount())], start)
        self.assertEqual(_arrow(table), (0, _ASC))

    def test_mit_standard_spalte_gleiche_werte_neu_fuellen_und_richtung(self):
        """Ort/Ursache wie oben. Auch nach Neu-Fuellen waehrend der
        Nutzer-Sortierung und nach einem Richtungswechsel auf der Standard-
        Spalte selbst bringt die Rueckkehr zur Standardsortierung gleiche
        Werte in die Reihenfolge, die die Seite ohne jeden Klick zeigt."""
        table = self._make_table(rows=(("x", "9"),), default_col=0)
        _click_header(table, 1)             # Nutzer-Sortierung aktiv
        self._fill(table, (("a", "1"), ("a", "2"), ("a", "3"), ("b", "0")))
        table.reapply_sort()
        _click_header(table, 1)             # absteigend
        _click_header(table, 1)             # zurueck zum Standard
        self.assertEqual([table.item(r, 1).text() for r in range(4)], ["1", "2", "3", "0"])
        self.assertEqual(_arrow(table), (0, _ASC))
        # Standard-Spalte absteigend, dann andere Spalte, dann zurueck.
        _click_header(table, 0)             # Standard-Spalte absteigend
        _click_header(table, 1)             # andere Spalte aufsteigend
        _click_header(table, 1)             # absteigend
        _click_header(table, 1)             # Standard
        self.assertEqual([table.item(r, 1).text() for r in range(4)], ["1", "2", "3", "0"])
        self.assertEqual(_arrow(table), (0, _ASC))

    def test_fuellreihenfolge_stimmt_nach_einfuegen_und_entfernen(self):
        """Zeilen, die waehrend der Sortierung dazukommen (angehaengt oder
        vor einer Zeile eingefuegt) oder wegfallen: der dritte Klick zeigt
        die Reihenfolge, in der die Seite sie gefuellt hat."""
        table = self._make_table()          # b, a, c
        _click_header(table, 0)             # a, b, c
        # Anhaengen (wie der Download-Lauf) ...
        row = table.rowCount()
        table.insertRow(row)
        table.setItem(row, 0, QTableWidgetItem("d"))
        table.set_row_key(row, "d")
        table.reapply_sort()
        # ... vor "c" einfuegen (wie PlaylistTable.insert_track) ...
        row = table.row_for_key("c")
        table.insertRow(row)
        table.setItem(row, 0, QTableWidgetItem("x"))
        table.set_row_key(row, "x")
        table.reapply_sort()
        # ... und "a" entfernen.
        table.removeRow(table.row_for_key("a"))
        _click_header(table, 0)             # absteigend
        self.assertEqual(_column_texts(table), ["x", "d", "c", "b"])
        _click_header(table, 0)
        self.assertEqual(_column_texts(table), ["b", "x", "c", "d"])
        self.assertIsNone(_arrow(table))

    def test_fuellreihenfolge_nach_neu_fuellen_waehrend_sortiert(self):
        table = self._make_table()
        _click_header(table, 0)
        _click_header(table, 0)
        self._fill(table, (("m", "1"), ("z", "2"), ("k", "3")))
        table.reapply_sort()
        self.assertEqual(_column_texts(table), ["z", "m", "k"])
        _click_header(table, 0)
        self.assertEqual(_column_texts(table), ["m", "z", "k"])
        self.assertIsNone(_arrow(table))

    def test_neu_fuellen_waehrend_sortiert_laeuft_nicht_quadratisch(self):
        """Nachtrag 01.12.2026 (gui/widgets/auto_row_table.py:1160).
        Root-Cause: bei JEDER eingefuegten Zeile wurde die ganze gemerkte
        Fuell-Reihenfolge neu aufgebaut (ungueltige Eintraege ausfiltern) —
        fuellt eine Seite Zeile fuer Zeile neu, waehrend der Nutzer sortiert
        hat, kostete das n Durchlaeufe ueber n Eintraege (Genre/Export mit
        tausenden Zeilen). Jetzt: Anhaengen ohne Durchlauf, tote Eintraege
        werden nur gelegentlich ausgefiltert."""
        class Counting(list):
            durchlaeufe = 0

            def __iter__(self):
                Counting.durchlaeufe += 1
                return super().__iter__()

        for default_col in (None, 0):
            with self.subTest(default_col=default_col):
                table = self._make_table(default_col=default_col)
                _click_header(table, 1)                       # Nutzer-Sortierung aktiv
                table._fill_order = Counting(table._fill_order)
                Counting.durchlaeufe = 0
                rows = [(f"t{i:04d}", str(1000 - i)) for i in range(400)]
                self._fill(table, rows)                       # setRowCount(0) + Zeile fuer Zeile
                self.assertLessEqual(Counting.durchlaeufe, 6)
                self.assertLessEqual(len(table._fill_order), 2 * 400 + 64)
                # ... und die Fuell-Reihenfolge stimmt danach weiter.
                _click_header(table, 1)
                _click_header(table, 1)
                self.assertEqual(_column_texts(table), [r[0] for r in rows])

    def test_fuellreihenfolge_wenn_spalte_0_ersetzt_wurde(self):
        """Seiten ersetzen Items (auch in Spalte 0) — die Fuell-Reihenfolge
        haengt nicht am Item."""
        table = self._make_table()
        _click_header(table, 0)
        for row in range(table.rowCount()):
            key = table.row_key(row)
            table.setItem(row, 0, QTableWidgetItem(table.item(row, 0).text()))
            table.set_row_key(row, key)
        _click_header(table, 0)
        _click_header(table, 0)
        self.assertEqual(_column_texts(table), ["b", "a", "c"])
        self.assertEqual([table.row_key(r) for r in range(3)], ["b", "a", "c"])

    def test_auswahl_und_row_keys_bleiben_beim_dritten_klick(self):
        from PySide6.QtWidgets import QAbstractItemView
        table = self._make_table()
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        _click_header(table, 1)
        _click_header(table, 1)
        table.selectRow(table.row_for_key("a"))
        _click_header(table, 1)
        self.assertEqual(table.selected_row_keys(), ["a"])
        self.assertEqual(table.row_for_key("a"), 1)
        self.assertEqual(table.item(1, 1).text(), "3")

    def test_reapply_sort_nach_dem_dritten_klick_haelt_fuellreihenfolge(self):
        table = self._make_table()
        _click_header(table, 0)
        _click_header(table, 0)
        _click_header(table, 0)
        self._fill(table, (("m", "1"), ("z", "2")))
        table.reapply_sort()
        self.assertEqual(_column_texts(table), ["m", "z"])
        self.assertIsNone(_arrow(table))

    def test_reapply_sort_nach_dem_dritten_klick_mit_standard(self):
        table = self._make_table(default_col=0, default_order=_DESC)
        _click_header(table, 1)
        _click_header(table, 1)
        _click_header(table, 1)
        self._fill(table, (("m", "1"), ("z", "2")))
        table.reapply_sort()
        self.assertEqual(_column_texts(table), ["z", "m"])
        self.assertEqual(_arrow(table), (0, _DESC))

    def test_nicht_sortierbare_spalte_nach_dem_dritten_klick(self):
        """no_sort_cols wie bisher: kein Sortieren, Pfeil beim echten Zustand
        (nach dem dritten Klick ohne Standard-Spalte: kein Pfeil)."""
        table = self._make_table(no_sort_cols={1})
        _click_header(table, 0)
        _click_header(table, 1)
        self.assertEqual(_arrow(table), (0, _ASC))
        _click_header(table, 0)
        _click_header(table, 0)
        _click_header(table, 1)
        self.assertEqual(_column_texts(table), ["b", "a", "c"])
        self.assertIsNone(_arrow(table))


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class GenrePageSortingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def setUp(self):
        from musicautomate.gui.pages.genre_page import GenrePage
        self.page = GenrePage()

    def tearDown(self):
        self.page.deleteLater()
        self.app.processEvents()

    def _populate_unsorted(self):
        # Payload bewusst NICHT alphabetisch — Default-Sortierung "Datei"
        # muss die Anzeige trotzdem alphabetisch ordnen.
        self.page._populate_from_payload([
            ("C:/music/b.mp3", "GenreB", "ArtistB", None),
            ("C:/music/a.mp3", "GenreA", "ArtistA", None),
        ])

    def test_default_sort_is_datei_ascending(self):
        self._populate_unsorted()
        self.assertEqual(_column_texts(self.page._table, 0), ["a.mp3", "b.mp3"])
        # Datenliste bleibt in Payload-Reihenfolge — nur die Ansicht sortiert.
        self.assertEqual(
            [p.name for p in self.page._file_paths], ["b.mp3", "a.mp3"],
        )

    def test_double_click_opens_correct_file_after_sort(self):
        self._populate_unsorted()
        opened = []
        self.page._open_file = lambda path: opened.append(Path(path))
        self.page._on_cell_double_clicked(0, 0)
        self.assertEqual(opened, [Path("C:/music/a.mp3")])

    def test_cell_changed_saves_genre_of_correct_file_after_sort(self):
        self._populate_unsorted()
        saved = []
        self.page._save_genre = lambda row, filepath, genre: saved.append(
            (Path(filepath), genre)
        )
        self.page._populating = True
        self.page._table.item(0, 2).setText("Hardcore")
        self.page._populating = False
        self.page._on_cell_changed(0, 2)
        self.assertEqual(saved, [(Path("C:/music/a.mp3"), "Hardcore")])

    def test_genre_write_result_lands_in_correct_row_after_sort(self):
        self._populate_unsorted()
        # a.mp3 ist Datenindex 1 (Payload-Reihenfolge b, a) und steht durch
        # die Sortierung in Ansichts-Zeile 0. filepath exakt so, wie ihn
        # _save_genre uebergibt: str() des gespeicherten Path-Objekts.
        self.page._on_tag_written(
            1, True, "Hardcore", str(self.page._file_paths[1]), "genre",
        )
        self.assertEqual(self.page._table.item(0, 3).text(), "manual")
        self.assertNotEqual(self.page._table.item(1, 3).text(), "manual")


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class PlaylistTableSortingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def _make_table(self, tracks):
        from musicautomate.gui.widgets.playlist_table import PlaylistTable
        table = PlaylistTable()
        table.set_tracks(tracks)
        return table

    def test_default_is_playlist_order(self):
        table = self._make_table([
            {"id": "t1", "title": "Zeta", "artist": "B"},
            {"id": "t2", "title": "Alpha", "artist": "A"},
        ])
        self.assertEqual(_column_texts(table, table.COL_TITLE), ["Zeta", "Alpha"])

    def test_laenge_sorts_by_duration_not_text(self):
        table = self._make_table([
            {"id": "t1", "title": "Long", "artist": "A", "duration_ms": 605000},   # 10:05
            {"id": "t2", "title": "Short", "artist": "B", "duration_ms": 570000},  # 9:30
        ])
        _click_header(table, table.COL_LENGTH)
        # Lexikographisch waere "10:05" < "9:30" — numerisch muss 9:30 zuerst.
        self.assertEqual(
            _column_texts(table, table.COL_LENGTH), ["9:30", "10:05"],
        )

    def test_cover_column_click_is_ignored(self):
        table = self._make_table([
            {"id": "t1", "title": "Zeta", "artist": "B"},
            {"id": "t2", "title": "Alpha", "artist": "A"},
        ])
        _click_header(table, table.COL_COVER)
        self.assertEqual(_column_texts(table, table.COL_TITLE), ["Zeta", "Alpha"])

    def test_async_cover_lands_on_correct_row_after_sort(self):
        table = self._make_table([
            {"id": "t1", "title": "Alpha", "artist": "A"},
            {"id": "t2", "title": "Zeta", "artist": "B"},
        ])
        _click_header(table, table.COL_TITLE)
        _click_header(table, table.COL_TITLE)  # absteigend: Zeta, Alpha
        self.assertEqual(_column_texts(table, table.COL_TITLE), ["Zeta", "Alpha"])

        # Subscriber fuer Track-Key 0 (= Alpha) haendisch registrieren und das
        # fertige Cover einspielen — es muss bei Alpha (jetzt Zeile 1) landen.
        img = QImage(4, 4, QImage.Format.Format_RGB32)
        img.fill(Qt.GlobalColor.red)
        buf = QBuffer()
        buf.open(QBuffer.OpenModeFlag.WriteOnly)
        img.save(buf, "PNG")
        table._url_subscribers["http://cover/a"] = [0]
        table._inflight_urls.add("http://cover/a")
        table._on_cover_loaded("http://cover/a", bytes(buf.data()))

        alpha_row = 1
        zeta_row = 0
        self.assertFalse(table.item(alpha_row, table.COL_COVER).icon().isNull())
        self.assertTrue(table.item(zeta_row, table.COL_COVER).icon().isNull())


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class SkipListDialogSortingTests(unittest.TestCase):
    """Der kritischste Fall: Loeschen ueber selektierte Zeilen muss nach dem
    Sortieren die RICHTIGEN Tracks aus der Skip-Liste entfernen."""

    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def test_remove_selected_removes_correct_track_after_sort(self):
        import musicautomate.gui.widgets.skip_list_dialog as sld

        written = []
        with mock.patch.object(sld, "load_skip_ids", return_value=[]):
            dialog = sld.SkipListDialog()
        entries = [
            {"id": "idZ", "title": "Zeta", "artist": "B"},
            {"id": "idA", "title": "Alpha", "artist": "A"},
        ]
        dialog._on_resolved(dialog._gen, entries)

        # Nach Titel sortieren: Alpha (Datenindex 1) steht nun in Zeile 0.
        _click_header(dialog._table, dialog._table.COL_TITLE)
        self.assertEqual(
            _column_texts(dialog._table, dialog._table.COL_TITLE),
            ["Alpha", "Zeta"],
        )

        dialog._table.selectRow(0)
        with mock.patch.object(sld, "load_skip_ids", return_value=["idZ", "idA"]), \
             mock.patch.object(sld, "rewrite_skip_ids", side_effect=written.append), \
             mock.patch.object(sld, "_ResolveRunnable"), \
             mock.patch.object(type(dialog._pool), "start", lambda *_a, **_kw: None):
            dialog._remove_selected()

        # Selektiert war "Alpha" (idA) — idZ muss uebrig bleiben.
        self.assertEqual(written, [["idZ"]])
        dialog.deleteLater()
        self.app.processEvents()


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class MP3GainSortingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def test_db_column_sorts_numerically_after_results(self):
        from musicautomate.gui.pages.mp3gain_page import MP3GainPage
        page = MP3GainPage()
        page._populate_from_payload([
            {"filename": "a.mp3", "filepath": "C:/m/a.mp3", "size_mb": 9.9},
            {"filename": "b.mp3", "filepath": "C:/m/b.mp3", "size_mb": 10.1},
            {"filename": "c.mp3", "filepath": "C:/m/c.mp3", "size_mb": 2.5},
        ])
        for fname, before in (("a.mp3", 101.3), ("b.mp3", 98.7), ("c.mp3", 99.8)):
            page._apply_result_to_table({
                "filename": fname, "status": "ok",
                "before_db": before, "after_db": 97.0, "applied_db": -1.5,
            })
        _click_header(page._table, 2)  # "Vorher (dB)"
        self.assertEqual(_column_texts(page._table, 2), ["98.7", "99.8", "101.3"])
        # Groesse (MB): lexikographisch waere "10.1" < "2.5" < "9.9".
        _click_header(page._table, 1)
        self.assertEqual(_column_texts(page._table, 1), ["2.5", "9.9", "10.1"])
        page.deleteLater()
        self.app.processEvents()


def _three_clicks(table, col):
    """Drei Klicks auf den Spaltenkopf (ueber das Signal, damit auch Slots
    der Seiten laufen); liefert die Zeilen-Keys nach jedem Klick."""
    orders = []
    for _ in range(3):
        _click_header(table, col)
        orders.append([table.row_key(r) for r in range(table.rowCount())])
    return orders


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class ThirdClickPagesTests(unittest.TestCase):
    """Dritter Klick auf jeder Seite mit Klick-Sortierung: die Tabelle steht
    wieder so wie ohne jeden Klick (Stand 01.12.2026)."""

    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def _keep(self, widget):
        def dispose():
            stop = getattr(widget, "stop_workers", None)
            if callable(stop):
                stop()
            widget.deleteLater()
            self.app.processEvents()
        self.addCleanup(dispose)
        return widget

    @staticmethod
    def _keys(table):
        return [table.row_key(r) for r in range(table.rowCount())]

    def _assert_restored(self, table, col, expected_arrow):
        start = self._keys(table)
        arrow = _arrow(table)
        orders = _three_clicks(table, col)
        self.assertNotEqual(orders[0], start)      # erster Klick sortiert sichtbar
        self.assertNotEqual(orders[1], orders[0])  # zweiter kehrt um
        self.assertEqual(orders[2], start)
        self.assertEqual(_arrow(table), arrow)
        self.assertEqual(_arrow(table), expected_arrow)

    def test_cover_page(self):
        from PySide6.QtGui import QImage
        from musicautomate.gui.pages.cover_page import CoverPage
        page = self._keep(CoverPage())
        image = QImage(2, 2, QImage.Format.Format_RGB32)
        image.fill(Qt.GlobalColor.red)
        page._populate_from_payload([
            ("C:/m/c.mp3", None), ("C:/m/b.mp3", image), ("C:/m/a.mp3", None),
        ])
        self.assertEqual(_column_texts(page._table, 1), ["a.mp3", "b.mp3", "c.mp3"])
        self._assert_restored(page._table, 2, (1, _ASC))
        self.assertEqual(_column_texts(page._table, 1), ["a.mp3", "b.mp3", "c.mp3"])

    def test_genre_page(self):
        from musicautomate.gui.pages.genre_page import GenrePage
        page = self._keep(GenrePage())
        page._populate_from_payload([
            ("C:/music/b.mp3", "GenreC", "ArtistB", None),
            ("C:/music/c.mp3", "GenreA", "ArtistC", None),
            ("C:/music/a.mp3", "GenreB", "ArtistA", None),
        ])
        self._assert_restored(page._table, 2, (0, _ASC))
        self.assertEqual(_column_texts(page._table, 0), ["a.mp3", "b.mp3", "c.mp3"])

    def test_genre_page_gleiche_dateinamen_in_verschiedenen_ordnern(self):
        """Ort: AutoRowTable._apply_sort (Rueckkehr zur Standard-Spalte).
        Ursache: die Genre-Seite zeigt in der Standard-Spalte
        nur filepath.name; gleichnamige Dateien aus verschiedenen Ordnern
        standen nach dem dritten Klick in der Reihenfolge der Genre-Sortierung
        statt wie ohne jeden Klick."""
        from musicautomate.gui.pages.genre_page import GenrePage
        page = self._keep(GenrePage())
        page._populate_from_payload([
            ("C:/music/x/a.mp3", "GenreA", "ArtistA", None),
            ("C:/music/y/a.mp3", "GenreC", "ArtistB", None),
            ("C:/music/b.mp3", "GenreB", "ArtistC", None),
        ])
        self.assertEqual(_column_texts(page._table, 2), ["GenreA", "GenreC", "GenreB"])
        self._assert_restored(page._table, 2, (0, _ASC))
        self.assertEqual(_column_texts(page._table, 2), ["GenreA", "GenreC", "GenreB"])

    def test_download_page_mit_zeilen_waehrend_des_laufs(self):
        from musicautomate.gui.pages.download_page import DownloadPage
        page = self._keep(DownloadPage())
        table = page._table
        for name, score in (("b.mp3", "50"), ("a.mp3", "9"), ("c.mp3", "100")):
            page._append_result_row(name, "✔", score)
        self._assert_restored(table, 2, None)
        # Sortiert waehrend des Laufs: neue Zeilen ordnen sich ein, der dritte
        # Klick zeigt trotzdem die Lauf-Reihenfolge.
        _click_header(table, 2)
        page._append_result_row("d.mp3", "✘", "20")
        self.assertEqual(_column_texts(table), ["a.mp3", "d.mp3", "b.mp3", "c.mp3"])
        table.removeRow(table.row_for_key(1))   # a.mp3
        _click_header(table, 2)
        _click_header(table, 2)
        self.assertEqual(_column_texts(table), ["b.mp3", "c.mp3", "d.mp3"])
        self.assertIsNone(_arrow(table))

    def test_export_page(self):
        from musicautomate.gui.pages.export_page import ExportPage
        page = self._keep(ExportPage())
        page._start_discovery = lambda: None
        planned = [
            {"filename": f, "genre": g, "target_dir": "/lib/" + g,
             "target_dir_exists": True, "exists": False}
            for f, g in (("b.mp3", "Trance"), ("c.mp3", "House"), ("a.mp3", "Techno"))
        ]
        page._populate_from_payload({"planned": planned, "errors": []}, log_scan=False)
        self.assertEqual(_column_texts(page._table, 0), ["a.mp3", "b.mp3", "c.mp3"])
        self._assert_restored(page._table, 1, (0, _ASC))
        self.assertEqual(_column_texts(page._table, 0), ["a.mp3", "b.mp3", "c.mp3"])

    def test_export_history_view(self):
        from datetime import datetime, timedelta
        from musicautomate.core import export_history as eh
        from musicautomate.gui.widgets.export_history_view import ExportHistoryView
        view = self._keep(ExportHistoryView())
        now = datetime(2026, 11, 28, 12, 0, 0)
        rows = []
        for name, days in (("Zeta.mp3", 0), ("Alpha.mp3", 1), ("Mike.mp3", 9)):
            when = now - timedelta(days=days)
            rows.append(eh.HistoryRow(
                ts=when.isoformat(timespec="seconds"), filename=name, genre="Techno",
                dst="/lib/" + name, path="/lib/" + name, host="PC", overwritten=False,
                source="export", exists=True,
            ))
        view.set_rows(rows)
        table = view.table
        self.assertEqual(_column_texts(table, view.COL_FILE), ["Zeta.mp3", "Alpha.mp3", "Mike.mp3"])
        self._assert_restored(table, view.COL_FILE, (view.COL_WHEN, _DESC))
        self.assertEqual(_column_texts(table, view.COL_FILE), ["Zeta.mp3", "Alpha.mp3", "Mike.mp3"])
        # Standard-Spalte: Klick = aufsteigend, Klick = wieder absteigend.
        _click_header(table, view.COL_WHEN)
        self.assertEqual(_column_texts(table, view.COL_FILE), ["Mike.mp3", "Alpha.mp3", "Zeta.mp3"])
        self.assertEqual(_arrow(table), (view.COL_WHEN, _ASC))
        _click_header(table, view.COL_WHEN)
        self.assertEqual(_column_texts(table, view.COL_FILE), ["Zeta.mp3", "Alpha.mp3", "Mike.mp3"])
        self.assertEqual(_arrow(table), (view.COL_WHEN, _DESC))

    def test_mp3gain_page(self):
        from musicautomate.gui.pages.mp3gain_page import MP3GainPage
        page = self._keep(MP3GainPage())
        page._populate_from_payload([
            {"filename": "a.mp3", "filepath": "C:/m/a.mp3", "size_mb": 9.9},
            {"filename": "b.mp3", "filepath": "C:/m/b.mp3", "size_mb": 10.1},
            {"filename": "c.mp3", "filepath": "C:/m/c.mp3", "size_mb": 2.5},
        ])
        self._assert_restored(page._table, 1, (0, _ASC))
        self.assertEqual(_column_texts(page._table, 0), ["a.mp3", "b.mp3", "c.mp3"])

    def test_watcher_page_auch_nach_neu_fuellen(self):
        from datetime import datetime, timedelta
        from musicautomate.core.artist_watch_status import (
            ANCHOR_SEEN, ArtistStatus, STATE_OK,
        )
        from musicautomate.gui.pages.watcher_page import WatcherPage
        page = self._keep(WatcherPage())
        now = datetime(2026, 12, 1, 12, 0, 0)

        def status(name, days):
            return ArtistStatus(
                artist_id=f"id-{name}", name=name, followed=True,
                last_seen=now - timedelta(days=days), source="zotify",
                anchor=now - timedelta(days=days), anchor_kind=ANCHOR_SEEN,
                days_silent=days, days_left=180 - days, grace_count=0,
                grace_granted_at=None, grace_left=1, state=STATE_OK)

        def payload(*statuses):
            return {"artists": list(statuses), "followed": "ok", "error": None,
                    "settings": {"stale_days": 180, "grace_days": 90, "grace_max": 1},
                    "tracker_start": now - timedelta(days=400)}

        page._populate_from_payload(payload(status("Delta", 30), status("Alpha", 5), status("Mike", 90)))
        table = page._table
        col = page.COL_ARTIST
        self._assert_restored(table, col, None)
        self.assertEqual(_column_texts(table, col), ["Delta", "Alpha", "Mike"])
        # Neu gefuellt, waehrend nach Artist sortiert ist.
        _click_header(table, col)
        page._populate_from_payload(payload(status("Zulu", 1), status("Bravo", 2), status("Kilo", 3)))
        self.assertEqual(_column_texts(table, col), ["Bravo", "Kilo", "Zulu"])
        _click_header(table, col)
        _click_header(table, col)
        self.assertEqual(_column_texts(table, col), ["Zulu", "Bravo", "Kilo"])
        self.assertIsNone(_arrow(table))

    def test_playlist_table_mit_einfuegen_und_entfernen(self):
        from musicautomate.gui.widgets.playlist_table import PlaylistTable
        table = self._keep(PlaylistTable())
        table.set_tracks([
            {"id": "t1", "title": "Zeta", "artist": "B"},
            {"id": "t2", "title": "Alpha", "artist": "A"},
            {"id": "t3", "title": "Mike", "artist": "C"},
        ])
        self._assert_restored(table, table.COL_TITLE, None)
        self.assertEqual(_column_texts(table, table.COL_TITLE), ["Zeta", "Alpha", "Mike"])
        # Finder-Swap waehrend sortiert: die neue Version kommt VOR die alte,
        # die alte faellt weg; der dritte Klick zeigt die Playlist-Reihenfolge.
        _click_header(table, table.COL_TITLE)
        table.insert_track("t2", {"id": "t4", "title": "Beta", "artist": "A"})
        table.remove_track("t2")
        table.insert_track("", {"id": "t5", "title": "Omega", "artist": "D"})
        self.assertEqual(_column_texts(table, table.COL_TITLE), ["Beta", "Mike", "Omega", "Zeta"])
        _click_header(table, table.COL_TITLE)
        _click_header(table, table.COL_TITLE)
        self.assertEqual(_column_texts(table, table.COL_TITLE), ["Zeta", "Beta", "Mike", "Omega"])
        self.assertIsNone(_arrow(table))


if __name__ == "__main__":
    unittest.main()
