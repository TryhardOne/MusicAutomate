"""Playlist-Vorschau beim Oeffnen der Spotify-Module (22.09.2026).

Downloader und Extended Finder zeigten die Spotify-Playlist bisher NUR,
wenn ein Lauf gestartet wurde (playlist_cb des Workers). Jetzt laden beide
Seiten die Playlist schon beim Oeffnen (und bei jedem erneuten Oeffnen) im
Hintergrund — ueber den Discovery-Mechanismus der BasePage:

- core/spotify_playlist.py: gemeinsamer Kern (Playlist-ID, Fetch, GUI-
  Eintraege, Token-Check) — Downloader/Finder nutzen dieselben Funktionen.
- gui/pages/spotify_page.py: SpotifyPlaylistPage (Basis beider Seiten).
  refresh() -> Vorschau; nicht waehrend eines Laufs (der laedt selbst und
  zieht live nach); nicht ohne gecachtes Spotify-Token (sonst ginge beim
  blossen Tab-Klick ein OAuth-Browser auf); nicht doppelt.
- Start eines Laufs bricht eine laufende Vorschau ab; ein verspaetetes
  Vorschau-Ergebnis waehrend eines Laufs wird verworfen.

Lauf: QT_QPA_PLATFORM=offscreen py -m pytest tests/test_playlist_preview_on_open.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    from PySide6.QtWidgets import QApplication
    from PySide6.QtTest import QTest
    _QT_OK = True
except Exception:
    _QT_OK = False


TRACKS = [
    {"id": "idA", "title": "Alpha - Extended Mix", "artist": "ArtistA", "duration_ms": 200_000, "cover_url": None},
    {"id": "idB", "title": "Beta", "artist": "ArtistB", "duration_ms": 180_000, "cover_url": None},
]


# ---------------------------------------------------------------------------
# Core: spotify_playlist
# ---------------------------------------------------------------------------

class ExtractPlaylistIdTests(unittest.TestCase):
    def test_url_und_uri(self):
        from musicautomate.core.spotify_playlist import extract_playlist_id
        self.assertEqual(extract_playlist_id("https://open.spotify.com/playlist/TestPlaylist0123456789?si=x"), "TestPlaylist0123456789")
        self.assertEqual(extract_playlist_id("spotify:playlist:TestPlaylist0123456789"), "TestPlaylist0123456789")
        self.assertIsNone(extract_playlist_id(""))
        self.assertIsNone(extract_playlist_id(None))
        self.assertIsNone(extract_playlist_id("https://open.spotify.com/album/abc"))

    def test_finder_und_downloader_nutzen_den_gemeinsamen_kern(self):
        from musicautomate.core import spotify_playlist as sp_mod
        from musicautomate.core import extended_finder as ef_mod
        from musicautomate.core.downloader import Downloader
        self.assertIs(ef_mod.extract_playlist_id, sp_mod.extract_playlist_id)
        self.assertEqual(Downloader._extract_playlist_id("spotify:playlist:abc123"), "abc123")


class FetchPlaylistTracksTests(unittest.TestCase):
    def _sp(self, pages):
        sp = mock.Mock()
        sp.playlist_items.return_value = pages[0]
        sp.next.side_effect = pages[1:]
        return sp

    def _page(self, ids, has_next):
        return {
            "items": [
                {"track": {"id": i, "name": f"T{i}", "duration_ms": 1000,
                           "artists": [{"id": f"a{i}", "name": f"A{i}"}],
                           "album": {"images": [{"url": "big"}, {"url": f"small{i}"}]}}}
                for i in ids
            ] + [{"track": None}],   # Local File / kaputtes Item wird uebersprungen
            "next": "more" if has_next else None,
        }

    def test_paginiert_und_baut_gui_felder(self):
        from musicautomate.core.spotify_playlist import fetch_playlist_tracks
        sp = self._sp([self._page(["1", "2"], True), self._page(["3"], False)])
        tracks = fetch_playlist_tracks(sp, "pl")
        self.assertEqual([t["id"] for t in tracks], ["1", "2", "3"])
        self.assertEqual(tracks[0]["artist"], "A1")
        self.assertEqual(tracks[0]["title"], "T1")
        self.assertEqual(tracks[0]["cover_url"], "small1")   # kleinstes Bild = letztes
        self.assertEqual(tracks[0]["artists"], [{"id": "a1", "name": "A1"}])
        self.assertEqual(sp.next.call_count, 1)

    def test_cancel_stoppt_zwischen_den_seiten(self):
        from musicautomate.core.spotify_playlist import fetch_playlist_tracks
        sp = self._sp([self._page(["1"], True), self._page(["2"], False)])
        tracks = fetch_playlist_tracks(sp, "pl", cancel_check=lambda: True)
        self.assertEqual([t["id"] for t in tracks], ["1"])
        sp.next.assert_not_called()

    def test_downloader_delegiert(self):
        from musicautomate.core.downloader import Downloader
        d = Downloader.__new__(Downloader)
        sp = self._sp([self._page(["9"], False)])
        self.assertEqual([t["id"] for t in d._get_playlist_tracks(sp, "pl")], ["9"])


class _FakeCfg(dict):
    def __init__(self, **kw):
        super().__init__({
            "playlist_url": "https://open.spotify.com/playlist/PL123",
            "spotify_client_id": "cid", "spotify_client_secret": "sec",
            "spotify_redirect_uri": "http://127.0.0.1:8888/callback",
        })
        self.update(kw)


class LoadPlaylistEntriesTests(unittest.TestCase):
    def _sp(self):
        sp = mock.Mock()
        sp.playlist_items.return_value = {
            "items": [{"track": {"id": "x", "name": "X", "duration_ms": 5,
                                 "artists": [{"id": "a", "name": "A"}],
                                 "album": {"images": [{"url": "c"}]}}}],
            "next": None,
        }
        return sp

    def test_liefert_gui_eintraege(self):
        from musicautomate.core import spotify_playlist as sp_mod
        sp = self._sp()
        with mock.patch.object(sp_mod, "Config", _FakeCfg), \
             mock.patch("musicautomate.core.spotify_session.make_spotify", return_value=sp) as mk:
            entries = sp_mod.load_playlist_entries()
        self.assertEqual(entries, [{"id": "x", "title": "X", "artist": "A", "duration_ms": 5, "cover_url": "c"}])
        mk.assert_called_once()
        self.assertEqual(mk.call_args.args[:3], ("cid", "sec", "http://127.0.0.1:8888/callback"))
        sp.playlist_items.assert_called_once()
        self.assertEqual(sp.playlist_items.call_args.args[0], "PL123")

    def test_ungueltige_url_wirft(self):
        from musicautomate.core import spotify_playlist as sp_mod
        with mock.patch.object(sp_mod, "Config", lambda: _FakeCfg(playlist_url="kaputt")), \
             mock.patch("musicautomate.core.spotify_session.make_spotify") as mk:
            with self.assertRaises(ValueError):
                sp_mod.load_playlist_entries()
        mk.assert_not_called()

    def test_abbruch_liefert_none(self):
        from musicautomate.core import spotify_playlist as sp_mod
        with mock.patch.object(sp_mod, "Config", _FakeCfg), \
             mock.patch("musicautomate.core.spotify_session.make_spotify", return_value=self._sp()):
            self.assertIsNone(sp_mod.load_playlist_entries(cancel_check=lambda: True))


class HasCachedTokenTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / ".spotify_cache"

    def _write(self, data):
        self.path.write_text(json.dumps(data), encoding="utf-8")

    def test_fehlende_datei(self):
        from musicautomate.core.spotify_playlist import has_cached_spotify_token
        self.assertFalse(has_cached_spotify_token(self.path, scope="a b"))

    def test_kaputtes_json(self):
        from musicautomate.core.spotify_playlist import has_cached_spotify_token
        self.path.write_text("{nope", encoding="utf-8")
        self.assertFalse(has_cached_spotify_token(self.path, scope="a b"))

    def test_ohne_refresh_token(self):
        from musicautomate.core.spotify_playlist import has_cached_spotify_token
        self._write({"access_token": "x", "scope": "a b"})
        self.assertFalse(has_cached_spotify_token(self.path, scope="a b"))

    def test_scope_muss_alle_noetigen_scopes_enthalten(self):
        from musicautomate.core.spotify_playlist import has_cached_spotify_token
        self._write({"access_token": "x", "refresh_token": "r", "scope": "a"})
        self.assertFalse(has_cached_spotify_token(self.path, scope="a b"))
        self._write({"access_token": "x", "refresh_token": "r", "scope": "b a c"})
        self.assertTrue(has_cached_spotify_token(self.path, scope="a b"))


# ---------------------------------------------------------------------------
# GUI: Vorschau beim Oeffnen
# ---------------------------------------------------------------------------

class _RunningWorker:
    def isRunning(self):
        return True

    def _is_cancelled(self):
        return False


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class _PreviewBase(unittest.TestCase):
    PAGE_MODULE = ""
    PAGE_CLASS = ""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        import importlib
        from musicautomate.gui.pages import spotify_page as sp_page
        self.sp_page = sp_page
        module = importlib.import_module(self.PAGE_MODULE)
        self.page = getattr(module, self.PAGE_CLASS)()
        self.addCleanup(self._teardown_page)
        # Standard: Token da, Loader liefert TRACKS.
        self._token = mock.patch.object(sp_page, "has_cached_spotify_token", return_value=True)
        self._token.start(); self.addCleanup(self._token.stop)
        self.calls = []

        def fake_load(log=None, cancel_check=None):
            self.calls.append(cancel_check)
            return [dict(t) for t in TRACKS]
        self._load = mock.patch.object(sp_page, "load_playlist_entries", side_effect=fake_load)
        self._load.start(); self.addCleanup(self._load.stop)
        # DownloadPage.refresh() wuerde sonst den Zotify-Erstlogin anwerfen.
        self._cred = mock.patch("musicautomate.core.zotify_config.zotify_credentials_path")
        cred = self._cred.start(); self.addCleanup(self._cred.stop)
        cred.return_value.exists.return_value = True

    def _teardown_page(self):
        self.page.stop_workers()
        self.page.setParent(None)
        self.page.deleteLater()
        self.app.processEvents()

    def _wait_until(self, cond, timeout_ms=5000):
        for _ in range(timeout_ms // 10):
            self.app.processEvents()
            if cond():
                return True
            QTest.qWait(10)
        return cond()

    def _shown(self):
        view = self.page._playlist_table
        return view.count() if hasattr(view, "count") else view.rowCount()

    def _wait_preview_done(self):
        return self._wait_until(
            lambda: (self.page._scan_worker is None or not self.page._scan_worker.isRunning())
            and self._shown() == len(TRACKS))

    def test_refresh_laedt_playlist_im_hintergrund(self):
        self.page.refresh()
        self.assertIsNotNone(self.page._scan_worker)
        self.assertTrue(self._wait_preview_done(), "Vorschau kam nicht an")
        self.assertEqual(self._shown(), 2)
        self.assertIn("2", self.page._status.text())
        self.assertEqual(len(self.calls), 1)

    def test_jedes_oeffnen_laedt_neu(self):
        self.page.refresh()
        self.assertTrue(self._wait_preview_done())
        self.page.refresh()
        self.assertTrue(self._wait_until(lambda: len(self.calls) == 2))
        self.assertTrue(self._wait_preview_done())

    def test_laufende_vorschau_wird_nicht_doppelt_gestartet(self):
        import threading
        gate = threading.Event()

        def slow_load(log=None, cancel_check=None):
            gate.wait(5)
            return [dict(t) for t in TRACKS]
        self._load.stop()
        with mock.patch.object(self.sp_page, "load_playlist_entries", side_effect=slow_load) as ld:
            self.page.refresh()
            first = self.page._scan_worker
            self.page.refresh()   # z.B. Tab weg und sofort wieder hin
            self.assertIs(self.page._scan_worker, first)
            self.assertFalse(self.page._scan_pending, "kein zweiter Lauf hinterher")
            gate.set()
            self.assertTrue(self._wait_preview_done())
            self.assertEqual(ld.call_count, 1)
        self._load.start()

    def test_keine_vorschau_waehrend_ein_lauf_laeuft(self):
        self.page._worker = _RunningWorker()
        self.page.refresh()
        self.assertIsNone(self.page._scan_worker)
        self.assertEqual(self.calls, [])

    def test_kein_token_keine_vorschau_und_kein_browser(self):
        self._token.stop()
        with mock.patch.object(self.sp_page, "has_cached_spotify_token", return_value=False):
            self.page.refresh()
        self._token.start()
        self.assertIsNone(self.page._scan_worker)
        self.assertEqual(self.calls, [])
        self.assertIn("Login", self.page._status.text())

    def test_start_bricht_vorschau_ab_und_verwirft_spaetes_ergebnis(self):
        import threading
        gate = threading.Event()
        seen_cancel = []

        def slow_load(log=None, cancel_check=None):
            gate.wait(5)
            seen_cancel.append(cancel_check())
            return [dict(t) for t in TRACKS]
        self._load.stop()
        with mock.patch.object(self.sp_page, "load_playlist_entries", side_effect=slow_load):
            self.page.refresh()
            worker = self.page._scan_worker
            # Lauf startet -> Vorschau abbrechen; der (gemockte) Lauf-Worker
            # "laeuft" danach, ein spaetes Vorschau-Ergebnis darf die vom Lauf
            # gefuellte Ansicht nicht ueberschreiben.
            self.page._cancel_playlist_preview()
            self.page._worker = _RunningWorker()
            gate.set()
            self.assertTrue(self._wait_until(lambda: not worker.isRunning()))
            self.app.processEvents()
        self._load.start()
        self.assertEqual(seen_cancel, [True])
        self.assertEqual(self._shown(), 0, "spaetes Vorschau-Ergebnis wurde uebernommen")

    def test_fehler_landet_in_status_und_log(self):
        logged = []
        self.page.log_signal.connect(lambda *a: logged.append(a))
        self._load.stop()
        with mock.patch.object(self.sp_page, "load_playlist_entries", side_effect=RuntimeError("kein Netz")):
            self.page.refresh()
            self.assertTrue(self._wait_until(
                lambda: self.page._scan_worker is not None and not self.page._scan_worker.isRunning()
                and "kein Netz" in self.page._status.text()))
        self._load.start()
        self.assertTrue(any("kein Netz" in a[1] for a in logged))

    def test_abgebrochene_vorschau_laesst_ansicht_unveraendert(self):
        self.page._playlist_table.set_tracks([dict(t) for t in TRACKS])
        self.page._populate_from_payload(None)
        self.assertEqual(self._shown(), 2)


class DownloadPagePreviewTests(_PreviewBase):
    PAGE_MODULE = "musicautomate.gui.pages.download_page"
    PAGE_CLASS = "DownloadPage"


class FinderPagePreviewTests(_PreviewBase):
    PAGE_MODULE = "musicautomate.gui.pages.finder_page"
    PAGE_CLASS = "FinderPage"


# Die abstrakte Basis nicht als eigene Testklasse laufen lassen.
del _PreviewBase


if __name__ == "__main__":
    unittest.main()
