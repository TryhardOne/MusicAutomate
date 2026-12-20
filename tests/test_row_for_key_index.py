"""Zeilensuche der gemeinsamen Tabelle ohne quadratischen Aufwand
(AutoRowTable.row_for_key, Paket gn, 04.12.2026).

Anlass: die Genre-Anzeige; jede Ankunft eines Genres oder
einer Waveform sucht ihre Zeile ueber row_for_key, und das lief jedes Mal
ueber alle Zeilen: n Ankuenfte x n Zeilen im GUI-Thread (2000 Zeilen:
2,5-6 s fuer die erste Ankunft der Genres, Waveforms ~4 s).

Ursache: row_for_key hatte keine Zuordnung Schluessel -> Zeile.

Absicht: eine Zuordnung, die bei JEDER Aenderung an Zeilen, Reihenfolge oder
Spalte 0 verworfen wird, Treffer vor der Rueckgabe gegenprueft und bei
fehlendem Schluessel den bisherigen linearen Weg geht. Ergebnis immer wie
die lineare Suche (erste Zeile mit gleichem Schluessel, sonst -1; ``==``
entscheidet). Die Tests pruefen das gegen eine lineare Referenz ueber
zufaellige Folgen von Tabellen-Operationen (fester Startwert), einmal mit
AutoRowTable und einmal mit PlaylistTable, und zaehlen die Zeilenzugriffe.

Lauf: py -m pytest tests/test_row_for_key_index.py -q
"""

import os
import random
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QTableWidgetItem
    _QT_OK = True
except Exception:  # pragma: no cover
    _QT_OK = False


def _app():
    return QApplication.instance() or QApplication([])


def _linear(table, key) -> int:
    """Referenz: genau die Suche vor dem 04.12.2026."""
    from musicautomate.gui.widgets.auto_row_table import ROW_KEY_ROLE
    for row in range(table.rowCount()):
        item = table.item(row, 0)
        value = item.data(ROW_KEY_ROLE) if item is not None else None
        if value == key:
            return row
    return -1


# Schluessel, wie sie die Seiten setzen (int-Index, str-Schluessel), dazu die
# Grenzfaelle: gleiche Werte verschiedener Typen (1, "1",
# 1.0, True), None, nicht hashbar (Liste), NaN (nie gleich sich selbst).
_KEYS = [0, 1, 2, 3, 4, 5, "1", "a", "b", 1.0, True, False, 0.0, None,
         (1, "x"), (True, "x"), [1, 2], float("nan")]


def _probe_keys(table):
    from musicautomate.gui.widgets.auto_row_table import ROW_KEY_ROLE
    keys = list(_KEYS) + [7, "zz", (2,), 99.5]
    for row in range(table.rowCount()):
        item = table.item(row, 0)
        if item is not None:
            keys.append(item.data(ROW_KEY_ROLE))
    return keys


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class RowForKeyIndexTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    # -- Hilfen ------------------------------------------------------------

    def _plain_table(self, rows=6, cols=3):
        from musicautomate.gui.widgets.auto_row_table import AutoRowTable
        table = AutoRowTable()
        table.setColumnCount(cols)
        table.setRowCount(rows)
        for row in range(rows):
            for col in range(cols):
                table.setItem(row, col, QTableWidgetItem(f"t{(row * 7) % 5}-{col}"))
            table.set_row_key(row, row)
        table.enable_click_sort(no_sort_cols={2})
        return table

    def _playlist_table(self, rows=6):
        from musicautomate.gui.widgets.playlist_table import PlaylistTable
        table = PlaylistTable()
        table._pool.start = lambda runnable: None   # keine Cover-Downloads
        table.set_tracks(self._tracks(rows, 0))
        return table

    @staticmethod
    def _tracks(count, salt):
        return [
            {"id": f"id{(i + salt) % 4}", "title": f"Titel {(i * 3 + salt) % 7}",
             "artist": f"Artist {i % 3}", "duration_ms": 1000 * ((i * 5 + salt) % 9)}
            for i in range(count)
        ]

    def _assert_same(self, table, step, op):
        for key in _probe_keys(table):
            want = _linear(table, key)
            got = table.row_for_key(key)
            self.assertEqual(got, want, f"Schritt {step} nach {op}: Schluessel {key!r}")

    def _random_ops(self, table, rng, steps, playlist=False):
        """Zufaellige Folge aller Zustandswechsel (Zeilen, Reihenfolge, Spalte 0); nach jedem
        Schritt mal gegen die Referenz pruefen, mal nicht (damit auch Ketten
        von Aenderungen ohne Zwischenabfrage vorkommen)."""
        from musicautomate.gui.widgets.auto_row_table import ROW_KEY_ROLE

        def key():
            return rng.choice(_KEYS)

        def some_row():
            return rng.randrange(table.rowCount()) if table.rowCount() else None

        def header_click():
            table.horizontalHeader().sectionClicked.emit(rng.randrange(table.columnCount()))

        def reapply():
            table.reapply_sort()

        def insert_mid():
            row = rng.randrange(table.rowCount() + 1)
            table.insertRow(row)
            if rng.random() < 0.8:
                table.setItem(row, 0, QTableWidgetItem(f"n{rng.randrange(9)}"))
                table.set_row_key(row, key())
            if table.columnCount() > 1:
                table.setItem(row, 1, QTableWidgetItem(f"m{rng.randrange(9)}"))

        def append():
            row = table.rowCount()
            table.insertRow(row)
            table.set_row_key(row, key())

        def remove():
            row = some_row()
            if row is not None:
                table.removeRow(row)

        def set_rows_zero():
            table.setRowCount(0)

        def set_rows_count():
            table.setRowCount(rng.randrange(0, 9))

        def clear():
            table.clear()

        def clear_contents():
            table.clearContents()

        def refill():
            table.setRowCount(0)
            for row in range(rng.randrange(1, 9)):
                table.insertRow(row)
                table.setItem(row, 0, QTableWidgetItem(f"r{rng.randrange(9)}"))
                table.set_row_key(row, key())
            table.reapply_sort()

        def rekey():
            row = some_row()
            if row is not None:
                table.set_row_key(row, key())

        def raw_setdata():
            row = some_row()
            if row is not None and table.item(row, 0) is not None:
                table.item(row, 0).setData(ROW_KEY_ROLE, key())

        def set_item_col0():
            row = some_row()
            if row is not None:
                item = QTableWidgetItem(f"s{rng.randrange(9)}")
                if rng.random() < 0.6:
                    item.setData(ROW_KEY_ROLE, key())
                table.setItem(row, 0, item)

        def take_item_col0():
            row = some_row()
            if row is not None:
                table.takeItem(row, 0)

        def move_item_col0():
            # Item aus einer Zeile nehmen und in eine andere setzen (Schluessel
            # wandert mit, ohne set_row_key).
            src, dst = some_row(), some_row()
            if src is not None and src != dst:
                item = table.takeItem(src, 0)
                if item is not None:
                    table.setItem(dst, 0, item)

        def text_col0():
            row = some_row()
            if row is not None and table.item(row, 0) is not None:
                table.item(row, 0).setText(f"x{rng.randrange(9)}")

        def other_col():
            row = some_row()
            if row is not None and table.columnCount() > 1:
                col = rng.randrange(1, table.columnCount())
                if rng.random() < 0.5:
                    table.setItem(row, col, QTableWidgetItem(f"o{rng.randrange(9)}"))
                elif table.item(row, col) is not None:
                    table.item(row, col).setText(f"o{rng.randrange(9)}")

        def silent_other_col():
            # Wie genre_page._set_cache_silently: Daten einer anderen Spalte
            # bei blockierten Modell-Signalen.
            row = some_row()
            if row is not None and table.columnCount() > 1 and table.item(row, 1) is not None:
                model = table.model()
                blocked = model.blockSignals(True)
                try:
                    table.item(row, 1).setData(Qt.ItemDataRole.UserRole, f"u{rng.randrange(9)}")
                finally:
                    model.blockSignals(blocked)

        def insert_col0():
            table.insertColumn(0)

        def remove_col0():
            if table.columnCount() > 1:
                table.removeColumn(0)

        ops = [header_click, reapply, insert_mid, append, remove, set_rows_zero,
               set_rows_count, clear, clear_contents, refill, rekey, raw_setdata,
               set_item_col0, take_item_col0, move_item_col0, text_col0, other_col,
               silent_other_col]
        if not playlist:
            # PlaylistTable kennt eine feste Spaltenfolge; Spalten einfuegen/
            # entfernen nur an der schlichten Tabelle.
            ops += [insert_col0, remove_col0]
        else:
            tracks_salt = [0]

            def set_tracks():
                tracks_salt[0] += 1
                table.set_tracks(self._tracks(rng.randrange(0, 9), tracks_salt[0]))

            def insert_track():
                table.insert_track(f"id{rng.randrange(5)}", self._tracks(1, rng.randrange(9))[0])

            def remove_track():
                table.remove_track(f"id{rng.randrange(5)}")

            ops += [set_tracks, insert_track, remove_track]

        for step in range(steps):
            op = rng.choice(ops)
            op()
            if rng.random() < 0.6:
                self._assert_same(table, step, op.__name__)
        self._assert_same(table, steps, "Ende")

    # -- Gleichheit mit der linearen Suche -----------------------------------

    def test_matches_linear_search_over_random_operations_auto_row_table(self):
        """Gleiches Ergebnis wie die lineare Suche nach jeder der zufaellig
        gemischten Operationen (Sortieren, Einfuegen/Entfernen mittendrin,
        setRowCount, clear/clearContents, Neubefuellen, neuer Schluessel,
        setItem/takeItem in Spalte 0, doppelte/None/nicht hashbare/
        gemischte Schluessel)."""
        for seed in range(8):
            with self.subTest(seed=seed):
                table = self._plain_table()
                self._random_ops(table, random.Random(seed), 250)
                table.deleteLater()

    def test_matches_linear_search_over_random_operations_playlist_table(self):
        """Dasselbe mit PlaylistTable (eigene Fuell-/Einfuege-/Entferne-Wege,
        Cover-Spalte 0)."""
        for seed in range(6):
            with self.subTest(seed=seed):
                table = self._playlist_table()
                self._random_ops(table, random.Random(100 + seed), 200, playlist=True)
                table.shutdown_pool()
                table.deleteLater()

    def test_mixed_type_keys_keep_equality_semantics(self):
        """1, 1.0 und True sind unter ``==`` gleich, "1" nicht: es gewinnt
        weiter die ERSTE gleiche Zeile, wie bisher."""
        table = self._plain_table(rows=5)
        for row, key in enumerate(("1", True, 1, 1.0, None)):
            table.set_row_key(row, key)
        self.assertEqual(table.row_for_key(1), 1)
        self.assertEqual(table.row_for_key(1.0), 1)
        self.assertEqual(table.row_for_key(True), 1)
        self.assertEqual(table.row_for_key("1"), 0)
        self.assertEqual(table.row_for_key(None), 4)
        self.assertEqual(table.row_for_key(float("nan")), -1)
        table.set_row_key(1, "b")
        self.assertEqual(table.row_for_key(True), 2)

    def test_key_whose_eq_does_not_match_its_hash_stays_linear(self):
        """Ein Schluessel eigener Klasse, der ``== 5`` ist, aber anders
        hasht: ein dict faende die spaetere Zeile mit 5, ``==`` die erste."""

        class Weird:
            def __eq__(self, other):
                return other == 5

            def __hash__(self):
                return 12345

        table = self._plain_table(rows=5)
        table.set_row_key(0, Weird())
        table.set_row_key(3, 5)
        self.assertEqual(table.row_for_key(5), _linear(table, 5))
        self.assertEqual(table.row_for_key(5), 0)

    def test_key_change_with_blocked_model_signals_is_not_missed(self):
        """set_row_key bei blockierten Modell-Signalen (kein dataChanged):
        die Zuordnung darf trotzdem nicht veralten."""
        table = self._plain_table(rows=5)
        self._warm(table, 3)                        # Zuordnung aufbauen
        self.assertEqual(table.row_for_key(3), 3)
        model = table.model()
        blocked = model.blockSignals(True)
        try:
            table.set_row_key(1, 3)      # Doppel VOR der bisherigen Zeile
            table.set_row_key(4, "neu")  # neuer Schluessel
        finally:
            model.blockSignals(blocked)
        self.assertEqual(table.row_for_key(3), 1)
        self.assertEqual(table.row_for_key("neu"), 4)
        self.assertEqual(table.row_for_key(4), -1)

    def test_stale_hit_and_miss_are_answered_like_linear(self):
        """Schluessel direkt am Item bei blockierten Signalen geaendert (nichts
        meldet es): der Treffer der alten Zuordnung wird an der Zeile
        gegengeprueft, ein fehlender Schluessel linear gesucht."""
        from musicautomate.gui.widgets.auto_row_table import ROW_KEY_ROLE
        table = self._plain_table(rows=5)
        self._warm(table, 2)                        # Zuordnung aufbauen
        self.assertEqual(table.row_for_key(2), 2)
        model = table.model()
        blocked = model.blockSignals(True)
        try:
            table.item(2, 0).setData(ROW_KEY_ROLE, "x")
        finally:
            model.blockSignals(blocked)
        self.assertEqual(table.row_for_key(2), -1)
        self.assertEqual(table.row_for_key("x"), 2)

    # -- Feste Faelle: ein veralteter, aber gegengeprueft "passender" Treffer --
    #
    # Die Gegenpruefung (row_key(row) == key) faengt jeden Eintrag ab, dessen
    # Zeile inzwischen einen ANDEREN Schluessel traegt. Sie faengt NICHT ab,
    # wenn die gespeicherte Zeile noch den Schluessel traegt, aber eine
    # fruehere Zeile ihn jetzt auch hat. Genau diesen Fall bauen die Tests
    # unten fuer jede Art von Aenderung, damit jedes einzelne Verwerfen
    # (Layout-, rows*-Signale, rowCount-Vergleich, blockierte Signale) einen
    # eigenen Test hat (Nachtrag 04.12.2026: ohne sie blieben alle Tests
    # gruen).

    def _warm(self, table, key):
        """row_for_key so oft rufen, bis die Zuordnung steht (sonst prueft
        der Test nur den linearen Weg). Aufgebaut wird erst, wenn seit der
        letzten Aenderung linear mehr als rowCount Zeilen gelesen wurden."""
        for _ in range(table.rowCount() + 2):
            table.row_for_key(key)
            if isinstance(table._key_rows, dict):
                break
        self.assertIsInstance(table._key_rows, dict, "Zuordnung nicht aufgebaut")

    def _dup_table(self, click_first=False):
        """Schluessel [1, 5, 5, 5, 5], Spalte 1 ['c', 'a', 'b', 'd', 'e']: die
        Zuordnung kennt 5 -> Zeile 1. Nach JEDER Sortierung nach Spalte 1
        (auf- oder absteigend) steht der Schluessel 1 in Zeile 2, die erste 5
        in Zeile 0, und Zeile 1 traegt weiter eine 5."""
        from musicautomate.gui.widgets.auto_row_table import AutoRowTable
        table = AutoRowTable()
        table.setColumnCount(2)
        table.setRowCount(5)
        table.enable_click_sort()
        if click_first:
            table.horizontalHeader().sectionClicked.emit(1)
        for row, (key, text) in enumerate(zip((1, 5, 5, 5, 5), "cabde")):
            table.setItem(row, 1, QTableWidgetItem(text))
            table.set_row_key(row, key)
        self._warm(table, 5)
        self.assertEqual(table.row_for_key(5), 1)
        return table

    def _assert_first_five_moved(self, table):
        self.assertEqual([table.row_key(r) for r in range(5)], [5, 5, 1, 5, 5])
        self.assertEqual(table.row_for_key(5), 0)
        self.assertEqual(table.row_for_key(1), 2)

    def test_header_click_moves_duplicate_key_before_known_row(self):
        """Kopfklick sortiert: die erste Zeile mit dem Schluessel ist danach
        eine andere, die bisher gespeicherte traegt ihn noch."""
        table = self._dup_table()
        table.horizontalHeader().sectionClicked.emit(1)
        self._assert_first_five_moved(table)

    def test_reapply_sort_moves_duplicate_key_before_known_row(self):
        """reapply_sort nach dem (Neu-)Befuellen, ebenso."""
        table = self._dup_table(click_first=True)
        table.reapply_sort()
        self._assert_first_five_moved(table)

    def test_sort_items_moves_duplicate_key_before_known_row(self):
        """sortItems direkt (auf- und absteigend), ebenso."""
        for order in (Qt.SortOrder.AscendingOrder, Qt.SortOrder.DescendingOrder):
            with self.subTest(order=order):
                table = self._dup_table()
                table.sortItems(1, order)
                self._assert_first_five_moved(table)

    def test_remove_and_insert_with_same_row_count(self):
        """Zeile 0 entfernen, hinten eine anfuegen: gleiche Zeilenzahl, die
        gespeicherte Zeile 1 traegt weiter eine 5, die erste 5 ist jetzt 0
        (nur die rows*-Signale melden das)."""
        table = self._dup_table()
        table.removeRow(0)
        table.insertRow(table.rowCount())
        self.assertEqual(table.rowCount(), 5)
        self.assertEqual(table.row_for_key(5), 0)
        self.assertEqual(table.row_for_key(1), -1)

    def test_row_removed_while_model_signals_blocked(self):
        """removeRow bei blockierten Modell-Signalen (kein rowsRemoved), erst
        nach dem Freigeben gesucht: die geaenderte Zeilenzahl verraet es."""
        table = self._dup_table()
        model = table.model()
        blocked = model.blockSignals(True)
        try:
            table.removeRow(0)
        finally:
            model.blockSignals(blocked)
        self.assertEqual(table.row_for_key(5), 0)

    def test_sort_while_model_signals_blocked_is_answered_like_linear(self):
        """Sortiert bei blockierten Modell-Signalen und noch WAEHREND der
        Blockade gesucht (die Zeilenzahl bleibt gleich): linear antworten, und
        danach auch."""
        table = self._dup_table()
        model = table.model()
        blocked = model.blockSignals(True)
        try:
            table.sortItems(1, Qt.SortOrder.AscendingOrder)
            self.assertEqual(table.row_for_key(5), 0)
        finally:
            model.blockSignals(blocked)
        self._assert_first_five_moved(table)

    # -- Aufwand -------------------------------------------------------------

    def _count_col0(self, table):
        """table.item zaehlen (nur Spalte 0); liefert (Zaehler, echtes item)."""
        calls = [0]
        real_item = table.item

        def counting_item(row, col):
            if col == 0:
                calls[0] += 1
            return real_item(row, col)

        table.item = counting_item
        return calls, real_item

    def test_alternating_remove_and_lookup_costs_no_more_than_linear(self):
        """Abwechselnd suchen und entfernen (PlaylistTable.remove_track,
        Download-Seite Shift+Entf) darf nicht teurer sein als die lineare
        Suche: die baute keine Zuordnung, sie brach beim Treffer ab.
        Anlass: Nachtrag 04.12.2026, gn2 war hier 2-3 x langsamer, weil
        jeder Aufruf nach removeRow die ganze Zuordnung neu aufbaute."""
        n = 400
        table = self._plain_table(rows=n)
        keys = list(range(n))
        random.Random(3).shuffle(keys)
        calls, real_item = self._count_col0(table)
        linear_cost = 0
        try:
            for key in keys[: n // 2]:
                want = _linear_uncounted(real_item, table.rowCount(), key)
                linear_cost += want + 1
                row = table.row_for_key(key)
                self.assertEqual(row, want)
                table.removeRow(row)
        finally:
            del table.item
        self.assertLessEqual(calls[0], linear_cost,
                             f"{calls[0]} Zugriffe, linear {linear_cost}")

    def test_alternating_insert_and_lookup_costs_no_more_than_linear(self):
        """Abwechselnd einfuegen und suchen (genre_page Neuscan, wenn neue und
        vorhandene Dateien sich abwechseln): hoechstens so teuer wie linear."""
        n = 400
        table = self._plain_table(rows=n)
        calls, real_item = self._count_col0(table)
        linear_cost = 0
        try:
            for i in range(n // 2):
                row = table.rowCount()
                table.insertRow(row)
                table.set_row_key(row, n + i)
                calls[0] -= 1      # der eine Zugriff in set_row_key selbst
                want = _linear_uncounted(real_item, table.rowCount(), 2 * i)
                linear_cost += want + 1
                self.assertEqual(table.row_for_key(2 * i), want)
        finally:
            del table.item
        self.assertLessEqual(calls[0], linear_cost,
                             f"{calls[0]} Zugriffe, linear {linear_cost}")

    def test_two_lookups_per_change_cost_no_more_than_linear(self):
        """Spotify-Swap im Finder (insert_track + remove_track): je Aenderung
        ZWEI Abfragen, dann wieder eine Aenderung. Hoechstens so teuer wie
        linear. Anlass (04.12.2026): die zweite Abfrage baute
        die ganze Zuordnung auf (n/2 + n statt n, gemessen 1,45 x langsamer).
        Absicht: aufbauen erst, wenn seit der letzten Aenderung linear schon
        mehr als rowCount Zeilen gelesen wurden."""
        n = 400
        table = self._plain_table(rows=n)
        rng = random.Random(5)
        calls, real_item = self._count_col0(table)
        linear_cost = 0
        try:
            for i in range(n // 2):
                old = table.row_key(rng.randrange(table.rowCount()))
                calls[0] -= 1      # der Zugriff fuer die Auswahl oben
                row = rng.randrange(table.rowCount() + 1)
                table.insertRow(row)
                table.set_row_key(row, n + i)
                calls[0] -= 1      # der eine Zugriff in set_row_key selbst
                for key in (n + i, old):
                    want = _linear_uncounted(real_item, table.rowCount(), key)
                    linear_cost += want + 1
                    found = table.row_for_key(key)
                    self.assertEqual(found, want)
                table.removeRow(found)          # remove_track: Zeile von old
        finally:
            del table.item
        self.assertLessEqual(calls[0], linear_cost,
                             f"{calls[0]} Zugriffe, linear {linear_cost}")

    def test_arrivals_do_not_cost_n_times_n_row_accesses(self):
        """n Ankuenfte (je row_for_key + Zelle einer anderen Spalte setzen,
        wie _on_waveform/_on_genre/_on_cover_loaded) duerfen nicht n x n
        Zugriffe auf Spalte-0-Items kosten. Gezaehlt, nicht gemessen."""
        n = 400
        table = self._plain_table(rows=n)
        _click = table.horizontalHeader().sectionClicked
        _click.emit(1)                     # nach Spalte 1 sortiert
        keys = list(range(n))
        random.Random(7).shuffle(keys)
        calls = [0]
        real_item = table.item

        def counting_item(row, col):
            if col == 0:
                calls[0] += 1
            return real_item(row, col)

        table.item = counting_item
        try:
            for key in keys:
                row = table.row_for_key(key)
                self.assertEqual(_linear_uncounted(real_item, table.rowCount(), key), row)
                table.setItem(row, 2, QTableWidgetItem(f"genre {key}"))
                table.item(row, 1).setText(f"neu {key}")
        finally:
            del table.item
        self.assertLess(calls[0], 5 * n, f"{calls[0]} Zugriffe fuer {n} Ankuenfte")


def _linear_uncounted(item_of, count, key):
    from musicautomate.gui.widgets.auto_row_table import ROW_KEY_ROLE
    for row in range(count):
        item = item_of(row, 0)
        if item is not None and item.data(ROW_KEY_ROLE) == key:
            return row
        if item is None and key is None:
            return row
    return -1


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
