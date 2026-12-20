"""Playlist-Ansicht im Downloader/Extended Finder: nicht anklickbar, der LAUF
waehlt die Kacheln an (09.10.2026).

- PlaylistTiles/PlaylistTable.set_track_state(): "active" (weiss, scrollt in
  den Bildbereich), "done" (gruen), "skip" (grau), "warn" (gelb), "bad" (rot);
  Badge-Label aus dem Core; override=False laesst abgeschlossene Zustaende.
- Kacheln/Zeilen sind nicht selektierbar (NoSelection, kein Fokus).
- Downloader: _resolve_track (zotify-Name -> Playlist-Eintrag), _notify_state
  mit Terminal-Regel (done/skip bleiben), _verify_one meldet done/warn.
- ExtendedFinder._process_track meldet active -> done/bad/warn/skip.
- Worker reichen track_state_cb als Signal(str, str, str) durch.

Lauf: py -m pytest tests/test_playlist_track_state.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import threading
import unittest
from threading import Event
from types import SimpleNamespace
from unittest import mock

try:
    from PySide6.QtWidgets import QApplication, QAbstractItemView
    from PySide6.QtCore import Qt
    _QT_OK = True
except Exception:
    _QT_OK = False


TRACKS = [
    {"id": "idA", "title": "Alpha - Extended Mix", "artist": "ArtistA", "duration_ms": 200_000, "cover_url": None},
    {"id": "idB", "title": "Beta", "artist": "ArtistB", "duration_ms": 180_000, "cover_url": None},
    {"id": "idA", "title": "Alpha - Extended Mix", "artist": "ArtistA", "duration_ms": 200_000, "cover_url": None},
    {"id": "idC", "title": "Gamma", "artist": "ArtistC", "duration_ms": 100_000, "cover_url": None},
    {"id": "", "title": "Local", "artist": "X", "duration_ms": 1000, "cover_url": None},
]


# ---------------------------------------------------------------------------
# PlaylistTiles
# ---------------------------------------------------------------------------

@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class PlaylistTilesStateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _tiles(self):
        from musicautomate.gui.widgets.beatport_widgets import PlaylistTiles
        tiles = PlaylistTiles()
        tiles._pool.start = lambda runnable: None
        tiles.set_tracks(TRACKS)
        self.addCleanup(lambda: (tiles.setParent(None), tiles.deleteLater()))
        return tiles

    def test_nicht_anklickbar(self):
        tiles = self._tiles()
        self.assertEqual(tiles.selectionMode(), QAbstractItemView.SelectionMode.NoSelection)
        self.assertEqual(tiles.focusPolicy(), Qt.FocusPolicy.NoFocus)
        tiles.item(0).setSelected(True)
        self.assertEqual(tiles.selectedItems(), [])
        self.assertEqual(tiles.selected_track_ids(), [])

    def test_state_setzt_rolle_und_badge_auf_allen_dubletten(self):
        from musicautomate.gui.widgets.beatport_widgets import (
            STATE_ROLE, BADGE_LABEL_ROLE, BADGE_VARIANT_ROLE,
        )
        tiles = self._tiles()
        self.assertEqual(tiles.set_track_state("idA", "done", "Geladen"), 2)
        for i in (0, 2):
            self.assertEqual(tiles.item(i).data(STATE_ROLE), "done")
            self.assertEqual(tiles.item(i).data(BADGE_LABEL_ROLE), "Geladen")
            self.assertEqual(tiles.item(i).data(BADGE_VARIANT_ROLE), "neu")
        self.assertIsNone(tiles.item(1).data(STATE_ROLE))
        self.assertEqual(tiles.track_state("idA"), "done")
        self.assertEqual(tiles.track_state("idB"), "")

    def test_unbekannte_id_leere_id_und_unbekannter_zustand(self):
        from musicautomate.gui.widgets.beatport_widgets import STATE_ROLE, BADGE_LABEL_ROLE
        tiles = self._tiles()
        self.assertEqual(tiles.set_track_state("nope", "done", "x"), 0)
        self.assertEqual(tiles.set_track_state("", "done", "x"), 0, "leere ID trifft keine ID-losen Kacheln")
        self.assertEqual(tiles.track_state(""), "")
        tiles.set_track_state("idB", "bad", "Kein Ersatz")
        # Unbekannter Zustand -> Reset (Rolle leer, Badge weg)
        self.assertEqual(tiles.set_track_state("idB", "whatever"), 1)
        self.assertEqual(tiles.item(1).data(STATE_ROLE), "")
        self.assertIsNone(tiles.item(1).data(BADGE_LABEL_ROLE))

    def test_state_ohne_label_laesst_badge_stehen(self):
        from musicautomate.gui.widgets.beatport_widgets import BADGE_LABEL_ROLE
        tiles = self._tiles()
        tiles.set_track_state("idB", "active", "Läuft")
        tiles.set_track_state("idB", "done")
        self.assertEqual(tiles.item(1).data(BADGE_LABEL_ROLE), "Läuft")

    def test_override_false_laesst_abgeschlossene_zustaende(self):
        tiles = self._tiles()
        tiles.set_track_state("idB", "active", "Läuft")
        self.assertEqual(tiles.set_track_state("idB", "done", "Entfernt", override=False), 1,
                         "active ist nicht abgeschlossen -> wird ersetzt")
        self.assertEqual(tiles.track_state("idB"), "done")
        tiles.set_track_state("idC", "skip", "In Library")
        self.assertEqual(tiles.set_track_state("idC", "done", "Entfernt", override=False), 0)
        self.assertEqual(tiles.track_state("idC"), "skip")
        tiles.set_track_state("idC", "done", "Upgrade")  # override=True gewinnt
        self.assertEqual(tiles.track_state("idC"), "done")

    def test_active_scrollt_in_den_bildbereich(self):
        tiles = self._tiles()
        tiles.resize(400, 120)
        tiles.show()
        with mock.patch.object(tiles, "scrollToItem") as scroll:
            tiles.set_track_state("idA", "active", "Läuft")
            scroll.assert_called_once()
            self.assertIs(scroll.call_args[0][0], tiles.item(0), "erste Kachel des Tracks")
            scroll.reset_mock()
            tiles.set_track_state("idA", "done", "Geladen")
            scroll.assert_not_called()

    def test_zustand_wandert_mit_insert_und_remove(self):
        tiles = self._tiles()
        tiles.set_track_state("idC", "done", "Upgrade")
        tiles.insert_track("idC", {"id": "idN", "title": "Neu", "artist": "A", "duration_ms": 1, "cover_url": None})
        self.assertEqual(tiles.track_state("idC"), "done")
        self.assertEqual(tiles.track_state("idN"), "")
        tiles.remove_track("idB")
        self.assertEqual(tiles.track_state("idC"), "done")
        tiles.clear_tracks()
        self.assertEqual(tiles.track_state("idC"), "")

    def test_delegate_malt_jeden_zustand(self):
        from musicautomate.gui.widgets.beatport_widgets import TRACK_STATES, TERMINAL_STATES, STATE_BADGE_VARIANTS
        from PySide6.QtTest import QTest
        self.assertEqual(set(STATE_BADGE_VARIANTS), set(TRACK_STATES))
        self.assertTrue(TERMINAL_STATES <= set(TRACK_STATES))
        self.assertNotIn("active", TERMINAL_STATES)
        tiles = self._tiles()
        tiles.resize(900, 600)
        tiles.show()
        ids = ["idA", "idB", "idC"]
        for tid, state in zip(ids, ("active", "done", "skip")):
            tiles.set_track_state(tid, state, state.upper())
        QTest.qWait(30)
        self.assertFalse(tiles.grab().isNull())
        for tid, state in zip(ids, ("warn", "bad", "")):
            tiles.set_track_state(tid, state, state.upper())
        QTest.qWait(30)
        self.assertFalse(tiles.grab().isNull())


# ---------------------------------------------------------------------------
# PlaylistTable (Fallback ohne Kacheln; SkipListDialog bleibt selektierbar)
# ---------------------------------------------------------------------------

@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class PlaylistTableStateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _table(self, selectable=False):
        from musicautomate.gui.widgets.playlist_table import PlaylistTable
        table = PlaylistTable(selectable=selectable)
        table._pool.start = lambda runnable: None
        table.set_tracks(TRACKS)
        self.addCleanup(lambda: (table.setParent(None), table.deleteLater()))
        return table

    def test_selectable_schalter(self):
        table = self._table(selectable=False)
        self.assertEqual(table.selectionMode(), QAbstractItemView.SelectionMode.NoSelection)
        self.assertEqual(table.focusPolicy(), Qt.FocusPolicy.NoFocus)
        table.selectRow(1)
        self.assertEqual(table.selectionModel().selectedRows(), [])
        dialog_table = self._table(selectable=True)
        self.assertNotEqual(dialog_table.selectionMode(), QAbstractItemView.SelectionMode.NoSelection)
        dialog_table.selectRow(1)
        self.assertEqual(len(dialog_table.selectionModel().selectedRows()), 1)

    def test_state_faerbt_zeile_und_setzt_tooltip(self):
        from musicautomate.gui.widgets.beatport_widgets import TRACK_STATES
        table = self._table()
        self.assertEqual(table.set_track_state("idA", "done", "Geladen"), 2)
        for row in (0, 2):
            for col in range(table.columnCount()):
                color = table.item(row, col).background().color()
                self.assertEqual((color.red(), color.green(), color.blue()),
                                 (TRACK_STATES["done"][0].red(), TRACK_STATES["done"][0].green(), TRACK_STATES["done"][0].blue()))
                self.assertGreater(color.alpha(), TRACK_STATES["done"][0].alpha(), "Zeilen etwas kraeftiger als der Kachel-Halo")
            self.assertEqual(table.item(row, table.COL_TITLE).toolTip(), "Geladen")
        self.assertEqual(table.item(1, 0).background().style(), Qt.BrushStyle.NoBrush)
        self.assertEqual(table.track_state("idA"), "done")
        self.assertEqual(table.track_state("idB"), "")
        # Reset
        self.assertEqual(table.set_track_state("idA", ""), 2)
        self.assertEqual(table.item(0, 0).background().style(), Qt.BrushStyle.NoBrush)
        self.assertEqual(table.item(0, table.COL_TITLE).toolTip(), "")
        self.assertEqual(table.track_state("idA"), "")

    def test_override_unbekannt_und_leer(self):
        table = self._table()
        self.assertEqual(table.set_track_state("nope", "done"), 0)
        self.assertEqual(table.set_track_state("", "done"), 0)
        table.set_track_state("idC", "skip", "In Library")
        self.assertEqual(table.set_track_state("idC", "done", "Entfernt", override=False), 0)
        self.assertEqual(table.track_state("idC"), "skip")
        table.set_track_state("idB", "active", "Läuft")
        self.assertEqual(table.set_track_state("idB", "done", "Entfernt", override=False), 1)

    def test_state_ist_sortierungsfest_und_active_scrollt(self):
        table = self._table()
        table._on_sort_section_clicked(table.COL_TITLE)
        table._on_sort_section_clicked(table.COL_TITLE)  # absteigend: Local, Gamma, Beta, Alpha, Alpha
        self.assertEqual(table.item(0, table.COL_TITLE).text(), "Local")
        with mock.patch.object(table, "scrollToItem") as scroll:
            table.set_track_state("idC", "active", "Läuft")
            scroll.assert_called_once()
        row = table.row_for_key(3)
        self.assertEqual(table.item(row, table.COL_TITLE).text(), "Gamma")
        self.assertEqual(table.item(row, table.COL_TITLE).toolTip(), "Läuft")
        self.assertEqual(table.item(0, table.COL_TITLE).toolTip(), "")
        table.remove_track("idC")
        self.assertEqual(table.track_state("idC"), "")


# ---------------------------------------------------------------------------
# Downloader-Core
# ---------------------------------------------------------------------------

class DownloaderResolveTrackTests(unittest.TestCase):
    PT = [
        {"id": "a", "artist": "Angerfist", "title": "Riotstarter"},
        {"id": "b", "artist": "Dither", "title": "Opus: Part 2"},
        {"id": "c", "artist": "Dup", "title": "Same"},
        {"id": "d", "artist": "Dup2", "title": "Same"},
    ]

    def test_eindeutig_per_titel_oder_label(self):
        from musicautomate.core.downloader import Downloader
        self.assertEqual(Downloader._resolve_track("riotstarter", self.PT)["id"], "a")
        self.assertEqual(Downloader._resolve_track('"Angerfist - Riotstarter"', self.PT)["id"], "a")
        self.assertEqual(Downloader._resolve_track("Opus: Part 2", self.PT)["id"], "b")
        self.assertEqual(Downloader._resolve_track_label("riotstarter", self.PT), "Angerfist - Riotstarter")

    def test_kollab_und_sonderzeichen_wie_zotify_sie_druckt(self):
        """zotify druckt str(Track) = fix_filename("Erst-Artist - Titel"):
        Kollabs nur mit dem ersten Artist, / \\ : | < > " ? * als "_"."""
        from musicautomate.core.downloader import Downloader
        pt = [
            {"id": "k", "artist": "Angerfist, Miss K8", "title": "Raise & Revolt",
             "artists": [{"id": "1", "name": "Angerfist"}, {"id": "2", "name": "Miss K8"}]},
            {"id": "q", "artist": "X", "title": "Rave Is My Religion?"},
            {"id": "s", "artist": "Dither", "title": "Opus: Part 2 / Reprise."},
        ]
        self.assertEqual(Downloader._resolve_track("Angerfist - Raise & Revolt", pt)["id"], "k")
        self.assertEqual(Downloader._resolve_track("Angerfist, Miss K8 - Raise & Revolt", pt)["id"], "k")
        self.assertEqual(Downloader._resolve_track("X - Rave Is My Religion_", pt)["id"], "q")
        self.assertEqual(Downloader._resolve_track("Rave Is My Religion_", pt)["id"], "q")
        self.assertEqual(Downloader._resolve_track("Dither - Opus_ Part 2 _ Reprise_", pt)["id"], "s")
        self.assertIsNone(Downloader._resolve_track("Miss K8 - Raise & Revolt", pt), "Zweit-Artist allein ist kein zotify-Format")
        self.assertEqual(Downloader._resolve_track_label("Angerfist - Raise & Revolt", pt), "Angerfist, Miss K8 - Raise & Revolt")

    def test_mehrdeutig_leer_oder_unbekannt_ist_none(self):
        from musicautomate.core.downloader import Downloader
        self.assertIsNone(Downloader._resolve_track("Same", self.PT), "zwei Treffer -> keine Zuordnung")
        self.assertIsNone(Downloader._resolve_track("", self.PT))
        self.assertIsNone(Downloader._resolve_track(None, self.PT))
        self.assertIsNone(Downloader._resolve_track("Riotstarter", []))
        self.assertIsNone(Downloader._resolve_track("Nope", self.PT))
        self.assertEqual(Downloader._resolve_track_label("Same", self.PT), "")


class DownloaderNotifyStateTests(unittest.TestCase):
    def _dl(self, cb):
        from musicautomate.core.downloader import Downloader
        d = Downloader.__new__(Downloader)
        d._log = lambda msg, track="": None
        d._track_state_cb = cb
        d._track_states = {}
        return d

    def test_done_und_skip_sind_endgueltig_rest_wechselt(self):
        seen = []
        d = self._dl(lambda tid, st, lb: seen.append((tid, st, lb)))
        d._notify_state("x", "warn", "Beschädigt")
        d._notify_state("x", "active", "Läuft")
        d._notify_state("x", "done", "Geladen")
        d._notify_state("x", "bad", "Nicht verfügbar")   # Retry-SKIPPING: ignoriert
        d._notify_state("x", "active", "Läuft")          # ignoriert
        d._notify_state("y", "skip", "In Library")
        d._notify_state("y", "bad", "Nicht verfügbar")   # geseedeter Track: ignoriert
        d._notify_state("z", "bad", "Nicht verfügbar")
        d._notify_state("z", "active", "Läuft")          # Retry darf wieder laden
        self.assertEqual(seen, [
            ("x", "warn", "Beschädigt"), ("x", "active", "Läuft"), ("x", "done", "Geladen"),
            ("y", "skip", "In Library"),
            ("z", "bad", "Nicht verfügbar"), ("z", "active", "Läuft"),
        ])

    def test_weak_skip_ueberschreibt_nur_leer_oder_active(self):
        seen = []
        d = self._dl(lambda tid, st, lb: seen.append((tid, st, lb)))
        d._notify_state("k", "warn", "Kein Match")
        d._notify_state("k", "skip", "Übersprungen", weak=True)   # Retry: PREVIOUSLY -> bleibt gelb
        d._notify_state("a", "active", "Läuft")
        d._notify_state("a", "skip", "Übersprungen", weak=True)   # active -> grau ok
        d._notify_state("n", "skip", "Übersprungen", weak=True)   # ohne Zustand -> grau
        d._notify_state("b", "bad", "Nicht verfügbar")
        d._notify_state("b", "skip", "Übersprungen", weak=True)   # rot bleibt
        self.assertEqual(seen, [
            ("k", "warn", "Kein Match"), ("a", "active", "Läuft"), ("a", "skip", "Übersprungen"),
            ("n", "skip", "Übersprungen"), ("b", "bad", "Nicht verfügbar"),
        ])

    def test_ohne_abnehmer_id_oder_bei_fehler_kein_crash(self):
        d = self._dl(None)
        d._notify_state("x", "done", "Geladen")  # kein Abnehmer
        logged = []
        d = self._dl(mock.Mock(side_effect=RuntimeError("gui weg")))
        d._log = lambda msg, track="": logged.append(msg)
        d._notify_state("", "done", "Geladen")   # keine ID -> kein Aufruf
        self.assertEqual(logged, [])
        d._notify_state("x", "done", "Geladen")
        self.assertEqual(len(logged), 1)
        # __new__-Instanz ohne Attribute: getattr-Defaults
        from musicautomate.core.downloader import Downloader
        bare = Downloader.__new__(Downloader)
        bare._notify_state("x", "done", "Geladen")


class DownloaderVerifyOneStateTests(unittest.TestCase):
    def _setup(self):
        from musicautomate.core.downloader import Downloader, _VerifyState
        d = Downloader.__new__(Downloader)
        d._log = lambda msg, track="": None
        seen = []
        d._track_state_cb = lambda tid, st, lb: seen.append((tid, st, lb))
        d._track_states = {}
        pt = [{"id": "idA", "artist": "A", "title": "Alpha", "duration_ms": 1000, "artists": [{"id": "x", "name": "A"}]}]
        st = _VerifyState(pt, tracker=mock.Mock(), stats={"matched": 0}, cancel_check=None)
        return d, st, seen

    def test_match_meldet_done(self):
        from musicautomate.core.downloader import Downloader
        d, st, seen = self._setup()
        newly = []
        with mock.patch.object(Downloader, "_spotify_id_from_tags", staticmethod(lambda p: "idA")), \
             mock.patch.object(Downloader, "_check_integrity",
                               lambda self, p, e=None: SimpleNamespace(ok=True, check_skipped=None)):
            d._verify_one("/m/a.mp3", {}, st, newly)
        self.assertEqual([t["id"] for t in newly], ["idA"])
        self.assertEqual(seen, [("idA", "done", "Geladen")])

    def test_beschaedigt_meldet_warn(self):
        from musicautomate.core.downloader import Downloader
        d, st, seen = self._setup()
        with mock.patch.object(Downloader, "_spotify_id_from_tags", staticmethod(lambda p: "idA")), \
             mock.patch.object(Downloader, "_check_integrity",
                               lambda self, p, e=None: SimpleNamespace(ok=False, reason="kaputt", check_skipped=None)):
            d._verify_one("/m/a.mp3", {}, st, [])
        self.assertEqual(seen, [("idA", "warn", "Beschädigt")])

    def test_kein_match_schliesst_den_laufenden_track_gelb_ab(self):
        """Datei ohne Playlist-Match: der gerade ladende Track (einziger
        "active") darf nicht weiss stehen bleiben -> warn "Kein Match".
        Ohne aktiven Track wird nichts gemeldet."""
        from musicautomate.core.downloader import Downloader
        patches = lambda: (
            mock.patch.object(Downloader, "_spotify_id_from_tags", staticmethod(lambda p: None)),
            mock.patch.object(Downloader, "_match_track", lambda self, p, pt, exclude_ids=None: (None, 0.0)),
            mock.patch.object(Downloader, "_check_integrity",
                              lambda self, p, e=None: SimpleNamespace(ok=True, check_skipped=None)),
        )
        d, st, seen = self._setup()
        p1, p2, p3 = patches()
        with p1, p2, p3:
            d._verify_one("/m/x.mp3", {}, st, [])
        self.assertEqual(seen, [])
        d, st, seen = self._setup()
        d._notify_state("idA", "active", "Läuft")
        d._notify_state("idZ", "done", "Geladen")
        p1, p2, p3 = patches()
        with p1, p2, p3:
            d._verify_one("/m/x.mp3", {}, st, [])
        self.assertEqual(seen[1:], [("idZ", "done", "Geladen"), ("idA", "warn", "Kein Match")])


# ---------------------------------------------------------------------------
# ExtendedFinder-Core
# ---------------------------------------------------------------------------

class _Stub:
    result = None

    def __init__(self, *a, **k):
        self.not_longer_len = None
        self.errored = False
        self.gate_url = None

    def find_upgrade(self, *a, **k):
        return self.result

    def find_download(self, *a, **k):
        return None

    def find_track_url(self, *a, **k):
        return None


class _Errored(_Stub):
    def __init__(self, *a, **k):
        super().__init__()
        self.errored = True


class _Boom(_Stub):
    def find_upgrade(self, *a, **k):
        raise RuntimeError("shop kaputt")


class FinderProcessTrackStateTests(unittest.TestCase):
    def _finder(self):
        from musicautomate.core.extended_finder import ExtendedFinder
        f = ExtendedFinder.__new__(ExtendedFinder)
        f._log = lambda *a, **k: None
        f._stop_event = Event()
        f._no_replacement_ids = set()
        f._no_replacement_lock = threading.Lock()
        f._found_ids = set()
        f._found_lock = threading.Lock()
        f._library_dup_ids = {}
        f._playlist_lock = threading.Lock()
        f._remove_on_found = True
        f._spotify_active = False
        f._soundcloud_active = False
        f._hypeddit_active = False
        f._beatport_active = False
        f._bandcamp_active = True
        f._hardtunes_active = True
        f._blackreaper_active = True
        f._save_result = lambda *a, **k: None
        f._mark_found = lambda *a, **k: None
        f._save_no_replacement_id = lambda *a, **k: None
        f._track_removed_cb = None
        f._track_inserted_cb = None
        f._states = []
        f._track_state_cb = lambda tid, st, lb: f._states.append((tid, st, lb))
        return f

    TRACK = {"id": "T9", "name": "Self Aware", "duration_ms": 117000,
             "artists": [{"id": "a1", "name": "Lil Texas"}]}

    def _run(self, f, hardtunes=_Stub, bandcamp=_Stub, blackreaper=_Stub):
        import musicautomate.core.extended_finder as ef_mod
        with mock.patch.object(ef_mod, "BandcampSearch", bandcamp), \
             mock.patch.object(ef_mod, "HardtunesSearch", hardtunes), \
             mock.patch.object(ef_mod, "BlackreaperSearch", blackreaper), \
             mock.patch.object(ef_mod.webbrowser, "open", lambda *a, **k: None), \
             mock.patch.object(ef_mod, "ArtistActivityTracker") as tracker:
            tracker.return_value.record = lambda *a, **k: None
            return f._process_track(mock.Mock(), "pl", self.TRACK, 1, 1)

    def test_fund_active_dann_done(self):
        class _Hit(_Stub):
            result = ("https://www.hardtunes.com/x", 139)
        f = self._finder()
        self.assertEqual(self._run(f, hardtunes=_Hit), "found")
        self.assertEqual(f._states, [("T9", "active", "Läuft"), ("T9", "done", "Upgrade")])

    def test_kein_ersatz_active_dann_bad(self):
        f = self._finder()
        self.assertEqual(self._run(f), "not_found")
        self.assertEqual(f._states, [("T9", "active", "Läuft"), ("T9", "bad", "Kein Ersatz")])

    def test_unvollstaendig_active_dann_warn(self):
        f = self._finder()
        self.assertEqual(self._run(f, hardtunes=_Errored), "error")
        self.assertEqual(f._states, [("T9", "active", "Läuft"), ("T9", "warn", "Unvollständig")])

    def test_exception_active_dann_warn_fehler(self):
        f = self._finder()
        self.assertEqual(self._run(f, hardtunes=_Boom), "error")
        self.assertEqual(f._states, [("T9", "active", "Läuft"), ("T9", "warn", "Fehler")])

    def test_stop_waehrend_der_suche_meldet_abgebrochen(self):
        f = self._finder()

        class _Stopper(_Stub):
            def find_upgrade(self_, *a, **k):
                f._stop_event.set()
                return None
        with self.assertRaises(KeyboardInterrupt):
            self._run(f, bandcamp=_Stopper)
        self.assertEqual(f._states[-1], ("T9", "warn", "Abgebrochen"))

    def test_skip_pfade_melden_skip_ohne_active(self):
        f = self._finder()
        f._no_replacement_ids = {"T9"}
        self.assertEqual(self._run(f), "skipped")
        self.assertEqual(f._states, [("T9", "skip", "Übersprungen")])
        f = self._finder()
        f._found_ids = {"T9"}
        self.assertEqual(self._run(f), "skipped")
        self.assertEqual(f._states, [("T9", "skip", "Übersprungen")])
        f = self._finder()
        f._library_dup_ids = {"T9": {"filename": "x.mp3"}}
        self.assertEqual(self._run(f), "skipped")
        self.assertEqual(f._states, [("T9", "skip", "In Library")])

    def test_ohne_abnehmer_und_bei_fehler_im_abnehmer_laeuft_es_weiter(self):
        from musicautomate.core.extended_finder import ExtendedFinder
        f = self._finder()
        f._track_state_cb = None
        self.assertEqual(self._run(f), "not_found")
        f = self._finder()
        f._track_state_cb = mock.Mock(side_effect=RuntimeError("gui weg"))
        self.assertEqual(self._run(f), "not_found")
        bare = ExtendedFinder.__new__(ExtendedFinder)
        bare._log = lambda *a, **k: None
        bare._notify_state("x", "done", "Upgrade")


# ---------------------------------------------------------------------------
# Worker-Signale
# ---------------------------------------------------------------------------

@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class WorkerSignalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_worker_exposes_track_state(self):
        from musicautomate.gui.widgets.workers import DownloadWorker, FinderWorker
        for cls in (DownloadWorker, FinderWorker):
            self.assertTrue(hasattr(cls, "track_state"), cls.__name__)

    def test_download_worker_reicht_state_cb_als_signal_durch(self):
        from musicautomate.gui.widgets.workers import DownloadWorker
        worker = DownloadWorker()
        seen = []
        worker.track_state.connect(lambda tid, st, lb: seen.append((tid, st, lb)))
        fake = mock.Mock()

        def run(**kw):
            kw["track_state_cb"]("idA", "active", "Läuft")
            return {}
        fake.run.side_effect = run
        with mock.patch("musicautomate.core.downloader.Downloader", return_value=fake):
            worker._do_work()
        self.assertEqual(seen, [("idA", "active", "Läuft")])

    def test_finder_worker_reicht_state_cb_als_signal_durch(self):
        from musicautomate.gui.widgets.workers import FinderWorker
        worker = FinderWorker()
        seen = []
        worker.track_state.connect(lambda tid, st, lb: seen.append((tid, st, lb)))
        fake = mock.Mock()

        def run(**kw):
            kw["track_state_cb"]("idA", "done", "Upgrade")
            return {}
        fake.run.side_effect = run
        with mock.patch("musicautomate.core.extended_finder.ExtendedFinder", return_value=fake):
            worker._do_work()
        self.assertEqual(seen, [("idA", "done", "Upgrade")])


class I18nParityTests(unittest.TestCase):
    def test_badge_labels_haben_englische_entsprechung(self):
        from musicautomate.core.i18n import _EN
        for key in ("Läuft", "Geladen", "Upgrade", "In Library", "Kein Ersatz", "Nicht verfügbar",
                    "Beschädigt", "Unvollständig", "Entfernt", "Übersprungen", "Fehler", "Abgebrochen",
                    "track_state_cb Fehler (ignoriert): {err}"):
            self.assertIn(key, _EN, key)


# ---------------------------------------------------------------------------
# Lauf-Ende: nichts bleibt "active" (Review 09.10.2026)
# ---------------------------------------------------------------------------

@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class FinishActiveWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _widgets(self):
        from musicautomate.gui.widgets.beatport_widgets import PlaylistTiles
        from musicautomate.gui.widgets.playlist_table import PlaylistTable
        out = []
        for w in (PlaylistTiles(), PlaylistTable(selectable=False)):
            w._pool.start = lambda runnable: None
            w.set_tracks(TRACKS)
            self.addCleanup(lambda w=w: (w.setParent(None), w.deleteLater()))
            out.append(w)
        return out

    def test_finish_active_schliesst_nur_aktive_ab(self):
        for w in self._widgets():
            w.set_track_state("idA", "active", "Läuft")
            w.set_track_state("idB", "done", "Geladen")
            w.set_track_state("idC", "active", "Läuft")
            self.assertEqual(w.finish_active("warn", "Abgebrochen"), 3, type(w).__name__)  # idA x2 + idC
            self.assertEqual(w.track_state("idA"), "warn")
            self.assertEqual(w.track_state("idC"), "warn")
            self.assertEqual(w.track_state("idB"), "done")
            self.assertEqual(w.finish_active("warn", "Abgebrochen"), 0)
            w.set_track_state("idA", "active", "Läuft")
            self.assertEqual(w.finish_active("", ""), 2, "leerer Zustand = Reset")
            self.assertEqual(w.track_state("idA"), "")

    def test_tiles_finish_active_setzt_badge(self):
        from musicautomate.gui.widgets.beatport_widgets import BADGE_LABEL_ROLE, BADGE_VARIANT_ROLE
        tiles, _ = self._widgets()
        tiles.set_track_state("idC", "active", "Läuft")
        tiles.finish_active("warn", "Abgebrochen")
        self.assertEqual(tiles.item(3).data(BADGE_LABEL_ROLE), "Abgebrochen")
        self.assertEqual(tiles.item(3).data(BADGE_VARIANT_ROLE), "warn")


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class PageFinishSweepTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _page(self, cls_path):
        module, name = cls_path.rsplit(".", 1)
        page_cls = getattr(__import__(module, fromlist=[name]), name)
        page = page_cls()
        page._playlist_table._pool.start = lambda runnable: None
        with mock.patch("musicautomate.gui.pages.spotify_page.AppLogger") as logger:
            logger.return_value.announce_tracks = lambda tracks: None
            page._on_playlist_loaded(TRACKS)
        page._on_track_state("idA", "active", "Läuft")
        page._on_track_state("idB", "done", "Geladen")

        def cleanup():
            page.stop_workers()
            page.deleteLater()
            QApplication.processEvents()
        self.addCleanup(cleanup)
        return page

    def _tooltip_or_badge(self, widget, track_id):
        from musicautomate.gui.widgets.beatport_widgets import BADGE_LABEL_ROLE
        if hasattr(widget, "_items"):
            idx = widget._indices_by_id[track_id][0]
            return widget._items[idx].data(BADGE_LABEL_ROLE)
        row = widget.row_for_key(0)
        return widget.item(row, widget.COL_TITLE).toolTip()

    def test_download_finished_nach_stop_abgebrochen(self):
        page = self._page("musicautomate.gui.pages.download_page.DownloadPage")
        page._worker = mock.Mock(_is_cancelled=lambda: True)
        page._on_finished({"downloaded": 0, "matched": 0, "removed": 0})
        self.assertEqual(page._playlist_table.track_state("idA"), "warn")
        self.assertEqual(page._playlist_table.track_state("idB"), "done")
        self.assertEqual(self._tooltip_or_badge(page._playlist_table, "idA"), "Abgebrochen")

    def test_download_finished_regulaer_unvollstaendig(self):
        page = self._page("musicautomate.gui.pages.download_page.DownloadPage")
        page._worker = mock.Mock(_is_cancelled=lambda: False)
        page._on_finished({"downloaded": 1, "matched": 1, "removed": 1})
        self.assertEqual(page._playlist_table.track_state("idA"), "warn")
        self.assertEqual(self._tooltip_or_badge(page._playlist_table, "idA"), "Unvollständig")

    def test_download_error_fehler(self):
        page = self._page("musicautomate.gui.pages.download_page.DownloadPage")
        page._worker = None
        page._on_error("kaputt")
        self.assertEqual(page._playlist_table.track_state("idA"), "warn")
        self.assertEqual(self._tooltip_or_badge(page._playlist_table, "idA"), "Fehler")

    def test_finder_finished_aborted_result(self):
        page = self._page("musicautomate.gui.pages.finder_page.FinderPage")
        page._worker = mock.Mock(_is_cancelled=lambda: False)
        with mock.patch.object(page, "_update_skip_count", lambda: None):
            page._on_finished({"total": 2, "found": 0, "aborted": True})
        self.assertEqual(page._playlist_table.track_state("idA"), "warn")
        self.assertEqual(self._tooltip_or_badge(page._playlist_table, "idA"), "Abgebrochen")
        self.assertEqual(page._playlist_table.track_state("idB"), "done")

    def test_finder_error_fehler(self):
        page = self._page("musicautomate.gui.pages.finder_page.FinderPage")
        page._worker = None
        page._on_error("kaputt")
        self.assertEqual(self._tooltip_or_badge(page._playlist_table, "idA"), "Fehler")


class FinderRunEndStateTests(unittest.TestCase):
    """run(): beim Stop bleiben Worker-Threads mitten in der Suche — ihr
    eigenes "Abgebrochen" kaeme erst nach dem Abraeumen der Callbacks. Der
    finally-Block schliesst alle noch aktiven Tracks ab, solange der
    Rueckkanal steht."""

    class _FakeCfg:
        def __init__(self):
            self._d = {
                "playlist_url": "https://open.spotify.com/playlist/x",
                "spotify_client_id": "id", "spotify_client_secret": "sec",
                "spotify_redirect_uri": "http://127.0.0.1:8888/callback",
                "finder_spotify_active": False, "finder_soundcloud_active": False,
                "finder_hypeddit_active": False, "finder_beatport_active": False,
                "finder_bandcamp_active": False, "finder_hardtunes_active": False,
                "finder_blackreaper_active": False, "library_dedup_enabled": False,
                "finder_max_workers": 1,
            }

        def __getitem__(self, key):
            return self._d.get(key, "")

        def get(self, key, default=None):
            return self._d.get(key, default)

    def _run(self, process_track):
        import musicautomate.core.extended_finder as ef_mod
        from musicautomate.core import skip_list as sl_mod
        from musicautomate.core.extended_finder import ExtendedFinder
        with mock.patch.object(ef_mod, "Config", return_value=self._FakeCfg()):
            finder = ExtendedFinder()
        seen = []
        track = {"id": "T1", "name": "N", "duration_ms": 1000, "artists": [{"id": "a", "name": "A"}]}
        with mock.patch.object(finder, "_create_spotify", return_value=mock.Mock()), \
             mock.patch.object(finder, "_fetch_playlist_tracks", return_value=[track]), \
             mock.patch.object(finder, "_process_track", side_effect=lambda *a: process_track(finder)), \
             mock.patch.object(ef_mod, "reset_selenium_slots", lambda **k: None), \
             mock.patch.object(ef_mod, "kill_all_active_drivers", lambda: 0), \
             mock.patch.object(sl_mod, "load_skip_id_set", lambda: set()), \
             mock.patch.object(sl_mod, "load_skip_entries", lambda: {}), \
             mock.patch.object(sl_mod, "load_found_id_set", lambda: set()):
            stats = finder.run(track_state_cb=lambda tid, st, lb: seen.append((tid, st, lb)))
        return finder, stats, seen

    def test_stop_schliesst_aktive_tracks_als_abgebrochen_ab(self):
        def process(f):
            f._notify_state("T1", "active", "Läuft")
            f._stop_event.set()   # Stop waehrend der Suche
            return "error"
        finder, stats, seen = self._run(process)
        self.assertTrue(stats["aborted"])
        self.assertEqual(seen, [("T1", "active", "Läuft"), ("T1", "warn", "Abgebrochen")])
        # Nach run(): Rueckkanal abgeraeumt, spaete Meldungen verpuffen.
        finder._notify_state("T1", "done", "Upgrade")
        self.assertEqual(len(seen), 2)
        self.assertEqual(finder._state_active, set())

    def test_regulaeres_ende_ohne_aktive_meldet_nichts_extra(self):
        def process(f):
            f._notify_state("T1", "active", "Läuft")
            f._notify_state("T1", "done", "Upgrade")
            return "found"
        finder, stats, seen = self._run(process)
        self.assertFalse(stats["aborted"])
        self.assertEqual(seen, [("T1", "active", "Läuft"), ("T1", "done", "Upgrade")])

    def test_regulaeres_ende_mit_haengendem_active_unvollstaendig(self):
        def process(f):
            f._notify_state("T1", "active", "Läuft")
            return "error"   # z.B. Thread-Exception ohne eigene Meldung
        finder, stats, seen = self._run(process)
        self.assertEqual(seen[-1], ("T1", "warn", "Unvollständig"))


class FinderDuplicateIdStateTests(unittest.TestCase):
    """Playlist-Dubletten teilen die Track-ID (und damit beide Kacheln): die
    zweite Kopie, die wegen Skip-/Fund-Liste frueh aussteigt, darf das
    Ergebnis der ersten nicht mit "Übersprungen" ueberschreiben."""

    def _finder(self):
        from musicautomate.core.extended_finder import ExtendedFinder
        f = ExtendedFinder.__new__(ExtendedFinder)
        f._log = lambda *a, **k: None
        f._states = []
        f._track_state_cb = lambda tid, st, lb: f._states.append((tid, st, lb))
        return f

    def test_keep_result_unterdrueckt_nach_ergebnis(self):
        f = self._finder()
        f._notify_state("X", "active", "Läuft")
        f._notify_state("X", "bad", "Kein Ersatz")
        f._notify_state("X", "skip", "Übersprungen", keep_result=True)   # 2. Kopie
        f._notify_state("Y", "skip", "Übersprungen", keep_result=True)   # noch ohne Ergebnis -> melden
        f._notify_state("X", "done", "Upgrade")                          # override bleibt moeglich
        self.assertEqual(f._states, [
            ("X", "active", "Läuft"), ("X", "bad", "Kein Ersatz"),
            ("Y", "skip", "Übersprungen"), ("X", "done", "Upgrade"),
        ])
        self.assertEqual(f._state_terminal, {"X", "Y"})
        self.assertEqual(f._state_active, set())

    def test_process_track_zweite_kopie_laesst_ergebnis_stehen(self):
        f = FinderProcessTrackStateTests._finder(FinderProcessTrackStateTests())
        tests = FinderProcessTrackStateTests()
        self.assertEqual(tests._run(f), "not_found")           # 1. Kopie: Kein Ersatz
        self.assertIn("T9", f._no_replacement_ids)
        self.assertEqual(tests._run(f), "skipped")             # 2. Kopie: Skip-Liste
        self.assertEqual(f._states, [("T9", "active", "Läuft"), ("T9", "bad", "Kein Ersatz")])
        f2 = FinderProcessTrackStateTests._finder(FinderProcessTrackStateTests())
        f2._no_replacement_ids = {"T9"}
        self.assertEqual(tests._run(f2), "skipped")            # ohne Ergebnis in diesem Lauf -> grau
        self.assertEqual(f2._states, [("T9", "skip", "Übersprungen")])


# ---------------------------------------------------------------------------
# Downloader: _run_zotify-Zeilen -> Zustaende (Fake-Popen wie
# tests/test_downloader_immediate_remove.py)
# ---------------------------------------------------------------------------

class DownloaderRunZotifyStateTests(unittest.TestCase):
    PT = [
        {"id": "a", "artist": "Angerfist", "title": "Riotstarter", "duration_ms": 1},
        {"id": "b", "artist": "Dither", "title": "Opus", "duration_ms": 1},
        {"id": "c", "artist": "Sefa", "title": "Zwerver", "duration_ms": 1},
    ]

    def _run_lines(self, lines, states=None):
        import musicautomate.core.downloader as dl_mod
        from musicautomate.core.downloader import Downloader
        d = object.__new__(Downloader)
        d._log = lambda msg, track="": None
        d._music_dir = "."
        d._playlist_url = "https://open.spotify.com/playlist/abc123DEF456"
        d._proc = None
        d._last_download_ts = None
        d.ensure_logged_in = lambda cancel_check=None: True
        d.kill = lambda: None
        seen = []
        d._track_state_cb = lambda tid, st, lb: seen.append((tid, st, lb))
        d._track_states = dict(states or {})

        class FakeProc:
            stdout = iter(lines)
            returncode = 0
            pid = 4711

            @staticmethod
            def wait(timeout=None):
                return 0

            @staticmethod
            def poll():
                return 0

        with mock.patch("musicautomate.core.zotify_config.write_zotify_config"), \
             mock.patch("musicautomate.core.zotify_config.sanitize_song_archives"), \
             mock.patch("musicautomate.core.zotify_config.patch_zotify_type_dispatch"), \
             mock.patch("musicautomate.core.zotify_config.patch_zotify_bulk_wait_jitter"), \
             mock.patch.object(dl_mod, "resolve_executable_path", return_value=None), \
             mock.patch.object(dl_mod.subprocess, "Popen", return_value=FakeProc()), \
             mock.patch.object(dl_mod.time, "sleep"):
            d._run_zotify(total=0, playlist_tracks=self.PT, downloaded_names=set(),
                          on_downloaded=None)
        return seen

    def test_active_einmal_pro_track_und_skipping_gruende(self):
        seen = self._run_lines([
            "Riotstarter:   0%|          |\n",
            "Riotstarter:  25%|##        |\n",      # gleicher Track -> kein 2. active
            "Riotstarter:  50%|#####     |\n",
            '###   DOWNLOADED: "Riotstarter"   ###\n',
            "Opus:   0%|          |\n",
            '###   SKIPPING: "Opus" (SONG IS UNAVAILABLE)   ###\n',
            '###   SKIPPING: "Zwerver" (TRACK DOWNLOADED PREVIOUSLY)   ###\n',
            '###   SKIPPING: "Unbekannt" (SONG IS UNAVAILABLE)   ###\n',  # nicht aufloesbar -> nichts
        ])
        self.assertEqual(seen, [
            ("a", "active", "Läuft"),
            ("b", "active", "Läuft"),
            ("b", "bad", "Nicht verfügbar"),
            ("c", "skip", "Übersprungen"),
        ])

    def test_skipping_ohne_namen_faellt_auf_laufenden_track_zurueck(self):
        seen = self._run_lines([
            "Opus:  10%|#         |\n",
            '###   SKIPPING: "Opus (Live Edit)" (GENERAL DOWNLOAD ERROR)   ###\n',
        ])
        self.assertEqual(seen, [("b", "active", "Läuft"), ("b", "bad", "Nicht verfügbar")])

    def test_retry_skipping_roetet_fertige_tracks_nicht(self):
        seen = self._run_lines([
            '###   SKIPPING: "Riotstarter" (TRACK DOWNLOADED PREVIOUSLY)   ###\n',
            '###   SKIPPING: "Zwerver" (SONG IS UNAVAILABLE)   ###\n',
            "Opus:   0%|          |\n",
        ], states={"a": "done", "c": "skip"})
        self.assertEqual(seen, [("b", "active", "Läuft")])

    def test_retry_previously_laesst_kein_match_gelb(self):
        seen = self._run_lines([
            '###   SKIPPING: "Riotstarter" (TRACK DOWNLOADED PREVIOUSLY)   ###\n',
            '###   SKIPPING: "Opus" (SONG IS UNAVAILABLE)   ###\n',   # harter Grund darf warn ersetzen
        ], states={"a": "warn", "b": "warn"})
        self.assertEqual(seen, [("b", "bad", "Nicht verfügbar")])

    def test_kollab_track_wird_aktiv_und_rot(self):
        self.PT = self.PT + [{"id": "k", "artist": "Angerfist, Miss K8", "title": "Raise & Revolt",
                              "artists": [{"id": "1", "name": "Angerfist"}, {"id": "2", "name": "Miss K8"}],
                              "duration_ms": 1}]
        seen = self._run_lines([
            "Angerfist - Raise & Revolt:   0%|          |\n",
            '###   SKIPPING: "Angerfist - Raise & Revolt" (TRACK IS UNAVAILABLE)   ###\n',
        ])
        self.assertEqual(seen, [("k", "active", "Läuft"), ("k", "bad", "Nicht verfügbar")])

    def test_classify_skip_reason(self):
        from musicautomate.core.downloader import Downloader
        self.assertEqual(Downloader._classify_skip_reason("SONG IS UNAVAILABLE"), ("bad", "Nicht verfügbar"))
        self.assertEqual(Downloader._classify_skip_reason("GENERAL DOWNLOAD ERROR"), ("bad", "Nicht verfügbar"))
        self.assertEqual(Downloader._classify_skip_reason(""), ("bad", "Nicht verfügbar"))
        self.assertEqual(Downloader._classify_skip_reason("track downloaded previously"), ("skip", "Übersprungen"))
        self.assertEqual(Downloader._classify_skip_reason("SONG ALREADY EXISTS"), ("skip", "Übersprungen"))


if __name__ == "__main__":
    unittest.main()
