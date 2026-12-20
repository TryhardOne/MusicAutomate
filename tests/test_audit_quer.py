"""Audit 30.11.2026, quer: bereichsuebergreifende Reste der Audit-Korrektur
(Finder <-> Hypeddit, Finder <-> Matching-Kern, Watcher <-> Tracker,
Library-Texte, Woerterbuch).

Finder-Laeufe nutzen den Fake-Aufbau aus test_audit_finder_ablauf (kein
Netz, Skip-/Fund-Liste beobachtet).
"""

import unittest
from unittest import mock

from musicautomate.core import extended_finder as ef_mod
from musicautomate.shops.hypeddit import HypedditSearch
from tests.test_audit_finder_ablauf import _Base, _Nothing

GATE = "https://hypeddit.com/trypd/thecult"
CULT = {"id": "CULT", "name": "The Cult", "artists": [{"name": "Trypdø", "id": "a1"}], "duration_ms": 200000}


class _SCGate(_Nothing):
    """SoundCloud ohne Download, aber mit Hypeddit-Gate (purchase_url)."""

    def find_download(self, *_a, **_k):
        self.gate_url = GATE
        return None


def _hypeddit_mit_gate(gate_artist, gate_title):
    """Echte HypedditSearch; nur Seitenabruf und DDG-Suche ohne Netz."""
    info = {"title": gate_title, "artist": gate_artist, "genre": "", "uid": "z", "has_download": True}

    class _HY(HypedditSearch):
        _fetch_track_info = staticmethod(lambda _url: dict(info))

        def search(self, *_a, **_k):
            return []

    return _HY


# ---------------------------------------------------------------------------
# Q1: SoundCloud-Gate-Weg im Finder
# ---------------------------------------------------------------------------

class TestGateWegImFinder(_Base):
    def run_cult(self, gate_artist, gate_title):
        ef_mod.SoundCloudSearch = _SCGate  # Patches aus setUp raeumen auf
        ef_mod.HypedditSearch = _hypeddit_mit_gate(gate_artist, gate_title)
        f = self.finder()
        return f, f._process_track(mock.Mock(), "PL", dict(CULT), 1, 1)

    def test_gate_des_tracks_ist_ein_fund(self):
        """Audit 30.11.2026, quer Q1 — der Finder rief resolve_gate_url nur mit
        der URL auf; seit dem Hypeddit-Fix ist das fail-closed None, das echte
        Gate von 'Trypdø - The Cult' war kein Fund mehr und der Track landete
        dauerhaft in der Skip-Liste."""
        f, result = self.run_cult("Trypdø", "The Cult")
        self.assertEqual(result, "found")
        self.assertEqual(f._links, [GATE])
        self.assertEqual(self.skip_calls, [])

    def test_gate_eines_fremden_tracks_ist_kein_fund(self):
        """Audit 30.11.2026, quer Q1 — Gegenprobe: ein Gate eines anderen
        Tracks (SoundCloud-purchase_url frei gesetzt) bleibt kein Fund."""
        f, result = self.run_cult("Trypdø", "The Cult (VIP)")
        self.assertEqual(result, "not_found")
        self.assertEqual(getattr(f, "_links", []), [])


# ---------------------------------------------------------------------------
# Q2: nicht durchsuchbare Tracks
# ---------------------------------------------------------------------------

class TestNichtDurchsuchbar(_Base):
    def run_named(self, name, artist="Artist"):
        f = self.finder()
        track = {"id": "TIDX", "name": name, "artists": [{"name": artist, "id": "a1"}], "duration_ms": 200000}
        return f._process_track(mock.Mock(), "PL", track, 1, 1)

    def assert_nicht_durchsucht(self, result):
        self.assertEqual(result, "error")
        self.assertEqual(self.skip_calls, [])
        self.assertEqual(_Nothing.created, [])
        self.assertFalse(any("STEP" in m for m in self.logs), self.logs)
        self.assertTrue(any("nicht durchsuchbar" in m for m in self.logs), self.logs)
        self.assertEqual(self.states[-1][1], "warn")

    def test_titel_ohne_suchbare_woerter_kommt_nicht_in_die_skip_liste(self):
        """Audit 30.11.2026, quer Q2 — Titel nur aus Satzzeichen/Emoji oder nur
        aus Mix-Woertern ergeben einen leeren Basistitel; die Shops suchten gar
        nicht, der Finder schrieb den Track trotzdem dauerhaft in die Skip-Liste."""
        for name in ("?", "!!!", "\U0001f525", "#", "Extended Mix"):
            with self.subTest(name=name):
                for seen in (self.skip_calls, self.logs, self.states, _Nothing.created):
                    seen.clear()
                self.assert_nicht_durchsucht(self.run_named(name))

    def test_artist_ohne_suchbare_woerter_kommt_nicht_in_die_skip_liste(self):
        """Audit 30.11.2026, quer Q2 — ein Erst-Artist, der normalisiert leer
        ist ('!!!'), wird genauso behandelt: keine Suche, keine Skip-Liste."""
        self.assert_nicht_durchsucht(self.run_named("Song", artist="!!!"))

    def test_normaler_titel_wird_weiter_gesucht(self):
        """Audit 30.11.2026, quer Q2 — Gegenprobe: 'Original' (nur ein
        Mix-Wort, aber Basistitel bleibt) wird gesucht und kommt bei leerem
        Ergebnis in die Skip-Liste."""
        self.assertEqual(self.run_named("Original"), "not_found")
        self.assertEqual(self.skip_calls, ["TIDX"])


# ---------------------------------------------------------------------------
# Q3: Artist-Watcher bei unvollstaendiger Aktivitaets-Historie (degraded)
# ---------------------------------------------------------------------------

from datetime import timedelta  # noqa: E402

from musicautomate.core.artist_watch_status import (  # noqa: E402
    STATE_CANDIDATE, STATE_STALE, collect_statuses,
)
from tests import test_artist_decision as dec  # noqa: E402
from tests import test_watcher_page as wp  # noqa: E402

DEGRADED_HINT = "nicht erreichbar"


class _DegradedRunTracker(dec._Tracker):
    degraded = True


class _DegradedPageTracker(wp._FakeTracker):
    degraded = True


class TestWatcherDegraded(unittest.TestCase):
    def test_lauf_warnt_einmal_und_schlaegt_nichts_vor(self):
        """Audit 30.11.2026, quer Q3 — in einer degraded-Sitzung (geteilte
        Ablage nicht erreichbar) meldete der Watcher-Lauf aktive Artists des
        anderen Rechners als still und schlug sie zum Entfolgen vor."""
        now = dec.NOW
        tracker = _DegradedRunTracker(
            seen={"g": now - timedelta(days=200), "s": now - timedelta(days=500)},
            grace={"s": (1, now - timedelta(days=190))},
        )
        artists = [{"id": "g", "name": "SilentOnce"}, {"id": "s", "name": "SilentTwice"}]
        result, logs, alerts = dec.RunTests._run(self, artists, tracker)
        self.assertEqual(len(alerts), 1, alerts)
        self.assertIn(DEGRADED_HINT, alerts[0])
        self.assertNotIn("entfolgen", alerts[0])
        self.assertEqual((result["stale"], result["graced"]), (0, 0))
        self.assertTrue(result.get("degraded"))
        self.assertEqual(tracker.granted, [])
        self.assertFalse(any("Gnade gewährt" in m for m in logs), logs)

    def test_seite_zeigt_keine_entfolgen_vorschlaege(self):
        """Audit 30.11.2026, quer Q3 — die Watcher-Seite zeigte in einer
        degraded-Sitzung 'Entfolgen?'/'Kandidat' fuer Artists, deren Treffer
        nur auf dem anderen Rechner liegen."""
        now = wp.NOW
        tracker = _DegradedPageTracker(records={
            "c": {"last_seen": now - timedelta(days=200), "source": "zotify"},
            "s": {"last_seen": now - timedelta(days=500), "source": "zotify"},
        }, grace={"s": {"count": 1, "granted_at": now - timedelta(days=190)}})
        followed = [{"id": "c", "name": "Cand"}, {"id": "s", "name": "Stale"}]
        statuses = collect_statuses(followed, tracker, now=now, settings=dict(wp.SETTINGS))
        self.assertEqual(len(statuses), 2)
        self.assertFalse({s.state for s in statuses} & {STATE_CANDIDATE, STATE_STALE},
                         [s.state for s in statuses])

    def test_payload_meldet_degraded(self):
        """Audit 30.11.2026, quer Q3 — load_watch_status reicht den Zustand
        des Trackers an die Seite weiter (gelesen im Worker-Thread)."""
        from musicautomate.core import artist_watch_status as mod
        tracker = _DegradedPageTracker()
        with mock.patch.object(mod, "ArtistActivityTracker", return_value=tracker), \
             mock.patch.object(mod, "watcher_settings", return_value=dict(wp.SETTINGS)), \
             mock.patch.object(mod, "load_followed_cache", return_value=None), \
             mock.patch("musicautomate.core.spotify_playlist.has_cached_spotify_token", return_value=False):
            payload = mod.load_watch_status()
        self.assertTrue(payload["degraded"])


@unittest.skipUnless(wp._QT_OK, "PySide6 nicht verfuegbar")
class TestWatcherPageDegraded(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = wp.QApplication.instance() or wp.QApplication([])

    def _page(self):
        from musicautomate.gui.pages.watcher_page import WatcherPage
        page = WatcherPage()
        self.addCleanup(lambda: (page.stop_workers(), page.deleteLater(), wp.QApplication.processEvents()))
        return page

    def test_statuszeile_warnt_bei_degraded_payload(self):
        """Audit 30.11.2026, quer Q3 — die Seite verschwieg, dass die Angaben
        zur Aktivitaet unvollstaendig sind."""
        page = self._page()
        page._populate_from_payload({
            "artists": [wp._status("A", wp.STATE_OK, 5)], "followed": "ok", "error": None,
            "settings": dict(wp.SETTINGS), "tracker_start": wp.START, "degraded": True,
        })
        self.assertIn(DEGRADED_HINT, page._status.text())

    def test_lauf_ende_meldet_degraded_statt_null_vorschlaegen(self):
        """Audit 30.11.2026, quer Q3 — nach einem degraded-Lauf stand
        'Watcher fertig: 0 zum Entfolgen' da, als sei alles geprueft."""
        page = self._page()
        with mock.patch("musicautomate.gui.pages.watcher_page.ArtistActivityWorker"), \
             mock.patch.object(page, "_start_discovery"):
            page._run_watcher()
            page._on_finished({"total": 2, "stale": 0, "graced": 0, "never_seen": 0,
                               "threshold_days": 180, "degraded": True})
            self.assertIn(DEGRADED_HINT, page._status.text())
            self.assertNotIn("zum Entfolgen", page._status.text())


# ---------------------------------------------------------------------------
# Q4: Tooltip zur Match-Schwelle des Library-Abgleichs
# ---------------------------------------------------------------------------

@unittest.skipUnless(wp._QT_OK, "PySide6 nicht verfuegbar")
class TestSchwellenTooltip(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = wp.QApplication.instance() or wp.QApplication([])

    def tooltip(self, lang):
        import pathlib
        import tempfile
        from musicautomate.core import config as config_mod
        from musicautomate.core import i18n
        from musicautomate.core.config import Config
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for p in (mock.patch.object(config_mod, "CONFIG_FILE", pathlib.Path(tmp.name) / "config.json"),
                  mock.patch.object(config_mod, "_keyring", return_value=None),
                  mock.patch.object(Config, "_instance", None),
                  mock.patch.object(Config, "_data", {}),
                  mock.patch.object(i18n, "_current_language", lang)):
            p.start()
            self.addCleanup(p.stop)
        from musicautomate.gui.pages.settings_page import SettingsPage
        page = SettingsPage()
        self.addCleanup(lambda: (page.setParent(None), page.deleteLater(), wp.QApplication.processEvents()))
        return page._inputs["library_dedup_threshold"].toolTip()

    def test_tooltip_beschreibt_schwelle_nur_fuer_den_artist(self):
        """Audit 30.11.2026, quer Q4 — der Tooltip behauptete, Artist- UND
        Titel-Score muessten die Schwelle erreichen; seit dem Library-Fix wirkt
        sie nur auf den Artist, der Titel muss wortgleich sein."""
        de = self.tooltip("de")
        self.assertNotIn("Titel-Score", de)
        self.assertIn("wortgleich", de)
        en = self.tooltip("en")
        self.assertNotIn("title score", en.lower())
        self.assertIn("word for word", en)


# ---------------------------------------------------------------------------
# Q5: Woerterbuch-Eintraege ohne Verwendung
# ---------------------------------------------------------------------------

class TestVerwaisteUebersetzungen(unittest.TestCase):
    VERWAIST = (
        "{prefix} Suche unvollständig (Shop-Fehler oder deaktivierte Quelle) — Track NICHT in Skip-Liste, nächster Lauf versucht erneut.",
        "Hypeddit Free Downloads gefunden: {n}",
        "SoundCloud: VERBOTENE VERSION ({word})",
        # Q4: alter Tooltip der Match-Schwelle
        "Fuzzy-Schwelle (0-100): Artist- UND Titel-Score müssen sie beide erreichen; die Mix-Bezeichnung muss exakt passen. Höher = strenger (weniger False-Positives). Nur im Extended Finder zählt zusätzlich die längere Version derselben Fassung (Extended / DJ Edit) als vorhanden — dann muss der Titel wortgleich sein.",
    )

    def test_keine_eintraege_fuer_entfernte_texte(self):
        """Audit 30.11.2026, quer Q5 — nach den Korrekturen standen fuer nicht
        mehr benutzte deutsche Texte noch Eintraege in _EN."""
        from musicautomate.core import i18n
        for key in self.VERWAIST:
            with self.subTest(key=key[:40]):
                self.assertFalse(key in i18n._EN, key)


# ---------------------------------------------------------------------------
# quer Q3: Anzeige und Wortlaut in der degraded-Sitzung
# ---------------------------------------------------------------------------

@unittest.skipUnless(wp._QT_OK, "PySide6 nicht verfuegbar")
class TestWatcherDegradedAnzeige(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = wp.QApplication.instance() or wp.QApplication([])

    def _page_mit_degraded_statuses(self):
        from musicautomate.gui.pages.watcher_page import WatcherPage
        now = wp.NOW
        tracker = _DegradedPageTracker(records={
            "c": {"last_seen": now - timedelta(days=200), "source": "zotify"},
            "s": {"last_seen": now - timedelta(days=500), "source": "zotify"},
        }, grace={"s": {"count": 1, "granted_at": now - timedelta(days=190)}})
        followed = [{"id": "c", "name": "Cand"}, {"id": "s", "name": "Stale"}, {"id": "n", "name": "Never"}]
        statuses = collect_statuses(followed, tracker, now=now, settings=dict(wp.SETTINGS))
        page = WatcherPage()
        self.addCleanup(lambda: (page.stop_workers(), page.deleteLater(), wp.QApplication.processEvents()))
        page._populate_from_payload({
            "artists": statuses, "followed": "ok", "error": None,
            "settings": dict(wp.SETTINGS), "tracker_start": wp.START, "degraded": True,
        })
        return page

    def test_herabgestufte_artists_heissen_nicht_noch_nie_gelaufen(self):
        """Audit 30.11.2026, quer Q3 — herabgestufte
        Artists mit letztem Treffer bekamen den Tooltip 'Noch nie durch
        Downloader, Finder oder Export gelaufen', obwohl 'Zuletzt' ein Datum
        zeigte."""
        page = self._page_mit_degraded_statuses()
        table = page._table
        tips = {}
        for row in range(table.rowCount()):
            _k, s = page._status_at_row(row)
            tips[s.name] = table.item(row, page.COL_STATE).toolTip()
        self.assertIn("Noch nie", tips["Never"])
        for name in ("Cand", "Stale"):
            with self.subTest(name=name):
                self.assertNotIn("Noch nie", tips[name])
                self.assertIn("unvollständig", tips[name])

    def test_statuszeile_zaehlt_nicht_bewertet_wie_der_chip(self):
        """Audit 30.11.2026, quer Q3 — der Chip zeigte
        '3 Nicht bewertet', die Statuszeile '1 nicht bewertet' (sie zaehlte nur
        die nie getroffenen Artists)."""
        page = self._page_mit_degraded_statuses()
        self.assertTrue(page._chips["unrated"].text().startswith("3 "), page._chips["unrated"].text())
        self.assertIn("3 nicht bewertet", page._status.text())


class _SharedTrackerBase(unittest.TestCase):
    """Echter ArtistActivityTracker auf einer Temp-Ablage (wie in
    test_artist_activity_shared); die eigene Datei ist unlesbar."""

    def setUp(self):
        import os
        import tempfile
        from pathlib import Path
        from musicautomate.core import artist_activity as aa
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        shared = root / "newTracks" / ".musicautomate" / "artist_activity"
        legacy = root / "appdata" / "artist_activity.json"
        legacy.parent.mkdir(parents=True)
        shared.mkdir(parents=True)
        (shared / "STUDIOPC.json").write_text("{kaputt", encoding="utf-8")
        (shared / "LAPTOP.json").write_text('{"artists": {}, "grace": {}}', encoding="utf-8")
        for p in (
            mock.patch.dict(os.environ, {aa.ACTIVITY_DIR_ENV: str(shared), "COMPUTERNAME": "STUDIOPC"}),
            mock.patch.object(aa, "ARTIST_ACTIVITY_FILE", legacy),
            mock.patch.object(aa, "LOG_FILE", root / "appdata" / "musicautomate.log"),
            mock.patch.object(aa.ArtistActivityTracker, "_instance", None),
            mock.patch.object(aa.time, "sleep"),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.tracker = aa.ArtistActivityTracker()


class TestDegradedWortlaut(_SharedTrackerBase):
    def test_unlesbare_eigene_datei_heisst_nicht_ablage_nicht_erreichbar(self):
        """Audit 30.11.2026, quer Q3 — bei erreichbarer
        Ablage und unlesbarer eigener Datei meldete der Lauf 'Geteilte Ablage im
        Musikordner nicht erreichbar … (Treffer anderer Rechner fehlen)'; es
        fehlten aber die EIGENEN Treffer."""
        self.assertTrue(self.tracker.shared)
        self.assertTrue(self.tracker.degraded)
        _result, _logs, alerts = dec.RunTests._run(self, [{"id": "s", "name": "Stale"}], self.tracker)
        self.assertEqual(len(alerts), 1, alerts)
        self.assertFalse(alerts[0].startswith("Geteilte Ablage im Musikordner nicht erreichbar"), alerts[0])
        self.assertNotIn("Treffer anderer Rechner fehlen", alerts[0])
        self.assertIn("eigene", alerts[0])

    @unittest.skipUnless(wp._QT_OK, "PySide6 nicht verfuegbar")
    def test_seite_nennt_denselben_wortlaut(self):
        """Audit 30.11.2026, quer Q3 — Statuszeile und
        Lauf-Ende der Seite trugen denselben falschen Satz."""
        _result, _logs, alerts = dec.RunTests._run(self, [{"id": "s", "name": "Stale"}], self.tracker)
        app = wp.QApplication.instance() or wp.QApplication([])  # noqa: F841
        from musicautomate.gui.pages.watcher_page import WatcherPage
        page = WatcherPage()
        self.addCleanup(lambda: (page.stop_workers(), page.deleteLater(), wp.QApplication.processEvents()))
        page._populate_from_payload({
            "artists": [wp._status("A", wp.STATE_OK, 5)], "followed": "ok", "error": None,
            "settings": dict(wp.SETTINGS), "tracker_start": wp.START, "degraded": True,
        })
        self.assertEqual(page._status.text().split("\n")[0], alerts[0])
        with mock.patch("musicautomate.gui.pages.watcher_page.ArtistActivityWorker"), \
             mock.patch.object(page, "_start_discovery"):
            page._run_watcher()
            page._on_finished({"total": 1, "stale": 0, "graced": 0, "never_seen": 0,
                               "threshold_days": 180, "degraded": True})
            self.assertEqual(page._status.text(), alerts[0])


if __name__ == "__main__":
    unittest.main()
