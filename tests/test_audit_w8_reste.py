"""Audit 04.12.2026, achte Welle, Paket w8: Reste der siebten Welle im
zusammengefuehrten Stand (Teile 1 bis 3; Teil 4 in
test_audit_w8_dj_im_credit.py).

Teil 1 – nacktes Laenderkuerzel hinter mehrfachem Leerraum.
Anlass (nach Paket w7kl), nachgemessen:
'Velo  NL & Tarn' gegen 'Tarn NL & Velo'
(zwei Leerzeichen, Tab, Zeilenumbruch, auch 'dBL  UK & T78') war in ALLEN vier
Stellungen derselbe Credit, mit einem Leerzeichen in keiner. Ebenso doppeltes
geschuetztes oder schmales Leerzeichen und ein Kuerzel am Credit-Ende ('Tarn &
Velo  NL' gegen 'Velo & Tarn NL').
Ursache: _CODE_JOIN kennt seit dem Nachtrag der siebten Welle Tab,
Zeilenumbruch und doppelten Leerraum als Verbinder; der Lookahead schliesst
nur eine Kuerzel-KLAMMER aus. Das nackte Kuerzel wurde ein eigener "Name", die
Namenszahl ungleich, und die Kuerzel-Pruefung entfiel.
Absicht: Leerraum jeder Art und Laenge zwischen einem Namen und SEINEM
Kuerzel trennt nicht – jedes Urteil ist dasselbe wie mit einem Leerzeichen.
Zwischen zwei NAMEN trennt doppelter Leerraum weiter
(TestVerbinderGegenprobe bleibt unveraendert gruen).

Teil 2 (Code-Anteil) – hinter einer Kuerzel-Klammer endet der Remixer-Name
auch vor Leerraum.
Anlass: Messung beim Berichtigen von README Zeile 78 ("behind a code in
brackets the name ends, whatever follows"): 'Faith - dBL (UK)  T78 Remix'
(zwei Leerzeichen, Tab, Zeilenumbruch) fand 'Faith (dBL  T78 (UK) Remix)' und
'Faith (T78 (UK)  dBL Remix)' in allen sieben Wegen.
Ursache: _remixer_country_codes setzt die Namensgrenze ' / ' nur, wenn hinter
der Klammer KEIN Verbinder folgt, und zaehlte den Leerraum-Verbinder mit; die
Remixer-Erkennung fasst Leerraum aber zu einem Leerzeichen zusammen – die
Grenze ging verloren.
Absicht: hinter einer Kuerzel-Klammer endet der Remixer-Name auch dann, wenn
nur Leerraum folgt.

Teil 3 – Grenze des gemeinsamen Fassungs-Anhangs (README Zeile 74, keine
Codeaenderung).
Anlass (nach Paket w7kz): README versprach "in front of a
version tag both titles carry"; ein Name vor 'Edit'/'Version' und 'Sped Up'
zaehlen nicht als Anhang ('Plan A Festival Edit' / 'Plan Festival Edit' 94,7,
in allen sechs Wegen ein Fund). Entscheidung: der Code
bleibt; hier wird die Grenze festgeschrieben.
"""

import re
import unittest

from rapidfuzz import fuzz

from musicautomate.shops.utils import _credit_names, artist_names_match, extract_remix_author, same_version
from tests.test_audit_w6_kuerzel_am_namen import (
    BC_URL, BR_URL, HY_URL, SC_URL, SCHALTER, _bc, _bp_mix, _br, _ht, _hy_artist, _sc, _sp,
)
from tests.test_audit_w7_artikel_am_ende import _bc_findet, _bp_findet, base, ratio
from tests.test_audit_w6_kern_zahl import _br_findet, _gd_findet, _ht_findet, _sc_findet
from tests.test_audit_w7_kuerzel_reste import GEWANDERT, _gewandert_paare, _p1_richtig, _p3_gewandert, _richtige_paare

# Leerraum, den \s trifft: zwei Leerzeichen, Tab, Zeilenumbruch, doppeltes
# geschuetztes (U+00A0) und schmales Leerzeichen (U+2009), gemischt.
LEERRAUM = ("  ", "\t", "\n", "\r\n", " \t", "  ", "  ", "   ", "   ")

# Kuerzel an verschiedenen Namen.
GEWANDERT_LEER = (
    ("Velo  NL & Tarn", "Tarn NL & Velo"),
    ("Velo\tNL & Tarn", "Tarn NL & Velo"),
    ("Velo\nNL & Tarn", "Tarn NL & Velo"),
    ("dBL  UK & T78", "T78 UK & dBL"),
    ("Velo  NL, Tarn", "Tarn NL, Velo"),
    ("Velo  NL & Tarn", "Tarn NL & Velo"),
    ("Velo  NL & Tarn", "Tarn NL & Velo"),
    ("Velo   NL & Tarn", "Tarn NL & Velo"),
    ("Tarn & Velo  NL", "Velo & Tarn NL"),       # Kuerzel am Credit-Ende
    ("Tarn & Velo\tNL", "Velo & Tarn NL"),
    ("Velo  nl & Tarn", "Tarn nl & Velo"),       # klein (Remixer, Library)
    ("Mio  NL/Kai", "Kai NL/Mio"),               # '/' hinter dem Kuerzel
    ("Velo  NL  Tarn", "Tarn NL  Velo"),         # Leerraum auch als Verbinder
)

# Dasselbe Kuerzel am selben Namen: bleibt in jeder Stellung derselbe Credit.
RICHTIG_LEER = (
    ("Velo  NL & Tarn", "Tarn & Velo NL"),
    ("Velo  NL & Tarn", "Velo NL & Tarn"),
    ("Tarn & Velo  NL", "Tarn & Velo NL"),
    ("Velo\tNL & Tarn", "Tarn & Velo  NL"),
    ("Mio  NL/Kai", "Kai/Mio NL"),
    ("Velo  NL  Tarn", "Tarn  Velo NL"),
)


def _urteil(a, b):
    return [int(artist_names_match(a, b, strict_country=s, spotify_first=f)) for s, f in SCHALTER]


def _mit_leerraum(text, ws):
    """Das Leerzeichen vor jedem nackten Kuerzel durch ws ersetzen."""
    return re.sub(r" (?=(?:NL|UK|nl|uk)(?![\w(]))", ws, text)


class TestTeil1Kern(unittest.TestCase):

    def test_gewandert_in_keiner_stellung(self):
        for a, b in GEWANDERT_LEER:
            for x, y in ((a, b), (b, a)):
                with self.subTest(a=x, b=y):
                    self.assertEqual(_urteil(x, y), [0, 0, 0, 0])

    def test_richtig_in_jeder_stellung(self):
        for a, b in RICHTIG_LEER:
            for x, y in ((a, b), (b, a)):
                with self.subTest(a=x, b=y):
                    self.assertEqual(_urteil(x, y), [1, 1, 1, 1])

    def test_mit_klammer_wie_bisher(self):
        self.assertEqual(_urteil("Velo  (NL) & Tarn", "Tarn (NL) & Velo"), [0, 0, 0, 0])
        self.assertEqual(_urteil("Velo  (NL) & Tarn", "Tarn & Velo (NL)"), [1, 1, 1, 1])

    def test_urteil_wie_mit_einem_leerzeichen(self):
        """Jedes Paar der siebten Welle (gewandert und richtig, nacktes
        Kuerzel): mit Leerraum vor dem Kuerzel dasselbe Urteil wie mit einem
        Leerzeichen, in allen Stellungen und beiden Richtungen."""
        pairs = (list(GEWANDERT) + list(_gewandert_paare()) + list(_richtige_paare())
                 + list(_p1_richtig((" & ", ", ", " x "))) + list(_p3_gewandert((" & ", ", ", " x ")))
                 + [("dBL UK & T78", "T78 & dBL UK"), ("dBL UK & T78", "dBL & T78"), ("A UK & B UK", "B UK & A")])
        for a, b in pairs:
            for ws in LEERRAUM:
                xa, xb = _mit_leerraum(a, ws), _mit_leerraum(b, ws)
                if (xa, xb) == (a, b):
                    continue
                for x, y, ox, oy in ((xa, b, a, b), (a, xb, a, b), (xa, xb, a, b), (b, xa, b, a)):
                    with self.subTest(a=x, b=y, ws=ws):
                        self.assertEqual(_urteil(x, y), _urteil(ox, oy))

    def test_zerlegung(self):
        for ws in LEERRAUM:
            with self.subTest(ws=ws):
                self.assertEqual(len(_credit_names(f"Velo{ws}NL & Tarn")[0]), 2)
                self.assertEqual(len(_credit_names(f"Tarn & Velo{ws}NL")[0]), 2)
                # Zwischen zwei Namen trennt der Leerraum weiter.
                self.assertEqual(len(_credit_names(f"Velo NL{ws}Tarn")[0]), 2 if ws != " " else 1)

    def test_same_version(self):
        for a, b in (("Velo  NL & Tarn", "Tarn NL & Velo"), ("Tarn & Velo  NL", "Velo & Tarn NL")):
            for strict, first in SCHALTER:
                with self.subTest(a=a, strict=strict, first=first):
                    self.assertFalse(same_version(f"Faith - {a} Remix", f"Faith ({b} Extended Remix)",
                                                  spotify_first=first, strict_country=strict))


class TestTeil1Shops(unittest.TestCase):
    """Ueber die echten Suchfunktionen (Attrappen wie in der sechsten Welle)."""

    def test_artist_credit_gewandert_kein_fund(self):
        for a, b in GEWANDERT_LEER:
            for x, y in ((a, b), (b, a)):
                with self.subTest(sp_artist=x, credit=y):
                    self.assertIsNone(_sp("Faith", "Faith (Extended Mix)", src_artists=[x], cand_artists=[y]),
                                      "Spotify-Schritt")
                    self.assertIsNone(_sc(x, "Faith", f"{y} - Faith (Extended Mix)"), "SoundCloud")
                    self.assertIsNone(_sc(x, "Faith", "Faith (Extended Mix)", sc_artist=y), "SoundCloud Uploader")
                    self.assertIsNone(_hy_artist(x, y), "Hypeddit")
                    self.assertIsNone(_bc(x, "Faith", "Faith (Extended Mix)", bc_artist=y), "Bandcamp")
                    self.assertIsNone(_ht(x, "Faith", f"{y} - Faith (Extended Mix)"), "Hardtunes")
                    self.assertIsNone(_br(x, "Faith", f"{y} - Faith (Extended Mix)"), "Blackreaper")

    def test_artist_credit_richtig_bleibt_fund(self):
        for a, b in (("Velo  NL & Tarn", "Tarn & Velo NL"), ("Tarn & Velo  NL", "Velo NL & Tarn")):
            for x, y in ((a, b), (b, a)):
                with self.subTest(sp_artist=x, credit=y):
                    self.assertEqual(_sp("Faith", "Faith (Extended Mix)", src_artists=[x], cand_artists=[y]), "c1")
                    self.assertEqual(_sc(x, "Faith", "Faith (Extended Mix)", sc_artist=y), SC_URL)
                    self.assertEqual(_hy_artist(x, y), HY_URL)
        # Dieselbe Schreibweise in den Quellen, die den Credit zerlegen.
        a = "Velo  NL & Tarn"
        self.assertEqual(_bc(a, "Faith", "Faith (Extended Mix)", bc_artist=a), (BC_URL, 400))
        self.assertEqual(_ht(a, "Faith", f"{a} - Faith (Extended Mix)"), 302)
        self.assertEqual(_br(a, "Faith", f"{a} - Faith (Extended Mix)"), BR_URL)

    def test_remixer(self):
        """Als Remixer tilgt die Titel-Analyse den Leerraum: kein Leck,
        festgeschrieben fuer alle Wege."""
        for a, b, fund in (("Velo  NL & Tarn", "Tarn NL & Velo", False), ("Tarn & Velo  NL", "Velo & Tarn NL", False),
                           ("Velo  NL & Tarn", "Tarn & Velo NL", True)):
            for x, y in ((a, b), (b, a)):
                sp, shop = f"Faith - {x} Remix", f"Faith ({y} Remix)"
                got = {
                    "Spotify-Schritt": _sp(sp, f"Faith ({y} Extended Remix)"),
                    "SoundCloud": _sc("X", sp, f"X - {shop}"),
                    "Hardtunes": _ht("X", sp, f"X - {shop}"),
                    "Bandcamp": _bc("X", sp, shop),
                    "Blackreaper": _br("X", sp, f"X - {shop} (Extended Mix)"),
                    "Beatport Mix-Name": _bp_mix(sp, f"{y} Extended Remix"),
                    "Beatport Trackname": _bp_mix(sp, "Extended Mix", name=shop),
                }
                for quelle, res in got.items():
                    with self.subTest(sp=sp, shop=shop, quelle=quelle):
                        self.assertEqual(res is not None, fund)


class TestTeil2RemixerKlammerVorLeerraum(unittest.TestCase):

    def test_namensende(self):
        for ws in ("  ", "\t", "\n"):
            with self.subTest(ws=ws):
                self.assertEqual(extract_remix_author(f"Faith - dBL (UK){ws}T78 Remix"), "dbl uk / t78")
        self.assertEqual(extract_remix_author("Faith - Rein (NL)  Remix"), "rein nl")
        self.assertEqual(extract_remix_author("Faith - Rein (NL)  Extended Remix"), "rein nl")

    def test_falscher_name_kein_fund_richtiger_fund(self):
        for ws in ("  ", "\t", "\n"):
            a = f"dBL (UK){ws}T78"
            sp = f"Faith - {a} Remix"
            for b, fund in ((a, True), (f"T78{ws}dBL (UK)", True), (f"T78 (UK){ws}dBL", False),
                            (f"dBL{ws}T78 (UK)", False)):
                shop = f"Faith ({b} Remix)"
                got = {
                    "Spotify-Schritt": _sp(sp, f"Faith ({b} Extended Remix)"),
                    "SoundCloud": _sc("X", sp, f"X - {shop}"),
                    "Hardtunes": _ht("X", sp, f"X - {shop}"),
                    "Bandcamp": _bc("X", sp, shop),
                    "Blackreaper": _br("X", sp, f"X - {shop} (Extended Mix)"),
                    "Beatport Mix-Name": _bp_mix(sp, f"{b} Extended Remix"),
                    "Beatport Trackname": _bp_mix(sp, "Extended Mix", name=shop),
                }
                for quelle, res in got.items():
                    with self.subTest(sp=sp, shop=shop, quelle=quelle):
                        self.assertEqual(res is not None, fund)


# Teil 3: der gemeinsame Fassungs-Anhang zaehlt nur aus Fassungs-/Stilwoertern,
# namenlosen Mix-Woertern und EINEM Namen vor 'Mix'. Diese Paare behalten die
# rohe Zahl (gemessen) und sind in allen sechs
# Wegen ein Fund.
GRENZE_ROH = (
    ("Plan A Festival Edit", "Plan Festival Edit", 94.74),
    ("Zone A Kick Edit", "Zone Kick Edit", 93.33),
    ("Plan A Bass Version", "Plan Bass Version", 94.44),
    ("Plan A Sped Up", "Plan Sped Up", 92.31),
    ("Like A Prayer Edit", "Like Prayer Edit", 94.12),
)


class TestTeil3GrenzeFassungsAnhang(unittest.TestCase):

    def test_rohe_zahl(self):
        for a, b, want in GRENZE_ROH:
            for x, y in ((a, b), (b, a)):
                with self.subTest(a=x, b=y):
                    self.assertAlmostEqual(ratio(x, y), want, places=2)
                    self.assertEqual(ratio(x, y), fuzz.token_sort_ratio(base(x), base(y)))

    def test_in_jedem_weg_ein_fund(self):
        for a, b, _ in GRENZE_ROH:
            for x, y in ((a, b), (b, a)):
                for findet in (_sc_findet, _ht_findet, _br_findet, _bc_findet, _gd_findet, _bp_findet):
                    with self.subTest(a=x, b=y, weg=findet.__name__):
                        self.assertTrue(findet(x, y))

    def test_spotify_schritt_kein_fund(self):
        """Nachtrag w8: die Spotify-Suche verlangt dieselben
        Woerter (README Zeile 86); dort sind die Paare der Grenze kein Fund,
        README Zeile 74 nennt das Gegenbeispiel darum nur fuer die sechs Wege."""
        for a, b, _ in GRENZE_ROH:
            for x, y in ((a, b), (b, a)):
                with self.subTest(a=x, b=y):
                    self.assertIsNone(_sp(x, f"{y} (Extended Mix)"))
                    self.assertEqual(_sp(x, f"{x} (Extended Mix)"), "c1")

    def test_gemeinsamer_anhang_zaehlt(self):
        for a, b in (("Give Me A Reason Mix", "Give Me Reason Mix"), ("Plan A Pro Mix", "Plan Pro Mix"),
                     ("Plan A Edit", "Plan Edit"), ("Plan A Extended Mix", "Plan Extended Mix"),
                     ("Plan A Hardstyle", "Plan Hardstyle")):
            for x, y in ((a, b), (b, a)):
                with self.subTest(a=x, b=y):
                    self.assertEqual(ratio(x, y), 0)


if __name__ == "__main__":
    unittest.main()
