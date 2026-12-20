"""Beatport: Nachtraege zu den Audit-Fixes (Audit 30.11.2026).
Suche gestubbt bzw. requests gemockt, kein Netz.
"""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from musicautomate.shops import beatport_auth as ba_mod
from musicautomate.shops.beatport import BeatportSearch
from musicautomate.shops.beatport_auth import BeatportAuth


def _tr(tid, mix, length_s, artists=("Artist X",), name="Song"):
    return {"track_id": tid, "track_name": name, "mix_name": mix,
            "length_ms": length_s * 1000,
            "artists": [{"artist_name": a} for a in artists]}


def _find(sp_title, sp_len, tracks, all_artists=("Artist X",), artist="Artist X"):
    bp = BeatportSearch(log=lambda _m: None, auth=object())
    bp._search = lambda q: [dict(t) for t in tracks]
    bp._search_releases = lambda q: []
    res = bp.find_upgrade(artist, sp_title, sp_len, all_artists=list(all_artists))
    return res, bp.errored


def _url(slug, tid):
    return f"https://www.beatport.com/track/{slug}/{tid}"


# --- Auth --------------------------------------------------------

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


class TestPauseNachAuthorizeUndTokenTausch(unittest.TestCase):
    """Audit 30.11.2026 (beatport_auth.py:295): antwortete nach
    erfolgreichem Login das Authorize oder der Token-Tausch mit 429/5xx, gab es
    keine Pause, jeder Track schickte erneut einen Passwort-Login."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        for p in (mock.patch.object(ba_mod, "TOKEN_FILE", Path(self._tmp.name) / "tok.json"),
                  mock.patch.object(ba_mod, "Config", _Cfg)):
            p.start()
            self.addCleanup(p.stop)

    def _run(self, authorize_status, token_status, n=20):
        calls = []

        class _Sess:
            def __enter__(s):
                return s

            def __exit__(s, *a):
                return False

            def post(s, url, **kw):
                if url == ba_mod.LOGIN_URL:
                    calls.append("login")
                    return _Resp(200, {"email": "u@example.org"})
                calls.append("token")
                if token_status == 200:
                    return _Resp(200, {"access_token": "AT", "refresh_token": "RT", "expires_in": 3600})
                return _Resp(token_status)

            def get(s, url, **kw):
                calls.append("authorize")
                return _Resp(authorize_status, headers={"Location": "https://x/?code=C"})

        with mock.patch.object(ba_mod.requests, "Session", _Sess), \
             mock.patch.object(ba_mod.requests, "post", side_effect=AssertionError("kein Refresh")):
            auth = BeatportAuth(log=lambda _m: None)
            auth._refresh_token = None
            tokens = [auth.get_access_token() for _ in range(n)]
        return calls, tokens

    def test_token_tausch_429_ein_login(self):
        calls, tokens = self._run(302, 429)
        self.assertEqual(calls.count("login"), 1)
        self.assertEqual(tokens, [None] * 20)

    def test_token_tausch_503_ein_login(self):
        calls, _ = self._run(302, 503)
        self.assertEqual(calls.count("login"), 1)

    def test_authorize_429_ein_login(self):
        calls, _ = self._run(429, 200)
        self.assertEqual(calls.count("login"), 1)

    def test_authorize_503_ein_login(self):
        calls, _ = self._run(503, 200)
        self.assertEqual(calls.count("login"), 1)

    def test_waechter_erfolg(self):
        calls, tokens = self._run(302, 200)
        self.assertEqual(calls.count("login"), 1)
        self.assertEqual(tokens, ["AT"] * 20)

    def test_finder_lauf_bleibt_errored(self):
        calls = []

        class _Sess:
            def __enter__(s):
                return s

            def __exit__(s, *a):
                return False

            def post(s, url, **kw):
                calls.append("login" if url == ba_mod.LOGIN_URL else "token")
                return _Resp(200, {"email": "e"}) if url == ba_mod.LOGIN_URL else _Resp(429)

            def get(s, url, **kw):
                return _Resp(302, headers={"Location": "https://x/?code=C"})

        with mock.patch.object(ba_mod.requests, "Session", _Sess), \
             mock.patch("musicautomate.shops.beatport.requests.get",
                        side_effect=AssertionError("keine Suche")):
            auth = BeatportAuth(log=lambda _m: None)
            auth._refresh_token = None
            errs = 0
            for i in range(10):
                bp = BeatportSearch(log=lambda _m: None, auth=auth)
                self.assertIsNone(bp.find_upgrade("Artist X", f"Song {i}", 200))
                errs += bp.errored
        self.assertEqual(errs, 10)
        self.assertEqual(calls.count("login"), 1)


# --- Apostroph ---------------------------------------------

class TestApostrophIstKeineMehrzahl(unittest.TestCase):
    """Audit 30.11.2026 (beatport.py:322): _plural_variant las
    "Let's Go" ('let s go') gegen 'Lets Go' als Einzahl/Mehrzahl; der echte
    Extended Mix ging ohne errored in die Skip-Liste."""

    FAELLE = (("Let's Go", "Lets Go", "lets-go"),
              ("Brother's Keeper", "Brothers Keeper", "brothers-keeper"),
              ("Ravers Anthem", "Raver's Anthem", "raver-s-anthem"),
              ("We Are The Ravers", "We Are The Raver's", "we-are-the-raver-s"),
              ("Nobody's Perfect - Radio Edit", "Nobodys Perfect", "nobodys-perfect"),
              ("Mothers Day", "Mother's Day", "mother-s-day"))

    def test_apostroph_variante_findet_extended_mix(self):
        for sp, bp_name, slug in self.FAELLE:
            with self.subTest(sp=sp, bp=bp_name):
                res = _find(sp, 200, [_tr(1, "Extended Mix", 400, name=bp_name)])
                self.assertEqual(res, ((_url(slug, 1), 400), False))

    def test_waechter_echte_mehrzahl_bleibt_fremd(self):
        for sp, bp_name in (("Warrior", "Warriors"), ("Ghost", "Ghosts"),
                            ("Believe", "Believer"), ("Lover", "Lovers"), ("Dreamer", "Dreamers")):
            with self.subTest(sp=sp, bp=bp_name):
                res, _err = _find(sp, 200, [_tr(1, "Extended Mix", 400, name=bp_name)])
                self.assertIsNone(res)


# --- VIP mit Mix-Wort ---------------------------------------------

class TestEigenerVipMitMixWort(unittest.TestCase):
    """Audit 30.11.2026 (beatport.py:245): 'Song (Artist X VIP Mix)'
    gegen Beatport 'VIP Mix' (und umgekehrt 'VIP Mix' gegen 'Artist X VIP')
    scheiterte an der Varianten-Treue, bevor der eigene VIP-Autor wegfiel."""

    def test_eigener_vip_mit_mix_wort(self):
        for sp, mix in (("Song (Artist X VIP Mix)", "VIP Mix"),
                        ("Song (Artist X VIP Mix)", "Extended VIP Mix"),
                        ("Song - Artist X VIP Mix", "VIP Mix"),
                        ("Song (VIP Mix)", "Artist X VIP"),
                        ("Song (VIP Edit)", "Artist X VIP")):
            with self.subTest(sp=sp, mix=mix):
                self.assertEqual(_find(sp, 200, [_tr(1, mix, 400)]), ((_url("song", 1), 400), False))

    def test_waechter_fremder_vip_bleibt_fremd(self):
        for sp, mix in (("Song (Kai VIP Mix)", "VIP Mix"),
                        ("Song (VIP Mix)", "Kai VIP"),
                        ("Song (Artist X VIP Mix)", "Extended Mix")):
            with self.subTest(sp=sp, mix=mix):
                res, _err = _find(sp, 200, [_tr(1, mix, 400)])
                self.assertIsNone(res)


# --- Re-Edit ------------------------------------------------------

class TestReEditIstEigeneFassung(unittest.TestCase):
    """Audit 30.11.2026 (beatport.py:765): variant_free kuerzte
    'Re-Edit' auf 'edit' (nur 're' galt als Variante), ein nackter Titel nahm
    die Re-Edit-Fassung als Upgrade."""

    def test_re_edit_ist_kein_upgrade(self):
        for mix in ("Re-Edit", "Kai Re-Edit", "Extended Re-Edit", "Re Edit"):
            with self.subTest(mix=mix):
                res, _err = _find("Song", 180, [_tr(2, mix, 410)])
                self.assertIsNone(res)

    def test_waechter_fremde_variante_ohne_standard_bleibt(self):
        for mix in ("Festival Extended Mix", "Techno Extended Mix", "Hardstyle Edit"):
            with self.subTest(mix=mix):
                self.assertEqual(_find("Song", 180, [_tr(2, mix, 410)]), ((_url("song", 2), 410), False))


# --- feat. --------------------------------------------------------

class TestFeatureGastIstKeinStillerRemixer(unittest.TestCase):
    """Audit 30.11.2026 (beatport.py:201): 'Song (feat. Kai)' mit Kai
    als Co-Artist galt als stiller Kai-Remix; der Kai Remix schlug den Extended
    Mix bzw. ersetzte das Original."""

    TITEL = ("Song (feat. Kai)", "Song [feat. Kai]", "Song (ft. Kai)", "Song - feat. Kai",
             "Song (featuring Kai)")

    def test_extended_mix_gewinnt(self):
        for sp in self.TITEL:
            with self.subTest(sp=sp):
                tracks = [_tr(1, "Extended Mix", 400), _tr(2, "Kai Remix", 410)]
                self.assertEqual(_find(sp, 180, tracks, ["Artist X", "Kai"]),
                                 ((_url("song", 1), 400), False))

    def test_remix_des_gasts_ersetzt_original_nicht(self):
        for sp in self.TITEL:
            with self.subTest(sp=sp):
                tracks = [_tr(1, "Original Mix", 180), _tr(2, "Kai Remix", 410)]
                res, _err = _find(sp, 180, tracks, ["Artist X", "Kai"])
                self.assertIsNone(res)

    def test_waechter_anderer_co_artist_bleibt_stiller_remixer(self):
        tracks = [_tr(1, "Extended Mix", 400), _tr(2, "Bob Remix", 410)]
        self.assertEqual(_find("Song (feat. Kai)", 180, tracks, ["Artist X", "Kai", "Bob"]),
                         ((_url("song", 2), 410), False))


# --- Collab-VIP ---------------------------------------------------

class TestNamenloserVipBeiCollab(unittest.TestCase):
    """Audit 30.11.2026 (beatport.py:201): bei mehreren Spotify-Artists
    lief 'Song (VIP)' in den Hidden-Remix-Pfad und der Beatport-VIP wurde als
    fremder Remix abgelehnt."""

    def test_collab_vip_findet_beatport_vip(self):
        for sp, mix in (("Song (VIP)", "VIP Mix"), ("Song - VIP", "Extended VIP Mix"),
                        ("Song [VIP]", "VIP"), ("Song - VIP", "Artist X VIP"),
                        ("Song (Artist X VIP)", "VIP Mix")):
            with self.subTest(sp=sp, mix=mix):
                tracks = [_tr(1, mix, 400, artists=("Artist X", "Y"))]
                self.assertEqual(_find(sp, 200, tracks, ["Artist X", "Y"]),
                                 ((_url("song", 1), 400), False))

    def test_waechter_vip_des_co_artists_bleibt_fremd(self):
        tracks = [_tr(1, "Y VIP", 400, artists=("Artist X", "Y"))]
        res, _err = _find("Song (VIP)", 200, tracks, ["Artist X", "Y"])
        self.assertIsNone(res)


if __name__ == "__main__":
    unittest.main()
