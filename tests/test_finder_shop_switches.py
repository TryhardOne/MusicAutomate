"""ExtendedFinder: Bandcamp, Hardtunes und Blackreaper einzeln schaltbar
(finder_<shop>_active, 25.10.2026). _shop_search fragt nur die aktivierten
Shops; sind alle aus, entfaellt der Shop-Schritt in _process_track.
"""

import unittest
from unittest import mock

from musicautomate.core import extended_finder as ef_mod
from musicautomate.core.extended_finder import ExtendedFinder


class _FakeCfg:
    def __init__(self, extra=None):
        self._d = {
            "playlist_url": "https://open.spotify.com/playlist/x",
            "spotify_client_id": "id", "spotify_client_secret": "sec",
            "spotify_redirect_uri": "http://127.0.0.1:8888/callback",
            "finder_spotify_active": False, "finder_soundcloud_active": False,
            "finder_hypeddit_active": False, "finder_beatport_active": False,
            "library_dedup_enabled": False, "finder_max_workers": 1,
        }
        self._d.update(extra or {})

    def __getitem__(self, key):
        return self._d.get(key, "")

    def get(self, key, default=None):
        return self._d.get(key, default)


class _Stub:
    instances: list = []
    result = None

    def __init__(self, log=None, **_kw):
        type(self).instances.append(self)
        self.errored = False
        self.not_longer_len = None

    def find_upgrade(self, *_a, **_k):
        return self.result


class _BC(_Stub):
    instances = []


class _HT(_Stub):
    instances = []


class _BR(_Stub):
    instances = []


def _finder(**flags):
    with mock.patch.object(ef_mod, "Config", return_value=_FakeCfg(flags)):
        return ExtendedFinder()


class ShopSwitchTests(unittest.TestCase):
    def setUp(self):
        for cls in (_BC, _HT, _BR):
            cls.instances = []
            cls.result = None
        for p in (mock.patch.object(ef_mod, "BandcampSearch", _BC),
                  mock.patch.object(ef_mod, "HardtunesSearch", _HT),
                  mock.patch.object(ef_mod, "BlackreaperSearch", _BR),
                  mock.patch.object(ef_mod.webbrowser, "open", lambda *a, **k: None)):
            p.start()
            self.addCleanup(p.stop)

    @staticmethod
    def _counts():
        return len(_BC.instances), len(_HT.instances), len(_BR.instances)

    def _search(self, f, near_misses=None):
        return f._shop_search("Title", "Artist", 120, "[1/1]",
                              [] if near_misses is None else near_misses, "Artist - Title")

    def test_only_enabled_shops_are_searched(self):
        f = _finder(finder_bandcamp_active=False, finder_hardtunes_active=True,
                    finder_blackreaper_active=False)
        self.assertEqual(self._search(f), (False, False))
        self.assertEqual(self._counts(), (0, 1, 0))

    def test_all_disabled_skips_shop_step_entirely(self):
        f = _finder(finder_bandcamp_active=False, finder_hardtunes_active=False,
                    finder_blackreaper_active=False)
        self.assertFalse(f._any_shop_active())
        self.assertEqual(self._search(f), (False, False))
        self.assertEqual(self._counts(), (0, 0, 0))

    def test_defaults_all_on(self):
        f = _finder()  # Keys fehlen -> Defaults (alle an)
        self.assertTrue(f._any_shop_active())
        self.assertEqual(self._search(f), (False, False))
        self.assertEqual(self._counts(), (1, 1, 1))

    def test_legacy_collective_key_is_not_consulted(self):
        f = _finder(finder_shops_active=False)
        self.assertTrue(f._any_shop_active())
        self._search(f)
        self.assertEqual(self._counts(), (1, 1, 1))

    def test_hit_in_enabled_shop_stops_search_and_saves(self):
        f = _finder(finder_bandcamp_active=False)
        _HT.result = ("https://www.hardtunes.com/x", 139)
        saved = []
        f._save_result = lambda *a, **k: saved.append(a)
        self.assertEqual(self._search(f), (True, False))
        self.assertEqual(self._counts(), (0, 1, 0))
        self.assertEqual(saved[0][0], "https://www.hardtunes.com/x")

    def test_disabled_shop_contributes_neither_near_miss_nor_error(self):
        f = _finder(finder_bandcamp_active=False, finder_blackreaper_active=False)
        near = []
        self.assertEqual(self._search(f, near), (False, False))
        self.assertEqual(near, [])


if __name__ == "__main__":
    unittest.main()
