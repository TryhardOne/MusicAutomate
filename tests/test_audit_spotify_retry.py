"""Audit 30.11.2026, core/spotify_session.py:378: der Spotify-Client
folgte Retry-After bis 6 h je Versuch (urllib3-Deckel 21600 s, 3 Versuche).
Ein 429 mit stundenlanger Sperre liess Finder-Worker unsichtbar schlafen, teils
unter dem Playlist-Lock, und Stop weckte sie nicht.

Erwartung: make_spotify uebergibt eine Session, deren Retry Retry-After auf
SPOTIFY_RETRY_AFTER_MAX_S deckelt; kurze 429-/5xx-Wiederholungen bleiben.
Kein Netz: geprueft wird die Retry-Konfiguration und ihr Schlaf-Wert.
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from unittest import mock

import requests

from musicautomate.core import spotify_session as ss

HEX = "0123456789abcdef0123456789abcdef"


class _CacheHandler:
    def get_cached_token(self):
        return {"access_token": "x", "refresh_token": "r", "expires_at": 9999999999, "scope": ss.SPOTIFY_SCOPE}


class _Auth:
    def __init__(self):
        self.cache_handler = _CacheHandler()

    def validate_token(self, token_info):
        return token_info


class _Resp:
    def __init__(self, status, retry_after):
        self.status = status
        self.headers = {"Retry-After": retry_after}


def _client_kwargs():
    with tempfile.TemporaryDirectory() as tmp, \
         mock.patch.object(ss.spotipy, "Spotify") as sp_cls:
        ss.make_spotify(HEX, HEX, "http://127.0.0.1:8888/callback",
                        open_browser=False, cache_path=os.path.join(tmp, "c"),
                        _build_auth=_Auth)
    return sp_cls.call_args.kwargs


def _retry_of(session):
    return session.get_adapter("https://api.spotify.com/v1/search").max_retries


class TestRetryAfterGedeckelt(unittest.TestCase):
    def test_session_mit_gedeckeltem_retry_after(self):
        kwargs = _client_kwargs()
        session = kwargs.get("requests_session")
        self.assertIsInstance(session, requests.Session)
        retry = _retry_of(session)
        self.assertLessEqual(ss.SPOTIFY_RETRY_AFTER_MAX_S, 60)
        # Stundenlange Sperre: geschlafen wird hoechstens der Deckel.
        for header in ("80000", "21600", "3600"):
            with self.subTest(header=header):
                self.assertLessEqual(retry.get_retry_after(_Resp(429, header)),
                                     ss.SPOTIFY_RETRY_AFTER_MAX_S)
        self.assertEqual(retry.get_retry_after(_Resp(429, "5")), 5)
        with mock.patch("time.sleep") as sleep:
            retry.sleep_for_retry(_Resp(429, "80000"))
        self.assertLessEqual(sleep.call_args.args[0], ss.SPOTIFY_RETRY_AFTER_MAX_S)

    def test_waechter_kurze_wiederholungen_bleiben(self):
        kwargs = _client_kwargs()
        self.assertEqual(kwargs.get("requests_timeout"), ss.SPOTIFY_REQUEST_TIMEOUT_S)
        retry = _retry_of(kwargs["requests_session"])
        self.assertEqual(retry.total, 3)
        self.assertEqual(retry.status, 3)
        for code in (429, 500, 502, 503, 504):
            self.assertIn(code, retry.status_forcelist)
        self.assertTrue(retry.is_retry("GET", 503))
        # Wie spotipy: Read-Timeouts werden nicht wiederholt.
        self.assertFalse(retry.read)


if __name__ == "__main__":
    unittest.main()
