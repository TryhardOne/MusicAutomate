"""Audit 04.12.2026, Bereich finder (core/extended_finder.py): FI-01,
FI-02 (bestaetigter Teil) und FI-03.

Alle sieben Quellen sind Attrappen ohne Netz; Skip-/Fund-Liste laufen ueber
den echten core.skip_list-Code gegen Dateien in einem Temp-Ordner,
found_upgrades.txt ebenso. Die Spotify-API ist eine Attrappe mit einer
Playlist-Liste wie echt (Positionen, Dubletten). Die Tracks stammen aus dem
Korpus des Audits (Titel einer Pruefliste, Titel/Artists/Laengen wie im Beleg).
"""

import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from musicautomate.core import extended_finder as ef_mod
from musicautomate.core import skip_list
from musicautomate.core.extended_finder import ExtendedFinder

SOURCES = skip_list.SOURCE_KEYS
CLASS_NAMES = {"spotify": "SpotifySearch", "soundcloud": "SoundCloudSearch",
               "hypeddit": "HypedditSearch", "beatport": "BeatportSearch",
               "bandcamp": "BandcampSearch", "hardtunes": "HardtunesSearch",
               "blackreaper": "BlackreaperSearch"}

# Korpus des Audits: ID, Titel, Artists, Laenge in s.
KORPUS = [
    ("7q11tMC8z6iGjgjPt2ulmP", "Recalibrate - Original Mix", ["sin:port", "Gizmo & Mac"], 335),
    ("1LPOTfr9V1VZozWtnKefaa", "Terraequiem", ["Vendex"], 127),
    ("5ECbvtOhtlZr0rMS2k5SNX", "Under My Skin", ["The Rocketman", "Hannah Laing", "FELYN"], 177),
    ("5tsl3p1m6jNKjIR14ePofv", "You Are the One", ["Timmo"], 187),
    ("5qYi48x8OKP3dwUjWeOmbE", "The Dragon Within", ["Sunhiausa"], 265),
    ("7dM16TjujJwlQVQr47gipU", "CALL ME BABY (SAY MY NAME)", ["ZHU", "HNTR"], 177),
]
TERRA = KORPUS[1]


def as_track(row, tid=None):
    rid, name, artists, length = row
    return {"id": rid if tid is None else tid, "name": name,
            "artists": [{"name": a, "id": f"art-{i}"} for i, a in enumerate(artists)],
            "duration_ms": length * 1000, "album": {"images": []}}


class FakeSp:
    def __init__(self, ids):
        self.items = list(ids)
        self.calls = []
        self.lock = threading.Lock()

    def playlist_items(self, pid, offset=0, limit=100, fields=None):
        with self.lock:
            chunk = self.items[offset:offset + limit]
            nxt = "x" if offset + limit < len(self.items) else None
        return {"items": [{"track": {"id": i}} for i in chunk], "next": nxt}

    def playlist_add_items(self, pid, uris, position=None):
        self.calls.append(("add", list(uris), position))
        ids = [u.split(":")[-1] for u in uris]
        with self.lock:
            if position is None:
                self.items.extend(ids)
            else:
                self.items[position:position] = ids

    def playlist_remove_all_occurrences_of_items(self, pid, ids):
        self.calls.append(("remove", list(ids)))
        with self.lock:
            self.items = [i for i in self.items if i not in ids]


class _Env(unittest.TestCase):
    """Quellen-Attrappen: self.behaviour[quelle] = "found" | "none" | "err"
    oder callable(name) -> eins davon. Jeder Aufruf landet in self.calls."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.skip_file = self.dir / "no_replacement_track_ids.txt"
        self.found_file = self.dir / "found_track_ids.txt"
        self.upg_file = self.dir / "found_upgrades.txt"
        self.opened = []
        self.behaviour = {}
        self.calls = []
        self.calls_lock = threading.Lock()
        patches = [
            mock.patch.object(skip_list, "NO_REPLACEMENT_FILE", self.skip_file),
            mock.patch.object(skip_list, "FOUND_IDS_FILE", self.found_file),
            mock.patch.object(skip_list, "_today", lambda: "2026-12-04"),
            mock.patch.object(ef_mod, "FOUND_UPGRADES_FILE", self.upg_file),
            mock.patch.object(ef_mod, "ArtistActivityTracker", lambda: mock.Mock()),
            mock.patch.object(ef_mod.webbrowser, "open", lambda u: self.opened.append(u) or True),
            mock.patch.object(ef_mod, "_link_pause", lambda s: None),
            mock.patch.object(ef_mod, "reset_selenium_slots", lambda log=None: None),
            mock.patch.object(ef_mod, "kill_all_active_drivers", lambda: 0),
            mock.patch.object(ef_mod, "cancel_pending_waits", lambda: None),
        ]
        for src, cls in CLASS_NAMES.items():
            patches.append(mock.patch.object(ef_mod, cls, self._make(src)))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def _make(self, src):
        env = self

        class Fake:
            def __init__(self, *a, **k):
                self.errored = False
                self.blocked = False
                self.not_longer_len = None
                self.gate_url = None
                self.best_item = None

            def _do(self, name):
                with env.calls_lock:
                    env.calls.append((src, name))
                b = env.behaviour.get(src, "none")
                o = b(name) if callable(b) else b
                if o == "err":
                    self.errored = True
                return o == "found"

            def find_upgrade(self, artist, name, spotify_len, **k):
                if not self._do(name):
                    return None
                if src == "spotify":
                    new_id = f"NEW-{name}"
                    self.best_item = {"id": new_id, "name": name + " - Extended Mix",
                                      "artists": [], "duration_ms": (spotify_len + 60) * 1000}
                    return (f"https://open.spotify.com/track/{new_id}", spotify_len + 60, new_id)
                if src == "blackreaper":
                    return f"https://blackreaper.example/{name}"
                return (f"https://{src}.example/{name}", spotify_len + 60)

            def find_download(self, artist, name, **k):
                return f"https://soundcloud.example/{name}" if self._do(name) else None

            def find_track_url(self, artist, name, **k):
                return f"https://hypeddit.example/{name}" if self._do(name) else None

            def resolve_gate_url(self, *a, **k):
                return None

        Fake.__name__ = f"Fake_{src}"
        return Fake

    def finder(self, workers=2, remove_on_found=True):
        f = ExtendedFinder.__new__(ExtendedFinder)
        self.logs = []
        self.states = []
        self.progress = []
        f._log = lambda msg, track="": self.logs.append(msg)
        f._upgrade_cb = lambda _line: None
        f._stop_event = threading.Event()
        f._file_lock, f._no_replacement_lock = threading.Lock(), threading.Lock()
        f._found_lock, f._playlist_lock = threading.Lock(), threading.Lock()
        f._found_ids, f._no_replacement_ids, f._library_dup_ids = set(), set(), {}
        f._no_replacement_sources, f._skip_outdated = {}, set()
        f._track_removed_cb = f._track_inserted_cb = f._track_state_cb = None
        f._state_lock = threading.Lock()
        f._state_active, f._state_terminal = set(), set()
        f._remove_on_found = remove_on_found
        f._save_no_match = True
        f._beatport_auth = None
        f._max_workers = workers
        f._playlist_url = "https://open.spotify.com/playlist/PL"
        f._library_dedup_enabled = False
        f._library_dedup_remove = True
        for src in SOURCES:
            setattr(f, f"_{src}_active", True)
        return f

    def run_finder(self, f, tracks):
        sp = FakeSp([tr["id"] for tr in tracks])
        f._create_spotify = lambda: sp
        f._fetch_playlist_tracks = lambda _sp, _pid: [dict(tr) for tr in tracks]
        stats = f.run(progress_cb=lambda c, n: self.progress.append((c, n)),
                      track_state_cb=lambda tid, st, lb: self.states.append((tid, st, lb)))
        return stats, sp

    def lines(self, path):
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

    def calls_for(self, name):
        return [src for src, nm in self.calls if nm == name]


def slow(outcome, seconds=0.3):
    def b(_name):
        time.sleep(seconds)
        return outcome
    return b


# ---------------------------------------------------------------------------
# FI-01: Stop waehrend eines Shop-Schritts
# ---------------------------------------------------------------------------

class TestStopZaehltOffeneTracks(_Env):
    def test_sofort_zurueckkehrender_shop_zaehlt_alle_offenen_tracks(self):
        """FI-01 (Audit 04.12.2026). Anlass: Stop, waehrend Spotify
        fuer die ersten sechs Korpus-Tracks sucht (sin:port, Gizmo & Mac —
        Recalibrate …); der Shop kehrt beim Stop sofort zurueck wie nach
        kill_all_active_drivers. Ursache: der Worker wirft ueber
        _check_cancel einen KeyboardInterrupt, f.result() reicht ihn an die
        Abfrage-Schleife weiter, dort fing nur 'except Exception' — die
        Schlusszeile sagte '0 Fehler', die Zeile 'Abgebrochen — n Tracks nicht
        abgeschlossen' fehlte. Absicht: jeder nicht abgeschlossene Track zaehlt
        unabhaengig vom Timing als Fehler, die Abbruch-Zeile steht da."""
        tracks = [as_track(r) for r in KORPUS]
        f = self.finder(workers=3)

        def hang(_name, _f=f):
            _f._stop_event.wait(10)
            return "none"

        self.behaviour["spotify"] = hang
        threading.Timer(0.3, f.stop).start()
        stats, sp = self.run_finder(f, tracks)
        self.assertTrue(stats["aborted"])
        self.assertEqual(stats["errors"], 6, self.logs)
        self.assertIn("Abgebrochen — 6 Tracks nicht abgeschlossen", self.logs)
        self.assertTrue(any("ABGEBROCHEN" in m and "6 Fehler (von 6 Tracks)" in m for m in self.logs), self.logs)
        self.assertFalse(any("THREAD EXCEPTION" in m for m in self.logs), self.logs)
        # Skip-Liste und Playlist bleiben unberuehrt (wie vorher).
        self.assertEqual(self.lines(self.skip_file), [])
        self.assertEqual(sp.items, [tr["id"] for tr in tracks])

    def test_langsamer_shop_zaehlt_wie_bisher(self):
        """FI-01, Gegenprobe (Lauf b1 der Pruefung): braucht der Shop nach dem
        Stop noch eine Weile, stimmte die Zaehlung schon vorher — sie bleibt
        gleich (alle sechs offen, eine Abbruch-Zeile)."""
        tracks = [as_track(r) for r in KORPUS]
        f = self.finder(workers=3)

        def hang(_name, _f=f):
            _f._stop_event.wait(10)
            time.sleep(1.5)
            return "none"

        self.behaviour["spotify"] = hang
        threading.Timer(0.3, f.stop).start()
        stats, _sp = self.run_finder(f, tracks)
        self.assertEqual(stats["errors"], 6, self.logs)
        self.assertEqual(self.logs.count("Abgebrochen — 6 Tracks nicht abgeschlossen"), 1, self.logs)

    def test_fertiger_track_im_selben_wait_wird_gezaehlt_und_gemeldet(self):
        """FI-01, uebersehen [finder]. Anlass: im selben wait() wie der
        unterbrochene Track wird ein anderer Track fertig (Fund nach dem
        Stop, kein weiterer Pruefpunkt). Ursache: der KeyboardInterrupt des
        ersten Futures brach die Schleife ab — der Fund des zweiten fehlte
        in der Statistik, progress_cb kam fuer ihn nicht mehr. Absicht: alle
        fertigen Futures desselben wait() werden gezaehlt und gemeldet."""
        tracks = [as_track(KORPUS[0]), as_track(KORPUS[1])]
        f = self.finder(workers=2)

        def spotify(name, _f=f):
            _f._stop_event.wait(10)
            return "found" if name == TERRA[1] else "none"

        self.behaviour["spotify"] = spotify
        real_wait = ef_mod.wait

        def wait_both(fs, timeout=None, return_when=None):
            # Erst warten, bis beide fertig sind, dann den unterbrochenen
            # Future ZUERST liefern — so trat der Fehler auf.
            res = real_wait(fs, timeout=5)
            done = sorted(res.done, key=lambda fu: 0 if isinstance(fu.exception(), KeyboardInterrupt) else 1)
            return done, res.not_done

        threading.Timer(0.2, f.stop).start()
        with mock.patch.object(ef_mod, "wait", wait_both):
            stats, sp = self.run_finder(f, tracks)
        self.assertEqual(stats["found"], 1, self.logs)
        self.assertEqual(stats["errors"], 1, self.logs)
        self.assertIn((1, 2), self.progress)
        self.assertIn("Abgebrochen — 1 Tracks nicht abgeschlossen", self.logs)
        self.assertEqual(sp.items, [KORPUS[0][0], f"NEW-{TERRA[1]}"])


# ---------------------------------------------------------------------------
# FI-02 (bestaetigter Teil): kein "s" hinter String-Markern
# ---------------------------------------------------------------------------

class TestFundzeileFormat(_Env):
    def _line(self, new_len, source=None):
        f = self.finder()
        got = []
        f._upgrade_cb = got.append
        f._save_result("https://soundcloud.com/hiddenhell_records/mortarium-x-andy-the-core-take",
                       "MORTARIUM", "TAKE CONTROL", 210, new_len, source=source)
        self.assertEqual(self.lines(self.upg_file)[-1], got[-1])
        return got[-1]

    def test_string_marker_ohne_angehaengtes_s(self):
        """FI-02, bestaetigter Teil (Audit 04.12.2026). Anlass:
        SoundCloud-Fund K04 MORTARIUM, Andy the Core — TAKE CONTROL (210 s)
        stand als '210s -> (soundcloud DL)s' im Panel. Ursache: die
        Format-Zeile in _save_result haengt immer 's' an new_len, auch an die
        Text-Marker von SoundCloud/Hypeddit/Blackreaper. Absicht: nur Zahlen
        bekommen 's'. Gruen bei unbekannter Laenge bleibt (dokumentierte
        Entscheidung)."""
        for marker in ("(soundcloud DL)", "(hypeddit)", "(blackreaper)"):
            line = self._line(marker)
            self.assertTrue(line.endswith(f"|  210s -> {marker}"), line)
            self.assertTrue(line.startswith("\U0001f7e2 "), line)

    def test_zahlen_und_farben_unveraendert(self):
        """FI-02, Gegenprobe: Laengen als Zahl behalten 's', die Farben
        bleiben (gruen laenger, gelb gleich/kuerzer, orange Spotify)."""
        self.assertEqual(self._line(270),
                         "\U0001f7e2 https://soundcloud.com/hiddenhell_records/mortarium-x-andy-the-core-take"
                         "  |  MORTARIUM - TAKE CONTROL  |  210s -> 270s")
        self.assertTrue(self._line(210).startswith("\U0001f7e1 "))
        self.assertTrue(self._line(210).endswith("210s -> 210s"))
        line = self._line(300, source="spotify")
        self.assertTrue(line.startswith("\U0001f7e0 ") and line.endswith("210s -> 300s"), line)


# ---------------------------------------------------------------------------
# FI-03: derselbe Track zweimal in der Playlist
# ---------------------------------------------------------------------------

class TestDubletteParallel(_Env):
    def _tracks(self, near=True):
        dup = as_track(TERRA)
        others = [as_track(r) for r in KORPUS if r is not TERRA][:3]
        return [dup, dict(dup)] + others if near else [dup] + others + [dict(dup)]

    def test_nahe_dublette_ohne_fund_sucht_einmal(self):
        """FI-03 (Audit 04.12.2026). Anlass: Vendex — Terraequiem
        (127 s) zweimal direkt hintereinander in der Playlist, zwei Worker:
        beide Kopien prueften Skip- und Fund-Liste, bevor die andere fertig
        war, und liefen durch alle sieben Quellen (14 statt 7 Aufrufe).
        Ursache: je Playlist-Eintrag ein Future ohne Abgleich der IDs; die
        Listen-Pruefung kennt nur den Stand beim Start der Track-Suche.
        Absicht: eine Suche je Track-ID und Lauf; die zweite Kopie gilt als
        uebersprungen."""
        self.behaviour = {s: slow("none") for s in SOURCES}
        f = self.finder(workers=2)
        stats, sp = self.run_finder(f, self._tracks())
        self.assertEqual(len(self.calls_for(TERRA[1])), 7, self.calls)
        self.assertEqual((stats["total"], stats["not_found"], stats["skipped"]), (5, 4, 1), stats)
        self.assertEqual(self.progress[-1], (5, 5))
        self.assertEqual(len([ln for ln in self.lines(self.skip_file) if ln.startswith(TERRA[0])]), 1)
        self.assertEqual(sp.items.count(TERRA[0]), 2)  # Nicht-Fund: Playlist unveraendert
        # Kachel: das Ergebnis der ersten Kopie bleibt stehen.
        terra_states = [st for tid, st, _lb in self.states if tid == TERRA[0]]
        self.assertEqual(terra_states[-1], "bad", self.states)

    def test_nahe_dublette_mit_shop_fund_meldet_einen_fund(self):
        """FI-03: SoundCloud findet. Vorher 2 Upgrades, 2 Zeilen in
        found_upgrades.txt, zweimal Entfernen. Jetzt: 1 Upgrade, 1 Zeile,
        einmal Entfernen (remove_all_occurrences nimmt beide Kopien), ein
        Link."""
        self.behaviour = {s: slow("none") for s in SOURCES}
        self.behaviour["soundcloud"] = lambda name: (time.sleep(0.3), "found" if name == TERRA[1] else "none")[1]
        f = self.finder(workers=2)
        stats, sp = self.run_finder(f, self._tracks())
        self.assertEqual(self.calls_for(TERRA[1]), ["spotify", "soundcloud"])
        self.assertEqual((stats["found"], stats["skipped"]), (1, 1), stats)
        self.assertEqual(len(self.lines(self.upg_file)), 1)
        self.assertEqual([c for c in sp.calls if c[0] == "remove"], [("remove", [TERRA[0]])])
        self.assertNotIn(TERRA[0], sp.items)
        self.assertEqual(self.opened, [f"https://soundcloud.example/{TERRA[1]}"])
        self.assertEqual(self.lines(self.found_file), [TERRA[0]])
        terra_states = [st for tid, st, _lb in self.states if tid == TERRA[0]]
        self.assertEqual(terra_states[-1], "done", self.states)

    def test_nahe_dublette_mit_spotify_fund_tauscht_einmal(self):
        """FI-03, Playlist im Normalfall unveraendert: Spotify-Fund tauscht
        an der Position der ersten Kopie und entfernt alle Kopien — wie
        vorher, nur ohne zweiten Fund."""
        self.behaviour = {s: slow("none") for s in SOURCES}
        self.behaviour["spotify"] = lambda name: (time.sleep(0.3), "found" if name == TERRA[1] else "none")[1]
        f = self.finder(workers=2)
        tracks = self._tracks()
        stats, sp = self.run_finder(f, tracks)
        self.assertEqual(sp.items[0], f"NEW-{TERRA[1]}")
        self.assertNotIn(TERRA[0], sp.items)
        self.assertEqual(sp.items[1:], [tr["id"] for tr in tracks[2:]])
        self.assertEqual(len([c for c in sp.calls if c[0] == "add"]), 1)
        self.assertEqual((stats["found"], stats["skipped"]), (1, 1), stats)
        self.assertEqual(len(self.lines(self.upg_file)), 1)

    def test_fehler_der_ersten_kopie_wird_nicht_sofort_wiederholt(self):
        """FI-03: schlaegt die Suche der ersten Kopie fehl (Shop errored),
        sucht die zweite im selben Lauf nicht erneut (Hardtunes-Drosselung);
        nichts auf die Skip-Liste, der naechste Lauf versucht es wieder."""
        self.behaviour = {s: slow("none") for s in SOURCES}
        self.behaviour["hardtunes"] = slow("err")
        f = self.finder(workers=2)
        stats, sp = self.run_finder(f, self._tracks())
        self.assertEqual(len(self.calls_for(TERRA[1])), 7, self.calls)
        self.assertEqual((stats["errors"], stats["not_found"], stats["skipped"]), (4, 0, 1), stats)
        self.assertEqual(self.lines(self.skip_file), [])

    def test_weite_dublette_bleibt_uebersprungen(self):
        """FI-03, Gegenprobe: liegen die Kopien weit auseinander, wurde die
        zweite schon vorher uebersprungen — bleibt so (7 Aufrufe, 1 Fund)."""
        self.behaviour = {s: slow("none", 0.05) for s in SOURCES}
        self.behaviour["bandcamp"] = slow("found", 0.05)
        f = self.finder(workers=1)
        stats, _sp = self.run_finder(f, self._tracks(near=False))
        self.assertEqual(self.calls_for(TERRA[1]), ["spotify", "soundcloud", "hypeddit", "beatport", "bandcamp"])
        self.assertEqual(stats["found"], 4, stats)
        self.assertEqual(stats["skipped"], 1, stats)
        self.assertEqual(len([ln for ln in self.lines(self.upg_file) if TERRA[1] in ln]), 1)

    def test_tracks_ohne_id_fallen_nicht_zusammen(self):
        """FI-03, Gegenprobe (Risiko): Local Files ohne
        Spotify-ID (id=None) sind keine Dubletten voneinander — jeder wird
        gesucht."""
        self.behaviour = {s: slow("none", 0.05) for s in SOURCES}
        f = self.finder(workers=2)
        tracks = [as_track(KORPUS[3], tid=None), as_track(KORPUS[4], tid=None)]
        stats, _sp = self.run_finder(f, tracks)
        self.assertEqual(len(self.calls_for(KORPUS[3][1])), 7)
        self.assertEqual(len(self.calls_for(KORPUS[4][1])), 7)
        self.assertEqual(stats["not_found"], 2, stats)

    def test_stop_waehrend_die_zweite_kopie_wartet(self):
        """FI-03, Gegenprobe Stop: die zweite Kopie wartet auf die erste —
        ein Stop beendet den Lauf trotzdem sofort, beide zaehlen als nicht
        abgeschlossen, nichts landet auf einer Liste."""
        f = self.finder(workers=2)

        def hang(_name, _f=f):
            _f._stop_event.wait(10)
            return "none"

        self.behaviour["spotify"] = hang
        threading.Timer(0.3, f.stop).start()
        t0 = time.monotonic()
        stats, sp = self.run_finder(f, [as_track(TERRA), as_track(TERRA)])
        self.assertLess(time.monotonic() - t0, 4)
        self.assertTrue(stats["aborted"])
        self.assertEqual(stats["errors"], 2, self.logs)
        self.assertEqual(self.lines(self.skip_file), [])
        self.assertEqual(sp.items, [TERRA[0], TERRA[0]])


if __name__ == "__main__":
    unittest.main()
