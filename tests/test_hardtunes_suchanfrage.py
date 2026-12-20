"""Hardtunes: Suchanfrage ohne Fassungszusatz (Audit 04.12.2026, HT-05).

Anlass (echt gemessen 04.12.2026, aufgezeichnete Hardtunes-Suchseiten):
Kernfall K23 'Dione - F The World - Remaster'
(327 s). Die App suchte 'search=f+the+world+remaster' und bekam nur die
Top-10-Leiste (10 fremde Links) -> "nichts gefunden", errored=False, der Track
kam auf die Skip-Liste. 'search=f the world' liefert 30 Links, an erster
Stelle '/tunes/dione-f-the-world-remaster/105388' (H1 'Dione - F The World
(Remaster)', Laenge 05:27 = 327 s).

Ursache: die Anfrage war clean_base_title(spotify_title) — fuer den
Titelvergleich richtig (der Zusatz gehoert zur Identitaet der Fassung), fuer
die Hardtunes-Suche falsch: die Shop-Suche durchsucht die Fassungsangabe
offenbar nicht (Schluss aus K23 und K09, mehr ist nicht gemessen).

Absicht: NUR die Anfrage (erste Suchseite, Folgeseiten, Leerseiten-/Sperr-
Erkennung) kommt aus utils.search_base_title; Titelvergleich, Vorfilter,
Fassungs-/Remix-Pruefung, Laenge und Folgeseiten-Regel bleiben.

Alles offline: requests.get ist eine Attrappe; die noetigen Elemente der
gespeicherten Seiten (Links mit Ankertext, Paginierung, Top-10-Leiste,
Produktseite) sind hier nachgebaut, nicht die ganzen Seiten.
"""

import unittest
from unittest import mock

import requests

from musicautomate.shops import hardtunes as ht_mod
from musicautomate.shops.blackreaper import _title_words
from musicautomate.shops.hardtunes import HardtunesSearch
from musicautomate.shops.utils import clean_base_title

BASE = "https://www.hardtunes.com"
TUNES = BASE + "/tunes/"
SEARCH = BASE + "/search?search="

# Top-10-Leiste, die Hardtunes auf JEDER Suchseite zeigt (auch ohne Treffer):
# echte Links aus aufgezeichneten Suchseiten.
TOP10 = [
    ("osiris-destroy-all-humans-angerfist-remix-original-mix/104932", "Destroy All Humans (Angerfist Remix) (Original Mix)"),
    ("bssels-and-t.m.o.-crazy-mf-live-edit-original-mix/105000", "CRAZY MF (LIVE EDIT) (Original Mix)"),
    ("bssels-and-t.m.o.-break-the-system-original-mix/104999", "BREAK THE SYSTEM (Original Mix)"),
    ("unexist-time-to-say-goodbye-extended-mix/105330", "Time To Say Goodbye (Extended Mix)"),
    ("nosferatu-no-kings-remain-original-mix/105138", "No Kings Remain (Original Mix)"),
    ("reoffenderz-stupid-experts-extended-mix/105147", "Stupid Experts (Extended Mix)"),
    ("loic-d-melody-of-the-world-revealer-live-edit-original-mix/104922", "Melody Of The World (Revealer Live Edit) (Original Mix)"),
    ("revealer-and-missy-chemistry-original-mix/104917", "Chemistry (Original Mix)"),
    ("screecher-dimma-crash-the-party-extended-mix/104709", "Crash The Party (Extended Mix)"),
    ("kili-and-rosbeek-007/105184", "007"),
]

# Trefferfeld der echten Suchseite 'search=f the world' (03_f_the_world_200.html):
# 21 Links vor der Top-10-Leiste (Loic D steht in beiden), zusammen 30.
K23_RICHTIG = "dione-f-the-world-remaster/105388"
F_THE_WORLD_TREFFER = [
    (K23_RICHTIG, "F The World (Remaster)"),
    ("loic-d-melody-of-the-world-revealer-live-edit-original-mix/104922", "Melody Of The World (Revealer Live Edit) (Original Mix)"),
    ("unexist-and-satronica-fuck-the-world-radio-edit/101509", "Fuck The World (Radio Edit)"),
    ("unexist-and-satronica-fuck-the-world-original-mix/101507", "Fuck The World (Original Mix)"),
    ("technohead-end-of-the-world-original-mix/100544", "End Of The World (Original Mix)"),
    ("advanced-dealer-destroyer-of-the-worlds-original-mix/97335", "DESTROYER OF THE WORLDS (Original Mix)"),
    ("advanced-dealer-destroyer-of-the-worlds-original-mix/97334", "DESTROYER OF THE WORLDS (Original Mix)"),
    ("audiotricz-top-of-the-world-extended-mix/90007", "Top Of The World (Extended Mix)"),
    ("jeypieh-end-of-the-world/87840", "End Of The World"),
    ("gridkiller-from-another-world-radio-edit/79420", "From Another World (Radio Edit)"),
    ("gridkiller-from-another-world-original-mix/79418", "From Another World (Original Mix)"),
    ("lunakorpz-and-omnya-ghost-of-the-underworld-extended-mix/79147", "GHOST OF THE UNDERWORLD (Extended Mix)"),
    ("aftershock-top-of-the-world/69241", "Top Of The World"),
    ("queen-city-hooligan-gabbers-of-the-world/67188", "Gabbers Of The World"),
    ("aftershock-top-of-the-world-extended-mix/76033", "Top Of The World (Extended Mix)"),
    ("aftershock-top-of-the-world/76032", "Top Of The World"),
    ("the-dj-producer-21st-century-core-research-pt.2-orchestrations-for-the-end-of-the-world/67286",
     "21st Century Core - Research Pt.2 (Orchestrations For The End Of The World)"),
    ("sytri-x-fck-the-world/57067", "F*ck the World"),
    ("nanostorm-the-pall-of-the-past-world/56649", "The Pall of the Past World"),
    ("formek-from-the-hashes-of-this-world-original/57048", "From The Hashes of This World (Original)"),
    ("the-preachers-hellhole-of-the-world/54479", "Hellhole Of The World"),
]


def _resp(status=200, text=""):
    fake = mock.Mock(status_code=status, text=text)
    if status >= 400:
        fake.raise_for_status.side_effect = requests.HTTPError(f"{status} Error", response=fake)
    else:
        fake.raise_for_status = mock.Mock()
    return fake


def _search_page(hits, query_for_pages=None, page=1, last_page=None):
    """Suchseite wie die echte: Trefferfeld (panel-artists), Top-10-Leiste,
    Paginierung mit Seitenzahlen (aktuelle Seite als li.active)."""
    def items(pairs):
        return "".join(f'<div class="release-list-item"><a href="{TUNES}{slug}">{text}</a></div>'
                       for slug, text in pairs)
    field = f'<div class="panel-artists">{items(hits)}</div>' if hits else ""
    top = f'<div class="top-10-list">{items(TOP10)}</div>'
    pag = ""
    if query_for_pages and last_page:
        lis = "".join(
            f'<li{" class=\"active\"" if n == page else ""}><a href="{BASE}/search/all/page/{n}/?search={query_for_pages}">{n}</a></li>'
            for n in range(1, last_page + 1))
        pag = f'<ul class="pagination">{lis}</ul>'
    return (f'<html><head><title>MP3 and WAV downloads at Hardtunes</title></head><body>'
            f'{field}{pag}{top}</body></html>')


def _product_page(h1, seconds):
    """Elemente der echten Produktseite (04_produkt_105388.html): <title> mit
    Hardtunes-Endung, music:duration, H1 'Artist - Titel (Fassung)', Feld
    'Length' mm:ss."""
    mm, ss = divmod(seconds, 60)
    return (f'<html><head><title>{h1} - MP3 and WAV downloads at Hardtunes</title>'
            f'<meta property="music:duration" content="{seconds}"/></head><body>'
            f'<div class="panel-heading"><h1>{h1}</h1></div>'
            f'<div class="form-group"><label class="col-xs-6 control-label">Length</label>'
            f'<div class="col-xs-6"><p class="form-control-static">{mm:02d}:{ss:02d}</p></div></div>'
            f'</body></html>')


class _Router:
    """Attrappe fuer requests.get: Seiten nach URL; eine nicht hinterlegte
    Suchseite liefert (wie echt gemessen) nur die Top-10-Leiste, ein nicht
    hinterlegter Tunes-Link einen fremden Track."""

    def __init__(self, pages=None):
        self.pages = dict(pages or {})
        self.calls = []

    def __call__(self, url, **kw):
        self.calls.append(url)
        if url in self.pages:
            return self.pages[url]
        if "/tunes/" in url:
            return _resp(200, _product_page("Fremd - Anderer Track (Extended Mix)", 400))
        return _resp(200, _search_page([]))

    def search_calls(self):
        return [u for u in self.calls if "/tunes/" not in u]

    def tunes_calls(self):
        return [u for u in self.calls if "/tunes/" in u]


def _run(router, artist, title, spotify_len, all_artists=None, log=None):
    ht = HardtunesSearch(log=log)
    with mock.patch.object(ht_mod.requests, "get", side_effect=router), \
         mock.patch.object(ht_mod.traceback, "print_exc"):
        result = ht.find_upgrade(artist, title, spotify_len, all_artists=all_artists)
    return ht, result


class _RuheZuruecksetzen(unittest.TestCase):
    def setUp(self):
        HardtunesSearch._rest_pool = None
        self.addCleanup(setattr, HardtunesSearch, "_rest_pool", None)


class TestK23FTheWorld(_RuheZuruecksetzen):
    """HT-05, Kernfall K23 'Dione - F The World - Remaster' (327 s)."""

    def _router(self):
        return _Router({
            # echt: 30 Links, Paginierung mit Seite 2
            SEARCH + "f+the+world": _resp(200, _search_page(F_THE_WORLD_TREFFER, "f the world", 1, 2)),
            # echt (aufgezeichnete Suchseite): nur die Top-10-Leiste
            SEARCH + "f+the+world+remaster": _resp(200, _search_page([])),
            TUNES + K23_RICHTIG: _resp(200, _product_page("Dione - F The World (Remaster)", 327)),
        })

    def test_k23_sucht_ohne_fassungszusatz_und_sieht_das_produkt(self):
        """Anfrage 'f+the+world'; abgerufen wird nur das Produkt 105388 (die
        anderen Links scheitern am Vorfilter); gleich lang -> kein Fund, aber
        'nicht länger' mit 327 s statt "nichts gefunden"; errored bleibt False.
        Keine Folgeseite: der Track war auf Seite 1 dabei."""
        router = self._router()
        lines = []
        ht, result = _run(router, "Dione", "F The World - Remaster", 327, ["Dione"], log=lines.append)
        self.assertEqual(router.search_calls(), [SEARCH + "f+the+world"])
        self.assertEqual(router.tunes_calls(), [TUNES + K23_RICHTIG])
        self.assertIsNone(result)
        self.assertFalse(ht.errored)
        self.assertEqual(ht.not_longer_len, 327)
        self.assertIn("Hardtunes: nicht länger", lines)

    def test_k23_die_29_anderen_links_scheitern_am_vorfilter(self):
        """Die breitere Anfrage bringt 29 fremde Links (20 im Trefferfeld, 10
        Top-10, Loic D doppelt) — keiner wird abgerufen."""
        need = _title_words("F The World - Remaster")
        artist_need = ht_mod._artist_needles(["Dione"])
        links = {TUNES + s for s, _ in F_THE_WORLD_TREFFER + TOP10}
        self.assertEqual(len(links), 30)
        durch = sorted(u for u in links if ht_mod._slug_may_match(u, need, artist_need))
        self.assertEqual(durch, [TUNES + K23_RICHTIG])

    def test_laengere_ausgabe_derselben_fassung_wird_gefunden(self):
        """Folge (b) des Befunds: 'F The World (Remaster) (Extended Mix)' war mit
        der alten Anfrage unerreichbar (angenommene Produktseite, nicht
        gemessen — zeigt nur den Weg)."""
        slug = "dione-f-the-world-remaster-extended-mix/200001"
        router = _Router({
            SEARCH + "f+the+world": _resp(200, _search_page([(slug, "F The World (Remaster) (Extended Mix)")])),
            TUNES + slug: _resp(200, _product_page("Dione - F The World (Remaster) (Extended Mix)", 420)),
        })
        ht, result = _run(router, "Dione", "F The World - Remaster", 327, ["Dione"])
        self.assertEqual(result, (TUNES + slug, 420))
        self.assertFalse(ht.errored)


class TestAnfrageJeTitel(_RuheZuruecksetzen):
    """Die tatsaechlich gesendete Anfrage je Beispieltitel (HT-05)."""

    FAELLE = [
        ("Dione", "F The World - Remaster", "f+the+world"),
        ("Vendex", "Terracore - Schranz Edit", "terracore"),
        ("Charlotte de Witte", "The Portal - Techno Version", "the+portal"),
        ("YellowHeads", "Take Me Deeper - Peak Mode Mix", "take+me+deeper"),
        ("Lisa Lashes", "Unbelievable 2026 - 2026 Edit", "unbelievable+2026"),
        ("Dione", "Door 2 Dreams - Edit Remaster", "door+2+dreams"),
        # unveraendert gegenueber der alten Anfrage:
        ("Restricted", "Face Down (Ass Up) [Restricted & Revoxx Rework]", "face+down+ass+up"),
        ("Maddix", "Around The World (La La La La La)", "around+the+world+la+la+la+la+la"),
        ("Dr. Peacock", "Trip to Valhalla - Noxiouz & Satirized Remix", "trip+to+valhalla"),
        ("Radical Redemption", "Brutal 6.0 - Radical's Resurrexion Remix", "brutal+6.0"),
        ("sin:port", "Recalibrate - Original Mix", "recalibrate"),
    ]

    def test_anfrage_ohne_fassungszusatz(self):
        for artist, title, query in self.FAELLE:
            with self.subTest(title=title):
                router = _Router()
                ht, result = _run(router, artist, title, 200, [artist])
                self.assertEqual(router.search_calls(), [SEARCH + query])
                self.assertIsNone(result)
                self.assertFalse(ht.errored)

    def test_titel_nur_aus_zusatz_behaelt_die_heutige_anfrage(self):
        """Bleibt ohne Fassungsangabe nichts uebrig, gilt der ganze Basistitel."""
        for title in ("Remaster", "Hardstyle Edit", "Remaster - Extended Mix"):
            with self.subTest(title=title):
                expected = clean_base_title(title)
                self.assertTrue(expected)
                router = _Router()
                _run(router, "Dione", title, 200, ["Dione"])
                self.assertEqual(router.search_calls(), [SEARCH + expected.replace(" ", "+")])


class TestFolgeseiten(_RuheZuruecksetzen):
    """Folgeseiten benutzen dieselbe Anfrage — auch fuer die Sperr-/Leer-
    seiten-Erkennung (_looks_blocked vergleicht den Seitentitel mit der
    gesendeten Anfrage), kein Rueckfall auf die alte."""

    def test_folgeseite_mit_derselben_anfrage(self):
        page2 = f"{BASE}/search/all/page/2/?search=f the world"
        router = _Router({
            SEARCH + "f+the+world": _resp(200, _search_page(F_THE_WORLD_TREFFER[1:], "f the world", 1, 2)),
            page2: _resp(200, _search_page([(K23_RICHTIG, "F The World (Remaster)")], "f the world", 2, 2)),
            TUNES + K23_RICHTIG: _resp(200, _product_page("Dione - F The World (Remaster)", 327)),
        })
        ht = HardtunesSearch()
        seen = []
        orig = HardtunesSearch._search_page

        def spy(self_, url, query, follow_up=False):
            seen.append((url, query, follow_up))
            return orig(self_, url, query, follow_up=follow_up)

        with mock.patch.object(ht_mod.requests, "get", side_effect=router), \
             mock.patch.object(HardtunesSearch, "_search_page", spy), \
             mock.patch.object(ht_mod.traceback, "print_exc"):
            result = ht.find_upgrade("Dione", "F The World - Remaster", 327, all_artists=["Dione"])
        self.assertIsNone(result)
        self.assertEqual(ht.not_longer_len, 327)
        self.assertEqual(seen, [(SEARCH + "f+the+world", "f the world", False),
                                (page2, "f the world", True)])


class TestPraezision(_RuheZuruecksetzen):
    """Pflicht-Gegenproben: die breitere Anfrage bringt mehr Produkte desselben
    Titels vor die Pruefung; eine ANDERE Fassung bleibt kein Fund."""

    def _one(self, artist, title, spotify_len, slug, h1, seconds, query):
        router = _Router({
            SEARCH + query: _resp(200, _search_page([(slug, h1.split(" - ", 1)[1])])),
            TUNES + slug: _resp(200, _product_page(h1, seconds)),
        })
        lines = []
        ht, result = _run(router, artist, title, spotify_len, [artist], log=lines.append)
        self.assertEqual(router.search_calls(), [SEARCH + query])
        self.assertEqual(router.tunes_calls(), [TUNES + slug], "Kandidat muss geprueft werden")
        return ht, result, lines

    def test_remaster_gegen_laengere_andere_fassung_ist_kein_fund(self):
        for h1 in ("Dione - F The World (Original Mix)", "Dione - F The World (Extended Mix)"):
            with self.subTest(h1=h1):
                ht, result, lines = self._one("Dione", "F The World - Remaster", 327,
                                              "dione-f-the-world-x/300001", h1, 400, "f+the+world")
                self.assertIsNone(result)
                self.assertFalse(ht.errored)
                self.assertIsNone(ht.not_longer_len)

    def test_schranz_edit_gegen_laengeren_original_mix_ist_kein_fund(self):
        for h1 in ("Vendex - Terracore (Original Mix)", "Vendex - Terracore (Extended Mix)"):
            with self.subTest(h1=h1):
                ht, result, lines = self._one("Vendex", "Terracore - Schranz Edit", 275,
                                              "vendex-terracore-original-mix/300002", h1, 350, "terracore")
                self.assertIsNone(result)
                self.assertFalse(ht.errored)

    def test_ohne_zusatz_gegen_remaster_wie_heute(self):
        """Spotify 'F The World' (ohne Zusatz) gegen 'F The World (Remaster)':
        heute 'Titel passt nicht' — der Remaster-Zusatz zaehlt im
        Titelvergleich als eigene Fassung. Festgehalten, nicht geaendert."""
        ht, result, lines = self._one("Dione", "F The World", 200, K23_RICHTIG,
                                      "Dione - F The World (Remaster)", 327, "f+the+world")
        self.assertIsNone(result)
        self.assertIsNone(ht.not_longer_len)
        self.assertIn("Hardtunes: Titel passt nicht", lines)


if __name__ == "__main__":
    unittest.main()
