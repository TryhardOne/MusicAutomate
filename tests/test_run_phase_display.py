"""Lauf-Anzeige: der Zaehler gehoert allein der Hauptphase (10.11.2026).

Gemeldet: im Extended Finder stand direkt nach dem Start unten "3 / 3" (alle
Tracks), obwohl die Shop-Suche gerade erst begann — spaeter sprang die Zahl
auf "1 / 3". Ursache: der Library-Abgleich (Millisekunden) und die Shop-Suche
(Minuten pro Track) fuetterten DENSELBEN Balken, und der Statustext der
Vorphase ("Gleiche Playlist mit Library ab... 3/3") wurde von der
Zaehler-Regel der BasePage ausgeblendet, weil er selbst einen Zaehler trug.

Regel seitdem: Vor- und Nachphasen ohne eigenen Zaehler (Library-Abgleich,
Dump-Nachbearbeitung, Vorschaubilder) zeigen ihren NAMEN und eine unbestimmte
Leiste ("…") — nie eine Zahl, die wie "fertig" aussieht. Dazu: "Wird
gestoppt..." ist sofort sichtbar und bleibt es, ein gestoppter Lauf endet
gelb als "Abgebrochen" statt gruen als "Fertig", und die Player-Leiste zeigt
nicht "Fertig", solange ein anderes Modul noch laeuft.

Lauf: QT_QPA_PLATFORM=offscreen py -m pytest tests/test_run_phase_display.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest import mock

try:
    from PySide6.QtWidgets import QApplication
    from PySide6.QtTest import QTest
    _QT_OK = True
except Exception:
    _QT_OK = False

from tests.test_beatport_wiring import _WindowBase

ELLIPSIS = "…"
DEDUP_LABEL = "Gleiche Playlist mit Library ab..."


class _Cancelled:
    """Worker-Ersatz nach einem Stop (kein QThread: stop_workers ignoriert ihn)."""

    def __init__(self, cancelled=True):
        self._flag = cancelled

    def _is_cancelled(self):
        return self._flag

    def cancel(self):
        self._flag = True

    def isRunning(self):
        return False


class _PageBase(_WindowBase):
    def _page(self, cls):
        page = cls()
        self.addCleanup(self._dispose_widget, page)
        seen = []
        page.run_changed.connect(lambda _m, s, c, t, st: seen.append((s, c, t, st)))
        return page, seen

    def _settle(self):
        for _ in range(3):
            self.app.processEvents()

    def _begin(self, page):
        """Lauf-Start wie in _start(): Buttons + unbestimmte Leiste."""
        page._set_running(True)
        page._progress_reset(page._progress)
        self._settle()


def _spotify_pages():
    from musicautomate.gui.pages.finder_page import FinderPage
    from musicautomate.gui.pages.download_page import DownloadPage
    return (FinderPage, DownloadPage)


def _stoppable_pages():
    from musicautomate.gui.pages.genre_page import GenrePage
    from musicautomate.gui.pages.cover_page import CoverPage
    from musicautomate.gui.pages.mp3gain_page import MP3GainPage
    return _spotify_pages() + (GenrePage, CoverPage, MP3GainPage)


# ---------------------------------------------------------------------------
# Library-Abgleich (Finder + Downloader): Vorphase ohne Zaehler
# ---------------------------------------------------------------------------

class LibraryCheckPhaseTests(_PageBase):
    def test_library_check_never_shows_a_finished_looking_count(self):
        for cls in _spotify_pages():
            with self.subTest(page=cls.__name__):
                page, seen = self._page(cls)
                self._begin(page)
                for tick in range(0, 4):            # 0/3 (Scan) ... 3/3
                    page._on_dedup_progress(tick, 3)
                self._settle()
                # Der gemeldete Bug: hier stand "3 / 3".
                self.assertEqual(page._hero.stat.text(), ELLIPSIS)
                self.assertEqual(page._progress.maximum(), 0, "Leiste bleibt unbestimmt")
                self.assertNotIn((3, 3), [(c, t) for _s, c, t, _st in seen])

    def test_library_check_names_the_phase_in_hero_and_player_bar(self):
        for cls in _spotify_pages():
            with self.subTest(page=cls.__name__):
                page, seen = self._page(cls)
                self._begin(page)
                page._on_dedup_progress(0, 3)
                self._settle()
                self.assertEqual(page._status.text(), DEDUP_LABEL)
                self.assertFalse(page._status.isHidden(), "Phasenname muss sichtbar sein")
                # Player-Leiste: Titel = Phasenname (nicht der Seitentitel).
                self.assertEqual(seen[-1], (DEDUP_LABEL, 0, 0, "running"))

    def test_library_check_ticks_do_not_flood_the_player_bar(self):
        page, seen = self._page(_spotify_pages()[0])
        self._begin(page)
        before = len(seen)
        for tick in range(0, 201):
            page._on_dedup_progress(tick, 200)
        self._settle()
        self.assertEqual(len(seen) - before, 1, "eine Meldung pro Phase, nicht pro Track")

    def test_counter_starts_at_zero_when_the_main_phase_begins(self):
        for cls in _spotify_pages():
            with self.subTest(page=cls.__name__):
                page, _seen = self._page(cls)
                self._begin(page)
                page._on_dedup_progress(3, 3)
                page._on_progress(0, 3)
                self._settle()
                self.assertEqual(page._hero.stat.text(), "0 / 3")
                page._on_progress(1, 3)
                self._settle()
                self.assertEqual(page._hero.stat.text(), "1 / 3")

    def test_stop_before_the_first_track_does_not_report_all_done(self):
        page, seen = self._page(_spotify_pages()[0])
        self._begin(page)
        page._on_dedup_progress(3, 3)
        page._progress_done(page._progress, success=False)
        self._settle()
        self.assertEqual(seen[-1][1:], (0, 0, "stopped"))

    def test_late_library_tick_after_the_run_changes_nothing(self):
        page, seen = self._page(_spotify_pages()[0])
        self._begin(page)
        page._on_progress(3, 3)
        page._progress_done(page._progress, success=True)
        page._status.setText("Fertig: 1/3 Upgrades gefunden")
        self._settle()
        before = list(seen)
        page._on_dedup_progress(1, 3)
        self._settle()
        self.assertEqual(page._run_state, "done")
        self.assertEqual(page._status.text(), "Fertig: 1/3 Upgrades gefunden")
        self.assertEqual(seen, before)


class FinderRealThreadTests(_PageBase):
    """Der gemeldete Ablauf mit echtem FinderWorker (QThread) und echtem
    ExtendedFinder.run(): 3 Tracks, Library-Abgleich an, keine Duplikate, die
    Shop-Suche haengt (hier: bis der Test sie freigibt). Die Anzeige darf bis
    zum ersten fertig gesuchten Track nie "3 / 3" zeigen."""

    def test_counter_never_shows_all_done_before_the_first_track_is_searched(self):
        import functools
        import tempfile
        import threading
        import time
        from musicautomate.core import extended_finder as ef_mod
        from musicautomate.core import skip_list as sl_mod
        from musicautomate.core.library_index import LibraryIndex
        from musicautomate.gui.pages.finder_page import FinderPage
        from tests.test_finder_phase_progress import _run_cfg, _track

        tracks = [_track("idA", "Alpha", "ArtistA"), _track("idB", "Beta", "ArtistB"),
                  _track("idC", "Gamma", "ArtistC")]
        lib = tempfile.TemporaryDirectory()
        self.addCleanup(lib.cleanup)
        os.makedirs(os.path.join(lib.name, "Techno"))
        open(os.path.join(lib.name, "Techno", "Someone - Else (Extended Mix).mp3"), "w").close()

        release = threading.Event()
        self.addCleanup(release.set)   # nie einen Worker-Thread haengen lassen
        searching = threading.Event()

        def process(_self, _sp, _pl, _track_, _idx, _total):
            searching.set()
            release.wait(20)
            return "not_found"

        page, seen = self._page(FinderPage)
        page._url_input.setText("https://open.spotify.com/playlist/x")
        samples = []

        def pump(until, timeout=15.0):
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                self.app.processEvents()
                samples.append(page._hero.stat.text())
                if until():
                    return True
                time.sleep(0.005)
            return False

        E = ef_mod.ExtendedFinder
        with mock.patch.object(ef_mod, "Config", return_value=_run_cfg()), \
             mock.patch.object(E, "_create_spotify", lambda _s: mock.Mock()), \
             mock.patch.object(E, "_fetch_playlist_tracks", lambda _s, _sp, _pl: list(tracks)), \
             mock.patch.object(E, "_process_track", process), \
             mock.patch.object(ef_mod, "LibraryIndex",
                               functools.partial(LibraryIndex, library_dir=lib.name)), \
             mock.patch.object(ef_mod, "reset_selenium_slots", lambda **k: None), \
             mock.patch.object(ef_mod, "kill_all_active_drivers", lambda: 0), \
             mock.patch.object(sl_mod, "load_skip_id_set", lambda: set()), \
             mock.patch.object(sl_mod, "load_skip_entries", lambda: {}), \
             mock.patch.object(sl_mod, "load_found_id_set", lambda: set()), \
             mock.patch("musicautomate.gui.pages.spotify_page.AppLogger"):
            page._start()
            self.assertTrue(pump(searching.is_set), "Shop-Suche hat nie begonnen")
            # Die Suche "laeuft" (haengt): Anzeige eine Weile beobachten.
            pump(lambda: False, timeout=0.4)
            waiting = list(samples)
            shown_while_searching = page._hero.stat.text()
            release.set()
            self.assertTrue(pump(lambda: page._run_state != "running"), "Lauf endete nicht")
            page._worker.wait(5000)
            self._settle()

        self.assertNotIn("3 / 3", waiting, "vor dem ersten fertigen Track darf nie 'alle erledigt' stehen")
        self.assertEqual(shown_while_searching, "0 / 3")
        self.assertEqual(page._run_state, "done")
        # Player-Leiste: die Zahl laeuft nie rueckwaerts und endet bei 3/3.
        counts = [c for _s, c, _t, _st in seen]
        self.assertEqual(counts, sorted(counts))
        self.assertEqual(seen[-1][1:], (3, 3, "done"))


# ---------------------------------------------------------------------------
# Nachphasen: Zaehler der Hauptphase bleibt der Endstand
# ---------------------------------------------------------------------------

class TailPhaseTests(_PageBase):
    def test_cover_thumbnail_phase_replaces_the_full_counter(self):
        from musicautomate.gui.pages.cover_page import CoverPage
        page, seen = self._page(CoverPage)
        self._begin(page)
        page._on_progress(3, 3)                     # letzte Spotify-Suche fertig
        self._settle()
        self.assertEqual(page._hero.stat.text(), "3 / 3")
        page._on_phase("thumbnails")                # ... aber der Worker laeuft weiter
        self._settle()
        self.assertEqual(page._hero.stat.text(), ELLIPSIS)
        self.assertEqual(page._status.text(), "Lade Vorschaubilder...")
        self.assertFalse(page._status.isHidden())
        self.assertEqual(seen[-1], ("Lade Vorschaubilder...", 0, 0, "running"))

    def test_final_state_keeps_the_main_phase_count_after_a_tail_phase(self):
        from musicautomate.gui.pages.cover_page import CoverPage
        page, seen = self._page(CoverPage)
        self._begin(page)
        page._on_progress(3, 3)
        page._on_phase("thumbnails")
        page._on_finished({"found": 3, "not_found": 0, "error": 0, "skipped": 0, "files": []})
        self._settle()
        self.assertEqual(seen[-1][1:], (3, 3, "done"))

    def test_unknown_phase_key_is_ignored(self):
        from musicautomate.gui.pages.cover_page import CoverPage
        page, _seen = self._page(CoverPage)
        self._begin(page)
        page._on_progress(2, 3)
        page._on_phase("gibt-es-nicht")
        self._settle()
        self.assertEqual(page._hero.stat.text(), "2 / 3")

    def test_cover_worker_announces_the_thumbnail_phase_after_the_last_tick(self):
        from musicautomate.gui.widgets import workers

        class _Fetcher:
            def __init__(self, log=None):
                pass

            def process_directory(self, directory, progress_cb=None, cancel_check=None):
                progress_cb(1, 1)
                return {"found": 1, "files": [{"filepath": "a.mp3", "status": "found"}]}

        worker = workers.CoverWorker("dir")
        events = []
        worker.progress.connect(lambda c, t: events.append(("progress", c, t)))
        worker.phase.connect(lambda key: events.append(("phase", key)))
        with mock.patch("musicautomate.core.cover_fetcher.CoverArtFetcher", _Fetcher), \
             mock.patch.object(workers.CoverWorker, "_decode_thumb",
                               classmethod(lambda cls, fp: events.append(("thumb", fp)))):
            worker._do_work()
        self.assertEqual(events, [("progress", 1, 1), ("phase", "thumbnails"), ("thumb", "a.mp3")])

    def test_cover_worker_without_files_announces_no_phase(self):
        from musicautomate.gui.widgets import workers

        class _Fetcher:
            def __init__(self, log=None):
                pass

            def process_directory(self, directory, progress_cb=None, cancel_check=None):
                return {"found": 0, "files": []}

        worker = workers.CoverWorker("dir")
        phases = []
        worker.phase.connect(phases.append)
        with mock.patch("musicautomate.core.cover_fetcher.CoverArtFetcher", _Fetcher):
            worker._do_work()
        self.assertEqual(phases, [])

    def test_stop_cuts_the_thumbnail_phase_short_and_marks_the_run_aborted(self):
        """Die Vorschaubilder ALLER Dateien zu laden kann dauern — Stop muss
        dort greifen (uebrige Zeilen bleiben ohne Bild) und der Lauf endet
        als abgebrochen."""
        from musicautomate.gui.widgets import workers

        class _Fetcher:
            def __init__(self, log=None):
                pass

            def process_directory(self, directory, progress_cb=None, cancel_check=None):
                return {"found": 3, "aborted": False, "files": [
                    {"filepath": f"{n}.mp3", "status": "found"} for n in "abc"]}

        worker = workers.CoverWorker("dir")
        decoded = []

        def decode(cls, fp):
            decoded.append(fp)
            worker.cancel()          # Stop waehrend des ersten Bildes
            return "img"

        with mock.patch("musicautomate.core.cover_fetcher.CoverArtFetcher", _Fetcher), \
             mock.patch.object(workers.CoverWorker, "_decode_thumb", classmethod(decode)):
            result = worker._do_work()
        self.assertEqual(decoded, ["a.mp3"])
        self.assertTrue(result["aborted"])
        self.assertEqual([e.get("thumb") for e in result["files"]], ["img", None, None])

    def test_complete_thumbnail_phase_keeps_the_verdict_of_the_core(self):
        from musicautomate.gui.widgets import workers

        class _Fetcher:
            def __init__(self, log=None):
                pass

            def process_directory(self, directory, progress_cb=None, cancel_check=None):
                return {"found": 1, "aborted": False,
                        "files": [{"filepath": "a.mp3", "status": "found"}]}

        worker = workers.CoverWorker("dir")
        with mock.patch("musicautomate.core.cover_fetcher.CoverArtFetcher", _Fetcher), \
             mock.patch.object(workers.CoverWorker, "_decode_thumb", classmethod(lambda cls, fp: "img")):
            result = worker._do_work()
        self.assertFalse(result["aborted"])
        self.assertEqual(result["files"][0]["thumb"], "img")

    def test_counted_phase_after_a_tail_phase_drops_the_remembered_count(self):
        """Gemerkter Stand der Hauptphase gilt nur, solange KEINE gezaehlte
        Phase mehr folgt — sonst meldete ein spaeteres Ende auf unbestimmter
        Leiste den veralteten Stand."""
        from musicautomate.gui.pages.cover_page import CoverPage
        page, seen = self._page(CoverPage)
        self._begin(page)
        page._progress.setMaximum(10)
        page._progress.setValue(5)
        page._set_run_phase("Zwischenphase")
        page._progress.setMaximum(4)          # neue gezaehlte Phase
        page._progress.setValue(4)
        page._progress.setMaximum(0)          # ... endet unbestimmt
        page._progress_done(page._progress, success=True)
        self._settle()
        self.assertEqual(seen[-1][1:], (0, 0, "done"))

    def test_new_run_does_not_inherit_the_remembered_count(self):
        from musicautomate.gui.pages.cover_page import CoverPage
        page, seen = self._page(CoverPage)
        self._begin(page)
        page._progress.setMaximum(10)
        page._progress.setValue(5)
        page._set_run_phase("Zwischenphase")
        # Lauf wird ohne _progress_done verlassen (z.B. Page-Reset), neuer Lauf:
        self._begin(page)
        page._progress_done(page._progress, success=True)
        self._settle()
        self.assertEqual(seen[-1][1:], (0, 0, "done"))


# ---------------------------------------------------------------------------
# Stop: sofort sichtbar, bleibt stehen, endet nicht gruen
# ---------------------------------------------------------------------------

class StopFeedbackTests(_PageBase):
    def test_stop_label_is_visible_at_once_and_reaches_the_player_bar(self):
        for cls in _stoppable_pages():
            with self.subTest(page=cls.__name__):
                page, seen = self._page(cls)
                self._begin(page)
                page._on_progress(2, 10)
                self._settle()
                self.assertTrue(page._status.isHidden(), "Zaehlertext ist ein Duplikat der Kennzahl")
                page._worker = _Cancelled(False)
                page._stop()
                self._settle()
                self.assertEqual(page._status.text(), "Wird gestoppt...")
                self.assertFalse(page._status.isHidden())
                self.assertEqual(seen[-1], ("Wird gestoppt...", 2, 10, "running"))

    def test_watcher_stop_reaches_the_player_bar_too(self):
        """Der Watcher-Status traegt keinen Zaehler (war also nie ausgeblendet),
        die Player-Leiste erfuhr vom Stop aber erst mit dem naechsten Tick."""
        from musicautomate.gui.pages.watcher_page import WatcherPage
        page, seen = self._page(WatcherPage)
        self._begin(page)
        page._on_progress(2, 10)
        self._settle()
        page._worker = _Cancelled(False)
        page._stop()
        self._settle()
        self.assertEqual(seen[-1], ("Wird gestoppt...", 2, 10, "running"))

    def test_stop_label_survives_the_next_progress_tick(self):
        for cls in _stoppable_pages():
            with self.subTest(page=cls.__name__):
                page, _seen = self._page(cls)
                self._begin(page)
                page._on_progress(2, 10)
                page._worker = _Cancelled(False)
                page._stop()
                page._on_progress(3, 10)            # der laufende Track wird noch fertig
                self._settle()
                self.assertEqual(page._status.text(), "Wird gestoppt...")
                self.assertFalse(page._status.isHidden())
                self.assertEqual(page._hero.stat.text(), "3 / 10")

    def test_next_run_shows_progress_text_again(self):
        from musicautomate.gui.pages.genre_page import GenrePage
        page, _seen = self._page(GenrePage)
        self._begin(page)
        page._worker = _Cancelled(False)
        page._stop()
        page._progress_done(page._progress, success=False)
        self._begin(page)
        page._on_progress(1, 10)
        self.assertEqual(page._status.text(), "Verarbeite 1/10...")

    def test_stopped_run_does_not_end_as_done(self):
        from musicautomate.gui.pages.genre_page import GenrePage
        from musicautomate.gui.pages.cover_page import CoverPage
        from musicautomate.gui.pages.mp3gain_page import MP3GainPage
        from musicautomate.gui.pages.download_page import DownloadPage
        cases = (
            (GenrePage, {"total": 5, "detected": 3, "results": []}),
            (CoverPage, {"found": 1, "not_found": 0, "error": 0, "skipped": 4, "files": []}),
            (MP3GainPage, {"processed": 2, "skipped": 0, "already": 0, "errors": [], "total": 20,
                           "results": []}),
            (DownloadPage, {"downloaded": 7, "matched": 7, "removed": 7}),
        )
        for cls, result in cases:
            with self.subTest(page=cls.__name__):
                page, seen = self._page(cls)
                self._begin(page)
                page._on_progress(5, 20)
                page._worker = _Cancelled(True)
                page._on_finished(dict(result))
                self._settle()
                self.assertEqual(page._run_state, "stopped")
                self.assertTrue(page._status.text().startswith("Abgebrochen"), page._status.text())
                self.assertEqual(seen[-1][1:], (5, 20, "stopped"))

    def test_regular_end_is_still_done(self):
        from musicautomate.gui.pages.genre_page import GenrePage
        from musicautomate.gui.pages.cover_page import CoverPage
        from musicautomate.gui.pages.mp3gain_page import MP3GainPage
        from musicautomate.gui.pages.download_page import DownloadPage
        cases = (
            (GenrePage, {"total": 5, "detected": 3, "results": []}),
            (CoverPage, {"found": 1, "not_found": 0, "error": 0, "skipped": 4, "files": []}),
            (MP3GainPage, {"processed": 2, "skipped": 0, "already": 0, "errors": [], "total": 20,
                           "results": []}),
            (DownloadPage, {"downloaded": 7, "matched": 7, "removed": 7}),
        )
        for cls, result in cases:
            with self.subTest(page=cls.__name__):
                page, _seen = self._page(cls)
                self._begin(page)
                page._on_progress(20, 20)
                page._worker = _Cancelled(False)
                page._on_finished(dict(result))
                self._settle()
                self.assertEqual(page._run_state, "done")
                self.assertTrue(page._status.text().startswith("Fertig"), page._status.text())

    def test_late_stop_after_the_last_item_is_still_done(self):
        """Stop kam, als der letzte Eintrag schon lief: der Core hat alles
        verarbeitet und meldet aborted=False — das Cancel-Flag des Workers
        darf daraus kein 'Abgebrochen' machen (Review 10.11.2026)."""
        from musicautomate.gui.pages.genre_page import GenrePage
        from musicautomate.gui.pages.cover_page import CoverPage
        from musicautomate.gui.pages.mp3gain_page import MP3GainPage
        cases = (
            (GenrePage, {"total": 5, "detected": 3, "results": [], "aborted": False}),
            (CoverPage, {"found": 1, "not_found": 0, "error": 0, "skipped": 4, "files": [],
                         "aborted": False}),
            (MP3GainPage, {"processed": 20, "skipped": 0, "already": 0, "errors": [], "total": 20,
                           "results": [], "aborted": False}),
        )
        for cls, result in cases:
            with self.subTest(page=cls.__name__):
                page, _seen = self._page(cls)
                self._begin(page)
                page._on_progress(20, 20)
                page._worker = _Cancelled(True)
                page._on_finished(dict(result))
                self._settle()
                self.assertEqual(page._run_state, "done")
                self.assertTrue(page._status.text().startswith("Fertig"), page._status.text())

    def test_core_verdict_beats_the_cancel_flag_and_the_flag_is_the_fallback(self):
        from musicautomate.gui.pages.genre_page import GenrePage
        page, _seen = self._page(GenrePage)
        for cancelled, result, expected in (
            (True, {"aborted": False}, False),   # Core sagt: komplett durch
            (False, {"aborted": True}, True),    # Core sagt: abgebrochen
            (True, {}, True),                    # Core sagt nichts -> Cancel-Flag
            (True, None, True),
            (False, {}, False),
            (False, None, False),
        ):
            with self.subTest(cancelled=cancelled, result=result):
                page._worker = _Cancelled(cancelled)
                self.assertIs(page._run_aborted(result), expected)
        page._worker = None
        self.assertIs(page._run_aborted({}), False)

    def test_aborted_result_without_cancel_is_stopped_too(self):
        """Downloader: ungueltige URL / Abbruch im Library-Abgleich liefern
        result['aborted'] — das ist kein regulaeres Ende."""
        from musicautomate.gui.pages.download_page import DownloadPage
        from musicautomate.gui.pages.mp3gain_page import MP3GainPage
        for cls, result in (
            (DownloadPage, {"downloaded": 0, "matched": 0, "removed": 0, "aborted": True}),
            (MP3GainPage, {"processed": 1, "skipped": 0, "already": 0, "errors": [], "total": 9,
                           "results": [], "aborted": True}),
        ):
            with self.subTest(page=cls.__name__):
                page, _seen = self._page(cls)
                self._begin(page)
                page._worker = _Cancelled(False)
                page._on_finished(result)
                self._settle()
                self.assertEqual(page._run_state, "stopped")
                self.assertTrue(page._status.text().startswith("Abgebrochen"))


# ---------------------------------------------------------------------------
# Player-Leiste
# ---------------------------------------------------------------------------

class PlayerBarTests(_PageBase):
    def test_no_working_ellipsis_next_to_a_finished_badge(self):
        from musicautomate.gui.widgets.beatport_widgets import PlayerBar
        bar = PlayerBar()
        self.addCleanup(self._dispose_widget, bar)
        bar.on_run("Genre", "Scanne...", 0, 0, "running")
        self.assertEqual(bar._left.text(), ELLIPSIS)
        for state in ("done", "stopped"):
            with self.subTest(state=state):
                bar.on_run("Genre", "Scanne...", 0, 0, "running")
                bar.on_run("Genre", "Fertig", 0, 0, state)
                self.assertNotEqual(bar._left.text(), ELLIPSIS)
                self.assertEqual(bar._left.text(), "0")

    def test_bar_returns_to_the_module_that_is_still_running(self):
        w = self._window()
        genre = w._ensure_page(0)
        cover = w._ensure_page(1)
        for page, cur, total in ((cover, 1, 5), (genre, 3, 10)):
            page._set_running(True)
            page._progress_reset(page._progress)
            page._progress.setMaximum(total)
            page._progress.setValue(cur)
            QTest.qWait(40)
        self.assertIs(w._running_page, genre)
        genre._progress_done(genre._progress, success=True)
        genre._status.setText("Fertig: 10/10 Genres erkannt")
        QTest.qWait(60)
        # Cover laeuft noch: die Leiste darf nicht bei "Genre – Fertig" stehen bleiben.
        self.assertIs(w._running_page, cover)
        self.assertEqual(w._player_bar._badge.text(), "LÄUFT")
        self.assertEqual(w._player_bar._sub.text(), "Cover")
        self.assertEqual(w._player_bar._right.text(), "5")
        self.assertTrue(w._player_bar._stop.isEnabled())


if not _QT_OK:  # pragma: no cover - ohne PySide6 gibt es hier nichts zu testen
    del (LibraryCheckPhaseTests, FinderRealThreadTests, TailPhaseTests, StopFeedbackTests,
         PlayerBarTests)


if __name__ == "__main__":
    unittest.main()
