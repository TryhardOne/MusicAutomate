"""Bandcamp: gesperrte Suchseite (Captcha) darf nicht still "nichts gefunden"
heissen (Beispiel vom 14.11.2026: "Amazingblaze - Kick Back" wurde nicht
gefunden, obwohl amazingblaze.bandcamp.com/track/kick-back existiert).

Ursache: bandcamp.com/search steht hinter einer Bot-Abfrage (Fastly "Client
Challenge"). Der Selenium-Firefox bekommt HTTP 200, Titel "Client Challenge",
ein Captcha und KEINEN Link — _search lieferte [] ohne Fehler. Laut Log von
Ende April bis 14.11.2026: 55+ Bandcamp-Suchen, kein einziger gepruefter
Kandidat. Die Artist-/Label-Seiten (<name>.bandcamp.com) sind nicht gesperrt.

Jetzt: Challenge erkennen und die Kandidaten ueber die Artist-Seite
(<artist>.bandcamp.com/music) und DuckDuckGo suchen.
"""

import unittest
from unittest import mock

from musicautomate.shops import bandcamp as bc_mod
from musicautomate.shops.bandcamp import BandcampSearch

# Abfrage URL-kodiert (Audit 30.11.2026, bandcamp.py:288: ein '&' im Artist
# schnitt q ab) — vorher stand hier die rohe URL mit Leerzeichen.
SEARCH_URL = "https://bandcamp.com/search?q=Amazingblaze+kick+back"
SITE = "https://amazingblaze.bandcamp.com"
TRACK = SITE + "/track/kick-back"

CHALLENGE = {"status": 200, "title": "Client Challenge",
             "source": '<link href="/_fs-ch-1T1wmsGaOgGaSxcX/assets/styles.css">'}


class FakeDriver:
    """Selenium-Driver-Ersatz: pages = {url: {status, title, source, links, anchors}}.
    Unbekannte URL = HTTP 404 (Seite/Artist gibt es nicht)."""

    def __init__(self, pages):
        self.pages = pages
        self.visited = []
        self._page = {"status": 404}

    def set_page_load_timeout(self, seconds):
        pass

    def get(self, url):
        self.visited.append(url)
        page = self.pages.get(url, {"status": 404, "title": "Bandcamp"})
        if isinstance(page, Exception):
            raise page
        self._page = page

    @property
    def title(self):
        return self._page.get("title", "")

    @property
    def page_source(self):
        return self._page.get("source", "")

    def execute_script(self, script):
        if script == bc_mod._NAV_STATUS_JS:
            return self._page.get("status", 200)
        if script == bc_mod._LINKS_JS:
            return [list(link) for link in self._page.get("links", [])]
        raise AssertionError(f"unerwartetes Skript: {script[:60]}")

    def find_elements(self, by, selector):
        # Bandcamps Leer-Meldung der Suchseite (#search-no-results, echt
        # 04.12.2026): Seiten mit "no_results": True tragen sie (BC-04).
        if by == "id" and selector == "search-no-results":
            return [mock.Mock()] if self._page.get("no_results") else []
        anchors = []
        for href in self._page.get("anchors", []):
            a = mock.Mock()
            a.get_attribute.return_value = href
            anchors.append(a)
        return anchors


class _Ddg:
    """DDGS-Ersatz: results = Liste von {href, title}; oder Exception."""

    def __init__(self, results):
        self.results = results
        self.queries = []

    def __call__(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def text(self, query, max_results=30):
        self.queries.append(query)
        if isinstance(self.results, Exception):
            raise self.results
        return list(self.results)


# Beantwortete Websuche ohne Bandcamp-Bezug: der Normalfall "nichts gefunden".
# Die echte Bibliothek ddgs gibt nie eine leere Liste zurueck (null Treffer ->
# DDGSException "No results found."); eine leere Liste zaehlt seit WS-01
# (Audit 04.12.2026) wie die Ausnahme als NICHT beantwortet -> errored.
NO_HIT = ({"href": "https://example.com/unrelated", "title": "unrelated"},)


class _Case(unittest.TestCase):
    def setUp(self):
        # Prozessweites "Suchseite gesperrt"-Flag: jeder Test startet frisch.
        BandcampSearch._search_blocked = False
        self.addCleanup(setattr, BandcampSearch, "_search_blocked", False)
        self.lines = []

    def _patched(self, driver, ddg_results=NO_HIT):
        """Kontext: Browser + DuckDuckGo + sleep ersetzt. Gibt (stack, ddg, factory)."""
        self.ddg = _Ddg(ddg_results)
        self.factory = mock.Mock(return_value=driver)
        patches = [
            mock.patch.object(bc_mod, "make_firefox_driver", self.factory),
            mock.patch.object(bc_mod, "safe_quit_driver"),
            mock.patch.object(bc_mod, "DDGS", self.ddg),
            mock.patch.object(bc_mod.time, "sleep"),
            mock.patch.object(bc_mod.traceback, "print_exc"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def _search(self):
        return BandcampSearch(log=self.lines.append)


class SearchPageChallengeTests(_Case):
    def test_challenge_is_detected_by_title(self):
        driver = FakeDriver({SEARCH_URL: {"status": 200, "title": "Client Challenge"}})
        self._patched(driver)
        bc = self._search()
        self.assertEqual(bc._search("Amazingblaze", "kick back"), [])
        self.assertTrue(BandcampSearch._search_blocked)

    def test_challenge_is_detected_by_asset_marker(self):
        # Titel kann lokalisiert/umbenannt werden — die Fastly-Asset-Pfade bleiben.
        page = dict(CHALLENGE, title="Bitte warten")
        self._patched(FakeDriver({SEARCH_URL: page}))
        self._search()._search("Amazingblaze", "kick back")
        self.assertTrue(BandcampSearch._search_blocked)

    def test_working_search_page_is_not_a_challenge(self):
        page = {"status": 200, "title": "Suche | Bandcamp",
                "anchors": [TRACK + "?from=search", "https://bandcamp.com/discover"]}
        self._patched(FakeDriver({SEARCH_URL: page}))
        links = self._search()._search("Amazingblaze", "kick back")
        # Such-Parameter abgeschnitten (01.12.2026).
        self.assertEqual(links, [TRACK])
        self.assertFalse(BandcampSearch._search_blocked)

    def test_blocked_search_is_not_loaded_again(self):
        # Pro Track ein Firefox-Start fuer eine Seite, die nur ein Captcha
        # zeigt, waere pure Wartezeit — einmal erkannt, wird sie uebersprungen.
        driver = FakeDriver({SEARCH_URL: CHALLENGE})
        self._patched(driver)
        self._search()._search("Amazingblaze", "kick back")
        self.assertEqual(self.factory.call_count, 1)
        self._search()._search("Andere", "sache")
        self.assertEqual(self.factory.call_count, 1)

    def test_working_search_never_runs_the_fallback(self):
        # Echte Leerseite: traegt #search-no-results (Welle 3, BC-04).
        page = {"status": 200, "title": "Suche | Bandcamp", "anchors": [], "no_results": True}
        self._patched(FakeDriver({SEARCH_URL: page}))
        bc = self._search()
        with mock.patch.object(bc, "_discover") as discover:
            self.assertIsNone(bc.find_upgrade("Amazingblaze", "Kick Back - Radio Edit", 213))
        discover.assert_not_called()
        self.assertFalse(bc.errored)


class DiscoveryTests(_Case):
    def _discover(self, pages, ddg_results=NO_HIT, artists=("Amazingblaze",),
                  title="Kick Back - Radio Edit"):
        driver = FakeDriver(pages)
        self._patched(driver, ddg_results)
        bc = self._search()
        links = bc._discover(list(artists), title, "kick back")
        return bc, driver, links

    def test_artist_site_lists_the_track(self):
        # Genau der gemeldete Fall: /music der Artist-Seite fuehrt "Kick Back".
        pages = {SITE + "/music": {"status": 200, "title": "Musik | Amazingblaze", "links": [
            (TRACK, "Kick Back", "track"),
            (SITE + "/track/keep-my-eyes-open", "Keep My Eyes Open", "track"),
            (SITE + "/album/gatito-ep", "Gatito EP", "album"),
        ]}}
        bc, driver, links = self._discover(pages)
        self.assertEqual(links, [TRACK])
        self.assertFalse(bc.errored)
        self.assertNotIn(SITE + "/album/gatito-ep", driver.visited)

    def test_unknown_artist_site_is_no_error(self):
        # <slug>.bandcamp.com gibt es nicht (HTTP 404): sauberes "nichts".
        bc, driver, links = self._discover({})
        self.assertEqual(links, [])
        self.assertFalse(bc.errored)
        self.assertIn(SITE + "/music", driver.visited)

    def test_multi_word_artist_tries_compact_and_dashed_site(self):
        bc, driver, links = self._discover({}, artists=("Bailey Ibbs",),
                                           title="Unsociable Hours")
        self.assertIn("https://baileyibbs.bandcamp.com/music", driver.visited)
        self.assertIn("https://bailey-ibbs.bandcamp.com/music", driver.visited)

    def test_matching_album_is_opened_for_its_tracks(self):
        # Single als 1-Track-"Album" veroeffentlicht: /music zeigt nur das Album.
        pages = {
            SITE + "/music": {"status": 200, "links": [
                (SITE + "/album/kick-back", "Kick Back", "album"),
                (SITE + "/album/gatito-ep", "Gatito EP", "album"),
            ]},
            SITE + "/album/kick-back": {"status": 200, "links": [
                (TRACK, "Kick Back", "track"),
                (SITE + "/track/kick-back-instrumental", "Kick Back (Instrumental)", "track"),
            ]},
        }
        bc, driver, links = self._discover(pages)
        self.assertIn(TRACK, links)
        self.assertIn(SITE + "/album/kick-back", driver.visited)
        self.assertNotIn(SITE + "/album/gatito-ep", driver.visited)

    def test_album_track_is_found_by_guessing_its_url(self):
        # Track steckt in einem Album mit anderem Namen: /music fuehrt ihn
        # nicht, die Track-Seite gibt es trotzdem unter /track/<slug>.
        pages = {
            SITE + "/music": {"status": 200, "links": [
                (SITE + "/album/gatito-ep", "Gatito EP", "album")]},
            TRACK: {"status": 200, "links": [(TRACK, "Kick Back", "track")]},
        }
        bc, driver, links = self._discover(pages)
        self.assertEqual(links, [TRACK])

    def test_guessed_url_that_does_not_exist_is_dropped_silently(self):
        pages = {SITE + "/music": {"status": 200, "links": [
            (SITE + "/album/gatito-ep", "Gatito EP", "album")]}}
        bc, driver, links = self._discover(pages)
        self.assertEqual(links, [])
        self.assertFalse(bc.errored)
        self.assertIn(TRACK, driver.visited)   # geraten, 404, kein Kandidat

    def test_duckduckgo_track_link_on_a_label_page(self):
        # Label-Seite: weder Subdomain noch /music des Artists helfen —
        # DuckDuckGo kennt die Track-URL direkt.
        label = "https://synthesislabel.bandcamp.com/track/ethereal"
        ddg = [
            {"href": label, "title": "Ethereal | Aphøtic | Synthesis Label"},
            {"href": "https://etherealband.bandcamp.com/", "title": "Ethereal"},
            {"href": "https://kntxt.bandcamp.com/track/flashback", "title": "Flashback"},
            {"href": "https://example.com/track/ethereal", "title": "fremde Seite"},
        ]
        bc, driver, links = self._discover({}, ddg, artists=("Aphøtic",), title="Ethereal")
        self.assertEqual(links, [label])
        # Fremde Bands werden nicht abgeklappert, nur weil DuckDuckGo sie nennt.
        self.assertNotIn("https://etherealband.bandcamp.com/music", driver.visited)

    def test_duckduckgo_reveals_the_artists_own_site(self):
        # Subdomain weicht vom Artist-Namen ab ("...music"): DuckDuckGo
        # liefert sie, /music der Seite wird durchsucht.
        site = "https://amazingblazemusic.bandcamp.com"
        ddg = [{"href": site + "/", "title": "Amazingblaze"}]
        pages = {site + "/music": {"status": 200, "links": [
            (site + "/track/kick-back", "Kick Back", "track")]}}
        bc, driver, links = self._discover(pages, ddg)
        self.assertEqual(links, [site + "/track/kick-back"])

    def test_duckduckgo_query_names_artist_title_and_bandcamp(self):
        self._discover({})
        self.assertEqual(self.ddg.queries, ["Amazingblaze kick back bandcamp"])

    def test_duckduckgo_failure_is_transient_but_site_scan_still_runs(self):
        pages = {SITE + "/music": {"status": 200, "links": [(TRACK, "Kick Back", "track")]}}
        bc, driver, links = self._discover(pages, RuntimeError("ratelimit"))
        self.assertEqual(links, [TRACK])
        self.assertTrue(bc.errored, "unvollstaendige Suche darf nicht in die Skip-Liste")

    def test_duckduckgo_no_results_counts_as_incomplete(self):
        # ddgs wirft "No results found." bei echten null Treffern UND wenn alle
        # Suchmaschinen drosseln/sperren (HTTP 429/403/202) — nicht
        # unterscheidbar. Ein nur ueber DuckDuckGo auffindbarer Label-Track
        # darf dann nicht dauerhaft in die Skip-Liste (Review 15.11.2026).
        bc, driver, links = self._discover({}, Exception("No results found."))
        self.assertEqual(links, [])
        self.assertTrue(bc.errored)

    def test_server_error_on_artist_site_is_transient(self):
        # 429/503 ohne Captcha: die Seite gibt es, sie wurde nur nicht
        # ausgeliefert — weder "vorhanden ohne Treffer" noch URL-Raten.
        for status in (429, 500, 503):
            with self.subTest(status=status):
                bc, driver, links = self._discover(
                    {SITE + "/music": {"status": status, "title": "Bandcamp"}})
                self.assertEqual(links, [])
                self.assertTrue(bc.errored)
                self.assertNotIn(TRACK, driver.visited)

    def test_nothing_to_load_starts_no_browser(self):
        # Artist ohne lateinische Buchstaben und ohne DuckDuckGo-Treffer:
        # keine Seite zu laden -> kein Firefox-Start, kein belegter Slot.
        bc, driver, links = self._discover({}, artists=("東京事変",), title="Gunjo Biyori")
        self.assertEqual(self.ddg.queries, ["東京事変 kick back bandcamp"])  # gesucht wurde
        self.assertEqual(links, [])
        self.assertEqual(driver.visited, [])
        self.factory.assert_not_called()
        self.assertFalse(bc.errored)

    def test_challenge_on_artist_site_is_transient(self):
        bc, driver, links = self._discover({SITE + "/music": CHALLENGE})
        self.assertEqual(links, [])
        self.assertTrue(bc.errored)

    def test_browser_failure_is_transient(self):
        from selenium.common.exceptions import WebDriverException
        bc, driver, links = self._discover(
            {SITE + "/music": WebDriverException("Reached error page")})
        self.assertEqual(links, [])
        self.assertTrue(bc.errored)

    def test_title_filter_rejects_other_tracks_and_wrong_numbers(self):
        pages = {SITE + "/music": {"status": 200, "links": [
            (SITE + "/track/kick-and-bass-3", "Kick And Bass 3", "track"),
            (SITE + "/track/kick-back-2k20", "Kick Back 2k20", "track"),
            (SITE + "/track/kick-back-extended-mix", "Kick Back (Extended Mix)", "track"),
        ]}}
        bc, driver, links = self._discover(pages)
        self.assertEqual(links, [SITE + "/track/kick-back-extended-mix"])

    def test_label_grid_title_with_artist_line_still_matches(self):
        # Label-Raster: "Titel" + Artist-Zeile im selben Link. _LINKS_JS
        # liefert den Titel ohne Artist; kommt er doch mit, darf der
        # passende Track nicht verloren gehen.
        pages = {SITE + "/music": {"status": 200, "links": [
            (TRACK, "Kick Back\n      Amazingblaze", "track")]}}
        bc, driver, links = self._discover(pages)
        self.assertEqual(links, [TRACK])

    def test_page_budget_is_bounded(self):
        # Ein Artist mit 40 passenden "Alben" darf den Lauf nicht aufhalten.
        albums = [(f"{SITE}/album/kick-back-{i}", "Kick Back", "album") for i in range(40)]
        pages = {SITE + "/music": {"status": 200, "links": albums}}
        bc, driver, links = self._discover(pages)
        self.assertLessEqual(len(driver.visited), BandcampSearch.MAX_DISCOVERY_PAGES)


class FindUpgradeWithBlockedSearchTests(_Case):
    PAGE = {"title": "Kick Back", "artist": None, "page_artist": "Amazingblaze",
            "length": 275, "mix": None}

    def test_reported_track_is_found_as_upgrade(self):
        pages = {
            SEARCH_URL: CHALLENGE,
            SITE + "/music": {"status": 200, "links": [(TRACK, "Kick Back", "track")]},
        }
        self._patched(FakeDriver(pages))
        bc = self._search()
        with mock.patch.object(bc, "_parse_page", return_value=dict(self.PAGE)) as parse:
            result = bc.find_upgrade("Amazingblaze", "Kick Back - Radio Edit", 213,
                                     all_artists=["Amazingblaze"])
        self.assertEqual(result, (TRACK, 275))
        parse.assert_called_once_with(TRACK)
        self.assertFalse(bc.errored)
        self.assertTrue(any("gesperrt" in line for line in self.lines), self.lines)

    def test_second_track_skips_the_search_page_and_still_discovers(self):
        pages = {
            SEARCH_URL: CHALLENGE,
            SITE + "/music": {"status": 200, "links": [(TRACK, "Kick Back", "track")]},
        }
        driver = FakeDriver(pages)
        self._patched(driver)
        for _ in range(2):
            bc = self._search()
            with mock.patch.object(bc, "_parse_page", return_value=dict(self.PAGE)):
                self.assertEqual(
                    bc.find_upgrade("Amazingblaze", "Kick Back - Radio Edit", 213),
                    (TRACK, 275))
        # Seit dem Vorab-Besuch vor der Suche (04.12.2026, Audit BC-06):
        # Track 1 laedt die Artist-Seite und EINMAL die Suche; Track 2 keine
        # Suche mehr. /music: Vorab-Besuch (Track 1) + Ersatzweg je Track.
        self.assertEqual(driver.visited.count(SEARCH_URL), 1)
        self.assertEqual(driver.visited.count(SITE + "/music"), 3)

    def test_nothing_anywhere_is_a_clean_miss(self):
        self._patched(FakeDriver({SEARCH_URL: CHALLENGE}))
        bc = self._search()
        self.assertIsNone(bc.find_upgrade("Amazingblaze", "Kick Back - Radio Edit", 213))
        self.assertFalse(bc.errored)

    def test_all_source_artists_get_a_site_guess(self):
        # Collab: der Track kann auf der Seite des Zweit-Artists liegen.
        driver = FakeDriver({"https://bandcamp.com/search?q=Kos%3Amo+bring+it+back": CHALLENGE})
        self._patched(driver)
        bc = self._search()
        bc.find_upgrade("Kos:mo", "Bring It Back", 180, all_artists=["Kos:mo", "Jabul"])
        self.assertIn("https://kosmo.bandcamp.com/music", driver.visited)
        self.assertIn("https://jabul.bandcamp.com/music", driver.visited)


class DiscoveryCostTests(_Case):
    """Fremde Seiten, deren Subdomain den Artist-Namen nur ENTHAELT, duerfen
    die Suche nicht aufblaehen (Lauf gegen die echten Shops, 14.11.2026: "Aphøtic" -> aphotic4,
    aphoticuk, aphoticpaths ... 8 Seitenaufrufe, 45 s)."""

    DDG = [
        {"href": "https://aphotic4.bandcamp.com/", "title": "Aphotic"},
        {"href": "https://aphoticuk.bandcamp.com/", "title": "Aphotic UK"},
        {"href": "https://aphoticpaths.bandcamp.com/", "title": "Aphotic Paths"},
    ]

    def _discover(self, pages):
        driver = FakeDriver(pages)
        self._patched(driver, self.DDG)
        bc = self._search()
        links = bc._discover(["Aphøtic"], "Ethereal", "ethereal")
        return driver, links

    def test_sites_that_only_contain_the_name_are_capped(self):
        driver, _ = self._discover({})
        music = [u for u in driver.visited if u.endswith("/music")]
        self.assertEqual(music, [
            "https://aphotic.bandcamp.com/music",      # genau der Artist-Name zuerst
            "https://aphotic4.bandcamp.com/music",
            "https://aphoticuk.bandcamp.com/music",
        ])

    def test_track_url_is_only_guessed_on_the_exact_artist_site(self):
        other = {"status": 200, "links": [("https://x/album/y", "Anderes Album", "album")]}
        driver, links = self._discover({
            "https://aphotic.bandcamp.com/music": other,
            "https://aphotic4.bandcamp.com/music": other,
        })
        self.assertEqual(links, [])
        self.assertIn("https://aphotic.bandcamp.com/track/ethereal", driver.visited)
        self.assertNotIn("https://aphotic4.bandcamp.com/track/ethereal", driver.visited)


class _TrackPage:
    """Selenium-Ersatz fuer _parse_page: elements = {css-selektor: text}."""

    def __init__(self, elements, og=None, by_links=()):
        self.elements = elements
        self.og = og
        self.by_links = by_links

    def set_page_load_timeout(self, seconds):
        pass

    def get(self, url):
        pass

    def find_element(self, by, selector):
        from selenium.common.exceptions import NoSuchElementException
        if selector not in self.elements:
            raise NoSuchElementException(selector)
        return mock.Mock(text=self.elements[selector])

    def find_elements(self, by, selector):
        if selector == "#name-section h3 a":
            return [mock.Mock(text=text) for text in self.by_links]
        return []

    def execute_script(self, script):
        if script == bc_mod._OG_TITLE_JS:
            return self.og
        if script == bc_mod._NAV_STATUS_JS:
            return 200
        raise AssertionError(f"unerwartetes Skript: {script[:60]}")


class LabelPageArtistTests(_Case):
    """Label-Seite: der Track-Artist steht weder im h2 noch im Seitennamen.
    [itemprop="byArtist"] gibt es auf Bandcamp nicht mehr — ohne die
    "von <Artist>"-Zeile wurde jeder Label-Track verworfen (14.11.2026)."""

    LABEL_URL = "https://synthesislabel.bandcamp.com/track/ethereal"
    ELEMENTS = {
        "h2.trackTitle": "Ethereal",
        "span.time_total": "05:20",
        "#band-name-location .title": "Synthesis Label",
    }

    def _parse(self, **kwargs):
        self._patched(_TrackPage(dict(self.ELEMENTS), **kwargs))
        return self._search()._parse_page(self.LABEL_URL)

    def test_track_artist_comes_from_og_title(self):
        data = self._parse(og="Ethereal, by Aphøtic")
        self.assertEqual(data["track_artist"], "Aphøtic")
        self.assertEqual(data["page_artist"], "Synthesis Label")
        self.assertIsNone(data["artist"])
        self.assertEqual((data["title"], data["length"]), ("Ethereal", 320))

    def test_track_artist_falls_back_to_the_last_link_of_the_by_line(self):
        # "aus Ethereal EP von Aphøtic": erster Link = Album, letzter = Artist.
        data = self._parse(og=None, by_links=("Ethereal EP", "Aphøtic"))
        self.assertEqual(data["track_artist"], "Aphøtic")

    def test_title_containing_by_does_not_confuse_the_artist(self):
        data = self._parse(og="Stand, by Me, by Aphøtic")
        self.assertEqual(data["track_artist"], "Aphøtic")

    def test_page_without_by_line_has_no_track_artist(self):
        data = self._parse(og=None)
        self.assertIsNone(data["track_artist"])

    def _find(self, page_data, artist="Aphøtic"):
        bc = BandcampSearch()
        with mock.patch.object(bc, "_search", return_value=[self.LABEL_URL]), \
             mock.patch.object(bc, "_parse_page", return_value=page_data):
            return bc.find_upgrade(artist, "Ethereal", 200)

    def test_label_track_passes_the_artist_gate(self):
        result = self._find({"title": "Ethereal", "artist": None, "track_artist": "Aphøtic",
                             "page_artist": "Synthesis Label", "length": 320, "mix": None})
        self.assertEqual(result, (self.LABEL_URL, 320))

    def test_foreign_track_artist_is_still_rejected(self):
        result = self._find({"title": "Ethereal", "artist": None, "track_artist": "Mbk Heem",
                             "page_artist": "Synthesis Label", "length": 320, "mix": None},
                            artist="MBK")
        self.assertIsNone(result)


class SiteSlugTests(unittest.TestCase):
    def test_slugs(self):
        slugs = BandcampSearch._site_slugs
        self.assertEqual(slugs("Amazingblaze"), ["amazingblaze"])
        self.assertEqual(slugs("Bailey Ibbs"), ["baileyibbs", "bailey-ibbs"])
        self.assertEqual(slugs("Kos:mo"), ["kosmo", "kos-mo"])
        self.assertEqual(slugs("Aphøtic"), ["aphotic"])
        self.assertEqual(slugs("S3RL"), ["s3rl"])
        self.assertEqual(slugs("  "), [])

    def test_track_slug(self):
        slug = BandcampSearch._track_slug
        self.assertEqual(slug("Kick Back - Radio Edit"), "kick-back")
        self.assertEqual(slug("Don't Stop (Extended Mix)"), "dont-stop")
        self.assertEqual(slug("Ethereal"), "ethereal")


if __name__ == "__main__":
    unittest.main()
