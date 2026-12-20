"""HTTP 200 ohne Daten in Bandcamp, Blackreaper, Hardtunes und Hypeddit
(Audit 04.12.2026: Skip-Listen-Vergiftung).

Anlass: Eine Suchseite bzw. Gate-Seite mit HTTP 200, die weder Treffer noch
einen Beleg fuer 'keine Treffer' zeigt (leere Seite, fremde Bot-/
Zwischenseite, Fehlerseite ohne den Seitenrahmen des Shops), galt als
vollstaendige Suche ohne Fund. Der Track kam still und dauerhaft in die
Skip-Liste.
Ursache: 0 Links wurde als 'keine Treffer' gelesen, ohne zu pruefen, ob die
Seite ueberhaupt die Suchseite (bzw. eine Hypeddit-Seite) war.
Absicht: '0 Treffer, Suche vollstaendig' nur, wenn die Seite erkennbar die
echte Seite des Shops ist; sonst errored (nicht in die Skip-Liste).
Gegenproben mit den echten Leerseiten: sie bleiben vollstaendig (sonst liefe
jeder Track ohne Shop-Eintrag fuer immer neu).

Echte Vorlagen (nur gelesen, nicht ausgefuehrt):
- Bandcamp: aufgezeichnete Suchseiten
  (Titel 'Search: <Anfrage> | Bandcamp', 12 Leerseiten);
- Blackreaper: Bot-Seite 'Verifying your connection...' (Echtlauf
  04.12.2026), Shopify-Leerseite 'Search: 0 results found for "..."';
- Hardtunes: Suchseiten T01/T02 (aufgezeichnet) und
  die Leerseiten der Kernstichprobe (K10/K16/K21/K22: nur die Top-10-Leiste);
- Hypeddit: tests/fixtures/hypeddit/benefice_sweat_freedl.html (Auszug der
  echten Gate-Seite vom 04.12.2026: nur die Elemente, die hypeddit.py liest).
Kein Netz.
"""

import os
import unittest
from unittest import mock

import requests

from musicautomate.shops import bandcamp as bc_mod
from musicautomate.shops import blackreaper as br_mod
from musicautomate.shops import hardtunes as ht_mod
from musicautomate.shops import hypeddit as hy_mod
from musicautomate.shops.bandcamp import BandcampSearch
from musicautomate.shops.blackreaper import BlackreaperSearch
from musicautomate.shops.hardtunes import HardtunesSearch
from musicautomate.shops.hypeddit import HypedditSearch

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


class _Driver:
    """Selenium-Ersatz fuer eine Suchseite: Titel, Quelltext, Anker, Status.
    no_results=True: die Seite traegt Bandcamps Leer-Meldung
    (#search-no-results, echt 04.12.2026; Welle 3, BC-04)."""

    def __init__(self, title, source="", hrefs=(), status=200, no_results=False):
        self._title, self._source, self._hrefs, self._status = title, source, list(hrefs), status
        self._no_results = no_results

    def set_page_load_timeout(self, seconds):
        pass

    def get(self, url):
        pass

    @property
    def title(self):
        return self._title

    @property
    def page_source(self):
        return self._source

    def execute_script(self, script):
        return self._status

    def find_elements(self, by, selector):
        if by == "id" and selector == "search-no-results":
            return [mock.Mock()] if self._no_results else []
        out = []
        for href in self._hrefs:
            a = mock.Mock()
            a.get_attribute.return_value = href
            a.text = ""
            out.append(a)
        return out


# ---------------------------------------------------------------- Bandcamp

MATTN_Q = "MATTN around the world la la la la la"


def _bandcamp(driver):
    BandcampSearch._search_blocked = False
    BandcampSearch._search_blocked_pool = None
    BandcampSearch._search_blocked_reason = None
    lines = []
    bc = BandcampSearch(log=lines.append)
    with mock.patch.object(bc_mod, "make_firefox_driver", return_value=driver), \
         mock.patch.object(bc_mod, "safe_quit_driver"), \
         mock.patch.object(bc_mod.time, "sleep"), \
         mock.patch.object(bc, "_discover", return_value=[]) as discover, \
         mock.patch.object(bc_mod.traceback, "print_exc"):
        result = bc.find_upgrade("MATTN", "Around The World (La La La La La)", 126, all_artists=["MATTN", "BEAUZ"])
    return bc, result, lines, discover


class TestBandcampLeerseite(unittest.TestCase):
    def tearDown(self):
        BandcampSearch._search_blocked = False
        BandcampSearch._search_blocked_pool = None
        BandcampSearch._search_blocked_reason = None

    def test_seite_ohne_suchseiten_titel_ist_unvollstaendig(self):
        """Welle 3 (BC-04): ohne Bandcamps Leer-Meldung nimmt so eine Seite
        zusaetzlich den Ersatzweg (nur dieser Track) und ist ohne Fund
        unvollstaendig; mit Leer-Meldung entscheidet weiter der Titel."""
        for title in ("", "Just a moment...", "Bandcamp", "Verifying you are human"):
            for no_results in (False, True):
                with self.subTest(title=title, no_results=no_results):
                    bc, result, lines, discover = _bandcamp(_Driver(title, no_results=no_results))
                    self.assertIsNone(result)
                    self.assertTrue(bc.errored, lines)
                    self.assertFalse(BandcampSearch._search_blocked, "keine Sperre fuer den Lauf")
                    if no_results:
                        self.assertFalse(discover.called)
                        self.assertTrue(any("nicht als Suchseite erkennbar" in line for line in lines), lines)
                    else:
                        self.assertTrue(discover.called)
                        self.assertTrue(any("weder Treffer noch" in line for line in lines), lines)

    def test_gegenprobe_echte_leerseite_bleibt_vollstaendig(self):
        """Echt (aufgezeichnete Suchseite): 'Search: MATTN around the world la la la la la
        | Bandcamp' mit 'No matching results'."""
        for title in (f"Search: {MATTN_Q} | Bandcamp", f"search:  {MATTN_Q.upper()}  |  bandcamp",
                      f"Suche: {MATTN_Q} | Bandcamp"):
            with self.subTest(title=title):
                bc, result, lines, _ = _bandcamp(_Driver(title, no_results=True))
                self.assertIsNone(result)
                self.assertFalse(bc.errored, lines)

    def test_gegenprobe_captcha_bleibt_ersatzweg(self):
        """Die echte Sperrseite ('Client Challenge') nimmt weiter den
        Ersatzweg (bekannte Entscheidung, nicht Teil dieser Regel)."""
        bc, result, lines, discover = _bandcamp(_Driver("Client Challenge", "<script src='/_fs-ch-1/x.js'>"))
        self.assertTrue(discover.called)
        self.assertFalse(bc.errored, lines)


# ------------------------------------------------------------- Blackreaper

def _blackreaper(driver):
    lines = []
    br = BlackreaperSearch(log=lines.append)
    with mock.patch.object(br_mod, "make_firefox_driver", return_value=driver), \
         mock.patch.object(br_mod, "safe_quit_driver"), \
         mock.patch.object(br_mod.time, "sleep"), \
         mock.patch.object(br_mod.requests, "get") as get:
        result = br.find_upgrade("The Rocketman", "Under My Skin", 177,
                                 all_artists=["The Rocketman", "Hannah Laing", "FELYN"])
    return br, result, lines, get


class TestBlackreaperLeerseite(unittest.TestCase):
    def test_seite_ohne_leer_hinweis_ist_unvollstaendig(self):
        for title, status in (("", None), ("", 200), ("Black Reaper", None), ("Black Reaper", 200),
                              ("Verifying your connection...", 200)):
            with self.subTest(title=title, status=status):
                br, result, lines, get = _blackreaper(_Driver(title, status=status))
                self.assertIsNone(result)
                self.assertTrue(br.errored, lines)
                self.assertFalse(get.called)

    def test_titel_meldet_treffer_aber_keine_links_ist_unvollstaendig(self):
        """Nachtrag: der Titel nennt die Anfrage,
        meldet aber Treffer. Ohne gelesene Produkt-Links (halb gerendert,
        anderes Theme) galt das als vollstaendige Suche ohne Treffer und der
        Track kam in die Skip-Liste. Die Anfrage im Titel reicht nur, wenn
        keine Trefferzahl ueber 0 dabeisteht."""
        for title in ('Search: 12 results found for "The Rocketman under my skin" – Black Reaper',
                      'Zoeken: 12 resultaten gevonden voor "The Rocketman under my skin"',
                      'Search: 1 result found for "The Rocketman under my skin" – Black Reaper',
                      "Search: 10 results"):
            with self.subTest(title=title):
                br, result, lines, get = _blackreaper(_Driver(title, status=None))
                self.assertIsNone(result)
                self.assertTrue(br.errored, lines)
                self.assertFalse(get.called)

    def test_gegenprobe_shopify_leerseite_bleibt_vollstaendig(self):
        for title in ('Search: 0 results found for "The Rocketman under my skin" – Black Reaper',
                      'Zoeken: 0 resultaten gevonden voor "The Rocketman under my skin"',
                      'Search: "The Rocketman under my skin" – Black Reaper',
                      "Search: 0 results"):
            with self.subTest(title=title):
                br, result, lines, _ = _blackreaper(_Driver(title, status=None))
                self.assertIsNone(result)
                self.assertFalse(br.errored, lines)


# --------------------------------------------------------------- Hardtunes

def _resp(text, status=200, url="https://www.hardtunes.com/search?search=x"):
    r = requests.Response()
    r.status_code = status
    r._content = text.encode("utf-8")
    r.url = url
    return r


_TOP10 = ('<div class="panel panel-default panel-releases"><div class="panel-heading">Top 10</div>'
          '<div class="row top-10-list top-10-list-small top-10-list-normal">'
          '<div class="col-xs-12 top-10-list-item"><p class="top-10-list-item-title">'
          '<a href="/tunes/unexist-time-to-say-goodbye-extended-mix/105330">Time To Say Goodbye</a></p></div>'
          "</div></div>")
_SIDEBAR = ('<div class="row release-list release-list-small release-list-normal">'
            '<a href="/releases/x/1">Release</a></div>')
_FRAME = "<html><head><title>MP3 and WAV downloads at Hardtunes</title></head><body>{}</body></html>"


def _hardtunes(html):
    HardtunesSearch._rest_pool = None
    lines = []
    ht = HardtunesSearch(log=lines.append)
    with mock.patch.object(ht_mod.requests, "get", return_value=_resp(html)), \
         mock.patch.object(ht_mod.traceback, "print_exc"):
        result = ht.find_upgrade("Vendex", "Terracore - Schranz Edit", 275, all_artists=["Vendex"])
    return ht, result, lines


class TestHardtunesLeerseite(unittest.TestCase):
    def tearDown(self):
        HardtunesSearch._rest_pool = None

    def test_seite_ohne_rahmen_ist_unvollstaendig(self):
        for name, html in (("leer", ""), ("nur Seitenleiste", _FRAME.format(_SIDEBAR)),
                           ("fremde Seite", "<html><head><title>Hardtunes</title></head><body>Maintenance</body></html>")):
            with self.subTest(name=name):
                ht, result, lines = _hardtunes(html)
                self.assertIsNone(result)
                self.assertTrue(ht.errored, lines)
                self.assertFalse(HardtunesSearch._is_resting(), "keine Sperre: Hardtunes ruht nicht")

    def test_gegenprobe_echte_leerseite_bleibt_vollstaendig(self):
        """Wie K10/K16: nur die Top-10-Leiste; ebenso ein leeres
        Trefferfeld ('Search results' ohne Eintraege)."""
        for name, html in (("Top-10", _FRAME.format(_SIDEBAR + _TOP10)),
                           ("leeres Trefferfeld", _FRAME.format(
                               '<div class="panel panel-default panel-artists"><h1>Search results</h1>'
                               '<div class="row release-list release-list-normal"></div></div>'))):
            with self.subTest(name=name):
                ht, result, lines = _hardtunes(html)
                self.assertIsNone(result)
                self.assertFalse(ht.errored, lines)


# ---------------------------------------------------------------- Hypeddit

SWEAT = os.path.join(FIX, "hypeddit", "benefice_sweat_freedl.html")


def _hypeddit(text, final_url="https://hypeddit.com/benefice/sweat-freedl"):
    lines = []
    hy = HypedditSearch(log=lines.append, spotify_len=168)
    with mock.patch.object(hy, "_ddg_search", return_value=["https://hypeddit.com/benefice/sweat-freedl"]), \
         mock.patch.object(hy_mod.requests, "get", return_value=_resp(text, url=final_url)), \
         mock.patch.object(hy_mod.time, "sleep"):
        result = hy.find_track_url("Benefice", "Sweat", all_artists=["Benefice"])
    return hy, result, lines


@unittest.skipUnless(os.path.exists(SWEAT), "Fixture der echten Gate-Seite fehlt")
class TestHypedditLeerseite(unittest.TestCase):
    def setUp(self):
        with open(SWEAT, encoding="utf-8") as fh:
            self.real = fh.read()

    def test_fremde_seite_ohne_gate_daten_ist_unvollstaendig(self):
        for name, html in (
            ("andere Bot-Seite", "<html><head><title>Verifying you are human. This may take a few seconds."
                                 "</title></head><body></body></html>"),
            ("Fehlerseite", "<html><head><title>Error</title></head><body>Something went wrong</body></html>"),
        ):
            with self.subTest(name=name):
                hy, result, lines = _hypeddit(html)
                self.assertIsNone(result)
                self.assertTrue(hy.errored, lines)
                self.assertFalse(hy.blocked)

    def test_gegenprobe_hypeddit_seiten_ohne_gate_bleiben_vollstaendig(self):
        """Eine echte Hypeddit-Seite ohne Gate (Rahmen da, Gate-Daten weg)
        und die Nicht-Download-Seite (jsonGateData ohne step_array) bleiben
        ohne Fehler; ebenso eine Weiterleitung weg von Hypeddit."""
        for name, html, url in (
            ("ohne Gate-Daten", self.real.replace("step_array", "x_a").replace("jsonGateData", "x_b"),
             "https://hypeddit.com/benefice"),
            ("Nicht-Download-Seite", self.real.replace("step_array", "x_a"), "https://hypeddit.com/benefice/sweat"),
            ("Weiterleitung", "<html><head><title>Spotify</title></head></html>", "https://open.spotify.com/track/x"),
        ):
            with self.subTest(name=name):
                hy, result, lines = _hypeddit(html, final_url=url)
                self.assertIsNone(result)
                self.assertFalse(hy.errored, lines)

    def test_kontrolle_echte_gate_seite(self):
        hy, result, lines = _hypeddit(self.real)
        self.assertEqual(result, "https://hypeddit.com/benefice/sweat-freedl", lines)
        self.assertFalse(hy.errored)


if __name__ == "__main__":
    unittest.main()
