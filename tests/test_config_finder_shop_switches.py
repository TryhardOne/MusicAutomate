"""Config: Shops im Extended Finder einzeln schaltbar (25.10.2026).

Der alte Sammelschalter finder_shops_active (Bandcamp+Hardtunes+Blackreaper)
wird beim Laden in die drei Einzelschalter ueberfuehrt und entfernt; frische
Configs haben alle drei an.
"""

import json
import pathlib
import tempfile
import unittest
from unittest import mock

from musicautomate.core import config as config_mod

SHOP_KEYS = ("finder_bandcamp_active", "finder_hardtunes_active", "finder_blackreaper_active")


class _Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cfg_file = pathlib.Path(self._tmp.name) / "config.json"
        for p in (mock.patch.object(config_mod, "CONFIG_FILE", self.cfg_file),
                  mock.patch.object(config_mod.Config, "_instance", None),
                  mock.patch.object(config_mod.Config, "_data", {})):
            p.start()
            self.addCleanup(p.stop)

    def _write(self, data):
        self.cfg_file.write_text(json.dumps(data), encoding="utf-8")

    def _on_disk(self):
        return json.loads(self.cfg_file.read_text(encoding="utf-8"))


class FinderShopSwitchMigrationTests(_Base):
    def test_defaults_all_on(self):
        for key in SHOP_KEYS:
            self.assertIs(config_mod.DEFAULTS[key], True, key)
        self.assertNotIn("finder_shops_active", config_mod.DEFAULTS)
        cfg = config_mod.Config()
        for key in SHOP_KEYS:
            self.assertIs(cfg.get(key), True, key)

    def test_legacy_false_carries_over_to_all_three_and_is_removed(self):
        self._write({"finder_shops_active": False})
        cfg = config_mod.Config()
        for key in SHOP_KEYS:
            self.assertIs(cfg.get(key), False, key)
        self.assertNotIn("finder_shops_active", cfg._data)
        on_disk = self._on_disk()
        self.assertNotIn("finder_shops_active", on_disk)
        for key in SHOP_KEYS:
            self.assertIs(on_disk[key], False, key)

    def test_legacy_true_does_not_override_already_set_single_switch(self):
        self._write({"finder_shops_active": True, "finder_hardtunes_active": False})
        cfg = config_mod.Config()
        self.assertIs(cfg.get("finder_hardtunes_active"), False)
        self.assertIs(cfg.get("finder_bandcamp_active"), True)
        self.assertIs(cfg.get("finder_blackreaper_active"), True)
        self.assertNotIn("finder_shops_active", self._on_disk())

    def test_no_legacy_key_is_a_noop(self):
        self._write({"finder_bandcamp_active": False})
        cfg = config_mod.Config()
        self.assertIs(cfg.get("finder_bandcamp_active"), False)
        self.assertIs(cfg.get("finder_hardtunes_active"), True)


if __name__ == "__main__":
    unittest.main()
