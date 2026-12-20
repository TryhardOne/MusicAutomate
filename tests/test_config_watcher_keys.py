"""Config: Watcher-Keys ohne Funktion werden beim Laden entfernt (08.11.2026).

artist_watcher_active (Watcher-Nachlauf nach dem Export), artist_grace_enabled
und artist_min_release_tracks (Release-Zaehlung vor der Gnade) sind entfallen.
artist_stale_days und artist_grace_max bleiben.
"""

import json
import pathlib
import tempfile
import unittest
from unittest import mock

from musicautomate.core import config as config_mod

OBSOLETE = ("artist_watcher_active", "artist_grace_enabled", "artist_min_release_tracks")


class WatcherKeyCleanupTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cfg_file = pathlib.Path(self._tmp.name) / "config.json"
        for p in (mock.patch.object(config_mod, "CONFIG_FILE", self.cfg_file),
                  mock.patch.object(config_mod.Config, "_instance", None),
                  mock.patch.object(config_mod.Config, "_data", {})):
            p.start()
            self.addCleanup(p.stop)

    def test_defaults_have_no_obsolete_keys(self):
        for key in OBSOLETE:
            self.assertNotIn(key, config_mod.DEFAULTS)
        self.assertEqual(config_mod.DEFAULTS["artist_stale_days"], 180)
        self.assertEqual(config_mod.DEFAULTS["artist_grace_max"], 1)

    def test_obsolete_keys_are_removed_on_load_and_threshold_kept(self):
        self.cfg_file.write_text(json.dumps({
            "artist_watcher_active": True, "artist_grace_enabled": False,
            "artist_min_release_tracks": 2, "artist_stale_days": 90,
        }), encoding="utf-8")
        cfg = config_mod.Config()
        on_disk = json.loads(self.cfg_file.read_text(encoding="utf-8"))
        for key in OBSOLETE:
            self.assertNotIn(key, cfg._data)
            self.assertNotIn(key, on_disk)
        self.assertEqual(cfg.get("artist_stale_days"), 90)


if __name__ == "__main__":
    unittest.main()
