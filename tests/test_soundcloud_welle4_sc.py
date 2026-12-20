"""Audit 04.12.2026, vierte Welle, Paket sc: SoundCloud-Suchanfrage ohne
Fassungszusatz, gleiche Behandlung der Laengen, Logzeile "Upload zu lang",
Vorrang von full_duration in der Obergrenze, Fundzeile von Hypeddit mit Laenge.

Alles offline: Suchseiten, Trackseiten (Hydration-Attrappen) und Gate-Seiten
sind Attrappen; der Finder laeuft im Geruest aus test_audit_finder_2026_12_04.
"""

import json
import unittest
from unittest import mock

from selenium.common.exceptions import NoSuchElementException

from musicautomate.core import extended_finder as ef_mod
from musicautomate.shops import hypeddit as hyp_mod
from musicautomate.shops import soundcloud as sc_mod
from musicautomate.shops.hypeddit import HypedditSearch
from musicautomate.shops.soundcloud import SoundCloudSearch
from tests.test_audit_finder_2026_12_04 import _Env, as_track
from tests.test_audit_hypeddit_2026_12_04 import _resp, _seite

SEARCH = "https://soundcloud.com/search/sounds?q="


def _hydration(**sound):
    data = [{"hydratable": "user", "data": {}}, {"hydratable": "sound", "data": sound}]
    return "<html><script>window.__sc_hydration = " + json.dumps(data) + ";</script></html>"


class _Driver:
    """Liefert je Adresse die hinterlegte Trackseite."""

    def __init__(self, pages):
        self._pages = dict(pages)
        self.page_source = ""

    def set_page_load_timeout(self, _s):
        pass

    def get(self, url):
        self.page_source = self._pages[url]

    def find_elements(self, by, value):
        return []

    def find_element(self, by, value):
        raise NoSuchElementException(value)


def _patch_driver(case, pages):
    driver = _Driver(pages)
    for p in (mock.patch.object(sc_mod, "make_firefox_driver", return_value=driver),
              mock.patch.object(sc_mod, "safe_quit_driver", lambda d: None),
              mock.patch.object(sc_mod.time, "sleep", lambda s: None)):
        p.start()
        case.addCleanup(p.stop)
    return driver


# ---------------------------------------------------------------------------
# 1. Suchanfrage ohne Fassungszusatz
# ---------------------------------------------------------------------------

class TestSuchanfrage(unittest.TestCase):
    """Anlass (Audit 04.12.2026): SoundCloud suchte
    'UMEK gatex 25y remaster' und bekam echt 0 Treffer (aufgezeichnete
    Suchseite), 'UMEK gatex' liefert 10. Eine leere
    Seite mit Leer-Hinweis gilt als belegtes "keine Treffer" -> der Track kam
    auf die Skip-Liste. Ursache: die Anfrage kam aus clean_base_title, das den
    Fassungsnamen fuer den Titelvergleich behaelt. Absicht: wie Hardtunes und
    Bandcamp (Welle 3) die ANFRAGE aus utils.search_base_title bauen; der
    Vergleich auf der Trefferseite bleibt bei clean_base_title und den
    Fassungs-/Remix-Pruefungen."""

    def anfragen(self, artist, title):
        sc = SoundCloudSearch()
        urls = []
        with mock.patch.object(sc, "_fetch_search_links", side_effect=lambda u: urls.append(u) or set()):
            sc._search(artist, title)
        return urls

    def test_remaster_zusatz_nicht_in_der_anfrage(self):
        self.assertEqual(self.anfragen("UMEK", "Gatex - 25Y Remaster"), [SEARCH + "UMEK%20gatex"])

    def test_remaster_ohne_jahr(self):
        self.assertEqual(self.anfragen("Dione", "F The World - Remaster"), [SEARCH + "Dione%20f%20the%20world"])

    def test_mix_name_nicht_in_der_anfrage(self):
        self.assertEqual(self.anfragen("YellowHeads", "Take Me Deeper - Peak Mode Mix"),
                         [SEARCH + "YellowHeads%20take%20me%20deeper"])

    def test_ersatzanfrage_ebenso(self):
        """Die Ersatzanfrage mit bereinigtem Artist-Namen nimmt denselben
        Basistitel."""
        self.assertEqual(self.anfragen("Mr.Techno", "Gatex - 25Y Remaster"),
                         [SEARCH + "Mr.Techno%20gatex", SEARCH + "mr%20techno%20gatex"])

    def test_remix_behaelt_den_remixer(self):
        """Gegenprobe: der Remixer kommt wie bisher als 'X remix' in die
        Anfrage (search_base_title streicht den Remix-Qualifier wie
        clean_base_title, extract_remix_author haengt ihn an)."""
        self.assertEqual(self.anfragen("UMEK", "Gatex - Hertz Remix"), [SEARCH + "UMEK%20gatex%20hertz%20remix"])

    def test_remix_mit_fassungszusatz(self):
        self.assertEqual(self.anfragen("UMEK", "Gatex (Hertz Remix) - Remaster"),
                         [SEARCH + "UMEK%20gatex%20hertz%20remix"])

    def test_untertitel_ohne_fassungswort_bleibt(self):
        self.assertEqual(self.anfragen("Angerfist", "Face Down (Ass Up)"),
                         [SEARCH + "Angerfist%20face%20down%20ass%20up"])

    def test_nur_fassungsangabe_bleibt_ganz(self):
        """Besteht der Titel nur aus der Fassungsangabe, gilt der ganze
        Basistitel (search_base_title)."""
        self.assertEqual(self.anfragen("X", "Remaster"), [SEARCH + "X%20remaster"])


class TestPraezisionNachDerAnfrage(unittest.TestCase):
    """Gegenproben zu TestSuchanfrage: die breitere Anfrage liefert auch das
    Original bzw. andere Fassungen. Absicht: sie werden nicht zum Fund, weil
    der Vergleich auf der Trefferseite unveraendert streng bleibt."""

    def finde(self, artist, title, sc_title, all_artists=None, spotify_len=157):
        url = "https://soundcloud.com/umek/kandidat"
        sc = SoundCloudSearch(spotify_len=spotify_len)
        with mock.patch.object(sc, "_fetch_search_links", return_value={url}), \
             mock.patch.object(sc, "_parse_page", return_value=(sc_title, artist)), \
             mock.patch.object(sc, "_check_download", return_value=url):
            return sc.find_download(artist, title, all_artists=all_artists or [artist])

    def test_laengeres_original_ist_kein_fund_fuer_remaster(self):
        for sc_title in ("UMEK - Gatex", "Gatex", "UMEK - Gatex (Original Mix)", "UMEK - Gatex (Extended Mix)"):
            with self.subTest(sc_title=sc_title):
                self.assertIsNone(self.finde("UMEK", "Gatex - 25Y Remaster", sc_title))

    def test_dieselbe_remaster_fassung_bleibt_fund(self):
        for sc_title in ("UMEK - Gatex (25Y Remaster)", "UMEK - Gatex - 25Y Remaster"):
            with self.subTest(sc_title=sc_title):
                self.assertIsNotNone(self.finde("UMEK", "Gatex - 25Y Remaster", sc_title))

    def test_andere_version_ist_kein_fund(self):
        self.assertIsNone(self.finde("YellowHeads", "Take Me Deeper - Peak Mode Mix", "YellowHeads - Take Me Deeper",
                                     spotify_len=376))

    def test_original_ist_kein_fund_fuer_remix(self):
        for sc_title in ("UMEK - Gatex", "UMEK - Gatex (Deas Remix)"):
            with self.subTest(sc_title=sc_title):
                self.assertIsNone(self.finde("UMEK", "Gatex - Hertz Remix", sc_title, ["UMEK", "Hertz"], 358))
        self.assertIsNotNone(self.finde("UMEK", "Gatex - Hertz Remix", "UMEK - Gatex (Hertz Remix)",
                                        ["UMEK", "Hertz"], 358))


# ---------------------------------------------------------------------------
# 2.-4. Laengen: abschneiden wie Spotify, Logzeile, full_duration zuerst
# ---------------------------------------------------------------------------

URL = "https://soundcloud.com/thestraikerz/oye-papi"


class _Laenge(unittest.TestCase):
    def lauf(self, spotify_len, title="Oye Papi", artist="The Straikerz", **sound):
        sound.setdefault("downloadable", True)
        sound.setdefault("has_downloads_left", True)
        _patch_driver(self, {URL: _hydration(**sound)})
        logs = []
        sc = SoundCloudSearch(log=logs.append, spotify_len=spotify_len)
        with mock.patch.object(sc, "_search", return_value=[URL]), \
             mock.patch.object(sc, "_parse_page", return_value=(f"{artist} - {title}", artist)):
            url = sc.find_download(artist, title, all_artists=[artist])
        return sc, url, logs


class TestLaengeAbgeschnitten(_Laenge):
    """Anlass (Audit 04.12.2026): The Straikerz - Oye Papi
    (Upload 133,882 s, Spotify 133 s) stand gruen als '133s -> 134s', ebenso
    KX CHR - What What (142,792 s gegen 142 s). Ursache: soundcloud.py rundete
    die Upload-Laenge, der Finder schneidet die Spotify-Laenge ab
    (int(duration_ms / 1000)). Absicht: found_len schneidet ebenso ab; die
    Fund-Entscheidung (kuerzer, Obergrenze) bleibt unveraendert."""

    def test_echte_faelle_gleiche_zahl(self):
        for artist, title, ms, sp in (("The Straikerz", "Oye Papi", 133882, 133),
                                      ("KX CHR", "What What", 142792, 142)):
            with self.subTest(title=title):
                sc, url, logs = self.lauf(sp, title=title, artist=artist, full_duration=ms)
                self.assertEqual(url, URL, logs)
                self.assertEqual(sc.found_len, sp)

    def test_wirklich_laenger(self):
        sc, url, logs = self.lauf(228, full_duration=276000)
        self.assertEqual(url, URL, logs)
        self.assertEqual(sc.found_len, 276)

    def test_entscheidung_kuerzer_unveraendert(self):
        """210 s, Toleranz 5 s: 204,999 s ist kuerzer (kein Fund), 205,0 s nicht."""
        sc, url, logs = self.lauf(210, full_duration=204999)
        self.assertIsNone(url, logs)
        self.assertIn("SoundCloud: Upload kürzer als das Original (204s < 210s)", logs)
        sc, url, logs = self.lauf(210, full_duration=205000)
        self.assertEqual(url, URL, logs)
        self.assertEqual(sc.found_len, 205)

    def test_entscheidung_obergrenze_unveraendert(self):
        """210 s: Grenze 810 s. 810,000 s bleibt Fund, 810,001 s nicht."""
        sc, url, logs = self.lauf(210, full_duration=810000)
        self.assertEqual(url, URL, logs)
        self.assertEqual(sc.found_len, 810)
        sc, url, logs = self.lauf(210, full_duration=810001)
        self.assertIsNone(url, logs)


class TestLogZuLang(_Laenge):
    """Anlass (Audit 04.12.2026): bei 210 s Spotify-Laenge liegt
    die Grenze bei 810 s; ein Upload von 810,999 s wird richtig abgelehnt, das
    Log nannte aber 'Upload zu lang (810s)' - genau den erlaubten Wert.
    Ursache: int() schneidet ab. Absicht: die Zahl im Log aufrunden, damit sie
    ueber der Grenze liegt. Nur die Anzeige."""

    def test_aufgerundet(self):
        for ms, txt in ((810999, "811"), (810001, "811"), (811000, "811"), (2700000, "2700")):
            with self.subTest(ms=ms):
                sc, url, logs = self.lauf(210, duration=ms)
                self.assertIsNone(url, logs)
                self.assertIn(f"SoundCloud: Upload zu lang ({txt}s) -> kein Download dieses Tracks", logs)


class TestObergrenzeNimmtFullDuration(_Laenge):
    """Anlass (Audit 04.12.2026): kein Test sicherte, dass die
    Obergrenze full_duration vor duration nimmt. Echter Fall einer
    aufgezeichneten Upload-Seite: duration 30000 (30-s-Vorschau), full_duration
    284865. Absicht: eine 30-s-Vorschau eines 45-Minuten-Sets (duration 30000,
    full_duration 2700000) ist kein Fund und meldet 'Upload zu lang'."""

    def test_vorschau_eines_sets(self):
        sc, url, logs = self.lauf(210, duration=30000, full_duration=2700000)
        self.assertIsNone(url, logs)
        self.assertIsNone(sc.found_len)
        self.assertIn("SoundCloud: Upload zu lang (2700s) -> kein Download dieses Tracks", logs)

    def test_vorschau_eines_passenden_tracks(self):
        """Form von 16.html (284865 ms) gegen 210 s: Fund mit 284 s."""
        sc, url, logs = self.lauf(210, duration=30000, full_duration=284865)
        self.assertEqual(url, URL, logs)
        self.assertEqual(sc.found_len, 284)


# ---------------------------------------------------------------------------
# Fundzeile im Finder: SoundCloud (echte Klasse) und Hypeddit
# ---------------------------------------------------------------------------

class TestFundzeileSoundCloud(_Env):
    """M-SC05 ueber den Finder-Weg: die echte SoundCloudSearch (Suche und
    Trackseite als Attrappen) bis in found_upgrades.txt."""

    def zeile(self, row, ms, artist):
        title = row[1]
        _patch_driver(self, {URL: _hydration(full_duration=ms, downloadable=True, has_downloads_left=True)})
        for p in (mock.patch.object(ef_mod, "SoundCloudSearch", SoundCloudSearch),
                  mock.patch.object(SoundCloudSearch, "_search", lambda *a, **k: [URL]),
                  mock.patch.object(SoundCloudSearch, "_parse_page", lambda *a, **k: (f"{artist} - {title}", artist))):
            p.start()
            self.addCleanup(p.stop)
        f = self.finder(workers=1)
        stats, _sp = self.run_finder(f, [as_track(row)])
        self.assertEqual(stats["found"], 1, self.logs)
        return self.lines(self.upg_file)[0]

    def test_echte_faelle_gelb(self):
        self.assertEqual(self.zeile(("sc-oye", "Oye Papi", ["The Straikerz"], 133), 133882, "The Straikerz"),
                         f"\U0001f7e1 {URL}  |  The Straikerz - Oye Papi  |  133s -> 133s (soundcloud DL)")
        self.setUp()
        self.assertEqual(self.zeile(("sc-what", "What What", ["KX CHR"], 142), 142792, "KX CHR"),
                         f"\U0001f7e1 {URL}  |  KX CHR - What What  |  142s -> 142s (soundcloud DL)")

    def test_laenger_gruen(self):
        self.assertEqual(self.zeile(("sc-oye", "Oye Papi", ["The Straikerz"], 228), 276000, "The Straikerz"),
                         f"\U0001f7e2 {URL}  |  The Straikerz - Oye Papi  |  228s -> 276s (soundcloud DL)")


HY_URL = "https://hypeddit.com/benefice/sweat-freedl"
SWEAT = ("hyp-sweat", "Sweat", ["Benefice"], 168)


class TestHypedditFundLaenge(unittest.TestCase):
    """Anlass: HY-01, Rest (Audit 04.12.2026): Hypeddit liest die
    Gate-Laenge (duration-Feld), gibt sie aber nicht heraus; die Fundzeile
    stand gruen '168s -> (hypeddit)'. Absicht: found_len (ganze Sekunden,
    abgeschnitten wie bei Spotify) am Objekt, None ohne Laenge oder ohne
    Fund; jeder Aufruf setzt es zurueck."""

    def setUp(self):
        p = mock.patch.object(hyp_mod.time, "sleep", lambda *a, **k: None)
        p.start()
        self.addCleanup(p.stop)

    def hs(self, duration):
        page = _seite("Benefice", "Sweat [FREE DOWNLOAD]", duration=duration)
        p = mock.patch.object(hyp_mod.requests, "get", lambda url, **k: _resp(200, page))
        p.start()
        self.addCleanup(p.stop)
        return HypedditSearch(spotify_len=168)

    def test_vor_der_suche_none(self):
        self.assertIsNone(HypedditSearch().found_len)

    def test_gate_via_soundcloud(self):
        for ms, erwartet in (("168000", 168), ("168999", 168), ("260000", 260), ("", None)):
            with self.subTest(ms=ms):
                hs = self.hs(ms)
                self.assertEqual(hs.resolve_gate_url(HY_URL, "Benefice", "Sweat", all_artists=["Benefice"]), HY_URL)
                self.assertEqual(hs.found_len, erwartet)

    def test_suche(self):
        for ms, erwartet in (("168000", 168), ("", None)):
            with self.subTest(ms=ms):
                hs = self.hs(ms)
                with mock.patch.object(hs, "_ddg_search", return_value=[HY_URL]):
                    self.assertEqual(hs.find_track_url("Benefice", "Sweat", all_artists=["Benefice"]), HY_URL)
                self.assertEqual(hs.found_len, erwartet)

    def test_kein_fund_none(self):
        hs = self.hs("60000")
        self.assertIsNone(hs.resolve_gate_url(HY_URL, "Benefice", "Sweat", all_artists=["Benefice"]))
        self.assertIsNone(hs.found_len)
        hs = self.hs("168000")
        self.assertEqual(hs.resolve_gate_url(HY_URL, "Benefice", "Sweat", all_artists=["Benefice"]), HY_URL)
        with mock.patch.object(hs, "_ddg_search", return_value=[]):
            self.assertIsNone(hs.find_track_url("Benefice", "Sweat", all_artists=["Benefice"]))
        self.assertIsNone(hs.found_len)


class TestFundzeileHypeddit(_Env):
    """HY-01, Rest, ueber den Finder: nennt das Gate eine Laenge, zeigt die
    Fundzeile sie wie bei SoundCloud ('168s -> 168s (hypeddit)'; gelb, wenn
    nicht laenger, gruen, wenn laenger) - dieselbe Stelle im Finder; ohne
    Laenge wie bisher. Gilt auch fuer das Gate, das SoundCloud uebergibt."""

    def lauf(self, duration, via_sc=False):
        page = _seite("Benefice", "Sweat [FREE DOWNLOAD]", duration=duration)
        patches = [mock.patch.object(ef_mod, "HypedditSearch", HypedditSearch),
                   mock.patch.object(HypedditSearch, "_ddg_search",
                                     lambda *a, **k: [] if via_sc else [HY_URL]),
                   mock.patch.object(hyp_mod.requests, "get", lambda url, **k: _resp(200, page)),
                   mock.patch.object(hyp_mod.time, "sleep", lambda *a, **k: None)]
        if via_sc:
            class FakeSC:
                def __init__(self, *a, **k):
                    self.errored = False
                    self.found_len = None
                    self.gate_url = HY_URL

                def find_download(self, *a, **k):
                    return None
            patches.append(mock.patch.object(ef_mod, "SoundCloudSearch", FakeSC))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        f = self.finder(workers=1)
        stats, _sp = self.run_finder(f, [as_track(SWEAT)])
        self.assertEqual(stats["found"], 1, self.logs)
        return self.lines(self.upg_file)[0]

    def test_zeilen(self):
        faelle = (("168000", "\U0001f7e1", "168s -> 168s (hypeddit)"),
                  ("168900", "\U0001f7e1", "168s -> 168s (hypeddit)"),
                  ("163000", "\U0001f7e1", "168s -> 163s (hypeddit)"),
                  ("260000", "\U0001f7e2", "168s -> 260s (hypeddit)"),
                  ("", "\U0001f7e2", "168s -> (hypeddit)"))
        for via_sc in (False, True):
            for ms, marker, ende in faelle:
                with self.subTest(ms=ms, via_sc=via_sc):
                    self.setUp()
                    self.assertEqual(self.lauf(ms, via_sc), f"{marker} {HY_URL}  |  Benefice - Sweat  |  {ende}")


if __name__ == "__main__":
    unittest.main()
