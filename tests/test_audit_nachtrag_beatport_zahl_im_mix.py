"""Audit 04.12.2026, Nachtrag vom 05.12.2026: Beatport,
Zahl im Mix-Namen - Plattengroesse und wiederholte Zahl des Namens.

Anlass: Pruefraster (1980 Faelle Spotify-Titel x Beatport-Name
x Mix-Name ueber das echte find_upgrade) am Stand nach der neunten Welle
gegen den Ausgangsstand. Zwei Gruppen waren am Ausgangsstand ein Fund und
sind es nicht mehr, ohne dass eine neue Regel das will:
A. Plattengroesse: 'Kick Back' -> [12" Mix], [12" Version], [12" Extended
   Mix], [Original 12" Mix], [7" Edit], [7" Mix] (verloren mit der neunten
   Welle), [12 Inch Mix], [12 Inch Version], [12 Inch Extended Mix]
   (verloren mit der sechsten Welle).
B. Beatport fuehrt die Zahl des Titels im Namen UND im Mix-Namen: Spotify
   'Kick Back 2024' gegen 'Kick Back 2024' [2024 Mix], [2024 Extended Mix],
   [2024 Edit], [2024 Version], [Extended Mix 2024]; 'Love Story 2026' gegen
   'Love Story 2026' [2026 Mix] (verloren mit der sechsten Welle).

Ursache: A. die Sperre 'ein Wort mit Ziffer im Mix-Namen ist eine Jahres-
oder Versions-Fassung' trifft auch die Plattengroesse, die keine Fassung
nennt. B. _year_as_mix macht aus 'Kick Back 2024' + [2024 Mix] den Titel
'Kick Back (2024 Mix)', ohne den Beatport-Namen anzusehen; das Titel-Tor
vergleicht danach 'kick back' mit 'kick back 2024'. Die neunte Welle hat das
nur fuer einen Mix-Namen aus EINEM Wort behoben (W9P-1).

Absicht: A. eine Plattengroesse (7, 10 oder 12 mit Zoll-Zeichen oder dem
Wort 'Inch') zaehlt im Mix-Namen nicht als Zahl; was uebrig bleibt, wird
geprueft wie ohne sie ('12" Mix' wie 'Mix', '7" Edit' wie 'Edit'). Ohne
Zoll-Zeichen bleibt die Zahl eine Zahl ('12 Mix'). B. traegt der
Beatport-Name die Zahl des Mix-Namens selbst als letztes Wort und stehen im
Mix-Namen sonst nur allgemeine Mix-Woerter, bleibt der Spotify-Titel, wie er
ist, und die Zahl sperrt nicht. Der nackte Titel, eine andere Zahl und eine
andere Schreibung derselben Zahl bleiben kein Fund.

Kein Netz: find_upgrade mit festen Antworten.
"""
import unittest

from tests.test_audit_w6_beatport_titeltor import ART, _e, _fake_search, _run, _tid

# Zoll-Zeichen neben dem geraden Anfuehrungszeichen: U+201D, U+2033 und zwei
# Apostrophe.
ZOLL = (chr(0x201D), chr(0x2033), "''")


class TestPlattengroesseIstKeineZahl(unittest.TestCase):

    GROESSEN = ('12"', '7"', '10"', "12 Inch", "12-Inch", "12inch", "7 Inch", "12 Inches", "12 INCH",
                '12 "') + tuple("12" + z for z in ZOLL)

    def test_plattengroesse_ist_fund(self):
        for mix in ('12" Mix', '12" Version', '12" Extended Mix', 'Original 12" Mix', '7" Edit', '7" Mix',
                    "12 Inch Mix", "12 Inch Version", "12 Inch Extended Mix", "12-Inch Mix", "12inch Mix",
                    '10" Mix', "12 Inches Mix", "12 INCH MIX", 'Extended 12" Mix') + tuple(
                        f"12{z} Mix" for z in ZOLL):
            with self.subTest(mix=ascii(mix)):
                res, logs = _run("Kick Back", "Kick Back", mix)
                self.assertEqual(_tid(res), 1, logs)

    def test_rest_wird_geprueft_wie_ohne_groesse(self):
        """Der Rest des Mix-Namens entscheidet wie ohne die Plattengroesse."""
        for rest in ("Mix", "Edit", "Version", "Extended Mix", "Original Mix", "Club Mix", "Radio Edit",
                     "Festival Mix", "Dub", "Dub Mix", "Instrumental", "Live Mix", "Acoustic Version",
                     "VIP Mix", "Remix", "2024 Mix", "2k24", "V2 Mix", "Remaster"):
            ohne = _tid(_run("Kick Back", "Kick Back", rest)[0])
            for groesse in self.GROESSEN:
                with self.subTest(rest=rest, groesse=ascii(groesse)):
                    res, logs = _run("Kick Back", "Kick Back", f"{groesse} {rest}")
                    self.assertEqual(_tid(res), ohne, logs)

    def test_ohne_zoll_zeichen_bleibt_zahl(self):
        for mix in ("12 Mix", "7 Edit", "12 Extended Mix", "45 Mix", '33" Mix', '8" Mix', '112" Mix',
                    '1.12" Mix', '2024" Mix', "12 Inc Mix", "12 Pinch Mix", "Inch 12 Mix", "12", '12"12 Mix'):
            with self.subTest(mix=mix):
                res, logs = _run("Kick Back", "Kick Back", mix)
                self.assertIsNone(res, logs)

    def test_zahl_hinter_buchstaben_ist_keine_plattengroesse(self):
        """Luecke: die Groesse steht fuer sich. Mit
        einem Buchstaben direkt davor ist sie eine Versionszahl ('V12'), auch
        mit Zoll-Zeichen dahinter - ohne den Rueckblick des Musters waeren
        das Funde, und kein Test fiel."""
        for mix in ('V12" Mix', 'v12" Edit', 'Mk12" Mix', 'Part12" Mix', 'V7" Edit', 'No10" Mix', 'V12 Inch Mix',
                    'X12-Inch Version', 'Vol.12" Mix', 'Vol,12" Mix', '_12" Mix'):
            with self.subTest(mix=mix):
                res, logs = _run("Kick Back", "Kick Back", mix)
                self.assertIsNone(res, logs)

    def test_titel_mit_zahl_und_plattengroesse(self):
        """Die Plattengroesse ersetzt keine Zahl des Titels: das Titel-Tor
        verlangt sie weiter auf beiden Seiten."""
        for sp, name, mix, soll in (("Kick Back 2024", "Kick Back 2024", '12" Mix', 1),
                                    ("Kick Back 12", "Kick Back 12", '12" Mix', 1),
                                    ("Kick Back 12", "Kick Back", '12" Mix', None),
                                    ("Kick Back", "Kick Back 12", '12" Mix', None),
                                    ("Kick Back 7", "Kick Back", '7" Edit', None)):
            with self.subTest(sp=sp, name=name, mix=mix):
                res, logs = _run(sp, name, mix)
                self.assertEqual(_tid(res), soll, logs)


class TestZahlImNamenUndImMix(unittest.TestCase):

    def test_wiederholte_zahl_ist_fund(self):
        for sp, name, mix in (("Kick Back 2024", "Kick Back 2024", "2024 Mix"),
                              ("Kick Back 2024", "Kick Back 2024", "2024 Extended Mix"),
                              ("Kick Back 2024", "Kick Back 2024", "2024 Edit"),
                              ("Kick Back 2024", "Kick Back 2024", "2024 Version"),
                              ("Kick Back 2024", "Kick Back 2024", "Extended Mix 2024"),
                              ("Kick Back 2024", "Kick Back 2024", "2024 Original Mix"),
                              ("Love Story 2026", "Love Story 2026", "2026 Mix"),
                              ("Kick Back 2k24", "Kick Back 2K24", "2k24 Extended Mix"),
                              ("Kick Back V2", "Kick Back V2", "V2 Extended Mix"),
                              ("Kick Back 2024 (feat. Gast)", "Kick Back 2024", "2024 Extended Mix")):
            with self.subTest(sp=sp, name=name, mix=mix):
                res, logs = _run(sp, name, mix, all_artists=(ART, "Gast"))
                self.assertEqual(_tid(res), 1, logs)

    def test_zaehler_hinter_mix_wort_bleibt_kein_fund(self):
        """Hinter einem Mix-Wort zaehlt eine Zahl die Fassung ('Version 2',
        'Mix 2') und wiederholt nicht den Titel - ausser sie ist eine
        Jahreszahl ('Extended Mix 2024', oben)."""
        for sp, name, mix in (("Kick Back Pt. 2", "Kick Back Pt. 2", "Version 2 Mix"),
                              ("Kick Back 2", "Kick Back 2", "Mix 2"),
                              ("Kick Back 2", "Kick Back 2", "Version 2"),
                              ("Kick Back 2", "Kick Back 2", "Edit 2"),
                              ("Kick Back 2", "Kick Back 2", "Extended 2 Mix"),
                              ("Kick Back V2", "Kick Back V2", "Extended Mix V2"),
                              ("Kick Back 2k24", "Kick Back 2k24", "Extended Mix 2k24")):
            with self.subTest(sp=sp, name=name, mix=mix):
                res, logs = _run(sp, name, mix)
                self.assertIsNone(res, logs)

    def test_zahl_vorn_oder_jahreszahl_ist_fund(self):
        for sp, name, mix in (("Kick Back 2", "Kick Back 2", "2 Extended Mix"),
                              ("Kick Back V2", "Kick Back V2", "V2 Mix"),
                              ("Party Like 1999", "Party Like 1999", "Extended Mix 1999"),
                              ("Party Like 1999", "Party Like 1999", "Extended 1999 Mix"),
                              ("Kick Back 2024", "Kick Back (2024)", "2024 Mix")):
            with self.subTest(sp=sp, name=name, mix=mix):
                res, logs = _run(sp, name, mix)
                self.assertEqual(_tid(res), 1, logs)

    def test_ein_wort_wie_nach_der_neunten_welle(self):
        for sp, name, mix, soll in (("Kick Back 2024", "Kick Back 2024", "2024", 1),
                                    ("CHAMP 2K26", "CHAMP (2K26)", "2K26", 1),
                                    ("Kick Back 2024", "Kick Back", "2024", 1),
                                    ("Kick Back 2024", "Kick Back 2024", "2025", None),
                                    ("Kick Back", "Kick Back 2024", "2024", None)):
            with self.subTest(sp=sp, name=name, mix=mix):
                res, logs = _run(sp, name, mix)
                self.assertEqual(_tid(res), soll, logs)

    def test_nackter_titel_bleibt_kein_fund(self):
        for name, mix in (("Kick Back 2024", "2024 Mix"), ("Kick Back 2024", "2024 Extended Mix"),
                          ("Kick Back (2024)", "2024 Mix"), ("Kick Back [2024]", "2024"),
                          ("Kick Back [2024]", "2024 Mix"), ("Kick Back", "2024 Mix"),
                          ("Kick Back", "2024 Extended Mix"), ("Kick Back - 2024", "2024 Mix")):
            with self.subTest(name=name, mix=mix):
                res, logs = _run("Kick Back", name, mix)
                self.assertIsNone(res, logs)

    def test_andere_zahl_oder_anderes_wort_kein_fund(self):
        """Keine Jahres-Arithmetik; ein Wort neben der Zahl, das kein
        allgemeines Mix-Wort ist, bleibt eine eigene Fassung."""
        for sp, name, mix in (("Kick Back 2024", "Kick Back 2024", "2025 Mix"),
                              ("Kick Back 2024", "Kick Back 2024", "2k24 Mix"),
                              ("Kick Back 2024", "Kick Back 2024", "V2 Mix"),
                              ("Kick Back 2024", "Kick Back 2024", "2024 Remaster"),
                              ("Kick Back 2024", "Kick Back 2024", "2024 Rework"),
                              ("Kick Back 2024", "Kick Back 2024", "Uptempo 2024"),
                              ("Kick Back 2024", "Kick Back 2024", "2024 2025 Mix"),
                              ("Kick Back 2024", "Kick Back 2024", "2024 Dub"),
                              ("Kick Back 2025", "Kick Back 2024", "2024 Mix"),
                              ("Kick Back 2024", "Kick Back 2025", "2025 Mix"),
                              ("Kick Back 2024", "2024 Kick Back", "2024 Mix")):
            with self.subTest(sp=sp, name=name, mix=mix):
                res, logs = _run(sp, name, mix)
                self.assertIsNone(res, logs)

    def test_jahr_als_mix_wie_bisher(self):
        """BP-E8 unberuehrt: Beatport fuehrt die Zahl NUR im Mix-Namen."""
        for sp, name, mix, soll in (("Love Story 2026", "Love Story", "2026 Mix", 1),
                                    ("Kick Back 2024", "Kick Back", "2024 Extended Mix", 1),
                                    ("Kick Back 2024", "Kick Back", "Extended Mix 2024", 1),
                                    ("Love Story 2026", "Love Story", "2019 Mix", None),
                                    ("Love Story 2026", "Love Story", "Original Mix", None)):
            with self.subTest(sp=sp, name=name, mix=mix):
                res, logs = _run(sp, name, mix)
                self.assertEqual(_tid(res), soll, logs)

    def test_standardfassung_daneben_gewinnt(self):
        s, logs = _fake_search([_e(1, "Kick Back 2024", "2024 Mix", length=420),
                                _e(2, "Kick Back 2024", "Original Mix", length=300)])
        res = s.find_upgrade(ART, "Kick Back 2024", 210, all_artists=[ART])
        self.assertEqual(_tid(res), 2, logs)


def _mit_standard(sp_title, bp_name, bp_mix, standard="Original Mix"):
    """Dieselbe Antwort fuehrt daneben eine Standard-Version (205 s, also
    selbst kein Ersatz fuer 200 s); der gepruefte Eintrag ist 420 s lang."""
    s, logs = _fake_search([_e(1, bp_name, standard, length=205), _e(2, bp_name, bp_mix, length=420)])
    return s.find_upgrade(ART, sp_title, 200, all_artists=[ART]), logs


class TestGrenzenDerAusnahmen(unittest.TestCase):
    """Fehler (05.12.2026): die Anleitung nannte beide
    Ausnahmen ohne Bedingung. Sie gelten wie die Variante im ersten Satz des
    Absatzes nur fuer den nackten Spotify-Titel, wenn Beatports Antwort keine
    Standard-Version fuehrt, und die Plattengroesse nur vor dem Mix-Wort eines
    reinen Mix-Namens. Diese Tests schreiben die Grenzen fest, die die
    Anleitung jetzt nennt."""

    def test_groesse_hinter_dem_mix_wort_in_klammern_oder_am_trenner(self):
        for mix in ('Extended Mix 12"', 'Extended Mix (12")', 'Extended Mix - 12"', "Extended Mix - 12 Inch",
                    '12" Mix (Extended)', 'Mix 12"', '(12") Mix', '12" - Mix'):
            with self.subTest(mix=mix):
                res, logs = _run("Kick Back", "Kick Back", mix)
                self.assertIsNone(res, logs)
        # Gegenprobe: vor dem Mix-Wort, auch hinter einem weiteren Mix-Wort.
        for mix in ('12" Extended Mix', 'Extended 12" Mix', '12" Mix'):
            with self.subTest(mix=mix):
                self.assertEqual(_tid(_run("Kick Back", "Kick Back", mix)[0]), 1)

    def test_neben_einer_standard_version_bleibt_die_zahl(self):
        for sp, name, mix in (("Kick Back", "Kick Back", '12" Extended Mix'), ("Kick Back", "Kick Back", '12" Mix'),
                              ("Kick Back", "Kick Back", '12" Version'), ("Kick Back", "Kick Back", "12 Inch Mix"),
                              ("Kick Back 2024", "Kick Back 2024", "2024 Extended Mix"),
                              ("Kick Back 2024", "Kick Back 2024", "2024 Mix"),
                              ("Kick Back 2024", "Kick Back 2024", "Extended Mix 2024")):
            for standard in ("Original Mix", "Radio Edit"):
                with self.subTest(sp=sp, mix=mix, standard=standard):
                    res, logs = _mit_standard(sp, name, mix, standard)
                    self.assertIsNone(res, logs)
        # Gegenprobe: der Extended Mix ohne Zahl daneben ist der Fund.
        for sp in ("Kick Back", "Kick Back 2024"):
            with self.subTest(sp=sp):
                self.assertEqual(_tid(_mit_standard(sp, sp, "Extended Mix")[0]), 2)

    def test_spotify_titel_mit_eigenem_mix(self):
        for sp, name, mix in (("Kick Back - Radio Edit", "Kick Back", '12" Extended Mix'),
                              ("Kick Back - Radio Edit", "Kick Back", '12" Mix'),
                              ("Kick Back - Radio Edit", "Kick Back", '12" Original Mix'),
                              ("Kick Back - Extended Mix", "Kick Back", '12" Extended Mix'),
                              ("Kick Back (Uptempo)", "Kick Back", '12" Uptempo Mix'),
                              ("Kick Back 2024 - Radio Edit", "Kick Back 2024", "2024 Extended Mix"),
                              ("Kick Back 2024 - Radio Edit", "Kick Back 2024", "2024 Original Mix")):
            with self.subTest(sp=sp, mix=mix):
                res, logs = _run(sp, name, mix)
                self.assertIsNone(res, logs)
        # Gegenprobe: ohne die Zahl im Mix-Namen findet derselbe Titel.
        for sp, name, mix in (("Kick Back - Radio Edit", "Kick Back", "Extended Mix"),
                              ("Kick Back (Uptempo)", "Kick Back", "Uptempo Mix"),
                              ("Kick Back 2024 - Radio Edit", "Kick Back 2024", "Extended Mix")):
            with self.subTest(sp=sp, mix=mix):
                self.assertEqual(_tid(_run(sp, name, mix)[0]), 1)


class TestAnleitungNenntBeideAusnahmen(unittest.TestCase):
    """Der Beatport-Absatz der Anleitung nennt die Plattengroesse und die
    wiederholte Zahl samt ihren Bedingungen; die Beispiele des Satzes fuehrt
    find_upgrade aus."""

    def test_satz_und_beispiele(self):
        import os
        readme = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "README.md")
        with open(readme, encoding="utf-8") as fh:
            absatz = next(z for z in fh.read().splitlines() if z.startswith("- **Beatport**: an explicit"))
        self.assertIn(
            "with two exceptions that hold, like the variant in the first sentence, only for a plain Spotify title "
            "when Beatport's answer lists no standard version of it: a record size in front of the mix word (7, 10 "
            "or 12 with an inch mark or the word *Inch*: *[12\" Mix]*, *[7\" Edit]*, *[12 Inch Version]*; the rest "
            "of the mix name is then judged as without it; a size behind the mix word, in brackets or next to a "
            "separator \u2014 *[Extended Mix 12\"]*, *[Extended Mix (12\")]*, *[12\" - Mix]* \u2014 is a variant like "
            "any other addition there; and a bare *[12 Mix]* stays a number) and a number that repeats the last "
            "word of the Beatport title next to plain mix words (*Kick Back 2024* finds *Kick Back 2024 [2024 "
            "Extended Mix]*, not *[2025 Mix]*; behind a mix word only a year counts as such a repeat: *[Extended "
            "Mix 2024]*, not *[Mix 2]*). Next to a listed *Original Mix*, or for a Spotify title with a mix of its "
            "own (*Kick Back - Radio Edit*), both stay numbers: *[12\" Extended Mix]* and *Kick Back 2024 [2024 "
            "Extended Mix]* are no upgrade then.", absatz)
        self.assertNotIn("except a record size", absatz)
        self.assertNotIn("judged as without it, a size", absatz)
        for mix in ('Extended Mix 12"', 'Extended Mix (12")', '12" - Mix'):
            with self.subTest(mix=mix):
                self.assertIsNone(_run("Kick Back", "Kick Back", mix)[0])
        self.assertIsNone(_mit_standard("Kick Back", "Kick Back", '12" Extended Mix')[0])
        self.assertIsNone(_mit_standard("Kick Back 2024", "Kick Back 2024", "2024 Extended Mix")[0])
        self.assertIsNone(_run("Kick Back - Radio Edit", "Kick Back", '12" Extended Mix')[0])
        self.assertIsNone(_run("Kick Back 2024 - Radio Edit", "Kick Back 2024", "2024 Extended Mix")[0])
        for mix in ('12" Mix', '7" Edit', "12 Inch Version"):
            with self.subTest(mix=mix):
                self.assertEqual(_tid(_run("Kick Back", "Kick Back", mix)[0]), 1)
        self.assertIsNone(_run("Kick Back", "Kick Back", "12 Mix")[0])
        self.assertIsNone(_run("Kick Back", "Kick Back", '12" Dub')[0])
        self.assertEqual(_tid(_run("Kick Back 2024", "Kick Back 2024", "2024 Extended Mix")[0]), 1)
        self.assertIsNone(_run("Kick Back 2024", "Kick Back 2024", "2025 Mix")[0])
        self.assertEqual(_tid(_run("Kick Back 2024", "Kick Back 2024", "Extended Mix 2024")[0]), 1)
        self.assertIsNone(_run("Kick Back 2", "Kick Back 2", "Mix 2")[0])


if __name__ == "__main__":
    unittest.main()
