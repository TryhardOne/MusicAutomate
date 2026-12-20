"""Bandcamp, dritte Welle des Audits vom 04.12.2026 (Paket bc3).

BC-04: „keine Treffer“ nur mit Beleg.
Anlass: _search lieferte nach den Prüfungen „Zwischenseite“ und
„HTTP-Status“ einfach die Links der Seite. Eine Seite, die WEDER Treffer NOCH
Bandcamps Leer-Meldung zeigt (halb geladen, neue Sperr-/Hinweisseite ohne
'/_fs-ch-', Wartungsseite mit Status 200, umgebaute Suchseite), galt als
„0 Treffer, Suche vollständig“: kein Ersatzweg, kein errored, der Track kam
still auf die Skip-Liste — so lief die Suche von Ende April bis 14.11.2026
ins Leere.
Absicht: Ohne Treffer ist die Suche nur vollständig, wenn die Seite
`#search-no-results` trägt (sprachunabhängig, echt gemessen 04.12.2026 in
en und de). Sonst nimmt nur dieser Track den Ersatzweg und ist ohne Fund
unvollständig — keine Sperre für den Lauf.

BC-07: Suchanfrage ohne Fassungszusatz.
Anlass: Die Bandcamp-Suche verlangt JEDES Wort der Anfrage (echt 04.12.2026:
'Warp Brothers phatt bass' 6 Links, '… remaster' 0, '… spotify' 0). Die
Anfrage trug den Fassungsnamen ('the portal techno', 'f the world
remaster'); schreibt Bandcamp die Fassung anders oder gar nicht, fand die
Suche nichts und der Track galt als gesucht.
Absicht: Die ANFRAGE (Suchseite und Websuche des Ersatzwegs) kommt aus
search_base_title; Trefferkopf-, Titel-, Fassungs-, Remix- und
Längenprüfung bleiben bei clean_base_title — eine andere Fassung ist nie ein
Fund.

Vorlagen: echte Bandcamp-Suchseiten en/de (Auszug in
fixtures/bandcamp/suchseiten_auszug.json) sowie aufgezeichnete Links und
Trefferkoepfe echter Suchlaeufe (unten im Test). Kein Netz.
"""

import json
import pathlib
import unittest
from unittest import mock
from urllib.parse import quote_plus

from bs4 import BeautifulSoup
from selenium.webdriver.common.by import By

from musicautomate.shops import bandcamp as bc_mod
from musicautomate.shops.bandcamp import BandcampSearch
from tests import test_bandcamp_search_blocked as base

PAGES = json.loads(
    (pathlib.Path(__file__).parent / "fixtures" / "bandcamp" / "suchseiten_auszug.json").read_text(encoding="utf-8"))
SEARCH = "https://bandcamp.com/search?q="

# Aufgezeichneter Suchlauf „Tham still alive“: Links und Trefferköpfe der
# echten _search (Stand st1), eigene Domain zuletzt.
THAM_LINKS = [
    "https://aidancuffeartist.bandcamp.com/track/hi-team",
    "https://lolgetpranked.bandcamp.com/track/big-yikes-for-the-whole-team",
    "https://lamposts.bandcamp.com/track/dead-to-the-world-but-still-alive",
    "https://getmusic.teamsmileandnod.com/track/still-alive-in-me",
]
THAM_HEADINGS = {
    "https://aidancuffeartist.bandcamp.com/track/hi-team": "\"Hi Team\"",
    "https://lolgetpranked.bandcamp.com/track/big-yikes-for-the-whole-team": "Big Yikes for the whole team",
    "https://lamposts.bandcamp.com/track/dead-to-the-world-but-still-alive": "Dead to the world, but still alive",
    "https://getmusic.teamsmileandnod.com/track/still-alive-in-me": "Still Alive in Me",
}


def _q(artist, query):
    return SEARCH + quote_plus(f"{artist} {query}")


class _HtmlAnchor:
    """Selenium-Element eines <a>: href wie Selenium (absolut), text = die
    sichtbaren Zeilen."""

    def __init__(self, tag):
        self._tag = tag
        self.text = "\n".join(ln.strip() for ln in tag.get_text().splitlines() if ln.strip())

    def get_attribute(self, name):
        return self._tag.get(name)


class _HtmlDriver:
    """Selenium-Ersatz, der echte (gekürzte) Seiten per BeautifulSoup
    auswertet: TAG_NAME, CSS_SELECTOR und ID wie im Browser.
    pages = {url: {"title", "html", "status"}}; eine URL, die mit einem
    Schlüssel aus prefix_pages beginnt, bekommt dessen Seite; sonst 404."""

    def __init__(self, pages, prefix_pages=None):
        self.pages = pages
        self.prefix_pages = prefix_pages or {}
        self.visited = []
        self._page = {"status": 404, "title": "Bandcamp", "html": ""}
        self._soup = BeautifulSoup("", "html.parser")

    def set_page_load_timeout(self, seconds):
        pass

    def get(self, url):
        self.visited.append(url)
        page = self.pages.get(url)
        if page is None:
            page = next((p for k, p in self.prefix_pages.items() if url.startswith(k)), None)
        self._page = page or {"status": 404, "title": "Bandcamp", "html": ""}
        self._soup = BeautifulSoup(self._page.get("html", ""), "html.parser")

    @property
    def title(self):
        return self._page.get("title", "")

    @property
    def page_source(self):
        return self._page.get("html", "")

    def execute_script(self, script):
        if script == bc_mod._NAV_STATUS_JS:
            return self._page.get("status", 200)
        raise AssertionError(f"unerwartetes Skript: {script[:60]}")

    def find_elements(self, by, selector):
        if by == By.TAG_NAME:
            found = self._soup.find_all(selector)
        elif by == By.CSS_SELECTOR:
            found = self._soup.select(selector)
        elif by == By.ID:
            found = self._soup.find_all(id=selector)
        else:
            raise AssertionError(f"unerwartete Suche: {by} {selector}")
        return [_HtmlAnchor(t) if t.name == "a" else t for t in found]


def _page(name, title=None):
    p = PAGES[name]
    return {"status": 200, "title": title or p["title"], "html": p["html"]}


def _results_html(hits):
    """Trefferliste im echten Aufbau (en_treffer.html): je Treffer ein
    li.searchresult mit drei Ankern (Bild, Trefferkopf, URL)."""
    items = "".join(
        f'<li class="searchresult data-search"><a class="artcont" href="{u}?from=search"><div class="art"></div></a>'
        f'<div class="result-info"><div class="heading"><a href="{u}?from=search">{h}</a></div>'
        f'<div class="itemurl"><a href="{u}?from=search">{u}</a></div></div></li>'
        for u, h in hits)
    return f'<div class="results"><ul class="result-items">{items}</ul></div>'


# Seite, die weder Treffer noch die Leer-Meldung zeigt: Bandcamp hat das
# Element umbenannt (bekannte Grenze) — der Text steht noch da.
RENAMED_EMPTY = '<div class="results"><div id="no-results-v2"><div>No matching results</div></div></div>'


class _Case(base._Case):
    def setUp(self):
        super().setUp()
        BandcampSearch._search_blocked_pool = None
        BandcampSearch._search_blocked_reason = None
        self.addCleanup(setattr, BandcampSearch, "_search_blocked_pool", None)
        self.addCleanup(setattr, BandcampSearch, "_search_blocked_reason", None)
        self.drivers = []

    def _browser(self, pages, prefix_pages=None, ddg_results=()):
        self._patched(None, ddg_results)

        def make(*_a, **_k):
            d = _HtmlDriver(pages, prefix_pages)
            self.drivers.append(d)
            return d
        self.factory.side_effect = make

    def _visited(self, prefix=""):
        return [u for d in self.drivers for u in d.visited if u.startswith(prefix)]

    def _track(self, artist, title, sp_len, track_pages=None, all_artists=None, discover=None):
        """find_upgrade für einen Track. Track-Seiten aus track_pages; mit
        discover = Liste wird der Ersatzweg ersetzt (Mock, sonst echt)."""
        lines = []
        bc = BandcampSearch(log=lines.append)
        opened = []

        def parse(u):
            opened.append(u)
            return dict((track_pages or {})[u], length_unreadable=False)
        patches = [mock.patch.object(bc, "_parse_page", side_effect=parse)]
        if discover is not None:
            self.discover = mock.Mock(return_value=list(discover))
            patches.append(mock.patch.object(bc, "_discover", self.discover))
        for p in patches:
            p.start()
        try:
            result = bc.find_upgrade(artist, title, sp_len, all_artists=all_artists or [artist])
        finally:
            for p in patches:
                p.stop()
        return result, bc, opened, lines


# ---------------------------------------------------------------------------
# BC-04
# ---------------------------------------------------------------------------

class KeineTrefferNurMitBelegTests(_Case):
    """BC-04, bandcamp.py:_search."""

    def test_unklare_seite_ohne_beides_nimmt_ersatzweg_und_ist_ohne_fund_unvollstaendig(self):
        """Suchseite mit Titel und Status 200, aber ohne li.searchresult und
        ohne #search-no-results (umgebaut / halb geladen): kein „kein
        Treffer“. Der Track nimmt den Ersatzweg; ohne Fund errored, damit er
        nicht in die Skip-Liste kommt. Keine Sperre für den Lauf."""
        q = _q("Tham", "still alive")
        self._browser({q: {"status": 200, "title": "Search: Tham still alive | Bandcamp",
                           "html": '<div class="results"></div>'}})
        result, bc, opened, lines = self._track("Tham", "Still Alive", 200, discover=[])
        self.assertIsNone(result)
        self.assertTrue(bc.errored, lines)
        self.assertFalse(BandcampSearch._search_blocked, "eine unklare Seite ist kein Beleg für eine Sperre")
        self.assertTrue(self.discover.called, "Ersatzweg (Artist-Seite und DuckDuckGo)")
        self.assertTrue(any("weder Treffer noch" in ln for ln in lines), lines)
        self.assertTrue(any("Ersatzweg ohne Fund" in ln for ln in lines), lines)
        self.assertEqual(self._visited(SEARCH), [q], "kein zusätzlicher Abruf der Suchseite")

    def test_unklare_seite_ersatzweg_wird_aufgerufen(self):
        """Der Ersatzweg läuft wirklich (DuckDuckGo-Anfrage)."""
        q = _q("Tham", "still alive")
        self._browser({q: {"status": 200, "title": "Search: Tham still alive | Bandcamp", "html": ""}})
        with mock.patch.object(BandcampSearch, "_scan_pages", return_value=[]):
            result, bc, _, lines = self._track("Tham", "Still Alive", 200)
        self.assertIsNone(result)
        self.assertTrue(bc.errored, lines)
        self.assertEqual(self.ddg.queries[:1], ["Tham still alive bandcamp"])

    def test_unklare_seite_ersatzweg_findet_ist_fund_ohne_errored(self):
        url = "https://tham.bandcamp.com/track/still-alive-extended-mix"
        q = _q("Tham", "still alive")
        self._browser({q: {"status": 200, "title": "Search: Tham still alive | Bandcamp", "html": ""}})
        page = {"title": "Still Alive", "artist": None, "track_artist": "Tham", "page_artist": "Tham",
                "length": 320, "mix": "Extended Mix"}
        result, bc, opened, lines = self._track("Tham", "Still Alive", 200, {url: page}, discover=[url])
        self.assertEqual(result, (url, 320))
        self.assertFalse(bc.errored, lines)
        self.assertEqual(opened, [url])

    def test_echte_leerseite_en_und_de_bleibt_vollstaendig(self):
        """Gegenprobe (Pflicht): die ECHTE leere Suchseite (#search-no-results
        in beiden Sprachen, Text lokalisiert) bleibt „vollständig, kein
        Treffer“ — sonst liefe jeder Track ohne Bandcamp-Eintrag bei jedem
        Lauf neu. Kein Ersatzweg, kein errored."""
        for name in ("en_leer", "de_leer"):
            with self.subTest(seite=name):
                BandcampSearch._search_blocked = False
                self.drivers = []
                self._browser({}, prefix_pages={SEARCH: _page(name)})
                discover = mock.Mock(return_value=[])
                lines = []
                bc = BandcampSearch(log=lines.append)
                with mock.patch.object(bc, "_discover", discover):
                    result = bc.find_upgrade("Vendex", "Terracore - Schranz Edit", 160)
                self.assertIsNone(result)
                self.assertFalse(bc.errored, lines)
                self.assertFalse(discover.called, lines)
                self.assertEqual(len(self._visited(SEARCH)), 1)

    def test_echte_trefferseite_liefert_dieselben_links_und_trefferkoepfe(self):
        """Gegenprobe: die echte Trefferseite (en_treffer.html) liefert Links,
        Reihenfolge (eigene Domain zuletzt) und Trefferköpfe wie bisher."""
        self._browser({_q("Tham", "still alive"): _page("en_treffer")})
        bc = self._search()
        links = bc._search("Tham", "still alive")
        self.assertEqual(links, THAM_LINKS)
        self.assertEqual(bc._search_headings, THAM_HEADINGS)
        self.assertFalse(bc._search_fallback)
        self.assertFalse(bc.errored)

    def test_alter_aufbau_links_ohne_li_searchresult_zaehlen_wie_bisher(self):
        """Seite mit Track-Ankern, aber ohne li.searchresult (alter Aufbau):
        die Links zählen wie bisher, kein Ersatzweg."""
        html = ('<div class="results"><a href="https://amazingblaze.bandcamp.com/track/kick-back?from=search">'
                'Kick Back</a></div>')
        self._browser({_q("Amazingblaze", "kick back"): {"status": 200, "title": "Search", "html": html}})
        bc = self._search()
        self.assertEqual(bc._search("Amazingblaze", "kick back"), ["https://amazingblaze.bandcamp.com/track/kick-back"])
        self.assertFalse(bc._search_fallback)
        self.assertFalse(bc.errored)

    def test_treffer_ohne_track_link_bleibt_vollstaendig(self):
        """li.searchresult vorhanden, aber nur Alben/Artists (kein /track/):
        Bandcamp hat geantwortet — wie bisher vollständig, kein Ersatzweg."""
        html = ('<div class="results"><ul class="result-items"><li class="searchresult data-search">'
                '<a href="https://tham.bandcamp.com/album/still?from=search">Still</a></li></ul></div>')
        self._browser({_q("Tham", "still alive"): {"status": 200, "title": "Search: Tham still alive | Bandcamp",
                                                     "html": html}})
        bc = self._search()
        self.assertEqual(bc._search("Tham", "still alive"), [])
        self.assertFalse(bc._search_fallback)
        self.assertFalse(bc.errored)

    def test_bekannte_grenze_umbenanntes_element_macht_unvollstaendig(self):
        """Bekannte Grenze: benennt Bandcamp das Element um, enden alle Tracks
        ohne Bandcamp-Treffer als unvollständig (Laufzeit, aber kein falscher
        Fund und keine vergiftete Skip-Liste). Der Text allein zählt nicht."""
        q = _q("Vendex", "terracore")
        self._browser({q: {"status": 200, "title": "Search: Vendex terracore | Bandcamp", "html": RENAMED_EMPTY}})
        result, bc, _, lines = self._track("Vendex", "Terracore", 160, discover=[])
        self.assertIsNone(result)
        self.assertTrue(bc.errored, lines)
        self.assertFalse(BandcampSearch._search_blocked)

    def test_keine_laufsperre_nach_unklarer_seite(self):
        """Nach einer unklaren Seite sucht der nächste Track normal über die
        Suchseite (kein _block_search) und findet dort."""
        q1 = _q("Tham", "still alive")
        url = "https://vendex.bandcamp.com/track/terracore-extended-mix"
        q2 = _q("Vendex", "terracore")
        self._browser({
            q1: {"status": 200, "title": "Search: Tham still alive | Bandcamp", "html": ""},
            q2: {"status": 200, "title": "Search: Vendex terracore | Bandcamp",
                 "html": _results_html([(url, "Terracore (Extended Mix)")])},
        })
        r1, bc1, _, _ = self._track("Tham", "Still Alive", 200, discover=[])
        self.assertTrue(bc1.errored)
        self.assertFalse(BandcampSearch._search_blocked)
        page = {"title": "Terracore", "artist": None, "track_artist": "Vendex", "page_artist": "Vendex",
                "length": 240, "mix": "Extended Mix"}
        r2, bc2, opened, lines = self._track("Vendex", "Terracore", 160, {url: page})
        self.assertEqual(r2, (url, 240), lines)
        self.assertFalse(bc2.errored)
        self.assertIn(q2, self._visited(SEARCH))
        self.assertFalse(bc2._search_fallback)

    def test_leer_meldung_unter_fremdem_titel_bleibt_unvollstaendig(self):
        """#search-no-results, aber der Seitentitel ist nicht Bandcamps
        Suchseite: wie bisher (Welle 2) unvollständig — das Element
        allein hebt die Titelprüfung nicht auf."""
        self._browser({_q("Vendex", "terracore"): _page("en_leer", title="Just a moment...")})
        result, bc, _, lines = self._track("Vendex", "Terracore", 160, discover=[])
        self.assertIsNone(result)
        self.assertTrue(bc.errored, lines)


# ---------------------------------------------------------------------------
# BC-07: Suchanfrage ohne Fassungszusatz
# ---------------------------------------------------------------------------

# Aufgezeichneter Suchlauf „Charlotte de Witte the portal“ -> 3 Links.
PORTAL = "https://charlottedewittemusic.bandcamp.com/track/the-portal"
PORTAL_TECHNO = "https://charlottedewittemusic.bandcamp.com/track/the-portal-techno-version"
PORTAL_PSY = "https://charlottedewittemusic.bandcamp.com/track/the-portal-psytrance-version"
PORTAL_HITS = [(PORTAL, "The Portal"), (PORTAL_TECHNO, "The Portal (Techno Version)"),
               (PORTAL_PSY, "The Portal (Psytrance Version)")]
CDW = ["Charlotte de Witte", "Avalon", "GMS", "Age of Acid"]


def _cdw_page(mix, length):
    return {"title": "The Portal", "artist": None, "track_artist": "Charlotte de Witte",
            "page_artist": "Charlotte de Witte", "length": length, "mix": mix}


class SuchanfrageOhneFassungTests(_Case):
    """BC-07, bandcamp.py:find_upgrade."""

    def _sent(self, artist, title, all_artists=None):
        """Gesendete Suchadresse für einen Titel (Suchseite = echte Leerseite)."""
        self.drivers = []
        BandcampSearch._search_blocked = False
        self._browser({}, prefix_pages={SEARCH: _page("en_leer")})
        bc = BandcampSearch()
        bc.find_upgrade(artist, title, 200, all_artists=all_artists or [artist])
        return self._visited(SEARCH)

    def test_gesendete_suchadresse_ohne_fassungszusatz(self):
        """Die 19 Titel der Pruefliste mit geänderter Anfrage (Auswahl) und
        Titel, deren Anfrage gleich bleibt (Untertitel, Remix, Apostroph)."""
        cases = [
            ("YellowHeads", "Take Me Deeper - Peak Mode Mix", "take me deeper"),
            ("Charlotte de Witte", "The Portal - Techno Version", "the portal"),
            ("Charlotte de Witte", "The Portal - Psytrance Version", "the portal"),
            ("Vendex", "Terracore - Schranz Edit", "terracore"),
            ("UMEK", "Gatex - 25Y Remaster", "gatex"),
            ("Dione", "F The World - Remaster", "f the world"),
            ("Dione", "Door 2 Dreams - Edit Remaster", "door 2 dreams"),
            ("ZIGGY X", "Jingle Bell Rock - Hardstyle DJ Version", "jingle bell rock"),
            # Apostroph bleibt (_query_title), Fassung fällt weg
            ("Someone", "What's Up - Remaster", "what's up"),
            # Remix: Remixer + 'remix' bleiben, die Fassung fällt weg
            ("Someone", "Kick Back (Other Remix) - Remaster", "kick back other remix"),
            ("UMEK", "Gatex - Hertz Remix", "gatex hertz remix"),
            # unverändert
            ("Restricted", "Face Down (Ass Up) [Restricted & Revoxx Rework]", "face down ass up restricted & revoxx remix"),
            ("Maddix", "Around The World (La La La La La)", "around the world la la la la la"),
        ]
        for artist, title, query in cases:
            with self.subTest(title=title):
                self.assertEqual(self._sent(artist, title), [_q(artist, query)])

    def test_the_portal_techno_oeffnet_nur_die_techno_seite(self):
        """Fall 2 (echt): die breitere Anfrage liefert drei Treffer; „The
        Portal“ und „The Portal (Psytrance Version)“ scheitern schon am
        Trefferkopf — kein zusätzlicher Seitenabruf."""
        self._browser({_q("Charlotte de Witte", "the portal"): {
            "status": 200, "title": "Search: Charlotte de Witte the portal | Bandcamp",
            "html": _results_html(PORTAL_HITS)}})
        result, bc, opened, lines = self._track(
            "Charlotte de Witte", "The Portal - Techno Version", 439,
            {PORTAL_TECHNO: _cdw_page("Techno Version", 520)}, all_artists=CDW)
        self.assertEqual(opened, [PORTAL_TECHNO])
        self.assertEqual(result, (PORTAL_TECHNO, 520))
        self.assertTrue(any("2 Suchtreffer mit anderem Titel" in ln for ln in lines), lines)

    def test_the_portal_psytrance_oeffnet_nur_die_psytrance_seite(self):
        self._browser({_q("Charlotte de Witte", "the portal"): {
            "status": 200, "title": "Search: Charlotte de Witte the portal | Bandcamp",
            "html": _results_html(PORTAL_HITS)}})
        result, bc, opened, _ = self._track(
            "Charlotte de Witte", "The Portal - Psytrance Version", 448,
            {PORTAL_PSY: _cdw_page("Psytrance Version", 300)}, all_artists=CDW)
        self.assertEqual(opened, [PORTAL_PSY])
        self.assertIsNone(result)

    def _no_heading(self, artist, query, urls):
        """Suchseite mit Treffern OHNE Trefferkopf (nur Bild-Anker): jede Seite
        wird geöffnet — so greift die Seitenprüfung."""
        html = '<div class="results"><ul class="result-items">' + "".join(
            f'<li class="searchresult"><a href="{u}?from=search"></a></li>' for u in urls) + "</ul></div>"
        self._browser({_q(artist, query): {"status": 200, "title": f"Search: {artist} {query} | Bandcamp",
                                           "html": html}})

    def test_andere_fassung_ist_kein_fund(self):
        """Präzision (Pflicht): Spotify „The Portal - Techno Version“ gegen ein
        längeres „The Portal“ ohne Fassung und gegen ein längeres „The Portal
        (Psytrance Version)“ -> kein Fund, auch wenn die Seite geöffnet wird."""
        for url, mix in ((PORTAL, None), (PORTAL_PSY, "Psytrance Version")):
            with self.subTest(mix=mix):
                BandcampSearch._search_blocked = False
                self.drivers = []
                self._no_heading("Charlotte de Witte", "the portal", [url])
                result, bc, opened, lines = self._track(
                    "Charlotte de Witte", "The Portal - Techno Version", 439,
                    {url: _cdw_page(mix, 700)}, all_artists=CDW)
                self.assertEqual(opened, [url])
                self.assertIsNone(result, lines)

    def test_remaster_gegen_original_mix_ist_kein_fund(self):
        url = "https://dione.bandcamp.com/track/f-the-world-original-mix"
        self._no_heading("Dione", "f the world", [url])
        page = {"title": "F The World", "artist": None, "track_artist": "Dione", "page_artist": "Dione",
                "length": 420, "mix": "Original Mix"}
        result, _, opened, lines = self._track("Dione", "F The World - Remaster", 327, {url: page})
        self.assertEqual(opened, [url])
        self.assertIsNone(result, lines)

    def test_ohne_zusatz_gegen_techno_version_heutiger_stand(self):
        """Festgehalten (nicht geändert): Spotify „The Portal“ (ohne Zusatz)
        gegen „The Portal (Techno Version)“ ist kein Fund — am Trefferkopf
        aussortiert, und auf der Seite scheitert es an der Fassung
        (same_version)."""
        self._browser({_q("Charlotte de Witte", "the portal"): {
            "status": 200, "title": "Search: Charlotte de Witte the portal | Bandcamp",
            "html": _results_html(PORTAL_HITS)}})
        result, _, opened, _ = self._track(
            "Charlotte de Witte", "The Portal", 300,
            {PORTAL: _cdw_page(None, 290)}, all_artists=CDW)
        self.assertEqual(opened, [PORTAL])
        self.assertIsNone(result)
        BandcampSearch._search_blocked = False
        self.drivers = []
        self._no_heading("Charlotte de Witte", "the portal", [PORTAL_TECHNO])
        result, _, opened, lines = self._track(
            "Charlotte de Witte", "The Portal", 300,
            {PORTAL_TECHNO: _cdw_page("Techno Version", 520)}, all_artists=CDW)
        self.assertEqual(opened, [PORTAL_TECHNO])
        self.assertIsNone(result, lines)

    def test_ersatzweg_bekommt_denselben_titel(self):
        """Der Ersatzweg (Websuche) fragt ebenfalls ohne Fassungszusatz."""
        self._browser({}, prefix_pages={SEARCH: {"status": 200, "title": "Search", "html": ""}})
        with mock.patch.object(BandcampSearch, "_scan_pages", return_value=[]):
            bc = BandcampSearch()
            bc.find_upgrade("Charlotte de Witte", "The Portal - Techno Version", 439, all_artists=CDW)
        self.assertEqual(self.ddg.queries[:1], ["Charlotte de Witte the portal bandcamp"])

    def test_ersatzweg_remix_mit_fassung(self):
        self._browser({}, prefix_pages={SEARCH: {"status": 200, "title": "Search", "html": ""}})
        with mock.patch.object(BandcampSearch, "_scan_pages", return_value=[]):
            BandcampSearch().find_upgrade("Someone", "Kick Back (Other Remix) - Remaster", 200)
        self.assertEqual(self.ddg.queries[:1], ["Someone kick back other remix bandcamp"])


if __name__ == "__main__":
    unittest.main()
