"""SoundCloud, Audit 04.12.2026 (zweite Welle, Paket f2_sc): SC-02 bis SC-06
und die Leerseiten-Regel (Teil SoundCloud).

Die echten Faelle stammen aus den Echtlaeufen des Audits (04.12.2026).
Selenium ist durch
Attrappen ersetzt; die Download-Pruefung ist entweder gestubbt (nur die
Filterkette zaehlt) oder laeuft gegen eine Hydration-Attrappe.
"""

import json
import unittest
from unittest import mock

from selenium.common.exceptions import NoSuchElementException

from musicautomate.shops import soundcloud as sc_mod
from musicautomate.shops.soundcloud import SoundCloudSearch, _is_tag, _strip_tags

URL = "https://soundcloud.com/x/y"


def _scan(sc_title, sc_artist, artist, title, all_artists=None, spotify_len=None):
    """Filterkette mit einer festen Trackseite; Download-Pruefung = Fund."""
    logs = []
    sc = SoundCloudSearch(log=logs.append, spotify_len=spotify_len)
    with mock.patch.object(sc, "_search", return_value=[URL]), \
         mock.patch.object(sc, "_parse_page", return_value=(sc_title, sc_artist)), \
         mock.patch.object(sc, "_check_download", return_value=URL) as check:
        url = sc.find_download(artist, title, all_artists=all_artists or [artist])
    return url, check.called, logs


class _El:
    def __init__(self, href=None, text=""):
        self._href = href
        self.text = text

    def get_attribute(self, name):
        return self._href if name == "href" else None


class _Driver:
    def __init__(self, hrefs_per_poll=(), h1=None, page_source="", buttons=(), empty_marker=False):
        self._polls = [list(p) for p in hrefs_per_poll] or [[]]
        self._h1 = h1
        self.page_source = page_source
        self._buttons = list(buttons)
        # True: die Seite traegt SoundClouds Leer-Hinweis der Suche.
        self._empty_marker = empty_marker

    def set_page_load_timeout(self, _s):
        pass

    def get(self, url):
        pass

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


class TestTagVorDemArtist(unittest.TestCase):
    """SC-02. Anlass: E04 'FREE DOWNLOAD: Roman Gehrecke - Gefallene Engel
    [verve002]' und E01 'FREE DOWNLOAD: The Last Eon, Zardonic & Vendex -
    Methasthetamine' fielen mit Score 0.0 durch. Ursache: der Artist-Strip lief
    vor dem Tag-Strip und kennt nur ein Praefix am Titelanfang. Absicht: ein
    vollstaendig als Tag erkannter fuehrender Block faellt samt Trenner weg,
    danach laufen Artist, Titel, Fassung und Laenge unveraendert."""

    def test_roman_gehrecke_free_download_doppelpunkt(self):
        url, _, logs = _scan("FREE DOWNLOAD: Roman Gehrecke - Gefallene Engel [verve002]",
                             "Roman Gehrecke", "Roman Gehrecke", "Gefallene Engel", spotify_len=345)
        self.assertEqual(url, URL, logs)

    def test_zardonic_collab_mit_free_download_doppelpunkt(self):
        url, _, logs = _scan("FREE DOWNLOAD: The Last Eon, Zardonic & Vendex - Methasthetamine", "VENDEX",
                             "Zardonic", "Methasthetamine", ["Zardonic", "Vendex", "The Last Eon"], 284)
        self.assertEqual(url, URL, logs)

    def test_weitere_schreibweisen(self):
        for sc_title in ("[FREE DL] Roman Gehrecke - Gefallene Engel (Extended Mix)",
                         "*FREE DOWNLOAD* Roman Gehrecke - Gefallene Engel",
                         "FREE DL | Roman Gehrecke - Gefallene Engel",
                         "[HN042] Roman Gehrecke - Gefallene Engel",
                         "[FREE DL] - Roman Gehrecke - Gefallene Engel",
                         "FREE DOWNLOAD Roman Gehrecke - Gefallene Engel"):
            with self.subTest(sc_title=sc_title):
                url, _, logs = _scan(sc_title, "verve", "Roman Gehrecke", "Gefallene Engel")
                self.assertEqual(url, URL, logs)

    def test_gate_url_geht_an_hypeddit(self):
        """Ende-zu-Ende ueber die Hydration-Attrappe: die exakte Gate-URL aus
        purchase_url (Seite 13 des Audits) wird gemerkt."""
        page = _hydration(title="FREE DOWNLOAD: Roman Gehrecke - Gefallene Engel [verve002]",
                          duration=345646, downloadable=False, has_downloads_left=False,
                          purchase_title="Free Download",
                          purchase_url="https://hypeddit.com/romangehrecke/gefalleneengel")
        _patch_driver(self, _Driver(h1="FREE DOWNLOAD: Roman Gehrecke - Gefallene Engel [verve002]",
                                    page_source=page))
        sc = SoundCloudSearch(spotify_len=345)
        with mock.patch.object(sc, "_search", return_value=[URL]), \
             mock.patch.object(sc, "_parse_page",
                               return_value=("FREE DOWNLOAD: Roman Gehrecke - Gefallene Engel [verve002]",
                                             "Roman Gehrecke")):
            self.assertIsNone(sc.find_download("Roman Gehrecke", "Gefallene Engel",
                                               all_artists=["Roman Gehrecke"]))
        self.assertEqual(sc.gate_url, "https://hypeddit.com/romangehrecke/gefalleneengel")
        self.assertFalse(sc.errored)

    def test_fremder_edit_bleibt_abgelehnt(self):
        # Echter Kandidat aus E04 (Kanal VENDEX): eine andere Fassung.
        url, checked, _ = _scan("FREE DOWNLOAD: ROMAN GEHRECKE - GEFALLENE ENGEL (VENDEX EDIT)", "VENDEX",
                                "Roman Gehrecke", "Gefallene Engel")
        self.assertIsNone(url)
        self.assertFalse(checked)

    def test_katalognummer_ohne_klammer_bleibt_stehen(self):
        # 'XYZ123' ohne Klammer kann ein Artist mit Ziffern sein (fail-closed).
        url, checked, _ = _scan("XYZ123 - Halloween", "Benefice", "Benefice", "Halloween")
        self.assertIsNone(url)
        self.assertFalse(checked)

    def test_fremder_artist_bleibt_abgelehnt(self):
        url, checked, _ = _scan("FREE DOWNLOAD: Somebody Else - Gefallene Engel", "Somebody Else",
                                "Roman Gehrecke", "Gefallene Engel")
        self.assertIsNone(url)
        self.assertFalse(checked)

    def test_titel_free_verliert_sein_titelwort_nicht(self):
        """Gegenprobe: 'Free - Benefice' ist der Titel 'Free'
        von Benefice, kein Tag vor dem Artist."""
        url, _, logs = _scan("Free - Benefice", "Benefice", "Benefice", "Free")
        self.assertEqual(url, URL, logs)
        url, _, logs = _scan("Download - Benefice", "Benefice", "Benefice", "Download")
        self.assertEqual(url, URL, logs)
        url, _, logs = _scan("Free Fall - Benefice", "Benefice", "Benefice", "Free Fall")
        self.assertEqual(url, URL, logs)

    def test_titel_free_wird_kein_fund_fuer_einen_anderen_titel(self):
        # 'Free - Halloween' von Benefice: der Titel ist 'Free', nicht 'Halloween'.
        url, checked, _ = _scan("Free - Halloween", "Benefice", "Benefice", "Halloween")
        self.assertIsNone(url)
        self.assertFalse(checked)


class TestDjPraefixImTitel(unittest.TestCase):
    """SC-03 (nur der bestaetigte Teil). Anlass: E08 'Mad Dog - Full Pressure
    (Radio Edit)' auf dem Kanal 'Dj Mad Dog' fiel mit 'Titel passt nicht'
    durch. Ursache: das Praefix wurde nur woertlich mit spotify_artist
    verglichen; die Regel 'DJ/MC vorn zaehlen nicht' (artist_names_match)
    griff nicht. Ein einzelner Co-Artist als Praefix bleibt stehen (bekannte
    Entscheidung, test_soundcloud_collab.py)."""

    def test_mad_dog_praefix_wird_gestrichen(self):
        sc = SoundCloudSearch()
        self.assertEqual(sc._strip_artist_from_title("Mad Dog - Full Pressure (Radio Edit)", "Dj Mad Dog"),
                         "Full Pressure (Radio Edit)")

    def test_mad_dog_extended_ist_fund(self):
        url, _, logs = _scan("Mad Dog - Full Pressure (Extended Mix)", "Dj Mad Dog", "Dj Mad Dog",
                             "Full Pressure", ["Dj Mad Dog"])
        self.assertEqual(url, URL, logs)

    def test_co_artist_allein_bleibt_stehen(self):
        # K06: 'Gabros - Hyperactive (Skryption Remix)' bei Skryption, BLACKWORKS, Gabros.
        sc = SoundCloudSearch()
        self.assertEqual(sc._strip_artist_from_title("Gabros - Hyperactive (Skryption Remix)", "Skryption",
                                                     all_artists=["Skryption", "BLACKWORKS", "Gabros"]),
                         "Gabros - Hyperactive (Skryption Remix)")

    def test_aehnlicher_fremder_name_bleibt_stehen(self):
        sc = SoundCloudSearch()
        for prefix in ("Mad Dogg", "Mad", "Dog", "Mad Dog Inc"):
            with self.subTest(prefix=prefix):
                title = f"{prefix} - Full Pressure"
                self.assertEqual(sc._strip_artist_from_title(title, "Dj Mad Dog"), title)


class TestWerbeklammer(unittest.TestCase):
    """SC-04. Anlass: E14 KX CHR 'WHAT WHAT [BUY = FREE DOWNLOAD EXTENDED]'
    (eigener Kanal, Free Download ueber droploud, Stream 142,8 s) fiel am
    Titel durch und kam ohne errored auf die Skip-Liste. Ursache: _TAG_TEXT_RE
    kennt nur exakte Tag-Texte. Absicht (bewusst so): eine
    Klammer bzw. ein Endsegment nur aus Werbewoertern (buy, =, free, download,
    dl, extended - 'extended' nur mit free/download/dl) ist ein Tag; der Upload
    wird wie 'Titel [FREE DOWNLOAD]' beurteilt."""

    def test_kx_chr_what_what(self):
        url, _, logs = _scan("WHAT WHAT [BUY = FREE DOWNLOAD EXTENDED]", "KX CHR", "KX CHR", "What What",
                             spotify_len=142)
        self.assertEqual(url, URL, logs)

    def test_weitere_schreibweisen(self):
        for sc_title in ("WHAT WHAT [FREE DOWNLOAD EXTENDED]", "WHAT WHAT [FREE DL EXTENDED]",
                         "WHAT WHAT FREE DL EXTENDED", "WHAT WHAT | FREE DL EXTENDED",
                         "WHAT WHAT [BUY = FREE DL]", "WHAT WHAT (BUY = FREE DOWNLOAD)"):
            with self.subTest(sc_title=sc_title):
                url, _, logs = _scan(sc_title, "KX CHR", "KX CHR", "What What", spotify_len=142)
                self.assertEqual(url, URL, logs)

    def test_extended_mix_mit_werbesegment(self):
        # 'uebersehen': 'Tunnel Vision (Extended Mix) | FREE DL EXTENDED'.
        url, _, logs = _scan("Tunnel Vision (Extended Mix) | FREE DL EXTENDED", "Restricted", "Restricted",
                             "Tunnel Vision", ["Restricted", "Nik Sitz"])
        self.assertEqual(url, URL, logs)

    def test_extended_mix_bleibt_fassungsangabe(self):
        self.assertFalse(_is_tag("Extended Mix"))
        self.assertEqual(_strip_tags("What What (Extended Mix)"), "What What (Extended Mix)")

    def test_extended_allein_ist_kein_tag(self):
        self.assertFalse(_is_tag("Extended"))
        self.assertFalse(_is_tag("Buy Extended"))
        self.assertEqual(_strip_tags("What What [Extended]"), "What What [Extended]")
        self.assertEqual(_strip_tags("What What Extended"), "What What Extended")

    def test_werbewoerter_sind_tags(self):
        for text in ("BUY = FREE DOWNLOAD EXTENDED", "FREE DL EXTENDED", "Free Download Extended",
                     "buy = free dl", "BUY"):
            with self.subTest(text=text):
                self.assertTrue(_is_tag(text))

    def test_fremder_remix_mit_werbeklammer_bleibt_abgelehnt(self):
        url, checked, _ = _scan("WHAT WHAT (XYZ Remix) [BUY = FREE DOWNLOAD EXTENDED]", "KX CHR", "KX CHR",
                                "What What")
        self.assertIsNone(url)
        self.assertFalse(checked)

    def test_slowed_fassung_bleibt_abgelehnt(self):
        # E12: KX CHR 'WHAT WHAT - Slowed' gegen den Werbe-Upload.
        url, checked, _ = _scan("WHAT WHAT [BUY = FREE DOWNLOAD EXTENDED]", "KX CHR", "KX CHR",
                                "WHAT WHAT - Slowed", spotify_len=188)
        self.assertIsNone(url)
        self.assertFalse(checked)

    def test_kein_errored(self):
        sc = SoundCloudSearch()
        with mock.patch.object(sc, "_search", return_value=[URL]), \
             mock.patch.object(sc, "_parse_page", return_value=("WHAT WHAT [BUY = FREE DOWNLOAD EXTENDED]", "KX CHR")), \
             mock.patch.object(sc, "_check_download", return_value=None):
            self.assertIsNone(sc.find_download("KX CHR", "What What", all_artists=["KX CHR"]))
        self.assertFalse(sc.errored)


class TestFundLaenge(unittest.TestCase):
    """SC-05 (Teil SoundCloud). Anlass: K04 MORTARIUM 'TAKE CONTROL' (210,05 s
    gegen 210 s) stand gruen als 'nachweislich laenger' in der Fundliste.
    Ursache: _check_download kennt die Dauer, gibt sie aber nicht heraus.
    Absicht: found_len (Sekunden, int) am Objekt, None wenn unbekannt oder
    kein Fund; jede Suche setzt es zurueck. Der Finder wertet es aus."""

    def _run(self, page, title="MORTARIUM x ANDY THE CORE - TAKE CONTROL"):
        _patch_driver(self, _Driver(h1=title, page_source=page))
        sc = SoundCloudSearch(spotify_len=210)
        with mock.patch.object(sc, "_search", return_value=[URL]), \
             mock.patch.object(sc, "_parse_page", return_value=(title, "Hidden Hell Records")):
            url = sc.find_download("MORTARIUM", "TAKE CONTROL", all_artists=["MORTARIUM", "Andy the Core"])
        return sc, url

    def test_dauer_des_fundes(self):
        sc, url = self._run(_hydration(duration=210050, downloadable=False, has_downloads_left=False,
                                       purchase_title="FREE DL", purchase_url="https://droploud.com/x"))
        self.assertEqual(url, URL)
        self.assertEqual(sc.found_len, 210)
        self.assertIsInstance(sc.found_len, int)

    def test_abgeschnitten(self):
        """Ganze Sekunden, abgeschnitten wie die Spotify-Laenge im Finder
        (vierte Welle, M-SC05; vorher gerundet: 275)."""
        sc, _ = self._run(_hydration(full_duration=274987, downloadable=True, has_downloads_left=True))
        self.assertEqual(sc.found_len, 274)

    def test_ohne_dauer_none(self):
        sc, url = self._run(_hydration(downloadable=True, has_downloads_left=True))
        self.assertEqual(url, URL)
        self.assertIsNone(sc.found_len)

    def test_button_fallback_none(self):
        _patch_driver(self, _Driver(page_source="<html>nix</html>", buttons=["Free Download"]))
        sc = SoundCloudSearch(spotify_len=210)
        with mock.patch.object(sc, "_search", return_value=[URL]), \
             mock.patch.object(sc, "_parse_page", return_value=("MORTARIUM - TAKE CONTROL", "MORTARIUM")):
            self.assertEqual(sc.find_download("MORTARIUM", "TAKE CONTROL"), URL)
        self.assertIsNone(sc.found_len)

    def test_kein_fund_none_und_zuruecksetzen(self):
        sc, _ = self._run(_hydration(duration=210050, downloadable=True, has_downloads_left=True))
        self.assertEqual(sc.found_len, 210)
        with mock.patch.object(sc, "_search", return_value=[]):
            self.assertIsNone(sc.find_download("MORTARIUM", "TAKE CONTROL"))
        self.assertIsNone(sc.found_len)

    def test_gate_ist_kein_fund(self):
        sc, url = self._run(_hydration(duration=210050, downloadable=False, has_downloads_left=False,
                                       purchase_title="Free Download", purchase_url="https://hypeddit.com/x/y"))
        self.assertIsNone(url)
        self.assertIsNone(sc.found_len)

    def test_vor_der_suche_none(self):
        self.assertIsNone(SoundCloudSearch().found_len)


class TestKandidatenReihenfolge(unittest.TestCase):
    """SC-06. Anlass: K01 oeffnete 'mauricemino/nichtgeburtstag26' und
    'daniel-neuland-030/gorillaz-feel-good-inc-daniel' (je ~5,7 s) in der
    zufaelligen Reihenfolge einer Menge. Absicht: nur sortieren - Links mit
    Titelwoertern zuerst, sonst deterministisch; nichts verwerfen (SoundCloud
    kuerzt Links)."""

    def _order(self, links, artist, title):
        sc = SoundCloudSearch()
        with mock.patch.object(sc, "_fetch_search_links", return_value=set(links)):
            return sc._search(artist, title)

    def test_k01_titelwoerter_zuerst_nichts_verworfen(self):
        base = "https://soundcloud.com/"
        links = [base + "mauricemino/nichtgeburtstag26",
                 base + "daniel-neuland-030/gorillaz-feel-good-inc-daniel",
                 base + "sixteenofive/sinport-gizmo-mac-recalibrate-original-mix",
                 base + "sinport-music/recalibrate-original-mix"]
        out = self._order(links, "sin:port", "Recalibrate - Original Mix")
        self.assertEqual(sorted(out), sorted(links))
        self.assertEqual(set(out[:2]), {links[2], links[3]})

    def test_gekuerzter_link_zaehlt(self):
        base = "https://soundcloud.com/"
        links = [base + "aaa/some-other-track", base + "warpbrothers/warp-brothers-flymeon-phat"]
        out = self._order(links, "Warp Brothers", "Phatt Bass - Extended Mix")
        self.assertEqual(out[0], links[1])

    def test_deterministisch(self):
        base = "https://soundcloud.com/"
        links = [base + f"user{i}/track-{i}" for i in range(12)]
        a = self._order(links, "X", "Recalibrate")
        b = self._order(list(reversed(links)), "X", "Recalibrate")
        self.assertEqual(a, b)
        self.assertEqual(a, sorted(links))


class TestHalbGerenderteTrefferliste(unittest.TestCase):
    """Leerseiten-Regel (Teil SoundCloud). Anlass: _wait_for_search_links kehrte beim
    ersten Abruf mit irgendeinem Treffer zurueck - eine halb gerenderte Liste
    lieferte still nur die ersten Links, der Rest wurde nie geprueft (kein
    errored, Skip-Liste). Absicht: weiter abfragen, solange neue Links
    hinzukommen."""

    def test_nachladende_treffer_werden_mitgenommen(self):
        base = "https://soundcloud.com/"
        u1, u2, u3 = base + "a/one", base + "b/two", base + "c/three"
        _patch_driver(self, _Driver(hrefs_per_poll=[NAV + [u1], NAV + [u1, u2], NAV + [u1, u2, u3]]))
        sc = SoundCloudSearch()
        self.assertEqual(sc._fetch_search_links("https://soundcloud.com/search/sounds?q=x"), {u1, u2, u3})

    def test_stabile_liste_kostet_nur_eine_abfrage_mehr(self):
        base = "https://soundcloud.com/"
        u1, u2 = base + "a/one", base + "b/two"
        drv = _Driver(hrefs_per_poll=[NAV + [u1, u2]])
        _patch_driver(self, drv)
        calls = []
        orig = drv.find_elements
        drv.find_elements = lambda by, value: (calls.append(value), orig(by, value))[1]
        sleeps = []
        with mock.patch.object(sc_mod.time, "sleep", sleeps.append):
            self.assertEqual(SoundCloudSearch()._fetch_search_links("u"), {u1, u2})
        self.assertEqual(len(calls), 2)
        self.assertEqual(sum(sleeps), 4)

    def test_bot_seite_mit_200_ist_ein_fehler(self):
        # Zwischenseite (Captcha/Consent) ohne App-Markup: nur Fremd- und
        # Rechtslinks, kein Track, keine Kopfleiste.
        page = ["https://soundcloud.com/pages/cookies", "https://soundcloud.com/pages/privacy",
                "https://www.datadome.co/", "https://help.soundcloud.com/hc"]
        _patch_driver(self, _Driver(hrefs_per_poll=[page]))
        sc = SoundCloudSearch()
        self.assertIsNone(sc.find_download("Benefice", "Halloween"))
        self.assertTrue(sc.errored)


class TestLeereTrefferlisteNurMitLeerHinweis(unittest.TestCase):
    """Leerseiten-Regel, Rest. Anlass: eine gerenderte
    Suchseite (Kopfleiste da), deren Trefferliste in 3 + 7 s nicht laedt
    (langsames Netz, haengender Abruf), galt als 'keine Treffer' ohne errored
    - auch nach dem ersten Bestaetigungsabruf, wenn die Liste zweimal
    hing; der Track kam in die Skip-Liste. Ursache: 'gerendert + 0 Treffer'
    wurde als 'leer' gelesen, ohne dass die Seite das sagt. Absicht: 0 Treffer nur, wenn die Seite SoundClouds Leer-Hinweis der
    Suche traegt; sonst errored (Fail-closed: kein Skip-Listen-Eintrag)."""

    def _browsers(self, *drivers):
        self.starts = 0
        queue = list(drivers)

        def make():
            self.starts += 1
            return queue.pop(0)

        for p in (mock.patch.object(sc_mod, "make_firefox_driver", side_effect=make),
                  mock.patch.object(sc_mod, "safe_quit_driver", lambda d: None),
                  mock.patch.object(sc_mod.time, "sleep", lambda s: None)):
            p.start()
            self.addCleanup(p.stop)

    def test_haengende_liste_ohne_leer_hinweis_ist_ein_fehler(self):
        # Nachstellung: jede Abfrage nur Kopfleiste.
        self._browsers(_Driver(hrefs_per_poll=[NAV]), _Driver(hrefs_per_poll=[NAV]))
        sc = SoundCloudSearch()
        with mock.patch.object(sc, "_check_download") as check:
            self.assertIsNone(sc.find_download("Benefice", "Halloween"))
        self.assertTrue(sc.errored)
        self.assertFalse(check.called)
        self.assertEqual(self.starts, 2)

    def test_leer_hinweis_ist_keine_treffer(self):
        # K20 'UMEK gatex 25y remaster': echte 0-Treffer-Suche, die Seite sagt
        # es -> kein errored, nur ein Abruf.
        self._browsers(_Driver(hrefs_per_poll=[NAV], empty_marker=True))
        sc = SoundCloudSearch()
        self.assertIsNone(sc.find_download("UMEK", "Gatex - 25Y Remaster"))
        self.assertFalse(sc.errored)
        self.assertEqual(self.starts, 1)

    def test_liste_kommt_erst_beim_zweiten_abruf(self):
        self._browsers(_Driver(hrefs_per_poll=[NAV]), _Driver(hrefs_per_poll=[NAV + [URL]]))
        self.assertEqual(SoundCloudSearch()._fetch_search_links("u"), {URL})
        self.assertEqual(self.starts, 2)

    def test_zweiter_abruf_gesperrt_ist_ein_fehler(self):
        self._browsers(_Driver(hrefs_per_poll=[NAV]), _Driver(hrefs_per_poll=[[]]))
        sc = SoundCloudSearch()
        with mock.patch.object(sc, "_check_download") as check:
            self.assertIsNone(sc.find_download("Benefice", "Halloween"))
        self.assertTrue(sc.errored)
        self.assertFalse(check.called)

    def test_leer_hinweis_ohne_kopfleiste_ist_ein_fehler(self):
        # Zwischenseite, die zufaellig ein Element mit der Klasse traegt: ohne
        # gerenderte App gilt der Hinweis nicht.
        self._browsers(_Driver(hrefs_per_poll=[[]], empty_marker=True),
                       _Driver(hrefs_per_poll=[[]], empty_marker=True))
        sc = SoundCloudSearch()
        self.assertIsNone(sc.find_download("Benefice", "Halloween"))
        self.assertTrue(sc.errored)

    def test_treffer_zaehlen_auch_neben_leer_hinweis(self):
        self._browsers(_Driver(hrefs_per_poll=[NAV + [URL]], empty_marker=True))
        self.assertEqual(SoundCloudSearch()._fetch_search_links("u"), {URL})
        self.assertEqual(self.starts, 1)

    def test_treffer_beim_ersten_abruf_kein_zweiter(self):
        self._browsers(_Driver(hrefs_per_poll=[NAV + [URL]]))
        self.assertEqual(SoundCloudSearch()._fetch_search_links("u"), {URL})
        self.assertEqual(self.starts, 1)


if __name__ == "__main__":
    unittest.main()
