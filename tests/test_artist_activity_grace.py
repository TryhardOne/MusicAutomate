"""Grace persistence + revive behaviour of ArtistActivityTracker.

The tracker is a process singleton bound to ARTIST_ACTIVITY_FILE; we redirect
that module global to a temp file and reset the singleton per test so nothing
touches the real %APPDATA% state. MUSICAUTOMATE_ACTIVITY_DIR=off keeps the
shared store (<music_dir>/.musicautomate) out of it even when this module runs
without the pytest conftest.

Since 08.11.2026 a grace only counts while it is deserved against the merged
history: the newest hit lies at least artist_stale_days before granted_at.
"""

import os
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

os.environ.setdefault("MUSICAUTOMATE_ACTIVITY_DIR", "off")

from musicautomate.core import artist_activity
from musicautomate.core.artist_activity import ArtistActivityTracker

OLD = datetime.now() - timedelta(days=400)


class GracePersistenceTests(unittest.TestCase):
    def setUp(self):
        fd, name = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        os.unlink(name)  # start clean; the tracker recreates it
        self._path = name
        self._orig_path = artist_activity.ARTIST_ACTIVITY_FILE
        artist_activity.ARTIST_ACTIVITY_FILE = Path(name)
        env = mock.patch.dict(os.environ, {artist_activity.ACTIVITY_DIR_ENV: "off"})
        env.start()
        self.addCleanup(env.stop)
        ArtistActivityTracker._instance = None

    def tearDown(self):
        artist_activity.ARTIST_ACTIVITY_FILE = self._orig_path
        ArtistActivityTracker._instance = None
        try:
            os.unlink(self._path)
        except OSError:
            pass

    def _silent_tracker(self, artist_id="a", name="A"):
        tracker = ArtistActivityTracker()
        tracker.record([{"id": artist_id, "name": name}], source="zotify", when=OLD)
        return tracker

    def test_unknown_artist_has_zero_grace(self):
        tracker = ArtistActivityTracker()
        count, granted = tracker.get_grace("nope")
        self.assertEqual(count, 0)
        self.assertIsNone(granted)

    def test_grant_and_read_grace_roundtrip(self):
        tracker = self._silent_tracker("artist1", "Artist One")
        tracker.grant_grace("artist1", "Artist One")
        count, granted = tracker.get_grace("artist1")
        self.assertEqual(count, 1)
        self.assertIsInstance(granted, datetime)

    def test_grant_increments_count(self):
        tracker = self._silent_tracker()
        tracker.grant_grace("a", "A")
        tracker.grant_grace("a", "A")
        count, _ = tracker.get_grace("a")
        self.assertEqual(count, 2)

    def test_grace_without_any_hit_is_not_deserved(self):
        tracker = ArtistActivityTracker()
        tracker.grant_grace("a", "A")
        self.assertEqual(tracker.get_grace("a"), (0, None))

    def test_grace_after_a_recent_hit_is_not_deserved(self):
        tracker = ArtistActivityTracker()
        tracker.record([{"id": "a", "name": "A"}], source="zotify",
                       when=datetime.now() - timedelta(days=30))
        tracker.grant_grace("a", "A")
        self.assertEqual(tracker.get_grace("a"), (0, None))

    def test_record_activity_revives_artist_and_clears_grace(self):
        tracker = self._silent_tracker()
        tracker.grant_grace("a", "A")
        tracker.record([{"id": "a", "name": "A"}], source="zotify")
        count, granted = tracker.get_grace("a")
        self.assertEqual(count, 0)
        self.assertIsNone(granted)

    def test_grace_key_matches_record_key_for_nameless_artist(self):
        # artists without an id are keyed by normalized name in record();
        # grace must use the SAME key so a later activity revive clears it.
        tracker = ArtistActivityTracker()
        tracker.record([{"name": "No Id Artist"}], source="finder", when=OLD)
        tracker.grant_grace(None, "No Id Artist")
        self.assertEqual(tracker.get_grace(None, "No Id Artist")[0], 1)
        tracker.record([{"name": "No Id Artist"}], source="finder")
        count, _ = tracker.get_grace(None, "No Id Artist")
        self.assertEqual(count, 0)

    def test_grace_survives_reload_from_disk(self):
        tracker = self._silent_tracker()
        tracker.grant_grace("a", "A")
        ArtistActivityTracker._instance = None  # simulate a fresh process
        reopened = ArtistActivityTracker()
        count, _ = reopened.get_grace("a")
        self.assertEqual(count, 1)


if __name__ == "__main__":
    unittest.main()
