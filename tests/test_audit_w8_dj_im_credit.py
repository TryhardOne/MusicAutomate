"""Audit 04.12.2026, achte Welle, Paket w8, Teil 4: 'DJ'/'MC' vor einem
WEITEREN Namen eines Credits.

Anlass (gefunden am 04.12.2026, gleich an mehreren
Staenden nachgemessen): normalize_artist_name streicht
ein vorangestelltes 'dj'/'mc' nur am ANFANG des ganzen Strings
(Entscheidung 01.12.2026: 'DJ Mad Dog' = 'Mad Dog'). artist_names_match
vergleicht einen String mit mehreren Namen ('DJ Isaac & Kai', der
Remixer-Credit 'dj isaac & kai') aber als EINE Wortliste in beliebiger
Reihenfolge. Die Vorsilbe fiel also nur weg, wenn ihr Name vorn stand:
'DJ Isaac & Kai' / 'Kai & DJ Isaac' war in keiner Stellung derselbe Credit
(verlorener Fund), 'DJ & Kai' / 'Kai' dagegen in jeder (Praezisionsfehler:
ein 'DJ' ohne Namen dahinter ist selbst ein Name).

Ursache: _artist_tokens nahm normalize_artist_name des ganzen Strings; die
Namensgrenzen (Verbinder) sind dort schon getilgt, und der Strip sah nur den
Anfang und nicht, ob dahinter noch ein Name folgt.

Absicht (Regel): (a) 'dj'/'mc' faellt vor JEDEM Namen eines
Credits weg (am Anfang und direkt hinter einem Namens-Verbinder, wenn ein
Namenswort folgt); (b) ein 'dj'/'mc' ohne Namenswort dahinter (Verbinder oder
Ende) ist selbst ein Name und bleibt; (c) ein 'dj'/'mc', das nicht am Anfang
eines Namens steht, bleibt ein Wort ('Kai DJ' ist nicht 'Kai'). Verbinder
sind die der namensweisen Kuerzel-Pruefung (_CODE_JOIN) ohne den reinen
Leerraum. normalize_artist_name bleibt unveraendert (Schluessel und
Vorfilter vieler Aufrufer).
"""

import unittest

from musicautomate.shops import utils
from musicautomate.shops.utils import (
    artist_credit_matches, artist_names_match, artists_corroborate, extract_remix_author, normalize_artist_name,
    remix_status_matches, same_version, split_artist_credit,
)
from tests.test_audit_w6_kuerzel_am_namen import (
    BC_URL, BR_URL, HY_URL, SC_URL, SCHALTER, _bc, _bp_mix, _br, _ht, _hy, _hy_artist, _sc, _sp,
)

SHOP_MODES = ("soundcloud", "bandcamp", "hardtunes", "blackreaper")

# Regeltabelle: dieselben Acts in anderer Reihenfolge bzw. mit und ohne
# Vorsilbe -> in allen vier Stellungen und beiden Richtungen derselbe Credit.
GLEICH = (
    ("DJ Isaac & Kai", "Kai & DJ Isaac"),
    ("MC Flow & Kai", "Kai & MC Flow"),
    ("DJ Isaac, Kai", "Kai, DJ Isaac"),
    ("Kai feat. DJ Isaac", "DJ Isaac feat. Kai"),
    ("Kai x DJ Isaac", "DJ Isaac x Kai"),
    ("Kai & DJ Isaac", "Kai & Isaac"),
    ("DJ E (UK) & Kai", "Kai & DJ E (UK)"),
    # eigene: weitere Verbinder des Kerns, klein (Remixer), Gast-Klammer, drei Namen
    ("dj isaac & kai", "kai & dj isaac"),
    ("Kai + DJ Isaac", "DJ Isaac + Kai"),
    ("Kai vs. MC Flow", "MC Flow vs. Kai"),
    ("Kai b2b DJ Isaac", "DJ Isaac b2b Kai"),
    ("Kai (feat. DJ Isaac)", "DJ Isaac feat. Kai"),
    ("Kai, DJ Isaac & MC Flow", "MC Flow, Kai & DJ Isaac"),
    ("Kai & DJ Isaac", "Kai & MC Isaac"),   # wie 'DJ Isaac' / 'MC Isaac' (heute 1111)
)

# Verschiedene Acts bzw. gewandertes Kuerzel -> in keiner Stellung derselbe Credit.
VERSCHIEDEN = (
    ("DJ E (UK) & Kai", "DJ E & Kai (UK)"),   # gewandertes Kuerzel
    ("DJ & Kai", "Kai"),                      # Vorsilbe ohne Namen ist ein Name
    ("MC & Kai", "Kai"),
    ("Kai & MC", "Kai"),
    ("Kai DJ", "Kai"),
    ("DJ x Kai", "Kai"),
    ("DJ, Kai", "Kai"),
    ("Kai & DJ", "Kai & Isaac"),
    # Waechter
    ("Ian", "Brian"),
    ("MBK", "Mbk Heem"),
    ("Benefice & KS", "Benefice"),
    ("Gizmo & Mac", "Gizmo & Max"),
    ("DJ Isaac & Kai", "DJ Isaac"),
    ("DJ Isaac & Kai", "Kai"),
    ("DJ Isaac & Kai", "Isaac"),
    ("DJane Kai", "Kai"),
    ("MCs & Kai", "Kai"),
    ("Disco DJ & Kai", "Disco & Kai"),
    ("Kai DJ & Isaac", "Kai & Isaac"),
)


def _urteil(a, b):
    return [int(artist_names_match(a, b, strict_country=s, spotify_first=f)) for s, f in SCHALTER]


class TestKern(unittest.TestCase):

    def test_gleiche_acts_in_jeder_stellung(self):
        for a, b in GLEICH:
            for x, y in ((a, b), (b, a)):
                with self.subTest(a=x, b=y):
                    self.assertEqual(_urteil(x, y), [1, 1, 1, 1])

    def test_verschiedene_acts_in_keiner_stellung(self):
        for a, b in VERSCHIEDEN:
            for x, y in ((a, b), (b, a)):
                with self.subTest(a=x, b=y):
                    self.assertEqual(_urteil(x, y), [0, 0, 0, 0])

    def test_einzelne_namen_wie_bisher(self):
        """Ein Name allein: wie normalize_artist_name ('DJ Mad Dog' = 'Mad
        Dog'); 'DJ Isaac' und 'MC Isaac' sind beide 'Isaac'."""
        for a, b in (("DJ Mad Dog", "Mad Dog"), ("MC Tha Watcher", "Tha Watcher"), ("DJ Isaac", "Isaac"),
                     ("DJ Isaac", "MC Isaac"), ("DJ-Isaac", "Isaac"), ("DJ Isaac & Kai", "Isaac & Kai"),
                     ("Kai & Isaac", "Isaac & Kai"), ("E (IT) & Kai", "Kai & E (IT)"), ("DJ", "DJ"), ("DJ", "dj")):
            for x, y in ((a, b), (b, a)):
                with self.subTest(a=x, b=y):
                    self.assertEqual(_urteil(x, y), [1, 1, 1, 1])

    def test_ein_name_bleibt_ein_name(self):
        """'Florence and the Machine' und 'Above & Beyond' bleiben EIN Name:
        ein Teil allein passt nicht, die Zerlegung des Shops bleibt."""
        for name in ("Florence and the Machine", "Above & Beyond"):
            with self.subTest(name=name):
                self.assertTrue(artist_names_match(name, name))
                for part in split_artist_credit(name):
                    self.assertFalse(artist_names_match(name, part))
                self.assertTrue(artist_credit_matches(name, [name]))
        self.assertTrue(artist_names_match("Florence + The Machine", "Florence and the Machine"))

    def test_normalize_artist_name_unveraendert(self):
        self.assertEqual(normalize_artist_name("DJ Isaac & Kai"), "isaac kai")
        self.assertEqual(normalize_artist_name("Kai & DJ Isaac"), "kai dj isaac")
        self.assertEqual(normalize_artist_name("DJ & Kai"), "kai")

    def test_laenderkuerzel_regeln_gelten_weiter(self):
        """Mit 'DJ' vor einem Namen dasselbe Urteil wie ohne (Kuerzel-Regeln
        der Wellen 4 bis 7)."""
        self.assertEqual(_urteil("DJ Rein (NL) & Kai", "Kai & DJ Rein (NL)"), [1, 1, 1, 1])
        self.assertEqual(_urteil("DJ Rein (NL) & Kai", "Kai (NL) & DJ Rein"), [0, 0, 0, 0])
        for a, b in (("Rein (NL) & Kai", "Kai & Rein (NL)"), ("Rein (NL) & Kai", "Kai (NL) & Rein"),
                     ("Kai & Rein", "Rein (NL) & Kai"), ("Rein (NL) & Kai", "Kai & Rein"),
                     ("Kai & Rein (NL)", "Kai & Rein"), ("Kai & Rein", "Kai & Rein (NL)"),
                     ("Rein NL & Kai", "Kai NL & Rein"), ("Rein UK & Kai", "Kai & Rein UK"),
                     ("Kai, Rein (NL)", "Kai, Rein (UK)"), ("Rein", "Rein (NL)"), ("Rein (NL)", "Rein")):
            for x, y in ((a, b), (b, a)):
                for dx, dy in ((x.replace("Rein", "DJ Rein"), y), (x, y.replace("Rein", "MC Rein")),
                               (x.replace("Rein", "DJ Rein"), y.replace("Rein", "DJ Rein"))):
                    with self.subTest(a=dx, b=dy):
                        self.assertEqual(_urteil(dx, dy), _urteil(x, y))

    def test_library_und_downloader(self):
        """artists_corroborate in beiden Richtungen, ohne Schalter."""
        self.assertTrue(artists_corroborate(["DJ Isaac & Kai"], ["Kai & DJ Isaac"]))
        self.assertTrue(artists_corroborate(["Kai & DJ Isaac"], ["DJ Isaac & Kai"]))
        self.assertFalse(artists_corroborate(["Kai"], ["DJ & Kai"]))
        self.assertFalse(artists_corroborate(["DJ & Kai"], ["Kai"]))


REMIX_GLEICH = (
    ("DJ Isaac & Kai", "Kai & DJ Isaac"),
    ("MC Flow & Kai", "Kai & MC Flow"),
    ("DJ Isaac, Kai", "Kai, DJ Isaac"),
    ("Kai x DJ Isaac", "DJ Isaac x Kai"),
    ("Kai & DJ Isaac", "Kai & Isaac"),
    ("DJ E (UK) & Kai", "Kai & DJ E (UK)"),
)
REMIX_VERSCHIEDEN = (
    ("DJ & Kai", "Kai"),
    ("MC & Kai", "Kai"),
    ("DJ E (UK) & Kai", "DJ E & Kai (UK)"),
    ("Disco DJ & Kai", "Disco & Kai"),
    ("DJ Isaac & Kai", "Kai"),
)


class TestSameVersion(unittest.TestCase):

    def test_tabelle(self):
        self.assertEqual(extract_remix_author("Faith - DJ Isaac & Kai Remix"), "dj isaac & kai")
        for strict, first in SCHALTER:
            with self.subTest(strict=strict, first=first):
                self.assertTrue(same_version("Faith - DJ Isaac & Kai Remix", "Faith (Kai & DJ Isaac Extended Remix)",
                                             spotify_first=first, strict_country=strict))

    def test_gleich_und_verschieden(self):
        for pairs, want in ((REMIX_GLEICH, True), (REMIX_VERSCHIEDEN, False)):
            for a, b in pairs:
                for x, y in ((a, b), (b, a)):
                    sp, cand = f"Faith - {x} Remix", f"Faith ({y} Extended Remix)"
                    for strict, first in SCHALTER:
                        with self.subTest(sp=sp, cand=cand, strict=strict, first=first):
                            self.assertEqual(same_version(sp, cand, spotify_first=first, strict_country=strict), want)
                    for mode in SHOP_MODES:
                        with self.subTest(sp=sp, mode=mode):
                            self.assertEqual(remix_status_matches(sp, f"X - {cand}", mode, spotify_first=True), want)
                    with self.subTest(sp=sp, mode="beatport"):
                        self.assertEqual(remix_status_matches(sp, f"{y} Extended Remix", "beatport"), want)


class TestShopsRemixer(unittest.TestCase):
    """Ueber die echten Suchfunktionen (Attrappen wie in der sechsten Welle)."""

    def _alle(self, a, b):
        sp, shop = f"Faith - {a} Remix", f"Faith ({b} Remix)"
        return {
            "Spotify-Schritt": _sp(sp, f"Faith ({b} Extended Remix)"),
            "SoundCloud": _sc("X", sp, f"X - {shop}"),
            "Hardtunes": _ht("X", sp, f"X - {shop}"),
            "Bandcamp": _bc("X", sp, shop),
            "Blackreaper": _br("X", sp, f"X - {shop} (Extended Mix)"),
            "Beatport Mix-Name": _bp_mix(sp, f"{b} Extended Remix"),
            "Beatport Trackname": _bp_mix(sp, "Extended Mix", name=shop),
        }

    def test_gleiche_remixer_fund(self):
        for a, b in REMIX_GLEICH:
            for x, y in ((a, b), (b, a)):
                for quelle, res in self._alle(x, y).items():
                    with self.subTest(sp=x, shop=y, quelle=quelle):
                        self.assertIsNotNone(res)

    def test_verschiedene_remixer_kein_fund(self):
        for a, b in REMIX_VERSCHIEDEN:
            for x, y in ((a, b), (b, a)):
                for quelle, res in self._alle(x, y).items():
                    with self.subTest(sp=x, shop=y, quelle=quelle):
                        self.assertIsNone(res)

    def test_hypeddit_vergleicht_den_titel_exakt(self):
        """Waechter: Hypeddit bleibt, wie es ist – nur derselbe Titel."""
        sp = "Faith - DJ Isaac & Kai Remix"
        self.assertIsNone(_hy(sp, "Faith (Kai & DJ Isaac Remix)"))
        self.assertIsNone(_hy("Faith - Kai Remix", "Faith (DJ & Kai Remix)"))
        self.assertEqual(_hy(sp, "Faith (DJ Isaac & Kai Remix)"), HY_URL)


class TestShopsArtistCredit(unittest.TestCase):
    """EIN Spotify-Artist mit zwei Namen gegen einen Credit, der als Ganzes
    verglichen wird: Spotify-Schritt (artists_corroborate), SoundCloud
    (Uploader-Name) und Hypeddit (Gate-Artist). Bandcamp, Hardtunes,
    Blackreaper und SoundCloud im Titel zerlegen den Credit und vergleichen
    Name fuer Name (dort zaehlt die Reihenfolge der Teile, wie bisher)."""

    def test_gleicher_credit_fund(self):
        for a, b in (("DJ Isaac & Kai", "Kai & DJ Isaac"), ("MC Flow & Kai", "Kai & MC Flow"),
                     ("Kai & Isaac", "Kai & DJ Isaac")):
            for x, y in ((a, b), (b, a)):
                with self.subTest(sp_artist=x, credit=y):
                    self.assertEqual(_sp("Faith", "Faith (Extended Mix)", src_artists=[x], cand_artists=[y]), "c1")
                    self.assertEqual(_sc(x, "Faith", "Faith (Extended Mix)", sc_artist=y), SC_URL)
                    self.assertEqual(_hy_artist(x, y), HY_URL)

    def test_vorsilbe_ohne_namen_kein_fund(self):
        for a, b in (("Kai", "DJ & Kai"), ("Kai", "MC & Kai"), ("Kai", "Kai & MC")):
            with self.subTest(sp_artist=a, credit=b):
                self.assertIsNone(_sp("Faith", "Faith (Extended Mix)", src_artists=[a], cand_artists=[b]))
                self.assertIsNone(_sc(a, "Faith", "Faith (Extended Mix)", sc_artist=b))
                self.assertIsNone(_sc(a, "Faith", f"{b} - Faith (Extended Mix)"))
                self.assertIsNone(_hy_artist(a, b))
                self.assertIsNone(_bc(a, "Faith", "Faith (Extended Mix)", bc_artist=b))
                self.assertIsNone(_ht(a, "Faith", f"{b} - Faith (Extended Mix)"))
                self.assertIsNone(_br(a, "Faith", f"{b} - Faith (Extended Mix)"))

    def test_name_fuer_name_wie_bisher(self):
        """Zwei Spotify-Artists, Shop-Credit in anderer Reihenfolge: dort
        vergleichen die Shops schon heute Teil fuer Teil."""
        srcs = ["DJ Isaac", "Kai"]
        credit = "Kai & DJ Isaac"
        self.assertEqual(_ht(srcs[0], "Faith", f"{credit} - Faith (Extended Mix)", all_artists=srcs), 302)
        self.assertEqual(_br(srcs[0], "Faith", f"{credit} - Faith (Extended Mix)", all_artists=srcs), BR_URL)
        self.assertEqual(_bc(srcs[0], "Faith", "Faith (Extended Mix)", bc_artist=credit, all_artists=srcs),
                         (BC_URL, 400))


class TestReadmeZeile79(unittest.TestCase):
    """Waechter: README Zeile 79 nennt die Regel mit Beispiel; jedes Beispiel
    ueber den Kern und den Spotify-Schritt."""

    def test_halbsatz_und_beispiele(self):
        import os
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "README.md")
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("Still the same act: a leading *DJ* / *MC*, also in front of a further name of a credit "
                      "(*DJ Mad Dog* = *Mad Dog*, *Kai & DJ Isaac* = *Isaac & Kai*, but *Kai & MC UK* is not "
                      "*Kai (UK)*),", text)
        for a, b in (("DJ Mad Dog", "Mad Dog"), ("Kai & DJ Isaac", "Isaac & Kai")):
            for x, y in ((a, b), (b, a)):
                with self.subTest(a=x, b=y):
                    self.assertEqual(_urteil(x, y), [1, 1, 1, 1])
                    self.assertEqual(_sp("Faith", "Faith (Extended Mix)", src_artists=[x], cand_artists=[y]), "c1")
        # Gegenbeispiel: nur ein Kuerzel hinter 'MC'.
        for x, y in (("Kai & MC UK", "Kai (UK)"), ("Kai (UK)", "Kai & MC UK")):
            with self.subTest(a=x, b=y):
                self.assertEqual(_urteil(x, y), [0, 0, 0, 0])
                self.assertIsNone(_sp("Faith", "Faith (Extended Mix)", src_artists=[x], cand_artists=[y]))


class TestNurDerVergleich(unittest.TestCase):
    """Die Regel sitzt in _artist_tokens; ohne 'dj'/'mc' im Credit bleibt die
    Zerlegung aus (schneller Weg)."""

    def test_ohne_vorsilbe_keine_zerlegung(self):
        from unittest import mock
        with mock.patch.object(utils, "_NAME_PREFIX_SPLIT_RE") as rx:
            self.assertTrue(artist_names_match("Kai & Isaac", "Isaac & Kai"))
            self.assertTrue(artist_names_match("Kaidj & Isaac", "Isaac & Kaidj"))
            rx.search.assert_not_called()
            rx.split.assert_not_called()


class _Beide:
    """Hilfen: Kern in vier Stellungen und beiden Richtungen, Shops als Remixer
    und als Artist-Credit."""

    def _kern(self, pairs, want):
        for a, b in pairs:
            for x, y in ((a, b), (b, a)):
                with self.subTest(a=x, b=y):
                    self.assertEqual(_urteil(x, y), [want] * 4)

    def _remixer(self, pairs, fund):
        for a, b in pairs:
            for x, y in ((a, b), (b, a)):
                for quelle, res in TestShopsRemixer._alle(self, x, y).items():
                    with self.subTest(sp=x, shop=y, quelle=quelle):
                        if fund:
                            self.assertIsNotNone(res)
                        else:
                            self.assertIsNone(res)

    def _credit(self, pairs, fund, beide=True):
        """beide=False: nur Spotify-Artist a gegen Shop-Credit b."""
        for a, b in pairs:
            for x, y in (((a, b), (b, a)) if beide else ((a, b),)):
                with self.subTest(sp_artist=x, credit=y):
                    res = {
                        "Spotify-Schritt": _sp("Faith", "Faith (Extended Mix)", src_artists=[x], cand_artists=[y]),
                        "SoundCloud Uploader": _sc(x, "Faith", "Faith (Extended Mix)", sc_artist=y),
                        "SoundCloud Titel": _sc(x, "Faith", f"{y} - Faith (Extended Mix)"),
                        "Hypeddit": _hy_artist(x, y),
                        "Bandcamp": _bc(x, "Faith", "Faith (Extended Mix)", bc_artist=y),
                        "Hardtunes": _ht(x, "Faith", f"{y} - Faith (Extended Mix)"),
                        "Blackreaper": _br(x, "Faith", f"{y} - Faith (Extended Mix)"),
                    }
                    for quelle, r in res.items():
                        with self.subTest(quelle=quelle):
                            if fund:
                                self.assertIsNotNone(r)
                            else:
                                self.assertIsNone(r)
                    self.assertEqual(artists_corroborate([x], [y]), fund)


# Name hinter 'DJ'/'MC', dessen erstes Wort zugleich ein Verbinder-Wort des
# Kerns ist ('E', 'X', 'Y', 'Et', 'With'): derselbe Act mit und ohne Vorsilbe.
VERBINDERWORT_GLEICH = (
    ("DJ E (UK)", "E (UK)"),
    ("DJ E & Kai", "E & Kai"),
    ("DJ X & Kai", "X & Kai"),
    ("DJ X & Kai", "Kai & X"),
    ("DJ Y (NL) & Kai", "Y (NL) & Kai"),
    ("DJ Et Moi", "Et Moi"),
    ("DJ With You", "With You"),
    ("DJ E (UK) & Kai", "Kai & E (UK)"),
    ("Kai & DJ E (UK)", "Kai & E (UK)"),
    ("DJ X ft Beanie", "X ft Beanie"),
    ("MC X | MC Paul Elstak", "MC Paul Elstak | MC X"),
    ("MC X | MC Paul Elstak", "X | Paul Elstak"),
)
# Verschiedene Acts bzw. Kuerzel am falschen Namen.
VERBINDERWORT_VERSCHIEDEN = (
    ("DJ X NL", "X DJ NL"),                                  # Regel (c): 'X DJ' ist nicht 'DJ X'
    ("No Mercy vs. DJ Y (UK)", "DJ Y vs. No Mercy [UK]"),    # Kuerzel gewandert
    ("Mio (NL) x DJ X x IT", "DJ X NL x Mio x IT"),
    ("DJ E (UK) & Kai", "DJ E & Kai (UK)"),
    ("DJ and Kai", "Kai"),                                   # 'and' faellt als Token weg
    ("DJ b2b Kai", "Kai"),
    ("DJ / Kai", "Kai"),
    ("DJ – Kai", "Kai"),
    ("DJ & Kai", "E & Kai"),
)


class TestVerbinderWortHinterVorsilbe(_Beide, unittest.TestCase):
    """Nachtrag w8: _artist_tokens zerlegte den rohen
    Credit an _NAME_JOIN, und in 'DJ E (UK)' griff dabei ' E ' als Verbinder
    'e'. Uebrig blieb 'DJ' als eigener Name ('dj', 'e', 'uk' gegen 'e', 'uk'):
    'DJ E (UK)' war nicht mehr 'E (UK)' (Treffer verloren, auch bei einem
    einzelnen Namen, README 'a leading DJ / MC'), und 'DJ X NL' galt als 'X DJ
    NL' (neuer Treffer verschiedener Acts, Regel (c) verletzt).

    Absicht: Ein Wort-Verbinder direkt hinter einem Teil, der nur 'DJ'/'MC'
    ist, ist das erste Namenswort ('DJ E', 'DJ X') und kein Verbinder; ein
    Satzzeichen-Verbinder ('DJ & Kai', 'DJ / Kai') und 'and' ('DJ and Kai'; das
    Token faellt weg) lassen 'DJ' ein eigener Name sein."""

    def test_kern_gleich(self):
        self._kern(VERBINDERWORT_GLEICH, 1)

    def test_kern_verschieden(self):
        self._kern(VERBINDERWORT_VERSCHIEDEN, 0)

    def test_tokens(self):
        self.assertEqual(utils._artist_tokens("DJ E (UK)"), utils._artist_tokens("E (UK)"))
        self.assertEqual(sorted(utils._artist_tokens("MC X | MC Paul Elstak")),
                         sorted(utils._artist_tokens("X | Paul Elstak")))
        self.assertEqual(utils._artist_tokens("X DJ NL"), ["x", "dj", "nl"])

    def test_shops_remixer(self):
        self._remixer((("DJ E (UK)", "E (UK)"), ("DJ Y (NL)", "Y (NL)"), ("DJ X & Kai", "X & Kai"),
                       ("DJ E (UK) & Kai", "Kai & E (UK)")), True)
        self._remixer((("DJ X NL", "X DJ NL"), ("No Mercy vs. DJ Y (UK)", "DJ Y vs. No Mercy (UK)")), False)

    def test_shops_artist_credit(self):
        # Spotify-Artist ohne, Shop-Credit mit Vorsilbe. Die
        # Gegenrichtung 'DJ E (UK)' -> 'E (UK)' findet Hardtunes schon vor w8
        # nicht (einbuchstabiger Name, auch 'DJ E' -> 'E'); nicht Teil davon.
        self._credit((("E (UK)", "DJ E (UK)"), ("E & Kai", "DJ E & Kai")), True, beide=False)
        self._credit((("X DJ NL", "DJ X NL"),), False)


# Hinter 'DJ'/'MC' nur ein Laenderkuerzel-Wort: kein Name, 'DJ'/'MC' bleibt.
KUERZEL_HINTER_VORSILBE_VERSCHIEDEN = (
    ("Kai & MC UK", "Kai (UK)"),
    ("Kai & DJ NL", "Kai NL"),
    ("Kai & DJ NL", "Kai"),
    ("Kai, DJ IT", "Kai"),
    ("B-Front – DJ IT", "B-Front"),
    ("Kai & MC UK", "Kai UK"),
    ("DJ IT", "IT DJ"),                   # Regel (c), auch mit Kuerzel-Wort
    ("Kai & DJ IT", "Kai & IT DJ"),
    ("DJ NL", "DJ"),                      # 'DJ NL' ist nicht 'DJ' mit Kuerzel
    ("Kai & DJ NL", "Kai & DJ"),
    ("DJ UK", "UK"),                      # ein Kuerzel allein ist kein Namenswort
)


class TestKuerzelHinterVorsilbe(_Beide, unittest.TestCase):
    """Nachtrag w8: _artist_tokens strich 'DJ'/'MC' auch, wenn
    dahinter nur ein Laenderkuerzel-Wort stand ('MC UK'). Das Kuerzel-Wort
    wurde zum letzten Token des vorigen Namens: 'Kai & MC UK' galt als 'Kai
    (UK)', 'Kai & DJ NL' als 'Kai' (zwei Acts als Einzel-Act mit Kuerzel).

    Absicht: Ein Kuerzel allein ist kein Namenswort (Regel (b)); 'DJ UK' bleibt
    wie das nackte 'DJ' ein eigener Name."""

    def test_kern_verschieden(self):
        self._kern(KUERZEL_HINTER_VORSILBE_VERSCHIEDEN, 0)

    def test_kern_gleich(self):
        self._kern((("Kai & MC UK", "MC UK & Kai"), ("Kai & DJ UK (NL)", "Kai & UK (NL)"), ("DJ UK", "dj uk"),
                    ("Kai, DJ NL", "DJ NL & Kai")), 1)

    def test_shops_remixer(self):
        self._remixer((("Kai & MC UK", "Kai (UK)"), ("Kai & DJ NL", "Kai NL")), False)
        self.assertIsNone(_sp("Faith - Kai Remix", "Faith (Kai & DJ NL Extended Remix)"))
        self.assertIsNone(_bp_mix("Faith - Kai Remix", "Kai & DJ NL Extended Remix"))

    def test_shops_artist_credit(self):
        self._credit((("Kai (UK)", "Kai & MC UK"), ("Kai", "Kai & DJ NL")), False)


if __name__ == "__main__":
    unittest.main()
