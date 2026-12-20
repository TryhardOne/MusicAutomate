"""Beatport: 404/410 auf /catalog/releases/{id}/tracks/ heisst "Release weg,
keine Tracks" — kein transienter Fehler (13.10.2026).

_fetch_release_tracks gab fuer JEDEN Nicht-200-Status None zurueck, und
find_upgrade wertete None als errored: der Track galt als "Unvollständig",
kam nie in die Skip-Liste und lief jeden Lauf erneut durch alle Shops.
401 (nach Token-Refresh), 429, 5xx und Exceptions bleiben errored.
"""

import unittest
from unittest import mock

import requests

from musicautomate.shops import beatport as bp_mod
from musicautomate.shops.beatport import BeatportSearch

RELEASE = {"release_id": 4711, "name": "Paranoia EP", "release_date": "2023-10-31",
           "artists": [{"artist_name": "MBK"}]}


class _Auth:
    def get_access_token(self):
        return "tok"

    def invalidate(self):
        pass


def _resp(status, payload=None):
    fake = mock.Mock(status_code=status, text="")
    fake.json.return_value = payload if payload is not None else {}
    return fake


def _find(**get_mock):
    bp = BeatportSearch(log=lambda _m: None, auth=_Auth())
    with mock.patch.object(bp, "_search", return_value=[]), \
         mock.patch.object(bp, "_search_releases", return_value=[RELEASE]), \
         mock.patch.object(bp_mod.requests, "get", **get_mock):
        result = bp.find_upgrade("MBK", "Paranoia", 200)
    return bp, result


class TestFetchReleaseTracks(unittest.TestCase):
    def _fetch(self, **get_mock):
        bp = BeatportSearch(log=lambda _m: None, auth=_Auth())
        with mock.patch.object(bp_mod.requests, "get", **get_mock):
            return bp._fetch_release_tracks(4711)

    def test_404_ist_leeres_release(self):
        self.assertEqual(self._fetch(return_value=_resp(404)), [])

    def test_410_ist_leeres_release(self):
        self.assertEqual(self._fetch(return_value=_resp(410)), [])

    def test_503_ist_fehler(self):
        self.assertIsNone(self._fetch(return_value=_resp(503)))

    def test_429_ist_fehler(self):
        self.assertIsNone(self._fetch(return_value=_resp(429)))

    def test_401_nach_refresh_ist_fehler(self):
        self.assertIsNone(self._fetch(return_value=_resp(401)))

    def test_verbindungsfehler_ist_fehler(self):
        self.assertIsNone(self._fetch(side_effect=requests.ConnectionError("weg")))


class TestFindUpgradeReleaseGone(unittest.TestCase):
    def test_404_release_ist_kein_transienter_fehler(self):
        bp, result = _find(return_value=_resp(404))
        self.assertIsNone(result)
        self.assertFalse(bp.errored, "404 = Release weg, Suche vollstaendig")

    def test_503_release_bleibt_transient(self):
        bp, result = _find(return_value=_resp(503))
        self.assertIsNone(result)
        self.assertTrue(bp.errored)

    def test_verbindungsfehler_bleibt_transient(self):
        bp, result = _find(side_effect=requests.ConnectionError("weg"))
        self.assertIsNone(result)
        self.assertTrue(bp.errored)


if __name__ == "__main__":
    unittest.main()
