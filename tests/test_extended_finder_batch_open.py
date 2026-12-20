"""Extended Finder: Fund-Links gesammelt am Lauf-Ende oeffnen (28.11.2026).

Anforderung: Der Extended Finder oeffnet am Ende des Laufs alle Links
gesammelt im Browser. Die Ergebnisse erscheinen schon vorher, geoeffnet wird
erst am Ende, alle zusammen.

Bis dahin rief der Finder webbrowser.open(url) im Moment des Funds auf
(SoundCloud, Hypeddit, Beatport, Bandcamp, Hardtunes, Blackreaper; aus den
Worker-Threads, mehrere parallel). Jetzt:
- waehrend des Laufs wie bisher Log, Kachel, found_upgrades.txt und Panel
  (upgrade_cb) — aber KEIN Browser;
- am Ende (finally von run(): auch nach Stop und nach einem Fehler — der
  Track ist dann schon aus der Playlist) alle Links in Fund-Reihenfolge,
  jeder einmal, mit kurzer Pause dazwischen, im Thread von run()
  (FinderWorker, nie der GUI-Thread), plus EINE Sammelzeile im Log;
- ein Nachzuegler (Shop-Thread, der nach Stop erst nach dem Lauf-Ende
  fertig wird) oeffnet sofort, statt verloren zu gehen.

Shops, Spotify, Skip-/Fund-Listen, Artist-Tracker und webbrowser.open sind
durch einfache Funktionen/Klassen ersetzt — kein Test oeffnet einen echten
Browser oder schreibt nach %APPDATA%.

Lauf: PYTHONDONTWRITEBYTECODE=1 python -m pytest tests/test_extended_finder_batch_open.py -q -p no:cacheprovider
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import threading
import time
import unittest
from unittest import mock

from musicautomate.core import extended_finder as ef_mod
from musicautomate.core import i18n
from musicautomate.core import skip_list as sl_mod
from musicautomate.core.extended_finder import ExtendedFinder

try:
    from PySide6.QtCore import QCoreApplication
    _QT_OK = True
except Exception:
    _QT_OK = False

if _QT_OK:
    from tests.test_beatport_wiring import _WindowBase
else:  # pragma: no cover - ohne Qt nur die Core-Tests
    _WindowBase = unittest.TestCase

SEP = "=" * 50


def _track(tid, title):
    return {"id": tid, "name": title, "duration_ms": 120_000,
            "artists": [{"id": "a-" + tid, "name": "Artist " + tid}]}


def _url(title):
    return "https://shop.example/" + title.lower()


class _Cfg:
    def __init__(self, **extra):
        self._d = {
            "playlist_url": "https://open.spotify.com/playlist/x",
            "spotify_client_id": "id", "spotify_client_secret": "sec",
            "spotify_redirect_uri": "http://127.0.0.1:8888/callback",
            "finder_spotify_active": False, "finder_soundcloud_active": False,
            "finder_hypeddit_active": False, "finder_beatport_active": False,
            "finder_bandcamp_active": False, "finder_hardtunes_active": True,
            "finder_blackreaper_active": False, "library_dedup_enabled": False,
            "finder_max_workers": 1, "finder_remove_on_found": True,
            "finder_save_no_match": True,
        }
        self._d.update(extra)

    def __getitem__(self, key):
        return self._d.get(key, "")

    def get(self, key, default=None):
        return self._d.get(key, default)


class _Shop:
    """Gefakte Shop-Suche: hits = {Titel: Ergebnis} (Ergebnis wie beim echten
    Shop: (url, laenge) bzw. url). on_call(titel) laeuft im Shop-Thread vor
    der Antwort (Blockieren, Stop druecken)."""
    hits: dict = {}
    on_call = None

    def __init__(self, *_a, **_k):
        self.errored = False
        self.not_longer_len = None
        self.gate_url = None

    def _answer(self, title):
        hook = type(self).on_call
        if hook is not None:
            hook(title)
        return type(self).hits.get(title)

    def find_upgrade(self, _artist, title, *_a, **_k):      # Beatport/Bandcamp/Hardtunes/Blackreaper
        return self._answer(title)

    def find_download(self, _artist, title, *_a, **_k):     # SoundCloud
        return self._answer(title)

    def find_track_url(self, _artist, title, *_a, **_k):    # Hypeddit
        return self._answer(title)

    def resolve_gate_url(self, _url, *_a, **_k):
        return None


class _SC(_Shop):
    hits = {}


class _HY(_Shop):
    hits = {}


class _BP(_Shop):
    hits = {}


class _BC(_Shop):
    hits = {}


class _HT(_Shop):
    hits = {}


class _BR(_Shop):
    hits = {}


_SHOPS = {"SoundCloudSearch": _SC, "HypedditSearch": _HY, "BeatportSearch": _BP,
          "BandcampSearch": _BC, "HardtunesSearch": _HT, "BlackreaperSearch": _BR}


class _NoAuth:
    def __init__(self, *_a, **_k):
        pass


class _NoTracker:
    def __init__(self, *_a, **_k):
        pass

    def record(self, *_a, **_k):
        pass


class _Fakes:
    """Gemeinsame Fakes + Zeitleiste: self.events = [(art, wert), ...] in der
    Reihenfolge, in der Log, upgrade_cb, Playlist-Remove, Browser und Pausen
    sich gemeldet haben."""

    def _install_fakes(self):
        for cls in _SHOPS.values():
            cls.hits = {}
            cls.on_call = None
        self.events = []
        self._ev_lock = threading.Lock()
        self.opened = []          # (url, Thread-Ident) je ERFOLGREICHEM Oeffnen
        self.open_result = {}     # url -> Exception (wird geworfen) oder Rueckgabewert
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.found_file = os.path.join(tmp.name, "found_upgrades.txt")
        self.sp = mock.Mock()
        self.sp.playlist_remove_all_occurrences_of_items.side_effect = (
            lambda _pl, ids: self._event("removed", ids[0])
        )
        patches = [mock.patch.object(ef_mod, name, cls) for name, cls in _SHOPS.items()]
        patches += [
            mock.patch.object(ef_mod.webbrowser, "open", self._fake_open),
            mock.patch.object(ef_mod, "_link_pause", self._fake_pause),
            mock.patch.object(ef_mod, "FOUND_UPGRADES_FILE", self.found_file),
            mock.patch.object(ef_mod, "BeatportAuth", _NoAuth),
            mock.patch.object(ef_mod, "ArtistActivityTracker", _NoTracker),
            mock.patch.object(ef_mod, "reset_selenium_slots", lambda **_k: None),
            mock.patch.object(ef_mod, "kill_all_active_drivers", lambda: 0),
            mock.patch.object(ef_mod, "cancel_pending_waits", lambda: None),
            mock.patch.object(sl_mod, "load_skip_id_set", lambda: set()),
            mock.patch.object(sl_mod, "load_skip_entries", lambda: {}),
            mock.patch.object(sl_mod, "record_skip_search", lambda *_a, **_k: None),
            mock.patch.object(sl_mod, "load_found_id_set", lambda: set()),
            mock.patch.object(sl_mod, "append_found_id", lambda *_a, **_k: None),
            mock.patch.object(sl_mod, "append_skip_id", lambda *_a, **_k: None),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    # -- Fakes -------------------------------------------------------------
    def _event(self, kind, value):
        with self._ev_lock:
            self.events.append((kind, value))

    def _log(self, msg, track=""):
        self._event("log", msg)

    def _fake_open(self, url, *_a, **_k):
        self._event("open", url)
        outcome = self.open_result.get(url, True)
        if isinstance(outcome, BaseException):
            raise outcome
        if outcome:
            self.opened.append((url, threading.get_ident()))
        return outcome

    def _fake_pause(self, seconds):
        self._event("pause", seconds)

    # -- Auswertung --------------------------------------------------------
    def of(self, kind):
        return [v for k, v in self.events if k == kind]

    def first(self, kind, pred=lambda _v: True):
        return next(i for i, (k, v) in enumerate(self.events) if k == kind and pred(v))

    def last(self, kind, pred=lambda _v: True):
        return max(i for i, (k, v) in enumerate(self.events) if k == kind and pred(v))

    def opened_urls(self):
        return [u for u, _tid in self.opened]

    def link_lines(self):
        return [m for m in self.of("log") if "im Browser geöffnet" in m]

    def _finder(self, max_workers=1, log=None, **cfg):
        with mock.patch.object(ef_mod, "Config",
                               return_value=_Cfg(finder_max_workers=max_workers, **cfg)):
            return ExtendedFinder(log=log or self._log,
                                  upgrade_cb=lambda line: self._event("upgrade", line))

    def _run(self, finder, tracks, **kw):
        # Instanz-Attribute (ExtendedFinder ist kein QObject) — einfache Funktionen.
        finder._create_spotify = lambda: self.sp
        finder._fetch_playlist_tracks = lambda _sp, _pl: list(tracks)
        return finder.run(**kw)

    @staticmethod
    def _wait_until(cond, timeout=10.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if cond():
                return True
            time.sleep(0.005)
        return False


class _Base(_Fakes, unittest.TestCase):
    def setUp(self):
        self._install_fakes()


# ---------------------------------------------------------------------------
# Regulaerer Lauf
# ---------------------------------------------------------------------------

class BatchOpenAtTheEndTests(_Base):
    def test_every_shop_shows_its_find_during_the_run_and_opens_only_at_the_end(self):
        titles = ["One", "Two", "Three", "Four", "Five", "Six"]
        _SC.hits = {"One": _url("One")}
        _HY.hits = {"Two": _url("Two")}
        _BP.hits = {"Three": (_url("Three"), 300)}
        _BC.hits = {"Four": (_url("Four"), 300)}
        _HT.hits = {"Five": (_url("Five"), 300)}
        _BR.hits = {"Six": _url("Six")}
        f = self._finder(
            finder_soundcloud_active=True, finder_hypeddit_active=True,
            finder_beatport_active=True, beatport_username="u", beatport_password="p",
            finder_bandcamp_active=True, finder_blackreaper_active=True,
        )
        tracks = [_track(f"T{i}", title) for i, title in enumerate(titles, start=1)]
        stats = self._run(f, tracks, progress_cb=lambda c, n: self._event("progress", c))

        expected = [_url(title) for title in titles]
        self.assertEqual(stats["found"], 6)
        self.assertFalse(stats["aborted"])
        # Am Ende: alle, in Fund-Reihenfolge, jeder genau einmal.
        self.assertEqual(self.opened_urls(), expected)
        # Waehrend des Laufs: Funde angezeigt (Panel/Datei), Tracks raus —
        # der Browser blieb zu: das erste Oeffnen kommt nach dem letzten
        # Fund, dem letzten Fortschritt und der FERTIG-Zeile.
        first_open = self.first("open")
        self.assertLess(self.last("upgrade"), first_open)
        self.assertLess(self.last("removed"), first_open)
        self.assertLess(self.last("progress"), first_open)
        self.assertLess(self.first("log", lambda m: m.startswith("FERTIG")), first_open)
        self.assertEqual([line.split()[1] for line in self.of("upgrade")], expected)
        with open(self.found_file, encoding="utf-8") as fh:
            self.assertEqual([line.split()[1] for line in fh], expected)
        self.assertEqual(self.of("removed"), [t["id"] for t in tracks])
        # EINE Sammelzeile, nach dem letzten Link.
        self.assertEqual(self.link_lines(), ["6 Links im Browser geöffnet."])
        self.assertGreater(self.first("log", lambda m: "im Browser geöffnet" in m), self.last("open"))

    def test_short_pause_between_links_longer_after_the_first(self):
        _HT.hits = {n: (_url(n), 300) for n in ("A", "B", "C")}
        f = self._finder()
        self._run(f, [_track("TA", "A"), _track("TB", "B"), _track("TC", "C")])
        timeline = [(k, v) for k, v in self.events if k in ("open", "pause")]
        self.assertEqual(timeline, [
            ("open", _url("A")), ("pause", ef_mod.FIRST_LINK_PAUSE_S),
            ("open", _url("B")), ("pause", ef_mod.LINK_PAUSE_S),
            ("open", _url("C")),
        ])
        self.assertGreater(ef_mod.FIRST_LINK_PAUSE_S, ef_mod.LINK_PAUSE_S)
        self.assertGreater(ef_mod.LINK_PAUSE_S, 0)

    def test_duplicate_links_open_once_but_every_find_is_shown(self):
        same = _url("release")
        _HT.hits = {"A": (same, 300), "B": (same, 300), "C": (_url("C"), 300)}
        f = self._finder()
        self._run(f, [_track("TA", "A"), _track("TB", "B"), _track("TC", "C")])
        self.assertEqual(self.opened_urls(), [same, _url("C")])
        self.assertEqual(len(self.of("upgrade")), 3)
        self.assertEqual(self.link_lines(), ["2 Links im Browser geöffnet."])

    def test_single_link_has_no_pause_and_a_singular_line(self):
        _HT.hits = {"A": (_url("A"), 300)}
        f = self._finder()
        self._run(f, [_track("TA", "A"), _track("TB", "B")])
        self.assertEqual(self.opened_urls(), [_url("A")])
        self.assertEqual(self.of("pause"), [])
        self.assertEqual(self.link_lines(), ["1 Link im Browser geöffnet."])

    def test_run_without_finds_opens_nothing_and_logs_no_line(self):
        f = self._finder()
        stats = self._run(f, [_track("TA", "A"), _track("TB", "B")])
        self.assertEqual(stats["not_found"], 2)
        self.assertEqual(self.of("open"), [])
        self.assertEqual(self.of("pause"), [])
        self.assertEqual(self.link_lines(), [])

    def test_empty_playlist_and_invalid_url_open_nothing(self):
        self._run(self._finder(), [])
        self._run(self._finder(playlist_url="kein-link"), [_track("TA", "A")])
        self.assertEqual(self.of("open"), [])
        self.assertEqual(self.link_lines(), [])

    def test_spotify_swap_is_no_browser_link(self):
        """Der Spotify-Treffer wird in der Playlist getauscht — wie bisher
        ohne Browser-Tab, also auch nicht im Sammel-Oeffnen."""
        class _SpotifyHit:
            def __init__(self, *_a, **_k):
                self.best_item = None
                self.not_longer_len = None
                self.errored = False

            def find_upgrade(self, *_a, **_k):
                return ("https://open.spotify.com/track/NEW", 300, "NEW")

        self.sp.playlist_items.return_value = {"items": [{"track": {"id": "TA"}}], "next": None}
        f = self._finder(finder_spotify_active=True)
        with mock.patch.object(ef_mod, "SpotifySearch", _SpotifyHit):
            stats = self._run(f, [_track("TA", "A")])
        self.assertEqual(stats["found"], 1)
        self.sp.playlist_add_items.assert_called_once_with("x", ["spotify:track:NEW"], position=0)
        self.assertEqual(len(self.of("upgrade")), 1)      # angezeigt wie bisher
        self.assertEqual(self.of("open"), [])
        self.assertEqual(self.link_lines(), [])

    def test_empty_urls_are_ignored(self):
        f = self._finder()
        f._queue_link(None)
        f._queue_link("")
        self.assertEqual(f._open_found_links(), 0)
        self.assertEqual(self.of("open"), [])
        self.assertEqual(self.link_lines(), [])

    def test_links_open_in_the_thread_that_runs_the_finder(self):
        _HT.hits = {"A": (_url("A"), 300), "B": (_url("B"), 300)}
        f = self._finder()
        runner = threading.Thread(target=self._run, args=(f, [_track("TA", "A"), _track("TB", "B")]))
        runner.start()
        runner.join(20)
        self.assertFalse(runner.is_alive())
        self.assertEqual(self.opened_urls(), [_url("A"), _url("B")])
        self.assertEqual({tid for _u, tid in self.opened}, {runner.ident})
        self.assertNotIn(threading.main_thread().ident, {tid for _u, tid in self.opened})

    def test_a_link_that_fails_to_open_does_not_cost_the_others(self):
        _HT.hits = {n: (_url(n), 300) for n in ("A", "B", "C", "D")}
        self.open_result = {_url("B"): OSError("startfile kaputt"), _url("C"): False}
        f = self._finder()
        self._run(f, [_track("T" + n, n) for n in ("A", "B", "C", "D")])
        self.assertEqual(self.of("open"), [_url(n) for n in ("A", "B", "C", "D")])
        self.assertEqual(self.opened_urls(), [_url("A"), _url("D")])
        logs = self.of("log")
        self.assertIn("Browser konnte den Link nicht öffnen: https://shop.example/b (startfile kaputt)", logs)
        self.assertIn("Browser konnte den Link nicht öffnen: https://shop.example/c (kein Browser gefunden)", logs)
        self.assertEqual(self.link_lines(), ["2 Links im Browser geöffnet."])

    def test_second_run_of_the_same_finder_starts_a_fresh_batch(self):
        _HT.hits = {"A": (_url("A"), 300)}
        f = self._finder()
        self._run(f, [_track("TA", "A")])
        _HT.hits = {"B": (_url("B"), 300)}
        f._log = self._log   # run() raeumt das Log am Ende ab
        f._upgrade_cb = lambda line: self._event("upgrade", line)
        self._run(f, [_track("TB", "B")])
        self.assertEqual(self.opened_urls(), [_url("A"), _url("B")])
        self.assertEqual(self.link_lines(), ["1 Link im Browser geöffnet."] * 2)


# ---------------------------------------------------------------------------
# Parallele Worker
# ---------------------------------------------------------------------------

class ParallelWorkerTests(_Base):
    def test_parallel_finds_open_once_each_in_discovery_order(self):
        titles = ["A", "B", "C", "D"]
        order = ["C", "A", "D", "B"]      # Fund-Reihenfolge, NICHT Playlist-Reihenfolge
        _HT.hits = {n: (_url(n), 300) for n in titles}
        cond = threading.Condition()
        turn = [0]
        inside = [0, 0]                   # [gerade in der Suche, Maximum]
        opened_during_search = []

        def on_call(title):
            with cond:
                inside[0] += 1
                inside[1] = max(inside[1], inside[0])
                opened_during_search.append(len(self.of("open")))
                ok = cond.wait_for(lambda: order[turn[0]] == title, timeout=10)
                inside[0] -= 1
            self.assertTrue(ok, f"{title} kam nie an die Reihe")
        _HT.on_call = on_call

        f = self._finder(max_workers=4)
        original = f._queue_link

        def queue_then_next(url):
            original(url)
            with cond:
                turn[0] = min(turn[0] + 1, len(order) - 1)
                cond.notify_all()
        f._queue_link = queue_then_next

        stats = self._run(f, [_track("T" + n, n) for n in titles])
        self.assertEqual(stats["found"], 4)
        self.assertGreaterEqual(inside[1], 2, "die Worker liefen nicht parallel")
        self.assertEqual(opened_during_search, [0, 0, 0, 0])
        self.assertEqual(self.opened_urls(), [_url(n) for n in order])
        self.assertEqual(self.link_lines(), ["4 Links im Browser geöffnet."])

    def test_many_workers_many_links_no_duplicates_no_losses(self):
        titles = [f"S{i:02d}" for i in range(40)]
        # Jeder fuenfte Track teilt seinen Link mit dem vorigen (Dublette).
        _HT.hits = {n: (_url(titles[i - 1] if i % 5 == 4 else n), 300) for i, n in enumerate(titles)}
        f = self._finder(max_workers=8)
        stats = self._run(f, [_track("T" + n, n) for n in titles])
        self.assertEqual(stats["found"], 40)
        expected = {_url(n) for i, n in enumerate(titles) if i % 5 != 4}
        self.assertEqual(len(self.opened_urls()), len(expected))
        self.assertEqual(set(self.opened_urls()), expected)
        self.assertEqual(self.link_lines(), [f"{len(expected)} Links im Browser geöffnet."])


# ---------------------------------------------------------------------------
# Stop und Fehler: kein Link geht verloren
# ---------------------------------------------------------------------------

class StopAndErrorTests(_Base):
    def test_stop_mid_run_opens_everything_found_so_far(self):
        _HT.hits = {"A": (_url("A"), 300), "C": (_url("C"), 300)}
        holder = {}

        def on_call(title):
            if title == "B":
                holder["finder"].stop()     # User drueckt Stop waehrend der Suche
        _HT.on_call = on_call
        f = holder["finder"] = self._finder()
        stats = self._run(f, [_track("TA", "A"), _track("TB", "B"), _track("TC", "C")])

        self.assertTrue(stats["aborted"])
        self.assertEqual(self.opened_urls(), [_url("A")])
        self.assertEqual(self.of("removed"), ["TA"])      # A ist schon raus aus der Playlist
        self.assertLess(self.first("log", lambda m: m.startswith("ABGEBROCHEN")), self.first("open"))
        self.assertEqual(self.link_lines(), ["1 Link im Browser geöffnet."])

    def test_straggler_found_after_the_end_opens_immediately(self):
        """Stop, waehrend ein Shop-Thread noch auf seine Antwort wartet: run()
        kehrt sofort zurueck (Executor ohne wait) und oeffnet, was da ist. Der
        Thread findet danach doch noch etwas und nimmt den Track aus der
        Playlist — sein Link oeffnet dann sofort statt verloren zu gehen."""
        _HT.hits = {"A": (_url("A"), 300), "B": (_url("B"), 300)}
        b_waiting, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)          # nie einen Thread haengen lassen

        def on_call(title):
            if title == "B":
                b_waiting.set()
                release.wait(10)
        _HT.on_call = on_call
        f = self._finder(max_workers=2)
        result = {}

        def runner():
            result["stats"] = self._run(f, [_track("TA", "A"), _track("TB", "B")])
            self._event("run_returned", None)
        thread = threading.Thread(target=runner)
        thread.start()
        self.assertTrue(b_waiting.wait(10))
        self.assertTrue(self._wait_until(lambda: len(self.of("upgrade")) == 1), "A wurde nie gefunden")
        f.stop()
        thread.join(10)
        self.assertFalse(thread.is_alive(), "run() kam nach Stop nicht zurueck")
        self.assertTrue(result["stats"]["aborted"])
        self.assertEqual(self.opened_urls(), [_url("A")])

        release.set()
        self.assertTrue(self._wait_until(lambda: "TB" in self.of("removed")), "B kam nie an")
        self.assertEqual(self.opened_urls(), [_url("A"), _url("B")])
        self.assertGreater(self.first("open", lambda u: u == _url("B")), self.first("run_returned"))
        # B ist kein zweites Mal in der naechsten Sammlung o.ae.
        f._queue_link(_url("B"))
        self.assertEqual(self.opened_urls(), [_url("A"), _url("B")])

    def test_exception_during_the_run_still_opens_the_links(self):
        _HT.hits = {"A": (_url("A"), 300)}

        def progress(current, _total):
            if current >= 1:
                raise RuntimeError("GUI weg")
        f = self._finder()
        stats = self._run(f, [_track("TA", "A"), _track("TB", "B")], progress_cb=progress)
        self.assertTrue(stats["aborted"])
        self.assertEqual(self.opened_urls(), [_url("A")])
        self.assertLess(self.first("log", lambda m: m.startswith("FEHLER: GUI weg")), self.first("open"))
        self.assertEqual(self.link_lines(), ["1 Link im Browser geöffnet."])

    def test_exception_in_the_final_summary_still_opens_the_links(self):
        """Der innere finally-Pfad: wirft schon die Abschlusszeile (Log-Abnehmer
        weg), gehen die Links trotzdem auf, und der Rueckkanal wird abgeraeumt."""
        _HT.hits = {"A": (_url("A"), 300)}

        def log(msg, track=""):
            if msg == SEP:
                raise RuntimeError("Log-Abnehmer weg")
            self._log(msg, track)
        f = self._finder(log=log)
        with self.assertRaises(RuntimeError):
            self._run(f, [_track("TA", "A")], track_state_cb=lambda *_a: None)
        self.assertEqual(self.opened_urls(), [_url("A")])
        self.assertEqual(self.link_lines(), ["1 Link im Browser geöffnet."])
        self.assertIsNone(f._track_state_cb)
        self.assertIsNone(f._track_removed_cb)

    def test_link_after_the_batch_opens_once_and_immediately(self):
        _HT.hits = {"A": (_url("A"), 300)}
        f = self._finder()
        self._run(f, [_track("TA", "A")])
        f._queue_link(_url("A"))              # schon offen -> nicht noch einmal
        f._queue_link(_url("late"))           # Nachzuegler -> sofort
        f._queue_link(_url("late"))
        self.assertEqual(self.opened_urls(), [_url("A"), _url("late")])


# ---------------------------------------------------------------------------
# Fenster schliessen / Sprachwechsel: kurze Pausen (hurry_links)
# ---------------------------------------------------------------------------

class HurryTests(_Base):
    """Review 29.11.2026: FinderPage.stop_workers wartet im GUI-Thread
    hoechstens STOP_GRACE_MS (20 s) auf das Lauf-Ende, danach terminate().
    Mit 1,5 s + 0,4 s je Link passten nur ~48 Links hinein — das Fenster hing,
    der Rest ging verloren. Mit hurry_links bleibt die Pause nach dem ersten
    Link (Browser-Start), danach je HURRY_LINK_PAUSE_S."""

    def _queue(self, finder, n):
        for i in range(n):
            finder._queue_link(_url(f"L{i:02d}"))
        return [_url(f"L{i:02d}") for i in range(n)]

    def test_without_hurry_the_normal_rhythm_stays(self):
        f = self._finder()
        urls = self._queue(f, 4)
        self.assertEqual(f._open_found_links(), 4)
        self.assertEqual(self.opened_urls(), urls)
        self.assertEqual(self.of("pause"), [ef_mod.FIRST_LINK_PAUSE_S, ef_mod.LINK_PAUSE_S, ef_mod.LINK_PAUSE_S])

    def test_hurry_opens_sixty_links_well_inside_the_stop_grace(self):
        f = self._finder()
        urls = self._queue(f, 60)
        f.hurry_links()
        self.assertEqual(f._open_found_links(), 60)
        self.assertEqual(self.opened_urls(), urls, "kein Link verloren, Fund-Reihenfolge")
        pauses = self.of("pause")
        self.assertEqual(pauses, [ef_mod.FIRST_LINK_PAUSE_S] + [ef_mod.HURRY_LINK_PAUSE_S] * 58)
        if _QT_OK:
            from musicautomate.gui.pages.finder_page import FinderPage
            self.assertLess(sum(pauses) * 1000, FinderPage.STOP_GRACE_MS / 2)
        self.assertEqual(self.link_lines(), ["60 Links im Browser geöffnet."])

    def test_hurry_during_the_batch_shortens_the_remaining_pauses(self):
        f = self._finder()
        urls = self._queue(f, 6)
        seen = []

        def pause(seconds):
            self._fake_pause(seconds)
            seen.append(seconds)
            if len(seen) == 2:
                f.hurry_links()            # Fenster wird mitten im Oeffnen geschlossen
        with mock.patch.object(ef_mod, "_link_pause", pause):
            self.assertEqual(f._open_found_links(), 6)
        self.assertEqual(self.opened_urls(), urls)
        self.assertEqual(seen, [ef_mod.FIRST_LINK_PAUSE_S, ef_mod.LINK_PAUSE_S] + [ef_mod.HURRY_LINK_PAUSE_S] * 3)

    def test_a_bare_finder_without_the_flag_keeps_the_normal_rhythm(self):
        f = ExtendedFinder.__new__(ExtendedFinder)
        f._log = self._log
        f._queue_link(_url("A"))
        f._queue_link(_url("B"))
        f._queue_link(_url("C"))
        self.assertEqual(f._open_found_links(), 3)
        self.assertEqual(self.of("pause"), [ef_mod.FIRST_LINK_PAUSE_S, ef_mod.LINK_PAUSE_S])


# ---------------------------------------------------------------------------
# Finder per __new__ (wie in den uebrigen Finder-Tests): sammelt, oeffnet nie
# ---------------------------------------------------------------------------

class BareFinderTests(_Base):
    def test_process_track_on_a_bare_finder_collects_without_opening(self):
        f = ExtendedFinder.__new__(ExtendedFinder)
        f._log = self._log
        f._stop_event = threading.Event()
        f._no_replacement_ids, f._no_replacement_lock = set(), threading.Lock()
        f._found_ids, f._found_lock = set(), threading.Lock()
        f._library_dup_ids = {}
        f._playlist_lock = threading.Lock()
        f._remove_on_found = True
        f._spotify_active = f._soundcloud_active = f._hypeddit_active = f._beatport_active = False
        f._bandcamp_active = f._blackreaper_active = False
        f._hardtunes_active = True
        f._save_result = lambda *_a, **_k: None
        _HT.hits = {"A": (_url("A"), 300)}
        self.assertEqual(f._process_track(self.sp, "pl", _track("TA", "A"), 1, 1), "found")
        self.assertEqual(self.of("open"), [])
        self.assertEqual(f._links, [_url("A")])
        self.assertEqual(f._open_found_links(), 1)
        self.assertEqual(self.opened_urls(), [_url("A")])


class TranslationTests(unittest.TestCase):
    def test_new_finder_strings_have_english_mappings(self):
        for key, placeholders in (
            ("1 Link im Browser geöffnet.", set()),
            ("{n} Links im Browser geöffnet.", {"{n}"}),
            ("Browser konnte den Link nicht öffnen: {url} ({err})", {"{url}", "{err}"}),
            ("kein Browser gefunden", set()),
        ):
            self.assertIn(key, i18n._EN)
            english = i18n._EN[key]
            self.assertNotEqual(english, key)
            for ph in placeholders:
                self.assertIn(ph, english)


# ---------------------------------------------------------------------------
# GUI: echte FinderPage + echter FinderWorker (QThread)
# ---------------------------------------------------------------------------

@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class FinderPageBatchOpenTests(_Fakes, _WindowBase):
    def setUp(self):
        super().setUp()
        self._install_fakes()

    def test_page_shows_finds_and_the_worker_opens_them_at_the_end(self):
        from musicautomate.gui.pages.finder_page import FinderPage

        _HT.hits = {"A": (_url("A"), 300), "B": (_url("B"), 300)}
        release = threading.Event()
        self.addCleanup(release.set)
        _HT.on_call = lambda _title: release.wait(10)
        page = FinderPage()
        self.addCleanup(self._dispose_widget, page)
        page._url_input.setText("https://open.spotify.com/playlist/x")
        logs = []

        def on_log(msg):
            logs.append(msg)

        E = ef_mod.ExtendedFinder
        tracks = [_track("TA", "A"), _track("TB", "B")]
        with mock.patch.object(ef_mod, "Config", return_value=_Cfg()), \
             mock.patch.object(E, "_create_spotify", lambda _s: self.sp), \
             mock.patch.object(E, "_fetch_playlist_tracks", lambda _s, _sp, _pl: list(tracks)), \
             mock.patch("musicautomate.gui.pages.spotify_page.AppLogger"):
            page._start()
            worker = page._worker
            worker.log_message.connect(on_log)
            self.assertEqual(worker.graceful_wait_ms, FinderPage.STOP_GRACE_MS)
            release.set()
            self.assertTrue(self._wait_until(lambda: not worker.isRunning(), 20), "Lauf endete nicht")
            for _ in range(5):
                QCoreApplication.processEvents()

        self.assertEqual(self.opened_urls(), [_url("A"), _url("B")])
        self.assertNotIn(threading.main_thread().ident, {tid for _u, tid in self.opened},
                         "Links muessen im Worker-Thread aufgehen, nicht im GUI-Thread")
        panel = page._upgrades_text.toPlainText()
        self.assertIn(_url("A"), panel)
        self.assertIn(_url("B"), panel)
        self.assertIn("2 Links im Browser geöffnet.", logs)

    def test_stop_workers_hurries_a_running_finder_run(self):
        """Fenster schliessen / Sprachwechsel (stop_workers): erst hurry_links,
        dann das uebliche Abbrechen + Warten. Ein Ersatz-Worker (kein
        QThread) — stop_workers wartet dann auf nichts."""
        from musicautomate.gui.pages.finder_page import FinderPage
        page = FinderPage()
        self.addCleanup(self._dispose_widget, page)
        calls = []

        class _Worker:
            running = True

            def isRunning(self):
                return self.running

            def hurry_links(self):
                calls.append("hurry")

        page._worker = _Worker()
        page.stop_workers()
        self.assertEqual(calls, ["hurry"])
        page._worker.running = False      # nichts laeuft: kein hurry
        page.stop_workers()
        self.assertEqual(calls, ["hurry"])

    def test_the_worker_passes_hurry_on_also_to_a_finder_built_later(self):
        from musicautomate.gui.widgets.workers import FinderWorker
        built = []

        class _FakeFinder:          # einfacher Ersatz fuer ExtendedFinder (kein Qt)
            def __init__(self, *a, **k):
                self.hurried = False
                built.append(self)

            def hurry_links(self):
                self.hurried = True

            def run(self, **_kw):
                return {"ok": True}

        worker = FinderWorker()
        self.addCleanup(worker.deleteLater)
        worker.hurry_links()                     # vor dem Bau des Finders
        with mock.patch.object(ef_mod, "ExtendedFinder", _FakeFinder):
            self.assertEqual(worker._do_work(), {"ok": True})
        self.assertTrue(built[0].hurried)
        later = _FakeFinder()
        worker._finder = later
        worker.hurry_links()                     # waehrend des Laufs
        self.assertTrue(later.hurried)

    def test_clicking_a_link_in_the_panel_still_opens_it_right_away(self):
        import musicautomate.gui.pages.finder_page as fp
        page = fp.FinderPage()
        self.addCleanup(self._dispose_widget, page)
        clicked = []
        with mock.patch.object(fp.webbrowser, "open", lambda url, *_a, **_k: clicked.append(url)):
            page._on_upgrade_link_clicked("https://shop.example/x")
        self.assertEqual(clicked, ["https://shop.example/x"])


if __name__ == "__main__":
    unittest.main()
