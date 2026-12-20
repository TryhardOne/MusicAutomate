"""Artist-Watcher-Modul (18.10.2026): gefolgte Spotify-Artists und ihr Stand
auf der Stale-Uhr des Watchers als Tabelle.

- core/artist_watch_status.py: classify_artist = seiteneffektfreier Zwilling
  von decide_artist (gleicher Anker, kein grant_grace; nie getroffen =
  unrated, seit 08.11.2026);
  collect_statuses sortiert kritischste zuerst; load_watch_status oeffnet
  nie den OAuth-Browser (Token-Gate) und faellt ohne Follow-Liste auf die
  Tracker-Eintraege zurueck.
- gui/pages/watcher_page.py: Tabelle mit Status-Badges, Zaehler-Chips,
  Watcher-Lauf-Button (ArtistActivityWorker) mit Reload danach.
- main_window: Page-Index 6 (SPOTIFY-Sektion), Einstellungen rutschen auf 7.

Lauf: QT_QPA_PLATFORM=offscreen py -m pytest tests/test_watcher_page.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from datetime import datetime, timedelta
from unittest import mock

from musicautomate.core.artist_watch_status import (
    ANCHOR_GRACE, ANCHOR_SEEN, ANCHOR_START, FOLLOWED_LOGIN_REQUIRED,
    STATE_CANDIDATE, STATE_GRACE, STATE_OK, STATE_STALE, STATE_UNRATED,
    ArtistStatus, classify_artist, collect_statuses, load_watch_status, summarize,
)
from musicautomate.core.followed_artists_check import VERDICT_GRACE, VERDICT_OK, decide_artist

try:
    from PySide6.QtWidgets import QApplication
    _QT_OK = True
except Exception:
    _QT_OK = False


NOW = datetime(2026, 10, 18, 12, 0, 0)
START = NOW - timedelta(days=400)


def _classify(**kw):
    args = dict(last_seen=None, grace_count=0, grace_granted_at=None,
                now=NOW, stale_days=180, grace_max=1)
    args.update(kw)
    return classify_artist(**args)


# ---------------------------------------------------------------------------
# classify_artist
# ---------------------------------------------------------------------------

class ClassifyArtistTests(unittest.TestCase):
    def test_recent_hit_is_ok_with_seen_anchor(self):
        seen = NOW - timedelta(days=10)
        state, anchor, kind, days, left = _classify(last_seen=seen)
        self.assertEqual(state, STATE_OK)
        self.assertEqual((anchor, kind, days, left), (seen, ANCHOR_SEEN, 10, 170))

    def test_never_seen_is_unrated_without_clock(self):
        state, anchor, kind, days, left = _classify()
        self.assertEqual((state, anchor, kind, days, left), (STATE_UNRATED, None, ANCHOR_START, 0, 180))
        # auch eine Alt-Gnade macht ihn nicht bewertbar
        state, *_ = _classify(grace_count=1, grace_granted_at=NOW - timedelta(days=300))
        self.assertEqual(state, STATE_UNRATED)

    def test_over_threshold_with_free_grace_is_candidate(self):
        state, _, _, days, left = _classify(last_seen=NOW - timedelta(days=200))
        self.assertEqual(state, STATE_CANDIDATE)
        self.assertEqual((days, left), (200, -20))

    def test_over_threshold_without_grace_is_stale(self):
        state, *_ = _classify(last_seen=NOW - timedelta(days=200), grace_count=1)
        self.assertEqual(state, STATE_STALE)

    def test_grace_disabled_means_stale_immediately(self):
        state, *_ = _classify(last_seen=NOW - timedelta(days=181), grace_max=0)
        self.assertEqual(state, STATE_STALE)

    def test_recent_grace_reanchors_clock_and_is_grace_state(self):
        granted = NOW - timedelta(days=20)
        state, anchor, kind, days, _ = _classify(
            last_seen=NOW - timedelta(days=300), grace_count=1, grace_granted_at=granted,
        )
        self.assertEqual(state, STATE_GRACE)
        self.assertEqual((anchor, kind, days), (granted, ANCHOR_GRACE, 20))

    def test_grace_older_than_hit_is_ignored(self):
        """Ein spaeterer echter Treffer gewinnt gegen eine aeltere Gnade
        (record() loescht sie ohnehin; falls nicht, zaehlt der juengere Anker)."""
        seen = NOW - timedelta(days=5)
        state, anchor, kind, _, _ = _classify(
            last_seen=seen, grace_count=1, grace_granted_at=NOW - timedelta(days=50),
        )
        self.assertEqual((state, anchor, kind), (STATE_OK, seen, ANCHOR_SEEN))

    def test_expired_grace_with_no_grace_left_is_stale(self):
        state, *_ = _classify(
            last_seen=NOW - timedelta(days=400), grace_count=1,
            grace_granted_at=NOW - timedelta(days=190),
        )
        self.assertEqual(state, STATE_STALE)

    def test_agrees_with_decide_artist(self):
        """classify_artist (Vorschau) und decide_artist (Lauf) muessen fuer
        jeden Fall denselben Zustand und dieselben Tage liefern —
        candidate in der Vorschau == grace-Vergabe im Lauf, Gnade-Zustand
        in der Vorschau == ok im Lauf."""
        cases = [
            dict(last_seen=NOW - timedelta(days=3)),
            dict(last_seen=None),
            dict(last_seen=NOW - timedelta(days=200)),
            dict(last_seen=NOW - timedelta(days=200), grace_count=1),
            dict(last_seen=NOW - timedelta(days=200), grace_max=0),
            dict(last_seen=NOW - timedelta(days=300), grace_count=1,
                 grace_granted_at=NOW - timedelta(days=10)),
            dict(last_seen=NOW - timedelta(days=400), grace_count=1,
                 grace_granted_at=NOW - timedelta(days=190)),
        ]
        to_verdict = {STATE_GRACE: VERDICT_OK, STATE_CANDIDATE: VERDICT_GRACE}
        for kw in cases:
            with self.subTest(**{k: str(v) for k, v in kw.items()}):
                args = dict(last_seen=None, grace_count=0, grace_granted_at=None,
                            now=NOW, stale_days=180, grace_max=1)
                args.update(kw)
                decision = decide_artist(**args)
                state, _, _, days, _ = classify_artist(**args)
                self.assertEqual(to_verdict.get(state, state), decision.verdict)
                self.assertEqual(days, decision.days_silent)


# ---------------------------------------------------------------------------
# collect_statuses / summarize
# ---------------------------------------------------------------------------

class _FakeTracker:
    def __init__(self, records=None, grace=None, start=START):
        self.records = records or {}
        self.grace = grace or {}
        self.tracker_start = start

    def _entry(self, artist_id, name):
        if artist_id and artist_id in self.records:
            return self.records[artist_id]
        return self.records.get(f"name:{(name or '').strip().lower()}")

    def get_last_seen(self, artist_id, name=None):
        e = self._entry(artist_id, name)
        return e.get("last_seen") if e else None

    def get_source(self, artist_id, name=None):
        e = self._entry(artist_id, name)
        return e.get("source") if e else None

    def get_grace(self, artist_id, name=None):
        g = self.grace.get(artist_id) or self.grace.get(f"name:{(name or '').lower()}")
        return (g["count"], g.get("granted_at")) if g else (0, None)

    def all_records(self):
        return {k: {"name": v.get("name", k), "last_seen": "x"} for k, v in self.records.items()}


SETTINGS = {"stale_days": 180, "grace_max": 1}


class CollectStatusesTests(unittest.TestCase):
    def test_sorted_most_critical_first_then_longest_silence(self):
        tracker = _FakeTracker(records={
            "a": {"last_seen": NOW - timedelta(days=5), "source": "zotify"},
            "b": {"last_seen": NOW - timedelta(days=200), "source": "finder"},
            "c": {"last_seen": NOW - timedelta(days=250), "source": "finder"},
            "d": {"last_seen": NOW - timedelta(days=300), "source": "zotify"},
        }, grace={"d": {"count": 1, "granted_at": NOW - timedelta(days=290)}})
        followed = [{"id": i, "name": n} for i, n in (("a", "Alpha"), ("b", "Beta"), ("c", "Gamma"), ("d", "Delta"))]
        statuses = collect_statuses(followed, tracker, now=NOW, settings=SETTINGS)
        self.assertEqual([s.name for s in statuses], ["Delta", "Gamma", "Beta", "Alpha"])
        self.assertEqual([s.state for s in statuses], [STATE_STALE, STATE_CANDIDATE, STATE_CANDIDATE, STATE_OK])
        self.assertTrue(all(s.followed for s in statuses))
        self.assertEqual(statuses[0].grace_left, 0)
        self.assertEqual(statuses[-1].grace_left, 1)

    def test_never_seen_followed_artist_is_listed_unrated_at_the_bottom(self):
        tracker = _FakeTracker(start=NOW - timedelta(days=400), records={
            "a": {"last_seen": NOW - timedelta(days=5), "source": "zotify"},
        })
        statuses = collect_statuses([{"id": "z", "name": "Zed"}, {"id": "a", "name": "Alpha"}],
                                    tracker, now=NOW, settings=SETTINGS)
        self.assertEqual([s.name for s in statuses], ["Alpha", "Zed"])
        s = statuses[-1]
        self.assertIsNone(s.last_seen)
        self.assertIsNone(s.anchor)
        self.assertEqual((s.anchor_kind, s.days_silent, s.state), (ANCHOR_START, 0, STATE_UNRATED))

    def test_fallback_merges_id_and_name_keys_of_same_artist(self):
        tracker = _FakeTracker(records={
            "abc": {"name": "Angerfist", "last_seen": NOW - timedelta(days=200), "source": "zotify"},
            "name:angerfist": {"name": "Angerfist", "last_seen": NOW - timedelta(days=5), "source": "finder"},
        })
        statuses = collect_statuses(None, tracker, now=NOW, settings=SETTINGS)
        self.assertEqual(len(statuses), 1)
        self.assertEqual(statuses[0].artist_id, "abc")

    def test_without_follow_list_falls_back_to_tracker_records(self):
        tracker = _FakeTracker(records={
            "id1": {"name": "One", "last_seen": NOW - timedelta(days=1), "source": "zotify"},
            "name:two": {"name": "Two", "last_seen": NOW - timedelta(days=2), "source": "finder"},
        })
        statuses = collect_statuses(None, tracker, now=NOW, settings=SETTINGS)
        by_name = {s.name: s for s in statuses}
        self.assertEqual(set(by_name), {"One", "Two"})
        self.assertFalse(by_name["One"].followed)
        self.assertFalse(by_name["One"].follow_known)   # unbekannt, nicht "entfolgt"
        self.assertEqual(by_name["One"].artist_id, "id1")
        self.assertIsNone(by_name["Two"].artist_id)   # Namens-Key -> keine Spotify-ID

    def test_collect_never_mutates_tracker(self):
        """READ-ONLY: kein grant_grace/record/clear_grace — die Seite darf den
        Watcher-Zustand nicht veraendern."""
        tracker = mock.Mock(spec=["get_last_seen", "get_source", "get_grace", "all_records", "tracker_start"])
        tracker.tracker_start = START
        tracker.get_last_seen.return_value = NOW - timedelta(days=400)
        tracker.get_source.return_value = "zotify"
        tracker.get_grace.return_value = (0, None)
        collect_statuses([{"id": "x", "name": "X"}], tracker, now=NOW, settings=SETTINGS)
        self.assertFalse(hasattr(tracker, "grant_grace"))
        self.assertEqual(tracker.method_calls, [
            mock.call.get_last_seen("x", "X"), mock.call.get_source("x", "X"), mock.call.get_grace("x", "X"),
        ])

    def test_summarize_counts(self):
        def st(state, seen, followed=True, known=True):
            return ArtistStatus("i", "n", followed, seen, None, NOW, ANCHOR_SEEN, 0, 0, 0, None, 1, state,
                                follow_known=known)
        counts = summarize([st(STATE_OK, NOW), st(STATE_UNRATED, None), st(STATE_STALE, NOW), st(STATE_GRACE, NOW),
                            st(STATE_STALE, NOW, followed=False),            # entfolgt: zaehlt nicht
                            st(STATE_OK, NOW, followed=False, known=False)])  # Status unbekannt: zaehlt
        self.assertEqual(counts["total"], 5)
        self.assertEqual((counts[STATE_OK], counts[STATE_STALE], counts[STATE_GRACE], counts[STATE_CANDIDATE],
                          counts[STATE_UNRATED]), (2, 1, 1, 0, 1))
        self.assertEqual(counts["never_seen"], 1)
        self.assertEqual(counts["unfollowed"], 1)


# ---------------------------------------------------------------------------
# load_watch_status — Token-Gate, nie ein Browser
# ---------------------------------------------------------------------------

class LoadWatchStatusTests(unittest.TestCase):
    def setUp(self):
        self._tracker = _FakeTracker()
        patches = [
            mock.patch("musicautomate.core.artist_watch_status.ArtistActivityTracker", return_value=self._tracker),
            mock.patch("musicautomate.core.artist_watch_status.watcher_settings", return_value=dict(SETTINGS)),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_without_cached_token_no_spotify_client_is_built(self):
        import pathlib, tempfile
        from musicautomate.core import artist_watch_status as mod
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(mod, "FOLLOWED_CACHE_FILE", pathlib.Path(tmp) / "none.json"), \
             mock.patch("musicautomate.core.spotify_playlist.has_cached_spotify_token", return_value=False), \
             mock.patch("musicautomate.core.artist_watch_status.fetch_followed_artists_preview") as fetch:
            payload = load_watch_status()
        fetch.assert_not_called()
        self.assertEqual(payload["followed"], FOLLOWED_LOGIN_REQUIRED)
        self.assertEqual(payload["artists"], [])

    def test_with_token_follow_list_is_used(self):
        followed = [{"id": "a", "name": "Alpha", "image_url": "u"}]
        with mock.patch("musicautomate.core.spotify_playlist.has_cached_spotify_token", return_value=True), \
             mock.patch("musicautomate.core.artist_watch_status.fetch_followed_artists_preview", return_value=followed):
            payload = load_watch_status()
        self.assertEqual(payload["followed"], "ok")
        self.assertEqual([s.name for s in payload["artists"]], ["Alpha"])
        self.assertEqual(payload["artists"][0].image_url, "u")
        self.assertEqual(payload["settings"]["stale_days"], 180)

    def test_fetch_error_is_reported_not_raised(self):
        with mock.patch("musicautomate.core.spotify_playlist.has_cached_spotify_token", return_value=True), \
             mock.patch("musicautomate.core.artist_watch_status.fetch_followed_artists_preview", side_effect=RuntimeError("netz")):
            payload = load_watch_status()
        self.assertEqual(payload["followed"], "error")
        self.assertIn("netz", payload["error"])

    def test_login_required_uses_cached_follow_list(self):
        import tempfile, pathlib
        from musicautomate.core import artist_watch_status as mod
        with tempfile.TemporaryDirectory() as tmp:
            cache = pathlib.Path(tmp) / "followed.json"
            with mock.patch.object(mod, "FOLLOWED_CACHE_FILE", cache):
                mod.save_followed_cache([{"id": "a", "name": "Alpha", "image_url": None}])
                with mock.patch("musicautomate.core.spotify_playlist.has_cached_spotify_token", return_value=False):
                    payload = load_watch_status()
        from musicautomate.core.artist_watch_status import FOLLOWED_CACHED
        self.assertEqual(payload["followed"], FOLLOWED_CACHED)
        self.assertIsNotNone(payload["cached_at"])
        self.assertEqual([s.name for s in payload["artists"]], ["Alpha"])
        self.assertTrue(payload["artists"][0].followed)

    def test_successful_fetch_writes_cache(self):
        import tempfile, pathlib
        from musicautomate.core import artist_watch_status as mod
        with tempfile.TemporaryDirectory() as tmp:
            cache = pathlib.Path(tmp) / "followed.json"
            with mock.patch.object(mod, "FOLLOWED_CACHE_FILE", cache), \
                 mock.patch("musicautomate.core.spotify_playlist.has_cached_spotify_token", return_value=True), \
                 mock.patch("musicautomate.core.artist_watch_status.fetch_followed_artists_preview", return_value=[{"id": "b", "name": "Beta"}]):
                load_watch_status()
                artists, cached_at = mod.load_followed_cache()
            self.assertEqual(artists, [{"id": "b", "name": "Beta", "image_url": None}])
            self.assertIsNotNone(cached_at)

    def test_cancel_returns_none(self):
        with mock.patch("musicautomate.core.spotify_playlist.has_cached_spotify_token", return_value=False):
            self.assertIsNone(load_watch_status(cancel_check=lambda: True))

    def test_preview_client_never_opens_browser(self):
        """fetch_followed_artists_preview baut den Client mit open_browser=False
        und meldet ohne Cache-Token LOGIN_REQUIRED statt die API zu rufen."""
        sp = mock.Mock()
        sp.auth_manager.cache_handler.get_cached_token.return_value = None
        from musicautomate.core import artist_watch_status as mod
        with mock.patch("musicautomate.core.spotify_session.make_spotify", return_value=sp) as mk, \
             mock.patch("musicautomate.core.artist_watch_status.Config") as cfg:
            cfg.return_value.__getitem__.return_value = "x"
            result = mod.fetch_followed_artists_preview()
        self.assertEqual(result, FOLLOWED_LOGIN_REQUIRED)
        self.assertFalse(mk.call_args.kwargs["open_browser"])
        sp.current_user_followed_artists.assert_not_called()


# ---------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------

def _status(name, state, days, **kw):
    args = dict(artist_id=f"id-{name}", name=name, followed=True, last_seen=NOW - timedelta(days=days),
                source="zotify", anchor=NOW - timedelta(days=days), anchor_kind=ANCHOR_SEEN,
                days_silent=days, days_left=180 - days, grace_count=0, grace_granted_at=None,
                grace_left=1, state=state)
    args.update(kw)
    return ArtistStatus(**args)


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class WatcherPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _page(self):
        from musicautomate.gui.pages.watcher_page import WatcherPage
        page = WatcherPage()
        self.addCleanup(self._dispose, page)
        return page

    def _dispose(self, page):
        page.stop_workers()
        page.deleteLater()
        QApplication.processEvents()

    def _payload(self, statuses, followed="ok", error=None):
        return {"artists": statuses, "followed": followed, "error": error,
                "settings": dict(SETTINGS), "tracker_start": START}

    def test_table_rows_badges_and_status_line(self):
        page = self._page()
        statuses = [
            _status("Delta", STATE_STALE, 300, grace_count=1, grace_left=0,
                    grace_granted_at=NOW - timedelta(days=290)),
            _status("Beta", STATE_CANDIDATE, 200),
            _status("Alpha", STATE_OK, 5, source="finder"),
            _status("Nobody", STATE_UNRATED, 0, last_seen=None, source=None, anchor=None,
                    anchor_kind=ANCHOR_START, days_left=180),
        ]
        page._populate_from_payload(self._payload(statuses))
        t = page._table
        self.assertEqual(t.rowCount(), 4)
        self.assertEqual([t.item(r, page.COL_ARTIST).text() for r in range(4)], ["Delta", "Beta", "Alpha", "Nobody"])
        from musicautomate.gui.widgets.beatport_widgets import BADGE_LABEL_ROLE, BADGE_VARIANT_ROLE
        self.assertEqual(t.item(0, page.COL_STATE).data(BADGE_VARIANT_ROLE), "bad")
        self.assertEqual(t.item(1, page.COL_STATE).data(BADGE_VARIANT_ROLE), "warn")
        self.assertEqual(t.item(2, page.COL_STATE).data(BADGE_VARIANT_ROLE), "ok")
        self.assertEqual(t.item(2, page.COL_SOURCE).data(BADGE_LABEL_ROLE), "Finder")
        self.assertEqual(t.item(0, page.COL_DAYS).text(), "300")
        self.assertEqual(t.item(0, page.COL_LEFT).text(), "-120")
        self.assertEqual(t.item(1, page.COL_LEFT).text(), "-20")
        self.assertEqual(t.item(3, page.COL_LAST).text(), "nie")
        self.assertEqual((t.item(3, page.COL_DAYS).text(), t.item(3, page.COL_LEFT).text()), ("–", "–"))
        self.assertEqual(t.item(3, page.COL_STATE).data(BADGE_LABEL_ROLE), "Nicht bewertet")
        self.assertEqual(t.item(0, page.COL_STATE).data(BADGE_LABEL_ROLE), "Entfolgen?")
        self.assertIn("entfolgen", t.item(0, page.COL_STATE).toolTip())
        self.assertIn("nicht bewertbar", t.item(3, page.COL_STATE).toolTip())
        self.assertEqual(t.item(0, page.COL_GRACE).text(), "1/1")
        self.assertIn("2026", t.item(0, page.COL_GRACE).toolTip())
        self.assertIn("1 zum Entfolgen", page._status.text())
        self.assertIn("1 Kandidat ·", page._status.text())
        self.assertIn("1 nicht bewertet", page._status.text())
        self.assertIn("180", page._status.text())
        # Chips sichtbar, Stale-Chip zaehlt 1
        self.assertTrue(page._chips[STATE_STALE].isVisible() or not page.isVisible())
        self.assertEqual(page._chips[STATE_STALE].text(), "1 ENTFOLGEN?")
        self.assertEqual(page._chips[STATE_UNRATED].text(), "1 NICHT BEWERTET")

    def test_numeric_sort_uses_values_not_text(self):
        page = self._page()
        page._populate_from_payload(self._payload([
            _status("A", STATE_OK, 9), _status("B", STATE_OK, 100), _status("C", STATE_OK, 20),
        ]))
        page._table._on_sort_section_clicked(page.COL_DAYS)   # aufsteigend
        self.assertEqual([page._table.item(r, page.COL_ARTIST).text() for r in range(3)], ["A", "C", "B"])

    def test_login_required_shows_hint(self):
        page = self._page()
        page._populate_from_payload(self._payload([], followed=FOLLOWED_LOGIN_REQUIRED))
        self.assertIn("Spotify-Login", page._status.text())
        self.assertEqual(page._table.rowCount(), 0)

    def test_error_payload_shows_message_and_tracker_count(self):
        page = self._page()
        page._populate_from_payload(self._payload([_status("A", STATE_OK, 1, followed=False, follow_known=False)], followed="error", error="kaputt"))
        self.assertIn("kaputt", page._status.text())
        self.assertIn("1", page._status.text())

    def test_none_payload_keeps_table(self):
        page = self._page()
        page._populate_from_payload(self._payload([_status("A", STATE_OK, 1)]))
        page._populate_from_payload(None)
        self.assertEqual(page._table.rowCount(), 1)

    def test_run_watcher_wires_worker_and_reloads_after_finish(self):
        page = self._page()
        with mock.patch("musicautomate.gui.pages.watcher_page.ArtistActivityWorker") as W, \
             mock.patch.object(page, "_start_discovery") as start:
            page._run_watcher()
            worker = W.return_value
            worker.start.assert_called_once()
            self.assertTrue(page._is_busy())
            self.assertFalse(page._btn_startBtn.isEnabled())
            self.assertFalse(page._btn_reloadBtn.isEnabled())
            # refresh() waehrend des Laufs laedt NICHT
            page.refresh()
            start.assert_not_called()
            page._on_finished({"total": 3, "stale": 1, "graced": 0, "threshold_days": 180})
            self.assertFalse(page._is_busy())
            self.assertTrue(page._btn_startBtn.isEnabled())
            self.assertTrue(page._btn_reloadBtn.isEnabled())
            self.assertFalse(page._btn_stopBtn.isEnabled())
            self.assertIn("Watcher fertig", page._status.text())
            start.assert_not_called()    # Reload kommt einen Tick spaeter ...
            QApplication.processEvents()
            start.assert_called_once()   # ... damit die Player-Leiste den Endstatus sieht

    def test_run_watcher_skipped_and_error_paths(self):
        page = self._page()
        with mock.patch("musicautomate.gui.pages.watcher_page.ArtistActivityWorker") as W, \
             mock.patch.object(page, "_start_discovery") as start:
            page._run_watcher()
            page._on_finished({"skipped": True})
            self.assertIn("Watcher übersprungen", page._status.text())
            start.assert_not_called()
            page._run_watcher()
            page._stop()
            page._worker.cancel.assert_called_once()
            page._on_finished({"aborted": True, "total": 3})
            self.assertIn("abgebrochen", page._status.text())
            QApplication.processEvents()
            start.assert_called_once()   # auch nach Abbruch neu laden
            start.reset_mock()
            page._run_watcher()
            page._on_error("boom")
            self.assertIn("boom", page._status.text())
            self.assertFalse(page._is_busy())

    def test_second_run_is_refused_while_running(self):
        page = self._page()
        with mock.patch("musicautomate.gui.pages.watcher_page.ArtistActivityWorker") as W:
            page._run_watcher()
            page._run_watcher()
        self.assertEqual(W.call_count, 1)

    def test_cached_follow_list_status_mentions_cache_date(self):
        page = self._page()
        from musicautomate.core.artist_watch_status import FOLLOWED_CACHED
        payload = self._payload([_status("A", STATE_OK, 1)], followed=FOLLOWED_CACHED)
        payload["cached_at"] = NOW
        page._populate_from_payload(payload)
        self.assertIn("Cache vom 2026-10-18", page._status.text())
        self.assertIn("1 gefolgter Artist ·", page._status.text())

    def test_status_line_uses_singular_and_plural_in_both_languages(self):
        """Review 29.11.2026: "1 candidates" (EN) bzw. "1 gefolgte Artists" (DE)."""
        from musicautomate.core import i18n
        one = self._payload([_status("Beta", STATE_CANDIDATE, 200)])
        two = self._payload([_status("Beta", STATE_CANDIDATE, 200), _status("Gamma", STATE_CANDIDATE, 210)])
        page = self._page()
        page._populate_from_payload(one)
        self.assertIn("1 gefolgter Artist · 0 zum Entfolgen · 1 Kandidat · ", page._status.text())
        self.assertIn("Schwelle 180 Tage", page._status.text())
        page._populate_from_payload(two)
        self.assertIn("2 gefolgte Artists · 0 zum Entfolgen · 2 Kandidaten · ", page._status.text())
        with mock.patch.object(i18n, "_current_language", "en"):
            page._populate_from_payload(one)
            self.assertIn("1 followed artist · 0 to unfollow · 1 candidate · 0 grace · ", page._status.text())
            self.assertIn("threshold 180 days", page._status.text())
            page._populate_from_payload(two)
            self.assertIn("2 followed artists · 0 to unfollow · 2 candidates · ", page._status.text())

    def test_double_click_opens_spotify_artist(self):
        page = self._page()
        page._populate_from_payload(self._payload([_status("A", STATE_OK, 1, artist_id="abc")]))
        with mock.patch("musicautomate.gui.pages.watcher_page.webbrowser.open") as op:
            page._on_cell_double_clicked(0, 0)
        op.assert_called_once_with("https://open.spotify.com/artist/abc")

    def test_discovery_scan_calls_load_watch_status(self):
        page = self._page()
        with mock.patch("musicautomate.gui.pages.watcher_page.load_watch_status", return_value={"artists": []}) as load:
            fn = page._discovery_scan_fn()
            self.assertEqual(fn(lambda: False), {"artists": []})
        self.assertEqual(load.call_args.kwargs["log"], page._log)


# ---------------------------------------------------------------------------
# Folgen / Entfolgen (Rechtsklick) + Sitzungs-Cache
# ---------------------------------------------------------------------------

class FollowStateTests(unittest.TestCase):
    def setUp(self):
        from musicautomate.core import artist_watch_status as mod
        self.mod = mod
        mod.SESSION_UNFOLLOWED.clear()
        self.addCleanup(mod.SESSION_UNFOLLOWED.clear)

    def test_set_follow_state_uses_library_endpoint_and_updates_cache(self):
        """Feb-2026-API: PUT/DELETE /me/library mit URIs — nicht mehr
        spotipys user_(un)follow_artists (/me/following, fuer Dev-Mode-Apps
        entfernt)."""
        sp = mock.Mock()
        self.mod.set_follow_state(sp, "abc", "Alpha", follow=False)
        sp._delete.assert_called_once_with("me/library", payload={"uris": ["spotify:artist:abc"]})
        sp.user_unfollow_artists.assert_not_called()
        self.assertTrue(self.mod.is_session_unfollowed("abc"))
        self.mod.set_follow_state(sp, "abc", "Alpha", follow=True)
        sp._put.assert_called_once_with("me/library", payload={"uris": ["spotify:artist:abc"]})
        sp.user_follow_artists.assert_not_called()
        self.assertFalse(self.mod.is_session_unfollowed("abc"))
        with self.assertRaises(ValueError):
            self.mod.set_follow_state(sp, "", "x", follow=True)

    def test_api_error_leaves_cache_untouched(self):
        sp = mock.Mock()
        sp._delete.side_effect = RuntimeError("403")
        with self.assertRaises(RuntimeError):
            self.mod.set_follow_state(sp, "abc", "Alpha", follow=False)
        self.assertFalse(self.mod.is_session_unfollowed("abc"))

    def test_unfollowed_artist_stays_listed_and_is_marked(self):
        tracker = _FakeTracker(records={"abc": {"last_seen": NOW - timedelta(days=3), "source": "zotify"}})
        self.mod.mark_unfollowed("abc", "Alpha")
        # a) Spotify liefert ihn noch (API-Lag) -> trotzdem followed=False
        [s] = collect_statuses([{"id": "abc", "name": "Alpha"}], tracker, now=NOW, settings=SETTINGS)
        self.assertFalse(s.followed)
        # b) Spotify liefert ihn nicht mehr -> aus dem Sitzungs-Cache angehaengt
        statuses = collect_statuses([{"id": "zzz", "name": "Zed"}], tracker, now=NOW, settings=SETTINGS)
        by = {s.name: s for s in statuses}
        self.assertEqual(set(by), {"Zed", "Alpha"})
        self.assertFalse(by["Alpha"].followed)
        self.assertTrue(by["Zed"].followed)
        self.assertEqual(by["Alpha"].days_silent, 3)   # Tracker-Daten bleiben
        # c) wieder folgen -> weg aus dem Cache, nicht mehr angehaengt
        self.mod.mark_followed("abc")
        self.assertEqual([s.name for s in collect_statuses([{"id": "zzz", "name": "Zed"}], tracker, now=NOW, settings=SETTINGS)], ["Zed"])

    def test_scope_includes_follow_modify(self):
        from musicautomate.core.config import SPOTIFY_SCOPE
        self.assertIn("user-follow-modify", SPOTIFY_SCOPE.split())
        self.assertIn("user-follow-read", SPOTIFY_SCOPE.split())


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class WatcherPageFollowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from musicautomate.core import artist_watch_status as mod
        mod.SESSION_UNFOLLOWED.clear()
        self.addCleanup(mod.SESSION_UNFOLLOWED.clear)
        from musicautomate.gui.pages.watcher_page import WatcherPage
        self.page = WatcherPage()
        self.addCleanup(self._dispose)
        self.page._populate_from_payload({
            "artists": [_status("Alpha", STATE_OK, 5, artist_id="abc"), _status("Beta", STATE_STALE, 300, artist_id="def")],
            "followed": "ok", "error": None, "settings": dict(SETTINGS), "tracker_start": START,
        })

    def _dispose(self):
        self.page.stop_workers()
        self.page.deleteLater()
        QApplication.processEvents()

    def _fg(self, row, col):
        return self.page._table.item(row, col).foreground().color().name()

    def test_menu_offers_unfollow_for_followed_and_follow_for_unfollowed(self):
        page = self.page
        key, s = page._status_at_row(0)
        menu = page._build_context_menu(key, s)
        labels = [a.text() for a in menu.actions() if a.text()]
        self.assertEqual(labels, ["Auf Spotify öffnen", "Artist entfolgen"])
        menu.deleteLater()
        page._statuses[key] = dataclasses_replace(s, followed=False)
        menu = page._build_context_menu(key, page._statuses[key])
        self.assertEqual([a.text() for a in menu.actions() if a.text()][-1], "Artist wieder folgen")
        menu.deleteLater()

    def test_unfollow_starts_worker_and_marks_row_grey_but_keeps_it(self):
        page = self.page
        from musicautomate.core import artist_watch_status as mod
        with mock.patch("musicautomate.gui.pages.watcher_page.ArtistFollowWorker") as W:
            W.return_value.isRunning.return_value = False
            page._set_follow(0, False)
            W.assert_called_once_with("abc", "Alpha", False)
            W.return_value.start.assert_called_once()
            mod.mark_unfollowed("abc", "Alpha")          # macht sonst der Worker
            page._on_follow_finished({"artist_id": "abc", "name": "Alpha", "follow": False})
        self.assertEqual(page._table.rowCount(), 2)
        row = page._table.row_for_key(0)
        self.assertIn("entfolgt", page._table.item(row, page.COL_ARTIST).text())
        self.assertEqual(self._fg(row, page.COL_ARTIST), "#8c8c8c")
        self.assertEqual(self._fg(row, page.COL_DAYS), "#8c8c8c")
        self.assertFalse(page._statuses[0].followed)
        self.assertIn("entfolgt", page._status.text())
        # Wieder folgen stellt die Zeile zurueck
        mod.mark_followed("abc")
        page._on_follow_finished({"artist_id": "abc", "name": "Alpha", "follow": True})
        self.assertEqual(page._table.item(row, page.COL_ARTIST).text(), "Alpha")
        self.assertNotEqual(self._fg(row, page.COL_ARTIST), "#8c8c8c")
        self.assertTrue(page._statuses[0].followed)

    def test_second_follow_action_is_refused_while_running(self):
        page = self.page
        with mock.patch("musicautomate.gui.pages.watcher_page.ArtistFollowWorker") as W:
            W.return_value.isRunning.return_value = True
            page._set_follow(0, False)
            page._set_follow(1, False)
            self.assertEqual(W.call_count, 1)
            key, s = page._status_at_row(1)
            menu = page._build_context_menu(key, s)
            self.assertFalse([a for a in menu.actions() if a.text()][-1].isEnabled())
            menu.deleteLater()

    def test_finish_after_reload_targets_artist_by_id_not_row(self):
        """Waehrend der Worker laeuft, wird die Tabelle neu geladen (andere
        Reihenfolge) — das Ergebnis muss trotzdem den richtigen Artist treffen."""
        page = self.page
        from musicautomate.core import artist_watch_status as mod
        page._populate_from_payload({
            "artists": [_status("Beta", STATE_STALE, 300, artist_id="def"), _status("Alpha", STATE_OK, 5, artist_id="abc")],
            "followed": "ok", "error": None, "settings": dict(SETTINGS), "tracker_start": START,
        })
        mod.mark_unfollowed("abc", "Alpha")
        page._on_follow_finished({"artist_id": "abc", "name": "Alpha", "follow": False})
        self.assertFalse(page._statuses[1].followed)   # Alpha
        self.assertTrue(page._statuses[0].followed)    # Beta unberuehrt
        row = page._table.row_for_key(1)
        self.assertIn("entfolgt", page._table.item(row, page.COL_ARTIST).text())
        self.assertEqual(page._chips[STATE_OK].text(), "0 OK")   # entfolgte zaehlen nicht mehr
        # Unbekannte ID (Artist nicht mehr in der Liste): nur Log/Status, kein Crash
        page._on_follow_finished({"artist_id": "nope", "name": "Nobody", "follow": False})
        self.assertIn("Nobody", page._status.text())

    def test_unknown_follow_state_is_neither_grey_nor_unfollowable(self):
        page = self.page
        page._populate_from_payload({
            "artists": [_status("Alpha", STATE_OK, 5, artist_id="abc", followed=False, follow_known=False)],
            "followed": FOLLOWED_LOGIN_REQUIRED, "error": None, "settings": dict(SETTINGS), "tracker_start": START,
        })
        self.assertEqual(page._table.item(0, page.COL_ARTIST).text(), "Alpha")
        self.assertNotEqual(self._fg(0, page.COL_ARTIST), "#8c8c8c")
        key, s = page._status_at_row(0)
        menu = page._build_context_menu(key, s)
        act = [a for a in menu.actions() if a.text()][-1]
        self.assertFalse(act.isEnabled())
        self.assertIn("unbekannt", act.text())
        menu.deleteLater()

    def test_follow_error_is_logged_red(self):
        logged = []
        self.page.log_signal.connect(lambda mod, msg, level, track: logged.append((msg, level)))
        self.page._on_follow_error("403")
        self.assertEqual(logged[-1][1], "alert")
        self.assertIn("403", self.page._status.text())

    def test_unfollowed_survives_reload_via_session_cache(self):
        """Reload nach dem Entfolgen: collect_statuses haengt den Artist aus
        dem Sitzungs-Cache wieder an, die Zeile bleibt grau."""
        from musicautomate.core import artist_watch_status as mod
        mod.mark_unfollowed("abc", "Alpha")
        statuses = collect_statuses([{"id": "def", "name": "Beta"}], _FakeTracker(), now=NOW, settings=SETTINGS)
        self.page._populate_from_payload({"artists": statuses, "followed": "ok", "error": None,
                                          "settings": dict(SETTINGS), "tracker_start": START})
        rows = {self.page._table.item(r, 0).text(): r for r in range(self.page._table.rowCount())}
        self.assertIn("Alpha  (entfolgt)", rows)
        self.assertEqual(self._fg(rows["Alpha  (entfolgt)"], 0), "#8c8c8c")


def dataclasses_replace(s, **kw):
    import dataclasses
    return dataclasses.replace(s, **kw)


# ---------------------------------------------------------------------------
# Registrierung
# ---------------------------------------------------------------------------

class RegistrationTests(unittest.TestCase):
    def test_page_spec_and_sections(self):
        from musicautomate.gui import main_window as mw
        from musicautomate.gui.icons import PAGE_ICONS
        from musicautomate.gui.widgets.beatport_widgets import MODULE_EYEBROWS
        self.assertEqual(mw._PAGE_SPECS[6][2], "WatcherPage")
        # Seit dem Modul Auto-Cue (29.11.2026): Auto-Cue 7, Einstellungen 8.
        self.assertEqual(mw._PAGE_SPECS[7][2], "AutoCuePage")
        self.assertEqual(mw._PAGE_SPECS[8][2], "SettingsPage")
        # Sidebar-Abschnitte entstehen seit 12.11.2026 aus der Modul-
        # Reihenfolge (sidebar_sections) statt aus einer festen Tabelle.
        sections = dict(mw.sidebar_sections(mw.module_indices(
            ["genre", "cover", "mp3gain", "export", "download", "finder", "watcher"])))
        self.assertIn(6, sections["SPOTIFY"])
        self.assertEqual(sections["EXPORT"], [2, 7])
        self.assertEqual(sections[None], [8])
        self.assertEqual(mw._PAGE_KEYS[6], "watcher")
        self.assertEqual(mw._PAGE_KEYS[7], "autocue")
        self.assertEqual(PAGE_ICONS[6], "eye")
        self.assertEqual(PAGE_ICONS[7], "map-pin")
        self.assertEqual(PAGE_ICONS[8], "settings")
        self.assertEqual(MODULE_EYEBROWS["Watcher"], "Spotify")
        self.assertEqual(MODULE_EYEBROWS["Auto-Cue"], "Export")
        self.assertEqual(sorted(PAGE_ICONS), list(range(len(mw._PAGE_SPECS))))

    def test_all_page_strings_have_english(self):
        import ast, re
        from musicautomate.core import i18n
        src = open(os.path.join(os.path.dirname(__file__), "..", "musicautomate", "gui", "pages", "watcher_page.py"), encoding="utf-8").read()
        keys = {ast.literal_eval(m.group(1)) for m in re.finditer(r'\bt\(\s*("(?:[^"\\]|\\.)*")\s*\)', src)}
        keys |= {"OK", "Gnade", "Kandidat", "Entfolgen?", "Nicht bewertet"}
        from musicautomate.gui.pages.watcher_page import LOGIN_HINT
        keys.add(LOGIN_HINT)
        missing = sorted(k for k in keys if k not in i18n._EN)
        self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
