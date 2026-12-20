"""Audit 30.11.2026, hypeddit.py:194/240/280: Abrufschleife,
DDG-Teilantworten und die Zaehl-Logzeile der Hypeddit-Suche."""

import unittest
from unittest import mock

import requests

from musicautomate.shops import hypeddit as hyp_mod
from musicautomate.shops.hypeddit import HypedditSearch


def _urls(n):
    return [f"https://hypeddit.com/a/t{i}" for i in range(n)]


def _http_error(status):
    resp = mock.Mock(status_code=status, text="")
    err = requests.HTTPError(f"{status} Client Error", response=resp)
    resp.raise_for_status.side_effect = err
    return resp


class _NoSleep(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(hyp_mod.time, "sleep", lambda *a, **k: None)
        p.start()
        self.addCleanup(p.stop)


class TestAbbruchBeiSperre(_NoSleep):
    def _lauf(self, **get_mock):
        hs = HypedditSearch()
        with mock.patch.object(hs, "_ddg_search", return_value=_urls(30)), \
             mock.patch.object(hyp_mod.requests, "get", **get_mock) as get:
            url = hs.find_track_url("A", "B - Original Mix")
        return hs, url, get.call_count

    def test_429_bricht_ab(self):
        """Audit 30.11.2026, hypeddit.py:240: nach einem 429 wurden trotzdem
        alle 30 Kandidaten abgerufen."""
        hs, url, calls = self._lauf(return_value=_http_error(429))
        self.assertIsNone(url)
        self.assertTrue(hs.errored)
        self.assertEqual(calls, 1)

    def test_403_bricht_ab(self):
        """Audit 30.11.2026, hypeddit.py:240: Cloudflare-403 hielt die Sperre
        mit 29 weiteren Abrufen aufrecht."""
        hs, _, calls = self._lauf(return_value=_http_error(403))
        self.assertTrue(hs.errored)
        self.assertEqual(calls, 1)

    def test_timeout_bricht_ab(self):
        """Audit 30.11.2026, hypeddit.py:240: haengender Server kostete bis
        30 x 20 s."""
        hs, _, calls = self._lauf(side_effect=requests.Timeout("timeout"))
        self.assertTrue(hs.errored)
        self.assertEqual(calls, 1)

    def test_404_bricht_nicht_ab(self):
        """Geloeschte Seiten sind kein Sperrsignal: weiter abrufen, kein errored."""
        hs, _, calls = self._lauf(return_value=_http_error(404))
        self.assertFalse(hs.errored)
        self.assertEqual(calls, 30)

    def test_einzelner_500_bricht_nicht_ab(self):
        """Eine einzelne kaputte Seite stoppt die Suche nicht (sonst fiele ein
        dahinter liegendes Gate bei jedem Lauf weg)."""
        hs, _, calls = self._lauf(return_value=_http_error(500))
        self.assertTrue(hs.errored)
        self.assertEqual(calls, 30)


class TestFruehesEndeBeiExaktemTreffer(_NoSleep):
    def test_exakter_erster_kandidat_beendet_abrufe(self):
        """Audit 30.11.2026, hypeddit.py:240: obwohl der erste Kandidat schon
        das exakte Gate war, wurden alle 30 Kandidaten abgerufen."""
        hs = HypedditSearch()
        calls = []

        def fetch(u):
            calls.append(u)
            return {"title": "Recalibrate", "artist": "Kaiserdisco", "genre": "",
                    "uid": u, "has_download": True}

        hs._fetch_track_info = fetch
        with mock.patch.object(hs, "_ddg_search", return_value=_urls(30)):
            url = hs.find_track_url("Kaiserdisco", "Recalibrate")
        self.assertEqual(url, _urls(1)[0])
        self.assertEqual(len(calls), 1)

    def test_pass_2_treffer_beendet_nicht(self):
        """Nur Pass 1 beendet frueh: ein spaeterer Pass-1-Treffer hat Vorrang."""
        hs = HypedditSearch()
        urls = _urls(3)
        infos = {
            urls[0]: {"title": "Kaiserdisco - Recalibrate", "artist": "Uploader"},
            urls[1]: {"title": "Other", "artist": "Other"},
            urls[2]: {"title": "Recalibrate", "artist": "Kaiserdisco"},
        }
        calls = []

        def fetch(u):
            calls.append(u)
            return dict(infos[u], genre="", uid=u, has_download=True)

        hs._fetch_track_info = fetch
        with mock.patch.object(hs, "_ddg_search", return_value=urls):
            url = hs.find_track_url("Kaiserdisco", "Recalibrate")
        self.assertEqual(url, urls[2])
        self.assertEqual(len(calls), 3)

    def test_search_ohne_find_liefert_alle(self):
        """search() als oeffentliche API liefert weiter alle Gates."""
        hs = HypedditSearch()
        hs._fetch_track_info = lambda u: {"title": "Recalibrate", "artist": "Kaiserdisco",
                                          "genre": "", "uid": u, "has_download": True}
        with mock.patch.object(hs, "_ddg_search", return_value=_urls(5)):
            self.assertEqual(len(hs.search("Kaiserdisco Recalibrate")), 5)


class _FakeDDGS:
    results = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def text(self, q, max_results=30):
        return list(self.results)


class TestDdgTeilantwort(_NoSleep):
    def _ddg(self, results):
        hs = HypedditSearch()
        fake = type("F", (_FakeDDGS,), {"results": results})
        with mock.patch.object(hyp_mod, "DDGS", fake):
            urls = hs._ddg_search("Kaiserdisco Recalibrate")
        return hs, urls

    def test_nur_wikipedia_treffer_ist_unvollstaendig(self):
        """Audit 30.11.2026, hypeddit.py:194: waren alle Web-Engines gedrosselt
        und lieferte nur Wikipedia einen Artikel, galt die Suche als
        vollstaendig (errored=False) und der Track kam in die Skip-Liste."""
        hs, urls = self._ddg([{"href": "https://en.wikipedia.org/wiki/Kaiserdisco"}])
        self.assertEqual(urls, [])
        self.assertTrue(hs.errored)

    def test_nur_grokipedia_treffer_ist_unvollstaendig(self):
        hs, _ = self._ddg([{"href": "https://grokipedia.com/page/Kaiserdisco"}])
        self.assertTrue(hs.errored)

    def test_web_treffer_ohne_gate_ist_vollstaendig(self):
        hs, urls = self._ddg([{"href": "https://en.wikipedia.org/wiki/Kaiserdisco"},
                              {"href": "https://www.beatport.com/artist/kaiserdisco/1"}])
        self.assertEqual(urls, [])
        self.assertFalse(hs.errored)

    def test_teilantwort_einer_web_engine_gilt_als_vollstaendig(self):
        """Audit 30.11.2026, hypeddit.py:194 (bewusst offen): ddgs
        meldet den Ausfall einzelner Engines nicht. Liefert eine Web-Engine
        Treffer, gilt die Suche als vollstaendig (bekannte Grenze, wie bei
        Bandcamp)."""
        hs, urls = self._ddg([{"href": "https://hypeddit.com/kaiserdisco/recalibrate"}])
        self.assertEqual(urls, ["https://hypeddit.com/kaiserdisco/recalibrate"])
        self.assertFalse(hs.errored)


class TestZaehlZeile(_NoSleep):
    def test_zaehlzeile_sagt_vor_abgleich(self):
        """Audit 30.11.2026, hypeddit.py:280: 'Hypeddit Free Downloads gefunden: 30'
        stand direkt vor 'Kein Match' und las sich wie 30 verlorene Funde."""
        logs = []
        hs = HypedditSearch(log=logs.append)
        hs._fetch_track_info = lambda u: {"title": "B (Original Mix)", "artist": "X",
                                          "genre": "", "uid": u, "has_download": True}
        with mock.patch.object(hs, "_ddg_search", return_value=_urls(3)), \
             mock.patch.object(hyp_mod, "t", side_effect=lambda s: s):
            hs.search("A B")
        self.assertFalse(any("Free Downloads gefunden" in line for line in logs), logs)
        self.assertTrue(any("vor Abgleich" in line for line in logs), logs)


if __name__ == "__main__":
    unittest.main()
