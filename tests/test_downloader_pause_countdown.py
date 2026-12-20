"""Downloader: Live-Countdown der zotify-Pause (25.10.2026).

zotify meldet 'PAUSED: WAITING FOR N SECONDS BETWEEN DOWNLOADS' und schlaeft
dann stumm — der Lesethread haengt an der Pipe. Ein Daemon-Thread zaehlt
die Pause im Log herunter (Statuszeilen mit TRANSIENT_PREFIX, die das
LogPanel in-place ersetzt) und endet mit der naechsten zotify-Zeile bzw.
beim Kill. Dazu Countdown-Zeilen der MusicAutomate-eigenen Warteschleifen
(Rate-Limit-Pause vor dem Re-Download, 429-Backoff, Neustart).
"""

import threading
import unittest
from unittest import mock

from musicautomate.core import downloader as dl_mod
from musicautomate.core.downloader import Downloader, TRANSIENT_PREFIX


def _bare_downloader(logged):
    d = object.__new__(Downloader)
    d._log = lambda msg, track="": logged.append(msg)
    d._music_dir = "."
    d._playlist_url = "https://open.spotify.com/playlist/abc123DEF456"
    d._proc = None
    d._last_download_ts = None
    d._pause_stop = None
    d.ensure_logged_in = lambda cancel_check=None: True
    d.kill = lambda: None
    return d


def _run_zotify(d, lines_iter, total=0, returncode=0, patch_sleep=False, on_downloaded=None, popen_calls=None):
    """popen_calls: Liste, in die jeder zotify-Aufruf (argv) geschrieben wird."""
    class FakeProc:
        stdout = lines_iter
        pid = 4711

        def __init__(self):
            self.returncode = returncode

        @staticmethod
        def wait(timeout=None):
            return 0

        @staticmethod
        def poll():
            return 0

    def _started(args):
        if popen_calls is not None:
            popen_calls.append(list(args[0]))
        return FakeProc()

    patches = [
        mock.patch("musicautomate.core.zotify_config.write_zotify_config"),
        mock.patch("musicautomate.core.zotify_config.sanitize_song_archives"),
        mock.patch("musicautomate.core.zotify_config.patch_zotify_type_dispatch"),
        mock.patch("musicautomate.core.zotify_config.patch_zotify_bulk_wait_jitter"),
        mock.patch.object(dl_mod, "resolve_executable_path", return_value=None),
        mock.patch.object(dl_mod.subprocess, "Popen", side_effect=lambda *a, **k: _started(a)),
    ]
    if patch_sleep:
        patches.append(mock.patch.object(dl_mod.time, "sleep"))
    for p in patches:
        p.start()
    try:
        d._run_zotify(total=total, playlist_tracks=[], downloaded_names=set(),
                      on_downloaded=on_downloaded)
    finally:
        for p in reversed(patches):
            p.stop()


def _ticks(logged):
    return [m for m in logged if m.startswith(TRANSIENT_PREFIX)]


class PauseCountdownTests(unittest.TestCase):
    def test_countdown_ticks_while_zotify_sleeps_and_stops_on_next_line(self):
        logged = []
        d = _bare_downloader(logged)
        gate = threading.Event()

        def lines():
            yield '###   PAUSED: WAITING FOR 1.5 SECONDS BETWEEN DOWNLOADS   ###\n'
            gate.wait(0.35)  # zotify "schlaeft": die Pipe liefert nichts
            yield 'Song Two:   0%|          | 0/100\n'
            gate.wait(0.35)

        _run_zotify(d, lines())
        ticks = _ticks(logged)
        self.assertTrue(ticks, "Countdown-Statuszeilen erwartet")
        self.assertIn("2s", ticks[0])  # ceil(1.5) = 2
        # Die PAUSED-Zeile selbst bleibt eine normale Logzeile.
        self.assertTrue(any("PAUSED" in m and not m.startswith(TRANSIENT_PREFIX) for m in logged))
        # Nach der naechsten zotify-Zeile kommt kein Tick mehr.
        idx_next = next(i for i, m in enumerate(logged) if "Song Two" in m)
        self.assertEqual(_ticks(logged[idx_next + 1:]), [])
        self.assertIsNone(d._pause_stop)

    def test_countdown_finishes_with_final_line_when_pause_elapses(self):
        logged = []
        d = _bare_downloader(logged)
        gate = threading.Event()

        def lines():
            yield '###   PAUSED: WAITING FOR 0.3 SECONDS BETWEEN DOWNLOADS   ###\n'
            gate.wait(0.9)

        _run_zotify(d, lines())
        ticks = _ticks(logged)
        self.assertTrue(any("abgewartet" in m for m in ticks), ticks)

    def test_kill_stops_countdown(self):
        logged = []
        d = _bare_downloader(logged)
        d._start_pause_countdown(10)
        self.assertIsNotNone(d._pause_stop)
        Downloader.kill(d)  # echtes kill(): stoppt den Countdown, _proc ist None
        self.assertIsNone(d._pause_stop)

    def test_restart_replaces_running_countdown(self):
        logged = []
        d = _bare_downloader(logged)
        d._start_pause_countdown(10)
        first = d._pause_stop
        d._start_pause_countdown(5)
        self.assertTrue(first.is_set())
        self.assertIsNot(d._pause_stop, first)
        d._stop_pause_countdown()


def _first_left(ticks):
    """Restsekunden der ersten Countdown-Zeile ('... noch 58s von 64s')."""
    import re
    return int(re.search(r"(\d+)s\D+\d+s", ticks[0]).group(1))


def _await_ticks(logged, more_than=0, timeout=3.0):
    """Wartet, bis der Countdown-Thread mehr als more_than Statuszeilen
    geloggt hat — statt einer festen Schlafzeit, die auf einem ausgelasteten
    Rechner zu kurz sein kann."""
    import time
    deadline = time.monotonic() + timeout
    while len(_ticks(logged)) <= more_than and time.monotonic() < deadline:
        time.sleep(0.01)


def _spy_on_countdown_start(d):
    """Zeichnet die started_at-Argumente von _start_pause_countdown auf
    (der Countdown laeuft normal weiter)."""
    calls = []
    orig = Downloader._start_pause_countdown

    def spy(seconds, started_at=None):
        calls.append(started_at)
        return orig(d, seconds, started_at=started_at)

    d._start_pause_countdown = spy
    return calls


class PauseCountdownAnchorTests(unittest.TestCase):
    """Bug 10.11.2026: 'noch 7s von 64s' stand im Log, als zotify schon den
    naechsten Track lud. zotify druckt DOWNLOADED und PAUSED direkt
    hintereinander und schlaeft ab da; unser Lesethread verarbeitet den
    fertigen Track aber erst komplett (Sofortpfad: umbenennen, matchen,
    Playlist-Remove — im Log 6 s), bevor er die PAUSED-Zeile ueberhaupt
    liest. Der Countdown zaehlte ab dem LESEN und lief deshalb um genau diese
    Verarbeitungszeit nach."""

    def test_countdown_counts_from_the_given_start_not_from_now(self):
        import time
        logged = []
        d = _bare_downloader(logged)
        # Pause laeuft schon seit 6 s (zotify schlaeft seit der DOWNLOADED-Zeile).
        d._start_pause_countdown(63.4, started_at=time.monotonic() - 6.0)
        try:
            _await_ticks(logged)
        finally:
            d._stop_pause_countdown()
        ticks = _ticks(logged)
        self.assertTrue(ticks, "Countdown-Statuszeile erwartet")
        # ceil(63.4 - 6.0) = 58 (57 bei traegem Thread-Start) — nicht 64.
        self.assertIn(_first_left(ticks), (57, 58))
        self.assertIn("von 64s", ticks[0])  # Gesamtdauer bleibt die von zotify gemeldete

    def test_pause_already_over_when_read_reports_elapsed_at_once(self):
        import time
        logged = []
        d = _bare_downloader(logged)
        # Verarbeitung dauerte laenger als die Pause: zotify laedt laengst weiter.
        d._start_pause_countdown(1.0, started_at=time.monotonic() - 5.0)
        try:
            _await_ticks(logged)
        finally:
            d._stop_pause_countdown()
        ticks = _ticks(logged)
        self.assertTrue(ticks)
        self.assertIn("abgewartet", ticks[0])
        self.assertFalse(any("noch" in m for m in ticks), ticks)

    def test_start_in_the_future_is_clamped_to_now(self):
        import time
        logged = []
        d = _bare_downloader(logged)
        d._start_pause_countdown(2.5, started_at=time.monotonic() + 30)
        try:
            _await_ticks(logged)
        finally:
            d._stop_pause_countdown()
        # Nie mehr als die Pause selbst (ohne Klemme stuenden hier 33 s).
        self.assertLessEqual(_first_left(_ticks(logged)), 3)

    def test_run_anchors_the_countdown_at_the_downloaded_line(self):
        """Ablauf wie im Log: DOWNLOADED -> (Sofort-Verarbeitung blockiert den
        Lesethread) -> DOWNLOAD TOOK -> PAUSED. Die erste Countdown-Zeile muss
        die Verarbeitungszeit schon abgezogen haben."""
        import time
        logged = []
        d = _bare_downloader(logged)
        starts = _spy_on_countdown_start(d)
        gate = threading.Event()
        read_at = {}

        def on_downloaded(_name):
            read_at["downloaded"] = time.monotonic()
            gate.wait(0.7)  # umbenennen/matchen/Playlist-Remove

        def lines():
            yield '###   DOWNLOADED: "Song One.mp3"   ###\n'
            yield '###   DOWNLOAD TOOK 4s (PLUS 5s CONVERTING)   ###\n'
            yield '###   PAUSED: WAITING FOR 2.5 SECONDS BETWEEN DOWNLOADS   ###\n'
            _await_ticks(logged)  # zotify "schlaeft"
            yield 'Song Two:   0%|          | 0/100\n'

        _run_zotify(d, lines(), on_downloaded=on_downloaded)
        ticks = _ticks(logged)
        self.assertTrue(ticks, "Countdown-Statuszeilen erwartet")
        # Anker = Lesezeitpunkt der DOWNLOADED-Zeile (VOR der Sofort-Verarbeitung).
        self.assertEqual(len(starts), 1)
        self.assertIsNotNone(starts[0])
        self.assertLessEqual(starts[0], read_at["downloaded"])
        # ceil(2.5) = 3 waere der Zaehlstart ab dem Lesen der PAUSED-Zeile.
        self.assertLessEqual(_first_left(ticks), 2, ticks)
        self.assertIn("von 3s", ticks[0])

    def test_pause_without_preceding_download_counts_from_now(self):
        """Kein DOWNLOADED davor (unbekannte zotify-Variante): ab jetzt zaehlen."""
        logged = []
        d = _bare_downloader(logged)
        starts = _spy_on_countdown_start(d)

        def lines():
            yield '###   PAUSED: WAITING FOR 2.5 SECONDS BETWEEN DOWNLOADS   ###\n'
            _await_ticks(logged)
            yield 'Song Two:   0%|          | 0/100\n'

        _run_zotify(d, lines())
        self.assertEqual(starts, [None])
        self.assertTrue(_ticks(logged), "Countdown-Statuszeilen erwartet")

    def test_anchor_is_used_once_only(self):
        """Der Anker gehoert zu GENAU der Pause nach diesem Download — eine
        spaetere PAUSED-Zeile ohne neuen Download zaehlt wieder ab jetzt."""
        logged = []
        d = _bare_downloader(logged)
        starts = _spy_on_countdown_start(d)

        def lines():
            yield '###   DOWNLOADED: "Song One.mp3"   ###\n'
            yield '###   PAUSED: WAITING FOR 2.5 SECONDS BETWEEN DOWNLOADS   ###\n'
            _await_ticks(logged)
            yield 'Song Two:   0%|          | 0/100\n'
            seen = len(_ticks(logged))
            yield '###   PAUSED: WAITING FOR 2.5 SECONDS BETWEEN DOWNLOADS   ###\n'
            _await_ticks(logged, more_than=seen)
            yield 'Song Three:   0%|          | 0/100\n'

        _run_zotify(d, lines(), on_downloaded=lambda _name: None)
        self.assertEqual(len(starts), 2)
        self.assertIsNotNone(starts[0])
        self.assertIsNone(starts[1], "zweite Pause darf den alten Anker nicht erben")

    def test_new_download_replaces_an_unused_anchor(self):
        """Folgt auf ein DOWNLOADED keine PAUSED-Zeile (Pause <= 5 s druckt
        zotify nicht), gilt fuer die naechste Pause der Anker des NAECHSTEN
        Downloads."""
        import time
        logged = []
        d = _bare_downloader(logged)
        starts = _spy_on_countdown_start(d)
        read_at = []

        def on_downloaded(_name):
            read_at.append(time.monotonic())

        def lines():
            yield '###   DOWNLOADED: "Song One.mp3"   ###\n'
            time.sleep(0.05)
            yield '###   DOWNLOADED: "Song Two.mp3"   ###\n'
            yield '###   PAUSED: WAITING FOR 2.5 SECONDS BETWEEN DOWNLOADS   ###\n'
            _await_ticks(logged)
            yield 'Song Three:   0%|          | 0/100\n'

        _run_zotify(d, lines(), on_downloaded=on_downloaded)
        self.assertEqual(len(starts), 1)
        self.assertGreater(starts[0], read_at[0])       # nicht der Anker von Song One
        self.assertLessEqual(starts[0], read_at[1])


class OwnWaitCountdownTests(unittest.TestCase):
    def test_rate_limit_gap_wait_logs_one_line_per_second(self):
        logged = []
        d = _bare_downloader(logged)
        d._rate_limit_gap_seconds = lambda: 1.2
        self.assertTrue(d._wait_rate_limit_gap(cancel_check=None))
        ticks = _ticks(logged)
        self.assertEqual(len(ticks), 2, ticks)  # 2s, 1s
        self.assertIn("2s", ticks[0])
        self.assertIn("1s", ticks[1])

    def test_429_backoff_counts_down_30_seconds(self):
        logged = []
        d = _bare_downloader(logged)
        _run_zotify(d, iter(['Error 429 rate limit exceeded\n']), returncode=1, patch_sleep=True)
        ticks = [m for m in _ticks(logged) if "429" in m]
        self.assertEqual(len(ticks), 30)
        self.assertIn("30s", ticks[0])
        self.assertIn(" 1s", ticks[-1])

    def test_restart_counts_down_10_seconds(self):
        logged = []
        d = _bare_downloader(logged)
        # Download-Progress gesehen, dann Crash -> Neustart-Schleife (10s).
        _run_zotify(d, iter(['Song:  50%|█████     | 50/100\n']), returncode=1, patch_sleep=True)
        ticks = [m for m in _ticks(logged) if "Neustart" in m]
        self.assertEqual(len(ticks), 10)
        self.assertIn("10s", ticks[0])


if __name__ == "__main__":
    unittest.main()
