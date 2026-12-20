"""SoundCloud: ein Firefox je Kandidat statt zwei.

Audit 30.11.2026, soundcloud.py:171: je Kandidat starteten zwei
Firefox-Instanzen — eine fuer die Trackseite (_parse_page: Titel/Artist),
eine zweite fuer die Download-Pruefung (_check_download: Hydration-Daten,
Free-DL-Knopf). Das kostete nur Laufzeit, keinen Fehltreffer. Jetzt reicht
_parse_page seinen Treiber an den ersten Versuch von _check_download weiter
(der laedt die Trackseite darin neu und liest sie wie bisher); nur der
Wiederholungsversuch startet einen eigenen Firefox.

Die Ergebnisse (URL, errored, gate_url) und die Logzeilen der Szenarien
stammen aus dem Stand vor der Aenderung (Arbeitsstand nach13, 01.12.2026) —
sie muessen gleich bleiben. Selenium ist durch eine Attrappe ersetzt, die
Treiber-Starts und -Beendigungen zaehlt; gewartet wird nicht.
"""

import json
import unittest
from unittest import mock

from selenium.common.exceptions import NoSuchElementException, WebDriverException

from musicautomate.shops import soundcloud as sc_mod
from musicautomate.shops import utils

URL_A = "https://soundcloud.com/benefice/halloween"
URL_B = "https://soundcloud.com/benefice/halloween-1"
URL_X = "https://soundcloud.com/benefice/something-else"
NAV = ["https://soundcloud.com/discover", "https://soundcloud.com/feed"]


def _hydration(**sound):
    data = [{"hydratable": "user", "data": {}}, {"hydratable": "sound", "data": sound}]
    return "<html><script>window.__sc_hydration = " + json.dumps(data) + ";</script></html>"


DL = _hydration(downloadable=True, has_downloads_left=True, title="Halloween", duration=300_000)
NO_DL = _hydration(downloadable=False, has_downloads_left=False, title="Halloween")
GATE = _hydration(downloadable=False, purchase_title="Free Download",
                  purchase_url="https://hypeddit.com/benefice/halloween", title="Halloween")
SHORT = _hydration(downloadable=True, has_downloads_left=True, title="Halloween", duration=60_000)


class _El:
    def __init__(self, href=None, text=""):
        self._href = href
        self.text = text

    def get_attribute(self, name):
        return self._href if name == "href" else None


class _Browser:
    """Seiten je URL und Zaehler ueber alle Attrappen-Treiber.

    page = dict(h1, artist, source, buttons, fail_reads): fail_reads = so
    viele Lesezugriffe auf page_source dieser Seite werfen (Treiber-Crash),
    die folgenden liefern die Seite."""

    def __init__(self, pages, search_hrefs=(), stop_on_h1=False):
        self.pages = pages
        self.search_hrefs = list(search_hrefs)
        self.stop_on_h1 = stop_on_h1
        self.drivers = []
        self.quits = []
        self.max_open = 0

    def make(self, *a, **k):
        d = _Driver(self)
        self.drivers.append(d)
        self.max_open = max(self.max_open, self.open())
        return d

    def quit(self, d):
        if d is not None:
            self.quits.append(d)

    def open(self):
        return len(self.drivers) - len(self.quits)


class _Driver:
    def __init__(self, browser):
        self._b = browser
        self.url = None
        self.gets = []

    def set_page_load_timeout(self, _s):
        pass

    def get(self, url):
        self.url = url
        self.gets.append(url)

    def _page(self):
        return self._b.pages.get(self.url, {})

    @property
    def page_source(self):
        page = self._page()
        if page.get("fail_reads", 0) > 0:
            page["fail_reads"] -= 1
            raise WebDriverException("Browsing context has been discarded")
        return page.get("source", "<html></html>")

    def find_elements(self, by, value):
        if value == "a":
            if "/search/" in (self.url or ""):
                return [_El(h) for h in NAV + self._b.search_hrefs]
            return []
        return [_El(text=t) for t in self._page().get("buttons", ())]

    def find_element(self, by, value):
        page = self._page()
        if value == "h1" and page.get("h1"):
            if self._b.stop_on_h1:
                utils._STOP_WAITING.set()
            return _El(text=page["h1"])
        if value.startswith("//h1/following::a") and page.get("artist"):
            return _El(text=page["artist"])
        raise NoSuchElementException(value)


def run(mod, pages, candidates=None, search_hrefs=(), stop_on_h1=False, patch=None,
        artist="Benefice", title="Halloween", spotify_len=None):
    """Ein find_download-Lauf gegen das Modul `mod` (soundcloud.py).

    candidates=None: echte Suchseite (search_hrefs), sonst _search ersetzt.
    Ergebnis: dict(result, errored, gate_url, logs) und der _Browser."""
    browser = _Browser(pages, search_hrefs, stop_on_h1)
    logs = []
    sc = mod.SoundCloudSearch(log=logs.append, spotify_len=spotify_len)
    patches = [mock.patch.object(mod, "make_firefox_driver", side_effect=browser.make),
               mock.patch.object(mod, "safe_quit_driver", side_effect=browser.quit),
               mock.patch.object(mod.time, "sleep", lambda s: None)]
    if candidates is not None:
        patches.append(mock.patch.object(sc, "_search", return_value=list(candidates)))
    if patch:
        patches.append(mock.patch.object(sc, patch[0], side_effect=patch[1]))
    utils._STOP_WAITING.clear()
    for p in patches:
        p.start()
    try:
        try:
            result = sc.find_download(artist, title, all_artists=[artist])
        except Exception as e:
            result = f"raise {type(e).__name__}: {e}"
    finally:
        for p in reversed(patches):
            p.stop()
        utils._STOP_WAITING.clear()
    return dict(result=result, errored=sc.errored, gate_url=sc.gate_url, logs=logs), browser


def _page(source=DL, h1="Benefice - Halloween", artist="Benefice", **kw):
    return dict(h1=h1, artist=artist, source=source, **kw)


def _boom(*a, **k):
    raise ValueError("kaputter Filter")


# name -> (Lauf-Argumente, erwartete Treiber-Starts heute)
SZENARIEN = {
    "suche_und_direkter_download": (lambda: dict(pages={URL_A: _page()}, search_hrefs=[URL_A]), 2),
    "direkter_download": (lambda: dict(pages={URL_A: _page()}, candidates=[URL_A]), 1),
    "titel_passt_nicht_dann_fund": (lambda: dict(
        pages={URL_X: _page(h1="Benefice - Something Else"), URL_A: _page()},
        candidates=[URL_X, URL_A]), 2),
    "kein_download_dann_fund": (lambda: dict(
        pages={URL_B: _page(NO_DL), URL_A: _page()}, candidates=[URL_B, URL_A]), 2),
    "gate": (lambda: dict(pages={URL_A: _page(GATE)}, candidates=[URL_A]), 1),
    "kuerzer_als_spotify": (lambda: dict(pages={URL_A: _page(SHORT)}, candidates=[URL_A],
                                         spotify_len=300), 1),
    "hydration_kaputt_mit_knopf": (lambda: dict(
        pages={URL_A: _page("<script>window.__sc_hydration = [{</script>", buttons=["Free Download"])},
        candidates=[URL_A]), 1),
    "hydration_kaputt_ohne_knopf": (lambda: dict(
        pages={URL_A: _page("<script>window.__sc_hydration = [{</script>")}, candidates=[URL_A]), 2),
    "ohne_hydration": (lambda: dict(pages={URL_A: _page("<html>Just a moment...</html>")},
                                    candidates=[URL_A]), 2),
    "erster_versuch_crasht": (lambda: dict(pages={URL_A: _page(fail_reads=1)}, candidates=[URL_A]), 2),
    "beide_versuche_crashen": (lambda: dict(pages={URL_A: _page(fail_reads=2)}, candidates=[URL_A]), 2),
    "trackseite_ohne_h1_dann_fund": (lambda: dict(
        pages={URL_X: _page(h1=None), URL_A: _page()}, candidates=[URL_X, URL_A]), 2),
    "stop_auf_der_trackseite": (lambda: dict(pages={URL_A: _page()}, candidates=[URL_A],
                                             stop_on_h1=True), 1),
    "fehler_im_filter": (lambda: dict(pages={URL_A: _page()}, candidates=[URL_A],
                                      patch=("_strip_artist_from_title", _boom)), 1),
}

# Aus dem Stand vor der Aenderung (nach13) aufgezeichnet.
ERWARTET = {'suche_und_direkter_download': {'result': 'https://soundcloud.com/benefice/halloween',
                                 'errored': False,
                                 'gate_url': None,
                                 'logs': ['SOUNDCLOUD SEARCH: '
                                          'https://soundcloud.com/search/sounds?q=Benefice%20halloween',
                                          'SOUNDCLOUD FOUND:',
                                          '  https://soundcloud.com/benefice/halloween',
                                          'SC Title: Benefice - Halloween',
                                          'SC Artist: Benefice',
                                          'SC title stripped: Halloween',
                                          'SC Title score: 100.0',
                                          'FILTERS PASSED',
                                          'SC CHECK DOWNLOAD: '
                                          'https://soundcloud.com/benefice/halloween',
                                          'SC: downloadable=True, has_downloads_left=True, '
                                          "purchase_title=''",
                                          'SoundCloud: direkter Free Download bestaetigt',
                                          'SoundCloud Download: '
                                          'https://soundcloud.com/benefice/halloween']},
 'direkter_download': {'result': 'https://soundcloud.com/benefice/halloween',
                       'errored': False,
                       'gate_url': None,
                       'logs': ['SC Title: Benefice - Halloween',
                                'SC Artist: Benefice',
                                'SC title stripped: Halloween',
                                'SC Title score: 100.0',
                                'FILTERS PASSED',
                                'SC CHECK DOWNLOAD: https://soundcloud.com/benefice/halloween',
                                "SC: downloadable=True, has_downloads_left=True, purchase_title=''",
                                'SoundCloud: direkter Free Download bestaetigt',
                                'SoundCloud Download: https://soundcloud.com/benefice/halloween']},
 'titel_passt_nicht_dann_fund': {'result': 'https://soundcloud.com/benefice/halloween',
                                 'errored': False,
                                 'gate_url': None,
                                 'logs': ['SC Title: Benefice - Something Else',
                                          'SC Artist: Benefice',
                                          'SC title stripped: Something Else',
                                          'SC Title score: 0.0',
                                          'SoundCloud: Titel passt nicht',
                                          'SC Title: Benefice - Halloween',
                                          'SC Artist: Benefice',
                                          'SC title stripped: Halloween',
                                          'SC Title score: 100.0',
                                          'FILTERS PASSED',
                                          'SC CHECK DOWNLOAD: '
                                          'https://soundcloud.com/benefice/halloween',
                                          'SC: downloadable=True, has_downloads_left=True, '
                                          "purchase_title=''",
                                          'SoundCloud: direkter Free Download bestaetigt',
                                          'SoundCloud Download: '
                                          'https://soundcloud.com/benefice/halloween']},
 'kein_download_dann_fund': {'result': 'https://soundcloud.com/benefice/halloween',
                             'errored': False,
                             'gate_url': None,
                             'logs': ['SC Title: Benefice - Halloween',
                                      'SC Artist: Benefice',
                                      'SC title stripped: Halloween',
                                      'SC Title score: 100.0',
                                      'FILTERS PASSED',
                                      'SC CHECK DOWNLOAD: '
                                      'https://soundcloud.com/benefice/halloween-1',
                                      'SC: downloadable=False, has_downloads_left=False, '
                                      "purchase_title=''",
                                      'SoundCloud: kein Free Download in hydration',
                                      'SoundCloud: kein Download',
                                      'SC Title: Benefice - Halloween',
                                      'SC Artist: Benefice',
                                      'SC title stripped: Halloween',
                                      'SC Title score: 100.0',
                                      'FILTERS PASSED',
                                      'SC CHECK DOWNLOAD: '
                                      'https://soundcloud.com/benefice/halloween',
                                      'SC: downloadable=True, has_downloads_left=True, '
                                      "purchase_title=''",
                                      'SoundCloud: direkter Free Download bestaetigt',
                                      'SoundCloud Download: '
                                      'https://soundcloud.com/benefice/halloween']},
 'gate': {'result': None,
          'errored': False,
          'gate_url': 'https://hypeddit.com/benefice/halloween',
          'logs': ['SC Title: Benefice - Halloween',
                   'SC Artist: Benefice',
                   'SC title stripped: Halloween',
                   'SC Title score: 100.0',
                   'FILTERS PASSED',
                   'SC CHECK DOWNLOAD: https://soundcloud.com/benefice/halloween',
                   "SC: downloadable=False, has_downloads_left=False, purchase_title='free "
                   "download'",
                   'SoundCloud: Gate erkannt (hypeddit.com) — Gate-URL gemerkt: '
                   'https://hypeddit.com/benefice/halloween',
                   'SoundCloud: kein direkter Download — Free-Download-Gate erkannt, an Hypeddit '
                   'übergeben']},
 'kuerzer_als_spotify': {'result': None,
                         'errored': False,
                         'gate_url': None,
                         'logs': ['SC Title: Benefice - Halloween',
                                  'SC Artist: Benefice',
                                  'SC title stripped: Halloween',
                                  'SC Title score: 100.0',
                                  'FILTERS PASSED',
                                  'SC CHECK DOWNLOAD: https://soundcloud.com/benefice/halloween',
                                  'SC: downloadable=True, has_downloads_left=True, '
                                  "purchase_title=''",
                                  'SoundCloud: Upload kürzer als das Original (60s < 300s)',
                                  'SoundCloud: kein Download']},
 'hydration_kaputt_mit_knopf': {'result': 'https://soundcloud.com/benefice/halloween',
                                'errored': False,
                                'gate_url': None,
                                'logs': ['SC Title: Benefice - Halloween',
                                         'SC Artist: Benefice',
                                         'SC title stripped: Halloween',
                                         'SC Title score: 100.0',
                                         'FILTERS PASSED',
                                         'SC CHECK DOWNLOAD: '
                                         'https://soundcloud.com/benefice/halloween',
                                         'SC HYDRATION: JSON parse error: Expecting property name '
                                         'enclosed in double quotes: line 1 column 35 (char 34)',
                                         'SoundCloud: hydration nicht parsebar, prüfe Buttons',
                                         'FOUND FREE DOWNLOAD BUTTON (FALLBACK)',
                                         'SoundCloud Download: '
                                         'https://soundcloud.com/benefice/halloween']},
 'hydration_kaputt_ohne_knopf': {'result': None,
                                 'errored': True,
                                 'gate_url': None,
                                 'logs': ['SC Title: Benefice - Halloween',
                                          'SC Artist: Benefice',
                                          'SC title stripped: Halloween',
                                          'SC Title score: 100.0',
                                          'FILTERS PASSED',
                                          'SC CHECK DOWNLOAD: '
                                          'https://soundcloud.com/benefice/halloween',
                                          'SC HYDRATION: JSON parse error: Expecting property name '
                                          'enclosed in double quotes: line 1 column 35 (char 34)',
                                          'SoundCloud: hydration nicht parsebar, prüfe Buttons',
                                          'SC ERROR attempt 1: SoundCloud-Trackseite: '
                                          'Hydration-Daten nicht lesbar (JSON parse error: '
                                          'Expecting property name enclosed in double quotes: line '
                                          '1 column 35 (char 34))',
                                          'SC HYDRATION: JSON parse error: Expecting property name '
                                          'enclosed in double quotes: line 1 column 35 (char 34)',
                                          'SoundCloud: hydration nicht parsebar, prüfe Buttons',
                                          'SC ERROR attempt 2: SoundCloud-Trackseite: '
                                          'Hydration-Daten nicht lesbar (JSON parse error: '
                                          'Expecting property name enclosed in double quotes: line '
                                          '1 column 35 (char 34))',
                                          'SoundCloud: kein Download']},
 'ohne_hydration': {'result': None,
                    'errored': True,
                    'gate_url': None,
                    'logs': ['SC Title: Benefice - Halloween',
                             'SC Artist: Benefice',
                             'SC title stripped: Halloween',
                             'SC Title score: 100.0',
                             'FILTERS PASSED',
                             'SC CHECK DOWNLOAD: https://soundcloud.com/benefice/halloween',
                             'SC HYDRATION: window.__sc_hydration nicht gefunden',
                             'SoundCloud: hydration nicht parsebar, prüfe Buttons',
                             'SC ERROR attempt 1: SoundCloud-Trackseite ohne Hydration-Daten '
                             '(nicht geladen oder gesperrt)',
                             'SC HYDRATION: window.__sc_hydration nicht gefunden',
                             'SoundCloud: hydration nicht parsebar, prüfe Buttons',
                             'SC ERROR attempt 2: SoundCloud-Trackseite ohne Hydration-Daten '
                             '(nicht geladen oder gesperrt)',
                             'SoundCloud: kein Download']},
 'erster_versuch_crasht': {'result': 'https://soundcloud.com/benefice/halloween',
                           'errored': False,
                           'gate_url': None,
                           'logs': ['SC Title: Benefice - Halloween',
                                    'SC Artist: Benefice',
                                    'SC title stripped: Halloween',
                                    'SC Title score: 100.0',
                                    'FILTERS PASSED',
                                    'SC CHECK DOWNLOAD: https://soundcloud.com/benefice/halloween',
                                    'SC ERROR attempt 1: Message: Browsing context has been '
                                    'discarded\n',
                                    'SC: downloadable=True, has_downloads_left=True, '
                                    "purchase_title=''",
                                    'SoundCloud: direkter Free Download bestaetigt',
                                    'SoundCloud Download: '
                                    'https://soundcloud.com/benefice/halloween']},
 'beide_versuche_crashen': {'result': None,
                            'errored': True,
                            'gate_url': None,
                            'logs': ['SC Title: Benefice - Halloween',
                                     'SC Artist: Benefice',
                                     'SC title stripped: Halloween',
                                     'SC Title score: 100.0',
                                     'FILTERS PASSED',
                                     'SC CHECK DOWNLOAD: https://soundcloud.com/benefice/halloween',
                                     'SC ERROR attempt 1: Message: Browsing context has been '
                                     'discarded\n',
                                     'SC ERROR attempt 2: Message: Browsing context has been '
                                     'discarded\n',
                                     'SoundCloud: kein Download']},
 'trackseite_ohne_h1_dann_fund': {'result': 'https://soundcloud.com/benefice/halloween',
                                  'errored': True,
                                  'gate_url': None,
                                  'logs': ['SoundCloud Parse-Fehler '
                                           '(https://soundcloud.com/benefice/something-else): '
                                           'SoundCloud-Trackseite ohne Titel (h1) — nicht '
                                           'gerendert oder gesperrt',
                                           'SC Title: Benefice - Halloween',
                                           'SC Artist: Benefice',
                                           'SC title stripped: Halloween',
                                           'SC Title score: 100.0',
                                           'FILTERS PASSED',
                                           'SC CHECK DOWNLOAD: '
                                           'https://soundcloud.com/benefice/halloween',
                                           'SC: downloadable=True, has_downloads_left=True, '
                                           "purchase_title=''",
                                           'SoundCloud: direkter Free Download bestaetigt',
                                           'SoundCloud Download: '
                                           'https://soundcloud.com/benefice/halloween']},
 'stop_auf_der_trackseite': {'result': None,
                             'errored': True,
                             'gate_url': None,
                             'logs': ['SC Title: Benefice - Halloween',
                                      'SC Artist: Benefice',
                                      'SC title stripped: Halloween',
                                      'SC Title score: 100.0',
                                      'FILTERS PASSED',
                                      'SoundCloud: abgebrochen (Stop)']},
 'fehler_im_filter': {'result': 'raise ValueError: kaputter Filter',
                      'errored': False,
                      'gate_url': None,
                      'logs': ['SC Title: Benefice - Halloween', 'SC Artist: Benefice']}}


class TestEinFirefoxJeKandidat(unittest.TestCase):
    """Audit 30.11.2026, soundcloud.py:171: zwei Firefox-Starts je
    Kandidat (Trackseite + Download-Pruefung) — jetzt einer, ausser im
    Wiederholungsversuch der Download-Pruefung."""

    def test_treiber_starts_je_szenario(self):
        for name, (args, starts) in SZENARIEN.items():
            with self.subTest(name):
                _, browser = run(sc_mod, **args())
                self.assertEqual(len(browser.drivers), starts)

    def test_kein_treiber_bleibt_offen_und_nie_zwei_gleichzeitig(self):
        for name, (args, _) in SZENARIEN.items():
            with self.subTest(name):
                _, browser = run(sc_mod, **args())
                self.assertEqual(sorted(map(id, browser.quits)), sorted(map(id, browser.drivers)))
                self.assertLessEqual(browser.max_open, 1)

    def test_download_pruefung_laedt_die_trackseite_neu(self):
        """Derselbe Ablauf wie mit eigenem Treiber: get(Trackseite), 3 s, lesen."""
        _, browser = run(sc_mod, pages={URL_A: _page()}, candidates=[URL_A])
        self.assertEqual(browser.drivers[0].gets, [URL_A, URL_A])

    def test_check_download_allein_startet_wie_bisher_eigenen_treiber(self):
        browser = _Browser({URL_A: _page()})
        with mock.patch.object(sc_mod, "make_firefox_driver", side_effect=browser.make), \
             mock.patch.object(sc_mod, "safe_quit_driver", side_effect=browser.quit), \
             mock.patch.object(sc_mod.time, "sleep", lambda s: None):
            sc = sc_mod.SoundCloudSearch()
            self.assertEqual(sc._parse_page(URL_A), ("Benefice - Halloween", "Benefice"))
            self.assertEqual(sc._check_download(URL_A), URL_A)
        self.assertEqual(len(browser.drivers), 2)
        self.assertEqual(len(browser.quits), 2)


class TestErgebnisseWieVorher(unittest.TestCase):
    """Gleiche Entscheidungen, Logzeilen, errored- und Gate-Pfade wie im Stand
    vor der Aenderung (nach13)."""

    def test_szenarien(self):
        self.assertEqual(set(ERWARTET), set(SZENARIEN))
        for name, (args, _) in SZENARIEN.items():
            with self.subTest(name):
                out, _ = run(sc_mod, **args())
                self.assertEqual(out, ERWARTET[name])


if __name__ == "__main__":
    unittest.main()
