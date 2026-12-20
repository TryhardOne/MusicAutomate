"""Audit 30.11.2026, Bereich finder (core/extended_finder.py): Ablauf von
_process_track rund um Skip-Liste, Fund-Liste und Playlist-Mutationen.

Alle Quellen sind Fakes ohne Netz; Skip-/Fund-Liste werden ueber
gepatchte append_*-Funktionen beobachtet, found_upgrades.txt liegt im
Temp-Verzeichnis.
"""

import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from musicautomate.core import extended_finder as ef_mod
from musicautomate.core import skip_list
from musicautomate.core.extended_finder import ExtendedFinder

SOURCES = ("spotify", "soundcloud", "hypeddit", "beatport", "bandcamp", "hardtunes", "blackreaper")
TRACK = {"id": "TID1", "name": "Song", "artists": [{"name": "Artist", "id": "a1"}], "duration_ms": 200000}
SC_URL = "https://soundcloud.com/x/y"


class _Nothing:
    """Quelle ohne Treffer und ohne Fehler; zaehlt ihre Instanzen."""
    created: list = []

    def __init__(self, *_a, **_k):
        _Nothing.created.append(type(self).__name__)
        self.errored = False
        self.not_longer_len = None
        self.gate_url = None
        self.best_item = None

    def find_upgrade(self, *_a, **_k):
        return None

    def find_download(self, *_a, **_k):
        return None

    def find_track_url(self, *_a, **_k):
        return None

    def resolve_gate_url(self, *_a, **_k):
        return None


class _SC(_Nothing):
    pass


class _SCFound(_Nothing):
    def find_download(self, *_a, **_k):
        return SC_URL


class _SCErrored(_Nothing):
    def find_download(self, *_a, **_k):
        self.errored = True
        return None


class _BPNearMiss(_Nothing):
    def find_upgrade(self, *_a, **_k):
        self.not_longer_len = 200
        return None


class _SpotifyHit(_Nothing):
    def find_upgrade(self, *_a, **_k):
        return ("https://open.spotify.com/track/NEW", 300, "NEW")


class _Base(unittest.TestCase):
    def setUp(self):
        _Nothing.created = []
        self.logs: list[str] = []
        self.states: list[tuple] = []
        self.skip_calls: list[str] = []
        self.skip_sources: list[frozenset] = []
        self.found_calls: list[str] = []
        tmp = Path(tempfile.mkdtemp(prefix="ma-audit-finder-"))
        patches = [
            mock.patch.object(skip_list, "append_skip_id", self.skip_calls.append),
            # Seit 01.12.2026 schreibt der Finder Nicht-Funde mit Quellen-Satz.
            mock.patch.object(skip_list, "record_skip_search",
                              lambda tid, sources: (self.skip_calls.append(tid),
                                                    self.skip_sources.append(frozenset(sources)))),
            mock.patch.object(skip_list, "append_found_id", self.found_calls.append),
            mock.patch.object(ef_mod, "FOUND_UPGRADES_FILE", tmp / "found_upgrades.txt"),
            mock.patch.object(ef_mod, "ArtistActivityTracker", lambda: mock.Mock()),
        ]
        for name in ("SpotifySearch", "SoundCloudSearch", "HypedditSearch", "BeatportSearch",
                     "BandcampSearch", "HardtunesSearch", "BlackreaperSearch"):
            stub = _SC if name == "SoundCloudSearch" else type(name, (_Nothing,), {})
            patches.append(mock.patch.object(ef_mod, name, stub))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def finder(self, off=()):
        f = ExtendedFinder.__new__(ExtendedFinder)
        f._log = lambda msg, track="": self.logs.append(msg)
        f._upgrade_cb = lambda _line: None
        f._stop_event = threading.Event()
        f._file_lock, f._no_replacement_lock = threading.Lock(), threading.Lock()
        f._found_lock, f._playlist_lock = threading.Lock(), threading.Lock()
        f._found_ids, f._no_replacement_ids, f._library_dup_ids = set(), set(), {}
        f._track_removed_cb = f._track_inserted_cb = None
        f._track_state_cb = lambda tid, state, label: self.states.append((tid, state, label))
        f._remove_on_found = True
        f._save_no_match = True
        f._beatport_auth = None
        for src in SOURCES:
            setattr(f, f"_{src}_active", src not in off)
        return f

    def run_track(self, f, sp=None):
        return f._process_track(sp or mock.Mock(), "PL", dict(TRACK), 1, 1)


# ---------------------------------------------------------------------------
# Abgeschaltete Quellen und Skip-Liste
# ---------------------------------------------------------------------------

class TestKeineQuelleAn(_Base):
    def test_alle_quellen_aus_schreibt_nichts_in_die_skip_liste(self):
        """Audit 30.11.2026, extended_finder.py:1077 — mit allen sieben Quellen
        aus kam jeder Track ohne eine einzige Suche dauerhaft in die Skip-Liste."""
        result = self.run_track(self.finder(off=SOURCES))
        self.assertNotEqual(result, "not_found")
        self.assertEqual(self.skip_calls, [])
        self.assertEqual(_Nothing.created, [])
        self.assertFalse(any("STEP" in m for m in self.logs))
        self.assertTrue(any("keine Quelle aktiv" in m for m in self.logs), self.logs)
        self.assertNotEqual(self.states[-1][1], "bad")

    def test_beatport_ohne_zugangsdaten_und_rest_aus_sucht_nicht(self):
        """Audit 30.11.2026, extended_finder.py:1077 — Beatport ohne Zugangsdaten
        (zentral abgeschaltet) und alle anderen Quellen aus: keine Suche, auch
        keine Meldung 'Suche unvollstaendig', sondern 'keine Quelle aktiv'."""
        result = self.run_track(self.finder(off=SOURCES))
        self.assertNotEqual(result, "not_found")
        self.assertEqual(self.skip_calls, [])
        self.assertTrue(any("keine Quelle aktiv" in m for m in self.logs), self.logs)

    def test_eine_quelle_an_genuegt_fuer_die_skip_liste(self):
        """Audit 30.11.2026, extended_finder.py:1077 (bewusst so) — eine vom Nutzer
        abgeschaltete Quelle macht die Suche NICHT unvollstaendig; sonst kaeme
        bei dauerhaft abgeschalteter Quelle nie wieder etwas in die Skip-Liste."""
        result = self.run_track(self.finder(off=[s for s in SOURCES if s != "hardtunes"]))
        self.assertEqual(result, "not_found")
        self.assertEqual(self.skip_calls, ["TID1"])


class TestLogtextUnvollstaendig(_Base):
    def test_shop_fehler_nennt_keine_deaktivierte_quelle(self):
        """Audit 30.11.2026, extended_finder.py:1077 — die Logzeile behauptete,
        eine deaktivierte Quelle halte den Track aus der Skip-Liste heraus;
        das tut sie nicht, nur ein Shop-Fehler (oder Beatport ohne Zugangsdaten)."""
        ef_mod.SoundCloudSearch = _SCErrored  # Patch aus setUp raeumt auf
        result = self.run_track(self.finder())
        self.assertEqual(result, "error")
        self.assertEqual(self.skip_calls, [])
        line = next(m for m in self.logs if "unvollständig" in m)
        self.assertIn("Shop-Fehler", line)
        self.assertNotIn("deaktivierte Quelle", line)

    def test_beatport_ohne_zugangsdaten_kommt_ohne_beatport_in_die_skip_liste(self):
        """Audit 30.11.2026, extended_finder.py:1077 — umgestellt 01.12.2026
        (Skip-Liste je Quellen-Satz): Beatport ohne Zugangsdaten macht die
        Suche nicht mehr unvollstaendig; der Track kommt mit dem Satz OHNE
        Beatport in die Skip-Liste und wird nachgesucht, sobald Beatport
        aktiv ist (tests/test_skip_list_sources.py)."""
        result = self.run_track(self.finder(off=("beatport",)))
        self.assertEqual(result, "not_found")
        self.assertEqual(self.skip_calls, ["TID1"])
        self.assertEqual(self.skip_sources, [frozenset(SOURCES) - {"beatport"}])
        self.assertFalse(any("unvollständig" in m for m in self.logs), self.logs)


# ---------------------------------------------------------------------------
# Entfernen nach Shop-Fund scheitert
# ---------------------------------------------------------------------------

class TestEntfernenNachFund(_Base):
    def test_gescheitertes_entfernen_ist_kein_vermerkter_fund(self):
        """Audit 30.11.2026, extended_finder.py:1038 — schlug das Entfernen nach
        einem Shop-Fund fehl, wurde der Track trotzdem als Fund vermerkt und von
        Folgelaeufen uebersprungen; das Entfernen wurde nie nachgeholt."""
        ef_mod.SoundCloudSearch = _SCFound
        sp = mock.Mock()
        sp.playlist_remove_all_occurrences_of_items.side_effect = RuntimeError("HTTP 502")
        f = self.finder()
        result = self.run_track(f, sp)
        self.assertEqual(result, "error")
        self.assertEqual(self.found_calls, [])
        self.assertNotIn("TID1", f._found_ids)
        self.assertEqual(self.skip_calls, [])
        self.assertEqual(self.states[-1][1], "warn")
        # Der Fund selbst geht nicht verloren: Link und Fund-Zeile bleiben.
        self.assertEqual(f._links, [SC_URL])

    def test_erfolgreiches_entfernen_bleibt_fund(self):
        """Audit 30.11.2026, extended_finder.py:1038 — Gegenprobe: gelingt das
        Entfernen, bleibt es beim Fund."""
        ef_mod.SoundCloudSearch = _SCFound
        result = self.run_track(self.finder())
        self.assertEqual(result, "found")
        self.assertEqual(self.found_calls, ["TID1"])

    def test_remove_meldet_erfolg_als_bool(self):
        """Audit 30.11.2026, extended_finder.py:1038 — _remove_track_from_playlist
        gab nichts zurueck; der Aufrufer konnte den Fehlschlag nicht sehen."""
        f = self.finder()
        self.assertIs(f._remove_track_from_playlist(mock.Mock(), "PL", "TID1"), True)
        sp = mock.Mock()
        sp.playlist_remove_all_occurrences_of_items.side_effect = RuntimeError("HTTP 502")
        self.assertIs(f._remove_track_from_playlist(sp, "PL", "TID1"), False)


# ---------------------------------------------------------------------------
# Beinahe-Treffer (bewusst offen, Verhalten festgehalten)
# ---------------------------------------------------------------------------

class TestBeinaheTreffer(_Base):
    def test_beinahe_treffer_geht_wie_jeder_nicht_fund_in_die_skip_liste(self):
        """Audit 30.11.2026, extended_finder.py:1062 — bewusst offen: ein
        Treffer, der nicht laenger ist, ist 'kein Ersatz' und landet wie jeder
        Nicht-Fund in der Skip-Liste (eine Wiedervorlage braeuchte ein neues
        Skip-Listen-Format)."""
        ef_mod.BeatportSearch = _BPNearMiss
        result = self.run_track(self.finder())
        self.assertEqual(result, "not_found")
        self.assertEqual(self.skip_calls, ["TID1"])
        self.assertTrue(any("NICHT länger" in m and "Beatport 200s" in m for m in self.logs))


# ---------------------------------------------------------------------------
# Nachtrag 1: Spotify-Tausch scheitert nach dem Einfuegen
# ---------------------------------------------------------------------------

class TestTauschHalbFertig(_Base):
    def _sp(self, ids):
        sp = mock.Mock()
        sp.playlist_items.return_value = {"items": [{"track": {"id": i}} for i in ids], "next": None}
        return sp

    def test_eingefuegt_aber_nicht_entfernt_sucht_nicht_weiter(self):
        """Audit 30.11.2026, Nachtrag 1 (extended_finder.py:963) — war der
        Spotify-Extended schon eingefuegt und scheiterte nur das Entfernen,
        suchte der Lauf weiter; ein Shop-Fund entfernte dann das Original und
        meldete zusaetzlich einen Shop-Link (doppelter Fund)."""
        ef_mod.SpotifySearch = _SpotifyHit
        ef_mod.SoundCloudSearch = _SCFound
        sp = self._sp(["TID1"])
        sp.playlist_remove_all_occurrences_of_items.side_effect = RuntimeError("HTTP 502")
        f = self.finder()
        result = self.run_track(f, sp)
        sp.playlist_add_items.assert_called_once()
        self.assertEqual(result, "error")
        self.assertNotIn("_SCFound", _Nothing.created)
        self.assertEqual(getattr(f, "_links", []), [])
        self.assertEqual(self.found_calls, [])
        self.assertEqual(self.skip_calls, [])
        self.assertEqual(sp.playlist_remove_all_occurrences_of_items.call_count, 1)

    def test_extended_schon_drin_und_entfernen_scheitert_sucht_nicht_weiter(self):
        """Audit 30.11.2026, Nachtrag 1 — derselbe Fall, wenn der Extended
        schon in der Playlist stand und nur das Entfernen scheiterte."""
        ef_mod.SpotifySearch = _SpotifyHit
        ef_mod.SoundCloudSearch = _SCFound
        sp = self._sp(["TID1", "NEW"])
        sp.playlist_remove_all_occurrences_of_items.side_effect = RuntimeError("HTTP 502")
        f = self.finder()
        self.assertEqual(self.run_track(f, sp), "error")
        self.assertNotIn("_SCFound", _Nothing.created)
        self.assertEqual(getattr(f, "_links", []), [])

    def test_nichts_eingefuegt_sucht_weiter(self):
        """Audit 30.11.2026, Nachtrag 1 — Gegenprobe: scheitert schon das
        Einfuegen, ist die Playlist unveraendert und die uebrigen Quellen
        duerfen weitersuchen (wie bisher)."""
        ef_mod.SpotifySearch = _SpotifyHit
        sp = self._sp(["TID1"])
        sp.playlist_add_items.side_effect = RuntimeError("HTTP 502")
        result = self.run_track(self.finder(), sp)
        self.assertIn("_SC", _Nothing.created)
        self.assertEqual(result, "error")   # errored: nicht in die Skip-Liste
        self.assertEqual(self.skip_calls, [])


if __name__ == "__main__":
    unittest.main()
