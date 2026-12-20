"""Blackreaper hinter der Cloudflare-Pruefung (12.12.2026).

Anlass: Suchen wurden staendig als unvollstaendig gemeldet. Log eines
solchen Laufs (Version 1.18): der ERSTE
Abruf einer Produktseite im Lauf endet mit "Blackreaper: Shop sperrt Anfragen
(HTTP 403)", danach "Blackreaper ruht für den Rest des Laufs" - drei von sechs
Tracks "Unvollständig".

Gemessen am 12.12.2026 (zwei einzelne Abrufe): blackreaper.nl
beantwortet jeden Abruf OHNE Browser - Produktseite und /products/<handle>.js -
mit HTTP 403, Kopfzeile 'cf-mitigated: challenge', Titel 'Verifying your
connection...'. Am 04.12.2026 ging derselbe Abruf noch. Im Browser der App
(derselbe, der die Suchseite laedt) kommt die Produktseite mit HTTP 200 samt
eingebetteten Varianten, und die .js laesst sich aus der Seite heraus per
fetch lesen.

Darum: Wird ein Abruf ohne Browser mit der Pruefseite beantwortet, laufen
Produktseiten und Varianten fuer den Rest des Laufs ueber den Browser der
Suche. Ohne Pruefseite bleibt alles wie bisher.

Dazu: Eine Suche OHNE Kandidaten ist vollstaendig, auch wenn Blackreaper
gerade wegen eines anderen Tracks ruht (Log 12.12.2026, [4/6]: "FOUND LINKS:
0", drei Sekunden spaeter "ruht nach einer Sperre - Suche unvollständig").

Kein Netz: Browser und Abrufe sind Attrappen.
"""

import unittest
from unittest import mock
from urllib.parse import urlparse

import requests
from requests.structures import CaseInsensitiveDict

from musicautomate.shops import blackreaper as br_mod
from musicautomate.shops import utils as shop_utils
from musicautomate.shops.blackreaper import BlackreaperSearch
from tests.test_audit_2026_12_04_blackreaper import BASE, STD_VARIANTS, _page, _resp, _without_meta
from tests.test_audit_welle3_blackreaper import REST_LINE, _FakeElement

HIT = BASE + "artist-paranoia?_pos=1&_sid=x&_ss=r"
OTHER = BASE + "artist-paranoia-vip?_pos=2&_sid=x&_ss=r"
HIT_PATH = "/products/artist-paranoia"
OTHER_PATH = "/products/artist-paranoia-vip"
PARANOIA = _page("Artist - Paranoia", STD_VARIANTS, handle="artist-paranoia")
CHALLENGE_TITLE = "Verifying your connection..."
CHALLENGE_HTML = "<html><head><title>" + CHALLENGE_TITLE + "</title></head><body></body></html>"
SEARCH_TITLE = 'Search: 2 results found for "Artist paranoia" – Black Reaper'
EMPTY_TITLE = 'Search: 0 results found for "Artist paranoia" – Black Reaper'
BROWSER_LINE = "Cloudflare"


def _challenge(status=403):
    """Antwort ohne Browser, wie am 12.12.2026 gemessen."""
    fake = mock.Mock(status_code=status, text=CHALLENGE_HTML)
    fake.headers = CaseInsensitiveDict({"Cf-Mitigated": "challenge", "Server": "cloudflare"})
    fake.raise_for_status.side_effect = requests.HTTPError(f"{status} Error", response=fake)
    return fake


class _Browser:
    """Selenium-Attrappe. pages: Pfad -> HTML | Status (int) | (Runden mit
    Pruefseite, HTML); js: Pfad der .js -> Antwort von execute_async_script."""

    def __init__(self, hrefs=(HIT, OTHER), pages=None, js=None, search_title=SEARCH_TITLE):
        self.hrefs = list(hrefs)
        self.pages = dict(pages or {})
        self.js = dict(js or {})
        self.search_title = search_title
        self.gets, self.fetches = [], []
        self.current_url = "about:blank"
        self.page_source = ""
        self.status = 200
        self._title = ""
        self._challenge_rounds = 0
        self.on_get = None

    @property
    def title(self):
        if self._challenge_rounds > 0:
            self._challenge_rounds -= 1
            return CHALLENGE_TITLE
        return self._title

    def set_page_load_timeout(self, _seconds):
        pass

    def set_script_timeout(self, _seconds):
        pass

    def get(self, url):
        self.gets.append(url)
        self.current_url = url
        self._challenge_rounds = 0
        if self.on_get:
            self.on_get(url)
        path = urlparse(url).path
        if path == "/search":
            self.status, self._title, self.page_source = 200, self.search_title, "<html></html>"
            return
        page = self.pages.get(path, _page("Fremd - Anderes", STD_VARIANTS))
        if isinstance(page, int):
            self.status = page
            self._title = CHALLENGE_TITLE if page == 403 else "Fehler"
            self.page_source = CHALLENGE_HTML if page == 403 else "<html><head><title>Fehler</title></head></html>"
            if page == 403:
                self._challenge_rounds = 10 ** 6
            return
        if isinstance(page, tuple):
            self._challenge_rounds, page = page
        self.status, self.page_source = 200, page
        self._title = page.split("<title>")[1].split("</title>")[0] if "<title>" in page else ""

    def execute_script(self, _script):
        return self.status

    def execute_async_script(self, _script, url):
        self.fetches.append(url)
        return self.js.get(urlparse(url).path, {"status": 404, "text": ""})

    def find_elements(self, _by, _tag):
        if urlparse(self.current_url).path != "/search":
            return []
        return [_FakeElement(h) for h in self.hrefs]


class _Run:
    """Ein Track ueber den ganzen Weg; die Attrappen bleiben ueber mehrere
    Tracks stehen (ein Finder-Lauf)."""

    def __init__(self, get=None, browsers=None):
        self.requested = []
        self._get = get or (lambda url, **_kw: _challenge())
        self.browsers = list(browsers or [])
        self.made, self.quit, self.sleeps = [], [], []

    def _make(self, *_a, **_kw):
        browser = self.browsers.pop(0) if self.browsers else _Browser(pages={HIT_PATH: PARANOIA})
        self.made.append(browser)
        return browser

    def _requests_get(self, url, **kw):
        self.requested.append(url)
        return self._get(url, **kw)

    def track(self, artist="Artist", title="Paranoia", length=200):
        lines = []
        br = BlackreaperSearch(log=lines.append)
        with mock.patch.object(br_mod, "make_firefox_driver", side_effect=self._make), \
             mock.patch.object(br_mod, "safe_quit_driver", side_effect=self.quit.append), \
             mock.patch.object(br_mod.time, "sleep", side_effect=self.sleeps.append), \
             mock.patch.object(br_mod.requests, "get", side_effect=self._requests_get), \
             mock.patch.object(br_mod.traceback, "print_exc"):
            result = br.find_upgrade(artist, title, length)
        return br, result, lines


class TestPruefseiteFuehrtInDenBrowser(unittest.TestCase):
    def test_erster_track_findet_ueber_den_browser(self):
        """Der Fall aus dem Log: frueher 403 -> Rast -> unvollstaendig."""
        run = _Run()
        br, result, lines = run.track()
        self.assertEqual(result, HIT, lines)
        self.assertFalse(br.errored, lines)
        self.assertFalse(BlackreaperSearch._is_resting())
        self.assertEqual(len(run.requested), 1, "genau ein Abruf ohne Browser, dann nie wieder")
        self.assertEqual(urlparse(run.requested[0]).path, HIT_PATH)
        self.assertEqual(sum(BROWSER_LINE in line for line in lines), 1, lines)
        # Suche im ersten Browser (schon geschlossen, als die Pruefseite kam),
        # Produktseite im zweiten; beide werden geschlossen.
        self.assertEqual(len(run.made), 2)
        self.assertEqual(run.quit, run.made)
        self.assertEqual([urlparse(u).path for u in run.made[1].gets], [HIT_PATH])
        self.assertEqual(run.made[1].gets[0], HIT, "die Adresse aus der Suche, unveraendert")

    def test_folgende_tracks_ohne_abruf_am_browser_vorbei(self):
        run = _Run()
        run.track()
        made_before, quit_before = len(run.made), len(run.quit)
        br, result, lines = run.track()
        self.assertEqual(result, HIT, lines)
        self.assertFalse(br.errored)
        self.assertEqual(len(run.requested), 1, "kein zweiter Abruf ohne Browser im selben Lauf")
        self.assertEqual(len(run.made) - made_before, 1, "EIN Browser fuer Suche und Produktseite")
        browser = run.made[-1]
        self.assertEqual([urlparse(u).path for u in browser.gets], ["/search", HIT_PATH])
        self.assertEqual(run.quit[quit_before:], [browser], "nach der Produktseite geschlossen, genau einmal")
        self.assertEqual(sum(BROWSER_LINE in line for line in lines), 0, "der Hinweis kommt einmal je Lauf")

    def test_ohne_kandidaten_bleibt_kein_browser_offen(self):
        run = _Run()
        run.track()
        run.browsers = [_Browser(hrefs=(), search_title=EMPTY_TITLE)]
        br, result, _lines = run.track()
        self.assertIsNone(result)
        self.assertFalse(br.errored)
        self.assertEqual(run.quit[-1:], run.made[-1:])
        self.assertEqual(len(run.quit), len(run.made))

    def test_neuer_lauf_versucht_es_wieder_ohne_browser(self):
        run = _Run()
        run.track()
        with mock.patch.object(shop_utils, "_DRIVER_SEMAPHORE", object()):
            run.track()
        self.assertEqual(len(run.requested), 2)

    def test_ohne_pruefseite_bleibt_alles_wie_bisher(self):
        run = _Run(get=lambda url, **_kw: _resp(PARANOIA))
        br, result, lines = run.track()
        self.assertEqual(result, HIT, lines)
        self.assertEqual(len(run.made), 1, "nur der Browser der Suche")
        self.assertEqual([urlparse(u).path for u in run.made[0].gets], ["/search"])
        self.assertEqual(sum(BROWSER_LINE in line for line in lines), 0)
        run.track()
        self.assertEqual(len(run.requested), 2, "weiter ohne Browser")

    def test_403_ohne_pruefseiten_kopf_bleibt_eine_sperre(self):
        run = _Run(get=lambda url, **_kw: _resp("", 403))
        br, result, lines = run.track()
        self.assertIsNone(result)
        self.assertTrue(br.errored)
        self.assertTrue(BlackreaperSearch._is_resting(), lines)
        self.assertEqual(len(run.made), 1, "kein Browser fuer die Produktseite")

    def test_pruefseite_mit_anderem_status(self):
        """Cloudflare schickt die Pruefseite auch mit 503; entscheidend ist der Kopf."""
        run = _Run(get=lambda url, **_kw: _challenge(503))
        br, result, lines = run.track()
        self.assertEqual(result, HIT, lines)
        self.assertFalse(br.errored)


class TestBrowserAntworten(unittest.TestCase):
    def _second_track(self, browser):
        """Lauf, in dem der Browser schon noetig ist; liefert den zweiten Track."""
        run = _Run()
        run.track()
        run.browsers = [browser]
        run.sleeps.clear()
        return run, run.track()

    def test_pruefseite_loest_sich_im_browser_nach_einigen_sekunden(self):
        browser = _Browser(pages={HIT_PATH: (3, PARANOIA)})
        run, (br, result, lines) = self._second_track(browser)
        self.assertEqual(result, HIT, lines)
        self.assertFalse(br.errored)
        self.assertEqual(run.sleeps.count(1), 3, run.sleeps)

    def test_pruefseite_bleibt_auch_im_browser_dann_sperre(self):
        browser = _Browser(pages={HIT_PATH: 403})
        run, (br, result, lines) = self._second_track(browser)
        self.assertIsNone(result)
        self.assertTrue(br.errored)
        self.assertTrue(BlackreaperSearch._is_resting(), lines)
        self.assertTrue(any("HTTP 403" in line for line in lines), lines)
        self.assertEqual(run.sleeps.count(1), BlackreaperSearch.CHALLENGE_WAIT_S, "begrenztes Warten")
        self.assertEqual([urlparse(u).path for u in browser.gets], ["/search", HIT_PATH], "kein weiterer Kandidat")
        self.assertEqual(run.quit[-1], browser)
        _br2, _result2, lines2 = run.track()
        self.assertEqual(lines2, [REST_LINE])

    def test_404_im_browser_ist_kein_fehler_und_der_naechste_kandidat_wird_geprueft(self):
        browser = _Browser(pages={HIT_PATH: 404, OTHER_PATH: _page("Artist - Paranoia", STD_VARIANTS)})
        _run, (br, result, lines) = self._second_track(browser)
        self.assertEqual(result, OTHER, lines)
        self.assertFalse(br.errored)
        self.assertTrue(any("existiert nicht mehr (HTTP 404)" in line for line in lines), lines)

    def test_500_im_browser_ist_ein_fehler_nur_dieses_kandidaten(self):
        browser = _Browser(pages={HIT_PATH: 500, OTHER_PATH: _page("Fremd - Anderes", STD_VARIANTS)})
        _run, (br, result, lines) = self._second_track(browser)
        self.assertIsNone(result)
        self.assertTrue(br.errored)
        self.assertFalse(BlackreaperSearch._is_resting())
        self.assertEqual([urlparse(u).path for u in browser.gets], ["/search", HIT_PATH, OTHER_PATH])

    def test_429_im_browser_ist_eine_sperre(self):
        browser = _Browser(pages={HIT_PATH: 429})
        _run, (br, result, lines) = self._second_track(browser)
        self.assertIsNone(result)
        self.assertTrue(br.errored)
        self.assertTrue(BlackreaperSearch._is_resting(), lines)

    def test_browser_wird_auch_nach_einem_absturz_geschlossen(self):
        browser = _Browser(pages={HIT_PATH: PARANOIA})

        def boom(url):
            if urlparse(url).path == HIT_PATH:
                raise RuntimeError("Browser weg")

        browser.on_get = boom
        run, (br, result, lines) = self._second_track(browser)
        self.assertIsNone(result)
        self.assertTrue(br.errored)
        self.assertFalse(BlackreaperSearch._is_resting(), "ein Absturz ist keine Sperre")
        self.assertEqual(run.quit[-1], browser)
        self.assertEqual(len(run.quit), len(run.made))


class TestVariantenImBrowser(unittest.TestCase):
    """Fehlen die Varianten in der Seite, kommt /products/<handle>.js - im
    Browser-Betrieb per fetch aus der geladenen Produktseite."""

    JS_PATH = "/products/artist-paranoia.js"

    def _track(self, js):
        run = _Run()
        run.track()
        browser = _Browser(pages={HIT_PATH: _without_meta(PARANOIA)}, js={self.JS_PATH: js} if js is not None else {})
        run.browsers = [browser]
        return run, browser, run.track()

    def test_varianten_per_fetch_aus_der_seite(self):
        import json
        text = json.dumps({"variants": [{"public_title": name} for name in STD_VARIANTS]})
        run, browser, (br, result, lines) = self._track({"status": 200, "text": text})
        self.assertEqual(result, HIT, lines)
        self.assertFalse(br.errored)
        self.assertEqual(browser.fetches, ["https://blackreaper.nl" + self.JS_PATH])
        self.assertEqual(len(run.requested), 1, "die .js geht nicht am Browser vorbei")

    def test_js_404_heisst_varianten_nicht_lesbar(self):
        _run, _browser, (br, result, lines) = self._track({"status": 404, "text": ""})
        self.assertIsNone(result)
        self.assertTrue(br.errored)
        self.assertFalse(BlackreaperSearch._is_resting())
        self.assertTrue(any("Varianten nicht lesbar" in line for line in lines), lines)

    def test_js_kaputt_heisst_varianten_nicht_lesbar(self):
        _run, _browser, (br, result, lines) = self._track({"status": 200, "text": "<html>kein json"})
        self.assertIsNone(result)
        self.assertTrue(br.errored)
        self.assertFalse(BlackreaperSearch._is_resting())

    def test_js_429_ist_eine_sperre(self):
        _run, _browser, (br, result, lines) = self._track({"status": 429, "text": ""})
        self.assertIsNone(result)
        self.assertTrue(br.errored)
        self.assertTrue(BlackreaperSearch._is_resting(), lines)

    def test_js_netzfehler_ist_ein_fehler_ohne_rast(self):
        _run, _browser, (br, result, lines) = self._track({"error": "TypeError: NetworkError"})
        self.assertIsNone(result)
        self.assertTrue(br.errored)
        self.assertFalse(BlackreaperSearch._is_resting())

    def test_pruefseite_erst_bei_der_js(self):
        """Produktseite kam noch ohne Browser, die .js schon nicht mehr: der
        Browser oeffnet erst die Produktseite (gleiche Herkunft), dann fetch."""
        import json
        text = json.dumps({"variants": [{"public_title": name} for name in STD_VARIANTS]})

        def get(url, **_kw):
            return _challenge() if urlparse(url).path.endswith(".js") else _resp(_without_meta(PARANOIA))

        run = _Run(get=get, browsers=[_Browser(), _Browser(js={self.JS_PATH: {"status": 200, "text": text}})])
        br, result, lines = run.track()
        self.assertEqual(result, HIT, lines)
        self.assertFalse(br.errored)
        second = run.made[1]
        self.assertEqual([urlparse(u).path for u in second.gets], [HIT_PATH])
        self.assertEqual(second.fetches, ["https://blackreaper.nl" + self.JS_PATH])
        self.assertEqual(run.quit, run.made)


class TestSucheOhneKandidatenIstVollstaendig(unittest.TestCase):
    """Log 12.12.2026, [4/6]: die eigene Suche lief durch ("FOUND LINKS: 0"),
    ein paralleler Track hatte inzwischen die Sperre gemeldet - der Track
    galt als unvollstaendig, obwohl es nichts mehr abzurufen gab."""

    def _rest_during_search(self, browser):
        browser.on_get = lambda _url: BlackreaperSearch._rest()
        run = _Run(get=lambda url, **_kw: _resp(PARANOIA), browsers=[browser])
        return run, run.track()

    def test_leere_suche_waehrend_der_rast(self):
        run, (br, result, lines) = self._rest_during_search(_Browser(hrefs=(), search_title=EMPTY_TITLE))
        self.assertIsNone(result)
        self.assertFalse(br.errored, lines)
        self.assertNotIn(REST_LINE, lines)

    def test_treffer_die_nicht_zum_titel_passen_waehrend_der_rast(self):
        browser = _Browser(hrefs=(BASE + "atonement-trackpants-1?_pos=1&_sid=x&_ss=r",))
        run, (br, result, lines) = self._rest_during_search(browser)
        self.assertIsNone(result)
        self.assertFalse(br.errored, lines)
        self.assertEqual(run.requested, [])

    def test_mit_kandidaten_bleibt_es_unvollstaendig(self):
        run, (br, result, lines) = self._rest_during_search(_Browser())
        self.assertIsNone(result)
        self.assertTrue(br.errored)
        self.assertIn(REST_LINE, lines)
        self.assertEqual(run.requested, [], "kein Abruf mehr waehrend der Rast")

    def test_track_nach_der_sperre_startet_keinen_browser(self):
        """Unveraendert: ruht Blackreaper schon vor der Suche, wird gar nicht gesucht."""
        BlackreaperSearch._rest()
        run = _Run()
        br, result, lines = run.track()
        self.assertEqual((result, br.errored, lines), (None, True, [REST_LINE]))
        self.assertEqual(run.made, [])


if __name__ == "__main__":
    unittest.main()
