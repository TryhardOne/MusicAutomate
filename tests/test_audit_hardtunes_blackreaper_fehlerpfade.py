"""Hardtunes/Blackreaper: Fehlerseiten sind kein "nichts gefunden"
(Audit 30.11.2026, Regel: Netz-/Parserfehler und geblockte Antworten setzen
errored, sonst kommt der Track still in die Skip-Liste).

blackreaper.py:172, hardtunes.py:228: Seite ohne Produkt-Titel
bzw. ohne lesbare Laenge galt als "passt nicht"/"nicht laenger".
blackreaper.py:306/307: Drossel- oder Bot-Seite der Selenium-
Suche ergab [] ohne errored.
blackreaper.py:240: nur HTTP 429 brach die Abrufe ab.
hardtunes.py:195: 200-Bot-Abfrage der Suche ergab [] ohne errored.
"""

import unittest
from unittest import mock

import requests

from musicautomate.shops import blackreaper as br_mod
from musicautomate.shops import hardtunes as ht_mod
from musicautomate.shops.blackreaper import BlackreaperSearch
from musicautomate.shops.hardtunes import HardtunesSearch

BR_URL = "https://blackreaper.nl/products/artist-a-paranoia-extended-mix"
HT_URL = "https://www.hardtunes.com/tunes/angerfist-fire-extended-mix/1"


def _response(text, status=200):
    fake = mock.Mock(status_code=status, text=text)
    if status >= 400:
        fake.raise_for_status.side_effect = requests.HTTPError(f"{status} Error", response=fake)
    else:
        fake.raise_for_status = mock.Mock()
    return fake


def _br_page(html, log=None):
    br = BlackreaperSearch(log=log)
    with mock.patch.object(br, "_search", return_value=[BR_URL]), \
         mock.patch.object(br_mod.requests, "get", return_value=_response(html)):
        result = br.find_upgrade("Artist A", "Paranoia", 200)
    return br, result


class _FakeElement:
    def __init__(self, href):
        self._href = href

    def get_attribute(self, name):
        return self._href if name == "href" else None


class _FakeDriver:
    def __init__(self, status=200, title="Search: 0 results", hrefs=(), script_error=False):
        self.status = status
        self.title = title
        self.hrefs = list(hrefs)
        self.script_error = script_error

    def set_page_load_timeout(self, _seconds):
        pass

    def get(self, _url):
        pass

    def execute_script(self, _script):
        if self.script_error:
            raise RuntimeError("kein Navigation Timing")
        return self.status

    def find_elements(self, _by, _tag):
        return [_FakeElement(h) for h in self.hrefs]


def _br_search(driver, log=None):
    br = BlackreaperSearch(log=log)
    with mock.patch.object(br_mod, "make_firefox_driver", return_value=driver), \
         mock.patch.object(br_mod, "safe_quit_driver"), \
         mock.patch.object(br_mod.time, "sleep"), \
         mock.patch.object(br_mod.requests, "get", return_value=_response("<h1>Fremd - Anderes</h1>")) as get:
        result = br.find_upgrade("Artist A", "Paranoia", 200)
    return br, result, get


class TestBlackreaperProduktseite(unittest.TestCase):
    def test_seite_ohne_produkt_titel_ist_ein_fehler(self):
        """Audit 30.11.2026, blackreaper.py:172: eine 200-Seite ohne h1/title
        (Bot-Abfrage, Layout-Umbau) galt als "passt nicht", errored blieb
        False und der Track kam in die Skip-Liste."""
        br, result = _br_page("<html><body>Verifying your connection...</body></html>")
        self.assertIsNone(result)
        self.assertTrue(br.errored)

    def test_bot_abfrage_mit_titel_ist_ein_fehler(self):
        """Audit 30.11.2026, blackreaper.py:172: die
        Bot-Abfrage mit <title> lief als "Artist passt nicht" durch."""
        lines = []
        br, result = _br_page("<html><head><title>Your connection needs to be verified</title></head>"
                              "<body>Please wait</body></html>", log=lines.append)
        self.assertIsNone(result)
        self.assertTrue(br.errored)
        self.assertIn("Blackreaper: kein Produkt-Titel auf der Seite", lines)

    def test_produktseite_ohne_h1_mit_produkt_markup_wird_weiter_gelesen(self):
        html = ('<html><head><meta property="og:type" content="product">'
                "<title>Artist A - Paranoia (Extended Mix)</title></head><body></body></html>")
        br, result = _br_page(html)
        self.assertEqual(result, BR_URL)
        self.assertFalse(br.errored)


class TestBlackreaperSuchseite(unittest.TestCase):
    def test_drosselseite_der_suche_ist_ein_fehler(self):
        """Audit 30.11.2026, blackreaper.py:307: die 429-Seite der Selenium-
        Suche hatte keine /products/-Links und galt als "keine Treffer"."""
        for status in (429, 430, 403, 503):
            with self.subTest(status=status):
                br, result, get = _br_search(_FakeDriver(status=status, title="Too Many Requests"))
                self.assertIsNone(result)
                self.assertTrue(br.errored)
                self.assertEqual(get.call_count, 0)

    def test_bot_abfrage_der_suche_ist_ein_fehler(self):
        """Audit 30.11.2026, blackreaper.py:306: eine 200-Verifizierungsseite
        ohne Links war von echten Null-Treffern nicht zu unterscheiden."""
        for title in ("Just a moment...", "Your connection needs to be verified", "Attention Required! | Cloudflare"):
            with self.subTest(title=title):
                br, result, _get = _br_search(_FakeDriver(status=200, title=title))
                self.assertIsNone(result)
                self.assertTrue(br.errored)

    def test_echte_null_treffer_bleiben_vollstaendig(self):
        for driver in (_FakeDriver(status=200), _FakeDriver(status=None), _FakeDriver(script_error=True),
                       _FakeDriver(status=404)):
            with self.subTest(status=driver.status, script_error=driver.script_error):
                br, result, _get = _br_search(driver)
                self.assertIsNone(result)
                self.assertFalse(br.errored)

    def test_treffer_werden_weiter_abgerufen(self):
        hit = "https://blackreaper.nl/products/artist-a-paranoia-extended-mix"
        br, result, get = _br_search(_FakeDriver(status=200, title="Search: 1 result", hrefs=[hit]))
        self.assertEqual(get.call_count, 1)
        self.assertFalse(br.errored)


class TestBlackreaperSperreBrichtAb(unittest.TestCase):
    LINKS = ["https://blackreaper.nl/products/artist-paranoia",
             "https://blackreaper.nl/products/other-paranoia-remix",
             "https://blackreaper.nl/products/third-paranoia"]

    def test_bot_sperre_bricht_ab_wie_429(self):
        """Audit 30.11.2026, blackreaper.py:240: bei 430 (Shopify-Bot-Sperre)
        und 403 wurden alle Kandidaten weiter abgerufen."""
        for status in (430, 403):
            with self.subTest(status=status):
                # Seit der dritten Welle ruht Blackreaper nach einer Sperre fuer
                # den Lauf; jeder Durchlauf hier steht fuer einen eigenen Lauf.
                BlackreaperSearch._rest_pool = None
                lines = []
                br = BlackreaperSearch(log=lines.append)
                with mock.patch.object(br, "_search", return_value=self.LINKS), \
                     mock.patch.object(br_mod.requests, "get", return_value=_response("", status)) as get, \
                     mock.patch.object(br_mod.traceback, "print_exc"):
                    self.assertIsNone(br.find_upgrade("Artist", "Paranoia", 200))
                self.assertEqual(get.call_count, 1)
                self.assertTrue(br.errored)
                self.assertIn(f"Blackreaper: Shop sperrt Anfragen (HTTP {status}) – nicht mehr geprüfte Kandidaten: 2",
                              lines)


class TestHardtunesFehlerseiten(unittest.TestCase):
    def test_tunes_seite_ohne_laenge_ist_ein_fehler(self):
        """Audit 30.11.2026, hardtunes.py:228: ohne mm:ss auf der Seite war
        length None, das ergab "nicht laenger" ohne errored — der richtige
        Extended Mix ging still verloren."""
        lines = []
        ht = HardtunesSearch(log=lines.append)
        html = "<html><body><h1>Angerfist - Fire (Extended Mix)</h1><p>Length: 5m 12s</p></body></html>"
        with mock.patch.object(ht, "_search", return_value=[HT_URL]), \
             mock.patch.object(ht_mod.requests, "get", return_value=_response(html)):
            result = ht.find_upgrade("Angerfist", "Fire", 200)
        self.assertIsNone(result)
        self.assertTrue(ht.errored)
        self.assertIn("Hardtunes: Länge nicht lesbar", lines)

    def test_falscher_titel_ohne_laenge_bleibt_kein_fehler(self):
        ht = HardtunesSearch()
        html = "<html><body><h1>Angerfist - Fire Rages On (Extended Mix)</h1></body></html>"
        with mock.patch.object(ht, "_search", return_value=[HT_URL]), \
             mock.patch.object(ht_mod.requests, "get", return_value=_response(html)):
            self.assertIsNone(ht.find_upgrade("Angerfist", "Fire", 200))
        self.assertFalse(ht.errored)

    def test_bot_abfrage_der_suche_ist_ein_fehler(self):
        """Audit 30.11.2026, hardtunes.py:195: eine 200-Bot-Abfrage ('Just a
        moment...') ohne /tunes/-Links galt als "keine Treffer"."""
        for title in ("Just a moment...", "Attention Required! | Cloudflare"):
            with self.subTest(title=title):
                ht = HardtunesSearch()
                html = f"<html><head><title>{title}</title></head><body>Checking your browser</body></html>"
                with mock.patch.object(ht_mod.requests, "get", return_value=_response(html)), \
                     mock.patch.object(ht_mod.traceback, "print_exc"):
                    self.assertIsNone(ht.find_upgrade("Angerfist", "Fire", 200))
                self.assertTrue(ht.errored)

    def test_echte_null_treffer_bleiben_vollstaendig(self):
        # Umgestellt 04.12.2026: die Seite traegt das Trefferfeld
        # einer echten Hardtunes-Suchseite (panel-artists, 'Search results');
        # eine Seite ohne jeden Rahmen ist seitdem kein Beleg fuer 0 Treffer.
        ht = HardtunesSearch()
        html = ("<html><head><title>Search - Hardtunes</title></head><body>"
                '<div class="panel panel-default panel-artists"><h1>Search results</h1></div>No results</body></html>')
        with mock.patch.object(ht_mod.requests, "get", return_value=_response(html)):
            self.assertIsNone(ht.find_upgrade("Angerfist", "Fire", 200))
        self.assertFalse(ht.errored)


if __name__ == "__main__":
    unittest.main()
