"""Audit 04.12.2026, siebte Welle, Paket w7kl: Reste des Strangs
"Laenderkuerzel am Namen" (sechste Welle, Paket kl).

Teil 1 – gewandertes Kuerzel im ungerichteten Vergleich.
Anlass: Grenzfall aus Paket kl, im Test
test_kuerzel_ohne_klammer_ungerichtet_wie_bisher festgeschrieben: ohne Klammer
vergleicht Beatport ungerichtet, je Namenspaar darf das Kuerzel auf einer
Seite fehlen ('dbl uk' = 'dbl', 't78' = 't78 uk'). Spotify 'Faith - dBL UK &
T78 Remix' fand den Beatport-Mix 'T78 UK & dBL Extended Remix'.
Ursache: die Eins-zu-eins-Zuordnung prueft jedes Namenspaar einzeln; dass
dasselbe Kuerzel auf der einen Seite an Name A und auf der anderen an Name B
steht, sieht kein einzelnes Paar.
Absicht: traegt ein Paar ein Kuerzel nur auf Seite A und ein ANDERES Paar
dasselbe Kuerzel nur auf Seite B, ist das Kuerzel gewandert – die Credits
passen nicht. Fehlt das Kuerzel auf einer Seite ganz, steht es am selben
Namen oder traegt kein Paar es NUR auf der anderen Seite, bleibt alles wie
bisher; die gerichteten Wege (strict_country, spotify_first) aendern sich
nicht.

Teil 2.1/2.2 – Verbinder der namensweisen Pruefung.
Anlass (nach der sechsten Welle): 'Faith - Mio
(NL)/Kai Remix' fand 'Faith (Kai (NL)/Mio Remix)' im Spotify-Schritt, bei
SoundCloud, Bandcamp, Hardtunes, Blackreaper, als Artist-Credit und bei
Hypeddit; ebenso ' ; ', ' und ' und die Formen ohne Klammer.
Ursache: _CODE_NAME_SPLIT_RE trennt '/' nur mit Leerzeichen ('AC/DC' bleibt
ein Name) und kennt ';' und 'und' nicht; der Credit blieb EIN Name und das
Kuerzel ein loses Token. Beim Remixer ist die Klammer schon aufgeloest
('mio nl /kai'), die Grenze des Namens also nicht mehr zu sehen.
Absicht: hinter einer Kuerzel-Klammer ist der Name zu Ende (gleich womit
oder ob verbunden); zusaetzlich trennen ';', ' und ' und ein '/' direkt
hinter einem nackten Kuerzel. 'AC/DC' bleibt ein Name, split_artist_credit
bleibt unveraendert.

Teil 2.3 – Recall-Ruecknahme.
Anlass: 'Above & Beyond (UK)' gegen 'Above Beyond'
und 'A & B (UK)' gegen 'A B' waren vor der sechsten Welle ungerichtet bzw. mit
spotify_first ein Treffer, danach in allen Stellungen keiner.
Absicht: bei ungleicher Zahl der Namen und Kuerzeln auf nur einer Seite
entscheidet allein der Vergleich des ganzen Credits (Urteil des Stands
vor der sechsten Welle).

Teil 2.4 – README Zeile 78: jeder dort genannte Verbinder ueber die echte
Suchfunktion (Waechter).
"""

import os
import re
import unittest

from musicautomate.shops import utils
from musicautomate.shops.utils import (
    _credit_names, artist_names_match, artists_corroborate, extract_remix_author, remix_status_matches,
    same_version, search_remix_author, split_artist_credit,
)
from tests.test_audit_w6_kuerzel_am_namen import (
    BC_URL, BR_URL, HY_URL, SC_URL, SCHALTER, _bc, _bp_mix, _br, _ht, _hy, _hy_artist, _sc, _sp,
)

SHOP_MODES = ("soundcloud", "bandcamp", "hardtunes", "blackreaper")

# ---------------------------------------------------------------- Teil 1

# Dasselbe Kuerzel an VERSCHIEDENEN Namen (ohne Klammer, wie Beatport ohne
# Klammer vergleicht; dazu dieselben Paare klein und mit Klammer).
GEWANDERT = (
    ("dBL UK & T78", "T78 UK & dBL"),
    ("dbl uk & t78", "t78 uk & dbl"),
    ("dBL (UK) & T78", "T78 (UK) & dBL"),
    ("A & B UK", "A UK & B"),
    ("A UK, B & C", "A, B UK & C"),
    ("A UK, B & C", "B, C UK & A"),
    ("dBL UK, T78", "T78 UK, dBL"),
    ("dBL UK + T78", "T78 UK + dBL"),
    ("dBL UK / T78", "T78 UK / dBL"),
    ("dBL UK b2b T78", "T78 UK b2b dBL"),
    ("A UK & B & C NL", "A & B UK & C NL"),  # UK wandert, NL bleibt am selben Namen
    ("A UK, B UK & C", "A, B UK & C UK"),    # ein UK bleibt, das andere wandert
)

# Unveraendert ungerichtet ein Treffer: Kuerzel fehlt auf einer Seite ganz,
# steht am selben Namen, oder kein Paar traegt es NUR auf der anderen Seite.
# Urteile [ungerichtet, spotify_first, strict, beide] am Stand vor der
# siebten Welle gemessen. Hinweis: 'dBL UK & T78' gegen
# 'dBL & T78' und 'A UK & B UK' gegen 'A & B UK' waren dort (und schon vor
# der sechsten Welle) kein Treffer – der Vergleich des ganzen Credits kennt ein
# fehlendes Kuerzel nur am Ende; das bleibt so.
UNGERICHTET_BLEIBT = {
    ("dBL UK & T78", "T78 & dBL UK"): [1, 1, 1, 1], ("T78 & dBL UK", "dBL UK & T78"): [1, 1, 1, 1],
    ("T78 & dBL UK", "dBL & T78"): [1, 1, 0, 0], ("dBL & T78", "T78 & dBL UK"): [1, 0, 0, 0],
    ("A & B UK", "B & A"): [1, 1, 0, 0], ("B & A", "A & B UK"): [1, 0, 0, 0],
    ("A UK & B UK", "B UK & A"): [1, 1, 0, 0], ("B UK & A", "A UK & B UK"): [1, 0, 0, 0],
    ("X UK & X", "X & X UK"): [1, 1, 1, 1], ("X & X UK", "X UK & X"): [1, 1, 1, 1],
}


class TestTeil1Kern(unittest.TestCase):

    def test_gewandert_in_keiner_stellung(self):
        for a, b in GEWANDERT:
            for x, y in ((a, b), (b, a)):
                for strict, first in SCHALTER:
                    with self.subTest(a=x, b=y, strict=strict, first=first):
                        self.assertFalse(artist_names_match(x, y, strict_country=strict, spotify_first=first))

    def test_sonst_unveraendert(self):
        """Alle vier Schalter-Stellungen wie am Vergleichsstand; die
        gerichteten Wege aendern sich durch Teil 1 nicht."""
        for (a, b), want in UNGERICHTET_BLEIBT.items():
            got = [int(artist_names_match(a, b, strict_country=s, spotify_first=f)) for s, f in SCHALTER]
            with self.subTest(a=a, b=b):
                self.assertEqual(got, want)

    def test_same_version_und_remix_status(self):
        for a, b in GEWANDERT:
            if "(" in a:
                continue
            for x, y in ((a, b), (b, a)):
                sp, cand = f"Faith - {x} Remix", f"Faith ({y} Extended Remix)"
                for strict, first in SCHALTER:
                    with self.subTest(sp=sp, cand=cand, strict=strict, first=first):
                        self.assertFalse(same_version(sp, cand, spotify_first=first, strict_country=strict))
                for first in (None, False, True):
                    with self.subTest(sp=sp, mode="beatport", first=first):
                        self.assertFalse(remix_status_matches(sp, f"{y} Extended Remix", "beatport",
                                                              spotify_first=first))
                    for mode in SHOP_MODES:
                        with self.subTest(sp=sp, mode=mode, first=first):
                            self.assertFalse(remix_status_matches(sp, f"X - {cand}", mode, spotify_first=first))
        for a, b in UNGERICHTET_BLEIBT:
            with self.subTest(a=a, b=b):
                self.assertTrue(same_version(f"Faith - {a} Remix", f"Faith ({b} Extended Remix)"))
                self.assertTrue(remix_status_matches(f"Faith - {a} Remix", f"{b} Extended Remix", "beatport"))

    def test_library_und_downloader(self):
        """Library-Abgleich und Downloader vergleichen ueber
        artists_corroborate in beiden Richtungen, ohne Schalter."""
        self.assertFalse(artists_corroborate(["dBL UK & T78"], ["T78 UK & dBL"]))
        self.assertFalse(artists_corroborate(["T78 UK & dBL"], ["dBL UK & T78"]))
        self.assertTrue(artists_corroborate(["dBL UK & T78"], ["T78 & dBL UK"]))
        self.assertTrue(artists_corroborate(["T78 & dBL UK"], ["dBL & T78"]))


class TestTeil1Beatport(unittest.TestCase):
    """Beatport ohne Kuerzel-Klammer (ungerichtet; beatport.py unveraendert)."""

    def test_gewandert_kein_fund(self):
        sp = "Faith - dBL UK & T78 Remix"
        self.assertIsNone(_bp_mix(sp, "T78 UK & dBL Extended Remix"))
        self.assertIsNone(_bp_mix(sp, "Extended Mix", name="Faith (T78 UK & dBL Remix)"))

    def test_sonst_wie_bisher(self):
        sp = "Faith - dBL UK & T78 Remix"
        self.assertIsNotNone(_bp_mix(sp, "T78 & dBL UK Extended Remix"))
        self.assertIsNotNone(_bp_mix("Faith - T78 & dBL UK Remix", "dBL & T78 Extended Remix"))
        self.assertIsNotNone(_bp_mix("Faith - DBL Remix", "dBL UK Remix"))
        self.assertIsNotNone(_bp_mix("Faith - A UK & B UK Remix", "B UK & A Extended Remix"))


# ---------------------------------------------------------------- Teil 2.1 / 2.2

# Spotify-Seite 'Mio <Kuerzel>{sep}Kai', Shop-Seite 'Kai <Kuerzel>{sep}Mio':
# das Kuerzel steht an verschiedenen Namen.
MIT_KLAMMER = ("/", " /", "/ ", ";", " ; ", " und ", " ", "", " avec ")
OHNE_KLAMMER = ("/", ";", " ; ", " und ", " UND ")


def _gewandert_paare():
    for sep in MIT_KLAMMER:
        for code in ("(NL)", "[NL]"):
            yield f"Mio {code}{sep}Kai", f"Kai {code}{sep}Mio"
    for sep in OHNE_KLAMMER:
        yield f"Mio NL{sep}Kai", f"Kai NL{sep}Mio"


def _richtige_paare():
    """Dasselbe Kuerzel am selben Namen, andere Reihenfolge ('KaiMio' ohne
    Verbinder waere ein anderer Name)."""
    for sep in MIT_KLAMMER:
        if not sep:
            continue
        yield f"Mio (NL){sep}Kai", f"Kai{sep}Mio (NL)"
    for sep in OHNE_KLAMMER:
        yield f"Mio NL{sep}Kai", f"Kai{sep}Mio NL"


class TestTeil2Kern(unittest.TestCase):

    def test_zerlegung(self):
        self.assertEqual(_credit_names("Mio (NL)/Kai")[0], ["Mio (NL)", "Kai"])
        self.assertEqual(_credit_names("Mio [NL] Kai")[0], ["Mio [NL]", "Kai"])
        # Ein unbekanntes Wort ('og') bleibt am Namen dahinter; 'avec' ist seit dem
        # Nachtrag zu Paket w7kl ein Verbinder.
        self.assertEqual(_credit_names("Mio (NL) og Kai")[0], ["Mio (NL)", "og Kai"])
        self.assertEqual(_credit_names("Mio (NL) avec Kai")[0], ["Mio (NL)", "Kai"])
        self.assertEqual(_credit_names("Mio (NL) & Kai")[0], ["Mio (NL)", "Kai"])
        self.assertEqual(_credit_names("Mio (NL), Kai")[0], ["Mio (NL)", "Kai"])
        self.assertEqual(_credit_names("Mio (NL) und Kai")[0], ["Mio (NL)", "Kai"])
        self.assertEqual(_credit_names("Mio NL/Kai")[0], ["Mio NL", "Kai"])
        self.assertEqual(_credit_names("Mio NL;Kai")[0], ["Mio NL", "Kai"])
        self.assertEqual(_credit_names("Mio und Kai")[0], ["Mio", "Kai"])
        # Ein Kuerzel-Wort am Anfang, ohne Leerzeichen davor oder ohne Liste: kein Trenner.
        for name in ("AC/DC", "N/A", "AC/DC (AU)", "Mio/Kai", "NL/Kai", "Mio GER/Kai", "Mio (RAW)/Kai",
                     "Mio (nl)/Kai"):
            with self.subTest(name=name):
                self.assertEqual(len(_credit_names(name)[0]), 1)
        # Echte Credits der Aufzeichnungen mit '/' ohne Leerzeichen: das
        # Kuerzel-Wort ist dort das ERSTE Wort eines Namens -> kein Trenner.
        self.assertEqual(_credit_names("Sub Focus & AR/CO")[0], ["Sub Focus", "AR/CO"])
        self.assertEqual(_credit_names("Westend, Noizu, No/Me")[0], ["Westend", "Noizu", "No/Me"])
        self.assertEqual(_credit_names("District Red & Cyber Gunz & N/CK")[0], ["District Red", "Cyber Gunz", "N/CK"])

    def test_split_artist_credit_unveraendert(self):
        self.assertEqual(split_artist_credit("AC/DC"), ["AC/DC"])
        self.assertEqual(split_artist_credit("Mio (NL)/Kai"), ["Mio (NL)/Kai"])
        self.assertEqual(split_artist_credit("Mio NL ; Kai"), ["Mio NL ; Kai"])
        self.assertEqual(split_artist_credit("Mio (NL) und Kai"), ["Mio (NL) und Kai"])

    def test_gewandert_in_keiner_stellung(self):
        for a, b in _gewandert_paare():
            # Klein nur ohne Klammer: '(nl)' ist kein Kuerzel (Regel seit
            # 02.12.2026), beim Remixer kommt das Kuerzel aber klein an.
            klein = () if "(" in a or "[" in a else ((a.lower(), b.lower()),)
            for x, y in ((a, b), (b, a)) + klein:
                for strict, first in SCHALTER:
                    with self.subTest(a=x, b=y, strict=strict, first=first):
                        self.assertFalse(artist_names_match(x, y, strict_country=strict, spotify_first=first))

    def test_richtiger_name_bleibt(self):
        for a, b in _richtige_paare():
            for x, y in ((a, b), (b, a), (a, a)):
                for strict, first in SCHALTER:
                    with self.subTest(a=x, b=y, strict=strict, first=first):
                        self.assertTrue(artist_names_match(x, y, strict_country=strict, spotify_first=first))

    def test_remixer_kennt_das_namensende(self):
        """Beim Remixer ist die Klammer aufgeloest; das Namensende bleibt
        sichtbar, die Tokens und die Suchanfrage bleiben gleich."""
        self.assertEqual(extract_remix_author("Faith - Mio (NL) Kai Remix"), "mio nl / kai")
        self.assertEqual(extract_remix_author("Faith (Mio (NL) og Kai Remix)"), "mio nl / og kai")
        self.assertEqual(extract_remix_author("Faith (Mio (NL) avec Kai Remix)"), "mio nl avec kai")
        self.assertEqual(extract_remix_author("Faith - Mio (NL) & Kai Remix"), "mio nl & kai")
        self.assertEqual(extract_remix_author("Faith - Rein (NL) Remix"), "rein nl")
        self.assertEqual(extract_remix_author("Faith - Rein (NL) Extended Remix"), "rein nl")
        self.assertEqual(extract_remix_author("Faith - Rein (NL)'s Remix"), "rein nl")
        self.assertEqual(search_remix_author("Faith - Mio (NL) Kai Remix"), "mio kai")

    def test_same_version_und_remix_status(self):
        for a, b in _gewandert_paare():
            sp, cand = f"Faith - {a} Remix", f"Faith ({b} Extended Remix)"
            for strict, first in SCHALTER:
                with self.subTest(sp=sp, cand=cand, strict=strict, first=first):
                    self.assertFalse(same_version(sp, cand, spotify_first=first, strict_country=strict))
            for mode in SHOP_MODES:
                with self.subTest(sp=sp, mode=mode):
                    self.assertFalse(remix_status_matches(sp, f"X - {cand}", mode))
            with self.subTest(sp=sp, mode="beatport"):
                self.assertFalse(remix_status_matches(sp, f"{b} Extended Remix", "beatport"))
        for a, b in _richtige_paare():
            sp, cand = f"Faith - {a} Remix", f"Faith ({b} Extended Remix)"
            for strict, first in SCHALTER:
                with self.subTest(sp=sp, cand=cand, strict=strict, first=first):
                    self.assertTrue(same_version(sp, cand, spotify_first=first, strict_country=strict))


class TestTeil2Shops(unittest.TestCase):
    """Ueber die echten Suchfunktionen (Attrappen wie in der sechsten Welle)."""

    def test_remixer_gewandert_kein_fund(self):
        for a, b in _gewandert_paare():
            sp, shop = f"Faith - {a} Remix", f"Faith ({b} Remix)"
            with self.subTest(sp=sp, shop=shop):
                self.assertIsNone(_sp(sp, f"Faith ({b} Extended Remix)"), "Spotify-Schritt")
                self.assertIsNone(_sc("X", sp, f"X - {shop}"), "SoundCloud")
                self.assertIsNone(_ht("X", sp, f"X - {shop}"), "Hardtunes")
                self.assertIsNone(_bc("X", sp, shop), "Bandcamp")
                self.assertIsNone(_br("X", sp, f"X - {shop} (Extended Mix)"), "Blackreaper")
                self.assertIsNone(_bp_mix(sp, f"{b} Extended Remix"), "Beatport Mix-Name")
                self.assertIsNone(_bp_mix(sp, "Extended Mix", name=shop), "Beatport Trackname")

    def test_remixer_richtiger_name_bleibt_fund(self):
        for a, b in _richtige_paare():
            sp, shop = f"Faith - {a} Remix", f"Faith ({b} Remix)"
            with self.subTest(sp=sp, shop=shop):
                self.assertEqual(_sp(sp, f"Faith ({b} Extended Remix)"), "c1")
                self.assertEqual(_sc("X", sp, f"X - {shop}"), SC_URL)
                self.assertEqual(_ht("X", sp, f"X - {shop}"), 302)
                self.assertEqual(_bc("X", sp, shop), (BC_URL, 400))
                self.assertEqual(_br("X", sp, f"X - {shop} (Extended Mix)"), BR_URL)
                self.assertIsNotNone(_bp_mix(sp, f"{b} Extended Remix"))

    def test_artist_credit_gewandert_kein_fund(self):
        """EIN Spotify-Artist mit zwei Namen gegen den Credit des Shop-Titels."""
        for a, b in _gewandert_paare():
            with self.subTest(sp_artist=a, credit=b):
                self.assertIsNone(_sp("Faith", "Faith (Extended Mix)", src_artists=[a], cand_artists=[b]))
                self.assertIsNone(_sc(a, "Faith", f"{b} - Faith (Extended Mix)"))
                self.assertIsNone(_ht(a, "Faith", f"{b} - Faith (Extended Mix)"))
                self.assertIsNone(_bc(a, "Faith", "Faith (Extended Mix)", bc_artist=b))
                self.assertIsNone(_br(a, "Faith", f"{b} - Faith (Extended Mix)"))
                self.assertIsNone(_hy_artist(a, b))

    def test_artist_credit_richtiger_name_bleibt_fund(self):
        for a, _ in _richtige_paare():
            with self.subTest(credit=a):
                self.assertEqual(_sp("Faith", "Faith (Extended Mix)", src_artists=[a], cand_artists=[a]), "c1")
                self.assertEqual(_sc(a, "Faith", f"{a} - Faith (Extended Mix)"), SC_URL)
                self.assertEqual(_hy_artist(a, a), HY_URL)


# ---------------------------------------------------------------- Teil 2.3

# Ungleiche Zahl der Namen, Kuerzel nur auf einer Seite: Urteil des Stands
# vor der sechsten Welle (dort gemessen), je (a, b) und (b, a); am
# Stand vor der siebten Welle ueberall [0, 0, 0, 0]. 'Above & Beyond (UK)'
# gegen 'Above & Beyond' hat gleich viele Namen und war schon dort so.
NUR_EINE_SEITE = {
    ("Above & Beyond (UK)", "Above Beyond"): ([1, 1, 0, 0], [1, 0, 0, 0]),
    ("A & B (UK)", "A B"): ([1, 1, 0, 0], [1, 0, 0, 0]),
    ("A & B", "A B UK"): ([1, 0, 0, 0], [1, 1, 0, 0]),
    ("Above & Beyond (UK)", "Above & Beyond"): ([1, 1, 0, 0], [1, 0, 0, 0]),
    ("A & B (UK)", "B A"): ([1, 1, 0, 0], [1, 0, 0, 0]),
    ("No Mercy & X (UK)", "No Mercy X"): ([1, 1, 0, 0], [1, 0, 0, 0]),   # Kuerzel-Wort am Namensanfang
    # Kuerzel-Wort mitten im Namen der anderen Seite, hinter DEMSELBEN Namen
    # (Anker): wie vor der sechsten Welle. 'Kaspar (DE) - Move.mp3' ist ein Literal der
    # Bestandstests (Library-Probe); am Stand vor der siebten Welle ebenfalls
    # [1, 1, 1, 1], 'Kai & Mio NL' / 'Mio NL Kai' dort [0, 0, 0, 0].
    ("Kaspar (DE) - Move.mp3", "Kaspar DE - Move.mp3"): ([1, 1, 1, 1], [1, 1, 1, 1]),
    ("Kaspar (DE) Move", "Kaspar DE Move"): ([1, 1, 1, 1], [1, 1, 1, 1]),
    ("Kai & Mio NL", "Mio NL Kai"): ([1, 1, 1, 1], [1, 1, 1, 1]),
}


class TestTeil23(unittest.TestCase):

    def test_urteil_des_ganzen_credits(self):
        for (a, b), (vor, rueck) in NUR_EINE_SEITE.items():
            for x, y, want in ((a, b, vor), (b, a, rueck)):
                got = [int(artist_names_match(x, y, strict_country=s, spotify_first=f)) for s, f in SCHALTER]
                with self.subTest(a=x, b=y):
                    self.assertEqual(got, want)

    def test_sonst_wie_jetzt(self):
        """Kuerzel auf beiden Seiten (auch als Wort mitten im Namen) oder nicht
        sauber zerlegbar: bleibt kein Treffer."""
        for a, b in (("Above (UK) & Beyond", "Above Beyond (UK)"), ("A (UK) & B", "A (UK) & B & C"),
                     ("dbl, , t78 uk", "t78 dbl"), ("Earth (US), Wind & Fire", "Earth Wind and Fire (US)"),
                     # Kuerzel-Wort mitten im Namen der anderen Seite: dort KANN es am
                     # falschen Namen stehen (eigene Gegenprobe; ohne diese Grenze
                     # in jeder Stellung True, auch streng).
                     ("dBL UK & T78", "T78 UK dBL"), ("Mio NL Kai", "Kai NL & Mio")):
            for x, y in ((a, b), (b, a)):
                for strict, first in SCHALTER:
                    with self.subTest(a=x, b=y, strict=strict, first=first):
                        self.assertFalse(artist_names_match(x, y, strict_country=strict, spotify_first=first))


# ---------------------------------------------------------------- Nachtrag w7kl

# Verbinder, die der Kern vorher nicht kannte.
FREMDE_VERBINDER = (" et ", " y ", " e ", " avec ", " | ", "|", " · ", "·", " • ", "•", " – ", " — ",
                    "\n", "\t", "  ")
# Davon im Remixer-Namen sichtbar: normalize tilgt Tab, Zeilenumbruch und
# doppeltes Leerzeichen, ' | ' und ' – ' trennt schon die Titel-Analyse.
FREMDE_IM_TITEL = (" et ", " y ", " e ", " avec ", " · ", "·", " • ", "•")


def _p1_richtig(seps):
    """Dieselben Namen, das Kuerzel am selben Namen, nur andere Reihenfolge."""
    for sep in seps:
        yield f"Lu{sep}Rein (NL){sep}Kai", f"Kai{sep}Rein (NL){sep}Lu"
        yield f"Lu{sep}Rein [NL]{sep}Kai", f"Kai{sep}Lu{sep}Rein (NL)"
        yield f"Lu{sep}Rein NL{sep}Kai", f"Kai{sep}Rein NL{sep}Lu"


def _p3_gewandert(seps):
    """Dasselbe Kuerzel an einem ANDEREN Namen."""
    for sep in seps:
        yield f"Kai{sep}Mio (NL)", f"Mio{sep}Kai (NL)"
        yield f"Mio NL{sep}Kai", f"Kai NL{sep}Mio"
        yield f"Mio (NL){sep}Kai", f"Kai (NL){sep}Mio"


# '/' ohne Leerzeichen in einem Vergleich, in dem es hinter einem Kuerzel trennt.
P1_SLASH = (("Lu/Rein (NL)/Kai", "Kai/Rein (NL)/Lu"), ("Angerfist/Da Tweekaz (UK)/Kaspar",
                                                        "Angerfist/Kaspar/Da Tweekaz (UK)"),
            ("Kai [IT]/Mr. Ivex/T78", "Mr. Ivex/Kai [IT]/T78"), ("Mio (NL)/Kai", "Kai/Mio (NL)"))
P3_SLASH = (("Lu/Rein (NL)/Kai", "Rein/Lu (NL)/Kai"), ("Mio (NL)/Kai", "Mio/Kai (NL)"),
            ("Kai [IT]/Mr. Ivex/T78", "Kai/Mr. Ivex [IT]/T78"))
# Kuerzel-Klammern ohne Verbinder gegen dieselben Namen ohne Klammer.
P1_OHNE_VERBINDER = (("Zatox [BE] Miss K8 [NL]", "Zatox BE Miss K8 NL"),
                     ("Zatox (BE) Miss K8 (NL)", "Zatox BE Miss K8 NL"))
P3_OHNE_VERBINDER = (("Zatox [NL] Miss K8 [BE]", "Zatox BE Miss K8 NL"),
                     ("Zatox (BE) Miss K8", "Miss K8 BE Zatox"))


class TestVerbinderGegenprobe(unittest.TestCase):
    """Nachtrag w7kl: zwei Faelle (P1, P3).

    Anlass P1: 'hinter einer Kuerzel-Klammer endet der Name' trennte nur
    HINTER der Klammer. Ein Verbinder, den der Kern nicht kannte (' et ',
    ' y ', ' e ', ' | ', '·', '•', ' – ', ' avec ', Zeilenumbruch, Tab,
    doppeltes Leerzeichen, '/' ohne Leerzeichen), blieb VOR dem Namen mit
    Klammer haengen; die Zerlegung fiel je Seite anders aus, und ein
    RICHTIGER Credit ('Lu et Rein (NL) et Kai' gegen 'Kai et Rein (NL) et
    Lu') war in keiner Stellung und keiner Quelle mehr ein Treffer (am
    Vergleichsstand und vor der sechsten Welle ein Treffer). Ebenso Kuerzel-Klammern
    ohne Verbinder gegen dieselben Namen ohne Klammer ('Zatox [BE] Miss K8
    [NL]' gegen 'Zatox BE Miss K8 NL').
    Anlass P3: mit denselben Verbindern kam ein Kuerzel am FALSCHEN Namen
    durch, auch streng ('Kai et Mio (NL)' gegen 'Mio et Kai (NL)').
    Ursache: _CODE_NAME_SPLIT_RE kannte diese Verbinder nicht; '/' ohne
    Leerzeichen trennte nur auf der Seite, auf der es hinter einem Kuerzel
    steht; bei ungleicher Zahl der Namen zaehlte nur das Kuerzel am
    Namensende als Anker.
    Absicht: die Verbinder trennen in der namensweisen Pruefung; trennt '/'
    auf einer Seite hinter einem Kuerzel, trennt '/' im ganzen Vergleich
    (beide Seiten); bei ungleicher Zahl zaehlt jedes Kuerzel-Wort hinter
    einem Namenswort als Anker. Richtige Credits passen wieder wie vorher,
    das Kuerzel am falschen Namen passt in keiner Stellung."""

    def _alle(self, pairs, want):
        for a, b in pairs:
            for x, y in ((a, b), (b, a)):
                for strict, first in SCHALTER:
                    with self.subTest(a=x, b=y, strict=strict, first=first):
                        self.assertEqual(artist_names_match(x, y, strict_country=strict, spotify_first=first), want)

    def test_kern_richtiger_credit_bleibt(self):
        self._alle(list(_p1_richtig(FREMDE_VERBINDER)) + list(P1_SLASH) + list(P1_OHNE_VERBINDER), True)

    def test_kern_gewandert_kein_treffer(self):
        self._alle(list(_p3_gewandert(FREMDE_VERBINDER)) + list(P3_SLASH) + list(P3_OHNE_VERBINDER), False)

    def test_remixer_richtig_bleibt_fund(self):
        for a, b in list(_p1_richtig(FREMDE_IM_TITEL)) + list(P1_SLASH):
            sp, shop = f"Faith - {a} Remix", f"Faith ({b} Remix)"
            with self.subTest(sp=sp, shop=shop):
                self.assertEqual(_sp(sp, f"Faith ({b} Extended Remix)"), "c1")
                self.assertEqual(_sc("X", sp, f"X - {shop}"), SC_URL)
                self.assertEqual(_ht("X", sp, f"X - {shop}"), 302)
                self.assertEqual(_bc("X", sp, shop), (BC_URL, 400))
                self.assertEqual(_br("X", sp, f"X - {shop} (Extended Mix)"), BR_URL)
                self.assertIsNotNone(_bp_mix(sp, f"{b} Extended Remix"))
                self.assertIsNotNone(_bp_mix(sp, "Extended Mix", name=shop))

    def test_remixer_gewandert_kein_fund(self):
        for a, b in list(_p3_gewandert(FREMDE_IM_TITEL)) + list(P3_SLASH):
            sp, shop = f"Faith - {a} Remix", f"Faith ({b} Remix)"
            with self.subTest(sp=sp, shop=shop):
                self.assertIsNone(_sp(sp, f"Faith ({b} Extended Remix)"), "Spotify-Schritt")
                self.assertIsNone(_sc("X", sp, f"X - {shop}"), "SoundCloud")
                self.assertIsNone(_ht("X", sp, f"X - {shop}"), "Hardtunes")
                self.assertIsNone(_bc("X", sp, shop), "Bandcamp")
                self.assertIsNone(_br("X", sp, f"X - {shop} (Extended Mix)"), "Blackreaper")
                self.assertIsNone(_bp_mix(sp, f"{b} Extended Remix"), "Beatport Mix-Name")
                self.assertIsNone(_bp_mix(sp, "Extended Mix", name=shop), "Beatport Trackname")

    def test_artist_credit(self):
        """Artist-Credit ueber Spotify-Schritt, Bandcamp (Artist-Feld) und
        Hypeddit; dort kommt jeder Verbinder unveraendert an."""
        richtig = list(_p1_richtig(FREMDE_VERBINDER)) + list(P1_SLASH) + list(P1_OHNE_VERBINDER)
        falsch = list(_p3_gewandert(FREMDE_VERBINDER)) + list(P3_SLASH) + list(P3_OHNE_VERBINDER)
        for pairs, fund in ((richtig, True), (falsch, False)):
            for a, b in pairs:
                with self.subTest(sp_artist=a, credit=b, fund=fund):
                    got = (_sp("Faith", "Faith (Extended Mix)", src_artists=[a], cand_artists=[b]),
                           _bc(a, "Faith", "Faith (Extended Mix)", bc_artist=b), _hy_artist(a, b))
                    if fund:
                        self.assertEqual(got, ("c1", (BC_URL, 400), HY_URL))
                    else:
                        self.assertEqual(got, (None, None, None))

    def test_zerlegung_fremde_verbinder(self):
        for sep in FREMDE_VERBINDER:
            with self.subTest(sep=sep):
                self.assertEqual(_credit_names(f"Lu{sep}Rein (NL){sep}Kai")[0], ["Lu", "Rein (NL)", "Kai"])
        # Doppeltes Leerzeichen vor einer Klammer trennt nicht ('Rein  (NL)').
        self.assertEqual(_credit_names("Rein  (NL)  &  Kai")[0], ["Rein  (NL)", "Kai"])


# ---------------------------------------------------------------- Teil 2.4: README Zeile 78

README = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "README.md")


def _readme_verbinder():
    with open(README, encoding="utf-8") as fh:
        for line in fh:
            m = re.search(r"when the names are joined by one of these \((.*?)\), and behind", line)
            if m:
                return m.group(1)
    raise AssertionError("README: Satz 'when the names are joined by one of these' fehlt")


class TestReadmeVerbinder(unittest.TestCase):
    """Waechter: jeder Verbinder, den README Zeile 78 fuer mehrere Remixer
    nennt, haelt das Kuerzel bei seinem Namen – in jeder Quelle."""

    # Schreibweise in der README -> Verbinder, wie er im Titel steht.
    # Nachtrag w7kl (P3): die Liste ist abgeschlossen (kein "…" mehr),
    # dazu die genannte Grenze.
    # Achte Welle (Paket w8, Teil 2): dazu *with*, *versus*, *meets*, *pres.*,
    # *presents* – Verbinder des Kerns, die die Liste nicht nannte.
    FORMEN = {"*&*": [" & ", "&"], "*,*": [", "], "*+*": [" + ", "+"], "*;*": [" ; ", ";"],
              "*/* with spaces or right after a code": [" / ", "/"], "*b2b*": [" b2b "], "*x*": [" x "],
              "*und*": [" und "], "*and*": [" and "], "*et*": [" et "], "*y*": [" y "], "*e*": [" e "],
              "*avec*": [" avec "], "*vs*": [" vs ", " vs. "], "*·*": [" · ", "·"], "*•*": [" • ", "•"],
              "*with*": [" with "], "*versus*": [" versus "], "*meets*": [" meets "], "*pres.*": [" pres. ", " pres "],
              "*presents*": [" presents "],
              "*/* anywhere once a */* follows a code in either credit": []}

    def test_slash_ueberall_und_grenze(self):
        """'/' ohne Leerzeichen trennt im ganzen Vergleich, sobald eines hinter
        einem Kuerzel steht; ohne Kuerzel vor einem '/' bleibt es (wie in der
        README genannt) ein Name, das Kuerzel am anderen Namen faellt nicht auf."""
        sp = "Faith - Lu/dBL (UK)/T78 Remix"
        self.assertEqual(_sc("X", sp, "X - Faith (T78/Lu/dBL (UK) Remix)"), SC_URL)
        self.assertIsNone(_sc("X", sp, "X - Faith (Lu/T78 (UK)/dBL Remix)"))
        self.assertIn("*Kai/Mio (NL)* is found for *Mio/Kai (NL)*", open(README, encoding="utf-8").read())
        self.assertEqual(_sc("X", "Faith - Mio/Kai (NL) Remix", "X - Faith (Kai/Mio (NL) Remix)"), SC_URL)

    def test_jeder_genannte_verbinder(self):
        text = _readme_verbinder()
        genannt = [teil.strip() for teil in re.split(r",\s(?=\*)", text) if teil.strip() not in ("…", "")]
        self.assertTrue(genannt)
        for teil in genannt:
            with self.subTest(teil=teil):
                self.assertIn(teil, self.FORMEN, f"README nennt {teil!r}, der Test kennt es nicht")
                for sep in self.FORMEN[teil]:
                    a, b = f"dBL (UK){sep}T78", f"T78 (UK){sep}dBL"
                    sp, shop = f"Faith - {a} Remix", f"Faith ({b} Remix)"
                    self.assertIsNone(_sp(sp, f"Faith ({b} Extended Remix)"), sep)
                    self.assertIsNone(_sc("X", sp, f"X - {shop}"), sep)
                    self.assertIsNone(_ht("X", sp, f"X - {shop}"), sep)
                    self.assertIsNone(_bc("X", sp, shop), sep)
                    self.assertIsNone(_br("X", sp, f"X - {shop} (Extended Mix)"), sep)
                    self.assertIsNone(_bp_mix(sp, f"{b} Extended Remix"), sep)
                    # Ohne Klammer (Beatport ungerichtet).
                    a, b = f"dBL UK{sep}T78", f"T78 UK{sep}dBL"
                    self.assertIsNone(_bp_mix(f"Faith - {a} Remix", f"{b} Extended Remix"), sep)
                    # Dasselbe Kuerzel am selben Namen bleibt ein Fund.
                    self.assertEqual(_sc("X", sp, f"X - Faith (T78{sep}dBL (UK) Remix)"), SC_URL, sep)


# ---------------------------------------------------------------- Achte Welle, Paket w8, Teil 2

# Jeder Verbinder des Kerns (_CODE_JOIN_WORDS, die Zeichen in _NAME_JOIN, der
# Leerraum in _CODE_JOIN) -> wie README Zeile 78 ihn nennt.
KERN_WOERTER = {"and": "*and*", "und": "*und*", "et": "*et*", "y": "*y*", "e": "*e*", "avec": "*avec*", "x": "*x*",
                r"vs\.?": "*vs*", "versus": "*versus*", r"feat\.?": "*feat.*", r"ft\.?": "*ft.*",
                "featuring": "*featuring*", "with": "*with*", "w/": "*w/*", "/": "*/* with spaces",
                "b2b": "*b2b*", "meets": "*meets*", r"pres\.?": "*pres.*", "presents": "*presents*",
                "[\\u2013\\u2014]": "a dash with spaces (*–*, *—*)"}
KERN_ZEICHEN = {",": "*,*", "&": "*&*", "+": "*+*", ";": "*;*", "|": "*|*", "\u00b7": "*·*", "\u2022": "*•*"}
KERN_LEERRAUM = r"|\s*[\t\r\n]\s*(?![\s(\[])|\s{2,}(?![\s(\[])"


def _readme_zeile78():
    with open(README, encoding="utf-8") as fh:
        for line in fh:
            if "**Remixers are compared as whole names**" in line:
                return line
    raise AssertionError("README: Punkt 'Remixers are compared as whole names' fehlt")


def _sieben_wege(sp, b):
    shop = f"Faith ({b} Remix)"
    return [_sp(sp, f"Faith ({b} Extended Remix)"), _sc("X", sp, f"X - {shop}"), _ht("X", sp, f"X - {shop}"),
            _bc("X", sp, shop), _br("X", sp, f"X - {shop} (Extended Mix)"), _bp_mix(sp, f"{b} Extended Remix"),
            _bp_mix(sp, "Extended Mix", name=shop)]


class TestReadmeVerbinderW8(unittest.TestCase):
    """Audit 04.12.2026, achte Welle, Paket w8, Teil 2.

    Anlass (nach Paket w7kl): README Zeile 78 sagte "with
    any other joiner ... a code at the wrong one of them is not noticed" –
    falsch fuer Verbinder, die der Kern kennt, die die Liste aber nicht
    nannte (*meets*, *pres.*, *with*, *versus*, *feat.*, *w/*, Halbgeviert-
    und Geviertstrich): 'Faith - Kai meets Mio (NL) Remix' gegen 'Faith (Mio
    meets Kai (NL) Remix)' ist in keiner Quelle ein Fund.
    Ursache: Liste und Kern liefen auseinander; kein Test sah die Gegenrichtung.
    Absicht: jeder Verbinder des Kerns steht in Zeile 78, und jeder Halbsatz
    dazu stimmt ueber die echten Suchfunktionen."""

    def test_jeder_verbinder_des_kerns_steht_in_der_readme(self):
        line = _readme_zeile78()
        self.assertEqual(set(utils._CODE_JOIN_WORDS.split("|")), set(KERN_WOERTER),
                         "neuer Verbinder im Kern: README Zeile 78 und KERN_WOERTER nachziehen")
        zeichen = re.match(r"\\s\*\[(.*?)\]\\s\*\|", utils._NAME_JOIN).group(1)
        self.assertEqual(set(zeichen.encode("ascii").decode("unicode_escape")), set(KERN_ZEICHEN),
                         "neues Verbinder-Zeichen im Kern: README Zeile 78 und KERN_ZEICHEN nachziehen")
        self.assertEqual(utils._CODE_JOIN, utils._NAME_JOIN + KERN_LEERRAUM)
        for form in list(KERN_WOERTER.values()) + list(KERN_ZEICHEN.values()) + ["a tab, a line break or several spaces"]:
            with self.subTest(form=form):
                self.assertIn(form, line)

    def test_feat_nur_in_derselben_reihenfolge(self):
        line = _readme_zeile78()
        self.assertIn("with *feat.*, *ft.*, *featuring* or *w/* between two remixers such a remix is found only "
                      "with the names in the same order", line)
        for sep in (" feat. ", " ft. ", " featuring ", " w/ "):
            a = f"dBL (UK){sep}T78"
            sp = f"Faith - {a} Remix"
            with self.subTest(sep=sep):
                self.assertTrue(all(_sieben_wege(sp, a)))
                for b in (f"T78{sep}dBL (UK)", f"T78 (UK){sep}dBL", f"dBL{sep}T78 (UK)"):
                    self.assertEqual(_sieben_wege(sp, b), [None] * 7, b)

    def test_strich_und_senkrechter_strich_nur_hypeddit(self):
        line = _readme_zeile78()
        self.assertIn("and with *|* or a dash with spaces (*–*, *—*) between them only on Hypeddit with the "
                      "exact title", line)
        for sep in (" | ", "|", " \u2013 ", " \u2014 "):
            a = f"dBL (UK){sep}T78"
            sp = f"Faith - {a} Remix"
            with self.subTest(sep=sep):
                for b in (a, f"T78{sep}dBL (UK)", f"T78 (UK){sep}dBL", f"dBL{sep}T78 (UK)"):
                    self.assertEqual(_sieben_wege(sp, b), [None] * 7, b)
                self.assertEqual(_hy(sp, f"Faith ({a} Remix)"), HY_URL)

    def test_leerraum(self):
        """Hinter einer Kuerzel-Klammer endet der Name auch vor Leerraum; ohne
        Klammer davor zaehlen die Namen um ein Kuerzel als EIN Name."""
        line = _readme_zeile78()
        self.assertIn("(*Mio (NL)/Kai*, *Mio (NL) Kai*, also with a tab, a line break or several spaces before "
                      "*Kai*)", line)
        self.assertIn("with any other joiner (also a tab, a line break or several spaces where no code in brackets "
                      "comes first), or with */* and no code right before any */*, the names around a code count "
                      "as one name, so a code at the wrong one of them is not noticed (*Kai/Mio (NL)* is found for "
                      "*Mio/Kai (NL)*)", line)
        for ws in ("  ", "\t", "\n"):
            with self.subTest(ws=ws):
                sp = f"Faith - Mio (NL){ws}Kai Remix"
                self.assertEqual(_sieben_wege(sp, f"Kai (NL){ws}Mio"), [None] * 7)
                self.assertTrue(all(_sieben_wege(sp, f"Kai{ws}Mio (NL)")))
                # Ohne Klammer davor: EIN Name, das Kuerzel am falschen Namen faellt nicht auf.
                self.assertTrue(all(_sieben_wege(f"Faith - Kai{ws}Mio (NL) Remix", f"Mio{ws}Kai (NL)")))
                self.assertTrue(all(_sieben_wege(f"Faith - dBL UK{ws}T78 Remix", f"T78 UK{ws}dBL")))
        self.assertTrue(all(_sieben_wege("Faith - Kai og Mio (NL) Remix", "Mio og Kai (NL)")))

    def test_neue_verbinder_der_liste(self):
        """Der Anlass-Fall: 'meets' haelt das Kuerzel beim Namen."""
        sp = "Faith - Kai meets Mio (NL) Remix"
        self.assertEqual(_sieben_wege(sp, "Mio meets Kai (NL)"), [None] * 7)
        self.assertTrue(all(_sieben_wege(sp, "Mio (NL) meets Kai")))


if __name__ == "__main__":
    unittest.main()
