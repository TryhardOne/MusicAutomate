"""Bandcamp: Suchseite und Ersatzsuche (Audit 30.11.2026, Blickwinkel
bandcamp). Fakes aus test_bandcamp_search_blocked (Selenium-Driver,
DuckDuckGo)."""

import threading
import unittest
from unittest import mock

from musicautomate.shops import bandcamp as bc_mod
from musicautomate.shops import utils as shop_utils
from musicautomate.shops.bandcamp import BandcampSearch
from tests import test_bandcamp_search_blocked as base

SITE = base.SITE
TRACK = base.TRACK


def _search_url(query):
    return "https://bandcamp.com/search?q=" + query


def _search_pages(page, **extra):
    """Suchseite unter kodierter UND roher URL (die Tests pruefen hier nicht
    die Kodierung, das tut SuchUrlTests)."""
    pages = {_search_url("Amazingblaze+kick+back"): page, _search_url("Amazingblaze kick back"): page}
    pages.update(extra)
    return pages


def _search_visits(driver):
    return sum(1 for u in driver.visited if u.startswith("https://bandcamp.com/search"))


class SperreJeLaufTests(base._Case):
    """Audit 30.11.2026, bandcamp.py:295 (bewusst so)."""

    def test_captcha_sperre_gilt_nur_fuer_den_laufenden_finder_lauf(self):
        """Audit 30.11.2026, bandcamp.py:295: ein einmaliges Captcha schaltete
        die Suchseite bis zum Programmende ab — auch spaetere Finder-Laeufe
        luden sie nie wieder."""
        driver = base.FakeDriver(_search_pages(base.CHALLENGE))
        self._patched(driver)
        self._search()._search("Amazingblaze", "kick back")
        self._search()._search("Amazingblaze", "kick back")
        # 1 = eine Suche nach dem Vorab-Besuch (seit 04.12.2026 vor der
        # Suche, Audit BC-06); der zweite Aufruf laedt sie nicht mehr.
        self.assertEqual(_search_visits(driver), 1, "im selben Lauf gesperrt")
        # Neuer Finder-Lauf: reset_selenium_slots legt den Slot-Pool neu an.
        with mock.patch.object(shop_utils, "_DRIVER_SEMAPHORE", threading.BoundedSemaphore(2)):
            driver.pages.update(_search_pages(
                {"status": 200, "title": "Suche | Bandcamp", "anchors": [TRACK]}))
            links = self._search()._search("Amazingblaze", "kick back")
        self.assertEqual(links, [TRACK])
        self.assertEqual(_search_visits(driver), 2)
        self.assertFalse(BandcampSearch._search_blocked)


class SuchseiteStatusTests(base._Case):
    """Audit 30.11.2026, bandcamp.py:298."""

    def test_429_und_5xx_der_suchseite_sind_unvollstaendig(self):
        """Audit 30.11.2026, bandcamp.py:298: 429/503 ohne Captcha-Marker galt
        als 'kein Treffer' — ohne errored und ohne Ersatzsuche."""
        for status in (403, 429, 503):
            with self.subTest(status=status):
                BandcampSearch._search_blocked = False
                self._patched(base.FakeDriver(_search_pages({"status": status, "title": "Bandcamp"})))
                bc = self._search()
                self.assertEqual(bc._search("Amazingblaze", "kick back"), [])
                self.assertTrue(bc.errored)
                self.assertTrue(BandcampSearch._search_blocked, "Ersatzsuche soll uebernehmen")

    def test_429_fuehrt_in_find_upgrade_zur_ersatzsuche(self):
        pages = _search_pages({"status": 429, "title": "Bandcamp"},
                              **{SITE + "/music": {"status": 200, "links": [(TRACK, "Kick Back", "track")]}})
        self._patched(base.FakeDriver(pages))
        bc = self._search()
        page = {"title": "Kick Back", "artist": None, "page_artist": "Amazingblaze",
                "length": 275, "mix": None}
        with mock.patch.object(bc, "_parse_page", return_value=page):
            result = bc.find_upgrade("Amazingblaze", "Kick Back - Radio Edit", 213)
        self.assertEqual(result, (TRACK, 275))


class SuchUrlTests(base._Case):
    """Audit 30.11.2026, bandcamp.py:288."""

    def test_sonderzeichen_im_artist_werden_kodiert(self):
        """Audit 30.11.2026, bandcamp.py:288: 'Gizmo & Mac' ergab q='Gizmo ',
        der Rest wurde ein eigener URL-Parameter."""
        from urllib.parse import parse_qs, urlsplit
        driver = base.FakeDriver({})
        self._patched(driver)
        self._search()._search("Gizmo & Mac", "kick back")
        # Erster Abruf ist seit 04.12.2026 der Vorab-Besuch (Audit BC-06).
        search = next(u for u in driver.visited if u.startswith("https://bandcamp.com/search"))
        query = parse_qs(urlsplit(search).query)
        self.assertEqual(query, {"q": ["Gizmo & Mac kick back"]})


class NichtLateinischTests(base._Case):
    """Audit 30.11.2026, bandcamp.py:347."""

    def test_nicht_lateinischer_titel_wird_gesucht(self):
        """Audit 30.11.2026, bandcamp.py:347: 'Пульс' ergab einen leeren
        Basistitel, _discover brach ohne Suche ab. Seit dem Kern-Umbau
        behaelt normalize die Schrift — DuckDuckGo und Artist-Seite laufen."""
        label = "https://somelabel.bandcamp.com/track/puls"
        driver = base.FakeDriver({})
        self._patched(driver, [{"href": label, "title": "Пульс | Amazingblaze"}])
        bc = self._search()
        links = bc._discover(["Amazingblaze"], "Пульс", "пульс")
        self.assertEqual(self.ddg.queries, ["Amazingblaze пульс bandcamp"])
        self.assertIn(SITE + "/music", driver.visited)
        self.assertEqual(links, [label])


class UnbekannterStatusTests(base._Case):
    """Audit 30.11.2026, bandcamp.py:481."""

    def test_unbekannter_status_zaehlt_in_der_ersatzsuche_als_vorhanden(self):
        """Audit 30.11.2026, bandcamp.py:481: der Docstring von _page_status
        versprach 'None = transienter Fehler' auch fuer _scan_pages, das ihn
        bewusst als 'Seite vorhanden' liest (alter Firefox ohne
        responseStatus haette sonst jeden Track aus der Skip-Liste gehalten).
        Der Docstring nennt jetzt beide Aufrufer richtig."""
        driver = base.FakeDriver({SITE + "/music": {"status": None, "links": []}})
        self._patched(driver)
        bc = self._search()
        self.assertEqual(bc._discover(["Amazingblaze"], "Kick Back", "kick back"), [])
        self.assertFalse(bc.errored)
        self.assertIn(TRACK, driver.visited)   # Seite gilt als vorhanden -> geraten
        doc = BandcampSearch._page_status.__doc__
        self.assertIn("_scan_pages", doc)
        self.assertIn("_parse_page", doc)


class KandidatenReihenfolgeTests(base._Case):
    """Audit 30.11.2026, bandcamp.py:401."""

    ALBUM = SITE + "/album/kick-back"
    TRACKS = (("kick-back-radio-edit", "Kick Back (Radio Edit)"),
              ("kick-back-original-mix", "Kick Back (Original Mix)"),
              ("kick-back-a-remix", "Kick Back (A Remix)"),
              ("kick-back-b-remix", "Kick Back (B Remix)"),
              ("kick-back-c-remix", "Kick Back (C Remix)"),
              ("kick-back-d-remix", "Kick Back (D Remix)"),
              ("kick-back-extended-mix", "Kick Back (Extended Mix)"))

    def _pages(self):
        return {
            SITE + "/music": {"status": 200, "links": [(self.ALBUM, "Kick Back", "album")]},
            self.ALBUM: {"status": 200, "links": [
                (f"{SITE}/track/{slug}", title, "track") for slug, title in self.TRACKS]},
        }

    def test_extended_an_siebter_stelle_bleibt_im_budget(self):
        """Audit 30.11.2026, bandcamp.py:401: die Kappung auf 6 Kandidaten
        in Tracklisten-Reihenfolge warf das Extended einer Remix-EP weg, vier
        fremde Remixe verbrauchten das Budget."""
        self._patched(base.FakeDriver(self._pages()))
        links = self._search()._discover(["Amazingblaze"], "Kick Back", "kick back")
        self.assertEqual(len(links), BandcampSearch.MAX_DISCOVERY_LINKS)
        self.assertEqual(links[0], f"{SITE}/track/kick-back-extended-mix")
        self.assertNotIn(f"{SITE}/track/kick-back-d-remix", links)

    def test_gesuchter_remix_kommt_zuerst(self):
        self._patched(base.FakeDriver(self._pages()))
        links = self._search()._discover(["Amazingblaze"], "Kick Back (D Remix)", "kick back d remix")
        self.assertEqual(links[0], f"{SITE}/track/kick-back-d-remix")


class RemixAlbumVorfilterTests(base._Case):
    """Audit 30.11.2026, Nachtrag 2 (bandcamp.py:534)."""

    def test_remix_alben_bestehen_den_vorfilter(self):
        """Audit 30.11.2026, Nachtrag 2: 'Kick Back (Remixes)' u.a. fielen
        durch den Titel-Vorfilter, das Album mit dem Extended wurde nie
        geoeffnet."""
        for text in ("Kick Back (Remixes)", "Kick Back [Remixes]", "Kick Back - The Remixes",
                     "Kick Back Remixes", "Kick Back (Incl. Extended Mix)", "Kick Back EP"):
            with self.subTest(text=text):
                self.assertTrue(BandcampSearch._title_matches("kick back", text, album=True))

    def test_track_titel_und_fremde_alben_bleiben_gefiltert(self):
        self.assertFalse(BandcampSearch._title_matches("kick back", "Gatito EP", album=True))
        self.assertFalse(BandcampSearch._title_matches("kick back", "Kick Back Remixes"))

    def test_remix_album_wird_in_der_ersatzsuche_geoeffnet(self):
        album = SITE + "/album/kick-back-remixes"
        extended = SITE + "/track/kick-back-extended-mix"
        pages = {
            SITE + "/music": {"status": 200, "links": [(album, "Kick Back (Remixes)", "album")]},
            album: {"status": 200, "links": [(extended, "Kick Back (Extended Mix)", "track")]},
        }
        driver = base.FakeDriver(pages)
        self._patched(driver)
        links = self._search()._discover(["Amazingblaze"], "Kick Back", "kick back")
        self.assertIn(album, driver.visited)
        self.assertEqual(links, [extended])


if __name__ == "__main__":
    unittest.main()
