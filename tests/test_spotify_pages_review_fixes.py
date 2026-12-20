"""Fixes der Spotify-Seiten (Review 22.09.2026).

Bestaetigte Fehler und ihre Fixes:
- Vorschau darf NIE den OAuth-Browser oeffnen (totes Refresh-Token -> make_spotify
  verwirft den Cache -> naechster API-Call haette den Browser geoeffnet und den
  Worker-Thread blockiert): load_playlist_entries baut den Client mit
  open_browser=False und meldet SpotifyLoginRequired, die Seite zeigt nur den
  Hinweis (kein Fehler-Log).
- _on_discovery_error hatte keinen Busy-/Cancel-Guard: ein spaeter Fehler einer
  abgebrochenen Vorschau ueberschrieb die Statuszeile des laufenden Laufs.
- Abgebrochene, noch laufende Vorschau blockierte die naechste Vorschau
  (Ergebnis None wird verworfen, aber kein Neustart) -> _scan_pending.
- Auto-Beenden: Timer wird bei neuem Lauf-Start gestoppt, beim Feuern wird
  Kaestchen + Lauf erneut geprueft, und das Hauptfenster wartet mit dem
  Schliessen, bis Laeufe ANDERER Module fertig sind (closeEvent wuerde sie
  sonst abwuergen).
- Downloader: ungueltige Playlist-URL / Abbruch liefern jetzt aborted=True
  (kein Auto-Beenden nach einem Fehl-Lauf).
- Vorschau-Status ueberschreibt den Zotify-Erstlogin-Hinweis nicht mehr.
- spotify_session: Token-Lock prozessweit (Vorschau-Client + Lauf-Client teilen
  den Cache), Modul-Lock mit Timeout (ein abgewuergter Thread haelt es sonst
  fuer immer -> Deadlock aller spaeteren Laeufe).

Lauf: QT_QPA_PLATFORM=offscreen py -m pytest tests/test_spotify_pages_review_fixes.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import threading
import time
import unittest
from unittest import mock

try:
    from PySide6.QtCore import QObject
    from PySide6.QtWidgets import QApplication, QCheckBox
    from PySide6.QtTest import QTest
    _QT_OK = True
except Exception:
    _QT_OK = False


TRACKS = [
    {"id": "idA", "title": "Alpha - Extended Mix", "artist": "ArtistA", "duration_ms": 200_000, "cover_url": None},
    {"id": "idB", "title": "Beta", "artist": "ArtistB", "duration_ms": 180_000, "cover_url": None},
]


class _FakeCfg(dict):
    def __init__(self, **kw):
        super().__init__({
            "playlist_url": "https://open.spotify.com/playlist/PL123",
            "spotify_client_id": "cid", "spotify_client_secret": "sec",
            "spotify_redirect_uri": "http://127.0.0.1:8888/callback",
        })
        self.update(kw)


# ---------------------------------------------------------------------------
# Core: kein Browser in der Vorschau
# ---------------------------------------------------------------------------

class LoaderNoBrowserTests(unittest.TestCase):
    def _sp(self, cached=True):
        sp = mock.Mock()
        sp.playlist_items.return_value = {"items": [], "next": None}
        sp.auth_manager.cache_handler.get_cached_token.return_value = {"x": 1} if cached else None
        return sp

    def test_client_wird_ohne_browser_gebaut(self):
        from musicautomate.core import spotify_playlist as sp_mod
        with mock.patch.object(sp_mod, "Config", _FakeCfg), \
             mock.patch("musicautomate.core.spotify_session.make_spotify", return_value=self._sp()) as mk:
            sp_mod.load_playlist_entries()
        self.assertIs(mk.call_args.kwargs.get("open_browser"), False)

    def test_totes_token_meldet_login_required_statt_browser(self):
        from musicautomate.core import spotify_playlist as sp_mod
        sp = self._sp(cached=False)
        with mock.patch.object(sp_mod, "Config", _FakeCfg), \
             mock.patch("musicautomate.core.spotify_session.make_spotify", return_value=sp):
            with self.assertRaises(sp_mod.SpotifyLoginRequired):
                sp_mod.load_playlist_entries()
        sp.playlist_items.assert_not_called()


# ---------------------------------------------------------------------------
# Core: Downloader-Fehlpfade sind als aborted markiert
# ---------------------------------------------------------------------------

class DownloaderAbortedFlagTests(unittest.TestCase):
    def _downloader(self, url):
        from musicautomate.core.downloader import Downloader
        d = Downloader.__new__(Downloader)
        d._log = lambda *a, **k: None
        d._playlist_url = url
        d._get_spotify = lambda: mock.Mock()
        return d

    def test_ungueltige_url_ist_aborted(self):
        result = self._downloader("kaputt").run()
        self.assertTrue(result.get("aborted"))
        self.assertEqual(result.get("downloaded"), 0)

    def test_abbruch_nach_library_abgleich_ist_aborted(self):
        d = self._downloader("spotify:playlist:PL1")
        d._get_playlist_tracks = lambda sp, pid: [{"id": "t", "artist": "A", "title": "T", "duration_ms": 1, "cover_url": None}]
        d._check_library_duplicates = lambda *a, **k: {}
        result = d.run(cancel_check=lambda: True)
        self.assertTrue(result.get("aborted"))

    def test_leere_playlist_ist_kein_abbruch(self):
        d = self._downloader("spotify:playlist:PL1")
        d._get_playlist_tracks = lambda sp, pid: []
        result = d.run()
        self.assertFalse(result.get("aborted", False))


# ---------------------------------------------------------------------------
# Core: spotify_session Locks
# ---------------------------------------------------------------------------

class _FakeAuth:
    def __init__(self, shared):
        self.cache_handler = mock.Mock()
        self.cache_handler.get_cached_token.return_value = None
        self._shared = shared

    def get_access_token(self, *a, **k):
        if self._shared["busy"]:
            self._shared["overlaps"] += 1
        self._shared["busy"] = True
        time.sleep(0.02)
        self._shared["busy"] = False
        return "tok"


class SessionLockTests(unittest.TestCase):
    def test_token_lock_gilt_ueber_alle_clients(self):
        from musicautomate.core.spotify_session import make_spotify
        shared = {"busy": False, "overlaps": 0}
        clients = [
            make_spotify("id", "sec", "http://127.0.0.1/cb", _build_auth=lambda: _FakeAuth(shared), log=None)
            for _ in range(2)
        ]
        threads = [threading.Thread(target=c.auth_manager.get_access_token) for c in clients for _ in range(4)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        self.assertEqual(shared["overlaps"], 0, "zwei Clients refreshen gleichzeitig (Cache-Race)")

    def test_haengendes_modul_lock_blockiert_nicht_fuer_immer(self):
        from musicautomate.core import spotify_session as ss
        logged = []
        stuck = ss._LOCK
        stuck.acquire()   # simuliert einen abgewuergten Thread, der das Lock haelt
        try:
            with mock.patch.object(ss, "_LOCK_TIMEOUT_S", 0.05):
                sp = ss.make_spotify("id", "sec", "http://127.0.0.1/cb",
                                     _build_auth=lambda: _FakeAuth({"busy": False, "overlaps": 0}),
                                     log=logged.append)
        finally:
            stuck.release()   # seit 26.09.2026 haelt der Hänger sein ALTES Lock-Objekt
        self.assertIsNotNone(sp)
        self.assertTrue(logged, "Timeout muss geloggt werden")
        # Das Modul-Lock wurde ausgetauscht und ist weiterhin benutzbar
        # (kein Release eines fremden Locks, kein zweites Warten).
        self.assertIsNot(ss._LOCK, stuck)
        self.assertTrue(ss._LOCK.acquire(timeout=0.5))
        ss._LOCK.release()


# ---------------------------------------------------------------------------
# GUI
# ---------------------------------------------------------------------------

class _Worker:
    def __init__(self, running=False, cancelled=False):
        self._running, self._cancelled = running, cancelled

    def isRunning(self):
        return self._running

    def _is_cancelled(self):
        return self._cancelled

    def cancel(self):
        self._cancelled = True


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class _PageBase(unittest.TestCase):
    PAGE_MODULE = ""
    PAGE_CLASS = ""
    WORKER_NAME = ""
    RESULT = {}

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        import importlib
        from musicautomate.gui.pages import spotify_page as sp_page
        self.sp_page = sp_page
        self.module = importlib.import_module(self.PAGE_MODULE)
        self.page = getattr(self.module, self.PAGE_CLASS)()
        self.addCleanup(self._teardown)
        self._cred = mock.patch("musicautomate.core.zotify_config.zotify_credentials_path")
        cred = self._cred.start(); self.addCleanup(self._cred.stop)
        cred.return_value.exists.return_value = True

    def _teardown(self):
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

    # ---- Vorschau ----

    def test_login_required_zeigt_hinweis_ohne_fehlerlog(self):
        logged = []
        self.page.log_signal.connect(lambda *a: logged.append(a[1]))
        with mock.patch.object(self.sp_page, "has_cached_spotify_token", return_value=True), \
             mock.patch.object(self.sp_page, "load_playlist_entries",
                               side_effect=self.sp_page.SpotifyLoginRequired("login")):
            self.page.refresh()
            self.assertTrue(self._wait_until(
                lambda: self.page._scan_worker is not None and not self.page._scan_worker.isRunning()
                and "Login" in self.page._status.text()))
        self.assertFalse(any("Vorschau" in m or "login" in m for m in logged), logged)

    def test_spaeter_vorschau_fehler_waehrend_lauf_wird_verworfen(self):
        self.page._status.setText("Verarbeite 3/10...")
        self.page._worker = _Worker(running=True)
        logged = []
        self.page.log_signal.connect(lambda *a: logged.append(a[1]))
        self.page._on_discovery_error("429 Too Many Requests")
        self.assertEqual(self.page._status.text(), "Verarbeite 3/10...")
        self.assertEqual(logged, [])

    def test_fehler_einer_abgebrochenen_vorschau_wird_verworfen(self):
        self.page._status.setText("Fertig: 9/10 Upgrades gefunden")
        self.page._scan_worker = _Worker(running=False, cancelled=True)
        self.page._on_discovery_error("boom")
        self.assertEqual(self.page._status.text(), "Fertig: 9/10 Upgrades gefunden")

    def test_abgebrochene_laufende_vorschau_wird_nachgeholt(self):
        self.page._scan_worker = _Worker(running=True, cancelled=True)
        with mock.patch.object(self.sp_page, "has_cached_spotify_token", return_value=True):
            self.page._refresh_playlist_preview()
        self.assertTrue(self.page._scan_pending)
        # Ein NICHT abgebrochener laufender Scan wird weiterhin nicht doppelt gestartet.
        self.page._scan_pending = False
        self.page._scan_worker = _Worker(running=True, cancelled=False)
        with mock.patch.object(self.sp_page, "has_cached_spotify_token", return_value=True):
            self.page._refresh_playlist_preview()
        self.assertFalse(self.page._scan_pending)

    def test_start_bricht_vorschau_und_geplantes_beenden_ab(self):
        cfg = mock.MagicMock()
        with mock.patch.object(self.module, "Config", return_value=cfg), \
             mock.patch.object(self.module, self.WORKER_NAME) as worker_cls, \
             mock.patch.object(self.page, "_cancel_playlist_preview") as cancel_preview, \
             mock.patch.object(self.page, "_cancel_auto_quit") as cancel_quit:
            self.page._start()
        cancel_preview.assert_called_once()
        cancel_quit.assert_called_once()
        worker_cls.return_value.start.assert_called_once()

    # ---- Auto-Beenden ----

    def _finish(self, **extra):
        result = dict(self.RESULT)
        result.update(extra)
        self.page._on_finished(result)

    def test_beenden_wird_beim_feuern_erneut_geprueft(self):
        self.page.AUTO_QUIT_DELAY_MS = 0
        self.page._worker = _Worker()
        calls = []
        self.page._auto_quit = lambda: calls.append(True)
        self.page._auto_quit_check.setChecked(True)
        self._finish()
        self.page._auto_quit_check.setChecked(False)   # User ueberlegt es sich anders
        self.app.processEvents(); self.app.processEvents()
        self.assertEqual(calls, [])

        self.page._auto_quit_check.setChecked(True)
        self._finish()
        self.page._worker = _Worker(running=True)      # neuer Lauf gestartet
        self.app.processEvents(); self.app.processEvents()
        self.assertEqual(calls, [])

        self.page._worker = _Worker()
        self._finish()
        self.app.processEvents(); self.app.processEvents()
        self.assertEqual(calls, [True])

    def test_cancel_auto_quit_stoppt_timer(self):
        self.page.AUTO_QUIT_DELAY_MS = 60_000
        self.page._worker = _Worker()
        self.page._auto_quit_check.setChecked(True)
        self._finish()
        self.assertIsNotNone(self.page._auto_quit_timer)
        self.assertTrue(self.page._auto_quit_timer.isActive())
        self.page._cancel_auto_quit()
        self.assertIsNone(self.page._auto_quit_timer)

    def test_auto_quit_fragt_das_hauptfenster(self):
        from PySide6.QtWidgets import QMainWindow

        class _Win(QMainWindow):
            def __init__(self):
                super().__init__()
                self.requests = []

            def quit_when_runs_finished(self, page=None):
                self.requests.append(page)

        win = _Win()
        self.addCleanup(win.deleteLater)
        win.setCentralWidget(self.page)
        self.sp_page.SpotifyPlaylistPage._auto_quit(self.page)
        self.assertEqual(win.requests, [self.page])
        self.page.setParent(None)


class DownloadPageReviewTests(_PageBase):
    PAGE_MODULE = "musicautomate.gui.pages.download_page"
    PAGE_CLASS = "DownloadPage"
    WORKER_NAME = "DownloadWorker"
    RESULT = {"downloaded": 1, "matched": 1, "removed": 1, "library_dups": 0}

    def test_vorschau_status_ueberschreibt_login_hinweis_nicht(self):
        self.page._login_worker = _Worker(running=True)
        self.page._status.setText("Spotify-Erstlogin nötig — Browser öffnet sich...")
        self.page._on_discovery_started()
        self.assertEqual(self.page._status.text(), "Spotify-Erstlogin nötig — Browser öffnet sich...")
        self.page._populate_from_payload([dict(t) for t in TRACKS])
        self.assertEqual(self.page._status.text(), "Spotify-Erstlogin nötig — Browser öffnet sich...")
        self.assertEqual(self._shown(), 2, "Tracks muessen trotzdem angezeigt werden")
        # Ohne laufenden Login setzt die Vorschau ihren Status wie gewohnt.
        self.page._login_worker = _Worker(running=False)
        self.page._populate_from_payload([dict(t) for t in TRACKS])
        self.assertIn("2", self.page._status.text())


class FinderPageReviewTests(_PageBase):
    PAGE_MODULE = "musicautomate.gui.pages.finder_page"
    PAGE_CLASS = "FinderPage"
    WORKER_NAME = "FinderWorker"
    RESULT = {"total": 3, "found": 1, "library_dups": 0, "aborted": False}


del _PageBase


# ---------------------------------------------------------------------------
# MainWindow: Beenden wartet auf andere Laeufe
# ---------------------------------------------------------------------------

@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class MainWindowQuitWhenIdleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        # Kein echtes MainWindow (das startet verzoegert Page-Switch und
        # Tool-Bootstrap): die Methoden laufen auf einem schlanken QObject-
        # Host mit denselben Attributen.
        from musicautomate.gui.main_window import MainWindow
        closed = self.closed = []

        class _Host(QObject):
            quit_when_runs_finished = MainWindow.quit_when_runs_finished
            _any_run_active = MainWindow._any_run_active
            _try_pending_quit = MainWindow._try_pending_quit

            def __init__(self):
                super().__init__()
                self._pages = {}
                self._quit_poll = None
                self._quit_requester = None
                self._logger = mock.Mock()

            def close(self):
                closed.append(True)
                return True

        self.win = _Host()
        self.addCleanup(self._teardown)

    def _teardown(self):
        timer = getattr(self.win, "_quit_poll", None)
        if timer is not None:
            timer.stop()
        self.win.deleteLater()
        self.app.processEvents()

    def _requester(self, checked=True):
        page = mock.Mock()
        page._is_busy = lambda: False
        page._auto_quit_check = mock.Mock()
        page._auto_quit_check.isChecked = lambda: checked
        return page

    def test_ohne_andere_laeufe_sofort_schliessen(self):
        page = self._requester()
        self.win._pages = {5: page}
        self.win.quit_when_runs_finished(page)
        self.assertEqual(self.closed, [True])

    def test_wartet_bis_anderer_lauf_fertig_ist(self):
        page = self._requester()
        other = mock.Mock()
        busy = {"v": True}
        other._is_busy = lambda: busy["v"]
        self.win._pages = {0: other, 5: page}
        self.win.quit_when_runs_finished(page)
        self.assertEqual(self.closed, [])
        self.assertTrue(self.win._quit_poll.isActive())
        self.win._try_pending_quit()
        self.assertEqual(self.closed, [], "anderer Lauf laeuft noch")
        busy["v"] = False
        self.win._try_pending_quit()
        self.assertEqual(self.closed, [True])
        self.assertFalse(self.win._quit_poll.isActive())

    def test_abgewaehltes_kaestchen_bricht_wartendes_beenden_ab(self):
        page = self._requester(checked=True)
        other = mock.Mock()
        other._is_busy = lambda: True
        self.win._pages = {0: other, 5: page}
        self.win.quit_when_runs_finished(page)
        page._auto_quit_check.isChecked = lambda: False
        self.win._try_pending_quit()
        self.assertEqual(self.closed, [])
        self.assertFalse(self.win._quit_poll.isActive())
        other._is_busy = lambda: False
        self.win._try_pending_quit()
        self.assertEqual(self.closed, [], "abgebrochenes Beenden darf nicht nachfeuern")


# ---------------------------------------------------------------------------
# Cover-Pool: Page-Abbau wartet nicht auf laufende Downloads
# ---------------------------------------------------------------------------

@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class CoverPoolRetireTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _check_widget(self, widget):
        from musicautomate.gui.widgets import playlist_table as pt
        pool = widget._pool
        self.assertIs(pool.parent(), widget)
        widget.shutdown_pool()
        self.assertTrue(widget._signals.cancelled.is_set())
        self.assertIsNone(pool.parent(), "Pool haengt noch am Widget -> ~QWidget wartet auf Downloads")
        self.assertIn(pool, pt._RETIRED_POOLS)
        widget.shutdown_pool()   # idempotent
        self.assertEqual(pt._RETIRED_POOLS.count(pool), 1)
        widget.deleteLater()
        self.app.processEvents()

    def test_playlist_table_loest_pool(self):
        from musicautomate.gui.widgets.playlist_table import PlaylistTable
        self._check_widget(PlaylistTable())

    def test_playlist_tiles_loest_pool(self):
        from musicautomate.gui.widgets.beatport_widgets import PlaylistTiles
        self._check_widget(PlaylistTiles())

    def test_runnable_laedt_und_meldet_nichts_nach_cancel(self):
        from musicautomate.gui.widgets import playlist_table as pt
        signals = pt._CoverSignals()
        received = []
        signals.loaded.connect(lambda url, data: received.append(url))
        signals.cancelled.set()
        with mock.patch.object(pt.urllib.request, "urlopen") as urlopen:
            pt._CoverFetchRunnable("http://c/x", signals).run()
        urlopen.assert_not_called()
        self.app.processEvents()
        self.assertEqual(received, [])

    def test_cancel_waehrend_download_unterdrueckt_signal(self):
        from musicautomate.gui.widgets import playlist_table as pt
        signals = pt._CoverSignals()
        received = []
        signals.loaded.connect(lambda url, data: received.append(url))

        class _Resp:
            status = 200

            def read(self):
                signals.cancelled.set()   # Abbau passiert mitten im Download
                return b"img"

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        with mock.patch.object(pt.urllib.request, "urlopen", return_value=_Resp()) as urlopen:
            pt._CoverFetchRunnable("http://c/x", signals).run()
        self.assertLessEqual(urlopen.call_args.kwargs.get("timeout"), 5)
        self.app.processEvents()
        self.assertEqual(received, [])

    def test_ohne_cancel_meldet_normal(self):
        from musicautomate.gui.widgets import playlist_table as pt
        signals = pt._CoverSignals()
        received = []
        signals.loaded.connect(lambda url, data: received.append((url, data)))

        class _Resp:
            status = 200

            def read(self):
                return b"img"

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        with mock.patch.object(pt.urllib.request, "urlopen", return_value=_Resp()):
            pt._CoverFetchRunnable("http://c/x", signals).run()
        self.app.processEvents()
        self.assertEqual(received, [("http://c/x", b"img")])


if __name__ == "__main__":
    unittest.main()
