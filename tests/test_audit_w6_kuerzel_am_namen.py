"""Audit 04.12.2026, sechste Welle, Paket kl (Teil 1): ein Laenderkuerzel
gehoert zu dem Namen, hinter dem es steht.

Anlass: nach der fuenften Welle (Paket rk) gefunden und
nachgestellt. Stehen in EINEM Credit zwei Namen, zaehlte ein
Kuerzel am falschen Namen als derselbe Credit:
artist_names_match('dbl uk & t78', 't78 uk & dbl', strict_country=True) war
True, same_version('Faith - dBL UK & T78 Remix', 'Faith - T78 UK & dBL
Remix') ebenso; der Spotify-Schritt tauschte 'Faith - dBL (UK) & T78 Remix'
gegen 'Faith - T78 (UK) & dBL Remix', Hardtunes, SoundCloud, Bandcamp und
Blackreaper nahmen den Remix als Fund. Der Fall ist gebaut, nicht
beobachtet; er widerspricht der Regel der vierten Welle ('dBL (UK)' ist nicht
'DBL').

Ursache: utils._artist_tokens_match prueft zuerst sorted(ta) == sorted(tb)
ueber alle Tokens des GANZEN Credits; das Kuerzel ist dort ein loses Token
und kann zu jedem Namen wandern. Die Kuerzel-Regel (_core_artist_tokens)
kennt nur ein Kuerzel als letztes Token des ganzen Strings.

Absicht (Regel, sicher fehlschlagend): Traegt ein Vergleich ein
Kuerzel UND mehr als einen Namen, wird namensweise verglichen
(split_artist_credit); jeder Name behaelt sein Kuerzel, die Namen muessen
sich eins zu eins zuordnen lassen, und fuer jedes Paar gilt die Kuerzel-Regel
des einzelnen Namens mit denselben Schaltern (strict_country,
spotify_first). Laesst sich ein Credit nicht sauber in Namen zerlegen, passt
er nicht. Unveraendert bleiben: Vergleiche ohne Kuerzel, Vergleiche einzelner
Namen, dieselben Namen mit demselben Kuerzel am selben Namen in anderer
Reihenfolge.
"""

import itertools
import unittest
from unittest import mock

from musicautomate.shops import blackreaper as br_mod
from musicautomate.shops.bandcamp import BandcampSearch
from musicautomate.shops.beatport import BeatportSearch
from musicautomate.shops.blackreaper import BlackreaperSearch
from musicautomate.shops.hardtunes import HardtunesSearch
from musicautomate.shops.hypeddit import HypedditSearch
from musicautomate.shops.soundcloud import SoundCloudSearch
from musicautomate.shops.spotify_search import SpotifySearch
from musicautomate.shops.utils import (
    artist_names_match, clean_base_title, extract_remix_author, remix_status_matches, same_version,
    search_base_title,
)

SCHALTER = list(itertools.product((False, True), (False, True)))  # (strict_country, spotify_first)
SHOP_MODES = ("soundcloud", "bandcamp", "hardtunes", "blackreaper")

# Kuerzel am falschen Namen: (Spotify-Remixer, Shop-Remixer) als Titel-Credit.
FALSCHER_NAME = (
    ("dBL (UK) & T78", "T78 (UK) & dBL"),
    ("dBL UK & T78", "T78 UK & dBL"),
    ("dBL (UK), T78", "T78 (UK), dBL"),
    ("dBL (UK) x T78", "T78 (UK) x dBL"),
    ("dBL (UK) and T78", "T78 (UK) and dBL"),
    ("dBL (UK) vs T78", "T78 (UK) vs dBL"),
    ("A & B (UK)", "A (UK) & B"),                  # dasselbe Kuerzel an verschiedenen Namen
    ("A (UK), B & C", "A, B (UK) & C"),            # drei Namen
    ("A (UK) & B (NL)", "A (NL) & B (UK)"),        # Kuerzel an beiden Namen, vertauscht
    ("A [UK] & B", "A & B [UK]"),                  # eckige Klammer
)

# Ohne Schalter (ungerichtet: Library, Downloader, Beatport ohne Kuerzel-Klammer)
# darf ein Kuerzel an EINEM Namen auf einer Seite fehlen ('dBL (UK)' = 'DBL').
# Bis zur siebten Welle hiess das namensweise: 'dbl uk'='dbl' und 't78'='t78
# uk' -> derselbe Credit; kein Treffer war dort nur, wo dasselbe Namenspaar
# verschiedene Kuerzel trug. Seit der siebten Welle (Paket w7kl, Teil 1) gilt
# auch ungerichtet: dasselbe Kuerzel nur auf Seite a an einem Namen und nur auf
# Seite b an einem ANDEREN Namen ist gewandert -> kein Treffer. Jedes Paar aus
# FALSCHER_NAME ist damit in jeder Stellung kein Treffer.


def _erwartet(a, b, strict, first):
    """Erwartetes Urteil fuer ein Paar aus FALSCHER_NAME: in jeder Stellung
    False (vor w7kl ungerichtet True ausser bei verschiedenen Kuerzeln am
    selben Namen)."""
    return False

# Dieselben Namen, jedes Kuerzel am selben Namen (Reihenfolge egal): passt.
RICHTIGER_NAME = (
    ("dBL (UK) & T78", "T78 & dBL (UK)"),
    ("dBL UK & T78", "T78 & dBL UK"),
    ("dBL (UK) & T78", "dBL (UK) & T78"),
    ("A (UK) & B (NL)", "B (NL) & A (UK)"),
    ("A (UK), B & C", "C, A (UK) & B"),
    ("dBL (UK) & T78", "dBL [UK] & T78"),
)


def _norm(credit):
    """Remixer-Credit so, wie ihn extract_remix_author liefert (klein,
    Klammern aufgeloest): 'dBL (UK) & T78' -> 'dbl uk & t78'."""
    return credit.lower().replace("(", "").replace(")", "").replace("[", "").replace("]", "")


# ---------------------------------------------------------------- Kern

class TestArtistNamesMatch(unittest.TestCase):

    def test_kuerzel_am_falschen_namen(self):
        """Streng und gerichtet nie ein Treffer; ungerichtet seit w7kl auch
        nicht (gewandertes Kuerzel, _erwartet)."""
        for a, b in FALSCHER_NAME:
            for x, y in ((a, b), (b, a), (_norm(a), _norm(b)), (_norm(b), _norm(a))):
                for strict, first in SCHALTER:
                    with self.subTest(a=x, b=y, strict=strict, first=first):
                        self.assertEqual(artist_names_match(x, y, strict_country=strict, spotify_first=first),
                                         _erwartet(a, b, strict, first))

    def test_fall_vertauschte_reihenfolge(self):
        self.assertFalse(artist_names_match("dbl uk & t78", "t78 uk & dbl", strict_country=True))

    def test_kuerzel_am_selben_namen_passt_wie_bisher(self):
        for a, b in RICHTIGER_NAME:
            for x, y in ((a, b), (b, a), (_norm(a), _norm(b))):
                for strict, first in SCHALTER:
                    with self.subTest(a=x, b=y, strict=strict, first=first):
                        self.assertTrue(artist_names_match(x, y, strict_country=strict, spotify_first=first))

    def test_kuerzel_regel_je_namenspaar(self):
        """Ein Kuerzel nur an EINEM Namen einer Seite folgt der Regel des
        einzelnen Namens: ungerichtet derselbe Credit, streng nicht, gerichtet
        nur, wenn das Kuerzel auf der Spotify-Seite (erstes Argument) steht."""
        for a, b in (("A & B UK", "A & B"), ("T78 & dBL (UK)", "dBL & T78")):
            with self.subTest(a=a, b=b):
                self.assertTrue(artist_names_match(a, b))
                self.assertTrue(artist_names_match(b, a))
                self.assertFalse(artist_names_match(a, b, strict_country=True))
                self.assertTrue(artist_names_match(a, b, spotify_first=True))
                self.assertFalse(artist_names_match(b, a, spotify_first=True))

    def test_namensweise_ist_nur_zusatzbedingung(self):
        """Die namensweise Pruefung nimmt nur Treffer weg, sie schafft keine
        neuen: 'dBL (UK) & T78' gegen 'T78 & dBL' war schon am Vergleichsstand
        kein Treffer (Kuerzel nicht am Ende des ganzen Strings) und bleibt es
        (Praezision vor Recall)."""
        for strict, first in SCHALTER:
            with self.subTest(strict=strict, first=first):
                self.assertFalse(artist_names_match("dBL (UK) & T78", "T78 & dBL",
                                                    strict_country=strict, spotify_first=first))

    def test_verschiedene_kuerzel_am_selben_namen(self):
        for a, b in (("A (UK) & B", "A (NL) & B"), ("dBL (UK) & T78", "T78 & dBL (NL)")):
            for strict, first in SCHALTER:
                with self.subTest(a=a, b=b, strict=strict, first=first):
                    self.assertFalse(artist_names_match(a, b, strict_country=strict, spotify_first=first))

    def test_namen_nicht_eins_zu_eins(self):
        """Mit Kuerzel auf BEIDEN Seiten: andere Zahl der Namen passt nicht
        (auch ungerichtet).
        Angepasst in der siebten Welle (Paket w7kl, Teil 2.3): 'A & B' gegen
        'A B UK' (Kuerzel nur auf einer Seite) war hier in jeder Stellung
        False festgeschrieben; seit w7kl entscheidet bei ungleicher Zahl und
        Kuerzel auf nur einer Seite der Vergleich des ganzen Credits – das
        Urteil des Stands vor der sechsten Welle: [1, 0, 0, 0] bzw. in der
        Gegenrichtung [1, 1, 0, 0] (ungerichtet, spotify_first, strict,
        beide)."""
        for a, b in (("A (UK) & B", "A (UK) & B & C"), ("A (UK) & B", "A (UK)")):
            for strict, first in SCHALTER:
                with self.subTest(a=a, b=b, strict=strict, first=first):
                    self.assertFalse(artist_names_match(a, b, strict_country=strict, spotify_first=first))
        for a, b, want in (("A & B", "A B UK", [1, 0, 0, 0]), ("A B UK", "A & B", [1, 1, 0, 0])):
            with self.subTest(a=a, b=b):
                self.assertEqual([int(artist_names_match(a, b, strict_country=s, spotify_first=f))
                                  for s, f in SCHALTER], want)

    def test_nicht_sauber_zerlegbar_passt_nicht(self):
        """Ein leerer Teil zwischen zwei Verbindern macht den Credit
        unzerlegbar; ein Name nur aus Satzzeichen ('!!!', '???') findet bei
        ungleicher Zahl der Namen kein Gegenstueck. Mit Kuerzel kein Treffer,
        auch wenn die Tokens gleich sind (derselbe
        Satzzeichen-Name auf beiden Seiten passt, TestNachtragSatzzeichenName)."""
        for a, b in (("dbl uk, , t78", "t78, dbl uk"), ("dbl uk & !!! & t78", "t78 & dbl uk"),
                     ("dBL (UK) & ???", "dBL (UK)")):
            for x, y in ((a, b), (b, a)):
                for strict, first in SCHALTER:
                    with self.subTest(a=x, b=y, strict=strict, first=first):
                        self.assertFalse(artist_names_match(x, y, strict_country=strict, spotify_first=first))


class TestUnveraendert(unittest.TestCase):
    """Derselbe Codepfad wie vorher: ohne Kuerzel und bei einzelnen Namen."""

    def test_ohne_kuerzel(self):
        for strict, first in SCHALTER:
            kw = dict(strict_country=strict, spotify_first=first)
            with self.subTest(strict=strict, first=first):
                self.assertTrue(artist_names_match("a + b", "a & b", **kw))
                self.assertTrue(artist_names_match("A & B", "B & A", **kw))
                self.assertTrue(artist_names_match("Florence and the Machine", "Florence + The Machine", **kw))
                self.assertFalse(artist_names_match("a x b", "a & b", **kw))
                self.assertFalse(artist_names_match("A & B", "A & C", **kw))
                self.assertTrue(same_version("Faith - A + B Remix", "Faith (A & B Extended Remix)",
                                             spotify_first=first, strict_country=strict))
                self.assertFalse(same_version("Faith - A x B Remix", "Faith (A & B Extended Remix)",
                                              spotify_first=first, strict_country=strict))

    def test_einzelne_namen(self):
        """'Rein (NL)' / 'Rein' / 'Rein [NL]' / 'Rein NL' in jeder Richtung und
        mit jedem Schalter wie am Vergleichsstand (dort gemessen)."""
        formen = ("Rein (NL)", "Rein", "Rein [NL]", "Rein NL")
        mit = {"Rein (NL)", "Rein [NL]", "Rein NL"}
        for a, b in itertools.product(formen, repeat=2):
            for strict, first in SCHALTER:
                if (a in mit) == (b in mit):
                    want = True
                elif strict:
                    want = False
                elif first:
                    want = a in mit      # Kuerzel nur auf der Spotify-Seite
                else:
                    want = True
                with self.subTest(a=a, b=b, strict=strict, first=first):
                    self.assertEqual(artist_names_match(a, b, strict_country=strict, spotify_first=first), want)
        self.assertFalse(artist_names_match("Rein (UK)", "Rein (NL)"))


class TestSameVersionUndRemixStatus(unittest.TestCase):

    def test_same_version_falscher_name(self):
        for a, b in FALSCHER_NAME:
            for sp, cand in ((f"Faith - {a} Remix", f"Faith ({b} Extended Remix)"),
                             (f"Faith - {a} Remix", f"Faith - {b} Remix"),
                             (f"Faith ({b} Remix)", f"Faith - {a} Extended Remix")):
                for strict, first in SCHALTER:
                    with self.subTest(sp=sp, cand=cand, strict=strict, first=first):
                        self.assertEqual(same_version(sp, cand, spotify_first=first, strict_country=strict),
                                         _erwartet(a, b, strict, first))

    def test_same_version_fall_des_haupt_editors(self):
        sp, cand = "Faith - dBL UK & T78 Remix", "Faith - T78 UK & dBL Remix"
        self.assertFalse(same_version(sp, cand, strict_country=True))
        self.assertFalse(same_version(sp, cand, spotify_first=True))
        self.assertFalse(same_version(cand, sp, spotify_first=True))

    def test_same_version_richtiger_name(self):
        for a, b in RICHTIGER_NAME:
            for strict, first in SCHALTER:
                sp, cand = f"Faith - {a} Remix", f"Faith ({b} Extended Remix)"
                with self.subTest(sp=sp, cand=cand, strict=strict, first=first):
                    self.assertTrue(same_version(sp, cand, spotify_first=first, strict_country=strict))

    def test_remix_status_matches(self):
        for a, b in FALSCHER_NAME:
            for mode in SHOP_MODES:
                # Ohne Angabe gerichtet (Shops); False = ausdruecklich ungerichtet.
                for first in (None, False, True):
                    with self.subTest(a=a, b=b, mode=mode, first=first):
                        self.assertEqual(remix_status_matches(
                            f"Faith - {a} Remix", f"X - Faith ({b} Extended Remix)", mode, spotify_first=first),
                            _erwartet(a, b, False, first is not False))
            # Beatport: ohne Angabe ungerichtet.
            for first in (None, False, True):
                with self.subTest(a=a, b=b, mode="beatport", first=first):
                    self.assertEqual(remix_status_matches(
                        f"Faith - {a} Remix", f"{b} Extended Remix", "beatport", spotify_first=first),
                        _erwartet(a, b, False, bool(first)))

    def test_remix_status_matches_richtiger_name(self):
        for a, b in RICHTIGER_NAME:
            for mode in SHOP_MODES + ("beatport",):
                page = f"{b} Extended Remix" if mode == "beatport" else f"X - Faith ({b} Extended Remix)"
                for first in (None, False, True):
                    with self.subTest(a=a, b=b, mode=mode, first=first):
                        self.assertTrue(remix_status_matches(f"Faith - {a} Remix", page, mode, spotify_first=first))


# ---------------------------------------------------------------- Shops (Attrappen)

def _ht(artist, title, h1, all_artists=None, length=223, h1_len=302):
    ht = HardtunesSearch(log=lambda *_: None)
    slug = "".join(ch if ch.isalnum() else "-" for ch in h1.lower()).strip("-")
    url = f"https://www.hardtunes.com/tunes/{slug}/9000"

    def search(q):
        ht._next_search_url = None
        return [url]

    with mock.patch.object(ht, "_search", side_effect=search), \
         mock.patch.object(ht, "_parse_page", side_effect=lambda u, q="": (h1, h1, h1_len)):
        res = ht.find_upgrade(artist, title, length, all_artists=all_artists or [artist])
    return res[1] if res else None


SC_URL = "https://soundcloud.com/someone/faith"


def _sc(artist, title, sc_title, sc_artist="Some Label", all_artists=None):
    sc = SoundCloudSearch(log=lambda *_: None)
    with mock.patch.object(sc, "_search", return_value=[SC_URL]), \
         mock.patch.object(sc, "_parse_page", return_value=(sc_title, sc_artist)), \
         mock.patch.object(sc, "_check_download", return_value=SC_URL):
        return sc.find_download(artist, title, all_artists=all_artists or [artist])


BC_URL = "https://x.bandcamp.com/track/faith"


def _bc(artist, title, bc_title, bc_artist=None, all_artists=None, length=223):
    bc = BandcampSearch(log=lambda *_: None)
    data = {"title": bc_title, "artist": bc_artist or artist, "page_artist": None, "length": 400, "mix": None}
    with mock.patch.object(bc, "_search", return_value=[BC_URL]), \
         mock.patch.object(bc, "_parse_page", return_value=data):
        return bc.find_upgrade(artist, title, length, all_artists=all_artists or [artist])


BR_URL = "https://blackreaper.nl/products/123"


def _br(artist, title, h1, all_artists=None):
    br = BlackreaperSearch(log=lambda *_: None)
    fake = mock.Mock(text=f"<html><body><h1>{h1}</h1></body></html>", status_code=200)
    fake.raise_for_status = mock.Mock()
    with mock.patch.object(br, "_search", return_value=[BR_URL]), \
         mock.patch.object(br_mod.requests, "get", return_value=fake):
        return br.find_upgrade(artist, title, 200, all_artists=all_artists or [artist])


def _item(tid, name, dur_s, artists):
    return {"id": tid, "name": name, "duration_ms": dur_s * 1000,
            "artists": [{"name": a} for a in artists],
            "external_urls": {"spotify": f"https://open.spotify.com/track/{tid}"}}


class _FakeSpotify:
    def __init__(self, items):
        self._items = items

    def search(self, q, type="track", limit=50):
        return {"tracks": {"items": self._items}}


def _sp(title, cand_title, src_artists=("X",), cand_artists=("X",)):
    sps = SpotifySearch(_FakeSpotify([_item("c1", cand_title, 300, list(cand_artists))]))
    res = sps.find_upgrade(src_artists[0], title, 200, exclude_id="src", all_artists=list(src_artists))
    return res[2] if res else None


class TestShopsRemixer(unittest.TestCase):
    """Remixer-Credit mit Kuerzel am falschen Namen: in keiner Quelle ein
    Fund bzw. Tausch; am richtigen Namen weiter ein Fund."""

    def test_falscher_name_kein_fund(self):
        for a, b in FALSCHER_NAME:
            sp = f"Faith - {a} Remix"
            shop = f"Faith ({b} Remix)"
            with self.subTest(sp=sp, shop=shop):
                self.assertIsNone(_sp(sp, f"Faith - {b} Remix"), "Spotify-Schritt")
                self.assertIsNone(_sp(sp, f"Faith ({b} Extended Remix)"), "Spotify-Schritt")
                self.assertIsNone(_ht("X", sp, f"X - {shop}"), "Hardtunes")
                self.assertIsNone(_sc("X", sp, f"X - {shop}"), "SoundCloud")
                self.assertIsNone(_bc("X", sp, shop), "Bandcamp")
                self.assertIsNone(_br("X", sp, f"X - {shop} (Extended Mix)"), "Blackreaper")

    def test_fall_spotify_schritt(self):
        self.assertIsNone(_sp("Faith - T78 (UK) & dBL Remix", "Faith - dBL (UK) & T78 Remix"))

    def test_richtiger_name_bleibt_fund(self):
        for a, b in RICHTIGER_NAME:
            sp = f"Faith - {a} Remix"
            shop = f"Faith ({b} Remix)"
            with self.subTest(sp=sp, shop=shop):
                self.assertEqual(_sp(sp, f"Faith ({b} Extended Remix)"), "c1")
                self.assertEqual(_ht("X", sp, f"X - {shop}"), 302)
                self.assertEqual(_sc("X", sp, f"X - {shop}"), SC_URL)
                self.assertEqual(_bc("X", sp, shop), (BC_URL, 400))
                self.assertEqual(_br("X", sp, f"X - {shop} (Extended Mix)"), BR_URL)


class TestShopsArtistCredit(unittest.TestCase):
    """Dieselben Paare als Artist-Credit eines Shop-Titels ('dBL (UK) & T78 -
    Faith'). Hier zerlegen die Shops den Credit schon heute selbst und
    vergleichen Name fuer Name (spotify_first) – festgeschrieben."""

    def test_falscher_name_kein_fund(self):
        srcs = ["dBL (UK)", "T78"]
        credit = "T78 (UK) & dBL"
        self.assertIsNone(_ht(srcs[0], "Faith", f"{credit} - Faith (Extended Mix)", all_artists=srcs))
        self.assertIsNone(_sc(srcs[0], "Faith", f"{credit} - Faith (Extended Mix)", all_artists=srcs))
        self.assertIsNone(_bc(srcs[0], "Faith", "Faith (Extended Mix)", bc_artist=credit, all_artists=srcs))
        self.assertIsNone(_br(srcs[0], "Faith", f"{credit} - Faith (Extended Mix)", all_artists=srcs))
        self.assertIsNone(_sp("Faith", "Faith (Extended Mix)", src_artists=srcs, cand_artists=["T78 (UK)", "dBL"]))

    def test_ein_spotify_artist_mit_zwei_namen(self):
        """Spotify fuehrt das Duo als EINEN Artist 'dBL (UK) & T78'."""
        srcs = ["dBL (UK) & T78"]
        credit = "T78 (UK) & dBL"
        self.assertIsNone(_ht(srcs[0], "Faith", f"{credit} - Faith (Extended Mix)"))
        self.assertIsNone(_sc(srcs[0], "Faith", f"{credit} - Faith (Extended Mix)"))
        self.assertIsNone(_bc(srcs[0], "Faith", "Faith (Extended Mix)", bc_artist=credit))
        self.assertIsNone(_br(srcs[0], "Faith", f"{credit} - Faith (Extended Mix)"))
        self.assertIsNone(_sp("Faith", "Faith (Extended Mix)", src_artists=srcs, cand_artists=[credit]))

    def test_richtiger_name_bleibt_fund(self):
        srcs = ["dBL (UK)", "T78"]
        credit = "dBL (UK) & T78"
        self.assertEqual(_ht(srcs[0], "Faith", f"{credit} - Faith (Extended Mix)", all_artists=srcs), 302)
        self.assertEqual(_br(srcs[0], "Faith", f"{credit} - Faith (Extended Mix)", all_artists=srcs), BR_URL)
        self.assertEqual(_bc(srcs[0], "Faith", "Faith (Extended Mix)", bc_artist=credit, all_artists=srcs),
                         (BC_URL, 400))
        self.assertEqual(_sp("Faith", "Faith (Extended Mix)", src_artists=srcs, cand_artists=srcs), "c1")
        self.assertEqual(_sp("Faith", "Faith (Extended Mix)", src_artists=["dBL (UK) & T78"],
                             cand_artists=["dBL (UK) & T78"]), "c1")


# ---------------------------------------------------------------- Beatport

class TestBeatport(unittest.TestCase):
    """Beatport (an beatport.py wird nichts geaendert): Verhalten mit dem
    Kern festgeschrieben."""

    def _bp(self, sp_title, mix, name="Faith"):
        log = []
        bp = BeatportSearch(log=log.append, auth=object())
        bp._search = lambda q: [{"track_id": 1, "track_name": name, "mix_name": mix, "length_ms": 300000,
                                 "artists": [{"artist_name": "X"}]}]
        bp._search_releases = lambda q: []
        return bp.find_upgrade("X", sp_title, 200, all_artists=["X"]), log

    def test_falscher_name_kein_fund(self):
        """Steht ein Kuerzel bei Beatport in Klammern am Remixer, vergleicht
        Beatport gerichtet: mit dem Kern ist der Remix am falschen
        Namen kein Fund mehr (am Vergleichsstand war er einer)."""
        for a, b in FALSCHER_NAME:
            if "(" not in b and "[" not in b:
                continue
            for mix, name in ((f"{b} Extended Remix", "Faith"), ("Extended Mix", f"Faith ({b} Remix)")):
                with self.subTest(a=a, mix=mix, name=name):
                    res, log = self._bp(f"Faith - {a} Remix", mix, name)
                    self.assertIsNone(res, log)
                    self.assertIn("BP: Mix passt nicht zu Spotify", log)

    def test_kuerzel_ohne_klammer_ungerichtet_wie_bisher(self):
        """Ohne Klammer vergleicht Beatport ungerichtet (so seit der
        fuenften Welle); je Namenspaar darf das Kuerzel auf einer Seite fehlen
        ('dbl uk'='dbl', 't78'='t78 uk').
        Alte Erwartung (sechste Welle, als Grenze festgeschrieben): 'dBL UK &
        T78' gegen 'T78 UK & dBL' bleibt dort ein Fund.
        Neue Erwartung (siebte Welle, Paket w7kl, Teil 1; Anlass: diese
        Grenze): dasselbe Kuerzel an verschiedenen Namen ist gewandert – kein
        Fund, auch ungerichtet; der Kern regelt es, beatport.py bleibt
        unveraendert. Das Kuerzel am selben Namen bleibt ein Fund."""
        for mix, name in (("T78 UK & dBL Extended Remix", "Faith"), ("Extended Mix", "Faith (T78 UK & dBL Remix)")):
            with self.subTest(mix=mix, name=name):
                res, log = self._bp("Faith - dBL UK & T78 Remix", mix, name)
                self.assertIsNone(res, log)
                self.assertIn("BP: Mix passt nicht zu Spotify", log)
        res, log = self._bp("Faith - dBL UK & T78 Remix", "T78 & dBL UK Extended Remix")
        self.assertIsNotNone(res, log)

    def test_richtiger_name_bleibt_fund(self):
        for a, b in RICHTIGER_NAME:
            with self.subTest(a=a, b=b):
                res, log = self._bp(f"Faith - {a} Remix", f"{b} Extended Remix")
                self.assertIsNotNone(res, log)


# ---------------------------------------------------------------- README Zeile 78

HY_URL = "https://hypeddit.com/x/faith"


def _hy(title, gate_title):
    h = HypedditSearch(log=lambda *_: None, spotify_len=223)
    gate = {"artist": "X", "title": gate_title, "duration": 306, "hypeddit_url": HY_URL}
    with mock.patch.object(h, "search", return_value=[gate]):
        return h.find_track_url("X", title, all_artists=["X"])


def _bp_mix(sp_title, mix, name="Faith"):
    bp = BeatportSearch(log=lambda _m: None, auth=object())
    bp._search = lambda q: [{"track_id": 1, "track_name": name, "mix_name": mix, "length_ms": 300000,
                             "artists": [{"artist_name": "X"}]}]
    bp._search_releases = lambda q: []
    return bp.find_upgrade("X", sp_title, 200, all_artists=["X"])


class TestReadmeZeile78(unittest.TestCase):
    """Jedes Beispiel der README-Zeile zu Remixern (Punkt 'Remixers are
    compared as whole names') ueber die echte Suchfunktion der genannten
    Quelle (fuenfte Welle: der
    Halbsatz galt nicht fuer Hypeddit; Beatport wertet die Kuerzel-Klammer
    auch im Tracknamen)."""

    def test_zerlegung(self):
        self.assertEqual(extract_remix_author("Faith - Rein (NL) Remix"), "rein nl")
        self.assertEqual(clean_base_title("Faith - Rein (NL) Remix"), "faith")
        self.assertEqual(search_base_title("Faith - Rein (NL) Remix"), "faith")
        self.assertEqual(extract_remix_author("Faith (dBL (UK) Remix)"), extract_remix_author("Faith (dBL UK Remix)"))

    def test_vier_shops(self):
        sp_dbl, sp_rein = "Faith - DBL Remix", "Faith - Rein (NL) Remix"
        self.assertIsNone(_sc("X", sp_dbl, "X - Faith (dBL (UK) Remix)"))
        self.assertIsNone(_bc("X", sp_dbl, "Faith (dBL (UK) Remix)"))
        self.assertIsNone(_ht("X", sp_dbl, "X - Faith (dBL (UK) Remix)"))
        self.assertIsNone(_br("X", sp_dbl, "X - Faith (dBL (UK) Remix) (Extended Mix)"))
        self.assertEqual(_sc("X", sp_rein, "X - Faith (Rein Remix)"), SC_URL)
        self.assertEqual(_bc("X", sp_rein, "Faith (Rein Remix)"), (BC_URL, 400))
        self.assertEqual(_ht("X", sp_rein, "X - Faith (Rein Remix)"), 302)
        self.assertEqual(_br("X", sp_rein, "X - Faith (Rein Remix) (Extended Mix)"), BR_URL)

    def test_hypeddit_exakter_titel(self):
        sp = "Faith - Rein (NL) Remix"
        self.assertIsNone(_hy(sp, "Faith (Rein Remix)"))
        self.assertEqual(_hy(sp, "Faith (Rein NL Remix)"), HY_URL)
        self.assertEqual(_hy(sp, "Faith (Rein (NL) Remix)"), HY_URL)
        self.assertIsNone(_hy("Faith - DBL Remix", "Faith (dBL (UK) Remix)"))

    def test_spotify_schritt(self):
        self.assertIsNone(_sp("Faith - dBL UK Remix", "Faith - DBL Extended Remix"))
        self.assertIsNone(_sp("Faith - DBL Remix", "Faith - dBL UK Extended Remix"))

    def test_beatport(self):
        self.assertIsNone(_bp_mix("Faith - DBL Remix", "dBL (UK) Remix"))
        self.assertIsNone(_bp_mix("Faith - DBL Remix", "Extended Mix", name="Faith (dBL (UK) Remix)"))
        self.assertIsNotNone(_bp_mix("Faith - DBL Remix", "dBL UK Remix"))

    def test_mehrere_remixer(self):
        sp = "Faith - dBL (UK) & T78 Remix"
        for shop, want in (("Faith (T78 (UK) & dBL Remix)", False), ("Faith (T78 & dBL (UK) Remix)", True)):
            with self.subTest(shop=shop):
                self.assertEqual(_sc("X", sp, f"X - {shop}") is not None, want)
                self.assertEqual(_bc("X", sp, shop) is not None, want)
                self.assertEqual(_ht("X", sp, f"X - {shop}") is not None, want)
                self.assertEqual(_br("X", sp, f"X - {shop} (Extended Mix)") is not None, want)
                self.assertEqual(_sp(sp, shop.replace(" Remix)", " Extended Remix)")) is not None, want)
                self.assertEqual(_bp_mix(sp, shop[len("Faith ("):-1].replace(" Remix", " Extended Remix"))
                                 is not None, want)
        # Hypeddit vergleicht den exakten Titel: nur dieselbe Schreibweise.
        self.assertIsNone(_hy(sp, "Faith (T78 (UK) & dBL Remix)"))
        self.assertIsNone(_hy(sp, "Faith (T78 & dBL (UK) Remix)"))
        self.assertEqual(_hy(sp, "Faith (dBL (UK) & T78 Remix)"), HY_URL)


# ---------------------------------------------------------------- Nachtraege zu Paket kl

def _hy_artist(sp_artist, gate_artist, title="Faith", gate_title="Faith"):
    """Hypeddit mit dem Artist-Credit des Gates (Attrappe search)."""
    h = HypedditSearch(log=lambda *_: None, spotify_len=223)
    gate = {"artist": gate_artist, "title": gate_title, "duration": 306, "hypeddit_url": HY_URL}
    with mock.patch.object(h, "search", return_value=[gate]):
        return h.find_track_url(sp_artist, title, all_artists=[sp_artist])


# Trenner, die split_artist_credit nicht zerlegt:
# mit ihnen kam das Kuerzel am falschen Namen in allen Quellen durch.
WEITERE_TRENNER = (" / ", " b2b ", " B2B ", " + ", "+", "&", " meets ", " pres. ", " presents ")

# Dieselben Namen, dasselbe Kuerzel am selben Namen, nur anders verbunden oder
# geschrieben: am Vergleichsstand in
# allen vier Schalter-Stellungen True, nach der ersten Fassung von kl False.
ANDERER_VERBINDER = (
    ("Florence + The Machine (UK)", "Florence and the Machine (UK)"),
    ("Rein (NL) & The Machine", "Rein (NL) + The Machine"),
    ("Chase & Status (UK)", "Chase&Status (UK)"),
    ("Earth, Wind & Fire (US)", "Earth Wind and Fire (US)"),
    ("Earth, Wind & Fire (US)", "Earth Wind & Fire (US)"),
    ("Above & Beyond (UK)", "Above Beyond (UK)"),
    ("Rein (NL)", "Rein (NL),"),
    ("A + B (UK)", "A & B (UK)"),
    ("A&B (UK)", "A & B (UK)"),
    ("dBL (UK)&T78", "dBL (UK) & T78"),
    ("dBL (UK) + T78", "dBL (UK) & T78"),
    ("A/B (UK)", "A & B (UK)"),
    ("Microvibez & Rein (NL)", "Microvibez + Rein (NL)"),
    ("Rein (NL) & Black Mode", "Rein (NL)&Black Mode"),
    ("Krl Mx & FLUID", "Krl Mx + FLUID"),
)


class TestNachtragTrenner(unittest.TestCase):
    """Anlass – ' / ', 'b2b', '+', 'meets', 'pres.' und '&'/'+'
    ohne Leerzeichen liessen das Kuerzel am falschen Namen in allen sechs
    Quellen und bei Hypeddit (Artist-Credit) durch. Ursache: die namensweise
    Pruefung zerlegte nur mit _ARTIST_CREDIT_SPLIT_RE, der Credit blieb EIN
    Name, und der Vergleich ueber den ganzen String nahm das Kuerzel als
    loses Token. Absicht: diese Verbinder zerlegen NUR fuer die namensweise
    Pruefung (split_artist_credit bleibt; 'AC/DC' ohne Leerzeichen ist ein
    Name)."""

    def test_kern(self):
        for sep in WEITERE_TRENNER:
            a, b = f"dBL (UK){sep}T78", f"T78 (UK){sep}dBL"
            for x, y in ((a, b), (b, a)):
                for strict, first in SCHALTER:
                    with self.subTest(a=x, b=y, strict=strict, first=first):
                        # Wie FALSCHER_NAME: in keiner Stellung (vor w7kl
                        # ungerichtet True, Teil 1 der siebten Welle).
                        self.assertFalse(artist_names_match(x, y, strict_country=strict, spotify_first=first))
                        self.assertFalse(same_version(f"Faith - {x} Remix", f"Faith ({y} Extended Remix)",
                                                      spotify_first=True, strict_country=strict))

    def test_shops(self):
        for sep in WEITERE_TRENNER:
            a, b = f"dBL (UK){sep}T78", f"T78 (UK){sep}dBL"
            sp, shop = f"Faith - {a} Remix", f"Faith ({b} Remix)"
            with self.subTest(sp=sp, shop=shop):
                self.assertIsNone(_sp(sp, f"Faith ({b} Extended Remix)"), "Spotify-Schritt")
                self.assertIsNone(_ht("X", sp, f"X - {shop}"), "Hardtunes")
                self.assertIsNone(_sc("X", sp, f"X - {shop}"), "SoundCloud")
                self.assertIsNone(_bc("X", sp, shop), "Bandcamp")
                self.assertIsNone(_br("X", sp, f"X - {shop} (Extended Mix)"), "Blackreaper")
                self.assertIsNone(_bp_mix(sp, f"{b} Extended Remix"), "Beatport")

    def test_shops_richtiger_name_bleibt_fund(self):
        for sep in WEITERE_TRENNER:
            a, b = f"dBL (UK){sep}T78", f"T78{sep}dBL (UK)"
            sp, shop = f"Faith - {a} Remix", f"Faith ({b} Remix)"
            with self.subTest(sp=sp, shop=shop):
                self.assertEqual(_sp(sp, f"Faith ({b} Extended Remix)"), "c1")
                self.assertEqual(_ht("X", sp, f"X - {shop}"), 302)
                self.assertEqual(_sc("X", sp, f"X - {shop}"), SC_URL)
                self.assertEqual(_bc("X", sp, shop), (BC_URL, 400))
                self.assertEqual(_br("X", sp, f"X - {shop} (Extended Mix)"), BR_URL)
                self.assertIsNotNone(_bp_mix(sp, f"{b} Extended Remix"))

    def test_hypeddit_artist_credit(self):
        for sep in (" / ", " b2b ", " + ", " & "):
            with self.subTest(sep=sep):
                self.assertIsNone(_hy_artist(f"dBL (UK){sep}T78", f"T78 (UK){sep}dBL"))
                self.assertEqual(_hy_artist(f"dBL (UK){sep}T78", f"dBL (UK){sep}T78"), HY_URL)

    def test_ac_dc_bleibt_ein_name(self):
        from musicautomate.shops.utils import split_artist_credit
        self.assertEqual(split_artist_credit("AC/DC"), ["AC/DC"])
        self.assertEqual(split_artist_credit("dBL (UK) / T78"), ["dBL (UK) / T78"])
        for strict, first in SCHALTER:
            self.assertTrue(artist_names_match("AC/DC (AU)", "AC/DC (AU)", strict_country=strict, spotify_first=first))


class TestNachtragVerbinder(unittest.TestCase):
    """Anlass – dieselben Namen mit demselben Kuerzel
    am selben Namen passten nicht mehr, wenn die Verbinder verschieden
    geschrieben waren ('+' gegen '&', '&' ohne Leerzeichen, '/') oder ein Name
    selbst einen Verbinder traegt ('Above & Beyond (UK)' gegen 'Above Beyond
    (UK)'). Ursache: ungleiche Zahl der Namen fuehrte sofort zu False.
    Absicht: '+'/'&' immer trennen; bleibt die Zahl ungleich, zaehlen die
    Kuerzel: jedes Kuerzel einer Seite steht hinter demselben Namen (oder
    einem Namen, der damit endet) auf der anderen Seite, eins zu eins."""

    def test_kern(self):
        for a, b in ANDERER_VERBINDER:
            for x, y in ((a, b), (b, a)):
                for strict, first in SCHALTER:
                    with self.subTest(a=x, b=y, strict=strict, first=first):
                        self.assertTrue(artist_names_match(x, y, strict_country=strict, spotify_first=first))

    def test_same_version_und_corroborate(self):
        for kw in ({}, {"spotify_first": True}, {"strict_country": True}):
            with self.subTest(kw=kw):
                self.assertTrue(same_version("Faith - Microvibez & Rein (NL) Remix",
                                             "Faith (Microvibez + Rein (NL) Remix)", **kw))
        from musicautomate.shops.utils import artists_corroborate
        self.assertTrue(artists_corroborate(["Microvibez + Rein (NL)"], ["Microvibez & Rein (NL)"]))
        self.assertTrue(artists_corroborate(["Microvibez + Rein (NL)"], ["Microvibez & Rein (NL)"],
                                            strict_country=True))

    def test_shops(self):
        for a, b in (("dBL (UK) + T78", "dBL (UK) & T78"), ("Chase & Status (UK)", "Chase&Status (UK)"),
                     ("Earth, Wind & Fire (US)", "Earth Wind & Fire (US)")):
            sp, shop = f"Faith - {a} Remix", f"Faith ({b} Remix)"
            with self.subTest(sp=sp, shop=shop):
                self.assertEqual(_sp(sp, f"Faith ({b} Extended Remix)"), "c1")
                self.assertEqual(_ht("X", sp, f"X - {shop}"), 302)
                self.assertEqual(_sc("X", sp, f"X - {shop}"), SC_URL)
                self.assertEqual(_bc("X", sp, shop), (BC_URL, 400))
                self.assertEqual(_br("X", sp, f"X - {shop} (Extended Mix)"), BR_URL)
                self.assertIsNotNone(_bp_mix(sp, f"{b} Extended Remix"))

    def test_ungleiche_zahl_kuerzel_am_anderen_namen(self):
        """Gegenprobe: auch bei ungleicher Zahl der Namen kein Treffer, wenn
        ein Kuerzel hinter einem anderen Namen steht.
        Angepasst in der siebten Welle (Paket w7kl, Teil 2.3): 'A & B (UK)'
        gegen 'A B' (Kuerzel nur auf EINER Seite) war hier in jeder Stellung
        False festgeschrieben; seit w7kl entscheidet dort der Vergleich des
        ganzen Credits – das Urteil des Stands vor der sechsten Welle:
        [1, 1, 0, 0] bzw. in der Gegenrichtung [1, 0, 0, 0] (ungerichtet,
        spotify_first, strict, beide)."""
        for a, b in (("A (UK), B & C", "A B (UK) & C"), ("dBL (UK) & T78", "T78 (UK) dBL"),
                     ("Earth (US), Wind & Fire", "Earth Wind and Fire (US)"),
                     ("Above (UK) & Beyond", "Above Beyond (UK)")):
            for x, y in ((a, b), (b, a)):
                for strict, first in SCHALTER:
                    with self.subTest(a=x, b=y, strict=strict, first=first):
                        self.assertFalse(artist_names_match(x, y, strict_country=strict, spotify_first=first))
        for a, b, want in (("A & B (UK)", "A B", [1, 1, 0, 0]), ("A B", "A & B (UK)", [1, 0, 0, 0])):
            with self.subTest(a=a, b=b):
                self.assertEqual([int(artist_names_match(a, b, strict_country=s, spotify_first=f))
                                  for s, f in SCHALTER], want)


class TestNachtragSatzzeichenName(unittest.TestCase):
    """kl/KL-R2: Anlass – '!!! & Rein (NL)' passte nicht einmal zu sich selbst
    (die Band '!!!' wird seit kern2 B11 unterstuetzt). Ursache: ein Teil ohne
    Artist-Tokens galt als 'nicht sauber zerlegt'. Absicht: ein Name nur aus
    Satzzeichen ist ein Name; das Paar laeuft ueber den Rohnamen-Vergleich des
    einzelnen Namens. Unsauber bleibt ein leerer Teil."""

    def test_identisch(self):
        for a in ("!!! & Rein (NL)", "A (UK) & !!!"):
            for strict, first in SCHALTER:
                with self.subTest(a=a, strict=strict, first=first):
                    self.assertTrue(artist_names_match(a, a, strict_country=strict, spotify_first=first))
        self.assertTrue(same_version("Faith - !!! & Rein (NL) Remix", "Faith (!!! & Rein (NL) Extended Remix)",
                                     spotify_first=True))

    def test_anderer_satzzeichen_name(self):
        for strict, first in SCHALTER:
            self.assertFalse(artist_names_match("!!! & Rein (NL)", "??? & Rein (NL)",
                                                strict_country=strict, spotify_first=first))


class TestNachtragAufwand(unittest.TestCase):
    """kl/KL-R3 und kl/KL-R4: Anlass – die Eins-zu-eins-Zuordnung war eine
    Rueckverfolgung ohne Gedaechtnis (10 Namen: rund 8 s fuer einen
    Vergleich), und auch Credits ohne Kuerzel wurden zerlegt (rund 2,5-mal
    langsamer). Absicht: Zuordnung als bipartites Matching (polynomiell);
    ohne Kuerzel-Token im ganzen Vergleich wird nichts zerlegt."""

    def test_viele_gleiche_namen(self):
        import time
        k = 10
        a = ", ".join(["X"] * k + ["Y UK"])
        b = ", ".join(["X UK"] + ["X"] * (k - 1) + ["Y"])
        start = time.perf_counter()
        self.assertFalse(artist_names_match(a, b, strict_country=True))
        self.assertTrue(artist_names_match(a, ", ".join(["Y UK"] + ["X"] * k), strict_country=True))
        self.assertLess(time.perf_counter() - start, 1.0)

    def test_ohne_kuerzel_keine_zerlegung(self):
        from musicautomate.shops import utils
        with mock.patch.object(utils, "_credit_names", side_effect=AssertionError("zerlegt")):
            self.assertTrue(artist_names_match("Lil Texas & Gezellige Uptempo", "Gezellige Uptempo & Lil Texas",
                                               spotify_first=True))
            self.assertFalse(artist_names_match("A & B", "A & C"))


if __name__ == "__main__":
    unittest.main()
