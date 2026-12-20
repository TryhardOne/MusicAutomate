"""Audit 04.12.2026, fuenfte Welle, Paket rk: Laenderkuerzel in Klammern am
Remixer- bzw. Edit-Namen ('Faith - Rein (NL) Remix', 'Faith (dBL (UK) Remix)').

Anlass: nach der vierten Welle am Code
nachgestellt. 'Faith - Charlie Sparks (UK) Remix' hatte den Basistitel
'faith uk' und den Remixer 'charlie sparks'; ein Shop mit 'Faith (Charlie
Sparks Remix)' hatte 'faith' und wurde nie gefunden (alle Quellen, auch
Beatport). Die Suchanfragen trugen das Kuerzel als Titelwort ('faith uk').
Die Richtungsregel der vierten Welle griff am Remixer nicht: 'Faith - DBL
Remix' gegen 'Faith (dBL (UK) Remix)' galt als derselbe Remixer 'dbl'; vor
einem falschen Fund schuetzte nur zufaellig der falsche Basistitel.

Ursache: utils.title_pieces loest Klammern von innen nach aussen heraus;
die Kuerzel-Klammer wurde ein EIGENES Stueck und blieb im Basistitel
haengen, statt beim Namen zu bleiben.

Absicht (Entscheidung): Ein Kuerzel aus _CREDIT_COUNTRY_CODES
(genau so geschrieben, Grossbuchstaben) in runder oder eckiger Klammer, das
in einem Remix-/Edit-Zusatz direkt hinter einem Namen steht, gehoert zum
Namen ('rein nl'), wie beim Artist und beim Gast-Credit. Verglichen wird der
Remixer dann mit der Regel der Quelle: SoundCloud/Bandcamp/Hardtunes/
Blackreaper gerichtet (spotify_first), der Spotify-Schritt streng (Kuerzel
nur beidseitig gleich, auch ohne Klammer), Beatport ungerichtet wie bisher,
ausser das Kuerzel steht bei Beatport in Klammern am Remixer: dann gerichtet,
damit Beatport im Ergebnis wie bisher bleibt.
Die Suchanfragen nehmen den Remixer OHNE Kuerzel (wie bisher) und den
Basistitel ohne Kuerzel.
"""

import unittest
from unittest import mock

from musicautomate.shops import blackreaper as br_mod
from musicautomate.shops.bandcamp import BandcampSearch
from musicautomate.shops.beatport import BeatportSearch
from musicautomate.shops.blackreaper import BlackreaperSearch
from musicautomate.shops.hardtunes import HardtunesSearch
from musicautomate.shops.soundcloud import SoundCloudSearch
from musicautomate.shops.spotify_search import SpotifySearch
from musicautomate.shops.utils import (
    _edit_names, _remix_qualifiers, clean_base_title, extract_remix_author, remix_status_matches,
    same_version, search_base_title, title_pieces,
)
from musicautomate.shops import utils

SHOP_MODES = ("soundcloud", "bandcamp", "hardtunes", "blackreaper")


# ---------------------------------------------------------------- Kern: Zerlegung

class TestZerlegung(unittest.TestCase):
    """Die Kuerzel-Klammer hinter einem Namen in einem Remix-/Edit-Zusatz
    bleibt beim Namen; Basistitel und Suchtitel tragen sie nicht mehr."""

    FORMEN = {
        "Faith - Rein (NL) Remix": [("body", "Faith"), ("segment", "Rein NL Remix")],
        "Faith (Rein (NL) Remix)": [("body", "Faith"), ("bracket", "Rein NL Remix")],
        "Faith [Rein [NL] Remix]": [("body", "Faith"), ("bracket", "Rein NL Remix")],
        "Faith (Rein (NL) Extended Remix)": [("body", "Faith"), ("bracket", "Rein NL Extended Remix")],
        "Faith (Rein [NL] Remix)": [("body", "Faith"), ("bracket", "Rein NL Remix")],
        "Faith - Rein (NL)'s Remix": [("body", "Faith"), ("segment", "Rein NL's Remix")],
        "Faith (Rein (NL) Remix) [FREE DL]": [("body", "Faith"), ("bracket", "Rein NL Remix"),
                                              ("bracket", "FREE DL")],
    }

    def test_title_pieces(self):
        for title, want in self.FORMEN.items():
            with self.subTest(title=title):
                self.assertEqual(title_pieces(title), want)

    def test_remixer_basistitel_suchtitel(self):
        for title in self.FORMEN:
            with self.subTest(title=title):
                self.assertEqual(extract_remix_author(title), "rein nl")
                self.assertEqual(clean_base_title(title), "faith")
                self.assertEqual(search_base_title(title), "faith")
                self.assertEqual(_remix_qualifiers(title), ["rein nl"])

    def test_andere_remix_arten(self):
        for kind in ("Remix", "Bootleg", "Rework", "Flip", "VIP", "Extended Remix", "Rmx"):
            for title in (f"Faith (Rein (NL) {kind})", f"Faith - Rein (NL) {kind}"):
                with self.subTest(title=title):
                    self.assertEqual(extract_remix_author(title), "rein nl")
                    self.assertEqual(clean_base_title(title), "faith")

    def test_charlie_sparks(self):
        title = "Faith - Charlie Sparks (UK) Remix"
        self.assertEqual(extract_remix_author(title), "charlie sparks uk")
        self.assertEqual(clean_base_title(title), "faith")
        self.assertEqual(search_base_title(title), "faith")

    def test_zwei_remixer_kuerzel_am_ersten_namen(self):
        for title in ("Faith - A (UK) & B Remix", "Faith (A (UK) & B Remix)"):
            with self.subTest(title=title):
                self.assertEqual(extract_remix_author(title), "a uk & b")
                self.assertEqual(clean_base_title(title), "faith")
        self.assertEqual(extract_remix_author("Faith (A & B (UK) Remix)"), "a & b uk")

    def test_edit_name(self):
        self.assertEqual(title_pieces("Faith - dBL (UK) Edit"), [("body", "Faith"), ("segment", "dBL UK Edit")])
        self.assertEqual(_edit_names("Faith - dBL (UK) Edit"), ["dbl uk"])
        self.assertEqual(_edit_names("Faith (dBL (UK) Extended Mix)"), ["dbl uk"])
        self.assertEqual(clean_base_title("Faith - dBL (UK) Edit"), "faith dbl uk")
        self.assertEqual(search_base_title("Faith - dBL (UK) Edit"), "faith")

    def test_suchanfrage_remixer_ohne_kuerzel(self):
        """Die Shops suchen mit dem Remixer OHNE Kuerzel (wie bisher)."""
        for title in self.FORMEN:
            with self.subTest(title=title):
                self.assertEqual(utils.search_remix_author(title), "rein")
        self.assertEqual(utils.search_remix_author("Faith - A (UK) & B Remix"), "a & b")
        # Ohne Klammer unveraendert: das Kuerzel ist dort Teil der Schreibweise.
        self.assertEqual(utils.search_remix_author("Faith - Rein NL Remix"), "rein nl")
        self.assertEqual(utils.search_remix_author("Faith - Mike Remix"), "mike")
        self.assertIsNone(utils.search_remix_author("Faith (Extended Mix)"))
        self.assertIsNone(utils.search_remix_author(""))


class TestGegenprobenZerlegung(unittest.TestCase):
    """Was sich NICHT aendern darf: das Ergebnis ist das alte Zerlegen."""

    def assertKuerzelEigenesStueck(self, title, code):
        self.assertIn(("bracket", code), title_pieces(title), title)

    def test_keine_kuerzel_der_liste(self):
        for code in ("RAW", "DUB", "VIP", "ID", "II", "DJ", "GER", "Uk"):
            title = f"Faith (Rein ({code}) Remix)"
            with self.subTest(title=title):
                self.assertKuerzelEigenesStueck(title, code)
                self.assertEqual(extract_remix_author(title), "rein")

    def test_kleinbuchstaben(self):
        for title in ("Faith (Rein (uk) Remix)", "Faith - Rein (nl) Remix", "Faith [Rein [nl] Remix]"):
            with self.subTest(title=title):
                self.assertEqual(extract_remix_author(title), "rein")
                self.assertNotEqual(clean_base_title(title), "faith")

    def test_kuerzel_am_haupttitel(self):
        self.assertEqual(title_pieces("Faith (UK) - Rein Remix"),
                         [("body", "Faith"), ("bracket", "UK"), ("segment", "Rein Remix")])
        self.assertEqual(clean_base_title("Faith (UK) - Rein Remix"), "faith uk")
        self.assertEqual(title_pieces("Faith [NL] (Extended Mix)"),
                         [("body", "Faith"), ("bracket", "NL"), ("bracket", "Extended Mix")])
        self.assertEqual(clean_base_title("Faith [NL] (Extended Mix)"), "faith nl")

    def test_zusatz_ohne_namen(self):
        self.assertEqual(title_pieces("Faith (UK Mix)"), [("body", "Faith"), ("bracket", "UK Mix")])
        self.assertEqual(_edit_names("Faith (UK Mix)"), ["uk"])
        # Mix-Wort vor dem Kuerzel ist kein Name.
        self.assertKuerzelEigenesStueck("Faith (Extended (UK) Mix)", "UK")
        self.assertKuerzelEigenesStueck("Faith (Original (UK) Remix)", "UK")
        # Kuerzel HINTER dem Remix-Wort gehoert nicht zum Remixer.
        self.assertKuerzelEigenesStueck("Faith (Rein Remix (NL))", "NL")
        self.assertEqual(extract_remix_author("Faith (Rein Remix (NL))"), "rein")

    def test_zusatz_ohne_remix_oder_edit(self):
        self.assertKuerzelEigenesStueck("Faith - Rein (NL)", "NL")
        self.assertKuerzelEigenesStueck("Rein (NL) - Faith (Extended Mix)", "NL")

    def test_gast_credit(self):
        title = "Faith (feat. Miss K8 (UA))"
        self.assertEqual(title_pieces(title), [("body", "Faith"), ("bracket", "feat. Miss K8"), ("bracket", "UA")])
        self.assertEqual(clean_base_title(title), "faith")

    def test_titelwort_ohne_klammer(self):
        for word in ("It", "No", "Us"):
            title = f"Faith - {word} Remix"
            with self.subTest(title=title):
                self.assertEqual(title_pieces(title), [("body", "Faith"), ("segment", f"{word} Remix")])
                self.assertEqual(extract_remix_author(title), word.lower())
                self.assertEqual(clean_base_title(title), "faith")

    def test_ohne_kuerzel_unveraendert(self):
        self.assertEqual(title_pieces("Fire (Ran-D Remix (Extended))"),
                         [("body", "Fire"), ("bracket", "Ran-D Remix"), ("bracket", "Extended")])
        self.assertEqual(extract_remix_author("Faith - Rein NL Remix"), "rein nl")
        self.assertEqual(clean_base_title("Faith - Rein NL Remix"), "faith")


# ---------------------------------------------------------------- Kern: Vergleich

class TestVergleich(unittest.TestCase):

    def test_remix_status_gerichtet(self):
        for mode in SHOP_MODES:
            with self.subTest(mode=mode):
                # (a) Kuerzel nur bei Spotify: derselbe Remixer.
                self.assertTrue(remix_status_matches("Faith - Rein (NL) Remix", "X - Faith (Rein Remix)", mode))
                # (b) Kuerzel nur am Shop: anderer Remixer.
                self.assertFalse(remix_status_matches("Faith - DBL Remix", "X - Faith (dBL (UK) Remix)", mode))
                self.assertFalse(remix_status_matches("Faith - DBL Remix", "X - Faith [dBL [UK] Remix]", mode))
                # (c) beidseitig gleich.
                self.assertTrue(remix_status_matches("Faith - Rein (NL) Remix", "X - Faith (Rein (NL) Remix)", mode))
                # (d) verschieden.
                self.assertFalse(remix_status_matches("Faith - Rein (UK) Remix", "X - Faith (Rein (NL) Remix)", mode))
                # (e) Shop ohne Klammer.
                self.assertTrue(remix_status_matches("Faith - Rein (NL) Remix", "X - Faith (Rein NL Remix)", mode))
                self.assertFalse(remix_status_matches("Faith - Rein NL Remix", "X - Faith (Rein (UK) Remix)", mode))

    def test_remix_status_beatport_ungerichtet(self):
        self.assertTrue(remix_status_matches("Faith - Rein (NL) Remix", "Rein Extended Remix", "beatport"))
        self.assertTrue(remix_status_matches("Faith - Rein (NL) Remix", "Rein (NL) Extended Remix", "beatport"))
        self.assertTrue(remix_status_matches("Faith - DBL Remix", "dBL (UK) Remix", "beatport"))
        self.assertFalse(remix_status_matches("Faith - Rein (NL) Remix", "Rein (UK) Remix", "beatport"))
        self.assertEqual(_remix_qualifiers("Rein (NL) Extended Remix", bare=True), ["rein nl"])

    def test_same_version_drei_regeln(self):
        # ungerichtet (Beatport)
        self.assertTrue(same_version("Faith - Rein (NL) Remix", "Faith (Rein Remix)"))
        self.assertTrue(same_version("Faith - DBL Remix", "Faith (dBL (UK) Remix)"))
        # gerichtet
        self.assertTrue(same_version("Faith - Rein (NL) Remix", "Faith (Rein Remix)", spotify_first=True))
        self.assertFalse(same_version("Faith - DBL Remix", "Faith (dBL (UK) Remix)", spotify_first=True))
        self.assertFalse(same_version("Faith (DBL Edit)", "Faith (dBL (UK) Extended Mix)", spotify_first=True))
        # streng (Spotify-Schritt)
        self.assertFalse(same_version("Faith - Rein (NL) Remix", "Faith (Rein Remix)", strict_country=True))
        self.assertFalse(same_version("Faith - DBL Remix", "Faith (dBL (UK) Remix)", strict_country=True))
        self.assertFalse(same_version("Faith - DBL Remix", "Faith - dBL UK Remix", strict_country=True))
        self.assertFalse(same_version("Faith - dBL UK Remix", "Faith - DBL Remix", strict_country=True))
        self.assertFalse(same_version("Faith (DBL Edit)", "Faith (dBL (UK) Extended Mix)", strict_country=True))
        self.assertTrue(same_version("Faith - dBL (UK) Remix", "Faith - dBL (UK) Extended Remix", strict_country=True))
        self.assertTrue(same_version("Faith - dBL (UK) Remix", "Faith (dBL UK Extended Remix)", strict_country=True))
        self.assertTrue(same_version("Faith - dBL (UK) Edit", "Faith (dBL UK Extended Mix)", strict_country=True))
        self.assertTrue(same_version("Faith - Mike Remix", "Faith (Mike Extended Remix)", strict_country=True))
        self.assertFalse(same_version("Faith - Rein (UK) Remix", "Faith - Rein (NL) Remix", strict_country=True))


# ---------------------------------------------------------------- Shops (Attrappen)

def _ht(artist, title, length, h1, h1_len, queries=None, log=None):
    ht = HardtunesSearch(log=log.append if log is not None else (lambda *_: None))
    slug = "".join(ch if ch.isalnum() else "-" for ch in h1.lower()).strip("-")
    url = f"https://www.hardtunes.com/tunes/{slug}/9000"

    def search(q):
        if queries is not None:
            queries.append(q)
        ht._next_search_url = None
        return [url]

    with mock.patch.object(ht, "_search", side_effect=search), \
         mock.patch.object(ht, "_parse_page", side_effect=lambda u, q="": (h1, h1, h1_len)):
        res = ht.find_upgrade(artist, title, length, all_artists=[artist])
    return res[1] if res else None


SC_URL = "https://soundcloud.com/someone/faith"


def _sc(artist, title, sc_title, sc_artist, log=None):
    sc = SoundCloudSearch(log=log.append if log is not None else (lambda *_: None))
    with mock.patch.object(sc, "_search", return_value=[SC_URL]), \
         mock.patch.object(sc, "_parse_page", return_value=(sc_title, sc_artist)), \
         mock.patch.object(sc, "_check_download", return_value=SC_URL):
        return sc.find_download(artist, title, all_artists=[artist])


BC_URL = "https://x.bandcamp.com/track/faith"


def _bc(artist, title, length, bc_title, queries=None, log=None):
    bc = BandcampSearch(log=log.append if log is not None else (lambda *_: None))
    data = {"title": bc_title, "artist": artist, "page_artist": None, "length": 400, "mix": None}

    def search(a, q, src_artists=None):
        if queries is not None:
            queries.append(q)
        return [BC_URL]

    with mock.patch.object(bc, "_search", side_effect=search), \
         mock.patch.object(bc, "_parse_page", return_value=data):
        return bc.find_upgrade(artist, title, length, all_artists=[artist])


BR_URL = "https://blackreaper.nl/products/123"


def _br(artist, title, h1, queries=None, log=None):
    br = BlackreaperSearch(log=log.append if log is not None else (lambda *_: None))
    fake = mock.Mock(text=f"<html><body><h1>{h1}</h1></body></html>", status_code=200)
    fake.raise_for_status = mock.Mock()

    def search(a, q):
        if queries is not None:
            queries.append(q)
        return [BR_URL]

    with mock.patch.object(br, "_search", side_effect=search), \
         mock.patch.object(br_mod.requests, "get", return_value=fake):
        return br.find_upgrade(artist, title, 200, all_artists=[artist])


class TestShops(unittest.TestCase):

    def test_a_kuerzel_nur_bei_spotify_ist_fund(self):
        """Heute kein Fund: Basistitel 'faith nl' gegen 'faith'."""
        sp = "Faith - Rein (NL) Remix"
        self.assertEqual(_ht("X", sp, 223, "X - Faith (Rein Remix)", 302), 302)
        self.assertEqual(_sc("X", sp, "X - Faith (Rein Remix)", "X"), SC_URL)
        self.assertEqual(_bc("X", sp, 223, "Faith (Rein Remix)"), (BC_URL, 400))
        self.assertEqual(_br("X", sp, "X - Faith (Rein Remix) (Extended Mix)"), BR_URL)
        sp = "Faith - Charlie Sparks (UK) Remix"
        self.assertEqual(_ht("X", sp, 223, "X - Faith (Charlie Sparks Remix)", 302), 302)
        self.assertEqual(_sc("X", sp, "X - Faith (Charlie Sparks Remix)", "X"), SC_URL)

    def test_b_kuerzel_nur_am_shop_kein_fund_wegen_remixer(self):
        sp = "Faith - DBL Remix"
        for shop_title in ("Faith (dBL (UK) Remix)", "Faith [dBL [UK] Remix]", "Faith - dBL (UK) Remix"):
            with self.subTest(shop_title=shop_title):
                log = []
                self.assertIsNone(_ht("X", sp, 223, f"X - {shop_title}", 302, log=log))
                self.assertIn("Hardtunes: Remix-Identitaet passt nicht", log)
                self.assertNotIn("Hardtunes: Titel passt nicht", log)
                log = []
                self.assertIsNone(_sc("X", sp, f"X - {shop_title}", "X", log=log))
                self.assertNotIn("SoundCloud: Titel passt nicht", log)
                self.assertTrue({"SoundCloud: andere Fassung", "SoundCloud: Remix passt nicht"} & set(log), log)
                log = []
                self.assertIsNone(_bc("X", sp, 223, shop_title, log=log))
                self.assertIn("Bandcamp: Remix-Identität passt nicht", log)
                log = []
                self.assertIsNone(_br("X", sp, f"X - {shop_title} (Extended Mix)", log=log))
                if " - " in shop_title:
                    # Blackreaper liest ein zweites Segment hinter dem Artist
                    # nicht als Zusatz (auch ohne Kuerzel 'Titel passt nicht').
                    self.assertIsNone(_br("X", sp, "X - Faith - DBL Remix (Extended Mix)"))
                else:
                    self.assertIn("Blackreaper: Remix-Identitaet passt nicht", log)

    def test_c_beidseitig_gleich_ist_fund(self):
        sp = "Faith (Rein (NL) Remix)"
        self.assertEqual(_ht("X", sp, 223, "X - Faith (Rein (NL) Remix)", 302), 302)
        self.assertEqual(_sc("X", sp, "X - Faith (Rein (NL) Remix)", "X"), SC_URL)
        self.assertEqual(_bc("X", sp, 223, "Faith (Rein (NL) Remix)"), (BC_URL, 400))
        self.assertEqual(_br("X", sp, "X - Faith (Rein (NL) Remix) (Extended Mix)"), BR_URL)

    def test_d_verschiedene_kuerzel_kein_fund(self):
        sp = "Faith (Rein (UK) Remix)"
        self.assertIsNone(_ht("X", sp, 223, "X - Faith (Rein (NL) Remix)", 302))
        self.assertIsNone(_sc("X", sp, "X - Faith (Rein (NL) Remix)", "X"))
        self.assertIsNone(_bc("X", sp, 223, "Faith (Rein (NL) Remix)"))
        self.assertIsNone(_br("X", sp, "X - Faith (Rein (NL) Remix) (Extended Mix)"))

    def test_e_shop_ohne_klammer_ist_fund(self):
        sp = "Faith - Rein (NL) Remix"
        self.assertEqual(_ht("X", sp, 223, "X - Faith (Rein NL Remix)", 302), 302)
        self.assertEqual(_sc("X", sp, "X - Faith (Rein NL Remix)", "X"), SC_URL)
        self.assertEqual(_bc("X", sp, 223, "Faith (Rein NL Remix)"), (BC_URL, 400))
        self.assertEqual(_br("X", sp, "X - Faith (Rein NL Remix) (Extended Mix)"), BR_URL)

    def test_suchanfragen_ohne_kuerzel(self):
        sp = "Faith - Rein (NL) Remix"
        q = []
        _ht("X", sp, 223, "X - Faith (Rein Remix)", 302, queries=q)
        self.assertEqual(q[0], "faith")
        q = []
        _bc("X", sp, 223, "Faith (Rein Remix)", queries=q)
        self.assertEqual(q[0], "faith rein remix")
        q = []
        _br("X", sp, "X - Faith (Rein Remix) (Extended Mix)", queries=q)
        self.assertEqual(q[0], "faith rein remix")
        urls = []
        sc = SoundCloudSearch(log=lambda *_: None)
        with mock.patch.object(sc, "_fetch_search_links", side_effect=lambda u: urls.append(u) or set()):
            sc._search("Mr.Techno", sp)
        self.assertEqual(len(urls), 2)
        for url in urls:
            self.assertTrue(url.endswith("%20faith%20rein%20remix"), url)
        guess = []
        bc = BandcampSearch(log=lambda *_: None)
        with mock.patch.object(bc, "_scan_pages", side_effect=lambda s, a, b, g, e: guess.append(g) or []), \
             mock.patch.object(bc, "_ddg_results", return_value=[]):
            bc._discover(["X"], sp, "faith rein remix")
        self.assertEqual(guess, ["faith-rein-remix"])


# ---------------------------------------------------------------- Spotify-Schritt

def _item(tid, name, dur_s, artists):
    return {"id": tid, "name": name, "duration_ms": dur_s * 1000,
            "artists": [{"name": a} for a in artists],
            "external_urls": {"spotify": f"https://open.spotify.com/track/{tid}"}}


class _FakeSpotify:
    def __init__(self, items, queries=None):
        self._items = items
        self._queries = queries

    def search(self, q, type="track", limit=50):
        if self._queries is not None:
            self._queries.append(q)
        return {"tracks": {"items": self._items}}


def _sp(title, cand_title, queries=None):
    sps = SpotifySearch(_FakeSpotify([_item("c1", cand_title, 300, ["X"])], queries))
    res = sps.find_upgrade("X", title, 200, exclude_id="src", all_artists=["X"])
    return res[2] if res else None


class TestSpotifySchrittStreng(unittest.TestCase):

    def test_kuerzel_nur_am_kandidaten_kein_tausch(self):
        self.assertIsNone(_sp("Faith - DBL Remix", "Faith - dBL (UK) Remix"))
        self.assertIsNone(_sp("Faith - DBL Remix", "Faith (dBL [UK] Extended Remix)"))

    def test_kuerzel_nur_an_der_quelle_kein_tausch(self):
        self.assertIsNone(_sp("Faith - Rein (NL) Remix", "Faith - Rein Remix"))

    def test_beidseitig_gleich_tausch(self):
        self.assertEqual(_sp("Faith - dBL (UK) Remix", "Faith - dBL (UK) Remix"), "c1")
        self.assertEqual(_sp("Faith - dBL (UK) Remix", "Faith (dBL (UK) Extended Remix)"), "c1")
        self.assertEqual(_sp("Faith - dBL (UK) Remix", "Faith - dBL UK Remix"), "c1")

    def test_ohne_klammer_neu_streng(self):
        self.assertIsNone(_sp("Faith - DBL Remix", "Faith - dBL UK Remix"))
        self.assertIsNone(_sp("Faith - dBL UK Remix", "Faith - DBL Remix"))

    def test_ohne_kuerzel_unveraendert(self):
        self.assertEqual(_sp("Faith - Mike Remix", "Faith - Mike Extended Remix"), "c1")

    def test_anfrage(self):
        q = []
        _sp("Faith - Rein (NL) Remix", "Faith - Rein Remix", queries=q)
        self.assertEqual(q, ["X faith rein"])


# ---------------------------------------------------------------- Beatport

def _bp_tr(tid, mix, length_s, name="Faith", artists=("X",)):
    return {"track_id": tid, "track_name": name, "mix_name": mix, "length_ms": length_s * 1000,
            "artists": [{"artist_name": a} for a in artists]}


def _bp(sp_title, sp_len, tracks, queries=None):
    bp = BeatportSearch(log=lambda _m: None, auth=object())

    def search(q):
        if queries is not None:
            queries.append(q)
        return list(tracks)

    bp._search = search
    bp._search_releases = lambda q: []
    return bp.find_upgrade("X", sp_title, sp_len, all_artists=["X"])


class TestBeatport(unittest.TestCase):

    def test_mix_name_mit_und_ohne_kuerzel_ist_fund(self):
        for mix in ("Rein (NL) Extended Remix", "Rein Extended Remix"):
            with self.subTest(mix=mix):
                q = []
                res = _bp("Faith - Rein (NL) Remix", 200, [_bp_tr(1, mix, 300)], queries=q)
                self.assertIsNotNone(res)
                self.assertEqual(res[1], 300)
                for query in q:
                    self.assertNotIn("nl", query.lower().split())

    def test_anderes_kuerzel_kein_fund(self):
        self.assertIsNone(_bp("Faith - Rein (NL) Remix", 200, [_bp_tr(1, "Rein (UK) Extended Remix", 300)]))

    def test_kuerzel_ohne_klammer_nur_im_beatport_mix_namen(self):
        """Ungerichtet wie bisher: ein Kuerzel OHNE Klammer nur im Mix-Namen
        stoert nicht (war schon am Vergleichsstand ein Fund)."""
        self.assertIsNotNone(_bp("Faith - Rein Remix", 200, [_bp_tr(1, "Rein NL Extended Remix", 300)]))
        self.assertIsNotNone(_bp("Faith - DBL Remix", 200, [_bp_tr(1, "dBL UK Remix", 300)]))

    def test_kuerzel_klammer_nur_bei_beatport_kein_fund(self):
        """Anlass: mit dem Paket wurde Spotify
        'Faith - DBL Remix' gegen den Beatport-Mix 'dBL (UK) Remix' ein Fund
        (laut artist_names_match echt zwei Acts mit einem Track 'Faith').
        Ursache: Vor dem Paket verwarf Beatport das als fremdes Variantenwort
        'uk' ('BP: Variante passt nicht (sp=- bp={'uk'})'). Nach dem Paket
        gehoert das Kuerzel zum Remixer, und Beatport vergleicht den Remixer
        ungerichtet. Absicht (Beatport im Ergebnis wie bisher, neu
        findbar nur Fall 1): Steht das Kuerzel bei Beatport in Klammern am
        Remixer bzw. Edit-Namen (Mix-Name oder Trackname), gilt die
        Richtungsregel (spotify_first): Kuerzel nur bei Beatport = anderer
        Remixer."""
        faelle = (
            ("Faith - DBL Remix", "dBL (UK) Remix", "Faith"),
            ("Faith - DBL Remix", "dBL (UK) Extended Remix", "Faith"),
            ("Faith - DBL Remix", "dBL [UK] Extended Remix", "Faith"),
            ("Faith - T78 & DBL Remix", "T78 & dBL (UK) Remix", "Faith"),
            ("Faith - DBL & T78 Remix", "T78 & dBL (UK) Remix", "Faith"),
            ("Faith - Rein Remix", "Rein (UK) Extended Remix", "Faith"),
            ("Faith - Rein Remix", "Rein (NL) Extended Remix", "Faith"),
            # Remix im Tracknamen statt im Mix-Namen (BP-E6-Pfad).
            ("Faith - DBL Remix", "Extended Mix", "Faith (dBL (UK) Remix)"),
        )
        for sp, mix, name in faelle:
            with self.subTest(sp=sp, mix=mix, name=name):
                log = []
                bp = BeatportSearch(log=log.append, auth=object())
                bp._search = lambda q, mix=mix, name=name: [
                    {"track_id": 1, "track_name": name, "mix_name": mix, "length_ms": 300000,
                     "artists": [{"artist_name": "X"}]}]
                bp._search_releases = lambda q: []
                self.assertIsNone(bp.find_upgrade("X", sp, 200, all_artists=["X"]))
                self.assertIn("BP: Mix passt nicht zu Spotify", log)

    def test_kuerzel_klammer_beidseitig_oder_nur_spotify_ist_fund(self):
        """Gegenprobe: Fall 1 bleibt findbar, ebenso dasselbe
        Kuerzel auf beiden Seiten (mit oder ohne Klammer bei Spotify)."""
        for sp, mix in (("Faith - Rein (NL) Remix", "Rein (NL) Extended Remix"),
                        ("Faith - Rein NL Remix", "Rein (NL) Extended Remix"),
                        ("Faith - dBL (UK) Remix", "dBL (UK) Extended Remix"),
                        ("Faith - T78 & dBL (UK) Remix", "T78 & dBL (UK) Remix"),
                        ("Faith - Rein (NL) Remix", "Rein Extended Remix")):
            with self.subTest(sp=sp, mix=mix):
                self.assertIsNotNone(_bp(sp, 200, [_bp_tr(1, mix, 300)]))

    def test_remix_status_beatport_gerichtet_auf_wunsch(self):
        """remix_status_matches nimmt fuer Beatport die Richtungsregel nur auf
        ausdruecklichen Wunsch (spotify_first=True); ohne bleibt es
        ungerichtet."""
        self.assertTrue(remix_status_matches("Faith - DBL Remix", "dBL (UK) Remix", "beatport"))
        self.assertFalse(remix_status_matches("Faith - DBL Remix", "dBL (UK) Remix", "beatport", spotify_first=True))
        self.assertTrue(remix_status_matches("Faith - dBL (UK) Remix", "dBL (UK) Remix", "beatport",
                                             spotify_first=True))


if __name__ == "__main__":
    unittest.main()
