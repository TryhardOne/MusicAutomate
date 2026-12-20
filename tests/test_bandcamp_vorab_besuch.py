"""Bandcamp: Zwischenseite der Suche ueber einen Vorab-Besuch der Artist-Seite
heben (01.12.2026: Bandcamp lieferte keine Treffer mehr).

bandcamp.py:_search (vorher Z. 443-448): die Suchseite zeigt in
einem frischen headless Firefox IMMER die Fastly-Zwischenseite "Client
Challenge"; _search sperrte sie daraufhin fuer den ganzen Lauf, die echte
Bandcamp-Suche lief seit dem 21.11.2026 praktisch nie mehr. Gemessen am
01.12.2026: nach EINEM Besuch einer Kuenstler-Unterseite
(<name>.bandcamp.com/music, auch eine 404-Seite; sie setzt das Cookie
cart_client_id) laedt die Suche im SELBEN Browser normal — auch mehrfach;
ohne das Cookie bleibt die Zwischenseite.

Jetzt: Zwischenseite -> einmal die Artist-Seite (dieselbe Adresse wie der
Ersatzweg) -> genau ein weiterer Suchversuch. Bleibt die Zwischenseite, gilt
alles wie vorher (Sperre fuer den Lauf, Ersatzweg).

Umgestellt 04.12.2026 (Audit BC-06): die Artist-Seite kommt VOR der ersten
Suche (37 von 37 Echtlaeufen bekamen sonst zuerst die Zwischenseite); die
Erkennung von Sperre und Ersatzweg ist unveraendert. Neu: ein Artist ohne
Bandcamp-Adresse sperrt den Lauf nicht mehr (Audit 04.12.2026, uebersehen
[bandcamp], tests/test_bandcamp_audit_0412.py)."""

import unittest
from unittest import mock

from musicautomate.shops import utils as shop_utils
from musicautomate.shops.bandcamp import BandcampSearch
from tests import test_bandcamp_search_blocked as base

SEARCH_URL = base.SEARCH_URL
SITE = base.SITE
TRACK = base.TRACK
WARMUP_URL = SITE + "/music"
RESULTS = {"status": 200, "title": "Search: Amazingblaze kick back | Bandcamp",
           "anchors": [TRACK + "?from=search", "https://bandcamp.com/discover"]}


class CookieDriver(base.FakeDriver):
    """Wie FakeDriver, aber die Suchseite zeigt die Zwischenseite, bis im
    selben Browser die Artist-Seite geladen wurde (das Cookie der Messung).
    cleared=False: die Zwischenseite bleibt trotzdem."""

    def __init__(self, pages, cleared=True, on_warmup=None):
        super().__init__(pages)
        self.cleared = cleared
        self.on_warmup = on_warmup
        self.cookie = False

    def get(self, url):
        if url == SEARCH_URL:
            self.visited.append(url)
            self._page = RESULTS if (self.cookie and self.cleared) else base.CHALLENGE
            return
        super().get(url)
        if url.endswith(".bandcamp.com/music"):
            self.cookie = True
            if self.on_warmup:
                self.on_warmup()


def _visits(driver, url):
    return sum(1 for u in driver.visited if u == url)


class VorabBesuchTests(base._Case):

    def test_zwischenseite_vorab_besuch_dann_laedt_die_suche(self):
        """bandcamp.py:_search: Zwischenseite sperrte die Suche sofort.
        Jetzt: Artist-Seite im selben Browser, Suche noch einmal -> ihre
        Treffer gelten, nicht gesperrt, kein Ersatzweg, kein errored."""
        driver = CookieDriver({WARMUP_URL: {"status": 404, "title": "Bandcamp"}})
        self._patched(driver)
        bc = self._search()
        links = bc._search("Amazingblaze", "kick back")
        self.assertEqual(links, [TRACK])
        self.assertFalse(BandcampSearch._search_blocked)
        self.assertFalse(bc.errored)
        self.assertEqual(driver.visited, [WARMUP_URL, SEARCH_URL])
        self.assertEqual(self.factory.call_count, 1, "derselbe Browser")

    def test_find_upgrade_nimmt_die_treffer_ohne_ersatzweg(self):
        driver = CookieDriver({WARMUP_URL: {"status": 200, "title": "Music | Amazingblaze"}})
        self._patched(driver)
        bc = self._search()
        page = {"title": "Kick Back", "artist": None, "page_artist": "Amazingblaze",
                "length": 275, "mix": "Extended Mix"}
        with mock.patch.object(bc, "_discover") as discover, \
                mock.patch.object(bc, "_parse_page", return_value=page):
            result = bc.find_upgrade("Amazingblaze", "Kick Back - Radio Edit", 213)
        self.assertEqual(result, (TRACK, 275))
        discover.assert_not_called()
        self.assertFalse(bc.errored)

    def test_zwischenseite_bleibt_genau_ein_weiterer_versuch_dann_wie_bisher(self):
        """Bleibt die Zwischenseite auch nach dem Vorab-Besuch: genau EIN
        weiterer Suchversuch, dann Sperre fuer den Lauf und Ersatzweg
        (kein errored aus der Suche selbst)."""
        driver = CookieDriver({WARMUP_URL: {"status": 404, "title": "Bandcamp"}}, cleared=False)
        self._patched(driver)
        bc = self._search()
        self.assertEqual(bc._search("Amazingblaze", "kick back"), [])
        self.assertTrue(BandcampSearch._search_blocked)
        self.assertFalse(bc.errored)
        self.assertEqual(driver.visited, [WARMUP_URL, SEARCH_URL])
        # Gesperrt: der naechste Track laedt die Suchseite nicht mehr.
        self._search()._search("Amazingblaze", "kick back")
        self.assertEqual(self.factory.call_count, 1)

    def test_zwischenseite_bleibt_find_upgrade_nimmt_den_ersatzweg(self):
        driver = CookieDriver({WARMUP_URL: {"status": 404, "title": "Bandcamp"}}, cleared=False)
        self._patched(driver)
        bc = self._search()
        with mock.patch.object(bc, "_discover", return_value=[]) as discover:
            self.assertIsNone(bc.find_upgrade("Amazingblaze", "Kick Back - Radio Edit", 213))
        discover.assert_called_once()

    def test_ohne_zwischenseite_ein_vorab_besuch_und_eine_suche(self):
        """Vorher: Suche ohne Zwischenseite ohne Vorab-Besuch. Seit 04.12.2026
        (Audit BC-06) immer erst die Artist-Seite, dann genau eine Suche."""
        driver = base.FakeDriver({SEARCH_URL: RESULTS})
        self._patched(driver)
        links = self._search()._search("Amazingblaze", "kick back")
        self.assertEqual(links, [TRACK])
        self.assertEqual(driver.visited, [WARMUP_URL, SEARCH_URL])

    def test_stop_waehrend_des_vorab_besuchs(self):
        """Stop (utils.cancel_pending_waits) waehrend der Artist-Seite: keine
        weitere Suche, keine Sperre fuer den Lauf, unvollstaendig (errored —
        nicht in die Skip-Liste)."""
        self.addCleanup(shop_utils._STOP_WAITING.clear)
        driver = CookieDriver({WARMUP_URL: {"status": 404, "title": "Bandcamp"}},
                              on_warmup=shop_utils.cancel_pending_waits)
        self._patched(driver)
        bc = self._search()
        with mock.patch.object(bc, "_discover") as discover:
            self.assertIsNone(bc.find_upgrade("Amazingblaze", "Kick Back - Radio Edit", 213))
        discover.assert_not_called()
        self.assertEqual(driver.visited, [WARMUP_URL])
        self.assertTrue(bc.errored)
        self.assertFalse(BandcampSearch._search_blocked)

    def test_abrufe_je_track_hoechstens_zwei_mehr(self):
        """Vorher hoechstens 2 Suchseiten-Abrufe je Track (zwei Versuche bei
        Selenium-Fehlern). Der Vorab-Besuch kommt nur EINMAL je Track vor,
        auch wenn der zweite Versuch (neuer Browser) wieder die
        Zwischenseite sieht: hoechstens 2 + 2 Abrufe."""
        drivers = []

        def make():
            if not drivers:
                d = CookieDriver({WARMUP_URL: {"status": 404, "title": "Bandcamp"}})
                real_get = d.get

                def get(url, _real=real_get, _d=d):
                    if url == SEARCH_URL and _d.cookie:
                        _d.visited.append(url)
                        raise RuntimeError("Browser abgestuerzt")
                    _real(url)
                d.get = get
            else:
                d = CookieDriver({WARMUP_URL: {"status": 404, "title": "Bandcamp"}})
            drivers.append(d)
            return d

        self._patched(None)
        self.factory.side_effect = make
        bc = self._search()
        self.assertEqual(bc._search("Amazingblaze", "kick back"), [])
        visited = [u for d in drivers for u in d.visited]
        # Seit 04.12.2026 (BC-06): Artist-Seite, Suche (Absturz), Suche im
        # zweiten Browser — ein Abruf weniger als vorher.
        self.assertEqual(visited, [WARMUP_URL, SEARCH_URL, SEARCH_URL])
        self.assertLessEqual(len(visited), BandcampSearch.MAX_SEARCH_WARMUPS * 2 + 2)
        # Der zweite Browser hatte keinen Vorab-Besuch: kein Beleg fuer eine
        # Sperre, nur dieser Track nimmt den Ersatzweg (Gegenpruefung
        # 01.12.2026, tests/test_bandcamp_pruefer_0112.py).
        self.assertFalse(BandcampSearch._search_blocked)
        self.assertTrue(bc._search_fallback)

    def test_ohne_lateinischen_artist_kein_vorab_besuch(self):
        """Artist ohne Bandcamp-Subdomain (_site_slugs leer): keine Adresse
        fuer den Vorab-Besuch. Umgestellt 04.12.2026 (Audit, uebersehen
        [bandcamp]): die Zwischenseite ist dann kein Beleg fuer eine Sperre —
        nur dieser Track nimmt den Ersatzweg, der Lauf bleibt ungesperrt."""
        url = "https://bandcamp.com/search?q=%D0%90%D0%91+kick+back"
        driver = base.FakeDriver({url: base.CHALLENGE})
        self._patched(driver)
        bc = self._search()
        self.assertEqual(bc._search("АБ", "kick back"), [])
        self.assertEqual(driver.visited, [url])
        self.assertFalse(BandcampSearch._search_blocked)
        self.assertTrue(bc._search_fallback)


# Ausschnitt einer echten Suchseite ("EFESIAN hardcore", 01.12.2026; Werte von
# search_page_id/search_sig neutralisiert): Bandcamp haengt an jeden Treffer
# Such-Parameter, search_rank/search_sig je Treffer verschieden.
_Q = ("?from=search&search_item_id={id}&search_item_type=t&search_match_part=%3F"
      "&search_page_id=1000000001&search_page_no=1&search_rank={rank}&search_sig={sig}")
EF = "https://efesian.bandcamp.com/track/"
REAL_ANCHORS = [
    EF + "hardcore" + _Q.format(id=1392760946, rank=1, sig="00000000000000000000000000000001"),
    "https://gjonesbass.bandcamp.com/track/elysian-hardcore"
    + _Q.format(id=3338702204, rank=4, sig="00000000000000000000000000000002"),
    EF + "hardcore-extended-mix" + _Q.format(id=1945755513, rank=3, sig="00000000000000000000000000000003"),
    EF + "hardcore-extended-mix" + _Q.format(id=1945755513, rank=3, sig="00000000000000000000000000000003") + "#lyrics",
    EF + "hardcore" + _Q.format(id=1392760946, rank=1, sig="00000000000000000000000000000001"),
]


class SuchTrefferTests(base._Case):
    """bandcamp.py:_search (vorher Z. 459-465): die Suchseite lief seit
    dem 21.11. nie; jetzt laeuft sie wieder, und der Echtlauf zeigte: der Fund
    trug ~250 Zeichen Such-Parameter (search_sig ...) in die Ergebnisliste,
    und die Kandidaten kamen ungeordnet aus einem set (das Extended zuletzt)."""

    def test_such_parameter_werden_abgeschnitten_und_doppelte_entfernt(self):
        driver = base.FakeDriver({"https://bandcamp.com/search?q=EFESIAN+hardcore": {
            "status": 200, "title": "Search: EFESIAN hardcore | Bandcamp", "anchors": REAL_ANCHORS}})
        self._patched(driver)
        links = self._search()._search("EFESIAN", "hardcore")
        self.assertEqual(links, [EF + "hardcore", "https://gjonesbass.bandcamp.com/track/elysian-hardcore",
                                 EF + "hardcore-extended-mix"])

    def test_find_upgrade_prueft_die_passende_laengere_fassung_zuerst(self):
        driver = base.FakeDriver({"https://bandcamp.com/search?q=EFESIAN+hardcore": {
            "status": 200, "title": "Search: EFESIAN hardcore | Bandcamp", "anchors": REAL_ANCHORS}})
        self._patched(driver)
        bc = self._search()
        page = {"title": "Hardcore", "artist": None, "track_artist": "EFESIAN",
                "page_artist": "EFESIAN", "length": 284, "mix": "Extended Mix"}
        with mock.patch.object(bc, "_parse_page", return_value=page) as parse:
            result = bc.find_upgrade("EFESIAN", "Hardcore", 180)
        self.assertEqual(result, (EF + "hardcore-extended-mix", 284))
        parse.assert_called_once_with(EF + "hardcore-extended-mix")


class SuchAnfrageTests(base._Case):
    """bandcamp.py:_search (Abfrage aus clean_base_title): Echtlauf
    01.12.2026 P5 "Mansy - What's Going On": die Abfrage lautete
    "Mansy what s going on" (Apostroph zu Leerzeichen) -> Bandcamp 0 Treffer;
    mit "what's" 1 Treffer (gemessen). Kuerzel-Fragmente wieder anhaengen."""

    def test_apostroph_bleibt_in_der_abfrage(self):
        for title, q in (("What\u2019s Going On", "Mansy+what%27s+going+on"),
                         ("Don't Stop - Radio Edit", "Mansy+don%27t+stop"),
                         ("I'm What's Left", "Mansy+i%27m+what%27s+left")):
            with self.subTest(title=title):
                driver = base.FakeDriver({})
                self._patched(driver)
                self._search().find_upgrade("Mansy", title, 195)
                self.assertIn(f"https://bandcamp.com/search?q={q}", driver.visited)

    def test_einzelbuchstabe_ohne_apostroph_bleibt_ein_wort(self):
        """Gegenpruefung 01.12.2026 (bandcamp.py:199/465).
        Root-Cause: der Apostroph wurde aus dem bereinigten Titel GERATEN —
        'Vitamin D' wurde zu "vitamin'd", 'Re Re Re' zu "re're re". Jetzt
        steht er nur dort, wo ihn der Spotify-Titel traegt."""
        for title, q in (("Vitamin D", "Mansy+vitamin+d"), ("Re Re Re", "Mansy+re+re+re"),
                         ("Type S", "Mansy+type+s"), ("What's Plan D", "Mansy+what%27s+plan+d")):
            with self.subTest(title=title):
                driver = base.FakeDriver({})
                self._patched(driver)
                self._search().find_upgrade("Mansy", title, 195)
                self.assertIn(f"https://bandcamp.com/search?q={q}", driver.visited)

    def test_find_upgrade_sucht_mit_apostroph(self):
        driver = base.FakeDriver({})
        self._patched(driver)
        self._search().find_upgrade("Mansy", "What's Going On - Radio Edit", 195)
        self.assertIn("https://bandcamp.com/search?q=Mansy+what%27s+going+on", driver.visited)


class KandidatenGrenzeTests(base._Case):
    """bandcamp.py:find_upgrade: die Suchseite liefert ungefiltert jeden
    Track-Link (Echtlauf 01.12.2026 G3 "Mansy - Na Na Na": 12 fremde Treffer,
    15 Abrufe, 80 s). Vorher (Ersatzweg) hoechstens 1 + MAX_DISCOVERY_PAGES +
    MAX_DISCOVERY_LINKS = 15 Abrufe je Track; mit Vorab-Besuch duerfen es
    hoechstens zwei mehr sein -> 3 + MAX_SEARCH_LINKS <= 17."""

    def test_hoechstens_max_search_links_kandidaten_extended_zuerst(self):
        anchors = [f"https://other{i}.bandcamp.com/track/na-thing-{i}" for i in range(20)]
        anchors.append("https://uaouk.bandcamp.com/track/na-na-na-extended-mix")
        driver = base.FakeDriver({"https://bandcamp.com/search?q=Mansy+na+na+na": {
            "status": 200, "title": "Search | Bandcamp", "anchors": anchors}})
        self._patched(driver)
        bc = self._search()
        page = {"title": "Something Else", "artist": None, "track_artist": "X",
                "page_artist": "X", "length": 300, "mix": None}
        with mock.patch.object(bc, "_parse_page", return_value=page) as parse:
            self.assertIsNone(bc.find_upgrade("Mansy", "Na Na Na", 190))
        checked = [c.args[0] for c in parse.call_args_list]
        self.assertEqual(len(checked), BandcampSearch.MAX_SEARCH_LINKS)
        self.assertEqual(checked[0], "https://uaouk.bandcamp.com/track/na-na-na-extended-mix")
        self.assertLessEqual(3 + BandcampSearch.MAX_SEARCH_LINKS,
                             1 + BandcampSearch.MAX_DISCOVERY_PAGES + BandcampSearch.MAX_DISCOVERY_LINKS + 2)


if __name__ == "__main__":
    unittest.main()
