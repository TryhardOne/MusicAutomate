"""Beatport-Fehlerpfade aus dem Audit vom 04.12.2026 (Paket Beatport).

Alle Faelle laufen wie im Finder: mehrere Tracks hintereinander mit EINER
geteilten BeatportAuth, requests ist gemockt, die Token-Datei liegt im
Temp-Ordner (kein Netz, keine echten Zugangsdaten). Der echte Track ist
'sin:port, Gizmo & Mac - Recalibrate - Original Mix' (335 s, Korpus C000),
die Beatport-Eintraege sind aufgezeichneten Antworten des Echtlaufs entnommen.
"""

import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import requests

from musicautomate.shops import beatport as bp_mod
from musicautomate.shops import beatport_auth as ba_mod
from musicautomate.shops.beatport import BeatportSearch
from musicautomate.shops.beatport_auth import BeatportAuth

SP_ARTIST = "sin:port"
SP_ALL = ["sin:port", "Gizmo & Mac"]
SP_TITLE = "Recalibrate - Original Mix"
SP_LEN = 335


def _bp_track(tid=30500220, mix="Original Mix", length_ms=335000, **extra):
    """Track-Eintrag wie im Echtlauf (Felder der echten Such-API)."""
    it = {"id": tid, "name": "Recalibrate", "mix_name": mix,
          "artists": [{"id": 1, "name": "sin:port"}, {"id": 2, "name": "Gizmo & Mac"}],
          "remixers": [], "release": {"id": 4711, "name": "Static Buzz"}}
    if length_ms is not None:
        it["length_ms"] = length_ms
    it.update(extra)
    return it


# Echte Fassungen vom Echtlauf: Original Mix 335 s; dazu eine laengere
# Extended-Fassung desselben Tracks fuer die Fund-Gegenprobe.
HEALTHY = {"tracks": [_bp_track(), _bp_track(tid=30500221, mix="Extended Mix", length_ms=401000)]}


class _Resp:
    def __init__(self, status, payload=None, headers=None, text="x", bad_json=False):
        self.status_code = status
        self.text = text
        self.headers = headers or {}
        self._payload = payload if payload is not None else {}
        self._bad = bad_json

    def json(self):
        if self._bad:
            # Wie echtes requests 2.x: JSONDecodeError erbt von RequestException
            # UND ValueError (04.12.: ein nacktes ValueError
            # verdeckte, dass der Netzfehler-Zweig zuerst griff).
            raise requests.exceptions.JSONDecodeError("Expecting value", self.text, 0)
        return self._payload


class _Cfg:
    def get(self, key, default=None):
        return {"beatport_username": "u", "beatport_password": "pw"}.get(key, default)


class _Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tokfile = Path(self._tmp.name) / "tok.json"
        for p in (mock.patch.object(ba_mod, "TOKEN_FILE", self.tokfile),
                  mock.patch.object(ba_mod, "Config", _Cfg)):
            p.start()
            self.addCleanup(p.stop)
        self.calls = {"login": 0, "authorize": 0, "token": 0, "refresh": 0, "search": 0, "release": 0}
        self.logs = []

    def _run(self, *, search, login=None, tracks=4, token_cached=True, title=SP_TITLE):
        """search: Funktion(url, params) -> _Resp fuer jeden Such-/Release-GET.
        login: dict mit 'login'/'authorize'/'token' -> _Resp (Standard: Erfolg)."""
        login = login or {}
        calls = self.calls

        class _Sess:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def post(self, url, **kw):
                if url == ba_mod.LOGIN_URL:
                    calls["login"] += 1
                    r = login.get("login", _Resp(200, {"email": "u@example.org"}))
                    if isinstance(r, Exception):
                        raise r
                    return r
                calls["token"] += 1
                return login.get("token", _Resp(200, {"access_token": "AT2", "refresh_token": "RT2",
                                                      "expires_in": 3600}))

            def get(self, url, **kw):
                calls["authorize"] += 1
                return login.get("authorize", _Resp(302, headers={"Location": "https://x/?code=C"}))

        def _refresh(url, data=None, timeout=None):
            calls["refresh"] += 1
            return _Resp(400)

        def _get(url, params=None, headers=None, timeout=None):
            calls["release" if "releases/" in url else "search"] += 1
            return search(url, params)

        res = []
        with mock.patch.object(ba_mod.requests, "Session", _Sess), \
             mock.patch.object(ba_mod.requests, "post", _refresh), \
             mock.patch.object(bp_mod.requests, "get", _get):
            auth = BeatportAuth(log=self.logs.append)
            if token_cached:
                auth._access_token, auth._refresh_token = "AT", None
                auth._expires_at = time.time() + 3600
            for _ in range(tracks):
                bp = BeatportSearch(log=self.logs.append, auth=auth)
                r = bp.find_upgrade(SP_ARTIST, title, SP_LEN, all_artists=SP_ALL)
                res.append((r, bp.errored))
        return auth, res


class TestBP02LoginFlut(_Base):
    """BP-02, Anlass: scheiterte nach dem erfolgreichen Passwort-Login das
    Authorize, der Code-Redirect oder der Token-Tausch, schickte JEDER Track
    einen neuen Passwort-Login (bis zu 253 je Lauf, Kontosperre droht).
    Ursache: _login_failed wurde nur bei Login-400/401/403 gesetzt.
    Absicht: hoechstens ein Login je Lauf; 429/5xx bleiben eine Pause; der
    Track bleibt errored (keine Skip-Liste)."""

    FAELLE = {
        "Authorize 400 invalid_client": {"authorize": _Resp(400, text='{"error": "invalid_client"}')},
        "Authorize 200 Zustimmungsseite": {"authorize": _Resp(200, text="<html>authorize</html>")},
        "Redirect ohne code": {"authorize": _Resp(302, headers={"Location": "https://x/?error=invalid_client"})},
        "Token-Tausch 401": {"token": _Resp(401, text='{"error": "invalid_client"}')},
        "Token-Tausch 200 ohne access_token": {"token": _Resp(200, {"detail": "ok"})},
        "Token-Tausch 200 kein JSON": {"token": _Resp(200, bad_json=True, text="<html>")},
        "Login 200 ohne email": {"login": _Resp(200, {"detail": "?"})},
        "Login 200 kein JSON": {"login": _Resp(200, bad_json=True, text="<html>")},
        # Gegenpruefung 04.12.: unerwartete Login-Status ausser 400/401/403/429/5xx
        # (verlegter Endpunkt, falsche Methode) gaben je Track einen neuen Login.
        "Login 404": {"login": _Resp(404, text="<html>not found</html>")},
        "Login 405": {"login": _Resp(405, text='{"detail": "Method not allowed"}')},
    }

    def test_echte_requests_response_ohne_json(self):
        """Gegenpruefung 04.12., Anlass: mit echter requests.Response (HTML- oder
        Cloudflare-Seite mit Status 200) wirft r.json() requests' JSONDecodeError;
        der griff im Zweig 'except RequestException' (Netzfehler, kein Aufgeben)
        -> 4 Logins bei 4 Tracks. Absicht: auch dann hoechstens ein Login."""
        def _html():
            r = requests.Response()
            r.status_code = 200
            r._content = b"<html>cf</html>"
            return r
        for teil in ("login", "token"):
            with self.subTest(teil=teil):
                self.setUp()
                _auth, res = self._run(search=lambda u, p: _Resp(200, HEALTHY), login={teil: _html()},
                                       token_cached=False)
                self.assertEqual(res, [(None, True)] * 4)
                self.assertEqual(self.calls["login"], 1, self.calls)

    def test_netzfehler_beim_login_versucht_es_je_track_neu(self):
        """Gegenprobe: ein echter Netzfehler (ConnectionError, Timeout) ist
        voruebergehend -> keine Sperre, der naechste Track darf es erneut versuchen."""
        for exc in (requests.ConnectionError("weg"), requests.Timeout("zu langsam")):
            with self.subTest(exc=type(exc).__name__):
                self.setUp()
                auth, res = self._run(search=lambda u, p: _Resp(200, HEALTHY), login={"login": exc},
                                      token_cached=False)
                self.assertEqual(res, [(None, True)] * 4)
                self.assertEqual(self.calls["login"], 4, self.calls)
                self.assertFalse(auth._login_failed)

    def test_drosselung_beim_login_bleibt_pause_ohne_sperre(self):
        """Gegenprobe: Login 429/503 ist Pause, keine Sperre fuer den Lauf."""
        for status in (429, 503):
            with self.subTest(status=status):
                self.setUp()
                auth, res = self._run(search=lambda u, p: _Resp(200, HEALTHY), token_cached=False,
                                      login={"login": _Resp(status)})
                self.assertEqual(res, [(None, True)] * 4)
                self.assertEqual(self.calls["login"], 1)
                self.assertFalse(auth._login_failed)
                self.assertGreater(auth._pause_until, time.time())

    def test_ein_login_je_lauf_nach_gescheitertem_oauth(self):
        for name, login in self.FAELLE.items():
            with self.subTest(fall=name):
                self.setUp()
                _auth, res = self._run(search=lambda u, p: _Resp(200, HEALTHY), login=login,
                                       token_cached=False)
                self.assertEqual(res, [(None, True)] * 4)
                self.assertEqual(self.calls["login"], 1, self.calls)
                self.assertEqual(self.calls["search"], 0)

    def test_kein_login_erfolgreich_ohne_token(self):
        _auth, _res = self._run(search=lambda u, p: _Resp(200, HEALTHY), token_cached=False,
                                login={"token": _Resp(200, {"detail": "ok"})})
        self.assertFalse(any("Login erfolgreich" in m for m in self.logs), self.logs)
        self.assertFalse(self.tokfile.exists(), "kein leerer Token im Cache")

    def test_drosselung_im_oauth_bleibt_pause_ohne_sperre(self):
        """Gegenprobe: 429/5xx bei Authorize/Token sind Pause, keine Sperre."""
        for teil in ("authorize", "token"):
            for status in (429, 503):
                with self.subTest(teil=teil, status=status):
                    self.setUp()
                    auth, res = self._run(search=lambda u, p: _Resp(200, HEALTHY), token_cached=False,
                                          login={teil: _Resp(status)})
                    self.assertEqual(res, [(None, True)] * 4)
                    self.assertEqual(self.calls["login"], 1)
                    self.assertFalse(auth._login_failed)
                    self.assertGreater(auth._pause_until, time.time())

    def test_gesunder_login_findet_weiter(self):
        """Gegenprobe: gesunder Ablauf ohne Cache -> ein Login, Funde wie vorher."""
        _auth, res = self._run(search=lambda u, p: _Resp(200, HEALTHY), token_cached=False)
        self.assertEqual(self.calls["login"], 1)
        self.assertEqual(res, [(("https://www.beatport.com/track/recalibrate/30500221", 401), False)] * 4)


class TestBP04SucheRuht(_Base):
    """BP-04, Anlass: 429/5xx der Such-API liess Beatport nicht ruhen, jeder
    Track schickte sofort die naechste Suche. Ursache: _search gab bei
    Status != 200 nur None zurueck; die Pause gab es nur fuer die Anmeldung.
    Absicht: nach 429/5xx ruht Beatport (geteilte Pause der BeatportAuth),
    die Tracks bleiben unvollstaendig."""

    def test_429_und_5xx_der_suche_lassen_beatport_ruhen(self):
        for status in (429, 500, 503):
            with self.subTest(status=status):
                self.setUp()
                _auth, res = self._run(search=lambda u, p, s=status: _Resp(s))
                self.assertEqual(res, [(None, True)] * 4)
                self.assertEqual(self.calls["search"], 1, self.calls)
                self.assertEqual(self.calls["login"], 0)

    def test_drosselung_der_release_suche_und_trackliste_ruht(self):
        def _search(url, params):
            if "releases/" in url:
                return _Resp(503)
            if params and params.get("type") == "releases":
                return _Resp(200, {"releases": [{"id": 4711, "name": "Static Buzz", "release_date": "2024-01-01",
                                                 "artists": [{"name": "sin:port"}]}]})
            return _Resp(200, {"tracks": []})
        _auth, res = self._run(search=_search)
        self.assertEqual(res, [(None, True)] * 4)
        self.assertEqual(self.calls["release"], 1, self.calls)

        self.setUp()

        def _search_rel_429(url, params):
            if params and params.get("type") == "releases":
                return _Resp(429)
            return _Resp(200, {"tracks": []})
        _auth, res = self._run(search=_search_rel_429)
        self.assertEqual(res, [(None, True)] * 4)
        self.assertEqual(self.calls["search"], 3, self.calls)  # Suche + Fallback + Release-Suche, dann Ruhe

    def test_pause_laeuft_ab(self):
        """Nach Ablauf der Pause sucht Beatport wieder (mit dem gecachten Token)."""
        seq = iter([_Resp(503), _Resp(200, HEALTHY)])
        _auth, res = self._run(search=lambda u, p: next(seq), tracks=1)
        self.assertEqual(res, [(None, True)])
        with mock.patch.object(ba_mod.time, "time", return_value=time.time() + ba_mod.AUTH_RETRY_PAUSE + 1):
            r = BeatportSearch(log=self.logs.append, auth=_auth)
            with mock.patch.object(bp_mod.requests, "get", lambda *a, **k: _Resp(200, HEALTHY)):
                self.assertEqual(r.find_upgrade(SP_ARTIST, SP_TITLE, SP_LEN, all_artists=SP_ALL),
                                 ("https://www.beatport.com/track/recalibrate/30500221", 401))

    def test_403_und_404_der_suche_ruhen_nicht(self):
        """Gegenprobe: nur Drosselung/Stoerung pausiert; 403 bleibt je Track errored."""
        _auth, res = self._run(search=lambda u, p: _Resp(403))
        self.assertEqual(res, [(None, True)] * 4)
        self.assertEqual(self.calls["search"], 4)

    def test_release_404_ruht_nicht(self):
        """Gegenprobe: 404 der Trackliste = Release weg, keine Pause, kein Fehler."""
        def _search(url, params):
            if "releases/" in url:
                return _Resp(404)
            if params and params.get("type") == "releases":
                return _Resp(200, {"releases": [{"id": 4711, "name": "Static Buzz", "release_date": "2024-01-01",
                                                 "artists": [{"name": "sin:port"}]}]})
            return _Resp(200, {"tracks": []})
        auth, res = self._run(search=_search, tracks=2)
        self.assertEqual(res, [(None, False)] * 2)
        self.assertEqual(self.calls["release"], 2)
        self.assertLess(auth._pause_until, time.time())


class TestQU06LaengeNichtLesbar(_Base):
    """QU-06, Anlass: ein richtiger Beatport-Track ohne lesbare Laenge galt als
    'nicht laenger' und der Track kam auf die Skip-Liste; Hardtunes und
    Bandcamp setzen beim selben Ereignis errored. Ursache:
    _extract_length_seconds liefert 0, die Kandidatenschleife wertete 0 wie
    'nicht laenger'. Absicht: errored, wie bei Hardtunes und Bandcamp."""

    def test_richtiger_track_ohne_laenge_ist_unvollstaendig(self):
        for fall, track in (("length_ms None", _bp_track(length_ms=None, length_ms_x=None)),
                            ("length_ms null", dict(_bp_track(), length_ms=None)),
                            ("length 0:00", dict(_bp_track(length_ms=None), length="0:00"))):
            with self.subTest(fall=fall):
                self.setUp()
                _auth, res = self._run(search=lambda u, p, t=track: _Resp(200, {"tracks": [t]}), tracks=1)
                self.assertEqual(res, [(None, True)])
                self.assertTrue(any("Länge nicht lesbar" in m for m in self.logs), self.logs)
                self.assertFalse(any("nicht länger" in m for m in self.logs))

    def test_fremder_track_ohne_laenge_bleibt_vollstaendig(self):
        """Gegenprobe (Echtlauf C201/C088): ein Eintrag ohne Laenge, der an
        Artist oder Titel scheitert, macht die Suche nicht unvollstaendig."""
        fremd = {"id": 1, "name": "Fabric 20: John Digweed", "mix_name": "Original Mix",
                 "artists": [{"name": "John Digweed"}], "length_ms": None}
        anders = dict(_bp_track(length_ms=None), name="The Road to Redemption", mix_name="Continuous Mix 2")
        _auth, res = self._run(search=lambda u, p: _Resp(200, {"tracks": [fremd, anders, _bp_track()]}),
                               tracks=1)
        self.assertEqual(res, [(None, False)])

    def test_fremde_fassung_ohne_laenge_bleibt_vollstaendig(self):
        """Gegenprobe: ein fremder Remix ohne Laenge scheitert an der Fassung, nicht an der Laenge."""
        remix = _bp_track(tid=1, mix="Will Rees Extended Remix", length_ms=None)
        _auth, res = self._run(search=lambda u, p: _Resp(200, {"tracks": [remix, _bp_track()]}), tracks=1)
        self.assertEqual(res, [(None, False)])

    def test_laengere_fassung_wird_trotz_laengenlosem_eintrag_gefunden(self):
        """Gegenprobe: steht nach dem laengenlosen Eintrag die laengere Fassung, ist sie der Fund."""
        tracks = [_bp_track(length_ms=None), _bp_track(tid=30500221, mix="Extended Mix", length_ms=401000)]
        _auth, res = self._run(search=lambda u, p: _Resp(200, {"tracks": tracks}), tracks=1)
        self.assertEqual(res[0][0], ("https://www.beatport.com/track/recalibrate/30500221", 401))

    def test_kuerzere_fassung_bleibt_nicht_laenger(self):
        """Gegenprobe: echte Laenge 335 s = nicht laenger, kein errored (Echtlauf C000)."""
        _auth, res = self._run(search=lambda u, p: _Resp(200, {"tracks": [_bp_track()]}), tracks=1)
        self.assertEqual(res, [(None, False)])
        self.assertTrue(any("nicht länger" in m for m in self.logs))



# --- BP-03: echte Huelle der Such-API (aufgezeichnet 04.12.2026) ---
# Oberste Schluessel: count, next, order, page, per_page, previous, tracks.
# Echter Treffer: 'Vendex - Terraequiem' (Spotify 127 s, Korpus C001) ->
# 'Terraequiem (Extended Version)' 236 s, im Echtlauf der Fund.
_VENDEX = {"id": 633603, "image": {"id": 25538593, "uri": "https://geo-media.beatport.com/x.jpg",
                                   "dynamic_uri": "https://geo-media.beatport.com/{w}x{h}/x.jpg"},
           "name": "Vendex", "slug": "vendex", "url": "https://api.beatport.com/v4/catalog/artists/633603/"}
_TERRA = {"artists": [_VENDEX], "publish_status": "published", "bpm": 158, "bsrc_remixer": [],
          "catalog_number": "KRACH0038B", "current_status": {"id": 8, "name": "New Release"},
          "genre": {"id": 2, "name": "Hard Techno", "slug": "hard-techno"}, "id": 30894237,
          "is_explicit": False, "isrc": "QMFME2658503", "key": {"id": 7, "name": "D Minor"},
          "length": "3:56", "length_ms": 236867, "mix_name": "Extended Version", "name": "Terraequiem",
          "new_release_date": "2026-11-20", "publish_date": "2026-11-20",
          "release": {"id": 7559020, "name": "TERRA (Extended Version)", "slug": "terra-extended-version"},
          "remixers": [], "slug": "terraequiem", "url": "https://api.beatport.com/v4/catalog/tracks/30894237/"}
HUELLE_TREFFER = {"order": ["-score"], "tracks": [_TERRA], "next": "https://api.beatport.com/v4/catalog/search?page=2",
                  "previous": None, "count": 25, "page": "1/1", "per_page": 25}
HUELLE_LEER = {"order": [], "tracks": [], "next": None, "previous": None, "count": 0, "page": "1/1", "per_page": 25}
# Echte Release-Suche ('Wehbba Innerbass'): 'releases' mit Release-Objekten.
_REL = {"artists": [_VENDEX], "catalog_number": "X1", "id": 1, "name": "TERRA", "new_release_date": "2026-11-20",
        "publish_date": "2026-11-20", "remixers": [], "slug": "terra", "track_count": 4}
HUELLE_RELEASES = {"order": ["-score"], "releases": [_REL], "next": None, "previous": None, "count": 1,
                   "page": "1/1", "per_page": 25}


class TestBP03UnlesbareAntwort(_Base):
    """BP-03, Anlass: eine Such-Antwort 200 ohne erkennbare Tracks ({},
    {'detail': ...}, umbenanntes mix_name-Feld) galt wie die echte leere
    Liste als vollstaendige Suche, der Track kam auf die Skip-Liste.
    Ursache: _search gab die leere Ausbeute von _collect_tracks als []
    zurueck, ohne zu pruefen, ob die Antwort ueberhaupt lesbar war.
    Absicht: KEINE Pflicht auf einen festen
    Schluessel. Unvollstaendig nur, wenn die Antwort gar keine Liste traegt
    oder Eintraege hat, aus denen kein Track lesbar ist. Die echte leere Huelle
    und die echte Treffer-Huelle bleiben unveraendert."""

    def _find(self, payload, title="Terraequiem", artist="Vendex", length=127, release_payload=None):
        def _search(url, params):
            if params and params.get("type") == "releases":
                return _Resp(200, release_payload if release_payload is not None else HUELLE_LEER)
            return _Resp(200, payload)
        with mock.patch.object(bp_mod.requests, "get",
                               lambda url, params=None, headers=None, timeout=None: _search(url, params)):
            auth = BeatportAuth(log=self.logs.append)
            auth._access_token, auth._expires_at = "AT", time.time() + 3600
            bp = BeatportSearch(log=self.logs.append, auth=auth)
            r = bp.find_upgrade(artist, title, length, all_artists=[artist])
        return r, bp.errored

    def test_echte_treffer_huelle_findet(self):
        self.assertEqual(self._find(HUELLE_TREFFER),
                         (("https://www.beatport.com/track/terraequiem/30894237", 236), False))

    def test_echte_leere_huelle_ist_vollstaendig(self):
        self.assertEqual(self._find(HUELLE_LEER), (None, False))

    def test_antwort_ohne_liste_ist_unvollstaendig(self):
        for fall, payload in (("{}", {}), ("detail", {"detail": "Something went wrong"}),
                              ("nur Zaehler", {"count": 0, "page": "1/1"})):
            with self.subTest(fall=fall):
                self.assertEqual(self._find(payload), (None, True))

    def test_eintraege_ohne_lesbaren_track_sind_unvollstaendig(self):
        umbenannt = {k: v for k, v in _TERRA.items() if k != "mix_name"}
        umbenannt["mix"] = "Extended Version"
        for fall, payload in (("mix_name umbenannt", dict(HUELLE_TREFFER, tracks=[umbenannt])),
                              ("Artists umbenannt", dict(HUELLE_TREFFER, tracks=[
                                  dict({k: v for k, v in _TERRA.items() if k != "artists"}, performers=[_VENDEX])]))):
            with self.subTest(fall=fall):
                self.assertEqual(self._find(payload), (None, True))

    def test_fremde_huelle_mit_lesbaren_tracks_bleibt_lesbar(self):
        """Gegenprobe (Risiko): eine andere Huelle ('results',
        'data', verschachtelt) mit lesbaren Tracks wird nicht unvollstaendig."""
        for fall, payload in (("results", {"results": [_TERRA]}), ("data", {"data": [_TERRA]}),
                              ("tracks.data", {"tracks": {"data": [_TERRA]}})):
            with self.subTest(fall=fall):
                self.assertEqual(self._find(payload),
                                 (("https://www.beatport.com/track/terraequiem/30894237", 236), False))

    def test_fremder_artist_bleibt_kein_fund_und_vollstaendig(self):
        """Gegenprobe: lesbare Tracks eines fremden Artists sind 'nichts gefunden', kein Fehler."""
        self.assertEqual(self._find(HUELLE_TREFFER, artist="Vendetta"), (None, False))

    def test_release_suche_ohne_liste_ist_unvollstaendig(self):
        self.assertEqual(self._find(HUELLE_LEER, release_payload={"detail": "x"}), (None, True))

    def test_echte_release_huelle_bleibt_vollstaendig(self):
        """Gegenprobe: die echte Release-Huelle traegt Release-Objekte, die
        _collect_releases (Kennung release_date) heute nicht erkennt. Das darf
        hier NICHT zu 'unvollstaendig' werden, sonst waere jeder Track mit
        Release-Fallback dauerhaft unvollstaendig."""
        self.assertEqual(self._find(HUELLE_LEER, release_payload=HUELLE_RELEASES), (None, False))


if __name__ == "__main__":
    unittest.main()
