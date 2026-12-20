"""SoundCloud: Laenge des Uploads, Stop, gesperrte/leere Seiten, Such-URL und
Profil-Reiter.

Audit 30.11.2026, Bereich soundcloud (mit Nachtraegen).
Selenium ist durch eine Driver-Attrappe ersetzt, gewartet wird nicht.
"""

import json
import unittest
from unittest import mock
from urllib.parse import urlparse, parse_qs

from selenium.common.exceptions import NoSuchElementException

from musicautomate.shops import soundcloud as sc_mod
from musicautomate.shops import utils
from musicautomate.shops.soundcloud import SoundCloudSearch

URL = "https://soundcloud.com/benefice/halloween"


class _El:
    def __init__(self, href=None, text=""):
        self._href = href
        self.text = text

    def get_attribute(self, name):
        return self._href if name == "href" else None


class _Driver:
    """Driver-Attrappe: hrefs_per_poll = Liste von href-Listen, je Abfrage von
    find_elements(TAG_NAME 'a') die naechste (die letzte bleibt stehen)."""

    def __init__(self, hrefs_per_poll=(), h1=None, page_source="", buttons=(), empty_marker=False):
        self._polls = [list(p) for p in hrefs_per_poll] or [[]]
        self._h1 = h1
        self.page_source = page_source
        self._buttons = list(buttons)
        self._empty_marker = empty_marker
        self.gets = []

    def set_page_load_timeout(self, _s):
        pass

    def get(self, url):
        self.gets.append(url)

    def find_elements(self, by, value):
        if value == getattr(sc_mod.SoundCloudSearch, "_EMPTY_SEARCH_CSS", None):
            return [_El()] if self._empty_marker else []
        if value == "a":
            hrefs = self._polls.pop(0) if len(self._polls) > 1 else self._polls[0]
            return [_El(h) for h in hrefs]
        return [_El(text=b) for b in self._buttons]

    def find_element(self, by, value):
        if value == "h1" and self._h1:
            return _El(text=self._h1)
        raise NoSuchElementException(value)


def _patch_driver(test, driver):
    for p in (mock.patch.object(sc_mod, "make_firefox_driver", return_value=driver),
              mock.patch.object(sc_mod, "safe_quit_driver", lambda d: None),
              mock.patch.object(sc_mod.time, "sleep", lambda s: None)):
        p.start()
        test.addCleanup(p.stop)


def _hydration(**sound):
    data = [{"hydratable": "user", "data": {}}, {"hydratable": "sound", "data": sound}]
    return "<html><script>window.__sc_hydration = " + json.dumps(data) + ";</script></html>"


NAV = ["https://soundcloud.com/discover", "https://soundcloud.com/feed",
       "https://soundcloud.com/upload", "https://soundcloud.com/search/people?q=x"]


class TestLaengeDesUploads(unittest.TestCase):
    """Audit 30.11.2026, extended_finder.py:983: die SoundCloud-Stufe
    kannte die Spotify-Laenge nicht und las die Dauer des Uploads nicht aus —
    ein kuerzerer Schnipsel/Short Edit mit Free Download galt als Fund."""

    DL = dict(downloadable=True, has_downloads_left=True, title="Halloween")

    def _check(self, spotify_len, **sound):
        _patch_driver(self, _Driver(page_source=_hydration(**dict(self.DL, **sound))))
        sc = SoundCloudSearch(spotify_len=spotify_len)
        return sc._check_download(URL), sc.errored

    def test_kuerzerer_upload_ist_kein_download(self):
        self.assertEqual(self._check(300, duration=200_000), (None, False))
        self.assertEqual(self._check(300, duration=30_000, full_duration=60_000), (None, False))

    def test_gleich_lang_und_laenger_bleiben_fund(self):
        self.assertEqual(self._check(300, duration=300_000)[0], URL)
        self.assertEqual(self._check(300, duration=297_000)[0], URL)   # Toleranz 5 s
        self.assertEqual(self._check(300, duration=360_000)[0], URL)

    def test_ohne_dauerfeld_oder_ohne_spotify_laenge_wie_bisher(self):
        self.assertEqual(self._check(300)[0], URL)
        self.assertEqual(self._check(None, duration=10_000)[0], URL)

    def test_kuerzerer_upload_meldet_auch_kein_gate(self):
        url, _ = self._check(300, duration=120_000, downloadable=False,
                             purchase_url="https://hypeddit.com/benefice/halloween")
        self.assertIsNone(url)

    def test_finder_uebergibt_die_spotify_laenge(self):
        from threading import Event, Lock
        from musicautomate.core import extended_finder as ef_mod
        from musicautomate.core.extended_finder import ExtendedFinder

        finder = ExtendedFinder.__new__(ExtendedFinder)
        finder._stop_event = Event()
        finder._log = lambda *a, **k: None
        finder._notify_state = lambda *a, **k: None
        finder._library_dup_ids = {}
        finder._no_replacement_ids = set()
        finder._found_ids = set()
        finder._spotify_active = False
        finder._soundcloud_active = True
        finder._hypeddit_active = False
        finder._beatport_active = False
        finder._bandcamp_active = False
        finder._hardtunes_active = False
        finder._blackreaper_active = False
        # Kein Schreiben in die Skip-Liste (das fruehere Flag
        # _incomplete_sources gibt es seit 01.12.2026 nicht mehr).
        finder._no_replacement_lock = Lock()
        finder._save_no_match = False
        seen = {}

        class _SC:
            def __init__(self, *a, spotify_len=None, **k):
                seen["len"] = spotify_len
                self.errored = False
                self.gate_url = None

            def find_download(self, *a, **k):
                return None

        track = {"id": "tid", "name": "Halloween", "duration_ms": 181500,
                 "artists": [{"name": "Benefice"}]}
        with mock.patch.object(ef_mod, "SoundCloudSearch", _SC):
            finder._process_track(None, "pl", track, 1, 1)
        self.assertEqual(seen, {"len": 181})


class TestStopBrichtKandidatenAb(unittest.TestCase):
    """Audit 30.11.2026, soundcloud.py:174: nach Stop lief die
    Kandidatenschleife weiter — je Kandidat neue Firefox-Starts im
    Hintergrund, und ein Nachzuegler konnte noch einen Fund melden."""

    def setUp(self):
        utils._STOP_WAITING.clear()
        self.addCleanup(utils._STOP_WAITING.clear)

    def test_stop_vor_dem_naechsten_kandidaten(self):
        sc = SoundCloudSearch()
        calls = []

        def parse(url):
            calls.append(url)
            utils._STOP_WAITING.set()      # Stop waehrend des ersten Kandidaten
            raise RuntimeError("Driver gekillt")

        with mock.patch.object(sc, "_search", return_value=["https://soundcloud.com/a/1",
                                                              "https://soundcloud.com/a/2"]), \
             mock.patch.object(sc, "_parse_page", side_effect=parse), \
             mock.patch.object(sc, "_check_download", return_value=URL) as check:
            self.assertIsNone(sc.find_download("Benefice", "Halloween"))
        self.assertEqual(len(calls), 1)
        self.assertFalse(check.called)
        self.assertTrue(sc.errored)

    def test_stop_vor_der_download_pruefung(self):
        sc = SoundCloudSearch()

        def parse(url):
            utils._STOP_WAITING.set()
            return "Benefice - Halloween", "Benefice"

        with mock.patch.object(sc, "_search", return_value=[URL]), \
             mock.patch.object(sc, "_parse_page", side_effect=parse), \
             mock.patch.object(sc, "_check_download", return_value=URL) as check:
            self.assertIsNone(sc.find_download("Benefice", "Halloween"))
        self.assertFalse(check.called)
        self.assertTrue(sc.errored)


class TestGesperrteOderLeereSeiten(unittest.TestCase):
    """Audit 30.11.2026, soundcloud.py:302/303: eine nicht
    gerenderte, gesperrte (Captcha/Consent) oder leere Such- bzw. Trackseite
    zaehlte als 'kein Treffer' ohne errored — der Track kam dauerhaft in die
    Skip-Liste, obwohl gar nicht gesucht wurde."""

    def test_suchseite_ohne_jedes_markup_ist_ein_fehler(self):
        _patch_driver(self, _Driver(hrefs_per_poll=[[]]))
        sc = SoundCloudSearch()
        self.assertIsNone(sc.find_download("Benefice", "Halloween"))
        self.assertTrue(sc.errored)

    def test_gerenderte_suchseite_ohne_treffer_ist_kein_fehler(self):
        # Seit Audit 04.12.2026 nur mit SoundClouds
        # Leer-Hinweis; ohne ihn ist die Liste womoeglich nur nicht geladen.
        _patch_driver(self, _Driver(hrefs_per_poll=[NAV], empty_marker=True))
        sc = SoundCloudSearch()
        self.assertEqual(sc._fetch_search_links("https://soundcloud.com/search/sounds?q=x"), set())
        self.assertIsNone(sc.find_download("Benefice", "Halloween"))
        self.assertFalse(sc.errored)

    def test_langsam_gerenderte_treffer_werden_abgewartet(self):
        _patch_driver(self, _Driver(hrefs_per_poll=[[], NAV, NAV + [URL + "?in=x"]]))
        sc = SoundCloudSearch()
        self.assertEqual(sc._fetch_search_links("https://soundcloud.com/search/sounds?q=x"), {URL})

    def test_trackseite_ohne_h1_ist_ein_fehler(self):
        _patch_driver(self, _Driver(h1=None))
        sc = SoundCloudSearch()
        with self.assertRaises(Exception):
            sc._parse_page(URL)
        with mock.patch.object(sc, "_search", return_value=[URL]):
            self.assertIsNone(sc.find_download("Benefice", "Halloween"))
        self.assertTrue(sc.errored)

    def test_trackseite_mit_h1_wie_bisher(self):
        _patch_driver(self, _Driver(h1="Benefice - Halloween"))
        self.assertEqual(SoundCloudSearch()._parse_page(URL)[0], "Benefice - Halloween")


class TestDownloadSeiteOhneHydration(unittest.TestCase):
    """Audit 30.11.2026, Nachtrag 2 (soundcloud.py:395-398): fehlte das
    Hydration-Skript ganz (Challenge, Redesign, nicht geladen) und gab es
    keinen Button, hiess es 'kein Free Download' ohne errored."""

    def test_ohne_hydration_und_ohne_button_ist_ein_fehler(self):
        _patch_driver(self, _Driver(page_source="<html>Just a moment...</html>"))
        sc = SoundCloudSearch()
        self.assertIsNone(sc._check_download(URL))
        self.assertTrue(sc.errored)

    def test_ohne_hydration_mit_free_dl_button_wie_bisher(self):
        _patch_driver(self, _Driver(page_source="<html></html>", buttons=["Free Download"]))
        sc = SoundCloudSearch()
        self.assertEqual(sc._check_download(URL), URL)
        self.assertFalse(sc.errored)

    def test_hydration_ohne_download_ist_kein_fehler(self):
        _patch_driver(self, _Driver(page_source=_hydration(downloadable=False, title="Halloween")))
        sc = SoundCloudSearch()
        self.assertIsNone(sc._check_download(URL))
        self.assertFalse(sc.errored)


class TestKaputteHydration(unittest.TestCase):
    """Gegenpruefung 01.12.2026: stand 'window.__sc_hydration =' im
    Quelltext, war das JSON aber nicht lesbar (abgeschnitten, neues Format,
    Challenge-Rest) oder fehlte das '[', gab _get_sound_data still None
    zurueck — Ergebnis 'kein Free Download erkannt' ohne errored, der Track
    kam in die Skip-Liste (Parserfehler muss errored setzen)."""

    def test_abgeschnittenes_json_ist_ein_fehler(self):
        src = ('<script>window.__sc_hydration = [{"hydratable":"sound",'
               '"data":{"downloadable":true,</script>')
        _patch_driver(self, _Driver(page_source=src))
        sc = SoundCloudSearch()
        self.assertIsNone(sc._check_download(URL))
        self.assertTrue(sc.errored)

    def test_hydration_ohne_liste_ist_ein_fehler(self):
        _patch_driver(self, _Driver(page_source="<script>window.__sc_hydration = null;</script>"))
        sc = SoundCloudSearch()
        self.assertIsNone(sc._check_download(URL))
        self.assertTrue(sc.errored)

    def test_kaputtes_json_mit_free_dl_button_wie_bisher(self):
        _patch_driver(self, _Driver(page_source="<script>window.__sc_hydration = [{</script>",
                                    buttons=["Free Download"]))
        sc = SoundCloudSearch()
        self.assertEqual(sc._check_download(URL), URL)
        self.assertFalse(sc.errored)

    def test_lesbare_hydration_ohne_sound_item_ist_kein_fehler(self):
        src = "<script>window.__sc_hydration = " + json.dumps([{"hydratable": "user", "data": {}}]) + ";</script>"
        _patch_driver(self, _Driver(page_source=src))
        sc = SoundCloudSearch()
        self.assertIsNone(sc._check_download(URL))
        self.assertFalse(sc.errored)


class TestStopImWiederholungsversuch(unittest.TestCase):
    """Gegenpruefung 01.12.2026: kam der Stop waehrend
    _check_download bzw. der Suchseite, startete der except-Zweig trotzdem
    einen zweiten Firefox — eine downloadbare Seite lieferte danach noch einen
    Fund, der Finder entfernte den Track. Bei der Suche gab es so drei
    Firefox-Starts nach dem Stop."""

    def setUp(self):
        utils._STOP_WAITING.clear()
        self.addCleanup(utils._STOP_WAITING.clear)
        self.starts = 0
        self.driver = _Driver(hrefs_per_poll=[NAV + [URL]], h1="Benefice - Halloween",
                              page_source=_hydration(downloadable=True, has_downloads_left=True,
                                                     title="Halloween"))

        def make():
            self.starts += 1
            if self.starts == 1:
                utils._STOP_WAITING.set()      # Stop -> kill_all_active_drivers
                raise RuntimeError("driver killed by stop")
            return self.driver

        for p in (mock.patch.object(sc_mod, "make_firefox_driver", side_effect=make),
                  mock.patch.object(sc_mod, "safe_quit_driver", lambda d: None),
                  mock.patch.object(sc_mod.time, "sleep", lambda s: None)):
            p.start()
            self.addCleanup(p.stop)

    def test_stop_in_check_download(self):
        sc = SoundCloudSearch()
        with mock.patch.object(sc, "_search", return_value=[URL]), \
             mock.patch.object(sc, "_parse_page", return_value=("Benefice - Halloween", "Benefice")):
            self.assertIsNone(sc.find_download("Benefice", "Halloween"))
        self.assertTrue(sc.errored)
        self.assertEqual(self.starts, 1)

    def test_stop_in_der_suche(self):
        sc = SoundCloudSearch()
        self.assertIsNone(sc.find_download("Benefice", "Halloween"))
        self.assertTrue(sc.errored)
        self.assertEqual(self.starts, 1)

    def test_stop_waehrend_der_download_pruefung_kein_fund(self):
        sc = SoundCloudSearch()

        def check(url):
            utils._STOP_WAITING.set()
            return url

        with mock.patch.object(sc, "_search", return_value=[URL]), \
             mock.patch.object(sc, "_parse_page", return_value=("Benefice - Halloween", "Benefice")), \
             mock.patch.object(sc, "_check_download", side_effect=check):
            self.assertIsNone(sc.find_download("Benefice", "Halloween"))
        self.assertTrue(sc.errored)


class TestStopBeimWartenAufDieSeite(unittest.TestCase):
    """Gegenpruefung 01.12.2026: die Warteschleifen fuer die
    Such- und Trackseite (3 s + bis zu 7 x 1 s) achteten nicht auf den Stop —
    nach dem Stop wartete jede Seite bis zu 10 s weiter."""

    def setUp(self):
        utils._STOP_WAITING.clear()
        self.addCleanup(utils._STOP_WAITING.clear)
        self.sleeps = []

        def sleep(s):
            self.sleeps.append(s)
            utils._STOP_WAITING.set()      # Stop waehrend der ersten Wartezeit

        for p in (mock.patch.object(sc_mod, "safe_quit_driver", lambda d: None),
                  mock.patch.object(sc_mod.time, "sleep", sleep)):
            p.start()
            self.addCleanup(p.stop)

    def test_suchseite(self):
        with mock.patch.object(sc_mod, "make_firefox_driver", return_value=_Driver(hrefs_per_poll=[NAV])):
            with self.assertRaises(RuntimeError):
                SoundCloudSearch()._wait_for_search_links(_Driver(hrefs_per_poll=[NAV]))
        self.assertEqual(len(self.sleeps), 1)

    def test_trackseite(self):
        with mock.patch.object(sc_mod, "make_firefox_driver", return_value=_Driver(h1=None)):
            with self.assertRaises(RuntimeError):
                SoundCloudSearch()._parse_page(URL)
        self.assertEqual(len(self.sleeps), 1)


class TestFallbackSucheNurBeiAndererQuery(unittest.TestCase):
    """Gegenpruefung 01.12.2026: die Fallback-Suche lief fast immer,
    weil normalize_artist_name klein schreibt ('Benefice' -> 'benefice') —
    ein Track ohne Treffer wartete so zwei Suchseiten (~20 s statt ~10 s)
    fuer dieselbe Anfrage (die SoundCloud-Suche unterscheidet keine Gross-
    und Kleinschreibung)."""

    def _queries(self, artist):
        sc = SoundCloudSearch()
        with mock.patch.object(sc, "_fetch_search_links", return_value=set()) as fetch:
            sc._search(artist, "Halloween")
        return [parse_qs(urlparse(c.args[0]).query)["q"][0] for c in fetch.call_args_list]

    def test_nur_gross_klein_anders_keine_zweite_suche(self):
        for artist in ("Benefice", "KELTEK"):
            with self.subTest(artist=artist):
                self.assertEqual(len(self._queries(artist)), 1)

    def test_echte_abweichung_sucht_weiter_zweimal(self):
        for artist in ("Mr.Techno", "Gizmo & Mac", "DJ Isaac"):
            with self.subTest(artist=artist):
                self.assertEqual(len(self._queries(artist)), 2)


class TestProfilReiterSindKeineTracks(unittest.TestCase):
    """Audit 30.11.2026, soundcloud.py:468: Profil-Reiter wie
    /benefice/sets oder /benefice/likes galten als Track-Kandidaten und kosteten
    je einen Firefox-Start."""

    def test_profil_reiter(self):
        for tab in ("sets", "tracks", "likes", "reposts", "albums", "popular-tracks",
                    "followers", "following", "comments"):
            with self.subTest(tab=tab):
                self.assertFalse(SoundCloudSearch._is_valid_track_url(f"https://soundcloud.com/benefice/{tab}"))

    def test_track_bleibt_kandidat(self):
        self.assertTrue(SoundCloudSearch._is_valid_track_url(URL))


class TestSuchUrlKodiert(unittest.TestCase):
    """Audit 30.11.2026, Nachtrag 1 (soundcloud.py:262-264): ein '&' im
    Artist-Namen schnitt die Hauptsuche ab (q='Gizmo ')."""

    def test_ampersand_im_artist(self):
        sc = SoundCloudSearch()
        with mock.patch.object(sc, "_fetch_search_links", return_value=set()) as fetch:
            sc._search("Gizmo & Mac", "Recalibrate")
        first = urlparse(fetch.call_args_list[0].args[0])
        self.assertEqual(parse_qs(first.query), {"q": ["Gizmo & Mac recalibrate"]})


if __name__ == "__main__":
    unittest.main()
