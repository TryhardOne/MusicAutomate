"""Audit 04.12.2026, WS-01: fast jede zweite Websuche (Bibliothek ddgs) endete
grundlos "unvollstaendig".

Anlass (Echtmessung 04.12.2026, 11:12-11:35, ddgs 9.16.1): 4 von 10
Hypeddit-Kernfaellen endeten mit "DDG Fehler: No results found." -> errored;
im Nachlauf lieferte jede der vier Suchen beim ersten neuen Versuch 7 Treffer
(K05 YellowHeads - Take Me Deeper - Peak Mode Mix: hypeddit.com/zy7btk stand in
der als "leer" gemeldeten Yahoo-Antwort). Ausfall je einzelner Suche: 15 von 33.

Ursache: ddgs baut jeden Client mit ZUFAELLIGER Browser-Kennung; mit einer
Handy-/Safari-Kennung liefert Yahoo eine Seitenform, die der Auswerter der
Bibliothek nicht liest. HypedditSearch._ddg_search und
BandcampSearch._ddg_results fragten je Anfrage genau EINMAL.

Absicht: Eine gemeinsame Websuche (shops/utils.web_search) fragt bis zu
WEB_SEARCH_TRIES Mal, jedes Mal mit frischem DDGS (neue Kennung) und der
bisherigen Pause davor; nur Lexikon-Treffer zaehlen nicht als Antwort (jetzt
auch bei Bandcamp). Faellt die Websuche ganz aus (drei ausgeschoepfte Suchen in
Folge), ruht sie WEB_SEARCH_REST_S Sekunden fuer beide Shops gemeinsam; danach
prueft EIN Versuch. "Nicht beantwortet" bleibt errored, nie "kein Treffer".
"""

import threading
import unittest
from unittest import mock

from musicautomate.shops import bandcamp as bc_mod
from musicautomate.shops import hypeddit as hyp_mod
from musicautomate.shops import utils as su
from musicautomate.shops.bandcamp import BandcampSearch
from musicautomate.shops.hypeddit import HypedditSearch

from tests.test_bandcamp_search_blocked import FakeDriver, SITE

# Echter Fall K05 (aufgezeichnete Shop-Antworten).
K05_ARTIST = "YellowHeads"
K05_TITLE = "Take Me Deeper - Peak Mode Mix"
K05_GATE = "https://hypeddit.com/zy7btk"
K05_QUERY = f"{K05_ARTIST} {K05_TITLE} hypeddit.com"
# Antwort des zweiten Versuchs (gekuerzt wie im Nachlauf: 7 Treffer, ein Gate).
K05_TREFFER = [
    {"href": "https://www.beatport.com/track/take-me-deeper/1", "title": "Take Me Deeper"},
    {"href": "https://soundcloud.com/yellowheads/take-me-deeper", "title": "Take Me Deeper"},
    {"href": K05_GATE, "title": "YellowHeads - Take Me Deeper (Peak Mode Mix)"},
    {"href": "https://en.wikipedia.org/wiki/YellowHeads", "title": "YellowHeads"},
]
NO_RESULTS = Exception("No results found.")
WIKI = [{"href": "https://en.wikipedia.org/wiki/YellowHeads", "title": "YellowHeads"}]
GROK = [{"href": "https://grokipedia.com/page/YellowHeads", "title": "YellowHeads"}]


def _ddgs(outcomes):
    """DDGS-Ersatz: jede Anfrage nimmt das naechste Ergebnis aus `outcomes`
    (das letzte wiederholt sich). Zaehlt Anfragen und frische Instanzen."""
    state = {"queries": [], "instances": 0}

    class FakeDDGS:
        def __init__(self):
            state["instances"] += 1

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def text(self, query, max_results=30):
            state["queries"].append(query)
            o = outcomes[min(len(state["queries"]), len(outcomes)) - 1]
            if callable(o) and not isinstance(o, list):
                o = o()
            if isinstance(o, BaseException):
                raise o
            return list(o)

    FakeDDGS.state = state
    return FakeDDGS


class _Uhr:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class _Case(unittest.TestCase):
    def setUp(self):
        self.sleep = mock.Mock()
        self.uhr = _Uhr()
        self.stop = threading.Event()
        for p in (
            mock.patch.object(hyp_mod.time, "sleep", self.sleep),
            mock.patch.object(su, "_web_search_now", self.uhr, create=True),
            mock.patch.object(su, "_STOP_WAITING", self.stop),
        ):
            p.start()
            self.addCleanup(p.stop)

    # --- Hypeddit ueber find_track_url -------------------------------------
    def hyp(self, outcomes, fetched=None):
        """find_track_url fuer K05; gibt (instanz, url, fake, log) zurueck."""
        fake = _ddgs(outcomes)
        log = []
        hs = HypedditSearch(log=log.append, spotify_len=376)
        seen = fetched if fetched is not None else []

        def fetch(url):
            seen.append(url)
            return {"title": "Take Me Deeper", "artist": "YellowHeads", "genre": "",
                    "uid": "zy7btk", "has_download": False, "duration": None}

        hs._fetch_track_info = fetch
        with mock.patch.object(hyp_mod, "DDGS", fake):
            url = hs.find_track_url(K05_ARTIST, K05_TITLE, all_artists=["YellowHeads", "Lautaro Gabioud"])
        return hs, url, fake, log

    # --- Bandcamp ueber den Ersatzweg (_discover -> _ddg_results) ----------
    def bc(self, outcomes, pages=None):
        fake = _ddgs(outcomes)
        log = []
        driver = FakeDriver(pages or {})
        with mock.patch.object(bc_mod, "DDGS", fake), \
             mock.patch.object(bc_mod, "make_firefox_driver", mock.Mock(return_value=driver)), \
             mock.patch.object(bc_mod, "safe_quit_driver"), \
             mock.patch.object(bc_mod.traceback, "print_exc"):
            bc = BandcampSearch(log=log.append)
            links = bc._discover(["Amazingblaze"], "Kick Back - Radio Edit", "kick back")
        return bc, links, fake, log

    def erschoepfe(self, n):
        """n Hypeddit-Suchen, die alle Versuche ausschoepfen."""
        for _ in range(n):
            hs, _, fake, _ = self.hyp([NO_RESULTS])
            self.assertTrue(hs.errored)


class TestVersucheHypeddit(_Case):
    def test_erster_versuch_leer_zweiter_liefert(self):
        """K05: erster Versuch "No results found.", zweiter liefert die 7
        Treffer -> das Gate wird geprueft, die Suche ist vollstaendig, genau
        zwei Anfragen mit je frischem DDGS."""
        fetched = []
        hs, url, fake, log = self.hyp([NO_RESULTS, K05_TREFFER], fetched)
        self.assertIsNone(url)                      # zy7btk: kein Free Download
        self.assertFalse(hs.errored)
        self.assertEqual(fake.state["queries"], [K05_QUERY, K05_QUERY])
        self.assertEqual(fake.state["instances"], 2)
        self.assertEqual(fetched, [K05_GATE])
        self.assertTrue(any("1" in line and "4" in line and "No results found." in line
                            for line in log), log)
        self.assertIn("DDG Treffer gesamt: 4", log)

    def test_leere_liste_zaehlt_als_nicht_geliefert(self):
        hs, _, fake, _ = self.hyp([[], K05_TREFFER])
        self.assertFalse(hs.errored)
        self.assertEqual(len(fake.state["queries"]), 2)

    def test_ausnahme_im_ersten_treffer_im_zweiten(self):
        hs, _, fake, _ = self.hyp([RuntimeError("HTTP 500 yahoo"), K05_TREFFER])
        self.assertFalse(hs.errored)
        self.assertEqual(len(fake.state["queries"]), 2)

    def test_alle_vier_leer_ist_errored(self):
        hs, url, fake, log = self.hyp([NO_RESULTS])
        self.assertIsNone(url)
        self.assertTrue(hs.errored)
        self.assertEqual(len(fake.state["queries"]), su.WEB_SEARCH_TRIES)
        self.assertEqual(su.WEB_SEARCH_TRIES, 4)
        self.assertEqual(fake.state["instances"], 4)
        # Die bisherige Schlusszeile bleibt lesbar.
        self.assertIn("DDG Fehler: No results found.", log)

    def test_pause_vor_jedem_versuch_unveraendert(self):
        self.hyp([NO_RESULTS])
        pausen = [c.args[0] for c in self.sleep.call_args_list]
        self.assertEqual(len(pausen), 4)
        for p in pausen:
            self.assertGreaterEqual(p, 1.0)
            self.assertLessEqual(p, 2.0)

    def test_nur_lexikon_treffer_zaehlen_nicht(self):
        hs, _, fake, _ = self.hyp([WIKI, GROK, WIKI + GROK, WIKI])
        self.assertTrue(hs.errored)
        self.assertEqual(len(fake.state["queries"]), 4)

    def test_lexikon_dann_web_treffer(self):
        hs, _, fake, _ = self.hyp([WIKI, K05_TREFFER])
        self.assertFalse(hs.errored)
        self.assertEqual(len(fake.state["queries"]), 2)

    def test_beantwortet_ohne_gate_bleibt_vollstaendig(self):
        """Gegenprobe: liefert der erste Versuch Web-Treffer ohne Gate, ist die
        Suche beantwortet: kein zweiter Versuch, nicht errored."""
        fetched = []
        hs, url, fake, _ = self.hyp([[{"href": "https://www.beatport.com/x/1"}]], fetched)
        self.assertIsNone(url)
        self.assertFalse(hs.errored)
        self.assertEqual(len(fake.state["queries"]), 1)
        self.assertEqual(fetched, [])

    def test_gefaltete_anfrage_hat_eigene_versuche(self):
        """Die ASCII-gefaltete zweite Anfrage bleibt; jede fuer sich mit ihren
        Versuchen (Trypdo - The Cult)."""
        fake = _ddgs([NO_RESULTS, [{"href": "https://hypeddit.com/trypd/thecult"}]])
        hs = HypedditSearch()
        with mock.patch.object(hyp_mod, "DDGS", fake):
            urls = hs._ddg_search("Trypdø The Cult")
        self.assertEqual(fake.state["queries"], ["Trypdø The Cult hypeddit.com"] * 2
                         + ["Trypdo The Cult hypeddit.com"])
        self.assertEqual(urls, ["https://hypeddit.com/trypd/thecult"])
        self.assertFalse(hs.errored)

    def test_abbruch_beendet_die_versuche(self):
        """Stop des Laufs (cancel_pending_waits setzt _STOP_WAITING): keine
        weiteren Versuche, die Suche bleibt unvollstaendig."""
        def fail_and_stop():
            self.stop.set()
            return NO_RESULTS
        hs, _, fake, _ = self.hyp([fail_and_stop])
        self.assertEqual(len(fake.state["queries"]), 1)
        self.assertTrue(hs.errored)
        # Ein Abbruch ist keine ausgeschoepfte Suche: er zaehlt nicht zur Ruhe.
        self.assertEqual(su._web_search_misses, 0)


class TestVersucheBandcamp(_Case):
    LABEL = "https://amazingblaze.bandcamp.com/track/kick-back"

    def test_ausnahme_im_ersten_treffer_im_zweiten(self):
        pages = {SITE + "/music": {"status": 404}}
        ok = [{"href": SITE + "/", "title": "Amazingblaze"}]
        bc, _, fake, _ = self.bc([NO_RESULTS, ok], pages)
        self.assertFalse(bc.errored)
        self.assertEqual(fake.state["queries"], ["Amazingblaze kick back bandcamp"] * 2)

    def test_alle_vier_leer_ist_errored(self):
        bc, _, fake, log = self.bc([NO_RESULTS])
        self.assertTrue(bc.errored)
        self.assertEqual(len(fake.state["queries"]), 4)
        self.assertIn("DDG Fehler: No results found.", log)

    def test_nur_lexikon_treffer_ist_unvollstaendig(self):
        """Bandcamp kannte die Lexikon-Regel nicht: nur Wikipedia/Grokipedia
        galt als beantwortete Suche und der Track kam in die Skip-Liste."""
        bc, links, fake, _ = self.bc([WIKI])
        self.assertTrue(bc.errored)
        self.assertEqual(len(fake.state["queries"]), 4)


class TestRuhe(_Case):
    def test_drei_ausgeschoepfte_dann_ruhe(self):
        self.erschoepfe(3)
        hs, _, fake, log = self.hyp([K05_TREFFER])
        self.assertEqual(fake.state["queries"], [])          # keine Anfrage
        self.assertTrue(hs.errored)
        self.assertTrue(any("300" in line for line in log), log)  # Restzeit
        self.sleep.reset_mock()
        # Auch Bandcamp ruht (dieselbe Websuche).
        bc, _, bfake, _ = self.bc([[{"href": SITE + "/"}]])
        self.assertEqual(bfake.state["queries"], [])
        self.assertTrue(bc.errored)
        self.sleep.assert_not_called()

    def test_ruhe_beginnt_mit_einer_zeile(self):
        log = []
        for _ in range(3):
            fake = _ddgs([NO_RESULTS])
            hs = HypedditSearch(log=log.append)
            with mock.patch.object(hyp_mod, "DDGS", fake):
                hs._ddg_search("YellowHeads Take Me Deeper")
        start = [line for line in log if "ruht" in line]
        self.assertEqual(len(start), 1, log)

    def test_nach_ruhe_ein_versuch_der_liefert(self):
        self.erschoepfe(3)
        self.uhr.now += su.WEB_SEARCH_REST_S + 1
        hs, _, fake, log = self.hyp([NO_RESULTS, K05_TREFFER])
        self.assertEqual(len(fake.state["queries"]), 1)       # genau EIN Versuch
        self.assertTrue(hs.errored)
        # liefert nicht -> ruht erneut
        hs, _, fake, _ = self.hyp([K05_TREFFER])
        self.assertEqual(fake.state["queries"], [])
        self.uhr.now += su.WEB_SEARCH_REST_S + 1
        hs, _, fake, log = self.hyp([K05_TREFFER])
        self.assertEqual(len(fake.state["queries"]), 1)
        self.assertFalse(hs.errored)
        self.assertTrue(any("wieder" in line for line in log), log)  # Ende der Ruhe
        # danach wieder die volle Zahl
        hs, _, fake, _ = self.hyp([NO_RESULTS])
        self.assertEqual(len(fake.state["queries"]), 4)

    def test_gute_suche_setzt_zaehler_zurueck(self):
        self.erschoepfe(2)
        hs, _, fake, _ = self.hyp([K05_TREFFER])
        self.assertFalse(hs.errored)
        self.erschoepfe(2)
        hs, _, fake, _ = self.hyp([NO_RESULTS])
        self.assertEqual(len(fake.state["queries"]), 4)      # keine Ruhe

    def test_bandcamp_und_hypeddit_zaehlen_gemeinsam(self):
        self.erschoepfe(2)
        self.bc([NO_RESULTS])
        hs, _, fake, _ = self.hyp([K05_TREFFER])
        self.assertEqual(fake.state["queries"], [])

    def test_y_zustand_hinterlassen(self):
        """Hinterlaesst eine ruhende Websuche fuer den naechsten Test."""
        self.erschoepfe(3)
        self.assertGreaterEqual(su._web_search_misses, 3)

    def test_z_zustand_ist_frisch(self):
        """conftest setzt den Zustand vor jedem Test zurueck (der Test davor
        hinterliess eine Ruhe)."""
        self.assertEqual(su._web_search_misses, 0)
        hs, _, fake, _ = self.hyp([NO_RESULTS])
        self.assertEqual(len(fake.state["queries"]), 4)


class TestThreads(_Case):
    def test_gleichzeitig_ausgeschoepft(self):
        """Acht gleichzeitige ausgeschoepfte Suchen: alle unvollstaendig, die
        Ruhe beginnt mit genau einer Zeile, danach fragt niemand mehr an. Wer
        nach Beginn der Ruhe noch Versuche offen hatte, hoert auf und zaehlt
        nicht als ausgeschoepft."""
        log = []
        lock = threading.Lock()
        barrier = threading.Barrier(8)
        fake = _ddgs([NO_RESULTS])
        errored = []

        def run():
            barrier.wait()
            hs = HypedditSearch(log=lambda s: (lock.acquire(), log.append(s), lock.release()))
            hs._ddg_search("A B")
            with lock:
                errored.append(hs.errored)

        with mock.patch.object(hyp_mod, "DDGS", fake):
            threads = [threading.Thread(target=run) for _ in range(8)]
            for th in threads:
                th.start()
            for th in threads:
                th.join(10)
        self.assertEqual(errored, [True] * 8)
        misses = su._web_search_misses
        self.assertGreaterEqual(misses, su.WEB_SEARCH_REST_AFTER)
        self.assertLessEqual(misses, 8)
        self.assertLessEqual(len(fake.state["queries"]), 8 * 4)
        self.assertGreaterEqual(len(fake.state["queries"]), misses * 4)
        starts = [s for s in log if "Suchen in Folge" in s]
        self.assertEqual(len(starts), 1, log)
        n = len(fake.state["queries"])
        with mock.patch.object(hyp_mod, "DDGS", fake):
            hs = HypedditSearch()
            hs._ddg_search("A B")
        self.assertEqual(len(fake.state["queries"]), n)
        self.assertTrue(hs.errored)

    def test_zwei_schoepfen_gleichzeitig_aus_eine_ruhe(self):
        """Nachtrag WS-01: der Test oben erzwingt keinen
        gleichzeitigen letzten Versuch und liess eine doppelte Ruhe durch.
        Anlass: zwei Suchen schoepfen im selben Augenblick ihren 4. Versuch aus,
        nachdem schon zwei Fehlsuchen gezaehlt sind. Ursache einer doppelten
        Ruhe waere, dass die zweite Suche den schon begonnenen Ruhezustand
        nicht beachtet. Absicht: genau EINE Zeile "... Suchen in Folge ...",
        beide Suchen unvollstaendig, je vier Anfragen."""
        self.erschoepfe(2)
        self.assertEqual(su._web_search_misses, 2)
        barrier = threading.Barrier(2)
        local = threading.local()
        lock = threading.Lock()
        queries = []

        class FakeDDGS:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def text(self, query, max_results=30):
                local.n = getattr(local, "n", 0) + 1
                with lock:
                    queries.append(query)
                if local.n == su.WEB_SEARCH_TRIES:
                    barrier.wait(10)        # beide im letzten Versuch
                raise NO_RESULTS

        log, errored = [], []

        def run():
            hs = HypedditSearch(log=lambda s: (lock.acquire(), log.append(s), lock.release()))
            hs._ddg_search("A B")
            with lock:
                errored.append(hs.errored)

        with mock.patch.object(hyp_mod, "DDGS", FakeDDGS):
            threads = [threading.Thread(target=run) for _ in range(2)]
            for th in threads:
                th.start()
            for th in threads:
                th.join(10)
        self.assertEqual(errored, [True, True])
        self.assertEqual(len(queries), 2 * su.WEB_SEARCH_TRIES)
        self.assertEqual(su._web_search_misses, 4)
        starts = [s for s in log if "Suchen in Folge" in s]
        self.assertEqual(len(starts), 1, log)

    def test_laufende_suche_hoert_bei_ruhe_auf(self):
        """Nachtrag WS-01: niemand hielt fest, dass eine
        laufende Suche nach Beginn einer Ruhe keinen weiteren Versuch macht.
        Anlass: Suche A (K05 ueber find_track_url) scheitert im 1. Versuch;
        waehrenddessen schoepfen drei andere Suchen aus und die Ruhe beginnt.
        Absicht: A fragt danach nicht mehr an, ist errored, nennt die Ruhe im
        Log und zaehlt NICHT als ausgeschoepfte Suche (Zaehler bleibt 3)."""
        inside, release = threading.Event(), threading.Event()

        def warten():
            inside.set()
            release.wait(10)
            return NO_RESULTS

        result = {}

        def a():
            result["hs"], _, result["fake"], result["log"] = self.hyp([warten, K05_TREFFER])

        th = threading.Thread(target=a)
        th.start()
        self.assertTrue(inside.wait(10))
        andere = []
        for _ in range(3):
            fake = _ddgs([NO_RESULTS])
            with self.assertRaises(su.WebSearchUnanswered):
                su.web_search("C D hypeddit.com", fake, log=andere.append, sleep=self.sleep)
        self.assertEqual(len([s for s in andere if "Suchen in Folge" in s]), 1, andere)
        release.set()
        th.join(10)
        self.assertFalse(th.is_alive())
        self.assertEqual(result["fake"].state["queries"], [K05_QUERY])   # kein 2. Versuch
        self.assertTrue(result["hs"].errored)
        self.assertTrue(any("ruht noch" in s for s in result["log"]), result["log"])
        self.assertEqual(su._web_search_misses, 3)

    def test_nach_ruhe_prueft_nur_eine_suche(self):
        """Nach der Ruhe gleichzeitig fuenf Suchen: genau eine fragt an (der
        Pruefversuch), die uebrigen enden sofort unvollstaendig."""
        self.erschoepfe(3)
        self.uhr.now += su.WEB_SEARCH_REST_S + 1
        inside, release = threading.Event(), threading.Event()

        def langsam():
            inside.set()
            release.wait(10)
            return K05_TREFFER

        fake = _ddgs([langsam])
        result = {}

        def probe():
            hs = HypedditSearch()
            result["urls"] = hs._ddg_search("A B")
            result["errored"] = hs.errored

        with mock.patch.object(hyp_mod, "DDGS", fake):
            th = threading.Thread(target=probe)
            th.start()
            self.assertTrue(inside.wait(10))
            others = []
            for _ in range(4):
                hs = HypedditSearch()
                hs._ddg_search("C D")
                others.append(hs.errored)
            release.set()
            th.join(10)
        self.assertEqual(others, [True] * 4)
        self.assertEqual(len(fake.state["queries"]), 1)
        self.assertFalse(result["errored"])
        self.assertEqual(su._web_search_misses, 0)


class TestHilfsfunktion(_Case):
    def test_lexikon_regel(self):
        self.assertTrue(su._is_lexikon_url("https://de.wikipedia.org/wiki/X"))
        self.assertTrue(su._is_lexikon_url("https://grokipedia.com/page/X"))
        self.assertFalse(su._is_lexikon_url("https://notwikipedia.org/x"))
        self.assertFalse(su._is_lexikon_url("https://hypeddit.com/zy7btk"))

    def test_nicht_beantwortet_ist_ausnahme(self):
        fake = _ddgs([NO_RESULTS])
        with self.assertRaises(su.WebSearchUnanswered) as cm:
            su.web_search("q", fake, sleep=self.sleep)
        self.assertIn("No results found.", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
