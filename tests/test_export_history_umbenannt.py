"""Umbenannte Library-Datei wiederfinden (02.12.2026).

Anlass (02.12.2026): eine exportierte Datei wurde in der Library von Hand
umbenannt ("… - The Portal - Techno Version.mp3" -> "… - The Portal (Techno
Version).mp3"); danach fand MusicAutomate sie nicht mehr.

Orte (Stand 02.12.2026), Folge, Ursache:
* core/export_history.py:816 (history_rows): der Verlauf zeigt die
  Zeile gedimmt unter dem alten Namen ("liegt nicht mehr dort"), obwohl die
  Datei im selben Genre-Ordner liegt. Ursache: exists = exakter Dateiname im
  Ordner-Listing (_names_in liefert nur normcase-Namen).
* core/export_history.py:375 (pending_entries): der Track faellt aus
  Auto-Cue heraus (einmal "fehlt" gemeldet, danach ignoriert — keine Cues).
  Ursache: os.path.isfile(entry.dst) auf den aufgezeichneten Namen.

Regel: fehlt die aufgezeichnete Datei, gilt im SELBEN Ordner genau EINE Datei
mit gleichen Artists (Menge), gleichem Basistitel (wortgleich), gleicher
Mix-Angabe und gleicher Endung als dieselbe — ueber core/library_index
(split_artist_title, split_mix, normalize_mix, split_artist_names). Kein oder
mehrere Treffer, oder der Treffer ist selbst Ziel eines anderen aufgezeichneten
Exports: fehlt wie bisher (nicht raten). Nichts wird in die Verlaufsdateien
zurueckgeschrieben.

Lauf: python -m pytest tests/test_export_history_umbenannt.py -q
"""

import functools
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from musicautomate.core import export_history as eh
from musicautomate.core import i18n
from musicautomate.core.i18n import t


NOW = datetime(2026, 12, 2, 12, 0, 0)
OLD = "Artist - The Portal - Techno Version.mp3"
NEW = "Artist - The Portal (Techno Version).mp3"


class _Tmp(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.hist = self.root / "appdata" / "export_history.jsonl"
        self.lib = self.root / "Library"
        self.lib.mkdir()
        self.shared = self.root / "newTracks" / ".musicautomate" / "export_history"
        patcher = mock.patch.object(eh, "_REPORTED_MISSING", set())
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self._tmp.cleanup()

    def _track(self, name: str, genre: str = "Techno") -> str:
        folder = self.lib / genre
        folder.mkdir(parents=True, exist_ok=True)
        p = folder / name
        p.write_bytes(b"AUDIO")
        return str(p)

    def _record(self, dst: str, when=None, genre: str = "Techno"):
        self.assertTrue(eh.record_export(
            dst, filename=os.path.basename(dst), genre=genre, src=None,
            overwritten=False, path=self.hist, when=when or NOW - timedelta(days=1),
        ))

    def _exported_then_renamed(self, old: str = OLD, new: str = NEW, genre: str = "Techno") -> tuple[str, str]:
        """Export aufzeichnen, dann im selben Ordner umbenennen (wie der Nutzer)."""
        dst = self._track(old, genre)
        self._record(dst, genre=genre)
        target = os.path.join(os.path.dirname(dst), new)
        os.rename(dst, target)
        return dst, target

    def _rows(self, **kwargs):
        kwargs.setdefault("path", self.hist)
        kwargs.setdefault("shared_dir", None)
        return eh.history_rows(str(self.lib), **kwargs)

    def _row(self, **kwargs):
        (row,) = self._rows(**kwargs)
        return row

    def _pending(self, **kw):
        kw.setdefault("now", NOW)
        kw.setdefault("path", self.hist)
        kw.setdefault("backfill", False)
        return eh.pending_entries(str(self.lib), **kw)

    def _assert_missing(self, row, recorded: str):
        self.assertIs(row.exists, False)
        self.assertEqual(row.filename, recorded)
        self.assertEqual(os.path.basename(row.path), recorded)
        self.assertEqual(row.renamed_from, "")


# ----------------------------------------------------------------------
# Verlauf (history_rows)
# ----------------------------------------------------------------------

class HistoryRowsRenamedTests(_Tmp):
    def test_leitfall_dash_to_brackets_is_found_under_the_new_name(self):
        """export_history.py:816: die umbenannte Datei stand gedimmt
        unter dem alten Namen da (exists=False). Jetzt: neuer Name und Pfad,
        exists=True; dst bleibt das aufgezeichnete Ziel."""
        old_path, new_path = self._exported_then_renamed()
        row = self._row()
        self.assertIs(row.exists, True)
        self.assertEqual(row.filename, NEW)
        self.assertEqual(row.path, new_path)
        self.assertEqual(row.dst, os.path.abspath(old_path))
        self.assertEqual(row.renamed_from, OLD)
        self.assertFalse(row.foreign)

    def test_tooltip_names_the_recorded_name(self):
        """Der Tooltip der Zeile sagt, unter welchem Namen exportiert wurde
        (t() beim Aufruf, mit _EN)."""
        self._exported_then_renamed()
        row = self._row()
        self.assertEqual(row.renamed_note, t("Umbenannt (aufgezeichnet als: {name})").format(name=OLD))
        with mock.patch.object(i18n, "_current_language", "en"):
            self.assertEqual(row.renamed_note, f"Renamed (recorded as: {OLD})")
        plain = self._rows(check_exists=False)[0]
        self.assertEqual(plain.renamed_note, "")

    def test_brackets_to_dash_is_found_too(self):
        """Die andere Richtung: '(Techno Version)' -> '- Techno Version'."""
        _old, new_path = self._exported_then_renamed(old=NEW, new=OLD)
        row = self._row()
        self.assertEqual((row.filename, row.path, row.exists, row.renamed_from), (OLD, new_path, True, NEW))

    def test_other_case_is_found(self):
        """Gross/Klein in Artist, Titel und Mix zaehlt nicht."""
        renamed = "artist - THE portal (techno version).mp3"
        _old, new_path = self._exported_then_renamed(new=renamed)
        row = self._row()
        self.assertEqual((row.filename, row.path, row.exists), (renamed, new_path, True))

    def test_case_only_rename_is_found(self):
        """Nur die Schreibweise geaendert (unter Windows ohnehin derselbe Name)."""
        renamed = "ARTIST - THE PORTAL - TECHNO VERSION.mp3"
        _old, new_path = self._exported_then_renamed(new=renamed)
        row = self._row()
        self.assertEqual((row.filename, row.path, row.exists), (renamed, new_path, True))

    def test_artist_order_and_separators_do_not_matter(self):
        """Artists als Menge: 'A & B' == 'B, A'."""
        _old, new_path = self._exported_then_renamed(
            old="Alpha & Beta - Song - Extended Mix.mp3", new="Beta, Alpha - Song (Extended Mix).mp3")
        row = self._row()
        self.assertEqual((row.path, row.exists), (new_path, True))

    def test_original_mix_counts_as_no_mix(self):
        """normalize_mix: 'Original Mix' == kein Mix (Beatport-Konvention, wie
        der Library-Abgleich) — 'Titel (Original Mix)' und 'Titel' sind
        dieselbe Aufnahme."""
        _old, new_path = self._exported_then_renamed(
            old="Artist - The Portal (Original Mix).mp3", new="Artist - The Portal.mp3")
        row = self._row()
        self.assertEqual((row.path, row.exists), (new_path, True))

    def test_two_candidates_mean_missing(self):
        """Zwei Dateien derselben Identitaet im Ordner: nicht raten."""
        self._exported_then_renamed()
        self._track("Artist - The-Portal (Techno Version).mp3")
        self._assert_missing(self._row(), OLD)

    def _assert_cases_missing(self, cases):
        """Jeder Fall in einem eigenen Genre-Ordner (die Regel sucht nur im
        selben Ordner, die Faelle stoeren sich nicht)."""
        for i, (old, other) in enumerate(cases):
            self._exported_then_renamed(old=old, new=other, genre=f"G{i}")
        by_genre = {r.genre: r for r in self._rows()}
        self.assertEqual(len(by_genre), len(cases))
        for i, (old, other) in enumerate(cases):
            with self.subTest(old=old, other=other):
                self._assert_missing(by_genre[f"G{i}"], old)

    def test_other_mix_in_the_folder_means_missing(self):
        """'Original Mix' und 'Extended Mix' desselben Titels fallen nie
        zusammen — in keiner Richtung, auch nicht 'Techno Version' und
        'Techno Mix'."""
        self._assert_cases_missing([
            ("Artist - The Portal (Original Mix).mp3", "Artist - The Portal (Extended Mix).mp3"),
            ("Artist - The Portal (Extended Mix).mp3", "Artist - The Portal (Original Mix).mp3"),
            ("Artist - The Portal.mp3", "Artist - The Portal (Extended Mix).mp3"),
            ("Artist - The Portal (Extended Mix).mp3", "Artist - The Portal.mp3"),
            (OLD, "Artist - The Portal (Techno Mix).mp3"),
            ("Artist - The Portal (Radio Edit).mp3", "Artist - The Portal (Extended Mix).mp3"),
        ])

    def test_other_artist_means_missing(self):
        """Anderer Artist, zusaetzlicher oder fehlender Artist: fehlt."""
        self._assert_cases_missing([
            (OLD, "Other - The Portal (Techno Version).mp3"),
            (OLD, "Artist, Guest - The Portal (Techno Version).mp3"),
            (OLD, "Artist feat. Guest - The Portal (Techno Version).mp3"),
            ("Alpha & Beta - Song.mp3", "Alpha - Song.mp3"),
        ])

    def test_changed_title_means_missing(self):
        """Grenze: Titel geaendert (ein Wort mehr/weniger, Tippfehler) -> fehlt."""
        self._assert_cases_missing([
            (OLD, "Artist - The Portal 2 (Techno Version).mp3"),
            (OLD, "Artist - Portal (Techno Version).mp3"),
            (OLD, "Artist - The Portl (Techno Version).mp3"),
        ])

    def test_other_extension_means_missing(self):
        """Gleiche Endung: aus der MP3 wurde eine FLAC (konvertiert) -> fehlt."""
        self._exported_then_renamed(new="Artist - The Portal (Techno Version).flac")
        self._assert_missing(self._row(), OLD)

    def test_extension_case_does_not_matter(self):
        _old, new_path = self._exported_then_renamed(new="Artist - The Portal (Techno Version).MP3")
        self.assertEqual(self._row().path, new_path)

    def test_candidate_that_is_another_recorded_export_means_missing(self):
        """Der einzige Kandidat ist selbst Ziel eines anderen Exports (eigene
        Zeile im Verlauf): nicht uebernehmen — die alte Zeile bleibt 'fehlt',
        die andere Zeile ist unveraendert da."""
        old_path, _new = self._exported_then_renamed()
        self._record(self._track(NEW), when=NOW)
        rows = self._rows()
        self.assertEqual([(r.filename, r.exists, r.renamed_from) for r in rows],
                         [(NEW, True, ""), (OLD, False, "")])

    def test_candidate_recorded_by_another_computer_means_missing(self):
        self._exported_then_renamed()
        foreign = "Q:\\Musik\\Library\\Techno\\" + NEW
        self.shared.mkdir(parents=True)
        (self.shared / "STUDIOLAPTOP.jsonl").write_text(json.dumps({
            "v": 1, "ts": "2026-11-30T10:00:00", "host": "STUDIOLAPTOP", "filename": NEW, "src": None,
            "dst": foreign, "genre": "Techno", "ext": ".mp3", "overwritten": False, "size": None,
            "mtime_ns": None, "source": "export"}) + "\n", encoding="utf-8")
        rows = self._rows(shared_dir=self.shared)
        by_host = {r.host: r for r in rows}
        self._assert_missing(by_host[eh.current_host()], OLD)
        self.assertIs(by_host["STUDIOLAPTOP"].exists, True)

    def test_same_target_exported_twice_both_rows_follow_the_rename(self):
        """Zwei Exporte auf dasselbe Ziel (neu + ueberschrieben) sind kein
        'anderer' Export — beide Zeilen finden die umbenannte Datei."""
        dst = self._track(OLD)
        self._record(dst, when=NOW - timedelta(days=3))
        self._record(dst, when=NOW - timedelta(days=1))
        os.rename(dst, os.path.join(os.path.dirname(dst), NEW))
        rows = self._rows()
        self.assertEqual([(r.filename, r.exists) for r in rows], [(NEW, True), (NEW, True)])

    def test_moved_to_another_genre_folder_means_missing(self):
        """Grenze: gesucht wird nur im selben Ordner."""
        dst = self._track(OLD)
        self._record(dst)
        (self.lib / "Trance").mkdir()
        os.rename(dst, self.lib / "Trance" / NEW)
        self._assert_missing(self._row(), OLD)

    def test_name_without_artist_title_scheme_means_missing(self):
        """Ohne 'Artist - Titel' gibt es keine Identitaet — nicht raten (weder
        fuer den aufgezeichneten Namen noch fuer einen Kandidaten)."""
        self._assert_cases_missing([
            ("The Portal (Techno Version).mp3", "The Portal - Techno Version.mp3"),
            ("Artist - .mp3", "Artist.mp3"),
            (OLD, "The Portal (Techno Version).mp3"),
        ])

    def test_unreachable_library_leaves_exists_unknown(self):
        """Cloud-Laufwerk nicht eingebunden: weiter None, kein Suchen."""
        self._exported_then_renamed()
        rows = eh.history_rows(str(self.root / "nicht eingebunden"), path=self.hist, shared_dir=None)
        self.assertEqual([(r.filename, r.exists, r.renamed_from) for r in rows], [(OLD, None, "")])

    def test_unreadable_folder_leaves_exists_unknown(self):
        self._exported_then_renamed()

        def broken(path):
            raise PermissionError("gesperrt")

        with mock.patch.object(eh.os, "scandir", broken):
            row = self._row()
        self.assertEqual((row.filename, row.exists), (OLD, None))

    def test_foreign_export_is_found_renamed_in_this_library(self):
        """Fremder Rechner: sein Ziel wird auf diese Library umgesetzt
        (local_path); liegt die Datei hier umbenannt, gilt dieselbe Regel —
        die Zeile bleibt 'foreign'."""
        new_path = self._track(NEW)
        foreign = "Q:\\Musik\\Library\\Techno\\" + OLD
        self.shared.mkdir(parents=True)
        (self.shared / "STUDIOLAPTOP.jsonl").write_text(json.dumps({
            "v": 1, "ts": "2026-11-30T10:00:00", "host": "STUDIOLAPTOP", "filename": OLD, "src": None,
            "dst": foreign, "genre": "Techno", "ext": ".mp3", "overwritten": False, "size": None,
            "mtime_ns": None, "source": "export"}) + "\n", encoding="utf-8")
        row = self._row(shared_dir=self.shared)
        self.assertEqual((row.filename, row.path, row.exists, row.foreign, row.dst),
                         (NEW, new_path, True, True, foreign))
        self.assertEqual(row.renamed_from, OLD)

    def test_foreign_export_without_a_renamed_file_stays_foreign_missing(self):
        foreign = "Q:\\Musik\\Library\\Techno\\" + OLD
        (self.lib / "Techno").mkdir()
        self.shared.mkdir(parents=True)
        (self.shared / "STUDIOLAPTOP.jsonl").write_text(json.dumps({
            "v": 1, "ts": "2026-11-30T10:00:00", "host": "STUDIOLAPTOP", "filename": OLD, "src": None,
            "dst": foreign, "genre": "Techno", "ext": ".mp3", "overwritten": False, "size": None,
            "mtime_ns": None, "source": "export"}) + "\n", encoding="utf-8")
        row = self._row(shared_dir=self.shared)
        self.assertEqual((row.exists, row.foreign, row.renamed_from), (False, True, ""))

    def test_one_directory_listing_per_folder_with_renamed_files(self):
        """Cloud-Laufwerk: auch mit Umbenannten EIN Listing je Genre-Ordner, kein
        Dateisystem-Aufruf je Zeile."""
        for i in range(4):
            self._exported_then_renamed(old=f"T - Song {i} - Techno Version.mp3",
                                        new=f"T - Song {i} (Techno Version).mp3")
        for i in range(3):
            self._exported_then_renamed(old=f"R - Song {i} - Extended Mix.mp3",
                                        new=f"R - Song {i} (Extended Mix).mp3", genre="Trance")
        self._record(self._track("T - Da.mp3"))
        real = os.scandir
        seen = []

        def counting(path):
            seen.append(os.path.basename(str(path)))
            return real(path)

        with mock.patch.object(eh.os, "scandir", counting), \
                mock.patch.object(eh.os.path, "isfile", side_effect=AssertionError("kein isfile je Zeile")), \
                mock.patch.object(eh.os.path, "exists", side_effect=AssertionError("kein exists je Zeile")):
            rows = self._rows()
        self.assertEqual(len(rows), 8)
        self.assertTrue(all(r.exists for r in rows))
        self.assertEqual(sum(1 for r in rows if r.renamed_from), 7)
        self.assertEqual(sorted(seen), ["Techno", "Trance"])

    def test_nothing_is_written_back(self):
        """Die Verlaufsdateien sind ein Einweg-Spiegel: die Zuordnung passiert
        bei jedem Laden, nichts wird zurueckgeschrieben."""
        self._exported_then_renamed()

        def load():
            return eh.load_history(str(self.lib), path=self.hist, shared_dir=self.shared,
                                   log_file=self.root / "kein.log")

        own = self.shared / f"{eh.current_host()}.jsonl"
        rows = load()     # erster Lauf: Log-Uebernahme (Kopfzeile) + Spiegeln
        self.assertEqual([(r.filename, r.exists) for r in rows], [(NEW, True)])
        before = (self.hist.read_bytes(), own.read_bytes())
        self.assertNotIn(b"(Techno Version)", before[0] + before[1])
        self.assertEqual([(r.filename, r.exists) for r in load()], [(NEW, True)])
        self.assertEqual((self.hist.read_bytes(), own.read_bytes()), before)
        self.assertEqual(sorted(p.name for p in self.shared.iterdir()), [own.name])


# ----------------------------------------------------------------------
# Auto-Cue (pending_entries)
# ----------------------------------------------------------------------

class PendingEntriesRenamedTests(_Tmp):
    def test_leitfall_comes_back_with_the_new_path(self):
        """export_history.py:375: der umbenannte Track fiel aus Auto-Cue
        heraus (einmal 'fehlt' gemeldet, dann ignoriert). Jetzt kommt der
        Eintrag mit dem NEUEN Pfad und Namen zurueck — ohne Meldung."""
        _old, new_path = self._exported_then_renamed()
        reported = []
        mp3, other = self._pending(on_missing=reported.append)
        self.assertEqual([(e.dst, e.filename) for e in mp3], [(new_path, NEW)])
        self.assertEqual(other, [])
        self.assertEqual(reported, [])
        self.assertEqual(mp3[0].dateiliste_entry()["path"], new_path)
        self.assertEqual(mp3[0].key, eh.dst_key(new_path))

    def test_other_formats_follow_the_rename_too(self):
        _old, new_path = self._exported_then_renamed(
            old="Artist - Song - Extended Mix.flac", new="Artist - Song (Extended Mix).flac")
        mp3, other = self._pending()
        self.assertEqual((mp3, [e.dst for e in other]), ([], [new_path]))

    def test_no_match_is_reported_once_as_before(self):
        self._exported_then_renamed(new="Artist - The Portal (Extended Mix).mp3")
        reported = []
        self.assertEqual(self._pending(on_missing=reported.append), ([], []))
        self.assertEqual(self._pending(on_missing=reported.append), ([], []))
        self.assertEqual([e.filename for e in reported], [OLD])

    def test_two_candidates_are_reported_missing(self):
        self._exported_then_renamed()
        self._track("Artist - The-Portal (Techno Version).mp3")
        reported = []
        self.assertEqual(self._pending(on_missing=reported.append), ([], []))
        self.assertEqual([e.filename for e in reported], [OLD])

    def test_candidate_that_is_another_recorded_export_is_not_taken(self):
        """Auch ein Export ausserhalb des 180-Tage-Fensters zaehlt als
        'eigener Export' der Datei."""
        self._exported_then_renamed()
        self._record(self._track(NEW), when=NOW - timedelta(days=400))
        reported = []
        self.assertEqual(self._pending(on_missing=reported.append), ([], []))
        self.assertEqual([e.filename for e in reported], [OLD])

    def test_two_missing_exports_of_one_track_come_back_once(self):
        """Zwei aufgezeichnete Namen desselben Tracks, beide weg, eine Datei:
        EIN Eintrag (der juengste Export), keine doppelte Datei in der
        Dateiliste fuer autocue."""
        a = self._track("Artist - The Portal - Techno Version.mp3")
        b = self._track("Artist - The Portal (Techno  Version).mp3")
        self._record(a, when=NOW - timedelta(days=5))
        self._record(b, when=NOW - timedelta(days=2))
        os.remove(a)
        os.rename(b, os.path.join(os.path.dirname(b), NEW))
        reported = []
        mp3, _ = self._pending(on_missing=reported.append)
        self.assertEqual([(e.dst, e.ts) for e in mp3],
                         [(os.path.join(os.path.dirname(b), NEW),
                           (NOW - timedelta(days=2)).isoformat(timespec="seconds"))])
        self.assertEqual(reported, [])

    def test_listing_only_for_folders_with_missing_files(self):
        """Ein Listing je Ordner mit fehlenden Dateien, nicht je Eintrag; ein
        Ordner ohne fehlende Datei wird nicht gelistet."""
        for i in range(3):
            self._exported_then_renamed(old=f"T - Song {i} - Techno Version.mp3",
                                        new=f"T - Song {i} (Techno Version).mp3")
        for i in range(2):
            self._record(self._track(f"R - Song {i}.mp3", genre="Trance"), genre="Trance")
        real = os.scandir
        seen = []

        def counting(path):
            seen.append(os.path.basename(str(path)))
            return real(path)

        with mock.patch.object(eh.os, "scandir", counting):
            mp3, _ = self._pending()
        self.assertEqual(len(mp3), 5)
        self.assertEqual(seen, ["Techno"])

    def test_nothing_is_written_back(self):
        self._exported_then_renamed()
        before = self.hist.read_bytes()
        mp3, _ = self._pending()
        self.assertEqual([e.filename for e in mp3], [NEW])
        self.assertEqual(self.hist.read_bytes(), before)
        self.assertEqual([e.filename for e in eh.load(self.hist)], [OLD])

    def test_auto_cue_rows_show_the_renamed_file(self):
        """Weitere Nutzer: Auto-Cue (autocue_service._status_prepare ->
        Dateiliste fuer autocue und Zeilen der Tabelle) bekommt den neuen Pfad
        und Namen; die Standard-Reihenfolge haengt an der Exportzeit."""
        from musicautomate.core import autocue_rows
        from musicautomate.gui.widgets import autocue_service
        # Echte Uhr: _status_prepare nimmt das 180-Tage-Fenster ab jetzt.
        when = datetime.now().replace(microsecond=0) - timedelta(hours=1)
        dst = self._track(OLD)
        self._record(dst, when=when)
        new_path = os.path.join(os.path.dirname(dst), NEW)
        os.rename(dst, new_path)
        history = type("H", (), {"pending_entries": staticmethod(functools.partial(
            eh.pending_entries, path=self.hist, backfill=False))})()
        prepared = autocue_service._status_prepare(history, str(self.lib))
        self.assertEqual([e["path"] for e in prepared["entries"]], [new_path])
        (row,) = autocue_rows.build_rows(prepared["export_rows"], [], str(self.lib))
        self.assertEqual((row.path, row.name, row.state, row.exists),
                         (new_path, NEW[:-4], autocue_rows.STATE_NOT_CHECKED, True))
        self.assertEqual(row.exported_at, when.isoformat(timespec="seconds"))


# ----------------------------------------------------------------------
# Ansicht (export_history_view): Tooltip aus HistoryRow, nicht gedimmt
# ----------------------------------------------------------------------

class HistoryViewRenamedTests(_Tmp):
    def test_renamed_row_is_not_dimmed_and_explains_the_rename(self):
        """export_history_view.set_rows: die Zeile einer umbenannten Datei ist
        normal (nicht gedimmt, nicht als 'liegt nicht mehr dort' gezaehlt) und
        nennt im Tooltip den aufgezeichneten Namen (HistoryRow.renamed_note)."""
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from musicautomate.gui.widgets.export_history_view import MISSING_COLOR, ExportHistoryView
        QApplication.instance() or QApplication([])
        patcher = mock.patch.object(i18n, "_current_language", "de")
        patcher.start()
        self.addCleanup(patcher.stop)
        self._exported_then_renamed()
        gone = self._track("Weg - Track.mp3")
        self._record(gone, when=NOW - timedelta(days=2))
        os.remove(gone)
        rows = self._rows()
        view = ExportHistoryView()
        self.addCleanup(view.deleteLater)
        view.set_rows(rows)
        table = view.table
        texts = {table.item(r, view.COL_FILE).text(): r for r in range(table.rowCount())}
        self.assertEqual(sorted(texts), sorted([NEW, "Weg - Track.mp3"]))
        item = table.item(texts[NEW], view.COL_FILE)
        self.assertEqual(item.toolTip(), t("Umbenannt (aufgezeichnet als: {name})").format(name=OLD))
        self.assertNotEqual(item.foreground().color().name(), MISSING_COLOR)
        self.assertTrue(view.info_text().endswith(t("1 Datei liegt nicht mehr dort")))


class WordOrderIdentityTests(_Tmp):
    """export_history.py:791 (_identity) mit library_index.py:140 (_title_words),
    Gegenpruefung 03.12.2026: die Identitaet nahm die Titelwoerter
    als SORTIERTE Menge ohne 'and' (Form des Library-Abgleichs). Fehlte die
    aufgezeichnete Datei, wurde eine ANDERE Datei mit vertauschten Woertern
    bzw. mit zusaetzlichem 'and' als 'umbenannt' zugeordnet — falsche Datei im
    Verlauf und in Auto-Cue. Fuer die Identitaet einer Datei zaehlt die
    Wortfolge; lieber 'fehlt' als eine falsche Datei."""

    def test_swapped_words_are_not_the_same_track(self):
        self._exported_then_renamed(old="A - Love Me.mp3", new="A - Me Love.mp3")
        self._assert_missing(self._row(), "A - Love Me.mp3")
        self.assertEqual(self._pending(), ([], []))

    def test_extra_and_is_not_the_same_track(self):
        self._exported_then_renamed(old="A - Rock Roll.mp3", new="A - Rock and Roll.mp3")
        self._assert_missing(self._row(), "A - Rock Roll.mp3")
        self.assertEqual(self._pending(), ([], []))

    def test_same_words_in_order_still_match(self):
        """Gegenprobe: Schreibweise (Gross/Klein, Akzente, Apostrophe,
        Satzzeichen) zaehlt weiter nicht."""
        _old, new_path = self._exported_then_renamed(
            old="A - Don't Stop Me - Techno Version.mp3", new="A - DON’T stop-me (techno version).mp3")
        row = self._row()
        self.assertEqual((row.path, row.exists), (new_path, True))


class NachtragTests(_Tmp):
    """Hinweise des Nachtrags vom 03.12.2026."""

    def test_ampersand_and_and_are_the_same_title(self):
        """library_index._title_word_sequence: seit die Identitaet die
        Wortfolge MIT 'and' nimmt, galt 'Rock & Roll' nicht mehr als 'Rock and
        Roll' ('&' ist kein Wort) — die umbenannte Datei erschien als 'fehlt'.
        Ein alleinstehendes '&' zaehlt jetzt als 'and'; 'Rock Roll' bleibt
        ein anderer Titel."""
        _old, new_path = self._exported_then_renamed(old="A - Rock & Roll.mp3", new="A - Rock and Roll.mp3")
        row = self._row()
        self.assertEqual((row.path, row.exists), (new_path, True))


if __name__ == "__main__":
    unittest.main()
