"""spotify_session.make_spotify — zentraler OAuth-Helfer mit invalid_grant-Handling.

Testet die reine Entscheidungslogik (Cache vorhanden? gueltig? invalid_grant?)
ohne Netz, Browser oder echten Token-Cache: die OAuth-Manager-Erzeugung wird
ueber _build_auth injiziert, der Cache-Pfad ist eine Wegwerf-Tempdatei.
"""

import socket
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from spotipy.oauth2 import SpotifyOauthError

from musicautomate.core import spotify_session
from musicautomate.core.spotify_session import make_spotify, discard_cache, request_auth_code


class FakeCacheHandler:
    def __init__(self, token):
        self._token = token

    def get_cached_token(self):
        return self._token


class FakeAuth:
    """Minimaler Stand-in fuer SpotifyOAuth: liefert ein gecachtes Token und
    laesst validate_token wahlweise eine Exception werfen. get_access_token
    protokolliert seine Aufrufe (force_login) und wirft wahlweise
    raise_on_fetch (abgebrochener Browser-Login)."""

    def __init__(self, token=None, raise_exc=None, raise_on_fetch=None):
        self.cache_handler = FakeCacheHandler(token)
        self._raise = raise_exc
        self._raise_on_fetch = raise_on_fetch
        self.validated = False
        self.fetch_calls = []

    def validate_token(self, token_info):
        self.validated = True
        if self._raise is not None:
            raise self._raise
        return token_info

    def get_access_token(self, *args, **kwargs):
        self.fetch_calls.append((args, kwargs))
        if self._raise_on_fetch is not None:
            raise self._raise_on_fetch
        return "fresh-access-token"


class BuildSpy:
    """Injizierbare _build_auth-Factory: gibt der Reihe nach die uebergebenen
    FakeAuths zurueck und zaehlt die Aufrufe (1x = kein Rebuild, 2x = Rebuild)."""

    def __init__(self, *auths):
        self._auths = list(auths)
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return self._auths.pop(0)


def _invalid_grant():
    return SpotifyOauthError("token revoked", error="invalid_grant")


class MakeSpotifyTests(unittest.TestCase):
    def setUp(self):
        fd, name = tempfile.mkstemp(prefix="ma_spotify_cache_")
        import os
        os.close(fd)
        self.cache = Path(name)
        self.cache.write_text("dummy-token-cache", encoding="utf-8")
        self.logs = []

    def tearDown(self):
        try:
            self.cache.unlink()
        except FileNotFoundError:
            pass

    def _call(self, build):
        return make_spotify(
            "client-id", "client-secret", "http://127.0.0.1:8888/callback",
            open_browser=True, log=self.logs.append,
            cache_path=self.cache, _build_auth=build,
        )

    def test_invalid_grant_discards_cache_rebuilds_and_logs(self):
        first = FakeAuth(token={"refresh_token": "dead"}, raise_exc=_invalid_grant())
        second = FakeAuth(token=None)
        build = BuildSpy(first, second)

        self._call(build)

        self.assertFalse(self.cache.exists(), "toter Token-Cache muss verworfen werden")
        self.assertEqual(build.calls, 2, "nach Discard muss der Auth-Manager neu gebaut werden")
        self.assertEqual(len(self.logs), 1, "genau eine erklaerende Logzeile")
        self.assertIn("Spotify", self.logs[0])

    def test_valid_token_keeps_cache_no_log_single_build(self):
        auth = FakeAuth(token={"access_token": "ok"}, raise_exc=None)
        build = BuildSpy(auth)

        self._call(build)

        self.assertTrue(self.cache.exists(), "gueltiger Cache bleibt erhalten")
        self.assertEqual(build.calls, 1, "kein Rebuild bei gueltigem Token")
        self.assertEqual(self.logs, [])
        self.assertTrue(auth.validated, "vorhandenes Token wird proaktiv validiert")

    def test_no_cache_returns_client_without_validation(self):
        auth = FakeAuth(token=None)
        build = BuildSpy(auth)

        self._call(build)

        self.assertEqual(build.calls, 1)
        self.assertFalse(auth.validated, "ohne Token kein validate_token-Aufruf")
        self.assertEqual(self.logs, [])

    def test_other_oauth_error_propagates_and_keeps_cache(self):
        auth = FakeAuth(
            token={"refresh_token": "x"},
            raise_exc=SpotifyOauthError("server hiccup", error="server_error"),
        )
        build = BuildSpy(auth)

        with self.assertRaises(SpotifyOauthError):
            self._call(build)

        self.assertTrue(self.cache.exists(), "nicht-invalid_grant darf den Cache NICHT loeschen")
        self.assertEqual(build.calls, 1)


class ForceLoginTests(unittest.TestCase):
    """force_login=True (Einstellungen > Spotify API > "Jetzt anmelden").

    21.10.2026: Ein fuer das FALSCHE Spotify-Konto autorisiertes Token war
    gueltig (alle Scopes, Refresh ok) — make_spotify behielt es, spotipy
    oeffnete nie den Browser, und "Jetzt anmelden" scheiterte sofort mit 403
    'The user is not registered for this application'. Der Knopf muss den
    Browser-Login IMMER erzwingen (Cache ignorieren, Konto-Dialog), ohne das
    alte Token vor dem erfolgreichen Login zu verlieren."""

    def setUp(self):
        fd, name = tempfile.mkstemp(prefix="ma_spotify_cache_")
        import os
        os.close(fd)
        self.cache = Path(name)
        self.cache.write_text("wrong-account-token-cache", encoding="utf-8")
        self.logs = []
        # Der Browser-Schritt (request_auth_code) ist hier immer gepatcht —
        # kein Test darf einen Browser oder Callback-Server starten.
        p = mock.patch.object(spotify_session, "request_auth_code", return_value="code-xyz")
        self.auth_code = p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        try:
            self.cache.unlink()
        except FileNotFoundError:
            pass

    def _call(self, build, **kwargs):
        kwargs.setdefault("open_browser", True)
        return make_spotify(
            "client-id", "client-secret", "http://127.0.0.1:8888/callback",
            log=self.logs.append, cache_path=self.cache, _build_auth=build,
            force_login=True, **kwargs,
        )

    def test_ignores_valid_cached_token_and_fetches_fresh_one(self):
        auth = FakeAuth(token={"refresh_token": "wrong-account", "scope": "x"})
        build = BuildSpy(auth)

        self._call(build)

        self.assertFalse(auth.validated, "Cache-Token darf nicht wiederverwendet/validiert werden")
        self.auth_code.assert_called_once()
        self.assertIs(self.auth_code.call_args.args[0], auth, "Browser-Code mit DIESEM Auth-Manager holen")
        self.assertEqual(len(auth.fetch_calls), 1, "genau ein Code-Tausch gegen ein frisches Token")
        _args, kwargs = auth.fetch_calls[0]
        self.assertEqual(kwargs.get("code"), "code-xyz", "Code aus dem Browser wird getauscht, kein Cache-Token")
        self.assertIs(kwargs.get("check_cache"), False, "spotipy muss am Cache vorbei")
        self.assertEqual(build.calls, 1)
        self.assertTrue(self.cache.exists(), "alter Cache wird nicht vorab geloescht (spotipy ueberschreibt ihn)")

    def test_aborted_browser_login_propagates_and_keeps_old_cache(self):
        """Abbruch/Zeitlimit/Ablehnung im Browser kommt als SpotifyOauthError
        aus request_auth_code: kein Code-Tausch, altes Token bleibt."""
        auth = FakeAuth(token={"refresh_token": "wrong-account"})
        build = BuildSpy(auth)
        self.auth_code.side_effect = SpotifyOauthError("Spotify-Login abgebrochen.")

        with self.assertRaises(SpotifyOauthError):
            self._call(build)

        self.assertEqual(auth.fetch_calls, [], "ohne Code kein Token-Abruf")
        self.assertTrue(self.cache.exists(), "Abbruch im Browser darf das bisherige Token nicht verlieren")

    def test_cancel_check_and_timeout_are_forwarded_to_browser_step(self):
        auth = FakeAuth(token=None)
        build = BuildSpy(auth)
        cancel = lambda: False  # noqa: E731

        self._call(build, cancel_check=cancel, login_timeout_s=7)

        kwargs = self.auth_code.call_args.kwargs
        self.assertIs(kwargs.get("cancel_check"), cancel)
        self.assertEqual(kwargs.get("timeout_s"), 7)
        self.assertEqual(kwargs.get("log"), self.logs.append)  # Bound-Methods: == statt is

    def test_invalid_client_on_fetch_becomes_credentials_error(self):
        from musicautomate.core.spotify_session import SpotifyCredentialsError
        auth = FakeAuth(
            token=None,
            raise_on_fetch=SpotifyOauthError("Invalid client secret", error="invalid_client"),
        )
        build = BuildSpy(auth)

        with self.assertRaises(SpotifyCredentialsError):
            self._call(build)

    def test_requires_browser(self):
        auth = FakeAuth(token=None)
        build = BuildSpy(auth)

        with self.assertRaises(ValueError):
            self._call(build, open_browser=False)

        self.assertEqual(build.calls, 0)
        self.assertEqual(auth.fetch_calls, [])
        self.auth_code.assert_not_called()

    def test_real_oauth_manager_gets_account_dialog_only_when_forced(self):
        """show_dialog=True nur beim erzwungenen Login: ohne Dialog wuerde
        Spotify das im Browser angemeldete (falsche) Konto stillschweigend
        erneut freigeben; die Laeufe sollen weiter still re-autorisieren."""
        # make_spotify ersetzt auth.get_access_token durch den Lock-Wrapper —
        # das Original-Mock also VOR dem Aufruf greifen (der Wrapper ruft es).
        with mock.patch.object(spotify_session, "SpotifyOAuth") as oauth_cls:
            fetch = oauth_cls.return_value.get_access_token
            make_spotify("client-id", "client-secret", "http://127.0.0.1:8888/callback",
                         open_browser=True, log=self.logs.append, cache_path=self.cache,
                         force_login=True)
            self.assertIs(oauth_cls.call_args.kwargs["show_dialog"], True)
            fetch.assert_called_once()
            self.assertEqual(fetch.call_args.kwargs.get("code"), "code-xyz")
            self.assertIs(fetch.call_args.kwargs.get("check_cache"), False)

        with mock.patch.object(spotify_session, "SpotifyOAuth") as oauth_cls:
            fetch = oauth_cls.return_value.get_access_token
            make_spotify("client-id", "client-secret", "http://127.0.0.1:8888/callback",
                         open_browser=True, log=self.logs.append, cache_path=self.cache)
            self.assertIs(oauth_cls.call_args.kwargs["show_dialog"], False)
            fetch.assert_not_called()
        self.assertEqual(self.auth_code.call_count, 1, "nur der erzwungene Login oeffnet den Browser")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class RequestAuthCodeTests(unittest.TestCase):
    """request_auth_code: eigener Callback-Server mit Zeitlimit und Abbruch-
    Pruefung statt spotipys _get_auth_response_local_server.

    Review 21.10.2026: spotipys Server wartet OHNE Timeout auf genau einen
    Request. Tab zu / Dialog stehen gelassen = kein Request = der Worker haengt
    fuer die Session, der Knopf bleibt gesperrt, Port 8888 bleibt belegt (ein
    spaeterer Login scheitert mit WinError 10048). Nur "Ablehnen" im Dialog
    (error=access_denied) kam je als Fehler zurueck.

    Echter HTTPServer auf freiem Port, webbrowser.open gepatcht — es oeffnet
    sich nie ein Browser."""

    def setUp(self):
        self.port = _free_port()
        self.auth = mock.Mock(redirect_uri=f"http://127.0.0.1:{self.port}/callback", state=None)
        self.auth.get_authorize_url.return_value = "https://accounts.spotify.com/authorize?show_dialog=True"
        self.logs = []
        p = mock.patch.object(spotify_session.webbrowser, "open")
        self.browser = p.start()
        self.addCleanup(p.stop)
        # Referenz auf jeden erzeugten Server halten: so misst _port_free()
        # wirklich server_close() und nicht die Garbage Collection des
        # Server-Objekts (Review 21.10.2026).
        self.servers = []
        real_start = spotify_session._start_callback_server

        def _record(port):
            server = real_start(port)
            self.servers.append(server)
            return server

        p = mock.patch.object(spotify_session, "_start_callback_server", side_effect=_record)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(lambda: [s.server_close() for s in self.servers])
        # Produktionswert pruefen, BEVOR er fuer die Tests verkuerzt wird —
        # sonst wuerde ein geloeschter Handler-Timeout von diesem Patch kaschiert.
        self.assertEqual(spotify_session._CallbackHandler.timeout, spotify_session._LOGIN_CONN_TIMEOUT_S)
        self.assertGreater(spotify_session._LOGIN_CONN_TIMEOUT_S, 0)
        # Verbindungs-Timeout kurz halten, damit die Idle-Socket-Tests schnell sind.
        p = mock.patch.object(spotify_session._CallbackHandler, "timeout", 0.5)
        p.start()
        self.addCleanup(p.stop)

    def _port_free(self) -> bool:
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", self.port))
            except OSError:
                return False
        return True

    def _hit_callback(self, query: str, delay: float = 0.2):
        def _go():
            time.sleep(delay)
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/callback?{query}", timeout=5) as r:
                r.read()
        threading.Thread(target=_go, daemon=True).start()

    def _hold_idle_connection(self, delay: float = 0.1, hold: float = 10.0):
        """Browser-Preconnect: verbindet sich, sendet nichts, bleibt offen."""
        def _go():
            time.sleep(delay)
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=5):
                    time.sleep(hold)
            except OSError:
                pass
        threading.Thread(target=_go, daemon=True).start()

    def _cancel_after(self, n_checks: int):
        """cancel_check, das erst beim n-ten Aufruf True liefert — der Abbruch
        kommt also WAEHREND des Wartens, nicht vor dem ersten handle_request."""
        calls = []

        def _check():
            calls.append(1)
            return len(calls) >= n_checks
        return _check

    def test_success_returns_code_opens_browser_logs_link_and_frees_port(self):
        self._hit_callback("code=abc123")

        code = request_auth_code(self.auth, log=self.logs.append, timeout_s=10)

        self.assertEqual(code, "abc123")
        self.browser.assert_called_once_with("https://accounts.spotify.com/authorize?show_dialog=True")
        self.assertIn("https://accounts.spotify.com/authorize?show_dialog=True", self.logs,
                      "Link fuer den Fall, dass sich kein Browser oeffnet (wie beim Zotify-Login)")
        self.assertTrue(self._port_free(), "Callback-Server muss nach dem Login geschlossen sein")

    def test_denied_in_dialog_raises_and_frees_port(self):
        self._hit_callback("error=access_denied")

        with self.assertRaises(SpotifyOauthError) as cm:
            request_auth_code(self.auth, log=self.logs.append, timeout_s=10)

        self.assertIn("access_denied", str(cm.exception))
        self.assertTrue(self._port_free())

    def test_stray_request_without_code_keeps_waiting(self):
        """z.B. Favicon-Request des Browsers: weder Code noch Fehler → weiter
        warten statt (wie spotipy) 'has not been accessed' zu werfen."""
        self._hit_callback("foo=bar", delay=0.1)
        self._hit_callback("code=later", delay=0.6)

        code = request_auth_code(self.auth, log=self.logs.append, timeout_s=10)

        self.assertEqual(code, "later")

    def test_cancel_during_wait_raises_quickly_and_frees_port(self):
        t0 = time.monotonic()

        with self.assertRaises(SpotifyOauthError) as cm:
            request_auth_code(self.auth, log=self.logs.append, cancel_check=self._cancel_after(2), timeout_s=60)

        self.assertLess(time.monotonic() - t0, 3.0)
        self.assertIn("abgebrochen", str(cm.exception))
        self.assertTrue(self._port_free())

    def test_idle_connection_does_not_block_cancel(self):
        """Verbindung ohne Request (Browser-Preconnect): ohne Socket-Timeout
        pro Verbindung hinge handle_request() in readline(), Abbruch und
        Zeitlimit kaemen nie dran, stop_workers muesste terminate()n und der
        Port bliebe verwaist (Review 21.10.2026)."""
        self._hold_idle_connection(delay=0.1, hold=10.0)
        t0 = time.monotonic()

        with self.assertRaises(SpotifyOauthError) as cm:
            request_auth_code(self.auth, log=self.logs.append, cancel_check=self._cancel_after(2), timeout_s=60)

        self.assertLess(time.monotonic() - t0, 4.0)
        self.assertIn("abgebrochen", str(cm.exception))
        self.assertTrue(self._port_free())

    def test_idle_preconnect_then_real_redirect_still_returns_code(self):
        self._hold_idle_connection(delay=0.1, hold=10.0)
        self._hit_callback("code=after-idle", delay=0.3)

        code = request_auth_code(self.auth, log=self.logs.append, timeout_s=10)

        self.assertEqual(code, "after-idle")

    def test_rebind_right_after_success_works(self):
        """Nach server_close() muss derselbe Port sofort wieder nutzbar sein
        (zweiter Klick auf "Jetzt anmelden")."""
        self._hit_callback("code=first")
        self.assertEqual(request_auth_code(self.auth, log=self.logs.append, timeout_s=10), "first")
        self._hit_callback("code=second")
        self.assertEqual(request_auth_code(self.auth, log=self.logs.append, timeout_s=10), "second")

    def test_timeout_raises_readably_and_frees_port(self):
        t0 = time.monotonic()

        with self.assertRaises(SpotifyOauthError) as cm:
            request_auth_code(self.auth, log=self.logs.append, timeout_s=0.3)

        self.assertLess(time.monotonic() - t0, 5.0)
        self.assertIn("Zeitlimit", str(cm.exception))
        self.assertIn("Jetzt anmelden", str(cm.exception))
        self.assertTrue(self._port_free())

    def test_port_held_by_spotipy_listener_is_reported_without_browser(self):
        """Echter Konkurrenz-Listener wie spotipys haengender Lauf-Login
        (HTTPServer mit SO_REUSEADDR). Unter Windows liesse SO_REUSEADDR einen
        zweiten Bind NEBEN dem aktiven Listener zu, und jede Verbindung ginge
        an den ALTEN Socket — der Redirect kaeme hier nie an, der Nutzer
        bekaeme nach 5 Minuten eine falsche Zeitlimit-Meldung. Exklusiver
        Bind (SO_EXCLUSIVEADDRUSE) macht daraus sofort 'Port belegt'."""
        from spotipy.oauth2 import start_local_http_server
        old = start_local_http_server(self.port)
        self.addCleanup(old.server_close)

        with self.assertRaises(SpotifyOauthError) as cm:
            request_auth_code(self.auth, log=self.logs.append, timeout_s=1)

        self.assertIn(str(self.port), str(cm.exception))
        self.browser.assert_not_called()
        self.assertEqual(self.servers, [], "kein eigener Server neben dem fremden Listener")

    def test_non_local_redirect_is_rejected_before_browser(self):
        self.auth.redirect_uri = "https://example.com/callback"

        with self.assertRaises(SpotifyOauthError) as cm:
            request_auth_code(self.auth, log=self.logs.append, timeout_s=1)

        self.assertIn("example.com", str(cm.exception))
        self.browser.assert_not_called()

    def test_state_mismatch_is_rejected(self):
        from spotipy.oauth2 import SpotifyStateError
        self.auth.state = "expected"
        self._hit_callback("code=abc&state=other")

        with self.assertRaises(SpotifyStateError):
            request_auth_code(self.auth, log=self.logs.append, timeout_s=10)

        self.assertTrue(self._port_free())


class DiscardCacheTests(unittest.TestCase):
    def test_removes_existing_file(self):
        fd, name = tempfile.mkstemp(prefix="ma_discard_")
        import os
        os.close(fd)
        p = Path(name)
        self.assertTrue(p.exists())
        discard_cache(p)
        self.assertFalse(p.exists())

    def test_noop_when_missing(self):
        p = Path(tempfile.gettempdir()) / "ma_definitely_not_here_12345.cache"
        if p.exists():
            p.unlink()
        # darf NICHT werfen
        discard_cache(p)
        self.assertFalse(p.exists())


if __name__ == "__main__":
    unittest.main()
