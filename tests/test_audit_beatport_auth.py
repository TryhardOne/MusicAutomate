"""BeatportAuth: keine Login-Flut bei falschem Passwort oder Drosselung
(Audit 30.11.2026, beatport_auth.py:91).

requests ist gemockt, die Token-Datei liegt im Temp-Ordner (kein Netz,
keine echten Zugangsdaten).
"""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from musicautomate.shops import beatport_auth as ba_mod
from musicautomate.shops.beatport import BeatportSearch
from musicautomate.shops.beatport_auth import BeatportAuth


class _Cfg:
    def get(self, key, default=None):
        return {"beatport_username": "u", "beatport_password": "pw"}.get(key, default)


class _Resp:
    def __init__(self, status, payload=None, headers=None):
        self.status_code = status
        self.text = "x"
        self.headers = headers or {}
        self._payload = payload or {}

    def json(self):
        return self._payload


class _Session:
    """Login-Session-Attrappe: zaehlt Login-POSTs, antwortet mit login_status."""

    def __init__(self, calls, login_status):
        self._calls = calls
        self._login_status = login_status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def post(self, url, **kw):
        if url == ba_mod.LOGIN_URL:
            self._calls.append("login")
            if self._login_status != 200:
                return _Resp(self._login_status)
            return _Resp(200, {"email": "u@example.org"})
        self._calls.append("code")
        return _Resp(200, {"access_token": "AT", "refresh_token": "RT2", "expires_in": 3600})

    def get(self, url, **kw):
        return _Resp(302, headers={"Location": "https://x/?code=C"})


class _Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        patches = [
            mock.patch.object(ba_mod, "TOKEN_FILE", Path(self._tmp.name) / "tok.json"),
            mock.patch.object(ba_mod, "Config", _Cfg),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.calls = []

    def _run(self, login_status, refresh_status=None, n=20, refresh_token=None):
        def _refresh_post(url, **kw):
            self.calls.append("refresh")
            if refresh_status == 200:
                return _Resp(200, {"access_token": "AT", "refresh_token": "RT2", "expires_in": 3600})
            return _Resp(refresh_status)

        with mock.patch.object(ba_mod.requests, "Session",
                               lambda: _Session(self.calls, login_status)), \
             mock.patch.object(ba_mod.requests, "post", side_effect=_refresh_post):
            auth = BeatportAuth(log=lambda _m: None)
            auth._refresh_token = refresh_token
            tokens = [auth.get_access_token() for _ in range(n)]
        return auth, tokens


class TestBefund7und8LoginFlut(_Base):
    """Audit 30.11.2026, beatport_auth.py:91: bei falschem Passwort schickte
    JEDER Track einen neuen Login-POST, bei 429 im Refresh fiel jeder Aufruf
    zusaetzlich auf den vollen Login durch."""

    def test_falsches_passwort_nur_ein_login_pro_instanz(self):
        for status in (400, 401, 403):
            with self.subTest(status=status):
                self.calls.clear()
                _auth, tokens = self._run(login_status=status)
                self.assertEqual(tokens, [None] * 20)
                self.assertEqual(self.calls.count("login"), 1)

    def test_drosselung_im_refresh_faellt_nicht_auf_den_login_durch(self):
        for status in (429, 503):
            with self.subTest(status=status):
                self.calls.clear()
                auth, tokens = self._run(login_status=200, refresh_status=status, refresh_token="RT")
                self.assertEqual(tokens, [None] * 20)
                self.assertEqual(self.calls.count("login"), 0)
                self.assertEqual(self.calls.count("refresh"), 1)
                self.assertEqual(auth._refresh_token, "RT")

    def test_drosselung_beim_login_pausiert(self):
        _auth, tokens = self._run(login_status=429)
        self.assertEqual(tokens, [None] * 20)
        self.assertEqual(self.calls.count("login"), 1)

    def test_pause_laeuft_ab(self):
        with mock.patch.object(ba_mod.time, "time", return_value=1000.0):
            auth, _tokens = self._run(login_status=200, refresh_status=429, refresh_token="RT", n=1)
        self.assertEqual(self.calls, ["refresh"])
        with mock.patch.object(ba_mod.requests, "Session", lambda: _Session(self.calls, 200)), \
             mock.patch.object(ba_mod.requests, "post",
                               side_effect=lambda *a, **k: (self.calls.append("refresh"),
                                                            _Resp(200, {"access_token": "AT2",
                                                                        "expires_in": 3600}))[1]), \
             mock.patch.object(ba_mod.time, "time", return_value=1000.0 + ba_mod.AUTH_RETRY_PAUSE + 1):
            self.assertEqual(auth.get_access_token(), "AT2")

    def test_finder_lauf_bleibt_errored(self):
        with mock.patch.object(ba_mod.requests, "Session", lambda: _Session(self.calls, 403)):
            auth = BeatportAuth(log=lambda _m: None)
            errored = 0
            for i in range(30):
                bp = BeatportSearch(log=lambda _m: None, auth=auth)
                self.assertIsNone(bp.find_upgrade("Artist X", f"Song {i}", 200))
                errored += bp.errored
        self.assertEqual(errored, 30)
        self.assertEqual(self.calls.count("login"), 1)

    def test_waechter_neue_instanz_versucht_es_wieder(self):
        # Die Sperre ist nicht persistent: nach einer Passwort-Korrektur baut
        # der naechste Lauf eine neue BeatportAuth.
        self._run(login_status=403, n=3)
        _auth, tokens = self._run(login_status=200, n=3)
        self.assertEqual(tokens, ["AT"] * 3)
        self.assertEqual(self.calls.count("login"), 2)

    def test_waechter_refresh_400_faellt_auf_login(self):
        auth, tokens = self._run(login_status=200, refresh_status=400, refresh_token="RT", n=1)
        self.assertEqual(tokens, ["AT"])
        self.assertEqual(self.calls, ["refresh", "login", "code"])


if __name__ == "__main__":
    unittest.main()
