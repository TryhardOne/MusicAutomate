"""Finder: Playlist-Ansicht zieht live nach (2026-09-13).

Der Extended Finder entfernte einen gefundenen Track zwar sofort aus der
Spotify-Playlist (finder_remove_on_found), die Playlist-Ansicht der
Finder-Page blieb aber bis zum naechsten Start unveraendert — es gab keinen
Weg vom Core zur GUI. Der Downloader hat diesen Weg seit dem 09.09.2026
(DownloadWorker.track_removed -> PlaylistTable/PlaylistTiles.remove_track);
der Finder bekommt jetzt dasselbe plus den Spotify-Swap:

- ExtendedFinder.run(track_removed_cb=, track_inserted_cb=): pro Track
  SOFORT nach dem Playlist-Remove bzw. dem In-Place-Swap (nicht am Ende).
- FinderWorker.track_removed(str) / track_inserted(str, dict).
- PlaylistTable/PlaylistTiles.insert_track(before_id, track): Gegenstueck
  zu playlist_add_items(position=old_idx) — die Extended erscheint an der
  Stelle des alten Tracks, der (bei finder_remove_on_found) danach faellt.

Lauf: py -m pytest tests/test_finder_live_playlist.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import threading
import unittest
from threading import Event
from unittest import mock

from musicautomate.core import extended_finder as ef_mod
from musicautomate.core import skip_list as sl_mod
from musicautomate.core.extended_finder import ExtendedFinder
from musicautomate.shops.spotify_search import SpotifySearch

try:
    from PySide6.QtWidgets import QApplication
    _QT_OK = True
except Exception:
    _QT_OK = False


TRACKS = [
    {"id": "idA", "title": "Alpha - Extended Mix", "artist": "ArtistA", "duration_ms": 200_000, "cover_url": "http://c/a"},
    {"id": "idB", "title": "Beta", "artist": "ArtistB", "duration_ms": 180_000, "cover_url": "http://c/b"},
    {"id": "idA", "title": "Alpha - Extended Mix", "artist": "ArtistA", "duration_ms": 200_000, "cover_url": "http://c/a"},
    {"id": "idC", "title": "Gamma", "artist": "ArtistC", "duration_ms": 100_000, "cover_url": None},
]
NEW = {"id": "idN", "title": "Beta - Extended Mix", "artist": "ArtistB", "duration_ms": 300_000, "cover_url": "http://c/n"}


def _png_bytes(color="red"):
    from PySide6.QtGui import QPixmap, QColor
    from PySide6.QtCore import QBuffer, QIODevice
    pix = QPixmap(4, 4)
    pix.fill(QColor(color))
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    pix.save(buf, "PNG")
    return bytes(buf.data())


# ---------------------------------------------------------------------------
# Core: ExtendedFinder meldet Remove/Insert sofort
# ---------------------------------------------------------------------------

class TestFinderPlaylistCallbacks(unittest.TestCase):
    def _finder(self, removed, inserted, remove_on_found=True):
        f = ExtendedFinder.__new__(ExtendedFinder)
        f._playlist_lock = threading.Lock()
        f._remove_on_found = remove_on_found
        f._log = lambda *a, **k: None
        f._track_removed_cb = removed.append
        f._track_inserted_cb = lambda before_id, entry: inserted.append((before_id, entry))
        return f

    def test_remove_meldet_sofort_nach_erfolg(self):
        removed, sp = [], mock.Mock()
        self._finder(removed, [])._remove_track_from_playlist(sp, "pl", "T1")
        sp.playlist_remove_all_occurrences_of_items.assert_called_once_with("pl", ["T1"])
        self.assertEqual(removed, ["T1"])

    def test_remove_fehler_meldet_nicht(self):
        removed, sp = [], mock.Mock()
        sp.playlist_remove_all_occurrences_of_items.side_effect = RuntimeError("api")
        self._finder(removed, [])._remove_track_from_playlist(sp, "pl", "T1")
        self.assertEqual(removed, [])

    def test_ohne_callbacks_laeuft_remove_weiter(self):
        # Finder ohne run()-Aufruf (Tests, Legacy) — keine Callbacks gesetzt.
        f = ExtendedFinder.__new__(ExtendedFinder)
        f._playlist_lock = threading.Lock()
        f._log = lambda *a, **k: None
        f._remove_track_from_playlist(mock.Mock(), "pl", "T1")

    def _sp_with(self, ids):
        sp = mock.Mock()
        sp.playlist_items.return_value = {"items": [{"track": {"id": i}} for i in ids], "next": None}
        return sp

    def test_swap_meldet_insert_vor_altem_dann_remove(self):
        removed, inserted = [], []
        sp = self._sp_with(["x", "old", "y"])
        ok = self._finder(removed, inserted)._swap_in_playlist(sp, "pl", "old", "new", new_entry=NEW)
        self.assertTrue(ok)
        sp.playlist_add_items.assert_called_once_with("pl", ["spotify:track:new"], position=1)
        self.assertEqual(inserted, [("old", NEW)])
        self.assertEqual(removed, ["old"])

    def test_swap_ohne_remove_on_found_meldet_nur_insert(self):
        removed, inserted = [], []
        sp = self._sp_with(["old"])
        ok = self._finder(removed, inserted, remove_on_found=False)._swap_in_playlist(sp, "pl", "old", "new", new_entry=NEW)
        self.assertTrue(ok)
        self.assertEqual(inserted, [("old", NEW)])
        self.assertEqual(removed, [])

    def test_swap_extended_bereits_in_playlist_meldet_kein_insert(self):
        removed, inserted = [], []
        sp = self._sp_with(["old", "new"])
        ok = self._finder(removed, inserted)._swap_in_playlist(sp, "pl", "old", "new", new_entry=NEW)
        self.assertTrue(ok)
        sp.playlist_add_items.assert_not_called()
        self.assertEqual(inserted, [])
        self.assertEqual(removed, ["old"])

    def test_swap_alte_position_unbekannt_haengt_an_und_meldet_ohne_anker(self):
        removed, inserted = [], []
        sp = self._sp_with(["x"])
        ok = self._finder(removed, inserted)._swap_in_playlist(sp, "pl", "old", "new", new_entry=NEW)
        self.assertTrue(ok)
        sp.playlist_add_items.assert_called_once_with("pl", ["spotify:track:new"])
        # Kein Anker in der Ansicht -> before_id "" = ans Ende haengen.
        self.assertEqual(inserted, [("", NEW)])

    def test_swap_mit_old_id_none_meldet_insert_trotzdem(self):
        # Local Files / kaputte Items haben old_id None — der Extended wird
        # trotzdem eingefuegt und muss in der Ansicht auftauchen ("" = Ende).
        removed, inserted = [], []
        sp = self._sp_with(["x", None])  # das Local-File-Item hat id None
        ok = self._finder(removed, inserted)._swap_in_playlist(sp, "pl", None, "new", new_entry=NEW)
        self.assertTrue(ok)
        sp.playlist_add_items.assert_called_once_with("pl", ["spotify:track:new"], position=1)
        self.assertEqual(inserted, [("", NEW)])
        self.assertEqual(removed, [])

    def test_swap_ohne_entry_meldet_kein_insert_aber_remove(self):
        removed, inserted = [], []
        sp = self._sp_with(["old"])
        ok = self._finder(removed, inserted)._swap_in_playlist(sp, "pl", "old", "new")
        self.assertTrue(ok)
        self.assertEqual(inserted, [])
        self.assertEqual(removed, ["old"])

    def test_swap_api_fehler_meldet_nichts(self):
        removed, inserted = [], []
        sp = self._sp_with(["old"])
        sp.playlist_add_items.side_effect = RuntimeError("api")
        ok = self._finder(removed, inserted)._swap_in_playlist(sp, "pl", "old", "new", new_entry=NEW)
        self.assertFalse(ok)
        self.assertEqual(inserted, [])
        self.assertEqual(removed, [])

    def test_callback_exception_kippt_swap_nicht(self):
        f = self._finder([], [])
        f._track_inserted_cb = mock.Mock(side_effect=RuntimeError("gui weg"))
        f._track_removed_cb = mock.Mock(side_effect=RuntimeError("gui weg"))
        sp = self._sp_with(["old"])
        self.assertTrue(f._swap_in_playlist(sp, "pl", "old", "new", new_entry=NEW))
        sp.playlist_remove_all_occurrences_of_items.assert_called_once()


class _Stub:
    """Shop-Stub: find_upgrade liefert das konfigurierte Ergebnis."""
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


class TestProcessTrackMeldetSofort(unittest.TestCase):
    def _finder(self):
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
        return f

    def test_shop_fund_entfernt_und_meldet_innerhalb_von_process_track(self):
        f = self._finder()
        removed = []
        f._track_removed_cb = removed.append
        f._track_inserted_cb = lambda *a: None
        track = {"id": "T9", "name": "Self Aware", "duration_ms": 117000,
                 "artists": [{"id": "a1", "name": "Lil Texas"}, {"id": "a2", "name": "Gezellige Uptempo"}]}

        class _Hit(_Stub):
            result = ("https://www.hardtunes.com/tunes/x/1", 139)

        sp = mock.Mock()
        with mock.patch.object(ef_mod, "BandcampSearch", _Stub), \
             mock.patch.object(ef_mod, "HardtunesSearch", _Hit), \
             mock.patch.object(ef_mod, "BlackreaperSearch", _Stub), \
             mock.patch.object(ef_mod.webbrowser, "open", lambda *a, **k: None), \
             mock.patch.object(ef_mod, "ArtistActivityTracker") as tracker:
            tracker.return_value.record = lambda *a, **k: None
            result = f._process_track(sp, "pl", track, 1, 1)
        self.assertEqual(result, "found")
        sp.playlist_remove_all_occurrences_of_items.assert_called_once_with("pl", ["T9"])
        self.assertEqual(removed, ["T9"])


class _FakeCfg:
    def __init__(self, extra=None):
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
        self._d.update(extra or {})

    def __getitem__(self, key):
        return self._d.get(key, "")

    def get(self, key, default=None):
        return self._d.get(key, default)


class TestRunReichtCallbacksDurch(unittest.TestCase):
    def test_run_setzt_callbacks_und_raeumt_sie_am_ende_ab(self):
        with mock.patch.object(ef_mod, "Config", return_value=_FakeCfg()):
            finder = ExtendedFinder()
        removed, inserted = [], []
        sp = mock.Mock()

        def fetch(_sp, playlist_id):
            # Waehrend des Laufs: Remove-Callback ist verdrahtet.
            finder._remove_track_from_playlist(_sp, playlist_id, "dup")
            return []

        with mock.patch.object(finder, "_create_spotify", return_value=sp), \
             mock.patch.object(finder, "_fetch_playlist_tracks", side_effect=fetch), \
             mock.patch.object(ef_mod, "reset_selenium_slots", lambda **k: None), \
             mock.patch.object(ef_mod, "kill_all_active_drivers", lambda: 0), \
             mock.patch.object(sl_mod, "load_skip_id_set", lambda: set()), \
             mock.patch.object(sl_mod, "load_skip_entries", lambda: {}), \
             mock.patch.object(sl_mod, "load_found_id_set", lambda: set()):
            stats = finder.run(
                track_removed_cb=removed.append,
                track_inserted_cb=lambda b, e: inserted.append((b, e)),
            )
        self.assertEqual(removed, ["dup"])
        self.assertEqual(stats["total"], 0)
        # Nach run(): verwaiste Threads duerfen die GUI nicht mehr anfassen.
        finder._remove_track_from_playlist(sp, "pl", "late")
        self.assertEqual(removed, ["dup"])


# ---------------------------------------------------------------------------
# SpotifySearch liefert das Roh-Item des Treffers fuer die Ansicht
# ---------------------------------------------------------------------------

class TestSpotifySearchBestItem(unittest.TestCase):
    def _items(self):
        return [
            {"id": "short", "name": "Beta", "duration_ms": 180000,
             "artists": [{"name": "ArtistB"}], "album": {"images": [{"url": "http://c/b"}]}},
            {"id": "ext", "name": "Beta - Extended Mix", "duration_ms": 300000,
             "artists": [{"name": "ArtistB"}], "album": {"images": [{"url": "http://c/n"}]},
             "external_urls": {"spotify": "https://open.spotify.com/track/ext"}},
        ]

    def test_best_item_ist_das_rohe_track_dict(self):
        sp = mock.Mock()
        sp.search.return_value = {"tracks": {"items": self._items()}}
        sps = SpotifySearch(sp)
        result = sps.find_upgrade("ArtistB", "Beta", 180, exclude_id="short", all_artists=["ArtistB"])
        self.assertEqual(result[2], "ext")
        self.assertEqual(sps.best_item["id"], "ext")
        self.assertEqual(sps.best_item["name"], "Beta - Extended Mix")

    def test_best_item_none_ohne_treffer(self):
        sp = mock.Mock()
        sp.search.return_value = {"tracks": {"items": []}}
        sps = SpotifySearch(sp)
        self.assertIsNone(sps.find_upgrade("ArtistB", "Beta", 180))
        self.assertIsNone(sps.best_item)


# ---------------------------------------------------------------------------
# Worker-Signale
# ---------------------------------------------------------------------------

@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class FinderWorkerSignalTests(unittest.TestCase):
    def test_worker_exposes_signals(self):
        from musicautomate.gui.widgets.workers import FinderWorker
        self.assertTrue(hasattr(FinderWorker, "track_removed"))
        self.assertTrue(hasattr(FinderWorker, "track_inserted"))


# ---------------------------------------------------------------------------
# Widgets: insert_track
# ---------------------------------------------------------------------------

@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class PlaylistTableInsertTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _table(self):
        from musicautomate.gui.widgets.playlist_table import PlaylistTable
        table = PlaylistTable()
        table._pool.start = lambda runnable: None
        table.set_tracks(TRACKS)
        return table

    def _titles(self, table):
        return [table.item(r, table.COL_TITLE).text() for r in range(table.rowCount())]

    def test_insert_vor_track(self):
        table = self._table()
        row = table.insert_track("idB", NEW)
        self.assertEqual(row, 1)
        self.assertEqual(self._titles(table), ["Alpha", "Beta", "Beta", "Alpha", "Gamma"])
        self.assertEqual(table.item(1, table.COL_REMIXER).text(), "Extended Mix")
        self.assertEqual(table.item(1, table.COL_LENGTH).text(), "5:00")
        # Zeilen-Key ist eindeutig und die ID-Zuordnung stimmt.
        keys = [table.row_key(r) for r in range(table.rowCount())]
        self.assertEqual(len(set(keys)), 5)
        self.assertEqual(table._id_by_key[table.row_key(1)], "idN")

    def test_swap_semantik_insert_dann_remove(self):
        table = self._table()
        table.insert_track("idB", NEW)
        self.assertEqual(table.remove_track("idB"), 1)
        self.assertEqual(self._titles(table), ["Alpha", "Beta", "Alpha", "Gamma"])
        self.assertEqual(table._id_by_key[table.row_key(1)], "idN")

    def test_unbekannter_anker_haengt_ans_ende(self):
        table = self._table()
        self.assertEqual(table.insert_track("nope", NEW), 4)
        self.assertEqual(table.insert_track("", dict(NEW, id="idM")), 5)
        self.assertEqual(self._titles(table)[-2:], ["Beta", "Beta"])

    def test_eingefuegte_zeile_kann_entfernt_werden(self):
        table = self._table()
        table.insert_track("idB", NEW)
        self.assertEqual(table.remove_track("idN"), 1)
        self.assertEqual(self._titles(table), ["Alpha", "Beta", "Alpha", "Gamma"])

    def test_cover_landet_auf_der_neuen_zeile(self):
        table = self._table()
        table.insert_track("idB", NEW)
        table._on_cover_loaded("http://c/n", _png_bytes("blue"))
        self.assertFalse(table.item(1, table.COL_COVER).icon().isNull())
        self.assertTrue(table.item(0, table.COL_COVER).icon().isNull())

    def test_insert_ist_sortierungsfest(self):
        from PySide6.QtCore import Qt
        table = self._table()
        table.sortItems(table.COL_TITLE, Qt.SortOrder.DescendingOrder)
        table.insert_track("idB", NEW)
        self.assertEqual(table.rowCount(), 5)
        self.assertEqual(table.remove_track("idN"), 1)
        self.assertEqual(table.rowCount(), 4)

    def test_cache_hit_landet_auf_der_neuen_zeile(self):
        # Review 13.09.: der Cache-Hit-Zweig von _request_cover bekam den
        # Row-KEY und malte auf Zeile == Key — bei insert_track ist der Key
        # nie die Einfuegezeile. Typischer Fall: der Spotify-Extended traegt
        # dasselbe Album-Cover wie das Original (URL schon im Cache).
        table = self._table()
        table._on_cover_loaded("http://c/b", _png_bytes("green"))  # jetzt gecacht
        row = table.insert_track("idB", dict(NEW, cover_url="http://c/b"))
        self.assertEqual(row, 1)
        self.assertFalse(table.item(1, table.COL_COVER).icon().isNull())
        # Keine fremde Zeile bekam das Cover (Zeile 4 = Gamma ohne Cover).
        self.assertTrue(table.item(4, table.COL_COVER).icon().isNull())

    def test_keys_werden_nach_remove_nicht_recycelt(self):
        # Review 13.09.: max(_id_by_key)+1 vergab den Key einer gerade
        # entfernten Zeile erneut — ihr noch laufender Cover-Download malte
        # dann auf die NEUE Zeile.
        from musicautomate.gui.widgets.playlist_table import PlaylistTable
        table = PlaylistTable()
        table._pool.start = lambda runnable: None
        table.set_tracks([
            {"id": "idA", "title": "Alpha", "artist": "A", "cover_url": "http://c/a"},
            {"id": "idB", "title": "Beta", "artist": "B", "cover_url": "http://c/b"},
            {"id": "idZ", "title": "Zed", "artist": "Z", "cover_url": "http://c/z"},
        ])
        self.assertEqual(table.remove_track("idZ"), 1)          # Key 2 frei, Cover z in-flight
        row = table.insert_track("idB", NEW)                     # darf NICHT Key 2 bekommen
        new_key = table.row_key(row)
        self.assertNotIn(new_key, (0, 1, 2))
        table._on_cover_loaded("http://c/z", _png_bytes("red"))  # spaeter Callback der alten Zeile
        self.assertTrue(table.item(row, table.COL_COVER).icon().isNull())
        self.assertEqual(table.rowCount(), 3)


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class PlaylistTilesInsertTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _tiles(self):
        from musicautomate.gui.widgets.beatport_widgets import PlaylistTiles
        tiles = PlaylistTiles()
        tiles._pool.start = lambda runnable: None
        tiles.set_tracks(TRACKS)
        return tiles

    def _ids(self, tiles):
        from musicautomate.gui.widgets.beatport_widgets import TRACK_ID_ROLE
        return [tiles.item(i).data(TRACK_ID_ROLE) for i in range(tiles.count())]

    def _ranks(self, tiles):
        from musicautomate.gui.widgets.beatport_widgets import RANK_ROLE
        return [tiles.item(i).data(RANK_ROLE) for i in range(tiles.count())]

    def test_insert_vor_kachel_nummeriert_neu(self):
        from musicautomate.gui.widgets.beatport_widgets import TITLE_ROLE, REMIXER_ROLE
        tiles = self._tiles()
        self.assertEqual(tiles.insert_track("idB", NEW), 1)
        self.assertEqual(self._ids(tiles), ["idA", "idN", "idB", "idA", "idC"])
        self.assertEqual(self._ranks(tiles), ["01", "02", "03", "04", "05"])
        self.assertEqual(tiles._indices_by_id, {"idA": [0, 3], "idN": [1], "idB": [2], "idC": [4]})
        self.assertEqual(len(tiles._items), 5)
        self.assertEqual(tiles.item(1).data(TITLE_ROLE), "Beta")
        self.assertEqual(tiles.item(1).data(REMIXER_ROLE), "Extended Mix")

    def test_swap_semantik_insert_dann_remove(self):
        tiles = self._tiles()
        tiles.insert_track("idB", NEW)
        self.assertEqual(tiles.remove_track("idB"), 1)
        self.assertEqual(self._ids(tiles), ["idA", "idN", "idA", "idC"])
        self.assertEqual(self._ranks(tiles), ["01", "02", "03", "04"])

    def test_unbekannter_anker_haengt_ans_ende(self):
        tiles = self._tiles()
        self.assertEqual(tiles.insert_track("nope", NEW), 4)
        self.assertEqual(tiles.insert_track("", dict(NEW, id="idM")), 5)
        self.assertEqual(self._ids(tiles)[-2:], ["idN", "idM"])

    def test_cover_subscriber_werden_verschoben(self):
        from musicautomate.gui.widgets.beatport_widgets import COVER_ROLE
        tiles = self._tiles()
        self.assertEqual(tiles._subscribers["http://c/a"], [0, 2])
        tiles.insert_track("idB", NEW)
        self.assertEqual(tiles._subscribers["http://c/a"], [0, 3])
        self.assertEqual(tiles._subscribers["http://c/b"], [2])
        self.assertEqual(tiles._subscribers["http://c/n"], [1])
        tiles._on_cover_loaded("http://c/n", _png_bytes("blue"))
        self.assertIsNotNone(tiles.item(1).data(COVER_ROLE))
        self.assertIsNone(tiles.item(0).data(COVER_ROLE))
        self.assertIsNone(tiles.item(2).data(COVER_ROLE))

    def test_badge_nach_insert_trifft_richtige_kachel(self):
        from musicautomate.gui.widgets.beatport_widgets import BADGE_LABEL_ROLE
        tiles = self._tiles()
        tiles.insert_track("idB", NEW)
        tiles.set_track_badge("idC", "Geladen")
        self.assertEqual(tiles.item(4).data(BADGE_LABEL_ROLE), "Geladen")
        self.assertIsNone(tiles.item(3).data(BADGE_LABEL_ROLE))


# ---------------------------------------------------------------------------
# Page-Verdrahtung
# ---------------------------------------------------------------------------

@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class FinderPageWiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _count(self, widget):
        return widget.count() if hasattr(widget, "count") else widget.rowCount()

    def test_page_slots_aktualisieren_die_ansicht(self):
        from musicautomate.gui.pages.finder_page import FinderPage
        page = FinderPage()
        page._playlist_table._pool.start = lambda runnable: None
        # Dort patchen, wo der Name aufgeloest wird: _on_playlist_loaded lebt
        # seit 22.09.2026 in der gemeinsamen Basis spotify_page (from-import
        # von AppLogger) — sonst laeuft der echte Logger.
        with mock.patch("musicautomate.gui.pages.spotify_page.AppLogger") as logger:
            logger.return_value.announce_tracks = lambda tracks: None
            page._on_playlist_loaded(TRACKS)
        logger.assert_called()
        widget = page._playlist_table
        self.assertEqual(self._count(widget), 4)
        page._on_track_inserted("idB", NEW)
        self.assertEqual(self._count(widget), 5)
        # Seit 09.10.2026 bleibt die Kachel nach dem Playlist-Remove STEHEN
        # und wird als erledigt hinterlegt (gruen "Entfernt") — ein
        # praeziseres Core-Ergebnis (track_state) hat Vorrang.
        page._on_track_state("idA", "active", "Läuft")
        self.assertEqual(widget.track_state("idA"), "active")
        page._on_track_state("idA", "done", "Upgrade")
        page._on_track_removed("idA")
        self.assertEqual(widget.track_state("idA"), "done")
        page._on_track_removed("idB")
        self.assertEqual(self._count(widget), 5)
        self.assertEqual(widget.track_state("idB"), "done")
        page._on_track_state("idC", "skip", "In Library")
        page._on_track_removed("idC")
        self.assertEqual(widget.track_state("idC"), "skip", "Entfernt ueberschreibt kein Core-Ergebnis")
        page._on_track_removed("unknown")
        page._on_track_state("unknown", "done", "x")
        self.assertEqual(self._count(widget), 5)
        page.stop_workers()
        # Deterministisch abbauen (GC-Crash elternloser Pages, s.
        # tests/test_playlist_remove_track.py).
        page.deleteLater()
        QApplication.processEvents()

    def test_start_verbindet_beide_signale(self):
        from musicautomate.gui.pages.finder_page import FinderPage
        page = FinderPage()
        fake_worker = mock.MagicMock()
        with mock.patch("musicautomate.gui.pages.finder_page.FinderWorker", return_value=fake_worker), \
             mock.patch("musicautomate.gui.pages.finder_page.Config") as cfg:
            cfg.return_value.__getitem__.side_effect = lambda k: "https://open.spotify.com/playlist/x"
            page._start()
        fake_worker.track_removed.connect.assert_called_once_with(page._on_track_removed)
        fake_worker.track_inserted.connect.assert_called_once_with(page._on_track_inserted)
        fake_worker.track_state.connect.assert_called_once_with(page._on_track_state)
        page.stop_workers()


if __name__ == "__main__":
    unittest.main()
