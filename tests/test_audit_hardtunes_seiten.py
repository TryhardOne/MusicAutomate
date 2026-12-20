"""Hardtunes: weitere Ergebnisseiten und die Laenge aus dem richtigen Feld
(Audit 30.11.2026, hardtunes.py:183 und :228; Nachtrag 01.12.2026).

Fixtures unter tests/fixtures/hardtunes/ sind gekuerzte Ausschnitte echter
Seiten, abgerufen am 01.12.2026 (generische Browser-Kennung, ohne Login):

- Suche (/search?search=fire): 25 Eintraege je Seite (Tunes + Alben), darunter
  <ul class="pagination"> mit First/Previous/1..9/Next/Last, Links der Form
  /search/all/page/<n>/?search=<q>. Wenige Treffer: keine Paginierung.
- Letzte Seite (/search/tracks/page/27/?search=fire): 'Next' zeigt trotzdem
  auf Seite 28. Die letzte Seite der Gesamtsuche (/search/all/page/31/)
  antwortet HTTP 200 (nachgestellt 01.12.2026); ein einmal gesehener 302 dort
  war eine Ausnahme, kein Seitenende — ein 3xx auf einer Folgeseite setzt
  deshalb errored.
- Tunes-Seite: Laenge in <meta property="music:duration" content="194"/>
  (Sekunden), dazu itemprop="duration" (PT3M14S) und das Feld
  'Length' -> <p class="form-control-static">03:14</p>.
"""

import os
import unittest
from unittest import mock

import requests

from musicautomate.shops import hardtunes as ht_mod
from musicautomate.shops.hardtunes import HardtunesSearch

FIX = os.path.join(os.path.dirname(__file__), "fixtures", "hardtunes")
BASE = "https://www.hardtunes.com"


def _fixture(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as fh:
        return fh.read()


TUNES = _fixture("tunes_core_strike_extended.html")
CORE_H1 = "Core Strike &amp; Shymbiot1k - Unleash The Fire (Extended Mix)"


def _tunes(h1=CORE_H1, seconds=194):
    """Tunes-Fixture mit anderer H1/Laenge (alle drei Laengen-Felder)."""
    mm, ss = divmod(seconds, 60)
    return (TUNES.replace(CORE_H1, h1)
            .replace('content="194"', f'content="{seconds}"')
            .replace("PT3M14S", f"PT{mm}M{ss}S")
            .replace("03:14", f"{mm:02d}:{ss:02d}"))


def _response(text, status=200):
    fake = mock.Mock(status_code=status, text=text)
    if status >= 400:
        fake.raise_for_status.side_effect = requests.HTTPError(f"{status} Error", response=fake)
    else:
        fake.raise_for_status = mock.Mock()
    return fake


class _Router:
    """Fake fuer requests.get: Suchseiten nach URL, Tunes-Seiten aus einer
    Tabelle, unbekannte Tunes = fremder Track (Titel passt nicht)."""

    def __init__(self, search, tunes=None):
        self.search = search          # {url-teil: (html, status)}
        self.tunes = tunes or {}      # {tunes-url: html}
        self.calls = []

    def __call__(self, url, **kw):
        self.calls.append(url)
        if "/tunes/" in url:
            return _response(self.tunes.get(url, _tunes("Fremd - Anderer Track (Extended Mix)", 400)))
        for key, (html, status) in self.search.items():
            if key in url:
                return _response(html, status)
        raise AssertionError(f"unerwarteter Abruf: {url}")

    def search_calls(self):
        return [u for u in self.calls if "/tunes/" not in u]


def _run(router, artist, title, spotify_len, log=None, all_artists=None):
    ht = HardtunesSearch(log=log)
    with mock.patch.object(ht_mod.requests, "get", side_effect=router), \
         mock.patch.object(ht_mod.traceback, "print_exc"):
        result = ht.find_upgrade(artist, title, spotify_len, all_artists=all_artists)
    return ht, result


def _parse(html):
    ht = HardtunesSearch()
    with mock.patch.object(ht_mod.requests, "get", return_value=_response(html)):
        return ht._parse_page(BASE + "/tunes/x/1", "Unleash The Fire")


class TestLaengeAusDemFeld(unittest.TestCase):
    """hardtunes.py:280 (Audit :228): die Laenge war die erste
    mm:ss irgendwo im Seitentext — ein Player-'00:00' oder eine Uhrzeit davor
    ergab eine falsche Laenge. Die Tunes-Seite traegt sie strukturiert."""

    def test_echte_seite_liefert_meta_laenge(self):
        self.assertEqual(_parse(TUNES)[2], 194)

    def test_meta_schlaegt_fruehere_uhrzeit_im_text(self):
        html = TUNES.replace("<div><h1>", "<div><span>Player 00:00 / Sale until 12:30</span><h1>")
        self.assertEqual(_parse(html)[2], 194)

    def test_ohne_meta_gilt_das_length_feld(self):
        html = (TUNES.replace('<meta property="music:duration" content="194"/>', "")
                .replace("<div><h1>", "<div><span>Sale until 12:30</span><h1>"))
        self.assertEqual(_parse(html)[2], 194)

    def test_unlesbare_meta_faellt_auf_das_length_feld(self):
        html = (TUNES.replace('content="194"', 'content=""')
                .replace("<div><h1>", "<div><span>00:00</span><h1>"))
        self.assertEqual(_parse(html)[2], 194)

    def test_ohne_beide_felder_bleibt_der_alte_rueckfall(self):
        html = (TUNES.replace('<meta property="music:duration" content="194"/>', "")
                .replace(">Length<", ">Lengte<"))
        self.assertEqual(_parse(html)[2], 194)

    def test_unlesbare_laenge_setzt_errored(self):
        html = (TUNES.replace('content="194"', 'content="0"')
                .replace("03:14", "--:--"))
        router = _Router({"/search?": (_fixture("suche_wenige.html"), 200)},
                         {BASE + "/tunes/core-strike-and-shymbiot1k-unleash-the-fire-extended-mix/103580": html})
        ht, result = _run(router, "Core Strike", "Unleash The Fire - Radio Edit", 170,
                         all_artists=["Core Strike", "Shymbiot1k"])
        self.assertIsNone(result)
        self.assertTrue(ht.errored)

    def test_ende_zu_ende_wenige_treffer(self):
        url = BASE + "/tunes/core-strike-and-shymbiot1k-unleash-the-fire-extended-mix/103580"
        router = _Router({"/search?": (_fixture("suche_wenige.html"), 200)}, {url: TUNES})
        ht, result = _run(router, "Core Strike", "Unleash The Fire - Radio Edit", 170,
                         all_artists=["Core Strike", "Shymbiot1k"])
        self.assertEqual(result, (url, 194))
        self.assertFalse(ht.errored)
        self.assertEqual(len(router.search_calls()), 1, "keine Paginierung = ein Suchabruf")


class TestWeitereErgebnisseiten(unittest.TestCase):
    """hardtunes.py:226 (Audit :183): nur Seite 1 (25 Eintraege)
    wurde gelesen. Bei haeufigen Titelwoertern ('Fire': 31 Seiten) lag der
    gesuchte Track spaeter und galt still als "nicht gefunden" (Skip-Liste)."""

    P1 = "/search?"
    P2 = "/search/all/page/2/?search=fire"

    def test_track_auf_seite_zwei_wird_gefunden(self):
        url = BASE + "/tunes/f.noize-fire-red-original-mix/101554"
        router = _Router(
            {self.P1: (_fixture("suche_fire_seite1.html"), 200),
             self.P2: (_fixture("suche_fire_seite2.html"), 200)},
            {url: _tunes("F.Noize - Fire Red (Original Mix)", 300),
             BASE + "/tunes/f.noize-fire-red-radio-edit/101575": _tunes("F.Noize - Fire Red (Radio Edit)", 180)})
        ht, result = _run(router, "F.Noize", "Fire Red", 200)
        self.assertEqual(result, (url, 300))
        self.assertFalse(ht.errored)
        self.assertEqual(router.search_calls()[1], BASE + self.P2)

    def test_kein_weiterer_abruf_wenn_track_auf_seite_eins(self):
        """Der Track stand auf Seite 1 (nur nicht laenger): kein Abruf mehr."""
        url = BASE + "/tunes/the-straikerz-and-villain-fireman-extended-mix/104956"
        router = _Router(
            {self.P1: (_fixture("suche_fire_seite1.html"), 200),
             self.P2: (_fixture("suche_fire_seite2.html"), 200)},
            {url: _tunes("The Straikerz &amp; Villain - Fireman (Extended Mix)", 300)})
        ht, result = _run(router, "The Straikerz", "Fireman", 400,
                         all_artists=["The Straikerz", "Villain"])
        self.assertIsNone(result)
        self.assertEqual(ht.not_longer_len, 300)
        self.assertEqual(len(router.search_calls()), 1)

    def test_obergrenze_der_seiten(self):
        logs = []
        router = _Router(
            {self.P1: (_fixture("suche_fire_seite1.html"), 200),
             self.P2: (_fixture("suche_fire_seite2.html"), 200)})
        with mock.patch.object(ht_mod, "MAX_SEARCH_PAGES", 2):
            ht, result = _run(router, "Nobody", "Fire Never Found", 200, log=logs.append)
        self.assertIsNone(result)
        self.assertEqual(len(router.search_calls()), 2, "Seite 3 liegt hinter der Obergrenze")
        self.assertFalse(ht.errored, "Obergrenze ist kein transienter Fehler")
        self.assertTrue(any("Obergrenze" in line or "limit" in line for line in logs), logs)

    def test_obergrenze_ist_konstante(self):
        self.assertIsInstance(ht_mod.MAX_SEARCH_PAGES, int)
        self.assertGreaterEqual(ht_mod.MAX_SEARCH_PAGES, 2)

    def test_letzte_seite_hat_keine_weitere(self):
        """'Next' zeigt auf der letzten Seite auf Seite 28 — nicht folgen."""
        router = _Router({self.P1: (_fixture("suche_fire_letzte_seite.html"), 200)})
        ht, result = _run(router, "Nobody", "Fire Never Found", 200)
        self.assertIsNone(result)
        self.assertEqual(len(router.search_calls()), 1)
        self.assertFalse(ht.errored)

    def test_weiterleitung_auf_folgeseite_setzt_errored(self):
        """hardtunes.py:_search_page (follow_up-Zweig).

        Ursache: ein 3xx auf einer Folgeseite galt als "keine weiteren
        Treffer" ohne errored. Eine Folge-URL stammt aber nur aus einem
        nummerierten Link auf eine EXISTIERENDE Seite (Nachstellung
        01.12.2026: /search/all/page/31/?search=fire antwortet HTTP 200 mit
        21 Eintraegen) — ein 3xx dort ist eine Anomalie (Sitzung, Sperre,
        Abfrage). Ohne errored landete ein Track von Seite 2/3 still in der
        Skip-Liste.
        """
        router = _Router(
            {self.P1: (_fixture("suche_fire_seite1.html"), 200),
             self.P2: ("", 302)})
        ht, result = _run(router, "Nobody", "Fire Never Found", 200)
        self.assertIsNone(result)
        self.assertTrue(ht.errored)
        self.assertEqual(len(router.search_calls()), 2)

    def test_folgeseite_mit_fehler_setzt_errored(self):
        router = _Router(
            {self.P1: (_fixture("suche_fire_seite1.html"), 200),
             self.P2: ("", 503)})
        ht, result = _run(router, "Nobody", "Fire Never Found", 200)
        self.assertIsNone(result)
        self.assertTrue(ht.errored)

    def test_folgeseite_als_bot_abfrage_setzt_errored(self):
        router = _Router(
            {self.P1: (_fixture("suche_fire_seite1.html"), 200),
             self.P2: ("<html><head><title>Just a moment...</title></head><body></body></html>", 200)})
        ht, result = _run(router, "Nobody", "Fire Never Found", 200)
        self.assertIsNone(result)
        self.assertTrue(ht.errored)

    def test_folgeseite_ohne_redirect_abgerufen(self):
        """Folgeseiten werden ohne Weiterleitung geladen: das Ziel einer
        Weiterleitung (z. B. eine Seite mit Top-10-Links) waere sonst als
        Treffer-Liste gelesen worden; der 3xx selbst setzt errored."""
        seen = {}
        router = _Router(
            {self.P1: (_fixture("suche_fire_seite1.html"), 200),
             self.P2: (_fixture("suche_fire_letzte_seite.html"), 200)})

        def spy(url, **kw):
            seen[url] = kw
            return router(url, **kw)

        ht = HardtunesSearch()
        with mock.patch.object(ht_mod.requests, "get", side_effect=spy), \
             mock.patch.object(ht_mod.traceback, "print_exc"):
            ht.find_upgrade("Nobody", "Fire Never Found", 200)
        self.assertIs(seen[BASE + self.P2].get("allow_redirects"), False)


if __name__ == "__main__":
    unittest.main()
