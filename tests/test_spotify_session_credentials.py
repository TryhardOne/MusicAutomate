"""spotify_session: Client-ID/-Secret-Probleme klar melden (26.09.2026).

Bis dahin lief ein ueberschriebenes oder fehlendes Client-Secret als nackter
spotipy-Fehler "error: invalid_client, error_description: Invalid client secret"
durch alle Module — ohne Hinweis, dass die Einstellungen (Credential Manager)
der Ort zum Beheben sind. Ausserdem wurde der Platzhalter
'YOUR_SPOTIFY_CLIENT_SECRET' ungeprueft an Spotify geschickt.

Jetzt: make_spotify lehnt leere/Platzhalter-Credentials VOR jedem Netzzugriff
mit SpotifyCredentialsError ab (mit Nennung des Feldes) und uebersetzt
'invalid_client' in dieselbe verstaendliche Meldung — beim Bau des Clients
UND beim spaeteren Token-Refresh mitten im Lauf (der Token-Cache bleibt dabei
erhalten — es ist kein invalid_grant).

Locks: ein haengender Halter (abgebrochener Browser-Login, terminate()ter
Thread) kostet genau EINE Wartezeit — danach wird das Lock-Objekt ausgetauscht
(_acquire_shared_lock), eine Logzeile, alle weiteren Zugriffe laufen sofort.

Lauf: python -m pytest tests/test_spotify_session_credentials.py -q
"""

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from spotipy.oauth2 import SpotifyOauthError

from musicautomate.core import spotify_session
from musicautomate.core.reauth_logic import is_invalid_client, is_invalid_grant
from musicautomate.core.spotify_session import SpotifyCredentialsError, make_spotify

REDIRECT = "http://127.0.0.1:8888/callback"


class _CacheHandler:
    def __init__(self, token):
        self._token = token

    def get_cached_token(self):
        return self._token


class _Auth:
    def __init__(self, token=None, raise_exc=None, token_raise=None):
        self.cache_handler = _CacheHandler(token)
        self._raise = raise_exc
        self._token_raise = token_raise
        self.token_calls = 0

    def validate_token(self, token_info):
        if self._raise is not None:
            raise self._raise
        return token_info

    def get_access_token(self, *args, **kwargs):
        self.token_calls += 1
        if self._token_raise is not None:
            raise self._token_raise
        return {"access_token": "ok"}


class _Build:
    def __init__(self, auth):
        self._auth = auth
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return self._auth


def _invalid_client():
    return SpotifyOauthError("error: invalid_client, error_description: Invalid client secret",
                             error="invalid_client", error_description="Invalid client secret")


class IsInvalidClientTests(unittest.TestCase):
    def test_erkennung(self):
        self.assertTrue(is_invalid_client(_invalid_client()))
        self.assertTrue(is_invalid_client(SpotifyOauthError("... invalid_client ...")))
        self.assertFalse(is_invalid_client(SpotifyOauthError("x", error="invalid_grant")))
        self.assertFalse(is_invalid_client(RuntimeError("invalid_client")))
        self.assertFalse(is_invalid_grant(_invalid_client()))


class _SessionCase(unittest.TestCase):
    def setUp(self):
        fd, name = tempfile.mkstemp(prefix="ma_spotify_cache_")
        os.close(fd)
        self.cache = Path(name)
        self.cache.write_text("dummy-token-cache", encoding="utf-8")
        self.addCleanup(lambda: self.cache.exists() and self.cache.unlink())
        self.logs = []

    def _call(self, client_id, client_secret, build):
        return make_spotify(client_id, client_secret, REDIRECT, open_browser=False,
                            log=self.logs.append, cache_path=self.cache, _build_auth=build)

    def _lock_logs(self):
        return [line for line in self.logs if "Lock" in line]


class CredentialsErrorTests(_SessionCase):
    def test_invalid_client_wird_zur_klaren_meldung_cache_bleibt(self):
        build = _Build(_Auth(token={"refresh_token": "r"}, raise_exc=_invalid_client()))
        with self.assertRaises(SpotifyCredentialsError) as cm:
            self._call("a" * 32, "b" * 32, build)
        msg = str(cm.exception)
        self.assertIn("Client", msg)
        self.assertIn("Einstellungen", msg)
        self.assertIn("Invalid client secret", msg, "Originalgrund bleibt sichtbar")
        self.assertTrue(self.cache.exists(), "invalid_client ist kein invalid_grant: Cache behalten")
        self.assertEqual(build.calls, 1)

    def test_invalid_client_beim_token_refresh_im_lauf(self):
        # Token beim Bau noch gueltig (kein Netz), erst der Refresh nach ~1 h
        # schlaegt fehl — ebenfalls mit Hinweis statt nacktem spotipy-Fehler.
        auth = _Auth(token={"access_token": "ok"}, token_raise=_invalid_client())
        sp = self._call("a" * 32, "b" * 32, _Build(auth))
        with self.assertRaises(SpotifyCredentialsError) as cm:
            sp.auth_manager.get_access_token()
        self.assertIn("Einstellungen", str(cm.exception))
        self.assertEqual(auth.token_calls, 1)

    def test_andere_token_fehler_unveraendert_und_lock_wieder_frei(self):
        auth = _Auth(token=None, token_raise=SpotifyOauthError("hiccup", error="server_error"))
        sp = self._call("a" * 32, "b" * 32, _Build(auth))
        with self.assertRaises(SpotifyOauthError) as cm:
            sp.auth_manager.get_access_token()
        self.assertNotIsInstance(cm.exception, SpotifyCredentialsError)
        self.assertTrue(spotify_session._TOKEN_LOCK.acquire(blocking=False), "Token-Lock nicht freigegeben")
        spotify_session._TOKEN_LOCK.release()

    def test_platzhalter_oder_leer_wird_vor_dem_netz_abgelehnt_und_nennt_das_feld(self):
        cases = (("YOUR_SPOTIFY_CLIENT_ID", "b" * 32, "Client-ID"),
                 ("a" * 32, "YOUR_SPOTIFY_CLIENT_SECRET", "Client Secret"),
                 ("", "b" * 32, "Client-ID"),
                 ("a" * 32, None, "Client Secret"),
                 ("a" * 32, "   ", "Client Secret"))
        for cid, sec, field in cases:
            build = _Build(_Auth(token=None))
            with self.assertRaises(SpotifyCredentialsError, msg=(cid, sec)) as cm:
                self._call(cid, sec, build)
            self.assertIn(field, str(cm.exception))
            self.assertEqual(build.calls, 0, "kein Auth-Manager, kein Netz")
        self.assertTrue(self.cache.exists())

    def test_echte_credentials_laufen_durch(self):
        build = _Build(_Auth(token=None))
        self._call("a" * 32, "b" * 32, build)
        self.assertEqual(build.calls, 1)

    def test_andere_oauth_fehler_unveraendert(self):
        build = _Build(_Auth(token={"refresh_token": "r"},
                             raise_exc=SpotifyOauthError("hiccup", error="server_error")))
        with self.assertRaises(SpotifyOauthError) as cm:
            self._call("a" * 32, "b" * 32, build)
        self.assertNotIsInstance(cm.exception, SpotifyCredentialsError)

    def test_default_build_setzt_requests_timeout(self):
        with mock.patch.object(spotify_session, "SpotifyOAuth") as oauth:
            oauth.return_value = _Auth(token=None)
            make_spotify("a" * 32, "b" * 32, REDIRECT, open_browser=False, cache_path=self.cache)
        self.assertEqual(oauth.call_args.kwargs.get("requests_timeout"), 15)


class StuckLockTests(_SessionCase):
    """Ein haengender Halter kostet nur EINE Wartezeit und EINE Logzeile."""

    def test_token_lock_wird_nach_timeout_ausgetauscht(self):
        auth = _Auth(token=None)
        sp = self._call("a" * 32, "b" * 32, _Build(auth))
        stuck = spotify_session._TOKEN_LOCK
        stuck.acquire()
        try:
            with mock.patch.object(spotify_session, "_LOCK_TIMEOUT_S", 0.05):
                t0 = time.perf_counter()
                self.assertEqual(sp.auth_manager.get_access_token(), {"access_token": "ok"})
                first = time.perf_counter() - t0
                t0 = time.perf_counter()
                sp.auth_manager.get_access_token()
                second = time.perf_counter() - t0
        finally:
            stuck.release()
        self.assertGreaterEqual(first, 0.04, "erster Zugriff wartet das Timeout ab")
        self.assertLess(second, 0.04, "zweiter Zugriff darf nicht erneut warten")
        self.assertEqual(len(self._lock_logs()), 1, "genau eine Logzeile pro haengendem Halter")
        self.assertIsNot(spotify_session._TOKEN_LOCK, stuck, "Lock-Objekt muss ausgetauscht sein")
        self.assertTrue(spotify_session._TOKEN_LOCK.acquire(blocking=False), "neues Lock muss frei sein")
        spotify_session._TOKEN_LOCK.release()

    def test_session_lock_wird_nach_timeout_ausgetauscht(self):
        stuck = spotify_session._LOCK
        stuck.acquire()
        try:
            with mock.patch.object(spotify_session, "_LOCK_TIMEOUT_S", 0.05):
                t0 = time.perf_counter()
                self._call("a" * 32, "b" * 32, _Build(_Auth(token=None)))
                first = time.perf_counter() - t0
                t0 = time.perf_counter()
                self._call("a" * 32, "b" * 32, _Build(_Auth(token=None)))
                second = time.perf_counter() - t0
        finally:
            stuck.release()
        self.assertGreaterEqual(first, 0.04)
        self.assertLess(second, 0.04)
        self.assertEqual(len(self._lock_logs()), 1)
        self.assertIsNot(spotify_session._LOCK, stuck)


if __name__ == "__main__":
    import sys
    import pytest
    sys.exit(pytest.main([__file__, "-q"]))
