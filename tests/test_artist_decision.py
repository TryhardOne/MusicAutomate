"""Artist-Watcher: Entscheidung und Lauf (Stand 08.11.2026).

Regel: Artist ohne Treffer >= stale_days -> EINMAL Gnade (Uhr-Reset), danach
wieder >= stale_days -> Vorschlag zum Entfolgen ("stale"). Nie getroffene
Artists sind nicht bewertbar ("unrated") — kein tracker_start-Ersatzanker
mehr (der liess am 08.11.2026 260 nie getroffene Artists auf einmal kippen).
Keine Release-Zaehlung vor der Gnade mehr.

Der Lauf (FollowedArtistsCheck.run) loggt nur Zusammenfassungen — keine
Zeile pro stale Artist in der Konsole.
"""

import unittest
from datetime import datetime, timedelta
from unittest import mock

from musicautomate.core.followed_artists_check import (
    VERDICT_GRACE, VERDICT_OK, VERDICT_STALE, VERDICT_UNRATED,
    FollowedArtistsCheck, decide_artist,
)


NOW = datetime(2026, 11, 8, 12, 0, 0)


def _decide(last_seen=None, grace_count=0, grace_granted_at=None, stale_days=180, grace_max=1):
    return decide_artist(
        last_seen=last_seen, grace_count=grace_count, grace_granted_at=grace_granted_at,
        now=NOW, stale_days=stale_days, grace_max=grace_max,
    )


class DecideArtistTests(unittest.TestCase):
    def test_recent_hit_is_ok(self):
        d = _decide(last_seen=NOW - timedelta(days=10))
        self.assertEqual((d.verdict, d.days_silent, d.new_grace_count), (VERDICT_OK, 10, 0))

    def test_never_seen_is_unrated_whatever_the_age(self):
        d = _decide(last_seen=None)
        self.assertEqual((d.verdict, d.days_silent), (VERDICT_UNRATED, 0))
        # auch mit Alt-Gnade bleibt er unbewertbar
        d = _decide(last_seen=None, grace_count=1, grace_granted_at=NOW - timedelta(days=400))
        self.assertEqual(d.verdict, VERDICT_UNRATED)

    def test_first_time_over_threshold_grants_grace_unconditionally(self):
        d = _decide(last_seen=NOW - timedelta(days=200))
        self.assertEqual((d.verdict, d.days_silent, d.new_grace_count), (VERDICT_GRACE, 200, 1))

    def test_exactly_at_threshold_counts_as_over(self):
        self.assertEqual(_decide(last_seen=NOW - timedelta(days=180)).verdict, VERDICT_GRACE)
        self.assertEqual(_decide(last_seen=NOW - timedelta(days=179, hours=23)).verdict, VERDICT_OK)

    def test_grace_window_protects_until_threshold_again(self):
        d = _decide(last_seen=NOW - timedelta(days=500), grace_count=1,
                    grace_granted_at=NOW - timedelta(days=100))
        self.assertEqual((d.verdict, d.days_silent), (VERDICT_OK, 100))

    def test_threshold_again_after_grace_suggests_unfollow(self):
        d = _decide(last_seen=NOW - timedelta(days=500), grace_count=1,
                    grace_granted_at=NOW - timedelta(days=180))
        self.assertEqual((d.verdict, d.days_silent, d.new_grace_count), (VERDICT_STALE, 180, 1))

    def test_hit_after_grace_wins(self):
        # record() loescht die Gnade; falls doch eine aeltere da ist, zaehlt der juengere Treffer
        d = _decide(last_seen=NOW - timedelta(days=5), grace_count=1,
                    grace_granted_at=NOW - timedelta(days=300))
        self.assertEqual((d.verdict, d.days_silent), (VERDICT_OK, 5))

    def test_grace_max_zero_flags_immediately(self):
        self.assertEqual(_decide(last_seen=NOW - timedelta(days=200), grace_max=0).verdict, VERDICT_STALE)


class _Tracker:
    def __init__(self, seen=None, grace=None):
        self.seen = seen or {}
        self.grace = dict(grace or {})
        self.granted, self.cleared = [], []

    def reload(self):
        self.reloads = getattr(self, "reloads", 0) + 1

    def get_last_seen(self, aid, name=None):
        return self.seen.get(aid)

    def get_grace(self, aid, name=None):
        return self.grace.get(aid, (0, None))

    def grant_grace(self, aid, name=None):
        self.granted.append(aid)

    def clear_grace(self, aid, name=None):
        self.cleared.append(aid)


class RunTests(unittest.TestCase):
    def _run(self, artists, tracker):
        logs, alerts = [], []
        with mock.patch("musicautomate.core.followed_artists_check.Config") as cfg, \
             mock.patch("musicautomate.core.followed_artists_check.ArtistActivityTracker", return_value=tracker), \
             mock.patch("musicautomate.core.followed_artists_check.datetime") as dt, \
             mock.patch("musicautomate.core.artist_watch_status.save_followed_cache"):
            values = {"spotify_client_id": "x" * 32, "spotify_client_secret": "s",
                      "spotify_redirect_uri": "http://127.0.0.1:8888/callback"}
            cfg.return_value.__getitem__.side_effect = values.__getitem__
            cfg.return_value.get.side_effect = lambda k, d=None: {"artist_stale_days": 180, "artist_grace_max": 1}.get(k, d)
            dt.now.return_value = NOW
            check = FollowedArtistsCheck(log=logs.append, alert_log=alerts.append)
            with mock.patch.object(check, "_create_spotify"), \
                 mock.patch.object(check, "_fetch_followed_artists", return_value=artists):
                result = check.run()
        return result, logs, alerts

    def test_mixed_run_counts_and_logs_only_summaries(self):
        artists = [{"id": i, "name": n} for i, n in
                   (("ok", "Fresh"), ("new", "Never"), ("g", "SilentOnce"), ("s", "SilentTwice"), ("s2", "SilentTwice2"))]
        tracker = _Tracker(
            seen={"ok": NOW - timedelta(days=3), "g": NOW - timedelta(days=200),
                  "s": NOW - timedelta(days=500), "s2": NOW - timedelta(days=600)},
            grace={"s": (1, NOW - timedelta(days=190)), "s2": (1, NOW - timedelta(days=181))},
        )
        result, logs, alerts = self._run(artists, tracker)
        self.assertEqual((result["total"], result["stale"], result["graced"], result["never_seen"]), (5, 2, 1, 1))
        self.assertEqual(tracker.granted, ["g"])
        self.assertEqual(tracker.reloads, 1)   # Treffer der anderen Rechner frisch gelesen
        # genau EIN roter Hinweis, ohne Artist-Namen
        self.assertEqual(len(alerts), 1)
        self.assertIn("2 Artist(s)", alerts[0])
        self.assertIn("entfolgen", alerts[0])
        self.assertNotIn("SilentTwice", " ".join(alerts + logs))
        # Gnaden-Vergabe ist als Spur im normalen Log
        self.assertTrue(any("SilentOnce" in m and "Gnade" in m for m in logs))

    def test_never_seen_artist_with_legacy_grace_is_cleaned_not_flagged(self):
        tracker = _Tracker(grace={"new": (1, NOW - timedelta(days=1))})
        result, logs, alerts = self._run([{"id": "new", "name": "Never"}], tracker)
        self.assertEqual((result["stale"], result["graced"], result["never_seen"]), (0, 0, 1))
        self.assertEqual(tracker.cleared, ["new"])
        self.assertEqual(alerts, [])
        self.assertTrue(any("nicht bewertet" in m for m in logs))

    def test_cancel_keeps_counts_and_marks_aborted(self):
        tracker = _Tracker()
        logs = []
        with mock.patch("musicautomate.core.followed_artists_check.Config") as cfg, \
             mock.patch("musicautomate.core.followed_artists_check.ArtistActivityTracker", return_value=tracker), \
             mock.patch("musicautomate.core.artist_watch_status.save_followed_cache"):
            cfg.return_value.__getitem__.return_value = "x" * 32
            cfg.return_value.get.side_effect = lambda k, d=None: d
            check = FollowedArtistsCheck(log=logs.append)
            with mock.patch.object(check, "_create_spotify"), \
                 mock.patch.object(check, "_fetch_followed_artists", return_value=[{"id": "a", "name": "A"}]):
                result = check.run(cancel_check=lambda: True)
        self.assertTrue(result["aborted"])
        self.assertEqual(tracker.granted, [])


if __name__ == "__main__":
    unittest.main()
